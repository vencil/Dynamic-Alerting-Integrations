#!/usr/bin/env bash
# The `Image Mirror` job of ci.yml (#4917): copies each Docker Hub image CI
# pulls (scripts/ops/ci_image_mirror.py refs) into ghcr.io/<owner>/ci-mirror
# when the mirror lacks it — after an image bump, on the PR that bumps it.
# Otherwise one HEAD request per image and nothing copied.
#
# Runs where GITHUB_TOKEN may write packages: a push, or a PR from a branch of
# this repository (SAME_REPO=true). A fork PR has no such token, and its jobs
# pull from Docker Hub as before (ci_image_mirror_use.sh), so there is nothing
# to do.
#
# Docker Hub is read with DOCKERHUB_USERNAME / DOCKERHUB_TOKEN when both are
# set (the secrets nightly-image-scan.yaml logs in with), anonymously otherwise.
#
# Env: SAME_REPO, GH_TOKEN, GITHUB_ACTOR, GITHUB_REPOSITORY_OWNER, RUNNER_TEMP;
#      DOCKERHUB_USERNAME / DOCKERHUB_TOKEN (optional).
# Exit: 0 mirrored (or nothing to do) / 1 a ref CI pulls has no digest /
#       2 could not run (download, login or copy failed).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)

if [[ "${SAME_REPO:-}" != true ]]; then
  echo "ci_image_mirror_sync: a fork PR — no package write token; its jobs pull from Docker Hub"
  exit 0
fi

cannot_run() {
  echo "ci_image_mirror_sync: $*" >&2
  exit 2
}

: "${GH_TOKEN:?}" "${GITHUB_ACTOR:?}" "${GITHUB_REPOSITORY_OWNER:?}" "${RUNNER_TEMP:?}"
export CI_IMAGE_MIRROR="ghcr.io/${GITHUB_REPOSITORY_OWNER,,}/ci-mirror"

# crane, pinned in toolchain/crane.env; install_tool.sh verifies its sha256
# and that the binary reports that version.
VIBE_DL_DIR="$RUNNER_TEMP/crane-dl" bash "$ROOT/scripts/ops/install_tool.sh" crane "$RUNNER_TEMP/crane" \
  || cannot_run "could not install crane (toolchain/crane.env; install_tool.sh says why above)"
export PATH="$RUNNER_TEMP/crane:$PATH"

crane auth login ghcr.io -u "$GITHUB_ACTOR" --password-stdin <<<"$GH_TOKEN" >/dev/null \
  || cannot_run "could not log in to ghcr.io"
if [[ -n "${DOCKERHUB_USERNAME:-}" && -n "${DOCKERHUB_TOKEN:-}" ]]; then
  crane auth login index.docker.io -u "$DOCKERHUB_USERNAME" --password-stdin <<<"$DOCKERHUB_TOKEN" >/dev/null \
    || cannot_run "could not log in to Docker Hub with DOCKERHUB_USERNAME"
else
  echo "ci_image_mirror_sync: no DOCKERHUB_USERNAME/DOCKERHUB_TOKEN — reading Docker Hub anonymously"
fi

# The deployed refs are read through da-crdecode (ADR-036 §12): built here.
exec bash "$ROOT/scripts/ops/with_da_binaries.sh" python3 "$ROOT/scripts/ops/ci_image_mirror.py" sync
