"""Expected failures: their message is safe to report as the summary."""

from __future__ import annotations


class ReviewFixError(RuntimeError):
    pass


class SpendLimitExceeded(ReviewFixError):
    pass
