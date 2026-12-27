---
title: "Migration Toolkit Installation"
tags: [migration, toolkit, installation, da-guard, da-tools, phase-c, v2.8.0]
audience: [platform-engineers, sre, customer-ops]
version: v2.9.0
lang: en
---

# Migration Toolkit Installation

> **Language / 語言：** [中文](./migration-toolkit-installation.md) | **English (Current)**

For platform engineers who install the tools in their own environment or need to verify where a file came from. Every [Release](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) offers three forms. The files of v2.9.0 and earlier are under tags like `tools/v2.9.0`, so write `TAG` below that way for them:

| Your environment | Use | What it contains |
|---|---|---|
| Can reach `ghcr.io` | [Docker](#path-a-docker-pull-from-ghcrio) | Every tool |
| No Docker, only checking conf.d in CI | [Binaries](#path-b-static-binary-download) | Only `da-guard` and `da-parser` |
| No outside access at all | [Offline import](#path-c-air-gapped-tar-import) | Every tool |

⚠️ **To migrate rules, choose Docker or the offline import.** `da-tools migrate`, which does the migration, has no standalone binary. The one in the v2.9.0 image is the old version and works differently; until the next image is published, use the alternative in the [migration guide](migration-guide.en.md#bring-rules-over-as-they-are). <!-- image-caveat: v2.9.0 -->

To upgrade, repeat the same steps with the new version. Before crossing a major version, read the Breaking changes in the Release notes.

## Path A: Docker pull from ghcr.io

```bash
docker pull ghcr.io/vencil/da-tools:v0.0.0-dev

# Run a one-shot command
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev --help
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev guard --help

# Mount conf.d in to run guard
docker run --rm \
    -v "$(pwd)/conf.d:/conf.d:ro" \
    ghcr.io/vencil/da-tools:v0.0.0-dev \
    guard defaults-impact --config-dir /conf.d --required-fields cpu,memory
```

The image supports amd64 and arm64 and already contains `da-guard` and `da-parser`; there is nothing else to install and no path to set.

---

## Path B: Static binary download

| Tool | Purpose |
|---|---|
| `da-guard` | Checks conf.d: format, series limits, redundant overrides ([details](cli-reference.en.md#guard)) |
| `da-parser` | Reads rule files and checks whether they port to standard Prometheus ([details](cli-reference.en.md#parser)) |

Files are named `<tool>-<os>-<arch>.tar.gz`, or `.zip` on Windows; `os` is `linux`, `darwin` or `windows`, `arch` is `amd64` or `arm64`. `SHA256SUMS` in the same Release lists the hash of every file. The binaries need no extra libraries.

### Install (Linux/macOS)

```bash
# Download + verify hash + extract + place on PATH
TAG=v0.0.0-dev    # Filled in at release time; replace with the tag you want
OS=linux            # or darwin, windows
ARCH=amd64          # or arm64
URL=https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/${TAG}

curl -fsSLO "${URL}/da-guard-${OS}-${ARCH}.tar.gz"   # keep the original name so SHA256SUMS matches it
curl -fsSLo SHA256SUMS "${URL}/SHA256SUMS"

# Verify hash: a mismatch prints FAILED and exits non-zero — stop there, do not run the steps below
awk -v f="da-guard-${OS}-${ARCH}.tar.gz" '$2 == f' SHA256SUMS | sha256sum --check -

tar xzf da-guard-${OS}-${ARCH}.tar.gz
sudo install -m 0755 da-guard-${OS}-${ARCH} /usr/local/bin/da-guard
da-guard --version    # should print da-guard v0.0.0-dev
```

### Install (Windows)

```powershell
$TAG = "v0.0.0-dev"    # Filled in at release time; replace with the tag you want
$Url = "https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/$TAG"

$File = "da-guard-windows-amd64.zip"
Invoke-WebRequest -Uri "$Url/$File" -OutFile $File
Invoke-WebRequest -Uri "$Url/SHA256SUMS" -OutFile SHA256SUMS

# Compare the hash and stop if it differs
$Line = Select-String -Path SHA256SUMS -SimpleMatch $File | Select-Object -First 1
if (-not $Line) { throw "$File is not listed in SHA256SUMS" }
$Want = ($Line.Line -split '\s+')[0]
if ((Get-FileHash $File -Algorithm SHA256).Hash -ne $Want) { throw "hash mismatch, do not install" }

Expand-Archive -Path $File -DestinationPath .
# Move da-guard-windows-amd64.exe to a directory on PATH
```

---

## Path C: Air-gapped tar import

The exported image is amd64 only.

```bash
TAG=v0.0.0-dev    # Filled in at release time; replace with the tag you want
VER=${TAG##*v}

# 1.-2. Download the image tar and verify its signature and hash
#       (how to get the script: Signature Verification, below)
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.tar.gz" --download-dir "da-tools-v${VER}"

# 3. Move the entire da-tools-v${VER}/ into the air-gapped environment
#    (USB / internal file transfer / etc.)

# 4. Inside the air-gapped environment, load into local Docker
gunzip -c "da-tools-v${VER}/da-tools-image-v${VER}.tar.gz" | docker load
# Prints: Loaded image: ghcr.io/vencil/da-tools:v0.0.0-dev

# 5. Re-tag to your internal registry (optional)
docker tag "ghcr.io/vencil/da-tools:v${VER}" "internal-registry.corp/da-tools:v${VER}"
docker push "internal-registry.corp/da-tools:v${VER}"
```

Without Docker, take the Path B files and `SHA256SUMS` in instead; they do not include the migration tool.

---

## Verify the files

Each Release ships:

| Asset | Contents |
|---|---|
| `SHA256SUMS` | Hash of every other file on the Release: binary archives, the air-gapped image tar, SBOMs |
| `SHA256SUMS.sigstore.json` | The signature of `SHA256SUMS`, see the next section |
| `release.json` | The version, the commit, and the digest of every image and chart of this release |

In `tools/v2.9.0` and earlier, `SHA256SUMS` lists the binaries only; the image tar's hash is in `da-tools-image-v<X.Y.Z>.tar.gz.sha256`.

## Signature Verification

Every Release ships with a **cosign keyless signature** ([sigstore](https://www.sigstore.dev/)) and an **SBOM** (SPDX and CycloneDX). The signature proves a file came from our GitHub Actions release workflow on main, not just that it is unmodified.

There is one signature: it signs `SHA256SUMS`, which lists the hash of every other file on the Release. The Docker image is signed separately, in the registry.

**Requirement**: [cosign v3](https://docs.sigstore.dev/cosign/installation/) (v2.6.3 or later also works).

### Quick verification (recommended, with the supplied script)

```bash
curl -fsSLo verify_release.sh \
    https://raw.githubusercontent.com/vencil/Dynamic-Alerting-Integrations/main/scripts/tools/dx/verify_release.sh
chmod +x verify_release.sh

TAG=v0.0.0-dev; VER=${TAG##*v}

# A single binary archive
./verify_release.sh --tag "$TAG" --artefact da-parser-linux-amd64.tar.gz

# The air-gapped image tar
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.tar.gz"

# The SBOM (CycloneDX format)
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.cyclonedx.json"
```

The script downloads the file, verifies the signature of `SHA256SUMS` (the signer must be our release.yaml running on main), compares the file's hash, then checks that the signed `release.json` names this tag. That last step matters: every release is signed by the same identity, so without it an older release's files would pass too. In `tools/v2.9.0` and earlier each file has its own `.sig` + `.cert`; the same command verifies those too.

### Manual verification (suits CI, does not depend on the supplied script)

**Downloaded files**:

```bash
TAG=v<X.Y.Z>
ARTEFACT=da-parser-linux-amd64.tar.gz
URL=https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/$TAG

for f in "$ARTEFACT" release.json SHA256SUMS SHA256SUMS.sigstore.json; do curl -fsSLO "$URL/$f"; done

# The signer is our release workflow; any mismatch = not signed by us. The
# file and release.json are compared only once the signature holds, and
# release.json must then name this tag (the signer's identity holds no
# version). A failed step, or a file missing from the list, exits non-zero.
cosign verify-blob \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --bundle SHA256SUMS.sigstore.json \
    SHA256SUMS && \
awk -v f="$ARTEFACT" '$2 == f || $2 == "release.json"' SHA256SUMS > want.txt && \
[ "$(wc -l < want.txt)" -eq 2 ] && sha256sum --check want.txt && \
grep -qF "\"version\": \"${TAG#v}\"" release.json
```

`tools/v2.9.0` and earlier have no `SHA256SUMS.sigstore.json`; download the file's own `.sig` and `.cert` instead:

```bash
cosign verify-blob \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/tags/$TAG" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --signature "${ARTEFACT}.sig" --certificate "${ARTEFACT}.cert" \
    "$ARTEFACT"
```

**Docker image**:

```bash
IMG=ghcr.io/vencil/da-tools@sha256:<digest>   # the digest from a verified release.json

cosign verify \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    "$IMG"
```

### SBOM (Software Bill of Materials)

Each Release includes a Docker-image SBOM in two formats:

| Asset | Format | Used by |
|---|---|---|
| `da-tools-image-v<X.Y.Z>.spdx.json` | SPDX (Linux Foundation) | Most enterprise vulnerability scanners, FedRAMP / NIST workflows |
| `da-tools-image-v<X.Y.Z>.cyclonedx.json` | CycloneDX (OWASP) | Open-source supply chain tools (Dependency-Track, OWASP Defect Dojo, etc.) |

Both SBOMs are listed in the signed `SHA256SUMS`; verify them the same way.

### Air-gapped verification

The signature file `SHA256SUMS.sigstore.json` carries the certificate and the transparency-log proof, so offline verification only needs sigstore's trust root as well. Create it on a machine with internet access and take it in with the files:

```bash
# On a machine with internet access (this step needs cosign v3)
cosign trusted-root create --with-default-services --out trusted_root.json

# In the air-gapped environment (TAG is the Release's tag, ARTEFACT the file to check; bring release.json along)
cosign verify-blob --trusted-root trusted_root.json \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --bundle SHA256SUMS.sigstore.json \
    SHA256SUMS && \
awk -v f="$ARTEFACT" '$2 == f || $2 == "release.json"' SHA256SUMS > want.txt && \
[ "$(wc -l < want.txt)" -eq 2 ] && sha256sum --check want.txt && \
grep -qF "\"version\": \"${TAG#v}\"" release.json
```

The trust root changes when sigstore rotates its keys: create a new one each time you import a new Release.

`tools/v2.9.0` and earlier have no such signature file. Their per-file `.sig` and `.cert` carry no transparency-log proof, so verifying them needs internet access and the offline steps above do not apply: verify on the connected machine before moving the files in.

If your security team requires another kind of signature, such as GPG or Authenticode, [open an issue](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/new?template=signing-request.md).
