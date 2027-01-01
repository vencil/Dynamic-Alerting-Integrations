#!/bin/sh
# try-local seed (1/2): git-init the bind-mounted config repo.
#
# tenant-api runs TA_WRITE_MODE=direct (commit-on-write), so a portal "Save"
# needs a real git repo to commit into. This one-shot creates it (idempotent),
# so even Mode 0 (`docker compose up oauth2-proxy`) gets the
# Save-lands-a-real-commit wow. It has NO dependency on the monitoring stack,
# which keeps Mode 0 small.
set -eu

CONF_DIR="${CONF_DIR:-/conf.d}"

# git refuses to operate in a bind-mounted dir owned by another uid without
# this ("detected dubious ownership").
git config --global --add safe.directory '*' 2>/dev/null || true

cd "$CONF_DIR"
if [ ! -d .git ]; then
  git init -q
  git config user.email "seed@local"
  git config user.name "try-local seed"
  echo "[git-init] initialized config repo at ${CONF_DIR}"
fi
# Every start, not only the first: files changed from the host (an edit, a
# `git pull`, the README's `git checkout` reset) differ from this repo's HEAD,
# and tenant-api refuses to write a tenant whose file does.
if [ -n "$(git status --porcelain)" ]; then
  { git add -A && git commit -q -m "try-local seed: files from the host"; } || {
    echo "[git-init] cannot commit the files in ${CONF_DIR}. If the error above names .git/index.lock and nothing else is running, delete that file and start again." >&2
    exit 1
  }
fi
# #2903 (ADR-203 §3): the generator service reads this repo's git objects
# while tenant-api commits; automatic gc could repack or prune them under it.
git config gc.auto 0
# tenant-api's commits create folders in .git owned by its uid. Without this
# they are writable by it alone, and deleting the clone on the host fails with
# "Permission denied".
git config core.sharedRepository 0666

# #2903: tenant-api runs as the generator service's uid (APP_UID; the service
# answers only its own uid). Hand it the named volume it writes — the state
# store, created owned by the tenant-api image's own user.
if [ -n "${APP_UID:-}" ]; then
  for d in ${CHOWN_DIRS:-}; do
    [ -d "$d" ] && chown -R "${APP_UID}:${APP_UID}" "$d"
  done
fi

# This seed runs as root, but tenant-api (commit-on-write) runs as a non-root
# user: it commits into .git and replaces the YAML files beside it, so the
# whole bind mount must be writable by it. Local-dev only.
chmod -R a+rwX "$CONF_DIR"

# .git was created by root here. git on the host refuses a repository another
# user owns ("dubious ownership"), and the README has you read its log, so
# .git gets the owner the directory has.
chown -R "$(stat -c %u:%g .)" .git
