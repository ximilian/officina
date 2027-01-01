# Faber

Deterministic, config-driven SDLC pipeline. Faber plans a feature with LLM agents,
pre-stubs shared interfaces, runs a strict TDD loop per task in isolated git worktrees (max 3 in
parallel), reconciles the results through an AST-aware structural merge, and keeps docs in sync —
all orchestrated by LangGraph with SQLite checkpoints inside a Canonical Workshop sandbox. It never
writes to your base branch; the result is an integration branch you merge yourself. Once the
branch is a pull request, `faber review-fix` addresses its review comments in one verified commit.

Faber is the `officina-faber` package of the [officina](../../README.md) workspace and depends on
`officina-pacta` (the documents it exchanges with Magister).

```bash
# From the latest GitHub release (replace the version as needed)
R=https://github.com/ximilian/officina/releases/download/v0.1.0
uv tool install --with "officina-pacta @ $R/officina_pacta-0.1.0-py3-none-any.whl" \
    "officina-faber @ $R/officina_faber-0.1.0-py3-none-any.whl"

# From an officina checkout (editable; `faber bootstrap` then builds wheels from it)
uv tool install --editable --with-editable packages/pacta packages/faber
uv run faber ...             # or run it inside the workspace
```

The GitHub Copilot provider is an optional extra: use `officina-faber[copilot]` in the
commands above to install its SDK. Faber is licensed under GPL-3.0-or-later.

## How it works

1. **Plan**: business analyst, software architect (read-only, plan validated) and test planner
   (cases per acceptance criterion). A human approves the plan and its cases.
2. **Stub**: the approved interfaces are committed on a session setup branch.
3. **Build**: one builder per task, in its own worktree, writes tests and code. It cannot finish a
   task: `verify_task` (no model) and an independent `task_review` do.
4. **Reconcile**: task branches are merged structurally, unit tests run, and a reconciliation
   agent fixes failures. Ambiguous merges go to a human.
5. **Document and verify**: docs are written, the full suite runs, and a human approves that exact
   verified commit.

## Quickstart

```bash
faber init                # host: scaffold .faber/ (config, style guide, prompts, docs)
faber bootstrap           # host: create the Workshop, link sandbox-local state
faber shell               # enter the sandbox (from any project subfolder)
export OPENAI_API_KEY=...     # or OPENROUTER_API_KEY / COPILOT_GITHUB_TOKEN
faber run -s invoice-export -o "Export an invoice as CSV, one row per line item"
```

Main commands (the full list with every option is `faber help commands`):

| Command | Purpose |
| --- | --- |
| `init`, `bootstrap`, `install`, `shell`, `uri` | Set up a project and its sandbox (host) |
| `run`, `run --resume`, `sessions`, `status` | Run, unblock, list and inspect sessions; `run --non-interactive\|--decision` and `status --json` drive the plan, integration, conflict-resolution and blocked-task gates headlessly, and resolve or abort a merge conflict, resume a paused step, or replan a paused setup. Resolution approval requires a complete diff and passing tests on the reviewed Git tree. |
| `doctor` | Diagnose a session's state and logs; credentials are redacted before clipping diagnostics for Markdown export or `--json` |
| `cost` | Billed LLM cost per task, phase, agent, model or run, or per roadmap feature |
| `docs`, `gc`, `reset-worktree`, `reset` | Render docs, clean up, restart a task or erase sessions |
| `sync-base` | Merge base-branch fixes into selected blocked tasks without re-planning |
| `roadmap init\|schema\|check\|status\|run` | Plan and run a milestone of features |
| `review-fix` | Address PR review comments on a built branch: guarded edits, full suite, one commit, one JSON result |
| `completion install` | Tab completion for commands, session ids and task ids |
| `help`, `version`, `--version` | The user guide and the version |

## Review fixes

`faber review-fix` is a standalone command next to the graph (it never touches a session or
`state.db`). Magister normally runs it in the sandbox:

```bash
faber review-fix --branch feat/proj-123 --context-file .magister/proj-123/context_bundle.json \
    --comments-file .magister/proj-123/review_comments.json --non-interactive
```

It checks that the branch is still at the commit the comments were read against, triages the
comments without a model (protected, outside and missing files stay unresolved), runs one agent
with Faber's tools and a write set of the commented files plus their owning tasks' modules,
verifies with the full suite, and commits once (`Review-Fix-Comments: <ids>` trailer). stdout is
exactly one Pacta `ReviewResult`; exit codes `0` fixed, `10` needs_human, `1` failed. Details:
`faber help review-fix`.

## Documentation

The user guide ships with the tool (sources in `src/faber/templates/help/`; change them
together with the CLI).

```bash
faber help                 # overview and topic list
faber help workflow        # step-by-step runbook
faber help roadmap run     # one command (same as `faber roadmap run --help`)
```

| Topic | Covers |
| --- | --- |
| `workflow` | Runbook, step by step |
| `gates` | Human gates, pauses, resume vs retry, review, roadblocks, replay |
| `commands` | Every command and option, including `cost` and `doctor` |
| `config` | `.faber/config.yaml`: limits, retries, LLM settings, usage display |
| `providers` | OpenAI, OpenRouter, Copilot, reasoning effort, structured output |
| `environment` | Sandbox, environment variables, sandbox-local state |
| `trust` | Permissions, write scope, what agents can and cannot touch |
| `logs` | Audit trail, cost ledger, usage tracking |
| `roadmap` | Milestones of features with `depends_on` |
| `kotlin` | Kotlin and Android projects: toolchain, Gradle mapping, test tagging |
| `review-fix` | Addressing PR review comments: inputs, guarantees, result and exit codes |

## Architecture

Faber at a glance. Orange hexagons are human gates; rounded nodes are LLM agents (in this
overview, stages driven by agents); square nodes are deterministic code.

```mermaid
flowchart TB
    classDef gate fill:#E95420,color:#FFFFFF,stroke:#C34113
    classDef agent fill:#EEE9ED,color:#5E2750

    R[Request] --> P(Plan<br/>tasks + test plan):::agent --> A{{Approve plan}}:::gate
    A --> B(Build tasks<br/>TDD in parallel worktrees):::agent --> I[Integrate<br/>structural merge + tests]
    I --> D(Document + verify):::agent --> F{{Approve result}}:::gate --> M[Integration branch]
```

### Master graph

LangGraph with SQLite checkpoints; gates are `interrupt_before` nodes. One diagram per stage;
flag-shaped nodes link to the neighbouring stage.

#### Planning

```mermaid
flowchart TB
    classDef gate fill:#E95420,color:#FFFFFF,stroke:#C34113
    classDef agent fill:#EEE9ED,color:#5E2750

    CR[context_resolver] --> BA(business_analyst):::agent --> SA(software_architect):::agent --> TP(test_planner):::agent
    SA & TP -- invalid, attempts < max --> SA & TP
    TP --> G1{{task approval}}:::gate
    SA & TP -- attempts exhausted --> G1
    G1 -- reject / retry --> SA
    G1 -- approve --> NX>Execution]
```

#### Execution

```mermaid
flowchart TB
    classDef gate fill:#E95420,color:#FFFFFF,stroke:#C34113
    classDef agent fill:#EEE9ED,color:#5E2750

    IN>Planning approved] --> PS[phase_setup<br/>stubs on setup branch]
    PS -- fan-out ≤ 3 --> RT[run_task ×N<br/>TDD subgraph]
    RT --> TB[task_barrier] -- next wave --> RT
    TB -- blocked --> GB{{blocked tasks}}:::gate --> RT
    TB -- a task failed --> X[aborted]
    TB -- all done --> NX>Integration]
```

#### Integration

```mermaid
flowchart TB
    classDef gate fill:#E95420,color:#FFFFFF,stroke:#C34113
    classDef agent fill:#EEE9ED,color:#5E2750

    IN>Execution done] --> FI[task_fan_in] --> SM[structural_merge] --> UT[run_unit_tests]
    UT -- fail --> RA(reconciliation_agent):::agent --> UT
    UT -- queue not empty --> FI
    SM -- conflict --> GM{{merge conflict / pause}}:::gate
    UT -- retries exhausted, infra error --> GM
    GM -- resume or retry: back to the paused step --> UT & RA
    UT -- queue empty --> NX>Delivery]
```

#### Delivery

```mermaid
flowchart TB
    classDef gate fill:#E95420,color:#FFFFFF,stroke:#C34113
    classDef agent fill:#EEE9ED,color:#5E2750

    IN>Integration done] --> TW(technical_writer):::agent --> FV[final_verification]
    FV -- fail, infra error --> GM{{merge conflict / pause}}:::gate
    GM -- resume or retry: back to the paused step --> TW & FV
    FV --> GI{{integration approval}}:::gate -- approve verified commit --> F[finalize]
    GI -- tree changed --> FV
```

### Task subgraph

Each `run_task` runs the TDD subgraph on its **own thread** `"{session_id}:task:{task_id}"`, so an
interrupt pauses only that task:

```mermaid
flowchart TB
    classDef gate fill:#E95420,color:#FFFFFF,stroke:#C34113
    classDef agent fill:#EEE9ED,color:#5E2750

    D[prepare_dependencies] --> T(tdd_build):::agent --> V[verify_task] --> RV(review_task):::agent --> FN[finalize]
    V -- check fails, retries < max --> T
    RV -- rejected, retries < max --> T
    D & T & V & RV -- conflict, roadblock, infra error, exhausted --> B{{human_blocker_gate}}:::gate
    B -- resume: re-run the paused step --> V
    B -- retry with guidance --> T
```

Pause causes and what `resume` / `retry` do at each gate are in `faber help gates`.

### Key modules

| Module | Responsibility |
| --- | --- |
| **Orchestration** | |
| `graph/` | Master graph, TDD subgraph, runtime, stub-control and review evidence |
| `state.py` | Pydantic v2 contracts: `MasterState`, `TDDTaskState`, `TechnicalTask`, agent outputs |
| `persistence.py` | `SqliteSaver` (WAL), msgpack allow-list, host-mount guard |
| `operations.py` | Durable attempt journal: completed agent runs are reused on replay, unfinished ones need an explicit retry |
| `scheduler.py` | Module-lock overlap validation and wave selection (fan-out ≤ 3) |
| `session.py`, `replan.py` | Resume, status, gc, reset; re-planning after execution started |
| `roadmap.py` | Milestone schema, validation and per-feature status |
| **Agents** | |
| `agents/` | Role prompts, execution loop, budgets and the fake agent suite |
| `providers/` | One class per LLM provider behind `AgentEngine`; credentials from fixed env vars |
| `tools.py`, `policy.py` | Worktree-bounded tools and per-role write policies from the approved plan |
| `sanitize.py`, `scratchpad.py` | Agent context and the builder's per-task memory |
| **Verification** | |
| `test_cases.py` | Binds tests to the approved test plan (case coverage, tags) |
| `contracts.py` | Module contracts: validates symbol stubs, pre-stubs modules |
| `harness.py`, `traceback_filter.py` | Test execution, failure classification, guarded runs |
| `merge.py` | Conservative three-way structural merge on top-level declarations |
| `drivers/` | Language strategies: Python (LibCST + ruff), Go (`go/ast` helper), Kotlin/Android (PSI helper) |
| **Review fixes** | |
| `review_fix/` | `faber review-fix`: input loading (`cli.py`), deterministic triage and write set (`guard.py`), agent run, verification and commit (`loop.py`), trusted runner (`runner.py`), throwaway worktree (`worktree.py`) |
| **Infrastructure** | |
| `config.py`, `paths.py`, `git.py`, `worktree.py` | Config model, paths, git and worktree helpers |
| `execution.py` | Bounded subprocesses: output caps, process-group cleanup, allow-listed env |
| `audit.py`, `cost.py`, `doctor.py` | Audit trail, cost ledger and views, session diagnosis |
| **CLI** | |
| `cli.py`, `progress.py`, `completion.py` | Typer commands, live activity display, Tab completion (keep these free of heavy top-level imports) |
| `workshop.py`, `scaffold.py` | Host bootstrap against the `workshop` CLI; `init` writes Faber's own files only |
| `docs.py`, `helptopics.py`, `prompts.py` | Doc rendering, help registry, prompt loading |

## Design principles

Each one is detailed in the help topic named at the end.

- **Base branch safety.** Planning is read-only; stubs go on `<prefix>/<session>/setup`, tasks on
  `<prefix>/<session>/tasks/<id>`, the result on `<prefix>/<session>/integration` (`trust`).
- **Sandbox-local state.** The SQLite DB lives inside the workshop, never on the host mount
  (`environment`).
- **One builder per task, verified without a model.** The builder writes only its declared test
  files and owned modules. Scope, interface, case coverage and tests are re-checked by
  `verify_task`, then an independent read-only reviewer decides (`gates`, `trust`).
- **The test plan is the reference.** Every test is tagged with its planned case; missing or
  unplanned cases send the build back (`workflow`).
- **Roadblocks and infrastructure failures pause, they don't burn retries.** The human fixes the
  cause and resumes (`gates`).
- **Crash-safe replay.** Agent runs are journaled before they start; completed runs are reused,
  interrupted ones need explicit human authorization to retry (`gates`).
- **Commit-bound approval.** Docs are written before the final run; approval covers that exact
  commit, and any later change requires re-verification (`gates`).
- **Conservative structural merge.** One-sided changes are taken; competing or ambiguous edits go
  to a human gate rather than being guessed (`gates`).
- **Bounded agents.** Context, tool calls, investigation and run time are capped per role
  (`config`, `providers`); usage and cost are tracked per call (`logs`, `commands`).

## Development

Run everything from the workspace root (see the [root README](../../README.md)):

```bash
make install                 # uv sync --all-packages (includes the Copilot SDK used by the tests)
make check                   # ruff lint + pyright + format check + every package's tests
make cov                     # tests with branch coverage
uv run --all-packages python -m pytest packages/faber/tests -k review_fix   # one area
```

Go driver tests are skipped without a Go toolchain; Kotlin driver tests are skipped without a JDK.
See [`AGENTS.md`](AGENTS.md) for conventions and invariants.
