#!/usr/bin/env bash
# Install Faber and Magister on a Juju machine from a local officina
# checkout, then bootstrap the project's sandbox. Safe to repeat.
#
#   deploy/juju/install.sh <machine> <project-git-url>
#
# Uses `juju scp` / `juju exec` only; nothing needs SSH into the sandbox.
set -euo pipefail

machine=${1:?machine id}
project_url=${2:?project git URL}
here=$(cd "$(dirname "$0")" && pwd)
officina=${OFFICINA_SRC:-$(cd "$here/../../../.." && pwd)}

run() { juju exec --machine "$machine" -- sudo -iu ubuntu bash -lc "$1"; }

commit=$(git -C "$officina" describe --always --dirty --exclude='*')
tarball=$(mktemp --suffix=.tgz)
git -C "$officina" ls-files -z --cached --others --exclude-standard |
    tar -C "$officina" --null --files-from=- -czf "$tarball"
juju scp "$tarball" "$machine:/tmp/officina.tgz"
rm -f "$tarball"
run 'mkdir -p ~/src/officina && tar -C ~/src/officina -xzf /tmp/officina.tgz && rm /tmp/officina.tgz'
run "echo '$commit' > ~/src/officina/packages/magister/src/magister/GIT_COMMIT"

# Host: Magister needs only Pacta; Faber is installed editable so that
# `faber bootstrap` builds the Faber and Pacta wheels from this checkout.
run 'pkgs=~/src/officina/packages &&
     uv tool install --force --python 3.14 --editable \
         --with-editable "$pkgs/pacta" "$pkgs/faber" &&
     uv tool install --force --python 3.14 --reinstall \
         --with "$pkgs/pacta" "$pkgs/magister" &&
     uv tool update-shell'

run "test -d ~/project/.git || git clone '$project_url' ~/project"
# Installs the Faber and Pacta wheels (with `faber review-fix`) in the sandbox.
run 'cd ~/project && faber bootstrap'

echo "Next: put magister.yaml and secrets in ~/.config/magister/ on $machine,"
echo "then: juju exec --machine $machine -- sudo -iu ubuntu systemctl --user enable --now magister"
