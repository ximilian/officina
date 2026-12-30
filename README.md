# officina

*Officina* (Latin: workshop) is a uv workspace for an AI-assisted delivery pipeline: Faber builds
features with a strict TDD loop inside a Canonical Workshop sandbox and fixes PR review comments;
Magister drives it from chat, tracker and forge on the host. Faber was formerly called
faberflow; its review fixer was a separate tool and is now `faber review-fix`.

| Package | Dist | Runs on | Guide |
| --- | --- | --- | --- |
| [`faber`](packages/faber/README.md) | `officina-faber` | sandbox (and host for `init` / `bootstrap`) | TDD pipeline, `faber review-fix`; `faber help` |
| [`magister`](packages/magister/README.md) | `officina-magister` | host | Mattermost/Jira/Vikunja/GitHub/Forgejo orchestrator; `magister help` |
| [`pacta`](packages/pacta/README.md) | `officina-pacta` | both | Shared JSON contracts (Pydantic only), schemas and fixtures |

All packages share one version and the GPL-3.0-or-later [license](LICENSE).

## Architecture

The host and the sandbox never import each other. Magister passes untrusted text into the sandbox
only as files under `<clone>/.magister/`, runs fixed `faber` command lines over `workshop exec` and
reads one JSON document back. The only shared code is Pacta.

```mermaid
flowchart LR
    classDef ext fill:#EEE9ED,color:#5E2750

    subgraph Host["Host (Juju machine)"]
        MM[Mattermost]:::ext & TR[Jira / Vikunja]:::ext & FG[GitHub / Forgejo]:::ext --- M[magister<br/>agent + guarded tools]
        M --- DB[(magister.db<br/>private state)]
        M -- git push by SHA --> FG
    end
    subgraph Sandbox["Workshop sandbox (/project)"]
        F[faber run<br/>TDD pipeline]
        RF[faber review-fix]
        S[(state.db<br/>sandbox-local)]
        F --- S
    end
    M -- "workshop exec: faber run … --non-interactive" --> F
    M -- "workshop exec: faber review-fix …" --> RF
    F -. status JSON .-> M
    RF -. ReviewResult JSON .-> M
    P{{pacta}} -. models .- M & RF
```

| Concern | Where |
| --- | --- |
| Secrets for chat, tracker, forge and Magister's LLM | host only; never reach the sandbox |
| Faber's provider credentials, tests, formatters | sandbox only |
| Pushes | host, by verified SHA, fast-forward only |
| Contracts | `packages/pacta` (models, `schema/`, `fixtures/`) |

## Quickstart

```bash
git clone https://github.com/ximilian/officina && cd officina
make install                       # uv sync --all-packages
uv run faber --help                # the pipeline (see packages/faber/README.md)
uv run magister --help             # the orchestrator (see packages/magister/README.md)
```

In a project: `faber init`, `faber bootstrap` (installs the Faber and Pacta wheels into the
sandbox), `faber shell`, then `faber run -s <id> -o "<goal>"`. To drive it from chat, configure
`magister.yaml` and run `magister serve` (`magister help deploy`).

## Development

| Command | Does |
| --- | --- |
| `make install` | Sync every package and the dev group |
| `make format` / `make format-fix` | Format (and autofix) all packages |
| `make lint`, `make typecheck`, `make format-check` | ruff, pyright, format check |
| `make test-fast` | Every package's tests, skipping `go`/`kotlin` |
| `make test` | Every package's full test suite |
| `make check` | lint + typecheck + format-check + test |
| `make schema` | Re-export Pacta's schemas and fixtures |
| `make build` | `uv build --all-packages` into `dist/` |

Each package's tests run in their own pytest process, in parallel (`pytest-xdist`). Releases: [RELEASING.md](RELEASING.md);
conventions and invariants: [AGENTS.md](AGENTS.md).
