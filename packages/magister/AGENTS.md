# AGENTS.md (magister)

Magister: host-side orchestrator that drives Faber (`faber run` and `faber review-fix`) inside a
Canonical Workshop sandbox over `workshop exec`, and talks to chat (Mattermost), tracker (Jira /
Vikunja) and forge (GitHub / Forgejo). Architecture: [README.md](README.md). The working
agreement, commands and commit rules are in the [root AGENTS.md](../../AGENTS.md).

## Stack

Typer, Pydantic v2, httpx, deepagents (LangGraph) + langchain-openai; the documents exchanged with
Faber come from `pacta`. No dependency on `officina-faber`.

## Invariants (ask before touching)

- Magister never imports Faber and never runs repository code or tests on the host;
  `tests/test_isolation.py` guards the imports and the resolved dependencies.
- Chat, tracker and forge tokens never reach the sandbox: subprocesses get `process.child_env()`
  only, and untrusted text reaches the sandbox through files under `<clone>/.magister/`, never argv.
- Run logs and `.faber/telemetry/` are sandbox output: shown to the operator or relayed to the
  collector, never sent to chat.
- `magister.db` and the git-config pin live in the private state dir, outside the clone.
- The agent never chooses identities, SHAs, branches, paths or gate payloads: tools take them from
  the chat event, `magister.db`, or Faber's JSON (`faber run`, `faber review-fix`). Every
  state-mutating tool checks `approvers` against the event's `sender_id`.
- Only Faber's `integration.verified_commit` or a validated `faber review-fix` `commit_sha` is
  pushed, by SHA, fast-forward only.
- `faber review-fix` must exit `0`, `10` or `1` with exactly one `ReviewResult` on stdout whose
  status matches the exit code and whose comment ids come from the input; anything else is a
  failure.
- Chat only ever receives redacted Faber JSON fields (`status --json`, `doctor --json`), never
  raw logs.
- Tests use fakes and `httpx.MockTransport`; never live servers or credentials.

## Pacta

- Use the `pacta` models for every document exchanged with `faber review-fix`; never redefine them
  here. Changing one is a contract change (see the root AGENTS.md): models, schemas and fixtures
  in `packages/pacta` change together (`make schema`).
- Faber's status and doctor documents are read leniently in `sandbox.py` (Faber may add fields
  within schema 1); they are not Pacta models.

## Checklists

**CLI command/option or chat command:** implement in `cli.py` / `operations.py` + `tools.py` →
test → update `src/magister/templates/help/` (`commands.md` must list every CLI command and option
and every chat command; `tests/test_help.py` checks it) and `agent/instructions.md` → README if
user-visible.

**Faber command line:** change it only in `sandbox.py`, with a command-line test in
`tests/test_sandbox.py`, and keep `templates/help/contracts.md` and the skills in step.
