#!/usr/bin/env bash
# configmap_assemble.sh <conf.d> <out-dir> — what `make configmap-assemble`
# runs: the conf.d tree as ADR-207's immutable, content-named ConfigMaps
# (<out-dir>/configmaps.yaml), the helm values listing them
# (<out-dir>/values.yaml), and the rules of the tree's custom alerts
# (<out-dir>/custom-alert-rules.yaml, the ConfigMap the reference Prometheus
# mounts; #5097). CUSTOM_ALERT_RULES=none leaves the rules out: the way out
# for a tree whose rules outgrow one ConfigMap.
#
# ⛔ ONE PRODUCER. Everything about the artifact — which files ship, the
# refusals, the keys, the names, the manifest — is `da-guard confd-split`
# (components/threshold-exporter/app/cmd/da-guard/confd_split.go). This
# script adds only what belongs to THIS repository's checkout, which the Go
# tool cannot know: the refusal of the repo's development sample tree below,
# and then it execs da-guard with the arguments unchanged.
#
# The sample tree (#1797). `make configmap-assemble`'s built-in CONFDIR is
# this repo's demonstration tree (`db-a` / `db-b` and `examples/` are
# reference templates that ship in neither the chart nor the image); applying
# its ConfigMaps replaces a live configuration with them. So a <conf.d> at or
# below that tree is refused (exit 1) unless ALLOW_SAMPLE_CONFDIR=1 says the
# samples really are the intent. Both sides are resolved (`pwd -P`), so a
# symlink, a `./` prefix or a `..` detour reaches the same refusal; it is
# containment, so `examples/` is refused too, and a tree outside the repo
# that merely ends in the same names is not.
# ⚠️ PER-CHECKOUT: the sample path is derived from this script's location, so
# the sample tree of a second checkout of this repo is not refused. The defect
# class is "ran with the built-in default", which always lands in this
# checkout; the message says so.
#
# da-guard: $DA_GUARD_BINARY when set (non-blank), else `da-guard` on PATH,
# else one built from this checkout (`make da-guard-build`, needs Go). Only
# da-guard: the other Go readers (scripts/ops/with_da_binaries.sh) are not
# needed here, and building them would demand Go of a caller who set
# DA_GUARD_BINARY precisely to need none.
#
# Exit codes: da-guard confd-split's (0 written; 1 the tree cannot ship,
# nothing written; 2 caller error or a tree not read whole), plus 1 for the
# sample tree and 2 for a usage error here.
set -euo pipefail

if [ "$#" -ne 2 ]; then
    echo "usage: $0 <conf.d> <out-dir>" >&2
    exit 2
fi
confdir=$1
outdir=$2
# `cd -- -` is `cd "$OLDPWD"`: the refusal would judge one directory and
# da-guard read another. A relative path is spelled `./<path>` for both.
case "$confdir" in
    /*) ;;
    *) confdir="./$confdir" ;;
esac

repo_root="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
sample="$repo_root/components/threshold-exporter/config/conf.d"

# A <conf.d> that is no directory is left to da-guard, which names it (exit 2).
if resolved="$(CDPATH='' cd -- "$confdir" 2>/dev/null && pwd -P)" \
        && sample_resolved="$(CDPATH='' cd -- "$sample" 2>/dev/null && pwd -P)"; then
    case "$resolved/" in
        "$sample_resolved"/*)
            if [ "${ALLOW_SAMPLE_CONFDIR:-}" != "1" ]; then
                cat >&2 <<EOF
ERROR: refusing to assemble the repo's DEVELOPMENT SAMPLE tree: $resolved
       (at or below $sample)
       That tree is this repo's demonstration material and the built-in
       CONFDIR default. Its tenants are reference templates; they ship in
       neither the chart nor the image, and they are almost certainly not
       yours. Applying these ConfigMaps replaces the live configuration with
       the samples.
       -> point the target at your own tree:
          make configmap-assemble CONFDIR=/path/to/your/conf.d
       -> or, if assembling the samples really is the intent (docs, demo,
          this repo's own tests): ALLOW_SAMPLE_CONFDIR=1 make configmap-assemble
       SCOPE: the refusal is PER-CHECKOUT. The sample path is derived from
       this script's own location, so a second checkout or worktree of this
       repo holds a sample tree this run does NOT refuse.
EOF
                exit 1
            fi
            ;;
    esac
fi

guard="${DA_GUARD_BINARY:-}"
if [ -z "${guard//[[:space:]]/}" ]; then
    if command -v da-guard >/dev/null 2>&1; then
        guard=da-guard
    else
        # stdout stays the one JSON line da-guard prints.
        make -s -C "$repo_root" da-guard-build >&2
        guard="$repo_root/.build/da-guard"
    fi
fi
exec "$guard" confd-split --config-dir "$confdir" --out-dir "$outdir" \
    --custom-alert-rules "${CUSTOM_ALERT_RULES:-configmap}"
