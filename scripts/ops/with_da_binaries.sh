#!/usr/bin/env bash
# Run a command with the three Go readers the Python tools call (#4422):
#
#   $DA_READ_BINARY      Prometheus / Alertmanager config and PromQL (da-read)
#   $DA_GUARD_BINARY     conf.d parse tree and served values (da-guard)
#   $DA_CRDECODE_BINARY  ConfigMaps and Helm values as kubectl reads them
#
# For each: set (non-blank) -> used as it is; otherwise it is built from this
# checkout's Go source into .build/<name> and that path is exported. The ones
# missing are built in ONE make run (-j3), so a hook whose readers are all
# built pays one make start-up.
#
# ⛔ Every local pre-commit hook that runs a scripts/tools Python program starts with this
# script (tests/shared/test_precommit_hooks_provide_da_binaries.py). Which
# readers a tool reaches is not something a hook's author can see — the
# library under it picks (threshold-reachability-check read rule files through
# da-read for a year while its entry provided only da-guard and da-crdecode,
# and passed only where the environment happened to have da-read) — so every
# hook gets all three, and none can be missing one.
#
# No fallback past that: without go, the make target prints an ERROR naming the
# two ways out and this exits non-zero.
set -euo pipefail

if [ "$#" -eq 0 ]; then
    echo "usage: $0 <command> [args...]" >&2
    exit 2
fi

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
targets=()
for pair in da-read:DA_READ_BINARY da-guard:DA_GUARD_BINARY da-crdecode:DA_CRDECODE_BINARY; do
    name="${pair%%:*}" var="${pair#*:}"
    set_to="${!var:-}"
    if [ -z "${set_to//[[:space:]]/}" ]; then
        targets+=("${name}-build")
        export "${var}=${repo_root}/.build/${name}"
    fi
done
if [ "${#targets[@]}" -gt 0 ]; then
    make -s -j3 -C "$repo_root" "${targets[@]}"
fi
exec "$@"
