# Review fixes

`faber review-fix` addresses pull request review comments on a branch Faber built. It runs inside
the sandbox, next to `faber run`, with the same provider credentials and the same guarded tools.
Magister (on the host) normally drives it and reads its single JSON result; you can also run it
yourself from the project root.

It is a standalone command, not a graph node: it never reads or writes `state.db` or a session, so
it also works after `faber gc` removed the session's worktrees.

```bash
faber review-fix --branch feat/proj-123 \
    --context-file .magister/proj-123/context_bundle.json \
    --comments-file .magister/proj-123/review_comments.json \
    --non-interactive
```

## Inputs

Both files are Pacta documents (`schema_version: 1`), at most 1 MiB each, relative to the project
root or absolute:

| File | Model | Holds |
| --- | --- | --- |
| `--context-file` | `ContextBundle` | Ticket and session ids, `pr_branch`, verified commit, objective, approved plan, test plans and architecture document |
| `--comments-file` | `ReviewComments` | PR URL, `base_commit` (the PR head the comments were read against), up to 100 comments with id, author, path, line, diff hunk and body |

`--branch` must equal the bundle's `pr_branch`. Comment text is untrusted: it reaches the model only
inside fenced blocks labeled as data, never through argv.

## What it does

1. Loads and validates both files, and checks that `--branch` exists and is still at
   `base_commit`. Otherwise it fails before any model call.
2. Checks the branch out in a throwaway worktree under `.faber/review-fix/worktrees/`, with git
   hooks disabled. `/.faber/review-fix/` is added to the repository's `.git/info/exclude`.
3. Triages the comments without a model: comments on protected files (build, dependency, CI and
   hidden files; `faber help trust`), on paths outside the worktree, or on files that neither
   exist nor belong to the plan are left unresolved with a reason.
4. Runs one agent (the `reconciliation` model of `llm`) with Faber's guarded tools plus
   `run_tests`. Its write set is the commented files plus the modules and tests of the plan tasks
   that own them, minus protected files; the model cannot widen it.
5. Re-checks every changed path against that write set; any other change fails the run.
6. Snapshots the candidate Git tree and runs the full test suite with the trusted runner
   (`language.test_command`, the `pass_env` allow-list, no credentials). A green run is rejected
   if it changed the index or any tracked file.
7. Commits once on `--branch`: `fix(review): address PR review comments` with the trailer
   `Review-Fix-Comments: <ids>`, parent = the head it started from. It never pushes; Magister
   validates and pushes the commit.

The worktree is removed afterwards, whatever the outcome.

## Limits

| Option | Default |
| --- | --- |
| `--max-iterations` | `llm.max_tool_iterations` |
| `--max-tool-calls` | `limits.max_coding_tool_calls` |
| `--max-active-seconds` | `limits.max_coding_active_seconds` |
| `--max-cost-usd` | `2.0`; billed usage above it fails the run without a commit |

Other budgets (investigation calls, history and working-set tokens) come from `.faber/config.yaml`
as for the builder (`faber help config`).

## Result and exit codes

stdout is exactly one `ReviewResult` JSON object:

| Field | Meaning |
| --- | --- |
| `status` | `fixed`, `needs_human` or `failed` |
| `commit_sha` | The new commit, or null |
| `summary` | Short, redacted summary (failures name the cause) |
| `addressed_comment_ids` | Comments the commit addresses |
| `unresolved_comments` | `comment_id` and `reason` for each comment left to a human |
| `usage.cost_usd` | Billed cost of the run |

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | `fixed` | Every comment addressed; `commit_sha` set |
| 10 | `needs_human` | Some comments unresolved; `commit_sha` set if the others were committed |
| 1 | `failed` | Nothing usable (branch moved, red suite, spend cap, error); no commit |
| 2 | – | Usage error (no JSON) |

A comment counts as addressed only when the agent claims it, does not also decline it, and the
worktree actually changed. Ids the agent invents are dropped.

## Logs

Model audit events go to `.faber/review-fix/logs/<branch>-<UTC time>.jsonl` (outside the worktree,
not committed, not redacted; `faber help logs`). Summaries and reasons in the JSON result are
redacted with the same rules as `faber doctor --export`.
