#!/usr/bin/env bash
# Compile requirements/ci.in into requirements/ci-constraints.txt (#5011).
#
#   ci_lock.sh                          rewrite the lock (`make ci-lock`)
#   ci_lock.sh --upgrade-package <pkg>  rewrite it, moving <pkg> to the newest
#                                       version ci.in allows (`make ci-lock UPGRADE=<pkg>`)
#   ci_lock.sh --check                  recompile into a temp copy and diff
#                                       (`make ci-lock-check`, pre-commit ci-lock-check)
#
# Exit codes for --check:
#   0  the lock is exactly the compile of ci.in
#   1  it is not (the diff is printed) — run `make ci-lock`
#   2  nothing was compared: uv is missing, or the compile itself failed
#      (PyPI unreachable, resolver error). Reported apart from 1 so a network
#      blip is never read as "the lock is out of date".
#
# The Python version is the major.minor of .python-version (SSOT) and the
# platform is fixed to linux (CI and the dev container). uv keeps every pin
# already in the output that still satisfies ci.in, so the check copies the
# current lock to a temp dir and recompiles there: no diff means the lock is
# what `make ci-lock` would write. A different uv version fails the check only
# if its output differs — the header does not record the version.
#
# Shared by the Makefile and the pre-commit hook (which has no make on a
# Windows host) so the compile command exists once.
set -uo pipefail

cd "$(dirname "$0")/../.." || exit 2
lock=requirements/ci-constraints.txt

if ! command -v uv >/dev/null 2>&1; then
  echo "ci_lock: uv not found; install the pinned version with:" >&2
  echo "  python3 -m pip install -c $lock uv" >&2
  exit 2
fi

py="$(cut -d. -f1,2 .python-version)"
compile() {
  uv pip compile requirements/ci.in --python-version "$py" --python-platform linux \
    --custom-compile-command "make ci-lock" --quiet "$@"
}

if [ "${1:-}" != "--check" ]; then
  compile -o "$lock" "$@"
  exit $?
fi

tmp="$(mktemp -d)" || exit 2
trap 'rm -rf "$tmp"' EXIT
cp "$lock" "$tmp/lock.txt" || exit 2

compile -o "$tmp/lock.txt"
crc=$?
if [ "$crc" -ne 0 ]; then
  echo "ci-lock-check: could not recompile requirements/ci.in (uv rc $crc); the lock was NOT compared" >&2
  exit 2
fi

diff -u "$lock" "$tmp/lock.txt"
drc=$?
case "$drc" in
  0) exit 0 ;;
  1) echo "ci-lock-check: $lock is not the compile of requirements/ci.in; run \`make ci-lock\`" >&2
     exit 1 ;;
  *) echo "ci-lock-check: diff failed (rc $drc); the lock was NOT compared" >&2
     exit 2 ;;
esac
