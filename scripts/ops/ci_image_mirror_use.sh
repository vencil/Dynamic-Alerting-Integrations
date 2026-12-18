#!/usr/bin/env bash
# First step of each ci.yml job that pulls Docker Hub images (#4917): from here
# on the job pulls them from ghcr.io/<owner>/ci-mirror, which the `Image Mirror`
# job filled, and cannot reach Docker Hub at all.
#
#   - logs docker in to ghcr.io (the mirror's packages are private; GITHUB_TOKEN
#     with `packages: read` reads them, the workflow that made them being this
#     repository's);
#   - sets CI_IMAGE_MIRROR for the later steps (GITHUB_ENV), which every pull
#     site reads through scripts/ops/ci_image_mirror.py mirror-ref;
#   - points Docker Hub's hosts at 0.0.0.0, so a pull that does not go through
#     the mirror — a new pull site, an image the mirror does not list — fails
#     here, on the PR that adds it, instead of passing until the next Docker Hub
#     outage.
#
# A fork PR (SAME_REPO≠true) has no token that reads the packages: the job
# pulls from Docker Hub as before, and this step changes nothing.
#
# Env: SAME_REPO, GH_TOKEN, GITHUB_ACTOR, GITHUB_REPOSITORY_OWNER, GITHUB_ENV.
# Exit: 0 / 2 could not set up.
set -euo pipefail

if [[ "${SAME_REPO:-}" != true ]]; then
  echo "ci_image_mirror_use: a fork PR — pulling from Docker Hub (the mirror is private)"
  exit 0
fi

cannot_run() {
  echo "ci_image_mirror_use: $*" >&2
  exit 2
}

: "${GH_TOKEN:?}" "${GITHUB_ACTOR:?}" "${GITHUB_REPOSITORY_OWNER:?}" "${GITHUB_ENV:?}"
mirror="ghcr.io/${GITHUB_REPOSITORY_OWNER,,}/ci-mirror"

docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin <<<"$GH_TOKEN" >/dev/null \
  || cannot_run "could not log docker in to ghcr.io"
echo "CI_IMAGE_MIRROR=$mirror" >> "$GITHUB_ENV" || cannot_run "could not write GITHUB_ENV"

hosts=(registry-1.docker.io index.docker.io auth.docker.io docker.io registry.hub.docker.com
       production.cloudflare.docker.com)
{
  echo "# ci_image_mirror_use.sh (#4917): Docker Hub is not reachable from this job"
  for h in "${hosts[@]}"; do
    echo "0.0.0.0 $h"
    echo ":: $h"
  done
} | sudo tee -a /etc/hosts >/dev/null || cannot_run "could not write /etc/hosts"
for h in "${hosts[@]}"; do
  addr=$(getent hosts "$h" | awk '{print $1; exit}') || true
  [[ "$addr" == "0.0.0.0" || "$addr" == "::" ]] || cannot_run "$h still resolves to '${addr:-nothing}'"
done
echo "ci_image_mirror_use: pulling Docker Hub images from $mirror; Docker Hub blocked"
