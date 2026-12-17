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

# crane, pinned: sha256 of go-containerregistry_Linux_x86_64.tar.gz from the
# release's checksums.txt
# (https://github.com/google/go-containerregistry/releases/download/v0.22.1/checksums.txt).
CRANE_VERSION=0.22.1
CRANE_SHA256=0ab7a1d6932a213aed964ce97666c3077fe691c8606413674a8b3e0b9ec4cda0
archive="$RUNNER_TEMP/go-containerregistry-${CRANE_VERSION}.tgz"
curl -fsSL --retry 3 -o "$archive" \
  "https://github.com/google/go-containerregistry/releases/download/v${CRANE_VERSION}/go-containerregistry_Linux_x86_64.tar.gz" \
  || cannot_run "could not download crane ${CRANE_VERSION}"
bash "$ROOT/scripts/ops/_verify_download.sh" "$archive" "$CRANE_SHA256" \
  || cannot_run "crane ${CRANE_VERSION}: sha256 mismatch"
mkdir -p "$RUNNER_TEMP/crane"
tar xzf "$archive" -C "$RUNNER_TEMP/crane" crane || cannot_run "could not unpack crane"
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
