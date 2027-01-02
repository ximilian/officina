# Contracts with Faber

Magister talks to Faber only through command lines run with `workshop exec` in the project mount
(`/project`) and the JSON they print. It never imports Faber; the shared document models are in
the `officina-pacta` package, whose contracts use Pydantic only.

## Faber's headless CLI

| Command | Used for |
| --- | --- |
| `faber run -s <id> --objective-file <f> --non-interactive` | Start a session |
| `faber run -s <id> --non-interactive` | Continue a session |
| `faber run -s <id> --decision <action> --gate <task_approval\|integration\|blocked\|merge_conflict\|verification\|conflict_resolution> [--task T] [--feedback-file F]` | Answer a gate (`merge_conflict` takes `resolve`, `resume`, `abort` and, for a failed setup, `replan` with `--feedback-file`) |
| `faber status -s <id> --json` | Where a session stopped |
| `faber doctor -s <id> --export --json` | Redacted findings for chat |
| `faber reset -s <id> -y`, `faber gc -y` | Restart a ticket, clean up after integration |
| `faber --version` | `magister check` |

`run` exits `0` finished, `10` gate, `11` blocked, `12` environment, `13` aborted, and prints the
`status --json` document (`schema: 1`). Magister reads it leniently (fields Faber adds within
schema 1 are ignored); any other exit code or a missing document is an error.

## Telemetry

With `telemetry.enabled`, Magister prefixes `run` and `review-fix` with `FABER_TELEMETRY=1` and,
when it exports, `TRACEPARENT=…`. Faber appends OTLP/JSON trace documents, one per line, to
`.faber/telemetry/<session_id>.otlp.jsonl`; Magister relays them to `<endpoint>/v1/traces`.
The file holds metadata only. `review-fix` writes no spans.

## `faber review-fix`

```
faber review-fix --branch <pr_branch> --context-file .magister/<id>/context_bundle.json \
    --comments-file .magister/<id>/review_comments.json --non-interactive
```

| Document | Pacta model | Direction |
| --- | --- | --- |
| `context_bundle.json` | `ContextBundle` | Magister → Faber: snapshot of the session taken at integration (objective, plan, test plans, architecture doc, verified commit) |
| `review_comments.json` | `ReviewComments` | Magister → Faber: the PR head (`base_commit`) and up to 100 comments |
| stdout | `ReviewResult` | Faber → Magister: exactly one JSON object |

Exit codes: `0` fixed, `10` needs_human, `1` failed, each with exactly one `ReviewResult`; the
exit code must match `status`, and every comment id must come from the input, else Magister
treats the run as failed. All documents carry `schema_version: 1`; the models reject unknown
fields.

## Changing a contract

Change the models in `packages/pacta/src/pacta/__init__.py`, run `make schema` and commit the
models, `packages/pacta/schema/` and `packages/pacta/fixtures/` together. Pacta's tests fail when
they differ. Additive changes keep version 1; a breaking change bumps it and needs both Faber and
Magister updated in the same release.
