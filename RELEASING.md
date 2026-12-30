# Releasing

Releases are automated by [release-please](https://github.com/googleapis/release-please). The
workspace has one version: every package (`officina-pacta`, `officina-faber`,
`officina-magister`) is released together under one tag.

1. Commit to `main` with Conventional Commits and a scope (`feat(faber): …`, `fix(review-fix): …`,
   `docs(magister): …`; scopes are listed in `AGENTS.md`). `feat` bumps the patch and `fix`
   bumps the patch too while on 0.x; a `feat!:` / `BREAKING CHANGE:` bumps the minor.
2. release-please opens/updates a release PR that bumps the version in every
   `packages/*/pyproject.toml` and in `uv.lock`, and updates `CHANGELOG.md`.
3. Merge the release PR. This creates the tag and GitHub Release, reruns CI
   (check, go, kotlin, package), builds the wheels and sdists of every package
   (`uv build --all-packages`), and attaches them to the release. When PyPI publishing is
   enabled, the same files are then uploaded to PyPI.

Install a release:

```bash
R=https://github.com/ximilian/officina/releases/download/v<version>
# sandbox (or any machine that runs Faber)
uv tool install --with "officina-pacta @ $R/officina_pacta-<version>-py3-none-any.whl" \
    "officina-faber[copilot] @ $R/officina_faber-<version>-py3-none-any.whl"
# host that runs Magister
uv tool install --with "officina-pacta @ $R/officina_pacta-<version>-py3-none-any.whl" \
    "officina-magister @ $R/officina_magister-<version>-py3-none-any.whl"
```

`faber bootstrap` installs the sandbox's Faber and Pacta from the GitHub Release of the host's
version, so it does not depend on PyPI.

## Publishing to PyPI

The `pypi` job of `.github/workflows/release-please.yml` uploads each package's release files
with `pypa/gh-action-pypi-publish` and PyPI trusted publishing (no API token), including
[attestations](https://docs.pypi.org/attestations/) that PyPI shows as each file's provenance.
It is skipped until enabled:

1. On PyPI, add a pending trusted publisher for each of `officina-pacta`, `officina-faber` and
   `officina-magister`: owner `ximilian`, repository `officina`, workflow `release-please.yml`,
   environment `pypi-pacta`, `pypi-faber` and `pypi-magister` respectively (PyPI requires a
   distinct configuration per pending publisher).
2. In the GitHub repository settings, create those three environments (optionally with required
   reviewers) and set the repository variable `PUBLISH_PYPI` to `true`.
3. The next release is published to PyPI. Earlier releases are not; upload them by hand with
   `uv publish` if needed (without attestations).

Once on PyPI, the packages install by name: `uv tool install "officina-faber[copilot]"`
and `uv tool install officina-magister`.
