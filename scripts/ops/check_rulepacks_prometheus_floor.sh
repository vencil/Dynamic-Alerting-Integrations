#!/usr/bin/env bash
# check_rulepacks_prometheus_floor.sh — every rule pack loads on the oldest
# Prometheus a BYO user may run (#4929).
#
# The rule-pack gate in ci.yml checks the rule packs with the promtool we ship
# (toolchain/promtool.env). That says nothing about the documented support floor:
# a rule pack can start using syntax that only a newer Prometheus understands,
# CI stays green, and a customer on the floor version finds out when the rules
# fail to load. This runs `promtool check rules` from the floor version itself
# (toolchain/prometheus-floor.env) over every rule pack.
#
# Usage: check_rulepacks_prometheus_floor.sh   (from the repo root)
# Env:   VIBE_DL_DIR — download cache (default $HOME/.cache/vibe-dl-prometheus-floor,
#        the path ci.yml's actions/cache step for this check saves and restores)
# Exit:  0 every rule pack passes; 1 a rule pack fails, the download does not
#        verify, or no rule pack was found (an empty glob checks nothing).
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

# shellcheck source=toolchain/prometheus-floor.env
. toolchain/prometheus-floor.env
: "${PROMETHEUS_FLOOR_VERSION:?not set in toolchain/prometheus-floor.env}"
: "${PROMETHEUS_FLOOR_SHA256:?not set in toolchain/prometheus-floor.env}"

if [ "$(uname -s)-$(uname -m)" != "Linux-x86_64" ]; then
    # Only the linux-amd64 tarball's digest is pinned; running anything else
    # would be an unverified binary.
    echo "::error::only the linux-amd64 Prometheus ${PROMETHEUS_FLOOR_VERSION} tarball is pinned; this host is $(uname -s)-$(uname -m)" >&2
    exit 1
fi

# Which files are rule packs is declared once, in _lib_consumer_read.source_and_example_packs
# (tests/shared/test_rule_source_globs_declared_once.py refuses a hand-spelled
# glob here). files_under raises on an unlisted YAML file or a missing
# directory, so a nonzero exit here is a real fault, not "no packs".
# Written to a file, not read through < <(…): a process substitution's exit
# status is invisible to set -e.
list="$(mktemp)"
trap 'rm -f "$list"' EXIT
PYTHONPATH=scripts/tools python3 -c '
import sys, _lib_consumer_read as cr
for p in cr.source_and_example_packs("."):
    sys.stdout.write(str(p) + "\0")
' > "$list"
mapfile -d '' -t packs < "$list"
if [ "${#packs[@]}" -eq 0 ]; then
    echo "::error::_lib_consumer_read.RULE_PACKS lists no rule pack — the declaration or the rule packs moved" >&2
    exit 1
fi

dl="${VIBE_DL_DIR:-$HOME/.cache/vibe-dl-prometheus-floor}"
mkdir -p "$dl"
name="prometheus-${PROMETHEUS_FLOOR_VERSION}.linux-amd64"
tgz="$dl/${name}.tar.gz"
if [ ! -f "$tgz" ]; then
    curl -fsSL "https://github.com/prometheus/prometheus/releases/download/v${PROMETHEUS_FLOOR_VERSION}/${name}.tar.gz" -o "$tgz"
fi
bash scripts/ops/_verify_download.sh "$tgz" "$PROMETHEUS_FLOOR_SHA256"

work="$(mktemp -d)"
trap 'rm -rf "$work" "$list"' EXIT
tar xzf "$tgz" -C "$work" "${name}/promtool"
promtool="$work/${name}/promtool"

# First line without `| head -1`: under pipefail a writer still writing when
# head exits ends the script 141 (#4897).
ver="$("$promtool" --version 2>&1)"
echo "${ver%%$'\n'*}"
echo "checking ${#packs[@]} rule pack(s) against the BYO floor, Prometheus ${PROMETHEUS_FLOOR_VERSION}"
if ! "$promtool" check rules "${packs[@]}"; then
    echo "::error::a rule pack does not load on Prometheus ${PROMETHEUS_FLOOR_VERSION}, the documented BYO floor (toolchain/prometheus-floor.env). Rewrite the rule so the floor can load it, or raise the floor: that is breaking for BYO users and needs the docs and a changelog.d fragment in the same PR." >&2
    exit 1
fi
