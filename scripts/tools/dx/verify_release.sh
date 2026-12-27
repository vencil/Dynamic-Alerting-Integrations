#!/usr/bin/env bash
# verify_release.sh — verify a GitHub Release artefact end-to-end.
#
# A release signs one file, SHA256SUMS, which lists every other asset:
#
#   1. cosign keyless: SHA256SUMS.sigstore.json is a signature of SHA256SUMS
#      made by our release.yaml workflow, running on main.
#   2. SHA-256: the artefact's hash is the one SHA256SUMS lists for it.
#   3. The version: that signature does not name one (every release is signed
#      on main), so release.json, listed in the same SHA256SUMS, must name the
#      requested tag. Without this an older release's files would pass as this one.
#
# tools/v2.9.0 and earlier have no SHA256SUMS.sigstore.json: each artefact
# has its own .sig + .cert there, signed at the release's own tag, and this
# script verifies those instead.
#
# This script is the friendly wrapper around the raw cosign incantation
# that customers find in `migration-toolkit-installation.md §Signature
# Verification`. The raw command is documented for customers who want
# to pin verification into their own CI (don't depend on our shell
# script). This script exists for the "I just want to confirm one
# binary works" interactive path.
#
# Usage:
#   verify_release.sh --tag v2027.1.0 --artefact da-parser-linux-amd64.tar.gz
#   verify_release.sh --tag v2027.1.0 --artefact da-parser-linux-amd64.tar.gz --download-dir ./tmp
#   verify_release.sh --help
#
# Exit codes:
#   0  signature + hash both verified
#   1  verification failed (signature mismatch, hash mismatch,
#      certificate-identity wrong, etc.)
#   2  caller error (missing tools, bad flags, network failure on
#      download, artefact not in release)
#
# Dependencies:
#   - cosign v3, or v2.6.3+ (https://docs.sigstore.dev/cosign/installation/)
#   - sha256sum (or shasum -a 256 on macOS)
#   - curl (for download mode) — optional if files are local

set -euo pipefail

# ─── repo + identity defaults ──────────────────────────────────────
# These are pinned to OUR release.yaml workflow path. A customer
# running this script verifies that the artefact came from THIS repo,
# in the specified release. If you fork, override with the env vars below.
REPO_OWNER="${REPO_OWNER:-vencil}"
REPO_NAME="${REPO_NAME:-Dynamic-Alerting-Integrations}"
WORKFLOW_PATH="${WORKFLOW_PATH:-.github/workflows/release.yaml}"
OIDC_ISSUER="${OIDC_ISSUER:-https://token.actions.githubusercontent.com}"

# ─── arg parsing ────────────────────────────────────────────────────
print_usage() {
    cat <<EOF
verify_release.sh — verify a release artefact (sha256 + cosign).

Usage:
    $0 --tag <tag> --artefact <filename> [--download-dir <dir>] [--quiet]
    $0 --help

Required:
    --tag <tag>          Release tag, e.g. "v2027.1.0".
    --artefact <name>    Artefact filename, e.g. "da-parser-linux-amd64.tar.gz".

Optional:
    --download-dir <d>   Directory to download into (default: ./.verify-release/<tag>).
                         Files already there are reused (no re-download), so
                         give each tag its own directory.
    --quiet              Suppress informational output (only errors).
    --help               Show this message.

Environment overrides (for forks):
    REPO_OWNER       (default: vencil)
    REPO_NAME        (default: Dynamic-Alerting-Integrations)
    WORKFLOW_PATH    (default: .github/workflows/release.yaml)
    OIDC_ISSUER      (default: https://token.actions.githubusercontent.com)

Exit codes:
    0  verified (signature + hash)
    1  verification failed
    2  caller error (missing tool, bad flag, download failed)

Examples:
    # Verify a Linux binary archive
    $0 --tag v2027.1.0 --artefact da-parser-linux-amd64.tar.gz

    # Verify the air-gapped Docker image tar
    $0 --tag v2027.1.0 --artefact da-tools-image-v2027.1.0.tar.gz

    # Verify the SBOM (CycloneDX format)
    $0 --tag v2027.1.0 --artefact da-tools-image-v2027.1.0.cyclonedx.json
EOF
}

TAG=""
ARTEFACT=""
DOWNLOAD_DIR=""
QUIET=0

while [ $# -gt 0 ]; do
    case "$1" in
        --tag)
            [ $# -ge 2 ] || { echo "Error: --tag needs a value" >&2; exit 2; }
            TAG="$2"; shift 2 ;;
        --artefact)
            [ $# -ge 2 ] || { echo "Error: --artefact needs a value" >&2; exit 2; }
            ARTEFACT="$2"; shift 2 ;;
        --download-dir)
            [ $# -ge 2 ] || { echo "Error: --download-dir needs a value" >&2; exit 2; }
            DOWNLOAD_DIR="$2"; shift 2 ;;
        --quiet) QUIET=1; shift ;;
        --help|-h) print_usage; exit 0 ;;
        *) echo "Error: unknown flag '$1'" >&2; print_usage >&2; exit 2 ;;
    esac
done

if [ -z "$TAG" ] || [ -z "$ARTEFACT" ]; then
    echo "Error: --tag and --artefact are both required." >&2
    print_usage >&2
    exit 2
fi

# Every release has a SHA256SUMS: one directory per tag keeps them apart.
[ -n "$DOWNLOAD_DIR" ] || DOWNLOAD_DIR="./.verify-release/$TAG"

# ─── helpers ────────────────────────────────────────────────────────
say() { [ "$QUIET" = 1 ] || echo "$@"; }
die() { echo "Error: $*" >&2; exit "${2:-1}"; }

require_tool() {
    if ! command -v "$1" >/dev/null 2>&1; then
        die "missing required tool '$1' — install per ${2:-its docs} and retry" 2
    fi
}

# Resolve a sha256 helper that works on Linux (sha256sum) AND macOS
# (shasum -a 256). Customers run this on whatever they have.
sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print $1}'
    else
        die "neither sha256sum nor shasum available; install one and retry" 2
    fi
}

require_tool cosign "https://docs.sigstore.dev/cosign/installation/"

# ─── download (if needed) ───────────────────────────────────────────
mkdir -p "$DOWNLOAD_DIR"

# Customer downloads from the public GitHub Release URL pattern.
# Forks that override REPO_* still get a sensible URL.
RELEASE_URL="https://github.com/${REPO_OWNER}/${REPO_NAME}/releases/download/${TAG}"

download_if_missing() {
    local fname="$1"
    local target="$DOWNLOAD_DIR/$fname"
    if [ -f "$target" ]; then
        say "  ↺ reusing existing $fname"
        return 0
    fi
    say "  ↓ downloading $fname"
    if ! curl -fsSLo "$target" "$RELEASE_URL/$fname"; then
        die "could not download $RELEASE_URL/$fname (network? wrong tag? asset missing?)" 2
    fi
}

say "▸ Verify $ARTEFACT @ $TAG"
say "  REPO=${REPO_OWNER}/${REPO_NAME}  WORKFLOW=$WORKFLOW_PATH"
say ""

require_tool curl "https://curl.se"
download_if_missing "$ARTEFACT"

ARTEFACT_PATH="$DOWNLOAD_DIR/$ARTEFACT"
SUMS_PATH="$DOWNLOAD_DIR/SHA256SUMS"
BUNDLE_PATH="$DOWNLOAD_DIR/SHA256SUMS.sigstore.json"

# The certificate-identity is pinned to OUR workflow path and to the ref the
# release ran on: main for a date-versioned release (vYYYY.M.N), the release's
# own tag for the older tools/vX.Y.Z ones.
if [[ "$TAG" =~ ^v20[0-9]{2}\.[0-9]+\.[0-9]+$ ]]; then
    DATED=1
    SIGNED_REF="refs/heads/main"
else
    DATED=0
    SIGNED_REF="refs/tags/${TAG}"
fi
EXPECTED_IDENTITY="https://github.com/${REPO_OWNER}/${REPO_NAME}/${WORKFLOW_PATH}@${SIGNED_REF}"

say_identity() {
    say "  expected certificate-identity:"
    say "    $EXPECTED_IDENTITY"
    say "  expected oidc-issuer:"
    say "    $OIDC_ISSUER"
    say ""
}

say_verified() {
    say ""
    say "✓ Verified: $ARTEFACT"
    say "  - sha256: $1"
    say "  - cosign: signed by ${REPO_OWNER}/${REPO_NAME} release workflow at $TAG"
    say ""
    say "Safe to install. See docs/migration-toolkit-installation.md for next steps."
}

# The hashes SHA256SUMS gives for exactly this file name ($1). tools/v2.9.0 lists
# every archive twice, and a raw binary's name is a prefix of its archive's.
listed_hash() {
    awk -v name="$1" '{sub(/\r$/, "")} $2 == name || $2 == "*" name {print $1}' "$SUMS_PATH" | sort -u
}

# ─── one signed SHA256SUMS ──────────────────────────────────────────
# A release without the bundle falls through to the older scheme below, which
# demands the artefact's own signature: removing the bundle skips nothing.
# A date-versioned release always has it.
if [ "$DATED" = 1 ]; then
    download_if_missing "SHA256SUMS.sigstore.json"
elif [ ! -f "$BUNDLE_PATH" ] && [ ! -f "${ARTEFACT_PATH}.sig" ]; then
    curl -fsSLo "$BUNDLE_PATH" "$RELEASE_URL/SHA256SUMS.sigstore.json" 2>/dev/null || rm -f "$BUNDLE_PATH"
fi
if [ -f "$BUNDLE_PATH" ]; then
    download_if_missing "SHA256SUMS"
    say "▸ Step 1/2: cosign verify-blob SHA256SUMS (keyless, sigstore)"
    say_identity
    if ! cosign verify-blob \
        --certificate-identity "$EXPECTED_IDENTITY" \
        --certificate-oidc-issuer "$OIDC_ISSUER" \
        --bundle "$BUNDLE_PATH" \
        "$SUMS_PATH"; then
        die "cosign verification of SHA256SUMS failed (see above; cosign v3 or v2.6.3+ is required)"
    fi
    if [ "$DATED" = 1 ]; then
        download_if_missing "release.json"
        EXPECT=$(listed_hash release.json)
        [ -n "$EXPECT" ] || die "SHA256SUMS does not list release.json"
        GOT=$(sha256_of "$DOWNLOAD_DIR/release.json")
        [ "$EXPECT" = "$GOT" ] || die "release.json sha256 mismatch — expected $EXPECT, got $GOT"
        IS=$(sed -n 's/^  "version": "\([^"]*\)",\{0,1\}$/\1/p' "$DOWNLOAD_DIR/release.json")
        [ "v$IS" = "$TAG" ] || die "these files are release v${IS:-<unknown>}, not $TAG"
    fi
    if [ "$ARTEFACT" = "SHA256SUMS" ]; then
        say_verified "this is the signed list itself"
        exit 0
    fi
    say "▸ Step 2/2: SHA-256 vs SHA256SUMS"
    EXPECT=$(listed_hash "$ARTEFACT")
    [ -n "$EXPECT" ] || die "SHA256SUMS does not list $ARTEFACT"
    GOT=$(sha256_of "$ARTEFACT_PATH")
    [ "$EXPECT" = "$GOT" ] || die "sha256 mismatch — expected $EXPECT, got $GOT"
    say_verified "matched"
    exit 0
fi

# ─── tools/v2.9.0 and earlier: a .sig + .cert per artefact ──────────
download_if_missing "${ARTEFACT}.sig"
download_if_missing "${ARTEFACT}.cert"

# SHA256SUMS only exists for binary archives, not for the Docker tar
# or SBOM files (those have individual .sha256 / inline-encoded hashes).
# Only download + check it when verifying an archive that's listed inside.
if curl -fsSI "$RELEASE_URL/SHA256SUMS" >/dev/null 2>&1; then
    download_if_missing "SHA256SUMS"
fi

# ─── sha256 verification ────────────────────────────────────────────
EXPECT=""
SHA_RESULT="matched"
if [ -f "$SUMS_PATH" ]; then
    EXPECT=$(listed_hash "$ARTEFACT")
fi

if [ -n "$EXPECT" ]; then
    say "▸ Step 1/2: SHA-256 vs SHA256SUMS"
    GOT=$(sha256_of "$ARTEFACT_PATH")
    if [ "$EXPECT" != "$GOT" ]; then
        die "sha256 mismatch — expected $EXPECT, got $GOT"
    fi
    say "  ✓ sha256 matches: $GOT"
elif [ -f "${ARTEFACT_PATH}.sha256" ]; then
    say "▸ Step 1/2: SHA-256 vs sidecar .sha256 file"
    EXPECT=$(awk '{print $1}' "${ARTEFACT_PATH}.sha256")
    GOT=$(sha256_of "$ARTEFACT_PATH")
    if [ "$EXPECT" != "$GOT" ]; then
        die "sha256 mismatch — expected $EXPECT, got $GOT"
    fi
    say "  ✓ sha256 matches: $GOT"
else
    SHA_RESULT="not checked (no listed hash)"
    say "▸ Step 1/2: no SHA256SUMS index found for $ARTEFACT — skipping hash check"
    say "  (cosign signature alone is still cryptographically sufficient)"
fi
say ""

# ─── cosign signature verification ──────────────────────────────────
say "▸ Step 2/2: cosign verify-blob (keyless, sigstore)"
say_identity

if ! cosign verify-blob \
    --certificate-identity "$EXPECTED_IDENTITY" \
    --certificate-oidc-issuer "$OIDC_ISSUER" \
    --signature "${ARTEFACT_PATH}.sig" \
    --certificate "${ARTEFACT_PATH}.cert" \
    "$ARTEFACT_PATH"; then
    die "cosign verification failed — signature/cert/identity mismatch (see above)"
fi

say_verified "$SHA_RESULT"
