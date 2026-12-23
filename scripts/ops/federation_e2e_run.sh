#!/usr/bin/env bash
# Runner for the federation E2E harness — ADR-404 (#516).
#
# Renders the REAL federation-gateway Helm chart into tests/federation-e2e/
# rendered/ (so the E2E exercises shipped config, no drift), generates a
# throwaway federation keypair, brings the docker-compose stack up, runs
# the pytest driver against the published gateway port, and tears down.
#
# Self-contained: every Python step runs inside the driver venv, so the
# only host prerequisites are python3 (for `venv`), helm and docker.
# `make federation-e2e` runs it locally; in CI it is a dedicated job
# (see .github/workflows/ci.yml) — NOT part of `make test` / pre-commit,
# and excluded from the unit-test coverage gate.
#
# Steps: 1 driver venv · 2 render chart configs · 3 keypair · 4 empty
#        revoked set · 5 compose pull (retried) + up · 6 pytest ·
#        7 logs-on-fail · 8 down
#
# Exit codes: 0 every scenario passed · 2 a stack's images could not be
# pulled after retries (no scenario of that stack ran — a registry/network
# failure, not a test failure) · otherwise pytest's own exit code.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/ops/_compose_pull_retry.sh
source "$SCRIPT_DIR/_compose_pull_retry.sh"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
E2E_DIR="$REPO_ROOT/tests/federation-e2e"
RENDERED="$E2E_DIR/rendered"
GATEWAY_CHART="$REPO_ROOT/helm/federation-gateway"
STORE_CHART="$REPO_ROOT/helm/victorialogs"
# Each stack is its static compose file plus an override setting every image to
# the one CI pulls (its GHCR mirror copy when CI_IMAGE_MIRROR is set, #4917;
# no change otherwise), written in Step 2b. The victorialogs stack adds the
# vmauth service rendered from helm/victorialogs. Every compose call names them.
METRICS_COMPOSE=(-f docker-compose.yml -f rendered/mirror/docker-compose.yml)
VL_COMPOSE=(-p fedvl -f victorialogs-compose.yml -f rendered/mirror/victorialogs-compose.yml
            -f rendered/victorialogs/vmauth.compose.yml)
VENV="$E2E_DIR/.venv"
PY="$VENV/bin/python"

# Cleanup trap — any mid-script failure (set -e) must not leave compose
# resources running (port/volume residue would break the next run).
_cleanup_done=0
_cleanup() {
    if [[ "$_cleanup_done" -eq 1 ]]; then
        return
    fi
    (cd "$E2E_DIR" && docker compose down -v 2>/dev/null || true)
    # The victorialogs-mode stack (ADR-405 #609 PR-5) is a SEPARATE compose
    # project file — tear it down too. -p keeps its containers/network
    # namespaced apart from the metrics stack so neither clobbers the other.
    # By project name only, no compose files: the rendered vmauth override
    # does not exist yet when the run fails before Step 2b, and `down` with a
    # missing -f file exits non-zero (swallowed below) and removes nothing.
    # Compose finds the project's containers by label.
    (cd "$E2E_DIR" && docker compose -p fedvl down -v 2>/dev/null || true)
}
trap _cleanup EXIT

cd "$E2E_DIR"

# ---------------------------------------------------------------------------
# Step 1: driver venv FIRST. The render-extract (PyYAML) and keygen
# (cryptography) steps below run inside it, so the harness never depends
# on the caller having those on the system python — it works the same
# locally and in CI.
# ---------------------------------------------------------------------------
echo "[fed-e2e] preparing driver venv"
python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --disable-pip-version-check -r "$E2E_DIR/requirements.txt"

# ---------------------------------------------------------------------------
# Step 2: render the gateway config from the REAL Helm chart.
#
# Test values: a moderate per-tenant rate limit (30/min) — high enough
# that the data scenarios sharing the db-a bucket never trip it, low
# enough that S5 (Sybil) trips it by firing 40 requests; per-token left
# generous so S5 proves the per-TENANT limiter (not per-token) is the
# ceiling; a 2s revoked-set reload so S4 (revocation) is quick;
# auditLog.enabled so envoy.yaml renders the second access-log sink the
# audit-metrics service tails.
# ---------------------------------------------------------------------------
echo "[fed-e2e] rendering chart configs into rendered/"
rm -rf "$RENDERED"
mkdir -p "$RENDERED"

# concurrency=1 matches the `--concurrency 1` both compose files run Envoy
# with. The chart divides inflightLimit.maxPerToken over that worker count, so
# rendering the chart default (2) against one worker would halve the cap the
# E2E sees.
helm template fed "$GATEWAY_CHART" \
    --show-only templates/configmap-envoy.yaml \
    --set upstream.host=federation-proxy \
    --set upstream.port=8080 \
    --set network.xffTrustedHops=0 \
    --set rateLimit.perTenant.maxTokens=30 \
    --set rateLimit.perTenant.tokensPerFill=30 \
    --set rateLimit.perTenant.fillInterval=60s \
    --set rateLimit.perToken.maxTokens=200 \
    --set rateLimit.perToken.tokensPerFill=200 \
    --set rateLimit.perToken.fillInterval=60s \
    --set rateLimit.perIp.maxTokens=100000 \
    --set rateLimit.perIp.tokensPerFill=100000 \
    --set revokedSet.reloadIntervalSeconds=2 \
    --set auditLog.enabled=true \
    --set concurrency=1 \
    > /tmp/fed-e2e-cm-envoy.yaml

helm template fed "$GATEWAY_CHART" \
    --show-only templates/configmap-audit-metrics.yaml \
    --set auditLog.enabled=true \
    > /tmp/fed-e2e-cm-audit-metrics.yaml

"$PY" - "$RENDERED" "$REPO_ROOT/scripts/tools" <<'PYEOF'
import sys

sys.path.insert(0, sys.argv[2])  # #4111: the one YAML reading
from _lib_yaml_strict import strict_safe_load  # noqa: E402

rendered = sys.argv[1]
cm = strict_safe_load(open("/tmp/fed-e2e-cm-envoy.yaml"))
for key in ("envoy.yaml", "revoked_check.lua", "audit_extract.lua", "inflight_limit.lua"):
    with open(f"{rendered}/{key}", "w", newline="\n") as fh:
        fh.write(cm["data"][key])
am = strict_safe_load(open("/tmp/fed-e2e-cm-audit-metrics.yaml"))
with open(f"{rendered}/audit-metrics.yaml", "w", newline="\n") as fh:
    fh.write(am["data"]["audit-metrics.yaml"])
print("[fed-e2e] rendered envoy.yaml + revoked_check.lua + "
      "audit_extract.lua + inflight_limit.lua + audit-metrics.yaml")
PYEOF

# The same chart in mode=vm-cluster for S13 (#5092). Its upstream is an echo
# server, so the scenario sees the path the gateway sent. Rate limits are out
# of the way: S13 sends its requests as very few tenants.
mkdir -p "$RENDERED/vm-cluster"
helm template fedvm "$GATEWAY_CHART" \
    --show-only templates/configmap-envoy.yaml \
    --set mode=vm-cluster \
    --set upstream.host=mock-vmselect \
    --set upstream.port=8481 \
    --set network.xffTrustedHops=0 \
    --set rateLimit.perTenant.maxTokens=100000 \
    --set rateLimit.perTenant.tokensPerFill=100000 \
    --set rateLimit.perIp.maxTokens=100000 \
    --set rateLimit.perIp.tokensPerFill=100000 \
    --set auditLog.enabled=false \
    --set concurrency=1 \
    > /tmp/fed-e2e-cm-envoy-vm.yaml

"$PY" - "$RENDERED/vm-cluster" "$REPO_ROOT/scripts/tools" <<'PYEOF'
import sys

sys.path.insert(0, sys.argv[2])  # #4111: the one YAML reading
from _lib_yaml_strict import strict_safe_load  # noqa: E402

rendered = sys.argv[1]
cm = strict_safe_load(open("/tmp/fed-e2e-cm-envoy-vm.yaml"))
for key in ("envoy.yaml", "revoked_check.lua", "audit_extract.lua", "inflight_limit.lua"):
    with open(f"{rendered}/{key}", "w", newline="\n") as fh:
        fh.write(cm["data"][key])
print("[fed-e2e] rendered vm-cluster envoy.yaml + revoked_check.lua + "
      "audit_extract.lua + inflight_limit.lua")
PYEOF
: > "$RENDERED/vm-cluster/revoked.txt"

# ---------------------------------------------------------------------------
# Step 2b: render the gateway in VICTORIALOGS mode (ADR-405 #609 PR-5) into
# rendered/victorialogs/. Same chart, mode=victorialogs + the logs audience
# (the chart's _helpers guard requires jwt.audience=tenant-federation-logs in
# this mode). upstream points at the mock log store. Generous rate limits —
# the victorialogs scenarios are isolation/spoofing, not rate-limit, tests.
# ---------------------------------------------------------------------------
mkdir -p "$RENDERED/victorialogs" "$RENDERED/mirror"
for compose in docker-compose.yml victorialogs-compose.yml; do
    "$PY" "$REPO_ROOT/scripts/ops/ci_image_mirror.py" compose-override \
        "$E2E_DIR/$compose" "$RENDERED/mirror/$compose"
done
# The store side first (#1295): a real vmauth in enforce mode, rendered from
# helm/victorialogs, in front of the mock store. Its listen port is where the
# gateway forwards; the backend port is where the mock listens (it shares
# vmauth's network namespace, as VictoriaLogs shares the pod's loopback).
echo "[fed-e2e] rendering the store-side vmauth (helm/victorialogs, enforce) into rendered/victorialogs/"
# A command substitution, not `read < <(...)`: set -e does not see a failed
# process substitution, and the run would go on with empty ports.
vmauth_ports="$("$PY" "$E2E_DIR/render_vmauth.py" "$STORE_CHART" "$RENDERED/victorialogs")"
read -r VMAUTH_PORT E2E_VL_BACKEND_PORT <<<"$vmauth_ports"
: "${VMAUTH_PORT:?render_vmauth.py printed no listen port}" "${E2E_VL_BACKEND_PORT:?render_vmauth.py printed no backend port}"
export E2E_VL_BACKEND_PORT
echo "[fed-e2e] rendering victorialogs-mode gateway into rendered/victorialogs/"
helm template fedlogs "$GATEWAY_CHART" \
    --show-only templates/configmap-envoy.yaml \
    --set mode=victorialogs \
    --set jwt.audience=tenant-federation-logs \
    --set victorialogs.auth.existingSecret=e2e-federation-gateway \
    --set upstream.host=vmauth \
    --set "upstream.port=$VMAUTH_PORT" \
    --set network.xffTrustedHops=0 \
    --set rateLimit.perTenant.maxTokens=100000 \
    --set rateLimit.perTenant.tokensPerFill=100000 \
    --set rateLimit.perToken.maxTokens=100000 \
    --set rateLimit.perToken.tokensPerFill=100000 \
    --set rateLimit.perIp.maxTokens=100000 \
    --set rateLimit.perIp.tokensPerFill=100000 \
    --set revokedSet.reloadIntervalSeconds=2 \
    --set auditLog.enabled=false \
    --set concurrency=1 \
    > /tmp/fed-e2e-cm-envoy-vl.yaml

"$PY" - "$RENDERED/victorialogs" "$REPO_ROOT/scripts/tools" <<'PYEOF'
import sys

sys.path.insert(0, sys.argv[2])  # #4111: the one YAML reading
from _lib_yaml_strict import strict_safe_load  # noqa: E402

rendered = sys.argv[1]
cm = strict_safe_load(open("/tmp/fed-e2e-cm-envoy-vl.yaml"))
for key in ("envoy.yaml", "revoked_check.lua", "audit_extract.lua", "query_limit.lua",
            "inflight_limit.lua"):
    with open(f"{rendered}/{key}", "w", newline="\n") as fh:
        fh.write(cm["data"][key])
print("[fed-e2e] rendered victorialogs envoy.yaml + revoked_check.lua + "
      "audit_extract.lua + query_limit.lua + inflight_limit.lua")
PYEOF
: > "$RENDERED/victorialogs/revoked.txt"

# ---------------------------------------------------------------------------
# Step 3: throwaway federation keypair + JWKS. SHARED by both the metrics and
# victorialogs gateways (rendered/jwks.json + rendered/private-key.pem).
# ---------------------------------------------------------------------------
"$PY" "$E2E_DIR/gen_keys.py" "$RENDERED"

# ---------------------------------------------------------------------------
# Step 4: empty revoked set (S4 rewrites it in place; it lives in its own
# directory because the gateway mounts the directory — S12 removes the
# file from it) + the audit-log dir. The latter is a 0777 bind-mount target: the gateway runs as the
# distroless Envoy image's non-root uid (65532) and must be able to
# create the access-log file there; the audit-metrics sidecar reads
# it. A docker named volume would be root-owned and break that write.
# ---------------------------------------------------------------------------
mkdir -p "$RENDERED/revoked"
: > "$RENDERED/revoked/revoked.txt"
mkdir -p "$RENDERED/audit-log"
chmod 0777 "$RENDERED/audit-log"

# ---------------------------------------------------------------------------
# Step 5: bring the METRICS stack up. No service builds from source since
# #1278 D1 (the audit-sidecar image used to, for mtail); --build stays so a
# `build:` service added later is never run from a stale local image.
# ---------------------------------------------------------------------------
# Pull first, with retries: the job is a required check, and an implicit pull
# inside `up` fails on a registry hiccup exactly as a broken stack would.
# `|| exit` keeps the function's 2 (set -e would also stop here, but with
# whatever code the last command had).
compose_pull_with_retry metrics "${METRICS_COMPOSE[@]}" || exit "$?"
echo "[fed-e2e] docker compose up (metrics stack)..."
docker compose "${METRICS_COMPOSE[@]}" up -d --build

# ---------------------------------------------------------------------------
# Step 6: run the metrics-plane pytest driver (S1–S9). Each test module is
# named explicitly so the victorialogs driver (a DIFFERENT stack/port) is not
# collected here — it runs in Step 6b against its own stack.
# ---------------------------------------------------------------------------
set +e
"$VENV/bin/pytest" -v "$E2E_DIR/test_federation_e2e.py"
rc=$?
set -e

if [[ "$rc" -ne 0 ]]; then
    echo "[fed-e2e] ===== metrics scenario failure — container logs ====="
    docker compose "${METRICS_COMPOSE[@]}" logs --tail=100 || true
fi

# Tear the metrics stack down before the victorialogs stack comes up (frees the
# gateway port; keeps the two stacks from sharing resources).
docker compose "${METRICS_COMPOSE[@]}" down -v

# ---------------------------------------------------------------------------
# Step 6b: victorialogs-mode stack (ADR-405 #609 PR-5). Separate compose
# project (-p fedvl) + file so it is namespaced apart from the metrics stack.
# Only runs if the metrics phase passed (a metrics-stack failure already fails
# the run; no point bringing up the second stack). The mock-logstore image is
# python:alpine (no --build), gateway is the same distroless Envoy.
# ---------------------------------------------------------------------------
if [[ "$rc" -eq 0 ]]; then
    compose_pull_with_retry victorialogs "${VL_COMPOSE[@]}" || exit "$?"
    echo "[fed-e2e] docker compose up (victorialogs stack)..."
    docker compose "${VL_COMPOSE[@]}" up -d
    set +e
    # E2E_METRICS_STACK=0 tells the shared conftest.py to skip its metrics
    # readiness probe (autouse) — the metrics stack is down in this phase.
    E2E_METRICS_STACK=0 "$VENV/bin/pytest" -v "$E2E_DIR/test_victorialogs_e2e.py"
    rc=$?
    set -e
    if [[ "$rc" -ne 0 ]]; then
        echo "[fed-e2e] ===== victorialogs scenario failure — container logs ====="
        docker compose "${VL_COMPOSE[@]}" logs --tail=100 || true
    fi
    docker compose "${VL_COMPOSE[@]}" down -v
fi

# ---------------------------------------------------------------------------
# Step 8: teardown done above per-stack; mark cleanup complete.
# ---------------------------------------------------------------------------
_cleanup_done=1

if [[ "$rc" -eq 0 ]]; then
    echo "[fed-e2e] PASS — all scenarios green (metrics + victorialogs)"
else
    echo "[fed-e2e] FAIL — see logs above"
fi
exit "$rc"
