# AGENTS.md

officina: uv workspace with three packages that share one version. Overview and architecture:
[README.md](README.md). Package rules: [`packages/faber/AGENTS.md`](packages/faber/AGENTS.md),
[`packages/magister/AGENTS.md`](packages/magister/AGENTS.md). Those files cover only what is
specific to their package; this one applies everywhere.

## Working Agreement

- Edit and test freely. **Never commit, amend or push**; leave that to the user.
- Ask before touching any item under a package's "Invariants", adding or changing a dependency,
  adding a new module, or changing a Pacta contract.
- Keep diffs focused. Small cleanups in files you are already editing are fine; no speculative
  abstractions or unrelated refactors. Mention unrelated problems instead of fixing them.
- Done means: behavior change has a regression test, docs are updated (README, help topics,
  package checklists), and `make check` passes. Report what you ran.

## Stack & Commands

Python ≥ 3.14, `uv` workspace (`uv_build`), Typer, Pydantic v2. Use `uv run`, never bare
`pip`/`python`. Run everything from the root:

```bash
make install     # uv sync --all-packages
make test-fast   # every package, skipping `go`/`kotlin` tests (no Go/JDK needed)
make test        # every package's full suite
make check       # lint + typecheck + format-check + test; run before reporting done
make format      # ruff format all packages
make schema      # re-export packages/pacta/{schema,fixtures} after changing a model
```

## Workspace layout

| Path | Package | Role |
| --- | --- | --- |
| `packages/pacta` | `officina-pacta` (`pacta`) | Shared JSON contracts (Pydantic) and CLI look (`pacta.ui`, Rich) |
| `packages/faber` | `officina-faber` (`faber`) | Sandbox: TDD pipeline and `faber review-fix` |
| `packages/magister` | `officina-magister` (`magister`) | Host: chat/tracker/forge orchestrator |

Shared ruff, pyright and pytest settings and the dev group live in the root `pyproject.toml`;
internal dependencies use `[tool.uv.sources] … { workspace = true }`. Each package's `tests/` runs
in its own pytest process (`make test`).

## Host/sandbox boundary

- Magister never imports Faber, and `officina-faber` is never a Magister dependency (direct or
  transitive); `packages/magister/tests/test_isolation.py` enforces both.
- Everything the two exchange goes through Pacta. A contract change updates the model, its
  `schema/` and `fixtures/` (`make schema`) and both sides in the same change; additive changes
  keep `schema_version: 1`, breaking ones bump it.
- The review fixer is `faber review-fix` (`faber.review_fix`).

## Conventions

- Ruff: line length 80, rules `E,F,I,B,UP,SIM,RUF`. `from __future__ import annotations`, full type hints.
- snake_case modules/functions, PascalCase classes, UPPER_SNAKE_CASE constants.
- Comments: only *why* for non-obvious logic or architectural decisions; never narrate the code.
- Tests use the package's fixtures and fakes; never live providers, servers or credentials.

## Versions and releases

- One version for every package (`packages/*/pyproject.toml`), managed by release-please from the
  root (`release-please-config.json`, `CHANGELOG.md`); see [RELEASING.md](RELEASING.md). Runtime
  versions come from `importlib.metadata`.
- Conventional Commits with a scope (for messages you draft): `faber`, `review-fix`, `magister`,
  `pacta`, `docs`, `ci`, `deps`, e.g. `feat(review-fix): …`, `fix(magister): …`.
