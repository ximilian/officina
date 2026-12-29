---
name: review-fix-driver
description: How Magister addresses pull request review comments with `faber review-fix` (address-pr) and reports fixed, partially fixed (needs_human) and failed results. Use for `address-pr` requests.
---

# Addressing PR review comments

`address_pr` does the whole run; you only call it and report.

What the tool does (so you can explain it if asked):

1. Checks the sender is an approver and the session is `pr_open`.
2. Reads the PR, fetches its branch, and collects the unresolved, non-outdated review comments
   written by the configured review authors (others are ignored on purpose).
3. Writes `context_bundle.json` (the stored snapshot from integration) and `review_comments.json`
   into `.magister/<session>/`, then runs in the sandbox:
   `faber review-fix --branch <pr_branch> --context-file … --comments-file … --non-interactive`.
4. Validates the single `ReviewResult` JSON (Pacta) on stdout: exit `0` = `fixed`, `10` = `needs_human`, `1` = `failed`.
5. If there is a `commit_sha`, verifies it builds directly on the PR head, touches no human-owned
   file, and pushes it fast-forward. It then posts the summary in the thread and on the PR.

## Reporting

- `fixed`: one line — the comments addressed and the pushed commit.
- `needs_human`: the tool already posted each unresolved comment with its reason (for
  example "Requires modifying pyproject.toml (human-owned file)"). Add one line asking a human to
  handle those; mention that the other comments were pushed if `pushed` is true.
- `failed` or `ERROR:`: one line with the reason; suggest `address-pr` again only if the reason is
  transient (network, busy sandbox).
- `nothing_to_do`: say there are no unresolved comments from review authors.

Never paste comment bodies or diffs back into chat; refer to comment ids and file paths.
