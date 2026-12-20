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
#
# The asset is kept in $VIBE_DL_DIR (default ~/.cache/vibe-dl-<tool>, the path
# .github/actions/install-tool caches) under a versioned name and downloaded
# only when absent. A fresh download is verified before it is moved there, and
# the directory is created only then, so a cache post-save after a failed
# download or a checksum mismatch saves nothing. Cached bytes are verified on
# every run too (scripts/ops/_verify_download.sh deletes a mismatching file).
#
# The binary is installed as <install dir>/<tool> (default /usr/local/bin,
# through sudo when that is not writable).
#
# Exit codes: 0 installed · 1 download, unpack or install failed ·
#             2 usage, or the pin file is missing or incomplete ·
#             3 the bytes are not P_SHA256 — a stale or wrong pin, never an
#               outage, so .github/actions/install-tool fails on it even with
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
url_var="${prefix}_URL"; member_var="${prefix}_MEMBER"
version="${!version_var:-}"; sha="${!sha_var:-}"; url="${!url_var:-}"
member="${!member_var:-}"
for pair in "$version_var=$version" "$sha_var=$sha" "$url_var=$url"; do
  if [ -z "${pair#*=}" ]; then
    echo "::error::install_tool: toolchain/$tool.env does not set ${pair%%=*}" >&2
    exit 2
  fi
done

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

echo "install_tool: $tool $version -> $dest/$tool"
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "version=$version" >> "$GITHUB_OUTPUT"
fi
