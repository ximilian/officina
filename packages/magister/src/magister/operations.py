"""Guarded operations behind the agent's tools.

Every check that matters lives here, not in a prompt: who may act (the chat
event's `sender_id`), in which session state, and with which values. The
agent picks the operation; identities, SHAs, branches, gate payloads and
human feedback come from the event, `magister.db` or Faber JSON.
Side effects with external visibility are journaled so a restart does not
repeat them.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
from dataclasses import dataclass
from typing import Any

from magister import plan_audit
from magister.adapters.base import (
    AdapterError,
    ChatAdapter,
    ChatEvent,
    ForgeAdapter,
    PullRequestDraft,
    Ticket,
    TrackerAdapter,
)
from magister.config import MagisterConfig
from magister.git import Git, GitError, RemoteChanged
from magister.sandbox import (
    FaberStatus,
    GateName,
    Sandbox,
    SandboxError,
)
from magister.store import Session, Status, Store, StoreError
from magister.workspace import Workspace
from pacta import (
    ContextBundle,
    ReviewComment,
    ReviewComments,
    ReviewResult,
)

COMMANDS = (
    "run",
    "approve",
    "reject",
    "abort",
    "retry",
    "resume",
    "replan",
    "resolve",
    "address-pr",
    "status",
    "diagnose",
    "help",
)
_TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_BDD = re.compile(r"^\s*(?:[-*]\s*)?(given|when|then)\b", re.I | re.M)
MAX_CHAT = 12_000
MAX_CONFLICT_DETAILS = 1500


class Denied(RuntimeError):
    """The request is not allowed; the message is safe to show the user."""


@dataclass
class Services:
    config: MagisterConfig
    workspace: Workspace
    store: Store
    sandbox: Sandbox
    git: Git
    chat: ChatAdapter
    tracker: TrackerAdapter
    forge: ForgeAdapter


def session_id_for(ticket_id: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", ticket_id.lower()).strip("-_")
    return (slug or "ticket")[:64]


def human_text(event: ChatEvent, ticket_id: str | None) -> str:
    """The sender's own words after the command and ticket id, verbatim."""
    rest = event.text.strip()
    for expected in (COMMANDS, (ticket_id,) if ticket_id else ()):
        head, _, tail = rest.partition(" ")
        if head.lower() in {e.lower() for e in expected if e}:
            rest = tail.strip()
    return rest


def _clip(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Magister:
    def __init__(self, services: Services) -> None:
        self.s = services
        # The agent may issue tool calls in parallel; operations must not
        # interleave (one sandbox, one journal).
        self.lock = threading.RLock()

    # ------------------------------------------------------------ helpers

    @property
    def cfg(self) -> MagisterConfig:
        return self.s.config

    def is_approver(self, event: ChatEvent) -> bool:
        return event.sender_id in self.cfg.approvers

    def _require_approver(self, event: ChatEvent, what: str) -> None:
        if not self.is_approver(event):
            raise Denied(f"{event.sender_name} is not allowed to {what}")

    def _check_ticket(self, ticket_id: str) -> str:
        if not _TICKET.fullmatch(ticket_id):
            raise Denied(f"invalid ticket id {ticket_id!r}")
        return ticket_id

    def resolve_ticket(self, event: ChatEvent, ticket_id: str | None) -> str:
        """The ticket of the event's thread wins over a model-given id."""
        for session in self.s.store.all():
            if session.thread_id and session.thread_id == event.thread_id:
                return session.ticket_id
        if not ticket_id:
            raise Denied("name the ticket, e.g. `@magister status PROJ-123`")
        return self._check_ticket(ticket_id)

    def _session(self, ticket_id: str) -> Session:
        session = self.s.store.get(ticket_id)
        if session is None:
            raise Denied(f"{ticket_id} has no session")
        return session

    def _require(self, session: Session, *statuses: Status) -> None:
        if session.status not in statuses:
            wanted = ", ".join(statuses)
            raise Denied(
                f"{session.ticket_id} is {session.status}; this needs {wanted}"
            )

    def post(self, session: Session, markdown: str) -> None:
        # Chat is best effort; the state is already recorded.
        with contextlib.suppress(AdapterError):
            self.s.chat.post(
                session.channel_id, session.thread_id, markdown[:MAX_CHAT]
            )

    def reply(self, event: ChatEvent, markdown: str) -> None:
        self.s.chat.post(event.channel_id, event.thread_id, markdown[:MAX_CHAT])

    def _journal(self, key: str, ticket_id: str) -> Any | None:
        found = self.s.store.operation(key)
        if found and found[0] == "done":
            return found[1] if found[1] is not None else True
        self.s.store.begin(key, ticket_id)
        return None

    def _write(self, ticket_id: str, name: str, text: str) -> str:
        return self.s.workspace.write(text, session_id_for(ticket_id), name)

    # -------------------------------------------------------- read-only

    def describe(self, ticket_id: str) -> dict[str, Any]:
        session = self.s.store.get(self._check_ticket(ticket_id))
        if session is None:
            return {"ticket_id": ticket_id, "session": None}
        status = (
            json.loads(session.last_status_json)
            if session.last_status_json
            else None
        )
        return {
            "ticket_id": ticket_id,
            "status": str(session.status),
            "pr_branch": session.pr_branch,
            "pr_url": session.pr_url,
            "auto_rejects": session.auto_rejects,
            "faber": status_brief(status) if status else None,
        }

    def fetch_ticket(self, ticket_id: str) -> dict[str, Any]:
        ticket = self.s.tracker.get_ticket(self._check_ticket(ticket_id))
        return {
            "ticket_id": ticket.ticket_id,
            "title": ticket.title,
            "url": ticket.url,
            "body": ticket.body,
            "acceptance_criteria": list(ticket.acceptance_criteria),
            "bdd_lines": len(_BDD.findall(ticket.body)),
            "already_has_session": self.s.store.get(ticket_id) is not None,
            "project_busy": _busy_text(self.s.store.active()),
        }

    # ------------------------------------------------------------ intake

    def reject_ticket(
        self, event: ChatEvent, ticket_id: str, missing: list[str]
    ) -> str:
        self._check_ticket(ticket_id)
        items = [_clip(m, 200) for m in missing if m.strip()][:10]
        if not items:
            raise Denied("list the missing pieces of the ticket")
        text = (
            f"**{ticket_id} is not ready for Faber.** Missing:\n"
            + "\n".join(f"- {m}" for m in items)
            + "\n\nUpdate the ticket, then run `@magister run "
            f"{ticket_id}` again."
        )
        self.reply(event, text)
        with contextlib.suppress(AdapterError):
            self.s.tracker.comment(ticket_id, text)
        return "rejected"

    def start(
        self, event: ChatEvent, ticket_id: str, restart: bool = False
    ) -> dict[str, Any]:
        self._require_approver(event, "start sessions")
        self._check_ticket(ticket_id)
        existing = self.s.store.get(ticket_id)
        if existing is not None and not (
            restart and existing.status in (Status.ABORTED, Status.FAILED)
        ):
            raise Denied(
                f"{ticket_id} already has a session ({existing.status}); "
                "only an aborted or failed one can be restarted with "
                "`run <ticket> --restart`"
            )
        busy = self.s.store.active()
        if busy is not None:
            raise Denied(f"project busy: {_busy_text(busy)}")
        ticket = self.s.tracker.get_ticket(ticket_id)
        if not ticket.acceptance_criteria and not _BDD.search(ticket.body):
            raise Denied(
                f"{ticket_id} has no acceptance criteria or Given/When/Then "
                "scenarios; it cannot be started"
            )
        session_id = session_id_for(ticket_id)
        if existing is not None:
            self.s.sandbox.reset(session_id)
            self.s.store.delete(ticket_id)
        branch = f"{self.cfg.project.pr_branch_prefix}/{session_id}"
        self.s.git.check_branch_name(branch)
        try:
            session = self.s.store.create(
                ticket_id, session_id, branch, event.channel_id, event.thread_id
            )
        except StoreError as error:
            raise Denied(str(error)) from None
        objective = self._write(ticket_id, "objective.md", _objective(ticket))
        self.post(session, f"Starting Faber for **{ticket_id}** …")
        with contextlib.suppress(AdapterError):
            self.s.tracker.transition(ticket_id, "in_progress")
        try:
            status = self.s.sandbox.start(session_id, objective)
        except SandboxError as error:
            self.s.store.update(ticket_id, status=Status.FAILED)
            self.post(session, f"Faber could not start: {_clip(str(error))}")
            raise Denied(f"faber failed to start: {error}") from None
        return self.record(ticket_id, status)

    # -------------------------------------------------------- faber

    def record(self, ticket_id: str, status: FaberStatus) -> dict[str, Any]:
        """Store a stop and report it; returns the brief for the agent."""
        document = status.model_dump(mode="json", by_alias=True)
        new = _status_for(status)
        fields: dict[str, Any] = {
            "status": new,
            "last_status_json": json.dumps(document),
        }
        if new is Status.PLAN_REVIEW and status.gate is not None:
            self.s.store.set_meta(
                f"plan:{ticket_id}", json.dumps(status.gate.payload)
            )
        session = self.s.store.update(ticket_id, **fields)
        brief = status_brief(document)
        # Code goes to the thread only, never into the agent's context.
        gate = status.gate
        payload = gate.payload if gate else {}
        code: list[str] = []
        if gate and gate.name == "merge_conflict":
            code = _hunk_lines(payload.get("hunks") or {})
        elif gate and gate.name == "conflict_resolution":
            code = _resolution_lines(payload)
        self.post(session, _stop_message(session, brief, code))
        if new is Status.ABORTED:
            with contextlib.suppress(AdapterError):
                self.s.tracker.comment(ticket_id, "Faber session aborted.")
        return {"ticket_id": ticket_id, "status": str(new), **brief}

    def _status(self, session: Session) -> FaberStatus:
        if not session.last_status_json:
            raise Denied(f"{session.ticket_id} has no Faber status yet")
        return FaberStatus.model_validate_json(session.last_status_json)

    def audit_plan(self, ticket_id: str) -> dict[str, Any]:
        session = self._session(ticket_id)
        self._require(session, Status.PLAN_REVIEW)
        gate = self._status(session).gate
        payload = gate.payload if gate else {}
        findings = plan_audit.audit(
            payload.get("plan"), payload.get("test_plans")
        )
        return {
            "findings": [f.__dict__ for f in findings],
            "auto_rejects_used": session.auto_rejects,
            "auto_rejects_left": max(
                0, self.cfg.limits.max_auto_rejects - session.auto_rejects
            ),
        }

    def auto_reject(self, event: ChatEvent, ticket_id: str) -> dict[str, Any]:
        """Reject on mechanical findings only; capped per session."""
        self._require_approver(event, "auto-reject plans")
        session = self._session(ticket_id)
        self._require(session, Status.PLAN_REVIEW)
        if session.auto_rejects >= self.cfg.limits.max_auto_rejects:
            raise Denied("auto-reject limit reached; ask a human approver")
        gate = self._status(session).gate
        payload = gate.payload if gate else {}
        findings = plan_audit.audit(
            payload.get("plan"), payload.get("test_plans")
        )
        if not findings:
            raise Denied("the plan has no mechanical defects")
        if gate is None or "reject" not in gate.allowed_actions:
            raise Denied("faber does not accept reject at this gate")
        feedback = self._write(
            ticket_id,
            f"auto-reject-{session.auto_rejects + 1}.md",
            plan_audit.feedback(findings),
        )
        self.s.store.update(ticket_id, auto_rejects=session.auto_rejects + 1)
        self.post(
            session,
            f"Plan auto-rejected ({session.auto_rejects + 1}/"
            f"{self.cfg.limits.max_auto_rejects}):\n"
            + "\n".join(f"- {_clip(f.message)}" for f in findings),
        )
        return self._dispatch(
            session, "task_approval", "reject", feedback_file=feedback
        )

    def present_plan(self, ticket_id: str) -> str:
        """Post the plan summary and ask the approvers to decide."""
        session = self._session(ticket_id)
        self._require(session, Status.PLAN_REVIEW)
        gate = self._status(session).gate
        payload = gate.payload if gate else {}
        self.post(session, _plan_message(session, payload))
        return "posted"

    def decide_plan(
        self, event: ChatEvent, ticket_id: str, action: str
    ) -> dict[str, Any]:
        self._require_approver(event, f"{action} plans")
        session = self._session(ticket_id)
        self._require(session, Status.PLAN_REVIEW)
        gate = self._status(session).gate
        allowed = gate.allowed_actions if gate else []
        if action not in allowed:
            raise Denied(f"{action} is not allowed here; allowed: {allowed}")
        feedback_file = None
        feedback = human_text(event, ticket_id)
        if action in ("reject", "retry"):
            if not feedback:
                raise Denied(f"`{action}` needs a reason after the command")
            feedback_file = self._write(ticket_id, "plan-feedback.md", feedback)
        self.post(session, f"{event.sender_name}: {action} → Faber …")
        result = self._dispatch(
            session, "task_approval", action, feedback_file=feedback_file
        )
        if action == "reject":
            self.s.store.update(ticket_id, auto_rejects=0)
        return result

    def resume_blocked(
        self,
        event: ChatEvent,
        ticket_id: str,
        action: str,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_approver(event, f"{action} blocked tasks")
        session = self._session(ticket_id)
        self._require(session, Status.BLOCKED, Status.ENVIRONMENT)
        gate = self._status(session).gate
        if gate and gate.name == "merge_conflict" and action == "resume":
            # A paused step, not a task; Faber refuses a real conflict.
            self.post(session, f"{event.sender_name}: resume → Faber …")
            return self._dispatch(session, "merge_conflict", "resume")
        if gate and gate.name == "merge_conflict" and action == "replan":
            if "replan" not in gate.allowed_actions:
                raise Denied(
                    "replan is only possible when setup failed; allowed: "
                    f"{', '.join(gate.allowed_actions)}"
                )
            instructions = human_text(event, ticket_id)
            if not instructions:
                raise Denied("`replan` needs instructions after the command")
            feedback_file = self._write(
                ticket_id, "setup-replan.md", instructions
            )
            self.post(session, f"{event.sender_name}: replan → Faber …")
            return self._dispatch(
                session,
                "merge_conflict",
                "replan",
                feedback_file=feedback_file,
            )
        blocked = self._status(session).blocked
        if task_id is None and len(blocked) == 1:
            task_id = blocked[0].task_id
        entry = next((b for b in blocked if b.task_id == task_id), None)
        if entry is None:
            ids = ", ".join(b.task_id for b in blocked) or "none"
            raise Denied(f"name the blocked task (blocked: {ids})")
        if action not in entry.allowed_actions:
            raise Denied(
                f"{action} is not allowed for {entry.task_id}; allowed: "
                f"{', '.join(entry.allowed_actions)}"
            )
        guidance = human_text(event, ticket_id)
        if guidance.split(" ", 1)[0] == entry.task_id:
            guidance = guidance.partition(" ")[2].strip()
        feedback_file = (
            self._write(ticket_id, f"guidance-{entry.task_id}.md", guidance)
            if guidance and action in ("retry", "replan")
            else None
        )
        self.post(
            session,
            f"{event.sender_name}: {action} {entry.task_id} → Faber …",
        )
        return self._dispatch(
            session,
            "blocked",
            action,
            feedback_file=feedback_file,
            task_id=entry.task_id,
        )

    def _dispatch(
        self,
        session: Session,
        gate: GateName,
        action: str,
        *,
        feedback_file: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Hand a gate decision to Faber and record where it stopped."""
        # Faber may accept the decision and Magister die before `record`:
        # a running session makes `recover` ask Faber where it stopped
        # instead of offering the stale gate again.
        self.s.store.update(session.ticket_id, status=Status.RUNNING)
        try:
            status = self.s.sandbox.decide(
                session.session_id,
                gate,
                action,
                feedback_file=feedback_file,
                task_id=task_id,
            )
        except SandboxError as error:
            with contextlib.suppress(SandboxError):
                current = self.s.sandbox.status(session.session_id)
                if current is not None:
                    self.record(session.ticket_id, current)
            raise Denied(f"faber {action} failed: {error}") from None
        return self.record(session.ticket_id, status)

    def resolve_conflict(
        self, event: ChatEvent, ticket_id: str
    ) -> dict[str, Any]:
        """Ask Faber's agent to propose a fix for the pending conflict."""
        self._require_approver(event, "resolve conflicts")
        session = self._session(ticket_id)
        self._require(session, Status.BLOCKED)
        gate = self._status(session).gate
        if gate is None or "resolve" not in gate.allowed_actions:
            raise Denied("faber cannot resolve this; see the last report")
        guidance = human_text(event, ticket_id)
        feedback_file = (
            self._write(ticket_id, "conflict-guidance.md", guidance)
            if guidance
            else None
        )
        self.post(session, f"{event.sender_name}: resolve → Faber …")
        return self._dispatch(
            session,
            "merge_conflict",
            "resolve",
            feedback_file=feedback_file,
        )

    def decide_resolution(
        self, event: ChatEvent, ticket_id: str, action: str
    ) -> dict[str, Any]:
        self._require_approver(event, f"{action} resolutions")
        session = self._session(ticket_id)
        self._require(session, Status.CONFLICT_REVIEW)
        gate = self._status(session).gate
        allowed = gate.allowed_actions if gate else []
        if action not in allowed:
            raise Denied(f"{action} is not allowed here; allowed: {allowed}")
        feedback_file = None
        if action == "reject":
            feedback = human_text(event, ticket_id)
            if not feedback:
                raise Denied("`reject` needs a reason after the command")
            feedback_file = self._write(
                ticket_id, "conflict-feedback.md", feedback
            )
        self.post(session, f"{event.sender_name}: {action} → Faber …")
        return self._dispatch(
            session,
            "conflict_resolution",
            action,
            feedback_file=feedback_file,
        )

    def abort(self, event: ChatEvent, ticket_id: str) -> dict[str, Any]:
        """Abort at a gate, or abort every blocked task."""
        self._require_approver(event, "abort sessions")
        session = self._session(ticket_id)
        if session.status is Status.PLAN_REVIEW:
            return self.decide_plan(event, ticket_id, "abort")
        if session.status is Status.CONFLICT_REVIEW:
            return self.decide_resolution(event, ticket_id, "abort")
        self._require(session, Status.BLOCKED, Status.ENVIRONMENT)
        gate = self._status(session).gate
        # These gates have no blocked tasks: abort answers the gate itself.
        if gate and gate.name in ("merge_conflict", "verification"):
            self.post(session, f"{event.sender_name}: abort → Faber …")
            return self._dispatch(session, gate.name, "abort")
        result: dict[str, Any] = {}
        for _ in range(10):
            current = self._session(ticket_id)
            if current.status not in (Status.BLOCKED, Status.ENVIRONMENT):
                break
            blocked = self._status(current).blocked
            if not blocked:
                break
            result = self.resume_blocked(
                event, ticket_id, "abort", blocked[0].task_id
            )
        return result

    def diagnose(self, ticket_id: str) -> dict[str, Any]:
        session = self._session(ticket_id)
        report = self.s.sandbox.doctor(session.session_id)
        findings = [
            {
                "severity": f.severity,
                "rule": f.rule,
                "task": f.task_id,
                "title": _clip(f.title or "", 200),
                "fix": _clip(f.remedy or "", 300),
            }
            for f in report.findings[:12]
        ]
        lines = [f"**Diagnosis for {ticket_id}** (phase {report.phase})"]
        lines += [
            f"- {f['severity']} `{f['rule']}`"
            + (f" [{f['task']}]" if f["task"] else "")
            + f": {f['title']} — {f['fix']}"
            for f in findings
        ] or ["- No problems found."]
        self.post(session, "\n".join(lines))
        return {
            "findings": findings,
            "tasks": [t.model_dump() for t in report.tasks],
        }

    # ------------------------------------------------------ integration

    def finalize_integration(
        self, event: ChatEvent, ticket_id: str
    ) -> dict[str, Any]:
        self._require_approver(event, "finalize integration")
        session = self._session(ticket_id)
        self._require(session, Status.INTEGRATION, Status.PR_OPEN)
        status = self._status(session)
        if status.stop == "gate":
            integration = status.integration
            verified = integration.verified_commit if integration else None
            if not verified:
                raise Denied("the integration gate has no verified commit")
            key = f"{ticket_id}:approve-integration:{verified}"
            if self._journal(key, ticket_id) is None:
                status = self.s.sandbox.decide(
                    session.session_id, "integration", "approve"
                )
                self.s.store.update(
                    ticket_id,
                    last_status_json=json.dumps(
                        status.model_dump(mode="json", by_alias=True)
                    ),
                )
                self.s.store.finish(key)
            status = self._status(self._session(ticket_id))
        if status.stop != "finished" or status.integration is None:
            return self.record(ticket_id, status)
        verified = status.integration.verified_commit
        if not verified:
            raise Denied("faber finished without a verified commit")
        branch = session.pr_branch
        key = f"{ticket_id}:push:{verified}"
        if self._journal(key, ticket_id) is None:
            try:
                self.s.git.push_sha(verified, branch)
            except GitError as error:
                self.post(session, f"Push failed: {_clip(str(error))}")
                raise Denied(f"push failed: {error}") from None
            self.s.store.finish(key)
        ticket = self.s.tracker.get_ticket(ticket_id)
        pr = self.s.forge.find_pr(branch)
        if pr is None:
            pr = self.s.forge.create_pr(
                PullRequestDraft(
                    branch=branch,
                    base=self.cfg.project.base_branch,
                    title=f"{ticket_id}: {ticket.title}"[:250],
                    body=_pr_body(ticket, status),
                )
            )
        session = self.s.store.update(
            ticket_id, pr_url=pr.url, pr_number=pr.number
        )
        key = f"{ticket_id}:tracker-pr:{pr.number}"
        if self._journal(key, ticket_id) is None:
            try:
                self.s.tracker.attach_link(
                    ticket_id, pr.url, f"PR #{pr.number}"
                )
                self.s.tracker.transition(ticket_id, "in_review")
            except AdapterError:
                pass
            self.s.store.finish(key)
        bundle = self._bundle(session, ticket, status, verified)
        self.s.store.update(
            ticket_id, context_bundle_json=bundle.model_dump_json()
        )
        key = f"{ticket_id}:gc:{verified}"
        if self._journal(key, ticket_id) is None:
            try:
                self.s.sandbox.gc()
            except SandboxError as error:
                self.post(session, f"`faber gc` failed: {_clip(str(error))}")
            self.s.store.finish(key)
        session = self.s.store.update(ticket_id, status=Status.PR_OPEN)
        self.post(
            session,
            f"**{ticket_id}**: PR opened: {pr.url} (commit `{verified[:12]}`).",
        )
        return {"ticket_id": ticket_id, "status": "pr_open", "pr_url": pr.url}

    def _bundle(
        self,
        session: Session,
        ticket: Ticket,
        status: FaberStatus,
        verified: str,
    ) -> ContextBundle:
        raw = self.s.store.meta(f"plan:{session.ticket_id}")
        payload = json.loads(raw) if raw else {}
        doc = self.s.git.show(verified, "docs/architecture.md") or ""
        return ContextBundle(
            ticket_id=session.ticket_id,
            session_id=session.session_id,
            pr_branch=session.pr_branch,
            verified_commit=verified,
            objective=(status.objective or _objective(ticket))[:65_536],
            architecture_plan=payload.get("plan") or {},
            test_plans=payload.get("test_plans") or [],
            architecture_doc=doc[: 256 * 1024],
        )

    # -------------------------------------------------------- PR review

    def address_pr(self, event: ChatEvent, ticket_id: str) -> dict[str, Any]:
        self._require_approver(event, "address PR reviews")
        session = self._session(ticket_id)
        self._require(session, Status.PR_OPEN)
        if session.pr_number is None or not session.context_bundle_json:
            raise Denied(f"{ticket_id} has no PR or context bundle")
        pr = self.s.forge.get_pr(session.pr_number)
        if pr.state != "open":
            raise Denied(f"PR #{pr.number} is {pr.state}")
        head = self.s.git.sync_local_branch(session.pr_branch)
        if head != pr.head_sha:
            raise Denied("the PR head and the pushed branch disagree; retry")
        authors = set(self.cfg.review_authors)
        comments = [
            c
            for c in self.s.forge.review_comments(pr.number)
            if c.author in authors and not c.outdated
        ]
        if not comments:
            self.post(
                session, f"No unresolved review comments on PR #{pr.number}."
            )
            return {"status": "nothing_to_do"}
        review = ReviewComments(
            pr_url=pr.url,
            base_commit=head,
            comments=[
                ReviewComment(
                    comment_id=c.comment_id,
                    author=c.author,
                    path=c.path,
                    line=c.line,
                    diff_hunk=c.diff_hunk[:65_536],
                    body=c.body[:65_536],
                )
                for c in comments[:100]
            ],
        )
        context_file = self._write(
            ticket_id, "context_bundle.json", session.context_bundle_json
        )
        comments_file = self._write(
            ticket_id, "review_comments.json", review.model_dump_json()
        )
        pending = _review_key(ticket_id)
        self.s.store.set_meta(pending, json.dumps({"base": head}))
        self.s.store.update(ticket_id, status=Status.ADDRESSING)
        self.post(
            session,
            f"Addressing {len(review.comments)} review comment(s) "
            "with `faber review-fix` …",
        )
        try:
            result = self.s.sandbox.review_fix(
                session.pr_branch,
                context_file,
                comments_file,
                session_id=session.session_id,
            )
            result.check_against(review)
            self._check_review_fix(session, head, result)
            # review-fix already moved the local branch: keep the validated
            # result so `recover` can finish this exact push after a crash.
            self.s.store.set_meta(
                pending,
                json.dumps(
                    {"base": head, "result": result.model_dump(mode="json")}
                ),
            )
            pushed = self._push_review_fix(session, result)
        except (SandboxError, GitError, ValueError) as error:
            self.s.store.delete_meta(pending)
            self.s.store.update(ticket_id, status=Status.PR_OPEN)
            self.post(session, f"Review fix failed: {_clip(str(error))}")
            raise Denied(f"review fix failed: {error}") from None
        self._finish_review_fix(session, result, pushed)
        return {
            "status": result.status,
            "commit": result.commit_sha,
            "pushed": pushed,
            "addressed": result.addressed_comment_ids,
            "unresolved": [c.model_dump() for c in result.unresolved_comments],
        }

    def _check_review_fix(
        self, session: Session, head: str, result: ReviewResult
    ) -> None:
        sha = result.commit_sha
        if sha is None:
            return
        git = self.s.git
        if not git.commit_exists(sha) or git.parents(sha) != [head]:
            raise ValueError(
                "review-fix's commit does not build on the PR head"
            )
        if git.local_head(session.pr_branch) != sha:
            raise ValueError("the branch does not point to review-fix's commit")
        bad = [
            p
            for p in git.changed_files(head, sha)
            if plan_audit.is_protected(p)
        ]
        if bad:
            raise ValueError(f"review-fix changed human-owned files: {bad}")

    def _push_review_fix(self, session: Session, result: ReviewResult) -> bool:
        sha = result.commit_sha
        if sha is None:
            return False
        key = f"{session.ticket_id}:push:{sha}"
        if self._journal(key, session.ticket_id) is None:
            try:
                self.s.git.push_sha(sha, session.pr_branch)
            except RemoteChanged:
                raise
            except GitError as error:
                # Delivery is uncertain. Recovery retries the same SHA.
                message = f"Review push pending recovery: {_clip(str(error))}"
                self.post(session, message)
                raise Denied(message) from None
            self.s.store.finish(key)
        return True

    def _finish_review_fix(
        self,
        session: Session,
        result: ReviewResult,
        pushed: bool,
        note: str = "",
    ) -> None:
        self.s.store.delete_meta(_review_key(session.ticket_id))
        session = self.s.store.update(session.ticket_id, status=Status.PR_OPEN)
        message = _review_fix_message(result, pushed)
        self.post(session, note + message)
        if pushed and session.pr_number is not None:
            with contextlib.suppress(AdapterError):
                self.s.forge.comment_pr(session.pr_number, message)

    def _recover_review_fix(self, session: Session) -> str:
        """Finish a validated push, or say why a retry cannot succeed."""
        ticket_id = session.ticket_id
        raw = self.s.store.meta(_review_key(ticket_id))
        pending = json.loads(raw) if raw else {}
        note = "Magister restarted during a review fix"
        try:
            base = pending.get("base") or self.s.git.remote_head(
                session.pr_branch
            )
            if base and "result" in pending:
                result = ReviewResult.model_validate(pending["result"])
                self._check_review_fix(session, base, result)
                pushed = self._push_review_fix(session, result)
                self._finish_review_fix(session, result, pushed, f"{note}.\n")
                return f"{ticket_id}: review fix completed"
            local = self.s.git.local_head(session.pr_branch)
            if base is None or local not in (base, None):
                raise GitError(
                    f"local {session.pr_branch} holds a commit Magister "
                    "never validated"
                )
        except Denied as error:
            return f"{ticket_id}: {error}"
        except (GitError, ValueError) as error:
            self.s.store.delete_meta(_review_key(ticket_id))
            session = self.s.store.update(ticket_id, status=Status.PR_OPEN)
            self.post(
                session,
                f"{note} and cannot finish it: {_clip(str(error))}. "
                f"Reconcile `{session.pr_branch}` with origin by hand "
                "before running `address-pr` again.",
            )
            return f"{ticket_id}: review fix needs manual reconciliation"
        self.s.store.delete_meta(_review_key(ticket_id))
        session = self.s.store.update(ticket_id, status=Status.PR_OPEN)
        self.post(
            session,
            f"{note}; run `@magister address-pr {ticket_id}` again.",
        )
        return f"{ticket_id}: review fix interrupted"

    # ---------------------------------------------------------- recovery

    def recover(self) -> list[str]:
        """Settle sessions a crash left mid-operation."""
        notes: list[str] = []
        for session in self.s.store.all():
            if session.status is Status.ADDRESSING:
                notes.append(self._recover_review_fix(session))
            elif session.status is Status.RUNNING:
                try:
                    status = self.s.sandbox.resume(session.session_id)
                except SandboxError as error:
                    notes.append(f"{session.ticket_id}: {error}")
                    continue
                self.record(session.ticket_id, status)
                notes.append(f"{session.ticket_id}: resumed")
        return notes


# ------------------------------------------------------------- rendering


def _objective(ticket: Ticket) -> str:
    # Verbatim: Magister never drafts or rewrites the objective.
    return f"{ticket.title}\n\n{ticket.body}".strip() + "\n"


def _review_key(ticket_id: str) -> str:
    return f"review-fix:{ticket_id}"


def _busy_text(session: Session | None) -> str | None:
    if session is None:
        return None
    return f"{session.ticket_id} is {session.status}"


def _status_for(status: FaberStatus) -> Status:
    if status.stop == "gate" and status.gate is not None:
        if status.gate.name == "task_approval":
            return Status.PLAN_REVIEW
        if status.gate.name == "integration":
            return Status.INTEGRATION
        if status.gate.name == "conflict_resolution":
            return Status.CONFLICT_REVIEW
        return Status.BLOCKED
    return {
        "blocked": Status.BLOCKED,
        "environment": Status.ENVIRONMENT,
        "aborted": Status.ABORTED,
        "finished": Status.INTEGRATION,
        "running": Status.RUNNING,
    }[status.stop]


def status_brief(document: dict[str, Any]) -> dict[str, Any]:
    """The parts of a status document fit for chat and the agent."""
    gate = document.get("gate") or {}
    return {
        "stop": document.get("stop"),
        "phase": document.get("phase"),
        "gate": gate.get("name"),
        "allowed_actions": gate.get("allowed_actions", []),
        "conflict": _conflict_brief(gate),
        "error": _error_brief(str(document.get("error") or "")),
        "blocked": [
            {
                "task_id": b.get("task_id"),
                "recovery": b.get("recovery"),
                "allowed_actions": b.get("allowed_actions", []),
                "reason": _clip(str(b.get("reason", ""))),
            }
            for b in document.get("blocked") or []
        ],
        "tasks": [
            {"id": t.get("id"), "status": t.get("status")}
            for t in document.get("tasks") or []
        ],
        "cost_usd": round(
            float((document.get("usage") or {}).get("cost_usd", 0)), 4
        ),
    }


def _error_brief(error: str) -> str:
    error = error.strip()
    if len(error) <= MAX_CONFLICT_DETAILS:
        return error
    return f"{error[:500]}\n…\n{error[-(MAX_CONFLICT_DETAILS - 503) :]}"


def _conflict_brief(gate: dict[str, Any]) -> dict[str, Any] | None:
    # Only this gate: the verification payload's details are test output.
    if gate.get("name") != "merge_conflict":
        return None
    payload = gate.get("payload") or {}
    details = str(payload.get("details") or "").strip()
    kind = str(payload.get("kind") or "")
    if len(details) > MAX_CONFLICT_DETAILS:
        # A paused step's details are test output: the errors are at its end.
        details = (
            "…" + details[-(MAX_CONFLICT_DETAILS - 1) :]
            if kind == "verification_paused"
            else details[: MAX_CONFLICT_DETAILS - 1] + "…"
        )
    return {
        "task_id": str(payload.get("task_id") or ""),
        "kind": kind,
        "files": [_clip(str(f), 200) for f in payload.get("files") or []][:20],
        "details": details,
    }


def _conflict_lines(conflict: dict[str, Any]) -> list[str]:
    lines = []
    if conflict["kind"]:
        lines.append(f"Cause: `{conflict['kind']}`")
    if conflict["task_id"]:
        lines.append(f"Task: `{conflict['task_id']}`")
    if conflict["files"]:
        lines.append("Files:")
        lines += [f"- `{f}`" for f in conflict["files"]]
    if conflict["details"]:
        lines += _fenced(conflict["details"])
    return lines


def _fenced(text: str) -> list[str]:
    # Sandbox text must not format or mention anyone in chat.
    return ["```", text.replace("```", "'''"), "```"]


def _hunk_lines(hunks: dict[str, Any]) -> list[str]:
    lines = []
    for path, hunk in list(hunks.items())[:5]:
        lines.append(f"Conflict in `{_clip(str(path), 200)}`:")
        lines += _fenced(str(hunk)[:1200])
    return lines


def _resolution_lines(payload: dict[str, Any]) -> list[str]:
    lines = [
        f"Proposed resolution for `{payload.get('task_id', '')}` "
        f"({payload.get('kind', '')}); unit tests: "
        f"{payload.get('outcome') or 'not run'}"
    ]
    lines += [f"- {_clip(str(p))}" for p in payload.get("problems") or []]
    diff = str(payload.get("diff") or "")
    if diff:
        lines += _fenced(diff)
    return lines


def _stop_message(
    session: Session, brief: dict[str, Any], code: list[str]
) -> str:
    head = f"**{session.ticket_id}** — Faber stopped: `{brief['stop']}`"
    if brief["gate"]:
        head += f" at `{brief['gate']}`"
    lines = [head]
    if brief["error"]:
        lines += _fenced(brief["error"])
    if brief["tasks"]:
        lines.append(
            "Tasks: "
            + ", ".join(f"{t['id']} ({t['status']})" for t in brief["tasks"])
        )
    for b in brief["blocked"]:
        lines.append(
            f"- blocked `{b['task_id']}` "
            f"({b['recovery'] or 'retries exhausted'}): {b['reason']} — "
            f"actions: {', '.join(b['allowed_actions'])}"
        )
    if brief["conflict"]:
        lines += _conflict_lines(brief["conflict"])
    lines += code
    if brief["gate"] == "merge_conflict":
        kind = (brief["conflict"] or {}).get("kind")
        if "replan" in brief["allowed_actions"]:
            lines.append(
                "Setup failed: the test run could not judge the plan's stubs "
                "(details above). Approvers: reply `replan <instructions>` "
                "to have the architect revise the plan, `resume` to run "
                "setup again unchanged (only for a transient failure) or "
                "`abort`. If the error is already on the base branch (not "
                "caused by the plan), `replan` cannot help: reply `abort`, "
                "get the fix committed to the base branch, then run "
                f"`run {session.ticket_id} --restart`."
            )
        elif kind in ("verification_paused", "agent_interrupted"):
            resume = "resume" in brief["allowed_actions"]
            lines.append(
                "Faber paused a step; this is not a merge conflict. Approvers: "
                + ("fix the cause, then reply `resume`, or " if resume else "")
                + "reply `abort`."
            )
        else:
            resolve = "resolve" in brief["allowed_actions"]
            lines.append(
                "Approvers: reply "
                + ("`resolve [instructions]` or " if resolve else "")
                + "`abort`. Fixing it by hand needs an interactive "
                "`faber run` in the sandbox."
            )
    elif brief["gate"] == "verification":
        lines.append(
            "Fixing this needs an interactive `faber run` in the sandbox; "
            "approvers can reply `abort`."
        )
    elif brief["gate"] == "conflict_resolution":
        replies = {
            "approve": "`approve`",
            "reject": "`reject <reason>`",
            "abort": "`abort`",
        }
        options = [replies[a] for a in brief["allowed_actions"] if a in replies]
        lines.append(f"Approvers: reply {', '.join(options)}.")
    lines.append(f"Cost so far: ${brief['cost_usd']}")
    return "\n".join(lines)


def _plan_message(session: Session, payload: dict[str, Any]) -> str:
    plan = payload.get("plan") or {}
    tests = {
        str(p.get("task_id")): len(p.get("cases") or [])
        for p in payload.get("test_plans") or []
        if isinstance(p, dict)
    }
    lines = [
        f"**{session.ticket_id} — plan ready for review**",
        _clip(str(plan.get("overview", "")), 600),
        "",
    ]
    for task in plan.get("tasks") or []:
        tid = str(task.get("task_id"))
        deps = ", ".join(task.get("depends_on") or []) or "-"
        lines.append(
            f"- `{tid}` {_clip(str(task.get('title', '')), 120)} — modules: "
            f"{', '.join(task.get('mutates_modules') or [])}; tests: "
            f"{tests.get(tid, 0)} cases; after: {deps}"
        )
    diagnostics = _clip(str(payload.get("plan_diagnostics") or ""), 400)
    if diagnostics:
        lines += ["", f"Diagnostics: {diagnostics}"]
    lines += [
        "",
        "Approvers: reply `approve`, `reject <reason>` or `abort` in this "
        "thread.",
    ]
    return "\n".join(lines)


def _pr_body(ticket: Ticket, status: FaberStatus) -> str:
    tasks = "\n".join(f"- `{t.id}`: {t.status}" for t in status.tasks)
    return (
        f"Implements [{ticket.ticket_id}]({ticket.url}): {ticket.title}\n\n"
        f"Built by Faber (TDD, reviewed per task).\n\n{tasks}\n"
    )


def _review_fix_message(result: ReviewResult, pushed: bool) -> str:
    lines = [f"**Review fix: {result.status}**"]
    if result.summary:
        lines.append(_clip(result.summary, 1000))
    if result.addressed_comment_ids:
        lines.append("Addressed: " + ", ".join(result.addressed_comment_ids))
    for item in result.unresolved_comments:
        lines.append(f"- unresolved `{item.comment_id}`: {_clip(item.reason)}")
    if pushed and result.commit_sha:
        lines.append(f"Pushed `{result.commit_sha[:12]}`.")
    lines.append(f"Cost: ${round(result.usage.cost_usd, 4)}")
    return "\n".join(lines)
