#!/usr/bin/env bash
# smoke_da_tools_image.sh — #3258: run the candidate da-tools image before it
# is promoted, so a packaging defect fails the release instead of reaching a
# customer's pipeline first.
#
# Called from `.github/workflows/release.yaml` (its `build` job) on the
# candidate DIGEST, before the scan hands it on. The PR-time image build stubs out tools/
# and the Go binaries, so without this step an entrypoint that no longer
# matches COMMAND_MAP, a missing Python dependency, or a container uid that
# cannot read the mounted files is first seen by a customer.
#
# What it runs, each as its own `docker run` the way a customer runs it:
#   1. `da-tools --help`, then `<cmd> --help` for every COMMAND_MAP key read
#      from this checkout's entrypoint.py (the source the image was built
#      from). rc must be 0 and stdout non-empty.
#   2. `config-diff` on tests/fixtures/da-tools-smoke/{old,new}/conf.d — the trees
#      differ only in `_defaults.yaml` — mounted read-only, as the image's own
#      USER, which must not be the uid that owns the files. One run per row
#      of config-diff's exit-code contract (ADR-204 §4), judged on the
#      versioned `--format json` fields rather than on report wording:
#        both sides 0644 → rc 1, `threshold_changes` carries the changed key;
#                          the Markdown report (what customer pipelines
#                          post) is non-empty with rc 1.
#        base side 0600  → rc 1, every rendered view `not_compared`, the one
#                          `platform_settings` row says `_defaults.yaml` is
#                          unreadable, and NO threshold change is reported.
#                          This is the shape the retired config-diff.yaml
#                          burned on (a 0600 baseline read as rc 1 with an
#                          empty report, green).
#        PR side 0600    → rc 2, every rendered view `not_computed`. Both
#                          sides unreadable is handled as the PR side.
#   3. `fed-key`, which shells out to `openssl`: `--help` passes without that
#      command in the image, generating a key does not. rc must be 0 and
#      stdout a Secret manifest. The key is thrown away with the temp file.
#   4. `onboard --share-rules` on tests/shared/fixtures/verify-shared-rules, then
#      `verify-shared-rules` on what it wrote, which runs the image's own
#      promtool (`--help` does not). rc must be 0 and the one rule `proved`.
#
# Usage:  smoke_da_tools_image.sh <image-ref>
# Needs:  docker (logged in for private images) + python3.
# Exit:   0 all checks passed; 1 a check failed; 2 usage or setup error.
set -euo pipefail

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo "usage: smoke_da_tools_image.sh <image-ref>" >&2
    exit 2
fi
IMG="$1"
PLATFORM="linux/amd64"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENTRYPOINT="$ROOT/components/da-tools/app/entrypoint.py"
FIXTURE="$ROOT/tests/fixtures/da-tools-smoke"
SHARED="$ROOT/tests/shared/fixtures/verify-shared-rules"

for side in old new; do
    [ -d "$FIXTURE/$side/conf.d" ] || { echo "::error::fixture tree $FIXTURE/$side/conf.d is missing" >&2; exit 2; }
done
[ -f "$SHARED/rules.yaml" ] && [ -f "$SHARED/series.json" ] || { echo "::error::fixture $SHARED is missing" >&2; exit 2; }

cmds_file="$(mktemp)"; out="$(mktemp)"; err="$(mktemp)"
# `mktemp -d` is 0700, which the container user cannot traverse; the
# directories are opened up explicitly so only the FILE mode varies.
work="$(mktemp -d)"
trap 'rm -rf "$work" "$out" "$err" "$cmds_file" 2>/dev/null || true' EXIT
chmod 0755 "$work"

# The subcommands are read with ast, not by importing entrypoint.py (the
# import runs the module's top level), through the one reader of its COMMANDS
# table, _lint_helpers.parse_command_table.
if ! python3 - "$ROOT" > "$cmds_file" <<'PY'
import sys
sys.path.insert(0, f"{sys.argv[1]}/scripts/tools/lint")
from _lint_helpers import parse_command_table
keys = list(parse_command_table())
if not keys:
    sys.exit("COMMANDS is empty")
print("\n".join(keys))
PY
then
    echo "::error::cannot read the COMMANDS table from $ENTRYPOINT" >&2
    exit 2
fi

failed=0
fail() { echo "::error::$*" >&2; failed=1; }

# ── 1. every subcommand starts ────────────────────────────────────────────
help_check() {
    local label="$1"; shift
    local rc=0
    docker run --rm --platform "$PLATFORM" "$IMG" "$@" > "$out" 2> "$err" || rc=$?
    if [ "$rc" -ne 0 ]; then
        fail "$label exited $rc: $(head -c 400 "$err" | tr '\n' ' ')"
    elif [ ! -s "$out" ]; then
        fail "$label exited 0 but printed nothing on stdout"
    fi
}

help_check "da-tools --help" --help
n=0
while IFS= read -r cmd; do
    help_check "da-tools $cmd --help" "$cmd" --help
    n=$((n + 1))
done < "$cmds_file"
echo "▸ --help ran for $n COMMANDS subcommand(s)"

# ── 2. config-diff reads mounted trees as the image's own user ────────────
if ! image_uid="$(docker run --rm --platform "$PLATFORM" --entrypoint id "$IMG" -u)" \
        || [ -z "$image_uid" ]; then
    echo "::error::cannot read the uid ${IMG} runs as (docker run --entrypoint id failed)" >&2
    exit 2
fi
host_uid="$(id -u)"
if [ "$image_uid" = "$host_uid" ]; then
    # The 0600 case would then be readable and prove nothing about the uid
    # boundary a customer's runner and the image actually have.
    echo "::error::the image runs as uid $image_uid, the same uid that owns the staged files — the mount check would measure nothing" >&2
    exit 2
fi

# stage <base-mode> <pr-mode>
stage() {
    local side mode
    rm -rf "$work/old" "$work/new"
    for side in old new; do
        if [ "$side" = old ]; then mode="$1"; else mode="$2"; fi
        install -d -m 0755 "$work/$side"
        for f in "$FIXTURE/$side/conf.d"/*.yaml; do
            install -m "$mode" "$f" "$work/$side/"
        done
    done
}

# config_diff [extra args…] — prints the rc; stdout/stderr land in $out/$err.
config_diff() {
    local rc=0
    docker run --rm --platform "$PLATFORM" \
        -v "$work/old:/data/old:ro" -v "$work/new:/data/new:ro" \
        "$IMG" config-diff --old-dir /data/old --new-dir /data/new "$@" \
        > "$out" 2> "$err" || rc=$?
    echo "$rc"
}

# json_check <case> — judges $out as config-diff JSON; prints what is wrong.
json_check() {
    python3 - "$1" "$out" <<'PY'
import json, sys
case, path = sys.argv[1], sys.argv[2]
try:
    doc = json.load(open(path, encoding="utf-8"))
except (OSError, ValueError) as exc:
    sys.exit(f"stdout is not JSON ({exc})")
if doc.get("schema") != "da-tools.config-diff/v1":
    sys.exit(f"schema is {doc.get('schema')!r}, this check reads da-tools.config-diff/v1")
views = {k: (v or {}).get("status") for k, v in (doc.get("views") or {}).items()
         if k != "platform"}
changed = [r.get("key") for r in doc.get("threshold_changes") or []]
rows = [(r.get("file"), r.get("change"), r.get("status"))
        for r in doc.get("platform_settings") or []]
want = {"ok": "computed", "base": "not_compared", "pr": "not_computed"}[case]
if not views or set(views.values()) != {want}:
    sys.exit(f"rendered views {views}, expected every one {want!r}")
if case == "ok" and "container_memory" not in changed:
    sys.exit(f"threshold_changes {changed} does not carry container_memory")
if case == "base":
    if changed:
        sys.exit(f"reported threshold changes {changed} from a base it could not read")
    if rows != [("_defaults.yaml", "unreadable", "not_compared")]:
        sys.exit(f"platform_settings {rows}, expected _defaults.yaml unreadable / not_compared")
PY
}

# check <label> <case> <expected-rc> — run JSON, judge rc then fields.
check() {
    local label="$1" case="$2" want="$3" rc why
    rc="$(config_diff --format json)"
    if [ "$rc" -ne "$want" ]; then
        fail "config-diff $label exited $rc, expected $want: $(head -c 400 "$err" | tr '\n' ' ')"
    elif ! why="$(json_check "$case" 2>&1)"; then
        fail "config-diff $label exited $want but its JSON is wrong: $why"
    fi
}

stage 0644 0644
rc="$(config_diff)"
if [ "$rc" -ne 1 ]; then
    fail "config-diff (Markdown) on readable trees exited $rc, expected 1: $(head -c 400 "$err" | tr '\n' ' ')"
elif [ ! -s "$out" ]; then
    fail "config-diff (Markdown) on readable trees exited 1 but wrote no report"
fi
check "on readable trees" ok 1

stage 0600 0644
check "with the base side unreadable to uid $image_uid" base 1

stage 0644 0600
check "with the PR side unreadable to uid $image_uid" pr 2

# ── 3. fed-key can generate a keypair ─────────────────────────────────────
rc=0
docker run --rm --platform "$PLATFORM" "$IMG" \
    fed-key --namespace smoke --jwks-out /tmp/federation-jwks.json \
    > "$out" 2> "$err" || rc=$?
# ⛔ never print $out: it holds a private key.
if [ "$rc" -ne 0 ]; then
    fail "fed-key exited $rc: $(head -c 400 "$err" | tr '\n' ' ')"
elif ! grep -q '^kind: Secret$' "$out"; then
    fail "fed-key exited 0 but stdout is not a Secret manifest"
fi

# ── 4. the shared rules are written and compared, with the image's promtool ─
cp -R "$SHARED" "$work/shared"
chmod -R a+rX "$work/shared"
install -d -m 0777 "$work/onboard"   # the image's user writes here
rc=0
docker run --rm --platform "$PLATFORM" -v "$work/shared:/data/shared:ro" -v "$work/onboard:/data/onboard" "$IMG" \
    onboard --rule-files /data/shared/rules.yaml --share-rules --tenant-label namespace -o /data/onboard/out \
    > "$out" 2> "$err" || rc=$?
if [ "$rc" -ne 0 ]; then
    fail "onboard --share-rules exited $rc: $(head -c 400 "$err" | tr '\n' ' ')"
else
    docker run --rm --platform "$PLATFORM" -v "$work/shared:/data/shared:ro" -v "$work/onboard:/data/onboard:ro" "$IMG" \
        verify-shared-rules --rule-files /data/shared/rules.yaml --onboard-dir /data/onboard/out \
        --series /data/shared/series.json --json > "$out" 2> "$err" || rc=$?
    if [ "$rc" -ne 0 ]; then
        fail "verify-shared-rules exited $rc: $(head -c 400 "$err" | tr '\n' ' ')"
    elif ! why="$(python3 - "$out" 2>&1 <<'PY'
import json, sys
try:
    got = {k: n for k, n in json.load(open(sys.argv[1], encoding="utf-8"))["summary"].items() if n}
except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
    sys.exit(f"stdout is not its JSON ({exc!r})")
if got != {"proved": 1}:
    sys.exit(f"its summary is {got}, expected one rule proved")
PY
)"; then
        fail "verify-shared-rules exited 0 but $why"
    fi
fi

if [ "$failed" -ne 0 ]; then
    echo "✗ ${IMG} failed the da-tools release smoke" >&2
    exit 1
fi
echo "✓ ${IMG} passed the da-tools release smoke (uid $image_uid, $n subcommands)"
