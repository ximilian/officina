# Workflow: implementing a feature from scratch

A session is one feature: plan, TDD tasks, merge, docs, verification. Faber never writes to your
base branch; the result is an integration branch you merge yourself. See `faber help gates` for
the approval steps and recovery.

## 0. Prerequisites

- Host: `git`, `uv` and the `workshop` CLI (`snap install workshop`); a Go toolchain only for Go
  projects, a JDK only for Kotlin projects (`faber help kotlin`).
- A project repository on the base branch (`git.base_branch`, default `main`).
  Its test suite should be green, but Faber tolerates pre-existing
  failures: setup records a baseline before writing any stub, and only failures
  its own stubs introduce are rejected. The final full-suite run still needs a
  fully green tree, so a pre-existing failure ends at the merge-conflict gate.
- Credentials for every provider you use (`faber help providers`), exported **inside the
  sandbox** where `run` executes. They are read from fixed environment variables only, never from
  the config. Use scoped keys; they are never forwarded to tests.

## 1. Set up once (host)

```bash
faber init                # config, style guide, prompts, docs, .gitignore entries
$EDITOR .faber/config.yaml .faber/project_style.md   # test_command, model, limits
git add -A && git commit -m "chore: faber init"
faber bootstrap           # create/launch the Workshop, link state.db, install faber in it
faber shell               # enter the sandbox (or: code --folder-uri $(faber uri))
faber version             # runs inside the sandbox
```

`init` only writes Faber's own files; your project's language, layout and dependencies are
yours. `bootstrap` makes `faber` runnable in the sandbox (`faber help environment`); re-run
it after changing Faber. Confirm the test command passes in the sandbox before starting.

## 2. Start the session (sandbox)

```bash
export OPENAI_API_KEY=...     # or OPENROUTER_API_KEY / COPILOT_GITHUB_TOKEN, per llm config
faber run -s invoice-export -o "Export an invoice as CSV, one row per line item"
```

The session id is a slug (letters, digits, `-`, `_`; at most 64 characters) and names the branches
and worktrees. The objective is what the business analyst expands: say *what* and the observable
result, not which files to edit. Large objectives plan badly; use one reviewable change per
session. Without `-s`/`-o`, `run` asks, and later calls continue the last session.

## 3-6. Approvals, TDD and merging

`run` pauses at the human gates: plan approval, blocked tasks, merge conflicts and the final
integration check. What to check and how to recover is in `faber help gates`. Watch progress
with `faber status`; `faber cost` shows what the calls of a session or feature cost.

## 7. Land it (your step)

The finished work is on `<prefix>/<session>/integration`:

```bash
git merge --no-ff faber/invoice-export/integration   # or open a PR from that branch
faber gc -y                                          # drop finished worktrees
```

Branches are kept; delete them when you no longer need them. If the base branch moved meanwhile,
resolve as usual.

## 7b. Address review comments (sandbox, optional)

If the integration branch became a pull request and reviewers left comments, `faber review-fix`
applies the fixable ones as one commit on the PR branch, after a green full suite. It reads a
context bundle and the comments from two JSON files (Magister writes them; `faber help
review-fix` has the format) and never pushes:

```bash
faber review-fix --branch feat/invoice-export --context-file .magister/ctx.json \
    --comments-file .magister/comments.json --non-interactive
git push origin feat/invoice-export          # host, after checking the commit
```

## 8. When something is wrong

Look at the session logs (`faber help logs`): `jq` for `node_error`, failing `test_run` events,
or one agent's `operation`. A "project busy" error means another mutating command is running; a
shared-state error means `state.db` is not sandbox-local (run `bootstrap`).

To recover or start over at the right granularity:

| Goal | Command |
| --- | --- |
| Unblock / retry a paused task in place | `faber run --resume` (or `faber roadmap run --resume`) |
| Wipe and restart one blocked task from scratch (keeps the session's plan and other tasks) | `faber reset-worktree <task_id> [-s <session>]` |
| Erase one entire session and re-plan it from `business_analyst` | `faber reset -s <session>` |
| Erase all sessions in the project | `faber reset` |
