#!/usr/bin/env bash
# worktree_deps.sh — install the npm dependencies a work tree's hooks need
# (#3984): tools/portal (`jsx-syntax-check`, the portal build) and tests/e2e
# (`playwright-lint`, A-13).
#
# Usage:
#   bash scripts/ops/worktree_deps.sh        (or `make worktree-deps`)
#
# Both node_modules directories are gitignored, so a tree made by
# `git worktree add` starts without them and its first `make pr-preflight`
# fails on those two hooks whatever the branch changed. For each directory:
#
#   1. up to date (node_modules/.package-lock.json, which npm writes, is not
#      older than package-lock.json) → nothing to do;
#   2. else, when this is not the main checkout and the main checkout's
#      package-lock.json is byte for byte this tree's and its node_modules is
#      up to date → hard-link it (`cp -al`): no download, no extra space;
#   3. else → `npm ci`, as CI installs.
#
# ⚠️ Hard links share file contents with the main checkout. npm replaces
#   node_modules as a whole (`npm ci` removes the directory first), so an
#   install in either tree does not reach the other; editing a file inside
#   node_modules by hand would. A link that cannot be made (another file
#   system) falls back to step 3.
#
# Exit status: 0 when both are installed; 1 when an install failed, with the
# directory named (npm's own output says why).
set -euo pipefail

top=$(git rev-parse --show-toplevel)
common=$(git rev-parse --path-format=absolute --git-common-dir)
main_tree=$(dirname "$common")

up_to_date() {  # $1 = package directory
  [ -f "$1/node_modules/.package-lock.json" ] \
    && ! [ "$1/package-lock.json" -nt "$1/node_modules/.package-lock.json" ]
}

for rel in tools/portal tests/e2e; do
  dir="$top/$rel"
  [ -f "$dir/package-lock.json" ] || continue
  if up_to_date "$dir"; then
    echo "==> $rel: node_modules is up to date"
    continue
  fi
  src="$main_tree/$rel"
  if [ "$main_tree" != "$top" ] && up_to_date "$src" \
      && cmp -s "$src/package-lock.json" "$dir/package-lock.json"; then
    rm -rf "$dir/node_modules"
    if cp -al "$src/node_modules" "$dir/node_modules" 2>/dev/null \
        && cp --remove-destination "$src/node_modules/.package-lock.json" \
              "$dir/node_modules/.package-lock.json" 2>/dev/null; then
      # The marker npm writes is copied, not linked: a link keeps the main
      # checkout's mtime, older than this tree's freshly checked-out
      # package-lock.json, so this script and `make portal-deps` would take
      # the install for stale and redo it. A copy is new, and touching it
      # does not touch the main checkout's.
      echo "==> $rel: hard-linked node_modules from the main checkout (same package-lock.json)"
      continue
    fi
    rm -rf "$dir/node_modules"
    echo "==> $rel: cannot hard-link from the main checkout; installing instead"
  fi
  # A node_modules that is a symlink (often a hand-made one to the main
  # checkout) goes first, the link alone: npm ci empties the directory a
  # link points at before it replaces the link.
  if [ -L "$dir/node_modules" ]; then
    rm -f "$dir/node_modules"
  fi
  echo "==> $rel: npm ci"
  if !(cd "$dir" && npm ci --no-audit --no-fund); then
    echo "ERROR: npm ci failed in $rel" >&2
    exit 1
  fi
done
