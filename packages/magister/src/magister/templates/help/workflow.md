# Workflow

From a ticket to a merged pull request. Approvers are the chat user ids in `approvers`
(`magister help config`); every state-changing step checks the sender of the chat message.

| Step | Trigger | What happens |
| --- | --- | --- |
| Intake | `@magister run PROJ-123` (approver) | Refused for duplicates and while another session is active. The agent judges whether the ticket has observable outcomes and testable acceptance criteria or Given/When/Then scenarios; if not, it posts the exact missing pieces. If it does, the ticket text is passed verbatim to `faber run --objective-file`; Magister never writes or rewrites objectives. |
| Plan review | Faber stops at `task_approval` | `audit_plan` runs the mechanical checks: parallel tasks sharing a `mutates_modules` lock, a shared module without a contract, human-owned files, empty test plans, no plan. If any fail, the plan is auto-rejected with those findings as feedback, at most `limits.max_auto_rejects` times (counted in `magister.db`). Then the plan summary is posted for an approver to `approve`, `reject <reason>` or `abort`. |
| Blocked / environment | exit 11 / 12 | `faber doctor --export --json` findings are posted; raw logs never are. Approvers reply `retry [task] <guidance>`, `resume`, `replan <guidance>` or `abort`, which run `faber run --decision … --gate blocked --task …`. The session is marked running before each decision, so after a crash Magister asks Faber where it stopped instead of sending the decision again. |
| Conflict / verification | `merge_conflict` or `verification` gate | For `merge_conflict`, the cause, task, files, shortened redacted details and conflicted code regions are posted; an approver replies `resolve [instructions]` (when Faber offers it) or `abort`. A paused step also stops here: `resume` runs it again. When setup failed (the test run could not judge the plan's stubs), the failure output is posted and an approver can reply `replan <instructions>` (the instructions are written to a file under `.magister/`; Faber sends them and the failure to the architect, and the revised plan returns to plan review), `resume` or `abort`. If the error is on the base branch, `replan` cannot help: `abort`, commit the fix to the base branch, then `run <ticket> --restart`. `resolve` stops at `conflict_resolution`: the diff and check results are posted. `approve` commits only a fully displayed, passing proposal. For a truncated diff, use the posted Git command in the sandbox and request a smaller proposal with `reject <reason>`. `abort` ends the session. `verification` can only be aborted from chat; fixing it needs an interactive `faber run`. |
| Integration | `integration` gate | Magister approves the gate, pushes `integration.verified_commit` by SHA (fast-forward only) to `<pr_branch_prefix>/<session>`, opens the PR, links it on the ticket, snapshots the context bundle into `magister.db`, then runs `faber gc -y`. Each step is journaled, so a restart neither repeats nor skips one. |
| Review follow-up | `@magister address-pr PROJ-123` (approver) | Only unresolved, non-outdated comments from `review_authors` are written to `review_comments.json`, next to the stored `context_bundle.json`, and `faber review-fix` runs. Its commit is pushed only if it builds directly on the PR head and touches no human-owned file. The validated result is stored before the push, so a restart finishes that exact push; if a review-fix commit was never validated, Magister asks for manual reconciliation instead of a retry that cannot succeed. Unresolved comments and their reasons are posted in the thread. |

Session states in `magister.db`: `running`, `plan_review`, `blocked`, `environment`,
`conflict_review`, `integration`,
`pr_open`, `addressing`, `aborted`, `failed`. Only one session may occupy the sandbox at a time.

`run <ticket> --restart` starts a ticket again; it only works once the ticket's session has been
aborted or has failed (Magister runs `faber reset -s <session> -y` first).

## After a restart

`magister serve` first recovers: sessions marked running are continued with `faber run -s <id>
--non-interactive` (Faber resumes where it stopped and never re-applies a recorded decision),
and a pending review fix either finishes its validated push or is reported for manual
reconciliation. Chat events already handled are never replayed.
