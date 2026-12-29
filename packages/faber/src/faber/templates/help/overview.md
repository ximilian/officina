# Faber

Deterministic, config-driven SDLC pipeline. Faber plans a feature with LLM agents, pre-stubs
shared interfaces, runs a strict TDD loop per task in isolated git worktrees (at most 3 in
parallel), merges the results with an AST-aware structural merge and keeps the docs in sync. It
runs inside a Canonical Workshop sandbox. It never writes to your base branch: the result is an
integration branch that you merge yourself.

## Typical session

| Where   | Command                             | Purpose                                                   |
| ------- | ----------------------------------- | --------------------------------------------------------- |
| host    | `faber init`                    | Scaffold `.faber/` (config, style guide, prompts, docs) |
| host    | `faber bootstrap`               | Create the Workshop, link sandbox-local state, install Faber in it |
| host    | `faber install`                 | Reinstall this Faber build into the running sandbox only |
| host    | `faber uri`                     | Print the VS Code Remote-SSH URI (or `--ssh` hostname) of the sandbox |
| host    | `faber completion install`      | Install tab completion for commands, sessions and tasks   |
| sandbox | `faber run -s <id> -o "<goal>"` | Plan, approve, run TDD, merge, verify                     |
| sandbox | `faber sessions`                | List all sessions and their phase                         |
| sandbox | `faber status`                  | Active node, pending approvals, per-task table            |
| sandbox | `faber run --resume`            | Unblock a paused task                                     |
| sandbox | `faber reset-worktree <task>`   | Wipe and restart a single blocked task (keeps the plan)   |
| sandbox | `faber reset -s <id>`           | Erase one session (or omit `-s` to erase all sessions)    |
| host    | `git merge --no-ff <prefix>/<id>/integration` | Land the result yourself                        |
| sandbox | `faber gc -y`                   | Drop worktrees of finished sessions                       |
| sandbox | `faber review-fix --branch <b> …` | Address PR review comments on a built branch (usually run by Magister) |

*host* commands run on your machine; *sandbox* commands run inside `faber shell`.

## Help topics

Run `faber help <topic>`:

| Topic | What it covers |
| --- | --- |
| `workflow` | Set up a project and implement a feature, step by step |
| `gates` | Human gates and how to recover from blocked or paused steps |
| `roadmap` | Run a milestone of several features |
| `review-fix` | Address PR review comments on a branch Faber built |
| `kotlin` | Kotlin and Android projects (Gradle, JUnit, apt toolchain) |
| `commands` | Every command, option and default |
| `environment` | Environment variables, paths and the sandbox install |
| `config` | The `.faber/config.yaml` reference |
| `providers` | LLM providers, models and credentials |
| `trust` | What agents may touch and what is not sandboxed |
| `logs` | The session audit trail and how to query it |

`faber help <command>` (for example `faber help roadmap run`) shows that command's
`--help`. `faber --help` lists all commands; `faber --version` prints the version.
