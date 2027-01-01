# recipe-preview service — would-fire preview HTTP facade (#657 PR 2).
#
# Build context = repo ROOT (the eval core lives under scripts/tools/, da-guard
# under components/threshold-exporter/app). The image bundles a SHA-pinned
# promtool because the firing/inactive verdict is version-bound, and
# da-guard, which judges the recipe and compiles its rules (#3229) — the same
# Go the exporter serves with. Runs as non-root and serves POST /v1/preview on
# the Unix socket PREVIEW_SOCKET names — no port (ADR-305 §5); tenant-api asks
# it after authorizing the caller.
#   try-local:  docker compose up oauth2-proxy recipe-preview

# ── da-guard ─────────────────────────────────────────────────────────────
# Pinned to the native BUILDPLATFORM and cross-compiled to TARGETARCH
# (CGO_ENABLED=0: no cross-toolchain, no QEMU), as the exporter's own image.
# The builder's Go version MUST equal the module's go.mod `go` directive
# (tests/ops/test_go_toolchain_parity.py): Trivy reads the toolchain the
# shipped binary was compiled with. This stage is discarded.
FROM --platform=$BUILDPLATFORM golang:1.26.12-alpine3.25 AS gobuild

WORKDIR /src
COPY components/threshold-exporter/app/go.mod components/threshold-exporter/app/go.sum ./
# go.mod replaces gopkg.in/yaml.v3 with this directory (#2681); `go mod
# download` reads the replacement's go.mod.
COPY components/threshold-exporter/app/third_party ./third_party
RUN go mod download
COPY components/threshold-exporter/app/ ./
# The build flags live in ONE place, scripts/ops/go_build.sh (#3425): the same
# flags as the da-tools image's da-guard. The root .dockerignore re-includes
# scripts/ops/ for this COPY; it lands outside the module directory.
COPY scripts/ops/go_build.sh /opt/go_build.sh
ARG TARGETOS TARGETARCH
RUN sh /opt/go_build.sh --goos "${TARGETOS}" --goarch "${TARGETARCH}" . ./cmd/da-guard /da-guard

# ── promtool, rebuilt ────────────────────────────────────────────────────
# The release tarball is SHA-256 pinned PER ARCH (the #849/#851 supply-chain
# policy: verify every downloaded release binary before use) in
# toolchain/promtool.env, the pin every CI promtool installs from (#5052): the
# firing/inactive verdict format is version-bound, so the image runs the release
# CI validated. That pin is the deployed Prometheus release (#4958;
# tests/preview/test_promtool_pin_parity.py), and `make renovate-fixup` rewrites
# version and both digests on the bump PR.
#
# TEMPORARY: that release's promtool is built with go1.27.4, which has HIGH CVEs
# and no fixed release. build.sh compiles the same release with this stage's Go
# and the patched golang.org/x modules, and fails unless version and
# dependencies are those of the verified tarball's promtool; its header says
# when to go back to shipping that one. Shared with the da-tools image.
FROM --platform=$BUILDPLATFORM golang:1.26.12-alpine3.25 AS promtool
ARG TARGETARCH
COPY toolchain/promtool.env /tmp/promtool.env
RUN set -eu; \
    . /tmp/promtool.env; \
    case "${TARGETARCH}" in \
      amd64) PROM_SHA256="${PROMTOOL_SHA256}" ;; \
      arm64) PROM_SHA256="${PROMTOOL_ARM64_SHA256}" ;; \
      *) echo "ERROR: unsupported/empty TARGETARCH='${TARGETARCH}' (need amd64|arm64)" >&2; exit 1 ;; \
    esac; \
    wget -qO /tmp/p.tgz "https://github.com/prometheus/prometheus/releases/download/v${PROMTOOL_VERSION}/prometheus-${PROMTOOL_VERSION}.linux-${TARGETARCH}.tar.gz"; \
    printf '%s  /tmp/p.tgz\n' "${PROM_SHA256}" > /tmp/p.sha256; \
    sha256sum -c /tmp/p.sha256; \
    tar xzf /tmp/p.tgz -C /tmp; \
    mkdir /upstream; \
    mv "/tmp/prometheus-${PROMTOOL_VERSION}.linux-${TARGETARCH}/promtool" /upstream/promtool
COPY components/da-tools/app/rebuilt/ /rebuilt/
RUN sh /rebuilt/build.sh promtool /upstream/promtool "${TARGETARCH}" /promtool

# ── Python + promtool ────────────────────────────────────────────────────
FROM python:3.15.3-alpine3.25 AS builder

# Alpine 3.23 CVE fixes (mirrors components/da-tools).
RUN apk --no-cache upgrade

# PyYAML — the eval core's only dependency beyond the stdlib.
# ⛔ pip is then REMOVED from the venv (#1278, mirrors components/da-tools): every
# pip release through 26.2.1 vendors setuptools 70.3.0 + msgpack 1.1.2 (CVE-2025-47273
# / GHSA-6v7p-g79w-8964), so no pip upgrade clears them, and the service never
# installs anything at runtime.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
# PyYAML's version comes from requirements/ci-constraints.txt — the file every
# CI `pip install` uses — so the image ships what CI tests.
COPY requirements/ci-constraints.txt /tmp/ci-constraints.txt
RUN pip install --no-cache-dir -c /tmp/ci-constraints.txt PyYAML \
 && python -m pip uninstall -y pip

# promtool from the stage above; the version it reports is the pin's.
COPY --from=promtool /promtool /usr/local/bin/promtool
COPY toolchain/promtool.env /tmp/promtool.env
RUN set -eu; \
    . /tmp/promtool.env; \
    v="$(/usr/local/bin/promtool --version 2>&1)"; \
    case "$v" in *"version ${PROMTOOL_VERSION} "*) ;; \
      *) echo "ERROR: promtool --version does not report ${PROMTOOL_VERSION}: $v" >&2; exit 1 ;; esac

# ── runtime ──────────────────────────────────────────────────────────────
FROM python:3.15.3-alpine3.25

LABEL org.opencontainers.image.title="recipe-preview" \
      org.opencontainers.image.description="Would-fire preview service (#657) — POST /v1/preview on a Unix socket" \
      org.opencontainers.image.source="https://github.com/vencil/Dynamic-Alerting-Integrations" \
      org.opencontainers.image.vendor="Dynamic Alerting Platform"

# Build provenance — the release/CI build stamps the git SHA so /v1/status reports
# exactly which source built this image. recipe-preview bundles a byte-identical
# snapshot of the platform compiler; GIT_SHA lets an operator confirm WHICH
# commit's compiler is running (drift observability). Local /
# un-stamped builds report "unknown".
ARG GIT_SHA=unknown
ENV GIT_SHA=${GIT_SHA}

# The base image's system pip + ensurepip's bundled wheel carry the same vendored
# setuptools/msgpack as the venv's — removed for the same reason (#1278).
RUN apk --no-cache upgrade \
 && python -m pip uninstall -y pip \
 && rm -rf /usr/local/lib/python3*/ensurepip/_bundled

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /usr/local/bin/promtool /usr/local/bin/promtool
COPY --from=gobuild /da-guard /usr/local/bin/da-guard
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /opt/recipe-preview

# Eval core — PRESERVE the repo's dx/ + lint/ sibling layout, because
# compile_custom_alerts resolves its lint helpers via <dir>/../lint.
COPY scripts/tools/dx/_recipe_preview.py        ./core/dx/_recipe_preview.py
COPY scripts/tools/dx/compile_custom_alerts.py  ./core/dx/compile_custom_alerts.py
COPY scripts/tools/lint/_rulepack_sync.py  ./core/lint/_rulepack_sync.py
# _lib_exitcodes + _lib_compat live at scripts/tools/ (the compiler's OTHER
# search path, <dir>/.. = ./core), NOT under lint/ — place them at ./core so
# the `from _lib_exitcodes import ...` / `from _lib_compat import ...` resolve
# exactly as in the repo.
COPY scripts/tools/_lib_exitcodes.py            ./core/_lib_exitcodes.py
COPY scripts/tools/_lib_compat.py               ./core/_lib_compat.py
# The core's imports (#2873): compile_custom_alerts → _lib_io → _lib_constants;
# the da-guard reader _lib_tenant_values (#3229: the preview
# judges the recipe through da-guard) → _lib_parse_cache / _lib_parse_tree
# (the reader's fail-closed exit, #3206), guard_dispatch → _lib_godispatch, both
# of them → _lib_consumer_read (the reader binaries' env names, #3424), and
# _lib_validation, _lib_prometheus (once reached through the retired
# shared-lib facade, #5021). Missing any of them fails the preview — and
# `docker build` still succeeds.
# tests/ops/test_recipe_preview_image_layout.py judges a recipe in this layout.
COPY scripts/tools/_lib_io.py                   ./core/_lib_io.py
# #4223: _lib_io → _lib_output (the output entries, re-exported there).
COPY scripts/tools/_lib_output.py               ./core/_lib_output.py
# #3276: _lib_io → _lib_label (safe_label); compile_custom_alerts → _lib_paths.
COPY scripts/tools/_lib_label.py                ./core/_lib_label.py
COPY scripts/tools/_lib_paths.py                ./core/_lib_paths.py
# #3446: _lib_consumer_read → _lib_input (the one directory listing).
COPY scripts/tools/_lib_input.py                ./core/_lib_input.py
# #4064: _lib_io / _lib_input → _lib_yaml_strict (the one strict YAML loader).
COPY scripts/tools/_lib_yaml_strict.py          ./core/_lib_yaml_strict.py
COPY scripts/tools/_lib_constants.py            ./core/_lib_constants.py
COPY scripts/tools/_lib_tenant_values.py        ./core/_lib_tenant_values.py
COPY scripts/tools/_lib_parse_cache.py          ./core/_lib_parse_cache.py
COPY scripts/tools/_lib_parse_tree.py           ./core/_lib_parse_tree.py
COPY scripts/tools/_lib_godispatch.py           ./core/_lib_godispatch.py
# W3a-2: _lib_godispatch → _lib_i18n (detect_cli_lang, a leaf module).
COPY scripts/tools/_lib_i18n.py                 ./core/_lib_i18n.py
COPY scripts/tools/_lib_consumer_read.py        ./core/_lib_consumer_read.py
# #3862: the three readers above record "this program did not run" there.
COPY scripts/tools/_lib_tool_fault.py           ./core/_lib_tool_fault.py
COPY scripts/tools/ops/guard_dispatch.py        ./core/ops/guard_dispatch.py
COPY scripts/tools/_lib_validation.py           ./core/_lib_validation.py
COPY scripts/tools/_lib_prometheus.py           ./core/_lib_prometheus.py
COPY scripts/tools/_lib_engine.py               ./core/_lib_engine.py
ENV PREVIEW_CORE_DIR=/opt/recipe-preview/core/dx

COPY components/recipe-preview/app.py           ./app.py

# Non-root.
RUN addgroup -S preview && adduser -S -G preview preview
USER preview

# No port (ADR-305 §5): the service listens only on the Unix socket named by
# PREVIEW_SOCKET, in a volume shared with tenant-api in its pod, and answers
# only a peer running as its own uid — the tenant-api chart runs both
# containers as the same uid. Liveness is the chart's (it asks GET /v1/status
# on the socket).
# The image's own check asks GET /v1/status over that socket, as the image
# user (the service answers only its own uid).
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD ["python", "-c", "import os,socket,sys; s=socket.socket(socket.AF_UNIX); s.settimeout(2); s.connect(os.environ['PREVIEW_SOCKET']); s.sendall(b'GET /v1/status HTTP/1.0\\r\\n\\r\\n'); sys.exit(0 if s.recv(64).split()[1:2] == [b'200'] else 1)"]
CMD ["python", "app.py"]
