"""In-memory chat/tracker/forge/sandbox stand-ins for the core tests."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from magister.adapters.base import (
    ChatEvent,
    ForgeComment,
    PullRequest,
    PullRequestDraft,
    Ticket,
)
from magister.sandbox import FaberStatus
from pacta import ReviewResult

APPROVER = "u-alice"
STRANGER = "u-mallory"

READY_BODY = (
    "Export invoices as CSV.\n\n"
    "## Acceptance criteria\n"
    "- An empty invoice list exports only the header row\n"
)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
            "HOME": str(cwd),
            "PATH": "/usr/bin:/bin",
        },
    ).stdout.strip()


def commit_file(repo: Path, rel: str, text: str, message: str) -> str:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@dataclass
class FakeChat:
    events: list[ChatEvent] = field(default_factory=list)
    posts: list[tuple[str, str, str]] = field(default_factory=list)
    position: str = ""

    def poll(self) -> list[ChatEvent]:
        events, self.events = self.events, []
        if events:
            self.position = events[-1].event_id
        return events

    def post(self, channel_id: str, thread_id: str, markdown: str) -> str:
        self.posts.append((channel_id, thread_id, markdown))
        return f"p{len(self.posts)}"

    @property
    def cursor(self) -> str:
        return self.position

    def text(self) -> str:
        return "\n".join(p[2] for p in self.posts)


@dataclass
class FakeTracker:
    tickets: dict[str, Ticket] = field(default_factory=dict)
    comments: list[tuple[str, str]] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)
    transitions: list[tuple[str, str]] = field(default_factory=list)

    def add(self, ticket_id: str, body: str = READY_BODY) -> Ticket:
        from magister.adapters.base import Ticket as T

        criteria = tuple(
            line[2:].strip()
            for line in body.splitlines()
            if line.startswith("- ")
        )
        ticket = T(
            ticket_id=ticket_id,
            title="Invoice CSV export",
            body=body,
            url=f"https://tracker.example/{ticket_id}",
            acceptance_criteria=criteria if "Acceptance" in body else (),
        )
        self.tickets[ticket_id] = ticket
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket:
        return self.tickets[ticket_id]

    def comment(self, ticket_id: str, markdown: str) -> None:
        self.comments.append((ticket_id, markdown))

    def attach_link(self, ticket_id: str, url: str, title: str) -> None:
        self.links.append((ticket_id, url))

    def transition(self, ticket_id: str, state: str) -> None:
        self.transitions.append((ticket_id, state))


@dataclass
class FakeForge:
    origin: Path
    prs: list[PullRequest] = field(default_factory=list)
    drafts: list[PullRequestDraft] = field(default_factory=list)
    comments: list[ForgeComment] = field(default_factory=list)
    pr_comments: list[str] = field(default_factory=list)

    def _head(self, branch: str) -> str:
        return git(self.origin, "rev-parse", f"refs/heads/{branch}")

    def find_pr(self, branch: str) -> PullRequest | None:
        for pr in self.prs:
            if pr.head_branch == branch and pr.state == "open":
                return self.get_pr(pr.number)
        return None

    def create_pr(self, draft: PullRequestDraft) -> PullRequest:
        self.drafts.append(draft)
        number = len(self.prs) + 1
        pr = PullRequest(
            number=number,
            url=f"https://forge.example/pulls/{number}",
            head_branch=draft.branch,
            head_sha=self._head(draft.branch),
            state="open",
        )
        self.prs.append(pr)
        return pr

    def update_pr(self, number: int, draft: PullRequestDraft) -> PullRequest:
        return self.get_pr(number)

    def get_pr(self, number: int) -> PullRequest:
        pr = self.prs[number - 1]
        return PullRequest(
            number=pr.number,
            url=pr.url,
            head_branch=pr.head_branch,
            head_sha=self._head(pr.head_branch),
            state=pr.state,
        )

    def review_comments(self, number: int) -> list[ForgeComment]:
        return list(self.comments)

    def comment_pr(self, number: int, markdown: str) -> None:
        self.pr_comments.append(markdown)


def plan_payload(*, overlap: bool = False) -> dict[str, Any]:
    second_module = "src/billing/export.py" if overlap else "src/billing/fmt.py"
    return {
        "plan": {
            "overview": "Two tasks",
            "contracts": [],
            "tasks": [
                {
                    "task_id": "t-export",
                    "title": "Export",
                    "description": "Write rows",
                    "mutates_modules": ["src/billing/export.py"],
                    "test_files": ["tests/test_export.py"],
                    "depends_on": [],
                },
                {
                    "task_id": "t-fmt",
                    "title": "Format",
                    "description": "Format money",
                    "mutates_modules": [second_module],
                    "test_files": ["tests/test_fmt.py"],
                    "depends_on": [],
                },
            ],
        },
        "test_plans": [
            {"task_id": "t-export", "cases": [{"case_id": "T1-a"}]},
            {"task_id": "t-fmt", "cases": [{"case_id": "T2-a"}]},
        ],
        "plan_diagnostics": "",
    }


def status(
    session_id: str,
    stop: str,
    *,
    gate: str | None = None,
    payload: dict[str, Any] | None = None,
    verified: str | None = None,
    blocked: list[dict[str, Any]] | None = None,
) -> FaberStatus:
    actions = {
        "task_approval": ["approve", "reject", "abort"],
        "integration": ["approve", "abort"],
    }
    document: dict[str, Any] = {
        "schema": 1,
        "session_id": session_id,
        "objective": "Invoice CSV export\n\n" + READY_BODY,
        "phase": "executing",
        "active_node": "",
        "stop": stop,
        "gate": (
            {
                "name": gate,
                "allowed_actions": actions.get(gate, []),
                "headless": True,
                "payload": payload or {},
            }
            if gate
            else None
        ),
        "blocked": blocked or [],
        "integration": (
            {"branch": "faber/x", "verified_commit": verified, "merged": []}
            if verified
            else None
        ),
        "tasks": [{"id": "t-export", "status": "completed"}],
        "usage": {"cost_usd": 0.5},
    }
    return FaberStatus.model_validate(document)


@dataclass
class FakeSandbox:
    """Scripted `faber` and `faber review-fix`: each call pops the next answer."""

    repo: Path
    starts: list[tuple[str, str]] = field(default_factory=list)
    decisions: list[tuple[str, str, str, str | None, str | None]] = field(
        default_factory=list
    )
    answers: list[FaberStatus] = field(default_factory=list)
    review_fix_calls: list[tuple[str, str, str]] = field(default_factory=list)
    review_fix_answer: Any = None
    gc_calls: int = 0
    resets: list[str] = field(default_factory=list)
    feedback: list[str] = field(default_factory=list)
    current: FaberStatus | None = None

    def _next(self) -> FaberStatus:
        return self.answers.pop(0)

    def start(self, session_id: str, objective_file: str) -> FaberStatus:
        self.starts.append(
            (session_id, (self.repo / objective_file).read_text())
        )
        return self._next()

    def resume(self, session_id: str) -> FaberStatus:
        return self._next()

    def decide(
        self,
        session_id: str,
        gate: str,
        action: str,
        *,
        feedback_file: str | None = None,
        task_id: str | None = None,
    ) -> FaberStatus:
        self.decisions.append(
            (session_id, gate, action, feedback_file, task_id)
        )
        if feedback_file:
            self.feedback.append((self.repo / feedback_file).read_text())
        return self._next()

    def status(self, session_id: str) -> FaberStatus | None:
        return self.current

    def doctor(self, session_id: str) -> Any:
        from magister.sandbox import DoctorReport

        return DoctorReport.model_validate(
            {
                "schema": 1,
                "session_id": session_id,
                "phase": "executing",
                "findings": [
                    {
                        "rule": "stuck-retries",
                        "severity": "error",
                        "task_id": "t-export",
                        "title": "Retries exhausted",
                        "remedy": "Retry with guidance",
                    }
                ],
                "tasks": [{"id": "t-export", "status": "blocked"}],
            }
        )

    def gc(self) -> None:
        self.gc_calls += 1

    def reset(self, session_id: str) -> None:
        self.resets.append(session_id)

    def review_fix(
        self,
        branch: str,
        context_file: str,
        comments_file: str,
        session_id: str | None = None,
    ) -> ReviewResult:
        self.review_fix_calls.append((branch, context_file, comments_file))
        answer = self.review_fix_answer
        return answer(self.repo, branch) if callable(answer) else answer
