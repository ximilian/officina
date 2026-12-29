# Environment and paths

| Name | Where | Meaning |
| --- | --- | --- |
| `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `COPILOT_GITHUB_TOKEN` / `GH_TOKEN` / `GITHUB_TOKEN` | sandbox | Provider credentials (`faber help providers`); never forwarded to tests |
| `FABER_ALLOW_SHARED_STATE=1` | any | Allow `state.db` on a shared mount (used by the test suite; unsafe otherwise) |
| `~/.local/state/faber/<project>-<hash>/` | sandbox | Sandbox-local storage holding `state.db`; `.faber/state.db` is a symlink into it |
| `.faber/vendor/` | host, sandbox (`/project/.faber/vendor/`) | Faber and Pacta wheels of a source checkout, built by `bootstrap`; gitignored |
| `~/.local/bin/faber` | sandbox | Executable installed by `uv tool install`; on the login shell's `PATH` |
| `XDG_CACHE_HOME` | any | Cache location for the built Go `go/ast` helper and the Kotlin parser helper |
| `FABER_KTAST_LIBS` | any | Directory with the pinned Kotlin compiler jars, to build the Kotlin helper offline |
| `JAVA_HOME`, `ANDROID_HOME`, `ANDROID_SDK_ROOT`, `GRADLE_USER_HOME`, `GRADLE_OPTS` | sandbox | Forwarded to test commands (`faber help kotlin`) |

## Project files

| Path | Purpose |
| --- | --- |
| `.faber/config.yaml` | Configuration (`faber help config`) |
| `.faber/project_style.md` | Style guide appended to every agent system prompt |
| `.faber/prompts/*.md` | Overrides of the packaged agent prompts |
| `.faber/roadmap.yaml` | Default roadmap (`faber help roadmap`) |
| `.faber/roadmap*.yaml` | Further milestones; `roadmap status` reports on all of them, ordered by file name |
| `.faber/session` | Last session id used |
| `.faber/worktrees/<session>/` | Task and `_integration` worktrees |
| `.faber/logs/<session>/` | Audit trail (`faber help logs`); erased by `reset` |
| `.faber/cost/ledger.jsonl` | Cost ledger, one line per billed LLM call (`faber help logs`); kept by `reset`, gitignored |
| `.faber/review-fix/worktrees/<branch>/` | Throwaway worktree of one `review-fix` run; removed when it ends |
| `.faber/review-fix/logs/` | `review-fix` audit events (`faber help logs`); excluded via `.git/info/exclude` |

## Faber in the sandbox

`faber bootstrap` installs the Faber that runs it into the sandbox with
`uv tool install --force --reinstall`, then runs `faber version` in a login shell to prove it is
on `PATH`. Which build is installed depends on how the host Faber was installed:

| Host install | Sandbox gets | Typical use |
| --- | --- | --- |
| Source checkout (`uv run faber` in officina, `uv tool install --editable packages/faber`) | Wheels of `packages/faber` and its sibling `packages/pacta` built with `uv build --wheel` into `.faber/vendor/`, installed from `/project/.faber/vendor/` (Pacta with `--with`) | Developing Faber: edit, then re-run `faber bootstrap` |
| Any other install (release wheels, `pip`) | The Faber and Pacta wheels of the same release (`<host version>`), downloaded from the officina GitHub Release `v<host version>` | Using a released Faber |

The `copilot` extra is added when any agent in `llm` uses the `copilot` provider. The host needs
`uv` to build the wheels; the sandbox needs network access to GitHub (release installs) and to the
package index for the dependencies.
The wheels are rebuilt and reinstalled on every `bootstrap` or `install` and stamped with the git
commit hash (`faber version` prints `0.1.0.<hash>`). Nothing is installed into your project's
environment.
