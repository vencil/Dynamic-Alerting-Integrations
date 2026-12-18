#!/usr/bin/env bash
# The promtool CI installed is the deployed Prometheus image's, byte for byte (#4958).
#
# tests/preview/test_promtool_pin_parity.py holds every promtool pin at the
# release of the Prometheus that k8s/03-monitoring/deployment-prometheus.yaml
# deploys. That compares version strings; this compares the binaries: the
# release tarball's promtool (sha256-pinned, installed by the caller) and the
# /bin/promtool of the deployed image, pulled by its digest through the CI
# image mirror (scripts/ops/ci_image_mirror.py, #4917).
#
# The bytes can only change on a PR that moves the deployed image or the
# promtool pin, so this runs only there: with BASE (the PR's base commit) it
# compares the deployed prom/prometheus ref at BASE and at HEAD, and diffs
# install-promtool.sh and this script BASE..HEAD (a pin cannot move without
# install-promtool.sh: the parity test binds it); nothing moved → it stops
# green. Another edit to the manifest is not a bump. No BASE — a push, a
# dispatch — stops green too. Pass BASE=always to compare anyway. When BASE
# cannot be read, it compares (fail-safe, not a skip).
#
#   check_promtool_matches_image.sh PROMTOOL BASE
#
# Env: DA_CRDECODE_BINARY (ci_image_mirror.py reads the deployed ref with it),
#      CI_IMAGE_MIRROR (optional; pull through the mirror).
# Exit: 0 identical, or not a bump / 1 the binaries differ / 2 could not run.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 PROMTOOL BASE   (BASE: a commit, '' to skip, 'always' to compare)" >&2
  exit 2
fi
promtool=$1
base=$2
cd "$(dirname "$0")/../.."

cannot_run() {
  echo "check_promtool_matches_image: $*" >&2
  exit 2
}

manifest=k8s/03-monitoring/deployment-prometheus.yaml
watched=(
  .devcontainer/install-promtool.sh
  scripts/ops/check_promtool_matches_image.sh
)

# The prom/prometheus ref the manifest on stdin pins (repo:tag@digest): read
# from an `image:` field, never from a comment that names an older ref.
prom_ref() {
  { grep -m1 -E "^[[:space:]]*(-[[:space:]]+)?image:[[:space:]]*[\"']?prom/prometheus:" \
      | grep -oE "prom/prometheus:[^[:space:]\"']+"; } || true
}

if [[ -z "$base" ]]; then
  echo "check_promtool_matches_image: not a pull request — runs only on a PR that moves the pin"
  exit 0
fi
if [[ "$base" != always ]]; then
  # A shallow CI checkout lacks the base commit; fetch it only when absent.
  base_ref="" head_ref=""
  if git cat-file -e "$base^{commit}" 2>/dev/null || git fetch -q --depth=1 origin "$base" 2>/dev/null; then
    # A manifest that cannot be read leaves its ref empty: that compares.
    base_ref=$(git show "$base:$manifest" 2>/dev/null | prom_ref) || base_ref=""
    head_ref=$(git show "HEAD:$manifest" 2>/dev/null | prom_ref) || head_ref=""
  fi
  if [[ -n "$base_ref" && "$base_ref" == "$head_ref" ]] \
     && git diff --quiet "$base" HEAD -- "${watched[@]}"; then
    echo "check_promtool_matches_image: this PR moves neither the deployed Prometheus nor the promtool pin — skipped"
    exit 0
  fi
  echo "check_promtool_matches_image: the pin or the deployed image moved (or the diff could not be read) — comparing"
fi

[[ -f "$promtool" ]] || cannot_run "no promtool at $promtool"
image=$(python3 scripts/ops/ci_image_mirror.py prom-image) || cannot_run "could not read the deployed prom/prometheus ref"
pull=$(python3 scripts/ops/ci_image_mirror.py mirror-ref "$image") || cannot_run "could not map $image to the mirror"
echo "check_promtool_matches_image: deployed image $image (pulled as $pull)"

tmp=$(mktemp -d) || cannot_run "mktemp -d failed"
cid=""
cleanup() {
  if [[ -n "$cid" ]]; then docker rm "$cid" >/dev/null 2>&1 || true; fi
  rm -rf "$tmp"
}
trap cleanup EXIT
# The tarball pinned is linux-amd64: compare the image's amd64 variant.
cid=$(docker create --platform linux/amd64 "$pull") || cannot_run "docker create $pull failed"
docker cp "$cid:/bin/promtool" "$tmp/promtool" || cannot_run "no /bin/promtool in $pull"

want=$(sha256sum "$tmp/promtool" | cut -d' ' -f1) || cannot_run "cannot hash the image's promtool"
have=$(sha256sum "$promtool" | cut -d' ' -f1) || cannot_run "cannot hash $promtool"
if [[ "$want" != "$have" ]]; then
  echo "check_promtool_matches_image: $promtool (sha256 $have) is not the deployed image's /bin/promtool (sha256 $want)." >&2
  echo "  The rule packs would be validated by a different binary than the Prometheus that evaluates them." >&2
  echo "  Run \`make renovate-fixup\` (it rewrites the promtool pins to the deployed release); if they already" >&2
  echo "  agree, upstream shipped different bytes in the tarball and the image: investigate before merging." >&2
  exit 1
fi
echo "check_promtool_matches_image: identical (sha256 $have)"
