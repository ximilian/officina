# Adapters

`type` selects the adapter of each section; the other keys are its options and are validated
strictly. URLs must be plain `http(s)://host[/path]` without credentials. Tokens never go in the
file (`magister help deploy`).

## chat

| `type` | Option | Default | Meaning |
| --- | --- | --- | --- |
| `mattermost` | `url` | required | Server URL |
| | `channel_ids` | required | Channels Magister listens and answers in |
| | `team` | none | Team name (optional; channels are selected by `channel_ids`) |
| | `bot_username` | the token's user | Name in `@<bot> <command>` mentions |

Only messages that mention the bot are commands; the mention is stripped before parsing. Replies
go to the message's thread; long replies are truncated.

## tracker

| `type` | Option | Default | Meaning |
| --- | --- | --- | --- |
| `jira` | `url` | required | Site URL, e.g. `https://example.atlassian.net` |
| | `email` | required | Account the API token belongs to |
| | `project` | any | Project key; ticket ids must then start with `<project>-` |
| | `transitions` | `{}` | Jira transition name per state (`in_progress`, `in_review`, `done`, `blocked`) |
| `vikunja` | `url` | required | Server URL |
| | `project` | required | Project title (must be unique) |
| | `key_prefix` | required | Ticket ids are `<key_prefix>-<task index>` (e.g. `PROJ-12`) or a numeric task id |
| | `view` | `Kanban` | Kanban view whose buckets are the states |
| | `states` | `{}` | Bucket title per state; `done` may be left out |

Magister reads the ticket, comments on it, links the PR and moves it through the mapped states.

## forge

| `type` | Option | Default | Meaning |
| --- | --- | --- | --- |
| `github` | `repo` | required | `owner/name` |
| | `url` | `https://api.github.com` | REST base; for Enterprise Server `https://<host>/api/v3` |
| `forgejo` | `url` | required | Server URL |
| | `repo` | required | `owner/name` |

Magister finds, opens and updates PRs, reads review comments (unresolved, non-outdated, from
`review_authors`) and comments on PRs. Pushes go through host git, not the forge API.
