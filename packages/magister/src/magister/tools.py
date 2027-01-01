"""The agent's tools, bound to one chat event.

Tools are built per event, so the acting identity is the event's
`sender_id` captured here; no tool takes a user, SHA, branch or path from
the model. Failures come back as short text the agent can relay.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.tools import BaseTool, StructuredTool

from magister.adapters.base import AdapterError, ChatEvent
from magister.git import GitError
from magister.operations import Denied, Magister
from magister.sandbox import SandboxError
from magister.store import StoreError

MAX_RESULT = 8000


def _safe(fn: Callable[..., Any], lock: Any) -> Callable[..., str]:
    # `wraps` keeps the signature, which is the tool's argument schema.
    @functools.wraps(fn)
    def wrapper(**kwargs: Any) -> str:
        try:
            with lock:
                result = fn(**kwargs)
        except Denied as error:
            return f"DENIED: {error}"
        except (AdapterError, SandboxError, GitError, StoreError) as error:
            return f"ERROR: {str(error)[:500]}"
        text = result if isinstance(result, str) else json.dumps(result)
        return text[:MAX_RESULT]

    return wrapper


def build_tools(magister: Magister, event: ChatEvent) -> list[BaseTool]:
    def ticket(ticket_id: str | None) -> str:
        return magister.resolve_ticket(event, ticket_id)

    def get_request() -> dict[str, Any]:
        """The chat message being handled: sender, whether they are an
        approver, the text, and the ticket of this thread if any."""
        try:
            thread_ticket = magister.resolve_ticket(event, None)
        except Denied:
            thread_ticket = None
        return {
            "sender": event.sender_name,
            "is_approver": magister.is_approver(event),
            "text": event.text,
            "thread_ticket": thread_ticket,
        }

    def session_status(ticket_id: str | None = None) -> dict[str, Any]:
        """Magister's record of a ticket's session and Faber's last
        stop (read-only)."""
        return magister.describe(ticket(ticket_id))

    def fetch_ticket(ticket_id: str) -> dict[str, Any]:
        """The ticket verbatim from the tracker, for the intake check
        (read-only)."""
        return magister.fetch_ticket(magister._check_ticket(ticket_id))

    def reject_ticket(ticket_id: str, missing: list[str]) -> str:
        """Refuse a vague ticket: post exactly which pieces are missing
        (e.g. 'no acceptance criteria for the error case'). Never rewrite
        the ticket."""
        return magister.reject_ticket(event, ticket_id, missing)

    def start_session(ticket_id: str, restart: bool = False) -> dict[str, Any]:
        """Start Faber on a ticket that passed intake. The objective is
        the ticket text verbatim. `restart` only for aborted/failed ones."""
        return magister.start(event, ticket_id, restart=restart)

    def audit_plan(ticket_id: str | None = None) -> dict[str, Any]:
        """Mechanical findings for the pending task_approval plan."""
        return magister.audit_plan(ticket(ticket_id))

    def auto_reject_plan(ticket_id: str | None = None) -> dict[str, Any]:
        """Reject the plan with its mechanical findings as feedback.
        Refused when there are none or the auto-reject limit is reached."""
        return magister.auto_reject(event, ticket(ticket_id))

    def present_plan(ticket_id: str | None = None) -> str:
        """Post the plan summary and ask approvers for a decision."""
        return magister.present_plan(ticket(ticket_id))

    def decide_plan(
        action: Literal["approve", "reject", "abort", "retry"],
        ticket_id: str | None = None,
    ) -> dict[str, Any]:
        """Apply the sender's plan decision. For reject/retry the reason is
        taken from the sender's own message."""
        return magister.decide_plan(event, ticket(ticket_id), action)

    def resume_blocked(
        action: Literal["resume", "retry", "replan", "abort"],
        ticket_id: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Answer a blocked task, or a paused step at merge_conflict
        (`replan` there means a failed setup), as the sender asked.
        Guidance comes from the sender's message."""
        return magister.resume_blocked(
            event, ticket(ticket_id), action, task_id
        )

    def resolve_conflict(ticket_id: str | None = None) -> dict[str, Any]:
        """Ask Faber to propose a fix for the merge conflict, following the
        sender's instructions.
        """
        return magister.resolve_conflict(event, ticket(ticket_id))

    def decide_resolution(
        action: Literal["approve", "reject", "abort"],
        ticket_id: str | None = None,
    ) -> dict[str, Any]:
        """Answer the review of a proposed conflict resolution."""
        return magister.decide_resolution(event, ticket(ticket_id), action)

    def abort_session(ticket_id: str | None = None) -> dict[str, Any]:
        """Abort the session at a gate or abort its blocked tasks."""
        return magister.abort(event, ticket(ticket_id))

    def diagnose(ticket_id: str | None = None) -> dict[str, Any]:
        """Run `faber doctor` and post the redacted findings."""
        return magister.diagnose(ticket(ticket_id))

    def finalize_integration(ticket_id: str | None = None) -> dict[str, Any]:
        """Approve the integration gate, push the verified commit, open the
        PR, snapshot the context bundle and run `faber gc`."""
        return magister.finalize_integration(event, ticket(ticket_id))

    def address_pr(ticket_id: str | None = None) -> dict[str, Any]:
        """Run `faber review-fix` on the PR's unresolved review comments and
        push a validated fix."""
        return magister.address_pr(event, ticket(ticket_id))

    def reply(markdown: str) -> str:
        """Reply in the event's thread. Keep it short; never paste logs."""
        magister.reply(event, markdown[:4000])
        return "sent"

    functions: list[Callable[..., Any]] = [
        get_request,
        session_status,
        fetch_ticket,
        reject_ticket,
        start_session,
        audit_plan,
        auto_reject_plan,
        present_plan,
        decide_plan,
        resume_blocked,
        abort_session,
        resolve_conflict,
        decide_resolution,
        diagnose,
        finalize_integration,
        address_pr,
        reply,
    ]
    return [
        StructuredTool.from_function(
            func=_safe(fn, magister.lock),
            name=fn.__name__,
            description=" ".join((fn.__doc__ or fn.__name__).split()),
        )
        for fn in functions
    ]
