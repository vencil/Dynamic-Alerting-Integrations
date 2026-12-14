#!/bin/sh
# portal_nginx_load_check.sh — load the portal's nginx configs in the nginx of
# the da-portal image itself (`nginx -t`), not in a model of it (#4828 F7).
#
#   portal_nginx_load_check.sh <image>
#
# Loaded, each in its own container of <image>:
#   1. the image's own config, as the Dockerfile COPYed it;
#   2. helm/da-portal's ConfigMap, as `helm template` renders it (defaults,
#      then customData.enabled), every key of its `data:` written to the
#      directory the chart mounts the ConfigMap at (/etc/nginx/conf.d).
# tests/shared/_nginx_conf.py reads the same configs to answer "what does a
# URL get"; it models nginx and refuses what it does not model. This is what
# nginx itself says about them: an unknown directive, a bad regex or a
# directive in the wrong block fails here.
#
# Exit 0 when nginx accepts all of them; 1 when it refuses one; 2 when the
# check cannot run (no image argument, no docker or helm, a render with no
# config in it: a check that loaded nothing must not pass).
set -eu

img="${1:-}"
if [ -z "$img" ]; then
    echo "usage: portal_nginx_load_check.sh <image>" >&2
    exit 2
fi
for tool in docker helm; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "portal_nginx_load_check.sh: $tool is not on PATH" >&2
        exit 2
    fi
done
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
CHART="$REPO/helm/da-portal"
MOUNT=/etc/nginx/conf.d   # helm/da-portal/templates/deployment.yaml: nginx-config
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

echo "== image config ($img)"
docker run --rm --entrypoint nginx "$img" -t || exit 1

n=0
for setting in "" "customData.enabled=true"; do
    n=$((n + 1))
    dir="$work/render$n"
    mkdir -p "$dir"
    if [ -n "$setting" ]; then set -- --set "$setting"; else set --; fi
    helm template portal "$CHART" "$@" --show-only templates/configmap-nginx.yaml > "$dir/configmap.yaml" || exit 2
    # Each key of `data:` (two-space indent, a block scalar `|`) to a file of
    # that name, its body unindented by four. Comments between keys are not
    # keys. Any other shape of value is refused, not skipped.
    awk -v out="$dir" '
        /^data:/ { indata = 1; next }
        !indata { next }
        /^[^ ]/ { indata = 0; next }
        /^  #/ { next }
        /^  [A-Za-z0-9._-]+: *\|-? *$/ {
            key = $1; sub(/:$/, "", key); file = out "/" key; printf "" > file; keys++; next
        }
        /^  [^ ]/ { printf "unsupported data entry: %s\n", $0 > "/dev/stderr"; bad = 1; next }
        file != "" { line = $0; sub(/^    /, "", line); print line >> file }
        END { if (bad) exit 3; if (!keys) exit 4 }
    ' "$dir/configmap.yaml" || {
        echo "portal_nginx_load_check.sh: could not read the ConfigMap's data (${setting:-defaults})" >&2
        exit 2
    }
    rm "$dir/configmap.yaml"
    if ! grep -q 'server *{' "$dir"/*; then
        echo "portal_nginx_load_check.sh: the rendered ConfigMap (${setting:-defaults}) holds no server block" >&2
        exit 2
    fi
    echo "== helm/da-portal ConfigMap (${setting:-defaults}): $(cd "$dir" && ls | tr '\n' ' ')"
    docker run --rm -v "$dir:$MOUNT:ro" --entrypoint nginx "$img" -t || exit 1
done
echo "nginx accepted the image config and $n helm/da-portal renders"
