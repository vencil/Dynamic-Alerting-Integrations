#!/usr/bin/env bash
# Dev-container install of pinned tool binaries — the SAME pin and the same
# installer CI uses: scripts/ops/install_tool.sh reads toolchain/<tool>.env,
# verifies the asset's sha256 and that the installed binary reports the pinned
# version (docs/internal/toolchain-versions.md).
#
#   bash .devcontainer/install-tools.sh <tool>...
#
# Why each tool is here is written in its pin file. Each one replaced a local
# copy that drifted from CI: a 2.x promtool when CI ran 3.x (#1134), no vector
# so every VRL test skipped locally (#1293), no trivy so `make
# trivy-scan-all` scanned with whatever the host had (#1337).
#
# Every pinned asset is linux-amd64. On another host (an arm64 Mac) nothing is
# installed, with a warning, and container creation goes on: an unverified
# binary is worse than none, and the tests that need one skip by name. Any
# other failure — a download, a checksum or version mismatch — fails, because
# postCreateCommand is an `&&` chain and a missing tool must not be silent.
set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: install-tools.sh <tool>..." >&2
  exit 2
fi
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "$(uname -s)-$(uname -m)" != Linux-x86_64 ]; then
  echo "WARN: only linux-amd64 assets are pinned ($(uname -s)-$(uname -m) host): $* NOT installed." >&2
  exit 0
fi
for tool in "$@"; do
  bash "$root/scripts/ops/install_tool.sh" "$tool"
done
