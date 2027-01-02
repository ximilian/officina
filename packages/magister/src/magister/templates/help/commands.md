# Command reference

## Chat commands

Post them in a configured Mattermost channel, mentioning the bot (`@magister <command>`). Inside a
session's thread the ticket id can be left out. *Approver* commands are refused for anyone not in
`approvers`.

| Message | Who | What Magister does |
| --- | --- | --- |
| `run <ticket>` | approver | Intake check, then `faber run -s <session> --objective-file … --non-interactive` |
| `run <ticket> --restart` | approver | Start again an aborted or failed ticket (`faber reset`, then `run`) |
| `approve` | approver | Answer the plan gate, or commit a proposed conflict resolution |
| `reject <reason>` | approver | Reject the plan or resolution with the reason as feedback |
| `resolve [instructions]` | approver | Have Faber propose a fix for a merge conflict (`--decision resolve`) |
| `abort` | approver | Abort the session at the plan, `merge_conflict`, `conflict_resolution` or `verification` gate, or while blocked |
| `retry [task] <guidance>` | approver | Retry a blocked task with the guidance (`--gate blocked --task …`) |
| `resume [task]` | approver | Re-run the paused step of a blocked task, or of the session at `merge_conflict`, after a fix |
| `replan <guidance>` | approver | Send a blocked session back to planning; also the answer to a failed setup at `merge_conflict` (`--decision replan`, the instructions and the failure output go to the architect; the guidance is required) |
| `diagnose` | anyone | Post the redacted `faber doctor --export --json` findings |
| `address-pr <ticket>` | approver | Run `faber review-fix` on the PR's review comments and push a validated fix |
| `status [ticket]` | anyone | Magister's record of the session and Faber's last stop |
| `help` | anyone | The command table |

## CLI

Every command that takes `-c, --config <file>` reads `magister.yaml` (default `magister.yaml`,
or the `MAGISTER_CONFIG` environment variable).

| Command | Option / argument | Default | Effect |
| --- | --- | --- | --- |
| `version` | | | Print the version and, when known, the commit (`<version>.<commit>`) |
| `serve` | `-c, --config <file>` | `magister.yaml` | Log the version, take the clone's lock, recover interrupted work, then poll chat every `limits.poll_seconds` and handle `@magister` commands until stopped. Reads the chat, tracker, forge and LLM secrets (`magister help deploy`) |
| `check` | `-c, --config <file>` | `magister.yaml` | Validate the config and print `faber: <version>` from `faber --version` in the sandbox; exit 1 if the config is invalid, the sandbox is unreachable or Faber is missing |
| `sessions` | `-c, --config <file>` | `magister.yaml` | Print the sessions in `magister.db`: a table on a terminal, otherwise JSON lines (`ticket_id`, `session_id`, `status`, `pr_branch`, `pr_url`, `updated_at`) |
| `status` | `<ticket>`, `-c, --config <file>` | `magister.yaml` | Run `faber status --json` in the sandbox and print the redacted summary (tables on a terminal, otherwise JSON); works while a run is in progress |
| `logs` | `<ticket>`, `-c, --config <file>` | `magister.yaml` | Print the stderr of the ticket's `faber run` and `review-fix` runs, kept 30 days in the private state dir |
| `logs` | `-f, --follow` | off | Keep printing new output until interrupted |
| `logs` | `--events` | off | Show Faber's telemetry spans instead (needs `telemetry.enabled`); a span appears when it ends |
| `schema export` | `[directory]` | `contracts` | Write the Pacta JSON Schema (`schema/*.schema.json`) and fixtures (`fixtures/*.json`) into the directory; `make schema` uses `packages/pacta` |
| `help` | `[topic or command...]` | overview | Show this guide; a topic name shows that topic, a command name its `--help` |

On a terminal, `check`, `sessions`, `status` and `help` use Faber's tables, panels and Markdown
rendering; piped or redirected output is plain.

Exit codes: `0` success, `1` an expected error (configuration, sandbox), `2` invalid usage.
