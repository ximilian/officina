# Deployment

## Local quickstart

From an officina checkout:

```bash
make install
docker compose -f packages/magister/deploy/docker-compose.yml up -d   # Mattermost :8065, Vikunja :3456, Forgejo :3000
```

1. Create a bot account in Mattermost and give it a channel.
2. In Vikunja, create a user and a project with a ticket. In Forgejo, create a user and a
   repository, plus a token with repository write access.
3. Clone the repository on the host and run `faber init` and `faber bootstrap` in it. Bootstrap
   installs the Faber and Pacta wheels, which include `faber review-fix`, into the sandbox.
4. Copy `deploy/magister.example.yaml` to `magister.yaml` and fill in the ids.
5. Provide the secrets (below), then:

```bash
uv run magister check -c magister.yaml   # sandbox reachable, faber installed
uv run magister serve -c magister.yaml
```

Then post `@magister run <ticket>` in the channel.

## End-to-end setup

Needed against real servers, on top of the quickstart:

- **Mattermost:** add the bot to the team and to every channel in `channel_ids`. `approvers` takes
  user ids.
- **Vikunja:** the project's Kanban view needs a bucket for each title in `tracker.states`. The API
  token needs read and write access to projects, tasks and task comments.
- **Forgejo:** the token needs `write:repository` and `write:issue`. `review_authors` should name an
  account other than the token's.
- **Host git:** pushes use host git, not the forge token. Over HTTP, set a credential helper in the
  global `~/.gitconfig`; the clone's config is pinned.
- **Faber's LLM key:** export it in the sandbox's `~/.profile`. Magister runs Faber in a login
  shell and does not pass provider keys from the host.

## Juju machine

The Juju machine is the host. Nobody needs SSH into the sandbox: every interaction goes through
`workshop exec` (Magister) or `juju exec` (operators).

```bash
juju add-machine --constraints "cores=4 mem=8G root-disk=60G" \
  --base ubuntu@26.04 --cloud-init deploy/juju/cloud-init.yaml   # LXD, workshop, uv
deploy/juju/install.sh <machine> <project-git-url>               # officina; faber + magister; bootstrap
juju scp magister.yaml <machine>:/home/ubuntu/.config/magister/magister.yaml
juju scp deploy/magister.service <machine>:/home/ubuntu/.config/systemd/user/magister.service
juju exec --machine <machine> -- sudo -iu ubuntu systemctl --user enable --now magister
```

`install.sh` copies the officina checkout (`OFFICINA_SRC`, default: the checkout it lives in) to
`~/src/officina`, installs `officina-faber` (editable, with Pacta) and `officina-magister` (with
Pacta) as uv tools on the host, clones the project and runs `faber bootstrap`, which builds the
Faber and Pacta wheels and installs them in the sandbox. Re-run it to upgrade.
It records the checkout's commit, so `magister version` on the machine should match the one in the
checkout.

The machine's git remote must accept pushes from the host. Use a deploy key, or a credential helper
configured outside the clone (the clone's config is pinned and must not hold credentials). Faber's
LLM key goes in the sandbox's environment (`faber help providers` in the sandbox).

## Credentials

Each secret is read from the environment, or else from the keyring:

```bash
secret-tool store --label='magister <account>' service magister account <account>
```

| Variable | Account | Used by |
| --- | --- | --- |
| `MAGISTER_CHAT_TOKEN` | `chat` | Mattermost bot token |
| `MAGISTER_TRACKER_TOKEN` | `tracker` | Jira API token (with `tracker.email`) / Vikunja token |
| `MAGISTER_FORGE_TOKEN` | `forge` | GitHub / Forgejo token |
| `MAGISTER_LLM_API_KEY` | `llm` | OpenRouter / OpenAI key for the Magister agent |
| `MAGISTER_CONFIG` | – | Default `--config` path (not a secret) |

With systemd, put the variables in `~/.config/magister/env` (mode 600); `deploy/magister.service`
reads it as an `EnvironmentFile`.
