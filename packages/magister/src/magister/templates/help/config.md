# magister.yaml

One file per repository; it holds no secrets (`magister help deploy`). Unknown keys are rejected,
except inside the adapter sections. Start from `deploy/magister.example.yaml`.

| Key | Default | Meaning |
| --- | --- | --- |
| `version` | `1` | Format version; must be 1 |
| `telemetry.enabled` | `false` | Ask Faber for telemetry spans; old files are removed after 30 days |
| `telemetry.endpoint` | `OTEL_EXPORTER_OTLP_ENDPOINT` | OTLP/HTTP base URL to export traces and metrics to; needs `officina-magister[otel]`. `OTEL_EXPORTER_OTLP_HEADERS` is honored |
| `project.clone` | required | Host path of the git clone; it is the sandbox's project mount |
| `project.sandbox` | required | Workshop name, i.e. `sandbox.name` in `.faber/config.yaml` (`faber` by default) |
| `project.base_branch` | `main` | Branch PRs target |
| `project.pr_branch_prefix` | `feat` | PRs come from `<prefix>/<session-id>` |
| `project.workshop` | `workshop` | The `workshop` executable |
| `chat`, `tracker`, `forge` | required | Adapter sections: `type` plus its options (`magister help adapters`) |
| `approvers` | required, at least one | Chat user ids (not usernames) allowed to run state-changing commands |
| `review_authors` | `[]` | Forge logins whose review comments reach `faber review-fix`; empty means nobody's |
| `agent.provider` | `openrouter` | `openrouter` or `openai`, for Magister's own agent |
| `agent.model` | `anthropic/claude-sonnet-4.5` | Model of Magister's agent |
| `agent.base_url` | provider default | Override of the provider's API base URL |
| `agent.temperature` | `0.0` | Sampling temperature |
| `agent.max_steps` | `40` | Agent steps per chat message (5–200) |
| `limits.max_auto_rejects` | `2` | Mechanical plan rejections before a human must decide (0–5) |
| `limits.poll_seconds` | `10` | Chat polling interval |

The session id is derived from the ticket id. Faber's own settings (models, limits, test command)
live in the project's `.faber/config.yaml` (`faber help config` in the sandbox).
