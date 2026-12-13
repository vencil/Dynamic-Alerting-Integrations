#!/bin/sh
# da_tools_go_binaries.sh — print the Go binaries the da-tools image bundles,
# read from THE list, components/da-tools/app/go-binaries.txt (one reader, so
# no consumer parses that file its own way).
#
#   da_tools_go_binaries.sh             every bundled binary, one name per line
#   da_tools_go_binaries.sh --released  the ones a tools/v* release publishes
#   da_tools_go_binaries.sh --rows      name module package stamp released
#
# Exit 2 (and nothing on stdout) when the list is missing, a row does not have
# its five columns, or it names nothing: a caller looping over an empty answer
# would build or stub nothing and still pass.
set -eu
LIST="$(cd "$(dirname "$0")/../.." && pwd)/components/da-tools/app/go-binaries.txt"
if [ ! -f "$LIST" ]; then
    echo "da_tools_go_binaries.sh: $LIST is missing" >&2
    exit 2
fi
case "${1:-}" in
    "") cols='$1' ; filter='1' ;;
    --released) cols='$1' ; filter='$5 == "yes"' ;;
    --rows) cols='$1, $2, $3, $4, $5' ; filter='1' ;;
    *) echo "usage: da_tools_go_binaries.sh [--released|--rows]" >&2; exit 2 ;;
esac
out="$(awk -v f="$LIST" '
    NF == 0 || $1 ~ /^#/ { next }
    NF != 5 || ($4 != "yes" && $4 != "no") || ($5 != "yes" && $5 != "no") {
        printf "%s:%d: expected: name module package stamp(yes|no) released(yes|no)\n", f, NR > "/dev/stderr"
        bad = 1
    }
    '"$filter"' { print '"$cols"' }
    END { exit bad }' "$LIST")" || exit 2
if [ -z "$out" ]; then
    echo "da_tools_go_binaries.sh: $LIST names no binary${1:+ for $1}" >&2
    exit 2
fi
printf '%s\n' "$out"
