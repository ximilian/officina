"""`faber review-fix`: address PR review comments on a branch Faber built.

A standalone flow next to the graph: it reads Pacta documents, edits through
Faber's guarded tools, verifies with the trusted runner and commits once. It
never touches LangGraph state.
"""

from __future__ import annotations

DEFAULT_MAX_COST_USD = 2.0
