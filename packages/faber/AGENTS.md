# AGENTS.md (faber)

Faber: deterministic, config-driven SDLC pipeline (LangGraph + SQLite checkpoints) that runs a
TDD loop per task in isolated git worktrees and reconciles them via AST-aware structural merge,
plus `faber review-fix` for PR review comments. Workflow, architecture and design decisions:
[README.md](README.md) ("Key modules" is the module map). The working agreement, commands and
commit rules are in the [root AGENTS.md](../../AGENTS.md).

## Stack

Typer CLI (`faber.cli:app`), LangGraph, Pydantic v2, LibCST; I/O documents of `review-fix` come
from `pacta`. Providers (OpenAI, OpenRouter, Copilot) are one class each in `providers/`; the
Copilot SDK is an optional extra imported lazily. Go and Kotlin drivers use bundled helpers
(`drivers/goast/`, `drivers/ktast/`; `kotlin_helper.py` fetches pinned jars on first use).

## Boundaries

- `graph/` = durable orchestration; `state.py` = validated state contracts.
- `review_fix/` is a standalone flow, not a graph node: it never reads or writes LangGraph state.
- Language-specific parsing/formatting/test profiles stay behind `drivers/`; provider SDK behavior
  stays behind `providers/` engine contracts.
- `agents/` owns role prompts and execution; `policy.py` and `tools.py` enforce permissions, not prompts.
- Subprocesses go through `execution.py` (allow-listed env, timeouts, output caps, process-group
  cleanup). Argv lists only, never `shell=True`.
- SQLite state stays sandbox-local; preserve the shared-mount guard.
- `cli.py`, `progress.py`, `completion.py` stay free of heavy top-level imports.

## Conventions

- Tests: `tests/test_<area>.py` (review-fix: `tests/test_review_fix_*.py`); use the fixtures in
  `tests/conftest.py` (`git_repo`, `project`, `review_project`, fake agents) and
  `tests/review_fix_helpers.py`. Mark Go tests `@pytest.mark.go`, Kotlin `@pytest.mark.kotlin`.
  `FABER_ALLOW_SHARED_STATE=1` is autoset; clear it explicitly when testing the mount guard.
- Cover changed behavior, especially replay, interruption, permission checks, failure recovery.

## Checklists

**CLI command/option:** implement in `cli.py` → test → update `templates/help/` (`commands.md` must
list every command and option; the topic of the command, e.g. `review-fix.md`) → README if
user-visible.

**Graph node/route:** route via a `route` state field → keep state contract in `state.py` → mutating
agent runs/commits through `operations.py` → test replay and interruption → respect fan-out and
lock rules.

**Prompt change (`templates/prompts/`, `review_fix/prompt.md`):** prompts guide, they don't grant;
confirm `policy.py`/`tools.py` still enforce the behavior → update fake-agent tests if the
contract changed.

## Invariants (ask before touching)

Security
- Agent tools reject path traversal, symlink escapes, unauthorized hard-link aliases, and access to
  `.git`, `.faber` and credential files.
- Agent writes need a trusted `AccessPolicy` built from the approved plan; model output never
  chooses permissions. Faber tools are the only tools on any provider; no engine or SDK may widen them.
- Credentials come only from each provider's fixed env vars, never config; none reach tests or
  formatters (`CREDENTIAL_ENV` guards `pass_env`).
- Never write to the base branch; stubs go on the session setup branch after approval.
- Base-branch fixes reach task branches only through `session.sync_base`: blocked-gate tasks only,
  merged into both the task's `start_commit` (deterministic detached merge) and its branch, never
  auto-approved. No other path may move `start_commit` after dependency setup.

Graph & durability
- Every routing decision reads a `route` state field, so `graph.update_state` at human gates never re-routes.
- Each task's TDD subgraph runs on thread `"{session_id}:task:{task_id}"`.
- Max fan-out is hard-capped at 3; scheduling respects `mutates_modules` lock overlap.
- Agent runs and phase commits go through `operations.py` / operation trailers so replay reuses
  completed operations. Interrupted mutating agents need explicit retry authorization; a provider
  rejection before any tool ran is journaled `failed` and offers retry only.
- Infrastructure failures pause the exact verification step without consuming coding retries.
  `NO_TESTS` never counts as success. Setup aborts only on positive evidence the suite could not start.
- Escalate ambiguous structural merges to a human gate; never guess.

Task completion
- A task completes only after `verify_task` passed and `review_task` approved, or a human accepted at
  the review-exhausted gate. The builder cannot finish a task; it writes only its declared tests and owned modules.
- Builder `report_roadblock` pauses the task without spending a retry. Stub control is reviewer
  evidence, never a gate.
- Scratchpad and roadblock paths live outside the worktree, chosen by the graph; the model supplies
  content only; scratchpad sections stay size-bounded.
- Write docs before final verification; integration approval is bound to that verified commit.

Review-fix (`faber review-fix`)
- `--non-interactive` is required; there is no interactive mode (usage error, exit 2, no JSON).
- Inputs are Pacta `ContextBundle` / `ReviewComments` files, capped at 1 MiB each; untrusted comment
  text never reaches argv and reaches the model only fenced and labeled as data.
- `--branch` must match the bundle's `pr_branch` and still be at `base_commit` before any work and
  again before the commit.
- Protected, outside-the-worktree and missing (unplanned) files are triaged deterministically,
  without a model call.
- The write set is the commented files plus the owning plan tasks' modules and tests, minus
  protected files; the model cannot widen it, and any change outside it fails the run.
- The candidate Git tree is snapshotted; the full suite runs only through the trusted runner
  (`execution.run_bounded`, `pass_env` allow-list); a green run that changed the index or tracked
  files is rejected; a red suite never commits.
- Exactly one commit, parent = the starting head, trailer `Review-Fix-Comments: <ids>`; hooks never
  run; never push; only `--branch` is touched.
- stdout is exactly one `ReviewResult` JSON; everything else goes to stderr. Exit codes: `0` fixed,
  `10` needs_human, `1` failed. Summaries and reasons are redacted.
- Limits default from `.faber/config.yaml`; the spend cap defaults to 2.0 USD.
- The worktree (`.faber/review-fix/worktrees/`) and logs (`.faber/review-fix/logs/`) stay inside
  `.faber/`, outside every agent's write set.
