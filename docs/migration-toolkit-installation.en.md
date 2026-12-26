---
title: "Migration Toolkit Installation Guide (da-tools / da-guard)"
tags: [migration, toolkit, installation, da-guard, da-tools, phase-c, v2.8.0]
audience: [platform-engineers, sre, customer-ops]
version: v2.9.0
lang: en
---

# Migration Toolkit Installation Guide (da-tools / da-guard)

> **Language / 語言：** **English (Current)** | [中文](./migration-toolkit-installation.md)

> **Applies to**: `tools/v2.9.0` and later (every Release after Migration Toolkit packaging lands).  
> Older releases (≤ `tools/v2.7.0`) only ship the Docker image delivery path.

## Why a Migration Toolkit

Importing a customer's existing Prometheus alerting rule corpus (PromRule CRDs / Alertmanager YAML) into the Dynamic Alerting Platform's conf.d/ (defaults inherited level by level, tenant files holding only differences, [ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md)) requires a chain of tools:

```
PromRule corpus → da-parser (triage) → da-tools migrate (per tenant) → da-guard validation → conf.d/
```

The migration step is [`migrate`](cli-reference.en.md#migrate): rules are kept verbatim with tenant isolation injected, and the rule file it writes is loaded by the Prometheus that scrapes the raw metrics (or the federation edge); on the conf.d side only the cutover (`_routing_migrated`) lives.

The Migration Toolkit packages this pipeline into a customer-runnable bundle that works offline, in air-gapped environments, and with verifiable binary integrity.

**Currently included**:

| Tool | Interface | Purpose |
|---|---|---|
| `da-tools` | Python CLI | 41+ existing ops / config-gen / policy-eval subcommands; new `guard` + `parser` subcommands wrapping da-guard / da-parser |
| `da-guard` | Go binary | Dangling Defaults Guard CLI (schema / cardinality / redundant-override checks; routing and domain policy are left to `da-tools generate-routes --config-dir <conf.d> --validate --strict` since [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904), exit 4 when the tree holds them) |
| `da-parser` | Go binary | PromRule parser CLI (import / allowlist subcommands; strict-PromQL compatibility check + dialect / VM-only function classification; anti-vendor-lock-in) |

## Three delivery paths

Pick one based on your environment:

| Path | Best for | Setup cost | Upgrade cost |
|---|---|---|---|
| **A. Docker pull from ghcr.io** | Customers with outbound registry access (most common) | Low | Low (`docker pull :v<new>`) |
| **B. Static binary download** | No-Docker environments; just need `da-guard` for pre-commit / GitHub Actions | Medium | Medium (re-download + replace) |
| **C. Air-gapped tar import** | Fully isolated environments (finance / government / defence) | High | High (re-import every upgrade) |

Every GitHub Release (`tools/v*` tag) ships assets for all three paths; pick whichever works.

---

## Path A: Docker pull from ghcr.io

```bash
# Pull latest stable (version is synced by bump_docs.py at release time)
docker pull ghcr.io/vencil/da-tools:v2.9.0

# Run a one-shot command
docker run --rm ghcr.io/vencil/da-tools:v2.9.0 --help
docker run --rm ghcr.io/vencil/da-tools:v2.9.0 guard --help

# Mount conf.d in to run guard
docker run --rm \
    -v "$(pwd)/conf.d:/conf.d:ro" \
    ghcr.io/vencil/da-tools:v2.9.0 \
    guard defaults-impact --config-dir /conf.d --required-fields cpu,memory
```

**Contents**: Python `da-tools` CLI + bundled `da-guard` / `da-parser` Linux/amd64 binaries at `/usr/local/bin/`. The `da-tools guard` / `da-tools parser` subcommands auto-locate their respective binaries inside the image — no need to set `$DA_GUARD_BINARY` / `$DA_PARSER_BINARY`.

**Trivy CVE scan** runs automatically at release time (`CRITICAL` / `HIGH` severities fail-fast). The image SBOM + **cosign keyless signatures** ship with every artefact from `tools/v2.9.0` onward (see [§Signature Verification](#signature-verification) below to verify).

---

## Path B: Static binary download

Each Release ships two sets of 6 cross-compiled binaries (12 archives total; `da-batchpr` was retired in [#4228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4228) and later releases no longer carry it):

**`da-guard`** (Dangling Defaults Guard):

| OS | ARCH | Filename |
|---|---|---|
| Linux | amd64 | `da-guard-linux-amd64.tar.gz` |
| Linux | arm64 | `da-guard-linux-arm64.tar.gz` |
| macOS | amd64 | `da-guard-darwin-amd64.tar.gz` |
| macOS | arm64 (Apple Silicon) | `da-guard-darwin-arm64.tar.gz` |
| Windows | amd64 | `da-guard-windows-amd64.zip` |
| Windows | arm64 | `da-guard-windows-arm64.zip` |

**`da-parser`** (PromRule parser, v2.8.0+):

| OS | ARCH | Filename |
|---|---|---|
| Linux | amd64 | `da-parser-linux-amd64.tar.gz` |
| Linux | arm64 | `da-parser-linux-arm64.tar.gz` |
| macOS | amd64 | `da-parser-darwin-amd64.tar.gz` |
| macOS | arm64 (Apple Silicon) | `da-parser-darwin-arm64.tar.gz` |
| Windows | amd64 | `da-parser-windows-amd64.zip` |
| Windows | arm64 | `da-parser-windows-arm64.zip` |

Each archive contains **one** binary (or `<name>.exe`), plus a single `SHA256SUMS` file listing the hash of every other file on the Release. Customers download only what they need (just `da-guard` for conf.d/ validation; add `da-parser` for PromRule import + portability checks).

### Install (Linux/macOS)

```bash
# Download + verify hash + extract + place on PATH
TAG=tools/v2.9.0    # Synced by bump_docs.py at release time; replace with the tag you want
OS=linux            # or darwin, windows
ARCH=amd64          # or arm64
URL=https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/${TAG}

curl -fsSLO "${URL}/da-guard-${OS}-${ARCH}.tar.gz"   # keep the original name so SHA256SUMS matches it
curl -fsSLo SHA256SUMS "${URL}/SHA256SUMS"

# Verify hash: a mismatch prints FAILED and exits non-zero — stop there, do not run the steps below
awk -v f="da-guard-${OS}-${ARCH}.tar.gz" '$2 == f' SHA256SUMS | sha256sum --check -

tar xzf da-guard-${OS}-${ARCH}.tar.gz
sudo install -m 0755 da-guard-${OS}-${ARCH} /usr/local/bin/da-guard
da-guard --version    # should print da-guard v2.9.0
```

### Install (Windows)

```powershell
$TAG = "tools/v2.9.0"    # Synced by bump_docs.py at release time; replace with the tag you want
$Url = "https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/$TAG"

Invoke-WebRequest -Uri "$Url/da-guard-windows-amd64.zip" -OutFile da-guard.zip
Invoke-WebRequest -Uri "$Url/SHA256SUMS" -OutFile SHA256SUMS

# Verify hash
Get-FileHash da-guard.zip -Algorithm SHA256
# Compare against the matching line in SHA256SUMS

Expand-Archive -Path da-guard.zip -DestinationPath .
# Move to a directory on PATH (e.g. C:\Tools\)
```

### Run da-guard against conf.d/

```bash
da-guard --config-dir conf.d/ \
    --required-fields cpu,memory \
    --format md
```

Exit codes: `0` clean / `1` error-tier finding (block CI) / `2` caller error / `3` config files the exporter cannot decode or read / `4` undetermined (the tree holds routing or domain policy, which da-guard does not judge; run `da-tools generate-routes --config-dir <conf.d> --validate --strict`); precedence and the full definition are in [cli-reference §guard](cli-reference.en.md#guard). The full flag reference lives in `components/threshold-exporter/README.md` § da-guard CLI (outside the MkDocs site — open from GitHub).

---

## Path C: Air-gapped tar import

For environments that cannot pull from `ghcr.io` at all (isolated internal registry / no-internet builds).

### One-time import flow

```bash
TAG=tools/v2.9.0    # Synced by bump_docs.py at release time; replace with the tag you want
VER=${TAG#tools/v}

# 1.-2. Download the image tar and verify its signature and hash
#       (how to get the script: Signature Verification, below)
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.tar.gz" --download-dir "da-tools-v${VER}"

# 3. Move the entire da-tools-v${VER}/ into the air-gapped environment
#    (USB / internal file transfer / etc.)

# 4. Inside the air-gapped environment, load into local Docker
gunzip -c "da-tools-v${VER}/da-tools-image-v${VER}.tar.gz" | docker load
# Prints: Loaded image: ghcr.io/vencil/da-tools:v2.9.0

# 5. Re-tag to your internal registry (optional)
docker tag ghcr.io/vencil/da-tools:v2.9.0 internal-registry.corp/da-tools:v2.9.0
docker push internal-registry.corp/da-tools:v2.9.0
```

After that, internal CI / pre-commit hooks use `internal-registry.corp/da-tools:v2.9.0` directly. The `da-guard` binary is bundled at `/usr/local/bin/da-guard` inside the image — no separate transfer needed.

### Pure binary also works in air-gapped

If the customer doesn't use Docker, walk Path B: download the 12 binary archives (da-guard / da-parser × 6 OS/ARCH each) + `SHA256SUMS`, take them in via USB, extract. Each binary is statically linked; no runtime deps.

---

## Hash verification across all paths

Each Release ships:

| Asset | Contents |
|---|---|
| `SHA256SUMS` | Hash of every other file on the Release: binary archives, the air-gapped image tar, SBOMs |
| `SHA256SUMS.sigstore.json` | The signature of `SHA256SUMS`, see the next section |

In `tools/v2.9.0` and earlier, `SHA256SUMS` lists the binaries only; the image tar's hash is in `da-tools-image-v<X.Y.Z>.tar.gz.sha256`.

## Signature Verification

Every `tools/v*` Release ships with a **cosign keyless signature** ([sigstore](https://www.sigstore.dev/)) and an **SBOM** (SPDX and CycloneDX). The signature proves a file came from our GitHub Actions release workflow at that tag, not just that it is unmodified.

There is one signature: it signs `SHA256SUMS`, which lists the hash of every other file on the Release. The Docker image is signed separately, in the registry.

**Requirement**: [cosign v3](https://docs.sigstore.dev/cosign/installation/) (v2.6.3 or later also works).

### Quick verification (recommended — using our helper script)

```bash
# Grab the script from the release page or the source repo:
curl -fsSLo verify_release.sh \
    https://raw.githubusercontent.com/vencil/Dynamic-Alerting-Integrations/main/scripts/tools/dx/verify_release.sh
chmod +x verify_release.sh

TAG=tools/v2.9.0; VER=${TAG#tools/v}

# A single binary archive
./verify_release.sh --tag "$TAG" --artefact da-parser-linux-amd64.tar.gz

# The air-gapped image tar
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.tar.gz"

# The SBOM (CycloneDX format)
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.cyclonedx.json"
```

The script downloads the file, verifies the signature of `SHA256SUMS` (the signer must be our release.yaml running at that tag), then compares the file's hash. In `tools/v2.9.0` and earlier each file has its own `.sig` + `.cert`; the same command verifies those too.

### Manual verification (recommended for customer CI — don't depend on our script)

**Downloaded files**:

```bash
TAG=tools/v<X.Y.Z>
ARTEFACT=da-parser-linux-amd64.tar.gz
URL=https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/$TAG

for f in "$ARTEFACT" SHA256SUMS SHA256SUMS.sigstore.json; do curl -fsSLO "$URL/$f"; done

# The signer is our release workflow + tag; any mismatch = not signed by THIS release.
# The file is checked only after the signature passes; any failure, or a file the list
# does not name, exits non-zero
cosign verify-blob \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/tags/$TAG" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --bundle SHA256SUMS.sigstore.json \
    SHA256SUMS && \
awk -v f="$ARTEFACT" '$2 == f' SHA256SUMS | sha256sum --check -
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
TAG=tools/v<X.Y.Z>
IMG=ghcr.io/vencil/da-tools:v<X.Y.Z>  # tag part: tools/v<X.Y.Z> → v<X.Y.Z>

cosign verify \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/tags/$TAG" \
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

# In the air-gapped environment (TAG is the Release's tag, ARTEFACT the file to check)
cosign verify-blob --trusted-root trusted_root.json \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/tags/$TAG" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --bundle SHA256SUMS.sigstore.json \
    SHA256SUMS && \
awk -v f="$ARTEFACT" '$2 == f' SHA256SUMS | sha256sum --check -
```

The trust root changes when sigstore rotates its keys: create a new one each time you import a new Release.

`tools/v2.9.0` and earlier have no such signature file. Their per-file `.sig` and `.cert` carry no transparency-log proof, so verifying them needs internet access and the offline steps above do not apply: verify on the connected machine before moving the files in.

If your security team has concerns about cosign keyless or requires a
different signing scheme (GPG, Authenticode, FIPS-validated keys, etc.),
please [open an issue](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/new?template=signing-request.md)
— our internal release-signing runbook §Layer 2 has predeclared
activation paths for the most common alternatives.

## Upgrades

| Path | Upgrade command |
|---|---|
| A (ghcr.io) | `docker pull ghcr.io/vencil/da-tools:v<NEW>` |
| B (binary) | Re-walk "download + verify hash + replace `/usr/local/bin/da-guard`" |
| C (air-gapped) | Repeat the import flow (every release requires a fresh import) |

For major-version upgrades (e.g. `tools/v2.x → tools/v3.x`), read the Breaking changes section in the corresponding Release notes first. From `tools/v2.9.0` onward, [Release notes templates](https://github.com/vencil/Dynamic-Alerting-Integrations/releases/tag/tools/v2.9.0) are auto-generated (with commit-log links); a maintainer reviews and publishes manually.

## Verify da-guard works in your repo

First-time sanity check after install:

```bash
cd <customer-repo>/conf.d
da-guard --config-dir . --required-fields cpu --format md
```

Expected output: `✅ No findings — defaults change is safe to merge.` (exit 0); with an error-tier finding the report lists an `### Errors (block merge)` table (exit 1); when the tree holds routing keys, a `_domain_policy` or anything else only the route generator judges, the report opens with `### Routing and domain policy: not judged` and ends with `No threshold findings; routing and domain policy, listed above, are not judged here (exit 4).` — then run `da-tools generate-routes --config-dir . --validate --strict`.

For CI integration, see [`.github/workflows/guard-defaults-impact.yml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/workflows/guard-defaults-impact.yml) — the da-guard customer template, copy-paste ready.

## Troubleshooting

| Symptom | Possible cause | Resolution |
|---|---|---|
| `da-guard: command not found` | Binary not on `$PATH` | Confirm via `which da-guard`; place in `/usr/local/bin/` or any directory on PATH |
| `SHA256SUMS` mismatch | Truncated download / MITM | Re-download; verify network safety; fall back to a known-good earlier version |
| Docker pull 401 / 403 | ghcr.io rejects anonymous (private image / rate limit) | Wait 1 hour for rate-limit reset; or `docker login ghcr.io` for auth |
| `gunzip: invalid magic` | tar.gz corrupted or downloaded as an HTML error page | `file <path>` should report gzip data; re-download |
| `docker load` succeeds but `image not found` | Tag mismatch | `docker images | grep da-tools` for the actual tag; or run by image ID with `docker run <id>` |

For further issues, open a [GitHub issue](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/new) with `da-guard --version`, the observed exit code, and a reduced reproducer.

## Related documents

- [`migration-guide.en.md`](migration-guide.en.md) — Overall migration flow
- [`scenarios/incremental-migration-playbook.en.md`](scenarios/incremental-migration-playbook.en.md) — Incremental migration playbook (incl. Emergency Rollback Procedures)
- [ADR-201 §12](adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) — why a tenant file holds only differences
- [`cli-reference.en.md` § guard](cli-reference.en.md#guard) — Full `da-tools guard defaults-impact` flag reference
