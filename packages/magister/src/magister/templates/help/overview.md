# Magister

Magister is the host-side orchestrator of a Faber project. One Magister serves one git repository
on one host (for example a Juju machine). It takes `@magister` commands in Mattermost, reads
tickets from Jira or Vikunja, drives `faber run` and `faber review-fix` inside the project's
Canonical Workshop sandbox over `workshop exec`, and opens and updates pull requests on GitHub or
Forgejo.

The agent is a LangChain Deep Agent with packaged instructions and three skills. It acts only
through guarded tools; every rule that matters is enforced in code (`magister help security`).
Magister never imports Faber: the two share only the Pacta documents
(`magister help contracts`).

## Typical setup

| Where | Command | Purpose |
| --- | --- | --- |
| host | `faber init`, `faber bootstrap` | Prepare the project clone and its sandbox (installs Faber there) |
| host | `magister check -c magister.yaml` | Validate the config and report the Faber version in the sandbox |
| host | `magister serve -c magister.yaml` | Poll chat and handle commands until stopped |
| chat | `@magister run PROJ-123` | Start a ticket (`magister help workflow`) |
| host | `magister sessions -c magister.yaml` | List the sessions in `magister.db` |

`magister help <command>` (for example `magister help schema export`) shows that command's
`--help`. `magister --help` lists all commands.
