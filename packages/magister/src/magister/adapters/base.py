"""Adapter contracts for chat, tracker and forge.

Adapters hold the only copies of their tokens and never run repository code.
Every network failure surfaces as `AdapterError` with a message that is safe
to post in chat (no tokens, no response bodies beyond a short reason).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class AdapterError(RuntimeError):
    """A chat, tracker or forge call failed."""


# ------------------------------------------------------------------- chat


@dataclass(frozen=True)
class ChatEvent:
    """One message addressed to the bot.

    `sender_id` comes from the chat server, never from message text, and is
    the only identity authorization checks use.
    """

    event_id: str
    channel_id: str
    thread_id: str
    sender_id: str
    sender_name: str
    text: str


class ChatAdapter(Protocol):
    def poll(self) -> list[ChatEvent]:
        """New messages mentioning the bot since the last call, oldest first.

        The adapter keeps its own cursor via the `cursor` passed at
        construction; it never returns the bot's own posts.
        """
        ...

    def post(self, channel_id: str, thread_id: str, markdown: str) -> str:
        """Post into a thread (or start one if `thread_id` is empty)."""
        ...

    @property
    def cursor(self) -> str:
        """Opaque position after the last polled event, for persistence."""
        ...


# ---------------------------------------------------------------- tracker


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    title: str
    # Verbatim body as Markdown/plain text; never rewritten by Magister.
    body: str
    url: str
    status: str = ""
    acceptance_criteria: tuple[str, ...] = ()


TICKET_STATES = ("in_progress", "in_review", "done", "blocked")


class TrackerAdapter(Protocol):
    def get_ticket(self, ticket_id: str) -> Ticket: ...

    def comment(self, ticket_id: str, markdown: str) -> None: ...

    def attach_link(self, ticket_id: str, url: str, title: str) -> None: ...

    def transition(self, ticket_id: str, state: str) -> None:
        """Move the ticket to one of `TICKET_STATES` (mapped per tracker)."""
        ...


# ------------------------------------------------------------------ forge


@dataclass(frozen=True)
class PullRequest:
    number: int
    url: str
    head_branch: str
    head_sha: str
    state: str  # open | closed | merged


@dataclass(frozen=True)
class PullRequestDraft:
    branch: str
    base: str
    title: str
    body: str
    reviewers: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class ForgeComment:
    """An unresolved review comment on the PR's current diff."""

    comment_id: str
    author: str
    path: str
    line: int | None
    diff_hunk: str
    body: str
    commit_sha: str = ""
    outdated: bool = False


@dataclass(frozen=True)
class ForgeStatus:
    problems: list[str] = field(default_factory=list)


class ForgeAdapter(Protocol):
    def find_pr(self, branch: str) -> PullRequest | None:
        """The open PR whose head is `branch` in this repository (no forks)."""
        ...

    def create_pr(self, draft: PullRequestDraft) -> PullRequest: ...

    def update_pr(
        self, number: int, draft: PullRequestDraft
    ) -> PullRequest: ...

    def get_pr(self, number: int) -> PullRequest: ...

    def review_comments(self, number: int) -> list[ForgeComment]:
        """Unresolved, non-outdated inline review comments, oldest first."""
        ...

    def comment_pr(self, number: int, markdown: str) -> None: ...
