# #463 multi-arch: pin the builder to the native BUILDPLATFORM and
# cross-compile to TARGETARCH below — far faster than emulating the Go
# compile under QEMU.
# Trivy reads the toolchain version embedded by the compiler, so a stdlib CVE in
# the SHIPPED binary is fixed purely by which builder compiles it (#1058). The
# builder's Go version MUST equal this module's go.mod `go` directive — go.mod is
# the SSOT, and tests/ops/test_go_toolchain_parity.py fails on any skew (#1278:
# 1.26.8 cleared the 1.26.5 stdlib CVE set, 1.26.10 the 1.26.8 one, 1.26.11 CVE-2026-97054, 1.26.12 CVE-2026-97044/97047/97048/97049/97053). The builder's alpine suffix is INERT
# here: CGO_ENABLED=0 below, and this stage is discarded — the runtime base is
# the distroless image at the bottom of the file.
FROM --platform=$BUILDPLATFORM golang:1.26.12-alpine3.25 AS builder

# Build context: the REPO ROOT (#3425), so the build runs
# scripts/ops/go_build.sh — the one place the repo's `go build` flags are
# written. Dockerfile.dockerignore next to this file narrows the context back
# to this module plus that script (BuildKit). Build with:
#   docker buildx build -f components/threshold-exporter/app/Dockerfile .
WORKDIR /app
COPY components/threshold-exporter/app/go.mod components/threshold-exporter/app/go.sum ./
# go.mod replaces gopkg.in/yaml.v3 with this in-module directory (#2681);
# `go mod download` reads the replacement's go.mod, so it must be here first.
COPY components/threshold-exporter/app/third_party ./third_party
RUN go mod download

# main package files live at app root; pkg/ holds the config library the
# main package imports (extracted as a proper library in PR-7/PR-8 during
# v2.8.0) and the conf.d name rule pkg/confdname, and internal/ holds
# packages the main package and cmd/ import. All three must be
# COPY'd or `go build` fails with "no required module provides package
# github.com/vencil/threshold-exporter/<pkg|internal/...>".
COPY components/threshold-exporter/app/*.go ./
COPY components/threshold-exporter/app/pkg ./pkg
COPY components/threshold-exporter/app/internal ./internal
COPY scripts/ops/go_build.sh /opt/go_build.sh
ARG TARGETOS TARGETARCH
RUN sh /opt/go_build.sh --goos "${TARGETOS}" --goarch "${TARGETARCH}" . . /threshold-exporter

FROM gcr.io/distroless/static-debian12:nonroot

# Distroless advantages:
# - Runs as nonroot (UID 65532) by default
# - No shell/apk/package manager → minimal attack surface
# - Static binary (CGO_ENABLED=0) requires no libc
# - CA certificates included in base image
# - No libavif/openssl/glibc → immune to CVE-2025-48174, CVE-2025-15467
# - Go's built-in crypto/tls replaces openssl dependency
#
# CVE posture: Trivy typically reports 0 vulnerabilities on this image.
# Rebuild monthly to pick up CA certificate updates.
#
# For debugging in development, temporarily use: FROM alpine:3.22
# and add: apk add ca-certificates && addgroup -g 10001 -S nonroot && adduser -S -D -H -u 10001 ...

COPY --from=builder /threshold-exporter /usr/local/bin/threshold-exporter

EXPOSE 8080
# HEALTHCHECK removed: distroless has no wget/curl; K8s probes handle health checks
ENTRYPOINT ["/usr/local/bin/threshold-exporter"]
