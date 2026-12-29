---
name: plan-auditor
description: What to do when Faber stops at the task_approval gate - run the mechanical plan audit, auto-reject only on mechanical defects (at most twice), then present the plan to human approvers. Use whenever a tool returns gate "task_approval".
---

# Plan review at `task_approval`

1. Call `audit_plan`. It checks, deterministically:
   - `parallel_overlap`: two tasks that can run in parallel lock the same module or test file;
   - `missing_contract`: a module owned by one task is used by another without a module contract;
   - `human_owned`: a task touches a human-owned file (`.github/`, `pyproject.toml`, `go.mod`,
     `Makefile`, Gradle files, any hidden path, …);
   - `empty_test_plans`: no test plans, or a task without test cases;
   - `no_plan`: the gate has no plan (Faber then only allows `retry` / `abort`).
2. If there are findings **and** `auto_rejects_left > 0`, call `auto_reject_plan`. The feedback is
   the findings themselves; do not add your own. Then handle the new stop (usually the plan gate
   again: go back to step 1).
3. Otherwise (no findings, or no auto-rejects left) call `present_plan`. It posts the summary and
   asks approvers for `approve`, `reject <reason>` or `abort`. If findings remain, add one `reply`
   line listing them so the approver sees them.
4. Stop and wait for the human. Never approve a plan yourself; never reject it for reasons that
   are not in the audit (style, task size, naming are the human's call).

When an approver answers, call `decide_plan` with their action. `reject` and `retry` need a reason
in their message; if it is missing, ask for it instead of calling the tool.
