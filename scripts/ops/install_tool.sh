#!/usr/bin/env bash
# install_tool.sh — install one pinned tool from its toolchain/<tool>.env.
#
# Usage:  install_tool.sh <tool> [<install dir>]
#
# toolchain/<tool>.env is the one place the tool's version and checksum are
# written (docs/internal/toolchain-versions.md). With P the tool name upper-cased
# and `-` turned into `_`, the file sets:
#   P_VERSION  the version (printed, and written to $GITHUB_OUTPUT as `version`)
#   P_SHA256   sha256 of what P_URL serves
#   P_URL      the release asset (may use ${P_VERSION})
#   P_MEMBER   optional: the binary's path inside a .tar.gz asset; without it
#              the asset is the binary itself
#   P_VERSION_ARG  optional: the one argument that makes the binary print its
#              version (default `--version`)
#
# Every asset pinned here is linux-amd64: on another platform nothing is
# downloaded (rc 1; .devcontainer/install-tools.sh turns that into a warning).
#
# The asset is kept in $VIBE_DL_DIR (default ~/.cache/vibe-dl-<tool>, the path
# .github/actions/install-tool caches) under a versioned name and downloaded
# only when absent. A fresh download is verified before it is moved there, and
# the directory is created only then, so a cache post-save after a failed
# download or a checksum mismatch saves nothing. Cached bytes are verified on
# every run too (scripts/ops/_verify_download.sh deletes a mismatching file).
#
# The binary is installed as <install dir>/<tool> (default /usr/local/bin,
# through sudo when that is not writable), then run with P_VERSION_ARG: its
# output must name P_VERSION (a leading `v` on either side ignored). A binary
# that reports another version, or cannot run, is removed again — the pin's
# URL or member names the wrong file.
#
# Exit codes: 0 installed · 1 download, unpack or install failed ·
#             2 usage, or the pin file is missing or incomplete ·
#             3 the bytes are not P_SHA256, or the installed binary does not
#               report P_VERSION — a stale or wrong pin, never an outage, so .github/actions/install-tool fails on it even with
#               best-effort (a Renovate bump that moved P_VERSION without
#               P_SHA256 must go red, renovate.json "Toolchain binaries").
set -euo pipefail

tool="${1:-}"
dest="${2:-/usr/local/bin}"
if [ -z "$tool" ] || [ "$#" -gt 2 ]; then
  echo "usage: install_tool.sh <tool> [<install dir>]" >&2
  exit 2
fi
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
pin="$root/toolchain/$tool.env"
if [ ! -f "$pin" ]; then
  echo "::error::install_tool: no pin file toolchain/$tool.env" >&2
  exit 2
fi

prefix="$(printf '%s' "$tool" | tr 'a-z-' 'A-Z_')"
# shellcheck source=/dev/null
. "$pin"
version_var="${prefix}_VERSION"; sha_var="${prefix}_SHA256"
url_var="${prefix}_URL"; member_var="${prefix}_MEMBER"; arg_var="${prefix}_VERSION_ARG"
version="${!version_var:-}"; sha="${!sha_var:-}"; url="${!url_var:-}"
member="${!member_var:-}"; version_arg="${!arg_var:---version}"
for pair in "$version_var=$version" "$sha_var=$sha" "$url_var=$url"; do
  if [ -z "${pair#*=}" ]; then
    echo "::error::install_tool: toolchain/$tool.env does not set ${pair%%=*}" >&2
    exit 2
  fi
done

platform="${VIBE_INSTALL_PLATFORM:-$(uname -s)-$(uname -m)}"
if [ "$platform" != Linux-x86_64 ]; then
  echo "::error::install_tool: toolchain/$tool.env pins a linux-amd64 asset; this is $platform" >&2
  exit 1
fi

dl="${VIBE_DL_DIR:-$HOME/.cache/vibe-dl-$tool}"
asset="$dl/$tool-$version-${url##*/}"
if [ -f "$asset" ]; then
  bash "$root/scripts/ops/_verify_download.sh" "$asset" "$sha" || exit 3
else
  part="$(mktemp)"
  if ! curl -fsSL --retry 3 --connect-timeout 20 --max-time 300 -o "$part" "$url"; then
    rm -f "$part"
    echo "::error::install_tool: download failed: $url" >&2
    exit 1
  fi
  bash "$root/scripts/ops/_verify_download.sh" "$part" "$sha" || exit 3
  mkdir -p "$dl"
  mv "$part" "$asset"
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
if [ -n "$member" ]; then
  tar -xzf "$asset" -C "$work" "$member" || { echo "::error::install_tool: $asset has no $member" >&2; exit 1; }
  bin="$work/$member"
else
  bin="$asset"
fi
if [ -w "$dest" ] || { [ ! -e "$dest" ] && mkdir -p "$dest" 2>/dev/null; }; then
  install -m 0755 "$bin" "$dest/$tool"
else
  # `install` does not create $dest; a missing one we may not create is sudo's.
  sudo mkdir -p "$dest"
  sudo install -m 0755 "$bin" "$dest/$tool"
fi

# The installed binary must say it is the pinned version: a verified asset
# whose URL or member points at another release passes the checksum.
reported="$("$dest/$tool" "$version_arg" 2>&1)" || reported="(exit $?) $reported"
want="${version#v}"
# The pattern lives in a variable: an inline =~ regex with groups and an
# expansion is parsed differently across bash versions; a variable is not.
want_re=${want//./\\.}
version_re='(^|[^0-9.])v?'"$want_re"'([^0-9]|$)'
if ! [[ "$reported" =~ $version_re ]]; then
  rm -f "$dest/$tool" 2>/dev/null || sudo rm -f "$dest/$tool"
  echo "::error::install_tool: $dest/$tool $version_arg does not report $version: ${reported%%$'\n'*}" >&2
  exit 3
fi

echo "install_tool: $tool $version -> $dest/$tool (${reported%%$'\n'*})"
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "version=$version" >> "$GITHUB_OUTPUT"
fi
