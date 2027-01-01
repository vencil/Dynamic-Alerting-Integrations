# ── amtool (issue 2294), rebuilt ───────────────────────────────────
# `explain-route --trace` asks Alertmanager's own routing engine (`amtool
# config routes test`, #2293). Whether Alertmanager accepts a config is not
# amtool's call here: `generate-routes` and `generator-service` ask da-read
# (#3793).
#
# ⛔ The ref below must stay byte-identical to the Alertmanager image in
# k8s/03-monitoring/deployment-alertmanager.yaml (the version SSOT): amtool
# must be the routing engine production runs. Enforced by
# tests/ops/test_da_tools_amtool_pin_parity.py; renovate.json bumps both.
#
# TEMPORARY: that release's amtool is built with go1.27.4, which has HIGH CVEs
# and no fixed release. rebuilt/build.sh compiles the same release with this
# stage's Go and the patched golang.org/x modules, and fails unless version and
# dependencies are those of the binary copied here; its header says when to go
# back to shipping the upstream binary. The stage is discarded.
FROM --platform=$BUILDPLATFORM golang:1.26.12-alpine3.25 AS amtool
COPY --from=prom/alertmanager:v0.35.1@sha256:4e3d029e69c7f61dd53a2b31a3dc427a2b81736cffca185c0854075e07969e36 /bin/amtool /upstream/amtool
COPY rebuilt/ /rebuilt/
ARG TARGETARCH
RUN sh /rebuilt/build.sh amtool /upstream/amtool "${TARGETARCH}" /amtool

FROM python:3.15.3-alpine3.25 AS builder

# ── Security: apk upgrade over the base (history: the python:3.13.15-alpine3.23 base shipped libcrypto3 3.5.8-r0
# and libuuid 2.41.6-r1 — #1401 found 3.5.6 / 2.41-r9 on the alpine3.22 base).
# apk upgrade picks up any additional point-release patches.
RUN apk --no-cache upgrade

# ── Build-time dependencies ────────────────────────────────────────
# Install packages into a virtual environment to keep layers separate
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# ⛔ pip is REMOVED from the venv once the deps are in (#1278). Every pip
# release through 26.2.1 vendors setuptools 70.3.0 (pkg_resources) and msgpack
# 1.1.2 under pip/_vendor/ — CVE-2025-47273 (fix 78.1.1) and GHSA-6v7p-g79w-8964
# (fix 1.2.1) — so no pip upgrade clears them; a CLI image that never installs
# anything at runtime does not need pip at all.
# ⛔ These versions must equal requirements/ci-constraints.txt — the file every
# CI `pip install` uses — so the image ships what CI tests
# (tests/shared/test_toolchain_pin_parity.py::test_image_pip_pins_are_the_ci_constraints).
# Literal, not `-c`: this build context is components/da-tools/app, which the CI
# and Makefile image builds stub without build.sh, so requirements/ is not in it.
#
# jsonschema (#2744): validate-config's `json_schema` row needs it; without it
# the row is WARN "not checked" and the image gives no verdict on the shape of
# any value. Its whole dependency closure is pinned here, not left to the
# resolver, so the image carries the versions CI tests. rpds-py is a Rust
# extension: `--only-binary` makes a missing musllinux wheel fail the build
# instead of looking for a Rust toolchain this stage does not have.
RUN pip install --no-cache-dir --only-binary=rpds-py \
        PyYAML==6.0.5 \
        jsonschema==4.26.0 jsonschema-specifications==2025.9.1 \
        referencing==0.37.0 rpds-py==2026.9.1 attrs==26.1.0 && \
    python -m pip uninstall -y pip

# ── Runtime Stage ──────────────────────────────────────────────────
FROM python:3.15.3-alpine3.25

LABEL org.opencontainers.image.title="da-tools" \
      org.opencontainers.image.description="Dynamic Alerting CLI Toolkit — portable verification and migration tools" \
      org.opencontainers.image.source="https://github.com/vencil/Dynamic-Alerting-Integrations" \
      org.opencontainers.image.vendor="Dynamic Alerting Platform"

# ── Security: upgrade all packages for CVE fixes ───────────────────
# ── git: the GitLab pipeline `da-tools init` generates runs its blast-radius
# job INSIDE this image and reads the merge request's base commit with git
# (issue 1444). Installing it at job time is not an option: the image runs as
# nonroot, so `apk add` there fails.
# ── openssl: `da-tools fed-key` shells out to it for the federation signing
# keypair; python:alpine carries libcrypto but not the openssl command.
# Both are unpinned on purpose, like every other
# `apk add` in this repo (docs/internal/iac-lint-baseline.md, DL3018 rows).
# ── pip: the base image's system pip (and ensurepip's bundled pip wheel) carry
# the same vendored setuptools 70.3.0 / msgpack 1.1.2 as the venv's — removed
# for the same reason (#1278; see the builder stage).
RUN apk --no-cache upgrade && \
    apk add --no-cache git openssl && \
    python -m pip uninstall -y pip && \
    rm -rf /usr/local/lib/python3*/ensurepip/_bundled

# ── Copy venv from builder ─────────────────────────────────────────
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# ── Copy tools ─────────────────────────────────────────────────────
WORKDIR /opt/da-tools

# Entrypoint dispatcher
COPY entrypoint.py .
COPY VERSION .

# Tool scripts and their data files (assembled by build.sh from scripts/tools/)
COPY tools/ ./

# ── Bundle da-guard / da-parser binaries ──────────────────────────
# `da-tools guard|parser <subcommand>` shells out to these Go
# binaries (see the *_dispatch.py shims). Bundling them at
# /usr/local/bin lets the image work air-gapped (no $PATH lookup
# outside the container, no extra install step).
#
# #463 multi-arch: build.sh cross-compiles a per-arch suffix
# (da-guard.amd64 / da-guard.arm64); TARGETARCH (set by buildx per
# platform, or the host arch on a plain `docker build`) selects the
# matching binary so the image is native on amd64 AND arm64.
ARG TARGETARCH
COPY da-guard.${TARGETARCH} /usr/local/bin/da-guard
RUN chmod +x /usr/local/bin/da-guard

COPY da-parser.${TARGETARCH} /usr/local/bin/da-parser
RUN chmod +x /usr/local/bin/da-parser

# #3206 (ADR-203 §12): onboard_platform reads an Alertmanager config the way
# its consumers do. da-crdecode reads a Kubernetes manifest (the ConfigMap
# holding alertmanager.yml) as kubectl does; da-read reads the config itself
# with Alertmanager's loader, built from components/da-read at the amtool
# version below. `da-read prometheus` / `da-read prometheus-rules` read a
# prometheus.yml and rule files with Prometheus' own loaders, at the version
# of the deployed Prometheus (k8s/03-monitoring/deployment-prometheus.yaml),
# every service discovery registered — which is most of this binary's size.
# Both are found on PATH (or $DA_CRDECODE_BINARY / $DA_READ_BINARY).
COPY da-crdecode.${TARGETARCH} /usr/local/bin/da-crdecode
RUN chmod +x /usr/local/bin/da-crdecode

COPY da-read.${TARGETARCH} /usr/local/bin/da-read
RUN chmod +x /usr/local/bin/da-read

# ── Bundle promtool ───────────────────────────────────────────────
# `verify-shared-rules` runs the rules through it. Built from components/da-read
# (go-binaries.txt), so it is the deployed Prometheus' release, compiled with
# this repo's Go. Apache-2.0: its LICENSE and NOTICE ship with it.
COPY promtool.${TARGETARCH} /usr/local/bin/promtool
RUN chmod +x /usr/local/bin/promtool
COPY third_party/prometheus/LICENSE third_party/prometheus/NOTICE /usr/share/doc/promtool/

# ── Bundle amtool (issue 2294) ────────────────────────────────────
# Static Go binary from the `amtool` stage at the top, so musl is fine.
COPY --from=amtool /amtool /usr/local/bin/amtool
# Apache-2.0 §4: the upstream image carries no LICENSE / NOTICE, so they are
# vendored verbatim from the same Alertmanager release the `amtool` stage pins.
COPY third_party/alertmanager/LICENSE third_party/alertmanager/NOTICE /usr/share/doc/amtool/

# ── Entrypoint ────────────────────────────────────────────────────
# Create a symlink so 'da-tools' works as a command
RUN ln -s /opt/da-tools/entrypoint.py /usr/local/bin/da-tools && \
    chmod +x /opt/da-tools/entrypoint.py

ENV PROMETHEUS_URL=""

# rationale: CLI toolkit (one-shot `da-tools <cmd>` invocations), not a
# long-running service — a container HEALTHCHECK is not meaningful.

RUN addgroup -g 10001 -S nonroot && \
    adduser -S -D -H -u 10001 -h /nonexistent -s /sbin/nologin -G nonroot nonroot
USER nonroot:nonroot

ENTRYPOINT ["python3", "/opt/da-tools/entrypoint.py"]
CMD ["--help"]
