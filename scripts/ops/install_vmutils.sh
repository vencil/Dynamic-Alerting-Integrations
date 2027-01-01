#!/usr/bin/env bash
# install_vmutils.sh — install binaries from the pinned VictoriaMetrics vmutils tarball.
#
# Usage:  install_vmutils.sh <binary>...     e.g. install_vmutils.sh vmalert vmalert-tool
#
# Each <binary> is the tarball's <binary>-prod, installed as
# /usr/local/bin/<binary>. The version and SHA-256 are
# toolchain/victoriametrics.env's; one release holds several artifacts, so
# install_tool.sh (one tool per pin file) does not fit.
#
# The tarball is kept in ~/.cache/vibe-dl-vmutils, which the workflows cache
# under a key derived from the pin file. A fresh download is verified before it
# is moved there and the directory is created only then, so the cache post-save
# of a failed run saves nothing; cached bytes are verified on every run too.
#
# Exit codes: 0 installed · 2 usage · other: download, checksum or install failed.
set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: install_vmutils.sh <binary>..." >&2
  exit 2
fi
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
. toolchain/victoriametrics.env

dl="$HOME/.cache/vibe-dl-vmutils"
tgz="$dl/vmutils-v${VICTORIAMETRICS_VERSION}.tgz"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

if [ ! -f "$tgz" ]; then
  curl -fsSL --retry 3 --retry-connrefused --retry-delay 5 -o "$work/part.tgz" \
    "https://github.com/VictoriaMetrics/VictoriaMetrics/releases/download/v${VICTORIAMETRICS_VERSION}/vmutils-linux-amd64-v${VICTORIAMETRICS_VERSION}.tar.gz"
  bash scripts/ops/_verify_download.sh "$work/part.tgz" "$VICTORIAMETRICS_VMUTILS_SHA256"
  mkdir -p "$dl"
  mv "$work/part.tgz" "$tgz"
else
  bash scripts/ops/_verify_download.sh "$tgz" "$VICTORIAMETRICS_VMUTILS_SHA256"
fi

for name in "$@"; do
  tar -xzf "$tgz" -C "$work" "$name-prod"
  sudo install -m 0755 "$work/$name-prod" "/usr/local/bin/$name"
  "$name" --version
done
