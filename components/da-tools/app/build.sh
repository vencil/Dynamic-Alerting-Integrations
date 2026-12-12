#!/usr/bin/env bash
# ── da-tools Container Build Script ─────────────────────────────────
#
# Assembles the Docker build context by copying tool scripts from
# scripts/tools/ into a temporary directory, then builds the image.
#
# Usage:
#   ./build.sh              # Build with default tag (da-tools:dev)
#   ./build.sh v0.1.0       # Build with specific version tag
#
# The build context layout:
#   app/
#   ├── Dockerfile
#   ├── entrypoint.py
#   ├── VERSION
#   ├── da-guard.amd64 … (the Go binaries of go-binaries.txt, per arch)
#   └── tools/              ← every shipped file, flat (see below)
#
# ⛔ Which files ship is COMPUTED, not listed here:
# scripts/tools/lint/_shipped_set.py starts from the script of every row of
# entrypoint.py's COMMANDS table (plus its NON_COMMAND_ENTRIES), follows their
# imports through scripts/tools, and adds what a module declares in a
# module-level `SHIPS_WITH = (...)` (a data file it opens from its own
# directory, a module it loads by path). A new tool ships by having a
# COMMANDS row; a new data file by its reader's SHIPS_WITH.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
TOOLS_SRC="$PROJECT_ROOT/scripts/tools"

ASSEMBLE_ONLY=false
TAG="dev"
for arg in "$@"; do
    case "$arg" in
        --assemble-only) ASSEMBLE_ONLY=true ;;
        *) TAG="$arg" ;;
    esac
done
IMAGE_NAME="da-tools:$TAG"

# ── Assemble build context ──────────────────────────────────────────
echo "▸ Assembling build context..."
rm -rf "$SCRIPT_DIR/tools"
mkdir -p "$SCRIPT_DIR/tools"

# The file list is computed (see the header); a failure to compute it stops
# the build rather than shipping a partial set.
SHIPPED="$(python3 "$TOOLS_SRC/lint/_shipped_set.py")" || {
    echo "✗ could not compute the shipped file set (scripts/tools/lint/_shipped_set.py)" >&2
    exit 1
}
n_tools=0
n_data=0
while IFS= read -r f; do
    [ -n "$f" ] || continue
    cp "$PROJECT_ROOT/$f" "$SCRIPT_DIR/tools/"
    case "$f" in
        scripts/tools/*) n_tools=$((n_tools + 1)) ;;
        *) n_data=$((n_data + 1)) ;;
    esac
done <<< "$SHIPPED"

echo "  Copied ${n_tools} files from scripts/tools/"
echo "  Copied ${n_data} data file(s) from the repo tree"

# ── Parent-dir sys.path inserts are shipped as-is (#2313) ────────────
# Tools insert both their own dir and their parent dir on sys.path; the
# parent entry is what the repo's subdir layout needs. Copies are NOT
# rewritten here: in the flat image the parent entry points at /opt
# (only venv/ and da-tools/ live there), which is harmless, and the real
# risk — a module shadowed from that directory — is guarded behaviourally
# by tests/ops/test_image_flat_layout.py. A build-time source edit only
# made the shipped code differ from the code the tests exercised.

# ── Build bundled Go binaries (v2.8.0 C-8/C-11) ──────────────────────
# da-tools' `guard` / `parser` subcommands shell out to the
# da-guard / da-parser Go binaries (see the *_dispatch.py
# shims). Bundling them into the image keeps the container air-gapped
# friendly (no $PATH lookup outside the container, no extra install).
#
# #463 multi-arch: build BOTH linux/amd64 and linux/arm64 (per-arch
# suffix), so the Dockerfile can `COPY da-guard.${TARGETARCH}` and the
# image works natively on Apple Silicon. CGO_ENABLED=0 (set by
# scripts/ops/go_build.sh) cross-compiles on the amd64 builder with no libc /
# QEMU dependency.
#
# Local devs without Go on PATH get a clear "Go not found" error
# (rather than a cryptic Dockerfile COPY failure later). Production
# CI has Go via actions/setup-go in release.yaml.
# ⛔ Which binaries: go-binaries.txt beside this script, the one list (read
# through scripts/ops/da_tools_go_binaries.sh). da-crdecode reads Kubernetes
# manifests the way kubectl does and da-read a config with its consumer's own
# loader (#3206, ADR-036 §12; da-read is its own Go module, components/da-read,
# so Alertmanager's and Prometheus' dependencies stay out of the exporter's).
GO_ROWS="$(sh "$PROJECT_ROOT/scripts/ops/da_tools_go_binaries.sh" --rows)" || exit 1
if ! command -v go >/dev/null 2>&1; then
    echo "  ✗ go not on PATH; install Go 1.26+ to bundle the binaries, or use prebuilt binaries from a tools/v* release" >&2
    exit 1
fi
DA_TOOLS_VERSION=$(cat "$SCRIPT_DIR/VERSION" | tr -d '[:space:]')
# The build flags (CGO_ENABLED=0, -trimpath, -ldflags "-s -w") are written in
# ONE place, scripts/ops/go_build.sh, which says why each one is there (#3425).
GO_BUILD="$PROJECT_ROOT/scripts/ops/go_build.sh"
while read -r name module package stamp _released; do
    if [ ! -d "$PROJECT_ROOT/$module" ]; then
        echo "  ✗ ${name} source not found at $PROJECT_ROOT/$module" >&2
        exit 1
    fi
    echo "▸ Cross-compiling ${name} for amd64 + arm64..."
    for arch in amd64 arm64; do
        if [ "$stamp" = yes ]; then
            sh "$GO_BUILD" -X "main.Version=v${DA_TOOLS_VERSION}" --goos linux --goarch "$arch" \
                "$PROJECT_ROOT/$module" "$package" "$SCRIPT_DIR/${name}.${arch}" </dev/null
        else
            sh "$GO_BUILD" --goos linux --goarch "$arch" \
                "$PROJECT_ROOT/$module" "$package" "$SCRIPT_DIR/${name}.${arch}" </dev/null
        fi
    done
    echo "  Built ${name}.{amd64,arm64}"
done <<< "$GO_ROWS"

# ── Assemble-only mode (for CI — Buildx handles the docker build) ──
if [ "$ASSEMBLE_ONLY" = true ]; then
    echo "✓ Build context assembled (--assemble-only). tools/ kept for Buildx."
    exit 0
fi

# ── Build ───────────────────────────────────────────────────────────
echo "▸ Building $IMAGE_NAME..."
docker build -t "$IMAGE_NAME" "$SCRIPT_DIR"

# ── Cleanup temporary copies ────────────────────────────────────────
rm -rf "$SCRIPT_DIR/tools"
while read -r name _rest; do
    rm -f "$SCRIPT_DIR/${name}".*
done <<< "$GO_ROWS"

echo "✓ Built: $IMAGE_NAME"
echo ""
echo "Quick test:"
echo "  docker run --rm $IMAGE_NAME --version"
echo "  docker run --rm -e PROMETHEUS_URL=http://host.docker.internal:9090 $IMAGE_NAME check-alert MariaDBHighConnections db-a"
