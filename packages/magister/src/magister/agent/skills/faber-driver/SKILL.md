---
name: faber-driver
description: How Magister starts and drives a Faber session in the Workshop sandbox and reacts to each stop (gate, blocked, environment, aborted, finished). Use for `run`, `approve`, `reject`, `abort`, `retry`, `resume`, `replan` and `diagnose` requests.
---

# Driving Faber

Faber runs inside the sandbox; Magister's tools call it with `workshop exec` and its headless
JSON protocol. You never build command lines: each tool runs one fixed command.

| Tool | Sandbox command |
| --- | --- |
| `start_session` | `faber run -s <id> --objective-file .magister/<id>/objective.md --non-interactive` |
| `decide_plan` | `faber run -s <id> --decision <action> --gate task_approval [--feedback-file F]` |
| `resume_blocked` | `faber run -s <id> --decision <action> --gate blocked --task <task> [--feedback-file F]` |
| `resolve_conflict` | `faber run -s <id> --decision resolve --gate merge_conflict [--feedback-file F]` |
| `resume_blocked` (at `merge_conflict`) | `faber run -s <id> --decision resume\|replan --gate merge_conflict [--feedback-file F]` |
| `decide_resolution` | `faber run -s <id> --decision <action> --gate conflict_resolution [--feedback-file F]` |
| `finalize_integration` | `faber run -s <id> --decision approve --gate integration`, then push/PR/gc |
| `diagnose` | `faber doctor -s <id> --export --json` |

Exit codes the tools map for you (stdout is always one status JSON):

| Exit | `stop` | Next step |
| --- | --- | --- |
| 0 | `finished` | `finalize_integration` (it resumes where it stopped) |
| 10 | `gate` | `task_approval` → plan-auditor skill; `integration` → `finalize_integration`; `merge_conflict` → Magister posts the conflict; wait for an approver's `resolve` / `abort`, or `resume` (`resume_blocked`) for a paused step; a failed setup (`allowed_actions` has `replan`) also takes `replan <instructions>` (`resume_blocked`, instructions required); `conflict_resolution` → Magister posts the proposed diff; wait for `approve` / `reject <reason>` / `abort` (`decide_resolution`); `verification` → tell the thread it needs an interactive run in the sandbox, or an approver can `abort` |
| 11 | `blocked` | `diagnose`; wait for an approver's `retry` / `resume` / `replan` / `abort` |
| 12 | `environment` | `diagnose`; the environment must be fixed, then an approver sends `resume` |
| 13 | `aborted` | acknowledge |
| 1 / 2 | error | the tool returns `ERROR:`; relay it in one line, do not retry automatically |

## Blocked tasks

`session_status` lists blocked tasks with their `allowed_actions`. Map the human's words:

- "retry", "try again" → `retry` (their guidance is passed through verbatim).
- "resume", "continue", "env fixed" → `resume`.
- "replan" → `replan` (Faber revises the plan; it comes back to plan approval).
- "abort" / "cancel" → `abort_session`.

If several tasks are blocked and the message does not name one, ask which.

## Failed setup (`merge_conflict`, cause `verification_paused`)

The stop message already shows the failure output and the replies: `replan <instructions>`
(the architect revises the plan), `resume` (run setup again, for a transient failure) and `abort`.
Relay only those. If the error is on the base branch, not caused by the plan, `replan` cannot help:
the fix must be committed to the base branch by a person, then `abort` and
`run <ticket> --restart`. Never ask anyone to edit files in the sandbox, and never say "fix X, then
resume": nobody can do that from chat.

## Restart

`run <ticket> --restart` → `start_session(ticket, restart=True)`. The tool only allows it for
aborted or failed sessions.
