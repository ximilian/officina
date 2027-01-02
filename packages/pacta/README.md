# officina-pacta

Pacta (Latin: "agreements") holds the JSON documents that Magister (host) and Faber (sandbox)
exchange. It depends only on Pydantic and Rich, so both sides can install it without importing each
other. `pacta.ui` holds the terminal styles and rendering shared by both command lines; it is not part
of the contract and `import pacta` does not load it.

| Document | Written by | Read by | Model |
| --- | --- | --- | --- |
| `context_bundle.json` | Magister (snapshot taken at integration) | `faber review-fix --context-file` | `ContextBundle` |
| `review_comments.json` | Magister (unresolved PR comments) | `faber review-fix --comments-file` | `ReviewComments` |
| stdout of `faber review-fix` | Faber | Magister | `ReviewResult` |

Every document carries `schema_version: X`. Additive changes keep version `X`; a breaking change
bumps it. `REVIEW_EXIT` maps a `ReviewResult` status to the exit code that comes with it:
`0` fixed, `10` needs_human, `1` failed.

`schema/*.schema.json` and `fixtures/*.json` are the published form of the contract, exported from
the models. After changing a model, re-export from the repository root and commit models, schemas
and fixtures together:

```bash
make schema
```

`tests/test_contracts.py` fails when the exported files are stale, when a fixture does not validate,
or when a model's consistency rules regress.
