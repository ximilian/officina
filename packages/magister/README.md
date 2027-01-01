# Magister

Magister is the host-side orchestrator of a Faber project, the `officina-magister` package of the
[officina](../../README.md) workspace. One Magister serves one git repository on one host (a Juju
machine). It:

- takes `@magister` commands in Mattermost;
- reads tickets from Jira or Vikunja;
- drives **Faber** inside a Canonical Workshop sandbox: `faber run` builds a feature with TDD,
  `faber review-fix` addresses PR review comments;
- opens and updates pull requests on GitHub or Forgejo.

The agent is a LangChain [Deep Agent](https://docs.langchain.com/oss/python/deepagents). It has
[`agent/instructions.md`](src/magister/agent/instructions.md) and three skills that load only when
needed (`faber-driver`, `plan-auditor`, `review-fix-driver`). It can act only through guarded
tools; every rule that matters is enforced in code (see Security).

```
 Mattermost ─┐                   Juju VM host                        Workshop sandbox
 Jira/Vikunja├─ adapters ── Magister (agent + tools) ── workshop exec ─► faber run … --non-interactive
 GitHub/Forgejo┘           magister.db (private)                      ─► faber review-fix … --non-interactive
                           git push <sha> (host)          files in /project/.magister/ ◄┘
```

Magister depends on `officina-pacta` (the shared documents) and never on `officina-faber`.

The user guide ships with the tool (sources in `src/magister/templates/help/`; change them
together with the CLI and the chat commands):

```bash
magister help                  # overview and topic list
magister help workflow         # from ticket to merged PR
magister help schema export    # one command (same as `magister schema export --help`)
```

| Topic | Covers |
| --- | --- |
| `workflow` | From a ticket to a merged PR, step by step |
| `commands` | Mattermost commands and every CLI command and option |
| `config` | The `magister.yaml` reference |
| `adapters` | Mattermost, Jira, Vikunja, GitHub and Forgejo settings |
| `security` | Secrets, approvers, untrusted text and what is pushed |
| `deploy` | Local stack, Juju machine, systemd and credentials |
| `contracts` | What Magister exchanges with Faber in the sandbox |

## Workflow

| Step | Trigger | What happens |
| --- | --- | --- |
| Intake | `@magister run PROJ-123` (approver) | Refused for duplicates and while another session is active. The agent judges whether the ticket has observable outcomes and testable acceptance criteria or BDD; if not, it posts the exact missing pieces. If it does, the ticket text is passed verbatim as `--objective-file`; Magister never writes or rewrites objectives. |
| Plan review | Faber stops at `task_approval` | `audit_plan` runs the mechanical checks: parallel tasks sharing a `mutates_modules` lock, a shared module without a contract, human-owned files, empty test plans. If any fail, the plan is auto-rejected with those findings as feedback, at most `limits.max_auto_rejects` times (counted in `magister.db`). Then the plan summary is posted for an approver to `approve`, `reject <reason>` or `abort`. |
| Blocked / environment | exit 11 / 12 | `faber doctor --json` findings are posted; raw logs are never posted. Approvers reply `retry [task] <guidance>`, `resume`, `replan <guidance>` or `abort`, which run `faber run --decision … --gate blocked --task …`. The session is marked running before each decision, so after a crash Magister asks Faber where it stopped instead of sending the decision again. |
| Merge conflict | `merge_conflict` gate | The cause, task, files, details and conflicted code are posted. An approver replies `resolve [instructions]` (when Faber offers it) or `abort`; Faber's agent proposes a fix, checks it and stops at `conflict_resolution`. The diff and check results are posted. `approve` requires a complete diff and passing checks; `reject <reason>` asks for another attempt, `abort` ends the session. A failed setup is answered with `replan <instructions>`, `resume` or `abort`; the failure output is posted. |
| Integration | `integration` gate | Magister approves the gate, pushes `integration.verified_commit` by SHA (fast-forward only) to `feat/<session>`, opens the PR, links it on the ticket, snapshots the Context Bundle into `magister.db`, then runs `faber gc -y`. Each step is journaled, so a restart neither repeats nor skips one. |
| Review follow-up | `@magister address-pr PROJ-123` (approver) | Only unresolved, non-outdated comments from `review_authors` are written to `review_comments.json`, next to the stored `context_bundle.json`, and `faber review-fix` is called. A commit is pushed only if it builds directly on the PR head and touches no human-owned file. The validated result is stored before the push, so a restart finishes that exact push; if a review-fix commit was never validated, Magister asks for manual reconciliation instead of a retry that cannot succeed. Unresolved comments and their reasons are posted in the thread. |

Other commands: `status [ticket]`, `diagnose`, `help`. Inside a session's thread the ticket id can
be left out. `run <ticket> --restart` starts a ticket again; it only works once the ticket's
session has been aborted or has failed. Every command: `magister help commands`.

## Contracts

The documents exchanged with `faber review-fix` are Pacta models (`schema_version: 1`):
`context_bundle.json` (`ContextBundle`), `review_comments.json` (`ReviewComments`) and its stdout
document (`ReviewResult`). Change them only in `packages/pacta`, then run `make schema` at the
workspace root so the models, `packages/pacta/schema/` and `packages/pacta/fixtures/` change
together; Pacta's tests fail when they differ.

`faber review-fix` exit codes: `0` fixed, `10` needs_human, `1` failed. Each comes with exactly one
JSON document on stdout, whose status must match the exit code.

Faber's side of the protocol is its headless CLI:

- `run --non-interactive | --decision <action> --gate <task_approval|integration|blocked|merge_conflict|verification|conflict_resolution> [--task T] [--feedback-file F]` (`merge_conflict` accepts only `resolve`, `abort`, the `resume` of a paused step and the `replan` of a failed setup, `verification` only `abort`)
  - exit codes: `0` finished, `10` gate, `11` blocked, `12` environment, `13` aborted;
  - stdout: the `status --json` document.
- `doctor --export --json`
- `--version` (for `magister check`)

Details: `magister help contracts`.

## Security

- Magister never imports Faber, and never runs repository code or tests on the host. A test fails
  if `src/magister` imports `faber` or if Magister's resolved dependencies include
  `officina-faber` or `libcst` (or `langgraph` directly). Host git runs with hooks, fsmonitor and
  `ext::` disabled. The clone's git config is pinned by hash, so a sandbox edit to `.git/config`
  stops git instead of running.
- Chat, tracker, forge and LLM secrets never reach the sandbox. Child processes get an environment
  with every `MAGISTER_*` and provider key removed.
- Untrusted text goes into the sandbox only as files under `<clone>/.magister/`, never as argv.
  Arguments are validated identifiers and paths.
- Who is acting is always the chat event's `sender_id`. Every state-changing tool checks it against
  `approvers`, including automatic plan rejection and integration approval.
- A transport failure leaves a validated review fix in `addressing`. On restart, recovery retries
  the same SHA without invoking `faber review-fix` again. A divergent remote requires manual
  reconciliation.
- The agent never supplies SHAs, branches, paths or plan payloads; tools read them from
  `magister.db` or from Faber's JSON. The agent's filesystem holds only its skills, and it cannot
  write there.
- `magister.db`, the lock and the git-config pin live in `$XDG_STATE_HOME/magister/<repo>-<hash>/`,
  outside the clone and out of the sandbox's reach.

## Local quickstart

From the workspace root:

```bash
make install
docker compose -f packages/magister/deploy/docker-compose.yml up -d   # Mattermost :8065, Vikunja :3456, Forgejo :3000
```

1. Create a bot account in Mattermost and give it a channel.
2. In Vikunja, create a user and a project with a ticket. In Forgejo, create a user and a
   repository, plus a token with repository write access.
3. Clone the repository on the host. Run `faber init` and `faber bootstrap` in it; bootstrap
   installs Faber (with `review-fix`) and Pacta in the sandbox.
4. Copy `deploy/magister.example.yaml` to `magister.yaml` and fill in the ids.
5. Provide the secrets (see Credentials), then:

```bash
uv run magister check -c magister.yaml   # sandbox reachable, faber installed
uv run magister serve -c magister.yaml
```

Then post `@magister run <ticket>` in the channel.

To watch a run from the host: `magister status <ticket>` and `magister logs <ticket> -f`. With
`telemetry.enabled` (see `magister help config`), `magister logs <ticket> --events` shows Faber's
spans, and `officina-magister[otel]` exports traces and metrics over OTLP.

Against real servers you also need bot membership, Kanban buckets, token scopes, a host git
credential helper and Faber's key in the sandbox: see `magister help deploy`.

## Juju VM deployment

The Juju machine is the host. Nobody needs SSH into the sandbox: every interaction goes through
`workshop exec` (Magister) or `juju exec` (operators).

```bash
juju add-machine --constraints "cores=4 mem=8G root-disk=60G" \
  --base ubuntu@26.04 --cloud-init deploy/juju/cloud-init.yaml   # LXD, workshop, uv
deploy/juju/install.sh <machine> <project-git-url>               # faber + pacta, magister + pacta; bootstrap
juju scp magister.yaml <machine>:/home/ubuntu/.config/magister/magister.yaml
juju scp deploy/magister.service <machine>:/home/ubuntu/.config/systemd/user/magister.service
juju exec --machine <machine> -- sudo -iu ubuntu systemctl --user enable --now magister
```

`install.sh` copies the officina checkout to `~/src/officina` on the machine, installs Faber
(editable, with Pacta) and Magister (with Pacta) as uv tools on the host, and runs
`faber bootstrap`, which builds the Faber and Pacta wheels and installs them in the sandbox.

The machine's git remote must accept pushes from the host. Use a deploy key, or a credential
helper configured outside the clone (the clone's config is pinned and must not hold
credentials). Faber's LLM key goes in the sandbox's environment: see `faber help providers`.

## Credentials

Each secret is read from the environment, or else from the keyring:

```bash
secret-tool store --label='magister <account>' service magister account <account>
```

| Variable | Account | Used by |
| --- | --- | --- |
| `MAGISTER_CHAT_TOKEN` | `chat` | Mattermost bot token |
| `MAGISTER_TRACKER_TOKEN` | `tracker` | Jira API token (with `tracker.email`) / Vikunja token |
| `MAGISTER_FORGE_TOKEN` | `forge` | GitHub / Forgejo token |
| `MAGISTER_LLM_API_KEY` | `llm` | OpenRouter / OpenAI key for the Magister agent |

With systemd, put the variables in `~/.config/magister/env` (mode 600).

## Development

From the workspace root:

```bash
make check    # ruff, pyright, format check, every package's tests
uv run --all-packages python -m pytest packages/magister/tests
```

Module map:

| Module | Role |
| --- | --- |
| `sandbox.py` | `workshop exec` runner for `faber` and `faber review-fix`; status and doctor models |
| `operations.py` | Guarded, journaled operations (intake, gates, integration, PR follow-up) |
| `tools.py` | Agent tools bound to one chat event |
| `agent.py`, `agent/` | Deep Agent setup, instructions and skills |
| `plan_audit.py` | Mechanical plan checks |
| `store.py` | `magister.db` |
| `git.py`, `workspace.py` | Host git (fast-forward pushes, config pin) and file locations |
| `adapters/` | Chat, tracker and forge adapters (`base.py` holds the protocols) |
| `daemon.py`, `cli.py` | Chat loop and `magister` CLI |
| `helptopics.py`, `templates/help/` | `magister help` registry and topics |

The shared JSON contracts live in [`officina-pacta`](../pacta/README.md).
