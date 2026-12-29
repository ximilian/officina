# Security

- **Host/sandbox split.** Magister never imports Faber and never runs repository code or tests on
  the host. Host git runs with hooks, fsmonitor and `ext::` disabled. The clone's git config is
  pinned by hash, so a sandbox edit to `.git/config` stops git instead of running.
- **Secrets stay on the host.** Chat, tracker, forge and LLM secrets never reach the sandbox: child
  processes get an environment with every `MAGISTER_*` and provider key removed.
- **Untrusted text travels in files.** Ticket text, feedback and review comments go into the
  sandbox only as files under `<clone>/.magister/`, written without following symlinks, never as
  argv. Arguments are validated identifiers, branch names and `.magister/` paths.
- **Who acts is the chat event's sender.** Every state-changing tool checks `sender_id` against
  `approvers`, including automatic plan rejection and integration approval.
- **The agent chooses no values.** It never supplies SHAs, branches, paths or plan payloads; tools
  read them from `magister.db`, the event, or Faber's JSON. Its filesystem holds only its skills,
  read-only.
- **Only verified commits are pushed**, by SHA and fast-forward only: Faber's
  `integration.verified_commit`, or a `faber review-fix` commit that builds directly on the PR head
  and touches no human-owned file. A transport failure leaves a validated review fix in
  `addressing`; recovery retries the same SHA without running review-fix again. A divergent
  remote requires manual reconciliation.
- **Chat gets redacted fields only**: from `faber status --json` and `faber doctor --export --json`,
  never raw logs.
- **Private state.** `magister.db`, the lock and the git-config pin live in
  `$XDG_STATE_HOME/magister/<repo>-<hash>/`, outside the clone and out of the sandbox's reach.
  One `magister serve` per clone holds the lock.
