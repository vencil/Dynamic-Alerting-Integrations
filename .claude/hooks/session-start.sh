#!/bin/bash
# SessionStart hook — make this checkout able to run its own gates.
#
# WHY THIS EXISTS
#   A Claude Code on the web session starts from a FRESH shallow clone. Nothing
#   a previous session installed survives, and the repo's quality gates fail
#   *silently or misleadingly* without these things. Each was added because a
#   session actually lost time to it:
#
#   1. pre-commit missing        → `.git/hooks/` has no pre-commit hook (a
#                                  fresh clone only carries git-lfs's), so
#                                  every hook is simply not run at commit
#                                  time. Nothing warns you; commits just
#                                  sail through ungated.
#   2. shallow clone has no tags → `image-pin-capability-check` aborts with
#                                  "git tag 'tools/vX.Y.Z' does not resolve",
#                                  which reads like a bad pin rather than a
#                                  missing fetch.
#   3. tests/e2e/node_modules    → `playwright-lint` fails; the message even
#      absent (gitignored)         explains it passes in the main checkout and
#                                  fails in a fresh tree. tools/portal/node_modules
#                                  likewise: `jsx-syntax-check` parses with its
#                                  esbuild and exits 2 without it (#3669).
#   4. pytest & friends missing  → every tests/**/*.py suite is uncollectable
#                                  (ModuleNotFoundError), so "no failures" is
#                                  indistinguishable from "nothing ran".
#   5. mkdocs missing            → the mkdocs strict guard (installed first
#                                  below, via scripts/ops/install_prepush_hook.sh
#                                  — it is not a pre-commit hook id any more,
#                                  #1689) degrades to a warn-only Tier 2 and
#                                  exits 0. Installing the guards while leaving
#                                  this one inert is worse than not installing
#                                  them: it LOOKS wired.
#   6. helm / golangci-lint      → the container has no helm, so every helm-
#      absent or off-pin           gated test (tests/helm and more) skips
#                                  silently: 17 skipped looked like a pass in
#                                  #2927. Its golangci-lint was 2.5.0 against
#                                  a 2.12.2 pin and failed reading the config
#                                  (#2955). Both are installed below at the
#                                  pinned version, checksum-verified; the
#                                  helm-gated tests treat a remote session as
#                                  "helm required" (tests/_helm_gate.py), so a
#                                  missing helm is now red, not skipped.
#   7. hadolint absent           → since #3610 the iac-sast-check hook BLOCKS
#                                  when hadolint did not run, and a remote
#                                  session has neither the binary nor a docker
#                                  daemon for the wrapper's image fallback — so
#                                  `make pr-preflight` writes no marker and the
#                                  pre-push guard refuses every push (#3627).
#
#   Items 2 and 3 have been misfiled as "pre-existing debt / BLOCKED hooks" in a
#   handoff note before. They are neither — they are this list.
#
# ⛔ THIS HOOK MAY NEVER RUN — SEE #1719
#   In a web session that started with no repo attached and got this one via
#   `add_repo` later, the project root is the PARENT of this repo
#   (`/home/user`), so Claude Code reads `/home/user/.claude/settings.json` and
#   this repo's `.claude/settings.json` is never loaded at all. (A session
#   started with this one repo loads it normally — measured in #1719; two
#   or more repos unmeasured.) Measured: the
#   PreToolUse session-guards declared in the same file have zero effect
#   there. That is why this script ends by writing a RESULT line to a marker: the
#   session bootstrap in CLAUDE.md checks for it, so "the hook did not run" is
#   VISIBLE instead of silent. Do not remove the marker to tidy up.
#
# VERSIONS come from requirements/ci-constraints.txt, the repo's own SSOT, so a
# local run and a CI run agree. Do not add unpinned installs here. The two
# binaries pinned below follow .devcontainer/devcontainer.json (`helm`,
# `golangciLintVersion`); tests/shared/test_toolchain_pin_parity.py turns a
# bump in one place and not the other red.
set -euo pipefail

# --- Pinned binaries (step 6) -----------------------------------------------
# ⛔ The sha256 is pinned HERE, not fetched next to the tarball: a checksum
# from the same server only proves the download was not truncated. Bumping a
# version means re-verifying the upstream checksum once and writing it here
# (docs/internal/toolchain-versions.md, "升版的通則").
HELM_VERSION=4.3.0
HELM_SHA256=86584a54def73570558f66f5111cc53dfed56689637ae32c1201205d494f54fb
GOLANGCI_LINT_VERSION=2.12.2
GOLANGCI_LINT_SHA256=8df580d2670fed8fa984aac0507099af8df275e665215f5c7a2ae3943893a553
# node: the SSOT is the dev container's node feature `version`, a MAJOR only
# (docs/internal/toolchain-versions.md). An exact release is pinned here so the
# download can be verified; its major must equal the dev container's, which
# tests/shared/test_toolchain_pin_parity.py asserts (#3611). SHA-256 of
# node-v<NODE_VERSION>-linux-x64.tar.xz from nodejs.org's SHASUMS256.txt.
NODE_VERSION=24.22.2
NODE_SHA256=48cc0e21e048790e54c0cf5749c2725005313d652651c40b7a21feb9697aaf75
# hadolint is NOT pinned here: its version and checksum are read below, at run
# time, from the lint wrapper that owns them —
# scripts/tools/lint/check_iac_vibe_rules.py
# (`HADOLINT_VERSION` / `HADOLINT_SHA256`) — so there is no copy here to drift
# (#3627).
HADOLINT_PIN_SRC=scripts/tools/lint/check_iac_vibe_rules.py
# kube-linter, pint and promtool the same way (#3611): each pin is read from
# the file that owns it, and none is written here.
KUBE_LINTER_PIN_SRC=scripts/tools/lint/check_iac_helm.py
PINT_PIN_SRC=scripts/tools/lint/check_pint.py
PROMTOOL_PIN_SRC=.devcontainer/install-promtool.sh

# Local machines already have a configured environment; only the ephemeral
# remote containers need this.
if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

# ⛔ Two steps, not `cd "$(...)"`. A failed `git rev-parse` yields an empty
# string and `cd ""` SUCCEEDS in bash (exit 0, cwd unchanged) — so `set -e`
# never fires and every step below runs in the wrong directory, with
# `-c requirements/ci-constraints.txt` silently unresolvable. Measured.
ROOT="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || true)}"
if [ -z "$ROOT" ] || [ ! -f "$ROOT/requirements/ci-constraints.txt" ]; then
  printf '  [session-start] ⛔ cannot locate the repo root (CLAUDE_PROJECT_DIR unset and cwd is not this checkout)\n' >&2
  exit 1
fi
cd "$ROOT"

# Set, VIBE_SESSION_START_MARKER moves the marker; CLAUDE.md still reads the
# default. Only the tests set it.
MARKER="${VIBE_SESSION_START_MARKER:-/tmp/vibe-session-start-hook.ran}"
say() { printf '  [session-start] %s\n' "$1"; }
note() { printf '%s\n' "$1" >> "$MARKER"; }

# Set, VIBE_SESSION_START_BIN moves where the pinned binaries go. Only the
# tests set it.
TOOL_BIN="${VIBE_SESSION_START_BIN:-/usr/local/bin}"
# node is a tree, not one binary: it is unpacked into NODE_HOME and node / npm
# / npx are linked into NODE_LINK_BIN. ⛔ Not $TOOL_BIN: the base image's
# /opt/node22/bin comes before /usr/local/bin on PATH and would shadow it;
# $HOME/.local/bin comes before both (measured, #3611). Only the tests move them.
NODE_HOME="${VIBE_SESSION_START_NODE_HOME:-/opt}/node-v$NODE_VERSION"
NODE_LINK_BIN="${VIBE_SESSION_START_NODE_LINK_BIN:-$HOME/.local/bin}"

# at_pin <tool> <version>: does the <tool> that PATH resolves report <version>?
# ⛔ PATH's copy, not $TOOL_BIN's: the tests call whichever comes first, so an
# older one earlier on PATH would shadow a correct install and still be used.
# Output is captured before matching: `cmd | grep -q` under pipefail can fail on
# SIGPIPE with the version present.
at_pin() {
  local out
  # An unreadable pin is an empty version; nothing is "at" it.
  [ -n "$2" ] || return 1
  command -v "$1" >/dev/null 2>&1 || return 1
  case "$1" in
    helm) out="$(helm version --short 2>/dev/null)" || return 1
          case "$out" in "v$2" | "v$2+"*) return 0 ;; esac ;;
    # Reads "golangci-lint has version X built with ...". If upstream rewords
    # that line this fails closed (RESULT=failed every start), never open.
    golangci-lint) out="$(golangci-lint version 2>/dev/null)" || return 1
          case "$out" in *" version $2 "*) return 0 ;; esac ;;
    # Reads "Haskell Dockerfile Linter X.Y.Z"; the pin carries a leading "v".
    hadolint) out="$(hadolint --version 2>/dev/null)" || return 1
          case "$out" in *" ${2#v}") return 0 ;; esac ;;
    # Prints "v24.22.2".
    node) out="$(node --version 2>/dev/null)" || return 1
          [ "$out" = "v$2" ] && return 0 ;;
    # Prints the bare version ("0.7.4"); the pin carries a leading "v".
    kube-linter) out="$(kube-linter version 2>/dev/null)" || return 1
          [ "$out" = "${2#v}" ] && return 0 ;;
    # Prints "0.86.0 (revision: ...)".
    pint) out="$(pint version 2>/dev/null)" || return 1
          case "$out" in "$2" | "$2 "*) return 0 ;; esac ;;
    # First line "promtool, version 3.15.1 (branch: ...".
    promtool) out="$(promtool --version 2>&1)" || return 1
          case "$out" in "promtool, version $2 "*) return 0 ;; esac ;;
  esac
  return 1
}

# py_pin <NAME> <file>: the value of every module-level line `NAME = "value"`
# in <file>, one per line (nothing when there is none or the file is missing).
py_pin() {
  sed -n -E "s/^$1[[:space:]]*=[[:space:]]*\"([^\"]+)\"[[:space:]]*\$/\\1/p" "$2" 2>/dev/null || true
}
HADOLINT_VERSION="$(py_pin HADOLINT_VERSION "$HADOLINT_PIN_SRC")"
HADOLINT_SHA256="$(py_pin HADOLINT_SHA256 "$HADOLINT_PIN_SRC")"
# ⛔ Shape-checked, not just non-empty: both are interpolated into a URL and a
# checksum line, and a wrong-looking value is a broken SSOT, not a version.
# This is also what refuses two definitions: their values joined by a newline
# match neither shape, so a duplicate is never resolved by picking one.
[[ "$HADOLINT_VERSION" =~ ^v[0-9]+(\.[0-9]+)*$ ]] || HADOLINT_VERSION=""
[[ "$HADOLINT_SHA256" =~ ^[0-9a-f]{64}$ ]] || HADOLINT_SHA256=""

# sh_pin <NAME> <file>: the value of every top-level line `NAME=value` in a
# shell script (install-promtool.sh), one per line.
sh_pin() {
  sed -n -E "s/^$1=([^[:space:]#\"']+)[[:space:]]*\$/\\1/p" "$2" 2>/dev/null || true
}
KUBE_LINTER_VERSION="$(py_pin KUBE_LINTER_VERSION "$KUBE_LINTER_PIN_SRC")"
KUBE_LINTER_SHA256="$(py_pin KUBE_LINTER_SHA256 "$KUBE_LINTER_PIN_SRC")"
PINT_VERSION="$(py_pin PINT_VERSION "$PINT_PIN_SRC")"
PINT_SHA256="$(py_pin PINT_SHA256 "$PINT_PIN_SRC")"
PROMTOOL_VERSION="$(sh_pin PROM_VERSION "$PROMTOOL_PIN_SRC")"
PROMTOOL_SHA256="$(sh_pin PROM_SHA256 "$PROMTOOL_PIN_SRC")"
[[ "$KUBE_LINTER_VERSION" =~ ^v[0-9]+(\.[0-9]+)*$ ]] || KUBE_LINTER_VERSION=""
[[ "$KUBE_LINTER_SHA256" =~ ^[0-9a-f]{64}$ ]] || KUBE_LINTER_SHA256=""
[[ "$PINT_VERSION" =~ ^[0-9]+(\.[0-9]+)*$ ]] || PINT_VERSION=""
[[ "$PINT_SHA256" =~ ^[0-9a-f]{64}$ ]] || PINT_SHA256=""
[[ "$PROMTOOL_VERSION" =~ ^[0-9]+(\.[0-9]+)*$ ]] || PROMTOOL_VERSION=""
[[ "$PROMTOOL_SHA256" =~ ^[0-9a-f]{64}$ ]] || PROMTOOL_SHA256=""

# install_pinned <tool> <version> <url> <sha256> [<path inside the tarball>]
# Without the fifth argument the download is the binary itself.
# On failure returns 1 with the reason in $why.
install_pinned() {
  local tmp
  why=""
  if at_pin "$1" "$2"; then return 0; fi
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) ;;
    *) why="no pinned checksum for $(uname -s)-$(uname -m)"; return 1 ;;
  esac
  tmp="$(mktemp -d)" || { why="mktemp"; return 1; }
  # Bounded: a stalled server must not hang session start.
  if ! curl -fsSL --retry 3 --connect-timeout 20 --max-time 300 -o "$tmp/pkg" "$3"; then
    why="download"
  elif ! printf '%s  %s\n' "$4" "$tmp/pkg" | sha256sum -c - >/dev/null 2>&1; then
    why="sha256 mismatch"
  elif [ -n "${5:-}" ] && ! tar -xzf "$tmp/pkg" -C "$tmp" "$5"; then
    why="unpack"
  elif ! install -m 0755 "$tmp/${5:-pkg}" "$TOOL_BIN/$1"; then
    why="install into $TOOL_BIN"
  elif ! at_pin "$1" "$2"; then
    why="PATH resolves $(command -v "$1" || echo nothing), not $2"
  fi
  rm -rf "$tmp"
  [ -z "$why" ]
}

# link_node: node, npm and npx from NODE_HOME into NODE_LINK_BIN.
link_node() {
  local t
  mkdir -p "$NODE_LINK_BIN" || return 1
  for t in node npm npx; do
    ln -sfn "$NODE_HOME/bin/$t" "$NODE_LINK_BIN/$t" || return 1
  done
}

# install_node: the pinned node release, verified, unpacked whole into
# NODE_HOME (npm needs its lib/ tree) and linked; then PATH must resolve it.
# On failure returns 1 with the reason in $why.
install_node() {
  local tmp
  why=""
  if at_pin node "$NODE_VERSION"; then return 0; fi
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) ;;
    *) why="no pinned checksum for $(uname -s)-$(uname -m)"; return 1 ;;
  esac
  tmp="$(mktemp -d)" || { why="mktemp"; return 1; }
  if ! curl -fsSL --retry 3 --connect-timeout 20 --max-time 300 -o "$tmp/pkg" \
       "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz"; then
    why="download"
  elif ! printf '%s  %s\n' "$NODE_SHA256" "$tmp/pkg" | sha256sum -c - >/dev/null 2>&1; then
    why="sha256 mismatch"
  elif ! { rm -rf "$NODE_HOME" && mkdir -p "$NODE_HOME" \
           && tar -xJf "$tmp/pkg" -C "$NODE_HOME" --strip-components=1; }; then
    why="unpack"
  elif ! link_node; then
    why="link into $NODE_LINK_BIN"
  elif ! at_pin node "$NODE_VERSION"; then
    why="PATH resolves $(command -v node || echo nothing), not v$NODE_VERSION"
  fi
  rm -rf "$tmp"
  [ -z "$why" ]
}

# --- Pre-push guards, first and on every run --------------------------------
# ⛔ Every run, the no-op below included (#2761): a .git/hooks/pre-push being
# there says nothing about what it is (pre-commit's template, a hook someone
# wrote), and the installer is idempotent.
# ⛔ Before `pre-commit install`, which is skipped when the installer fails
# (it refuses core.hooksPath set, a symlinked hooks directory): run first,
# pre-commit's hook would land wherever the link leads. A failure skips nothing
# else — the Python deps, tags and e2e deps below do not depend on .git/hooks.
# ⛔ NOT `pre-commit install --hook-type pre-push` (#1689). Since the three
# pre-push guards left .pre-commit-config.yaml that command installs a hook
# which runs ZERO pre-push hooks — and a hook pre-commit runs is handed only one
# refspec anyway, which is the defect #1689 removed. The installer owns
# .git/hooks/pre-push (replacing git-lfs's hook on a fresh clone; the
# dispatcher runs git lfs itself). Without it a remote session pushes with no
# guards.
say "installing the pre-push guards"
guards_failed=""
bash scripts/ops/install_prepush_hook.sh || guards_failed=1

# --- commit-msg hook, every run too ----------------------------------------
# ⛔ This script is the ONLY installer of git hooks in a cloud session:
# session-guards/session-init.py skips them when CLAUDE_CODE_REMOTE=true, so a
# session whose settings never loaded (#1719) and ran this by hand still gets
# pre-push, commit-msg and pre-commit. Copied, not linked, like session-init
# does locally; skipped when the installer above refused, for the same reason
# `pre-commit install` is (core.hooksPath / a symlinked hooks dir).
commitmsg_failed=""
if [ -z "$guards_failed" ] && [ -f scripts/hooks/commit-msg ]; then
  hooks_dir="$(git rev-parse --path-format=absolute --git-path hooks 2>/dev/null || true)"
  if [ -z "$hooks_dir" ]; then
    commitmsg_failed=1
  elif ! cmp -s scripts/hooks/commit-msg "$hooks_dir/commit-msg"; then
    say "installing the commit-msg hook"
    { mkdir -p "$hooks_dir" && cp scripts/hooks/commit-msg "$hooks_dir/commit-msg" \
      && chmod 755 "$hooks_dir/commit-msg"; } || commitmsg_failed=1
  fi
  [ -z "$commitmsg_failed" ] || say "⛔ commit-msg hook NOT installed — commit headers are not checked locally"
fi

# SessionStart fires for more than a cold start (a resumed or compacted session
# reuses the SAME container, where everything below is already in place). Doing
# the work again is not free: `npm ci` DELETES tests/e2e/node_modules and
# reinstalls it every time. So no-op when the last run ended in RESULT=ok, the
# guards are in place, the e2e deps that run installed are still there, the
# portal deps are as fresh as package-lock.json (the `make portal-deps`
# predicate: a lockfile bump on another branch must reinstall — its esbuild
# version is checked by jsx-syntax-check, #3669), and
# `pre-commit install` succeeds, and helm, golangci-lint and hadolint are still
# at their pins. Anything else runs the whole script again.
# ⛔ The commit hook is reinstalled, not inspected (#2790): one that exists may
# still not run (mode 0644) or not be pre-commit's (an `exit 0` stub), and
# `pre-commit install` is idempotent. Its stdout is kept, as in step 3. A
# failure here falls through, and step 3 records it.
if [ -z "$guards_failed" ] && [ -z "$commitmsg_failed" ] && [ -f "$MARKER" ] \
  && grep -q '^RESULT=ok$' "$MARKER" 2>/dev/null \
  && command -v pre-commit >/dev/null 2>&1 \
  && { [ ! -f tests/e2e/package.json ] || [ -d tests/e2e/node_modules ]; } \
  && { [ ! -f tools/portal/package.json ] || { [ -f tools/portal/node_modules/.package-lock.json ] \
       && ! [ tools/portal/package-lock.json -nt tools/portal/node_modules/.package-lock.json ]; }; } \
  && at_pin helm "$HELM_VERSION" && at_pin golangci-lint "$GOLANGCI_LINT_VERSION" \
  && at_pin hadolint "$HADOLINT_VERSION" \
  && at_pin kube-linter "$KUBE_LINTER_VERSION" && at_pin pint "$PINT_VERSION" \
  && at_pin promtool "$PROMTOOL_VERSION" && at_pin node "$NODE_VERSION" \
  && pre-commit install; then
  note "re-run at $(date -u +%Y-%m-%dT%H:%M:%SZ): already bootstrapped, no-op"
  say "already bootstrapped (marker: $MARKER) — nothing else to do"
  exit 0
fi

: > "$MARKER"
note "session-start.sh ran at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
note "repo_root=$ROOT"
[ -z "$guards_failed" ] || note "pre-push-guards=FAILED (the installer's reason is in this run's output)"

# --- 0. The constraints file must only pin versions ------------------------
# ⛔ pip HONORS global options written inside a `-c` constraints file. Measured:
# a constraints file whose first line is `--index-url http://127.0.0.1:9/simple`
# makes pip print "Looking in indexes: http://127.0.0.1:9/simple" and fetch from
# there. Since this hook runs unattended at session start, a single line landing
# in requirements/ci-constraints.txt would silently repoint every install below
# at an attacker-controlled index. CI has the same exposure but at least runs in
# a throwaway runner; this one installs into the environment you then work in.
# The file is a version SSOT and has never carried such a line — so refuse to
# proceed if it ever does, rather than discover it afterwards.
if grep -nE '^[[:space:]]*(--(index-url|extra-index-url|find-links|trusted-host)|-i[[:space:]]|-f[[:space:]])' \
     requirements/ci-constraints.txt; then
  say "⛔ requirements/ci-constraints.txt redirects the package index (lines above)."
  say "   Refusing to install from it. It is a version-pin SSOT; it must not set an index."
  note "RESULT=failed (${guards_failed:+install_prepush_hook; }constraints file sets a package index)"
  exit 1
fi

# --- 1. Python toolchain (pinned by requirements/ci-constraints.txt) --------
# Same package set the CI test lane installs (.github/workflows/ci.yml), plus
# the mkdocs trio that `make lint-docs-mkdocs` and the mkdocs-strict pre-push
# hook need.
CI_PKGS="pytest pytest-cov pytest-timeout pytest-xdist \
hypothesis pathspec jsonschema check-jsonschema pre-commit markdown vulture"
DOCS_PKGS="mkdocs-material mkdocs-static-i18n pymdown-extensions"

# ⛔ PyYAML is installed SEPARATELY and it is the only one that gets
# `--ignore-installed`. That flag is `-I`: a BOOLEAN that takes no argument, so
# `--ignore-installed PyYAML` does NOT scope it to PyYAML — it turns on
# overwrite-install for the WHOLE transaction and adds `PyYAML` as another
# requirement. pip's own help says "This can break your system". The narrow
# problem it solves is real (these images carry a distro-managed PyYAML that
# pip cannot uninstall, which fails the whole transaction), so it is applied to
# exactly the one package that needs it.
say "installing PyYAML (distro-managed copy cannot be uninstalled — see comment)"
pip install --quiet --ignore-installed pyyaml -c requirements/ci-constraints.txt \
  || say "  could not install pyyaml"

say "installing Python deps (pinned via requirements/ci-constraints.txt)"
# shellcheck disable=SC2086  # word splitting is intended: these are package names
pip install --quiet $CI_PKGS $DOCS_PKGS -c requirements/ci-constraints.txt || {
  say "bulk install failed — retrying per package so one bad dep costs only itself"
  for p in $CI_PKGS $DOCS_PKGS; do
    pip install --quiet "$p" -c requirements/ci-constraints.txt || say "  could not install: $p"
  done
}

# --- 2. Verify what actually landed ---------------------------------------
# ⛔ Do not print "ready" on the strength of the installer's exit code. An
# earlier version checked only pre-commit, so a failed pytest install still
# ended in "ready" — the exact "claim decoupled from evidence" shape this repo
# keeps getting burned by.
missing=""
for mod in yaml pytest hypothesis pathspec jsonschema mkdocs; do
  python3 -c "import $mod" 2>/dev/null || missing="$missing $mod"
done
command -v pre-commit >/dev/null 2>&1 || missing="$missing pre-commit(cli)"
if [ -n "$missing" ]; then
  say "⛔ NOT importable after install:$missing"
  note "MISSING:$missing"
  # ⛔ And this MUST reach the final RESULT line. Writing RESULT=ok next to a
  # MISSING line is the same claim-without-evidence shape the comment above
  # warns about, and it has two teeth: CLAUDE.md tells the next session that
  # RESULT=ok means "gates ready", and the no-op predicate at the top of this
  # script greps for exactly that string — so a half-installed container would
  # short-circuit every later run and never repair itself. Measured: with
  # mkdocs uninstallable, the marker carried "MISSING: mkdocs" AND "RESULT=ok",
  # and the next run no-opped with mkdocs still absent.
  bootstrap_incomplete="$missing"
else
  note "python-deps=ok"
fi

# pre-commit is the one that cannot be missing: every commit gate in this repo
# runs through it, and a session without it commits completely ungated.
if ! command -v pre-commit >/dev/null 2>&1; then
  say "⛔ pre-commit is NOT installed — commits in this session are UNGATED."
  note "RESULT=failed (${guards_failed:+install_prepush_hook; }pre-commit missing)"
  exit 1
fi

# --- 3. Wire pre-commit into .git/hooks ------------------------------------
# ⛔ stdout is NOT discarded. pre-commit reports there what it did or refused,
# e.g. "Running in migration mode with existing hooks at
# .git/hooks/pre-commit.legacy" — and its errors, on stdout, not stderr. Hiding
# them is how a broken or surprising install becomes invisible.
if [ -n "$guards_failed" ]; then
  say "⛔ skipping pre-commit install: the pre-push installer failed (its reason is above)"
  say "   whatever commit hook was already there is untouched; with none, commits are UNGATED"
  note "git-hooks=SKIPPED"
else
  say "installing pre-commit hooks (commit stage)"
  if ! pre-commit install; then
    say "⛔ pre-commit hooks NOT installed — commits in this session are UNGATED."
    note "RESULT=failed (pre-commit install)"
    exit 1
  fi
  note "git-hooks=installed"
fi

# --- 4. Tags (shallow clones arrive without them) --------------------------
say "fetching tags (image-pin-capability-check resolves pinned image tags)"
if git fetch --tags --quiet; then
  note "tags=fetched"
else
  say "  tag fetch failed (offline?) — image-pin hook may report a false negative"
  note "tags=FAILED"
fi

# --- 4b. node at its pin (#3611) --------------------------------------------
# Before the e2e `npm ci` below, so that runs on the pinned node and its npm.
# A failure here does not stop the steps around it, but it is in RESULT.
toolchain_failed=""
say "installing node v$NODE_VERSION (sha256-pinned; major from the dev container)"
if install_node; then
  note "node=v$NODE_VERSION"
else
  say "  ⛔ node v$NODE_VERSION not installed: $why"
  note "node=FAILED ($why)"
  toolchain_failed="node: $why"
fi

# --- 5. E2E lint dependencies ----------------------------------------------
# ⛔ `npm ci`, not `npm install`. CI uses `npm ci` everywhere, and `npm install`
# silently REWRITES the tracked package-lock.json when it is out of sync with
# package.json — dirtying someone's work tree at session start and manufacturing
# the "green locally, red in CI" split. If ci fails, say so loudly rather than
# papering over a genuinely out-of-sync lockfile.
if [ -f tests/e2e/package.json ]; then
  say "installing tests/e2e deps (playwright-lint's eslint config)"
  if npm ci --prefix tests/e2e --no-audit --no-fund --silent; then
    note "e2e-deps=ok"
  else
    say "  npm ci failed (lockfile out of sync?) — playwright-lint will fail until fixed"
    note "e2e-deps=FAILED"
  fi
fi
# The portal's lockfile esbuild: `jsx-syntax-check` parses every portal source
# with it, as build.mjs bundles (#3669). Same `npm ci` rule as above.
if [ -f tools/portal/package.json ]; then
  say "installing tools/portal deps (jsx-syntax-check's esbuild)"
  if npm ci --prefix tools/portal --no-audit --no-fund --silent; then
    note "portal-deps=ok"
  else
    say "  npm ci failed (lockfile out of sync?) — jsx-syntax-check will exit 2 until fixed"
    note "portal-deps=FAILED"
  fi
fi

# --- 6. helm + golangci-lint at their pins (#2955) --------------------------
# A failure here does not stop the steps around it, but it is in RESULT: a
# remote session without helm turns the helm-gated tests red (tests/_helm_gate.py).
say "installing helm v$HELM_VERSION, golangci-lint v$GOLANGCI_LINT_VERSION, hadolint ${HADOLINT_VERSION:-(pin unreadable)}, kube-linter ${KUBE_LINTER_VERSION:-(pin unreadable)}, pint ${PINT_VERSION:-(pin unreadable)} and promtool ${PROMTOOL_VERSION:-(pin unreadable)} (sha256-pinned)"
if install_pinned helm "$HELM_VERSION" \
     "https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz" \
     "$HELM_SHA256" linux-amd64/helm; then
  note "helm=$HELM_VERSION"
else
  say "  ⛔ helm v$HELM_VERSION not installed: $why"
  note "helm=FAILED ($why)"
  toolchain_failed="${toolchain_failed:+$toolchain_failed; }helm: $why"
fi
if install_pinned golangci-lint "$GOLANGCI_LINT_VERSION" \
     "https://github.com/golangci/golangci-lint/releases/download/v${GOLANGCI_LINT_VERSION}/golangci-lint-${GOLANGCI_LINT_VERSION}-linux-amd64.tar.gz" \
     "$GOLANGCI_LINT_SHA256" "golangci-lint-${GOLANGCI_LINT_VERSION}-linux-amd64/golangci-lint"; then
  note "golangci-lint=$GOLANGCI_LINT_VERSION"
else
  say "  ⛔ golangci-lint v$GOLANGCI_LINT_VERSION not installed: $why"
  note "golangci-lint=FAILED ($why)"
  toolchain_failed="${toolchain_failed:+$toolchain_failed; }golangci-lint: $why"
fi
# --- 6b. binaries whose pin lives in the file that owns it -------------------
# hadolint (#3627), kube-linter, pint and promtool (#3611): version and
# checksum are read above from their SSOT, never written in this script.
# install_owned_pin <tool> <version> <sha256> <pin source> <url> [<path in tarball>]
install_owned_pin() {
  if [ -z "$2" ] || [ -z "$3" ]; then
    why="pin unreadable from $4"
  elif install_pinned "$1" "$2" "$5" "$3" "${6:-}"; then
    note "$1=$2"
    return 0
  fi
  say "  ⛔ $1 ${2:-} not installed: $why"
  note "$1=FAILED ($why)"
  toolchain_failed="${toolchain_failed:+$toolchain_failed; }$1: $why"
}
# The hadolint release asset is the bare binary, not a tarball.
install_owned_pin hadolint "$HADOLINT_VERSION" "$HADOLINT_SHA256" "$HADOLINT_PIN_SRC" \
  "https://github.com/hadolint/hadolint/releases/download/${HADOLINT_VERSION}/hadolint-Linux-x86_64"
install_owned_pin kube-linter "$KUBE_LINTER_VERSION" "$KUBE_LINTER_SHA256" "$KUBE_LINTER_PIN_SRC" \
  "https://github.com/stackrox/kube-linter/releases/download/${KUBE_LINTER_VERSION}/kube-linter-linux.tar.gz" \
  kube-linter
install_owned_pin pint "$PINT_VERSION" "$PINT_SHA256" "$PINT_PIN_SRC" \
  "https://github.com/cloudflare/pint/releases/download/v${PINT_VERSION}/pint-${PINT_VERSION}-linux-amd64.tar.gz" \
  pint-linux-amd64
install_owned_pin promtool "$PROMTOOL_VERSION" "$PROMTOOL_SHA256" "$PROMTOOL_PIN_SRC" \
  "https://github.com/prometheus/prometheus/releases/download/v${PROMTOOL_VERSION}/prometheus-${PROMTOOL_VERSION}.linux-amd64.tar.gz" \
  "prometheus-${PROMTOOL_VERSION}.linux-amd64/promtool"

# --- 7. Pre-build pre-commit's hook environments ---------------------------
# Optional but high-value: the first `pre-commit run` otherwise spends minutes
# building venvs. The container image is cached after this hook completes, so
# paying it here means every later session starts warm.
say "pre-building pre-commit hook environments (cached into the container image)"
pre-commit install-hooks >/dev/null 2>&1 || say "  install-hooks incomplete — first run will build the rest"

failed=""
if [ -n "$guards_failed" ]; then
  failed="install_prepush_hook"
  say "⛔ pre-push guards NOT installed — no guard runs on push (the installer's reason is above)"
fi
if [ -n "$commitmsg_failed" ]; then
  failed="${failed:+$failed; }commit-msg"
fi
if [ -n "${bootstrap_incomplete:-}" ]; then
  failed="${failed:+$failed; }not importable:$bootstrap_incomplete"
  say "⛔ bootstrap INCOMPLETE — not importable:$bootstrap_incomplete"
fi
if [ -n "$toolchain_failed" ]; then
  failed="${failed:+$failed; }$toolchain_failed"
fi
if [ -n "$failed" ]; then
  note "RESULT=failed ($failed)"
  say "   the next session start will retry rather than no-op (marker: $MARKER)"
  exit 1
fi

note "RESULT=ok"
say "ready (marker: $MARKER)"
