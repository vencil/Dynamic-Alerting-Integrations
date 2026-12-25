#!/usr/bin/env bash
# Orchestration script for `make bench-e2e` — B-1 Phase 2 e2e harness.
#
# Per design §8.1: local-only (5-8 min cold start makes this inappropriate
# for per-PR CI). The companion .github/workflows/bench-e2e-record.yaml
# wires this into a manual-dispatch workflow on main only.
#
# Steps:
#   1. Ensure pre-requisite fixture exists for the chosen E2E_FIXTURE_KIND
#      — if not, generate synthetic-v2 with seed 42 (most common case).
#   2. Stage chosen fixture into tests/e2e-bench/fixture/active/conf.d/.
#   3. Pre-create bench-run-{0..COUNT} placeholder YAMLs (per design §5.1
#      — driver mutates these mid-run; pre-creating avoids fsnotify
#      create-vs-modify event-path divergence).
#   4. `docker compose up --build --abort-on-container-exit` until driver
#      exits naturally (after COUNT+1 runs).
#   5. `python3 aggregate.py` to compute P50/P95/P99 + bootstrap CI +
#      gate banner; output to tests/e2e-bench/bench-results/e2e-{ts}-{kind}.json.
#   6. Save each service's log to bench-results/<service>.log, then
#      `docker compose down -v`. A failed run does the same on exit.

set -euo pipefail

# Resolve repo root from this script's location (scripts/ops/).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
BENCH_DIR="$REPO_ROOT/tests/e2e-bench"

# Cleanup trap: any failure mid-script (set -e) leaves docker compose
# resources running on the host. Without this trap, the next
# `make bench-e2e` would hit port conflicts / volume residue. The trap
# only runs `compose down -v` if the script exits before reaching the
# explicit step-6 teardown — we use a flag so a successful run doesn't
# `down` twice (harmless but noisy).
_cleanup_done=0
_stack_started=0

# `compose down` deletes the containers and their logs with them, so the logs
# are saved here, before every teardown. Best effort: a missing log must not
# change the run's exit code. A log already saved is kept: a second pass (the
# trap after a failed teardown, `save-logs` after a cancelled one) would find
# containers gone and overwrite it with nothing.
_SERVICES=(threshold-exporter prometheus pushgateway alertmanager receiver driver)
_save_logs() {
    if [[ "$_stack_started" -ne 1 ]]; then
        return 0
    fi
    local svc out
    mkdir -p "$BENCH_DIR/bench-results" || return 0
    for svc in "${_SERVICES[@]}"; do
        out="$BENCH_DIR/bench-results/$svc.log"
        if [[ -s "$out" ]]; then
            continue
        fi
        # Renamed when complete, so a pass killed midway leaves no half a log.
        (cd "$BENCH_DIR" && docker compose logs --no-color "$svc") > "$out.tmp" 2>&1 || true
        mv -f "$out.tmp" "$out" || true
    done
}

_cleanup() {
    if [[ "$_cleanup_done" -eq 1 ]]; then
        return
    fi
    _save_logs
    if [[ -d "$BENCH_DIR" ]]; then
        (cd "$BENCH_DIR" && docker compose down -v 2>/dev/null || true)
    fi
}

# `bench_e2e_run.sh save-logs`: only save the logs of a stack that is still up.
# For a run whose shell was killed before its trap could run (a cancelled or
# timed-out CI job).
if [[ "${1:-}" == "save-logs" ]]; then
    _stack_started=1
    _save_logs
    exit 0
fi

trap _cleanup EXIT

# An earlier run's logs must not read as this one's.
for _svc in "${_SERVICES[@]}"; do
    rm -f "$BENCH_DIR/bench-results/$_svc.log" "$BENCH_DIR/bench-results/$_svc.log.tmp"
done

COUNT="${COUNT:-30}"
FIXTURE_KIND="${E2E_FIXTURE_KIND:-synthetic-v2}"
FIXTURE_TENANT_COUNT="${FIXTURE_TENANT_COUNT:-1000}"
SEED="${SEED:-42}"
BASELINE_GLOB="${BASELINE_GLOB:-}"  # e.g. for customer-anon to compare against synthetic-v2
GATE_THRESHOLD_PCT="${GATE_THRESHOLD_PCT:-30}"

cd "$BENCH_DIR"

echo "[bench-e2e] fixture_kind=$FIXTURE_KIND, tenants=$FIXTURE_TENANT_COUNT, runs=$COUNT, seed=$SEED"

# ---------------------------------------------------------------------------
# Step 1: ensure fixture for the chosen kind exists.
# ---------------------------------------------------------------------------
FIXTURE_SOURCE_DIR="fixture/$FIXTURE_KIND/conf.d"
# Count tenant YAMLs only (NOT _defaults.yaml). The synthetic trees are wholly
# generated and gitignored; nothing under them is tracked since #1443, so on a
# fresh checkout the directory does not exist and the count is 0.
# ⛔ Guard the directory, do not lean on `2>/dev/null`: under `set -o pipefail`
# a `find` on a missing path fails the whole pipeline, the assignment fails, and
# `set -e` ends the script right after the banner with no message.
# tests/ops/test_bench_e2e_run_fresh_checkout.py pins it.
TENANT_FILE_COUNT=0
if [[ -d "$FIXTURE_SOURCE_DIR" ]]; then
    TENANT_FILE_COUNT=$(find "$FIXTURE_SOURCE_DIR" -name "*.yaml" -not -name "_defaults.yaml" | wc -l)
fi
if [[ "$TENANT_FILE_COUNT" -eq 0 ]]; then
    if [[ "$FIXTURE_KIND" == "customer-anon" ]]; then
        echo "[bench-e2e] ERROR: customer-anon fixture not present in $FIXTURE_SOURCE_DIR"
        echo "[bench-e2e] See fixture/customer-anon/README.md for sample arrival protocol"
        exit 1
    fi
    layout_arg="hierarchical"
    if [[ "$FIXTURE_KIND" == "synthetic-v2" ]]; then
        layout_arg="synthetic-v2"
    fi
    # generate_tenant_fixture.py refuses to write into a non-empty dir
    # (sane guard against accidental clobber). A tenant-less dir can still
    # hold a leftover `_defaults.yaml` from an interrupted run, so clear it
    # before invoking the generator; `--with-defaults` writes it afresh.
    #
    # `--extra-defaults bench_trigger=50` (v2.8.0 Phase B Track A A6,
    # replaces the post-staging inline-Python YAML rewrite, cycle-3 RCA)
    # registers the bench harness's actual-vs-threshold metric directly
    # in the generated root _defaults.yaml. Without this key, bench-run-N
    # tenants' overrides would be rejected as `unknown key not in
    # defaults` and T3/T4 anchors would never advance.
    echo "[bench-e2e] fixture has no tenants — clearing + generating $FIXTURE_KIND ($FIXTURE_TENANT_COUNT tenants, seed=$SEED)..."
    rm -rf "$FIXTURE_SOURCE_DIR"
    python3 "$REPO_ROOT/scripts/tools/dx/generate_tenant_fixture.py" \
        --layout "$layout_arg" \
        --count "$FIXTURE_TENANT_COUNT" \
        --with-defaults \
        --output "$FIXTURE_SOURCE_DIR" \
        --seed "$SEED" \
        --extra-defaults bench_trigger=50
fi

# ---------------------------------------------------------------------------
# Step 2: stage fixture into active/ + register bench_trigger metric.
# ---------------------------------------------------------------------------
echo "[bench-e2e] staging fixture into fixture/active/conf.d/"
rm -rf fixture/active/conf.d
mkdir -p fixture/active/conf.d
cp -r "$FIXTURE_SOURCE_DIR/." fixture/active/conf.d/
# The exporter reads this tree as another uid (distroless 65532) through the
# compose mount, and `cp -r` keeps each file's mode: da-guard writes conf.d
# files 0644 (#3535), but a file an earlier version wrote 0600 keeps that mode
# until its text changes, and a hand-curated source tree may hold any mode.
# Without this the exporter skips every unreadable tenant file with only a
# log WARN. The fixture is synthetic, nothing secret. (inject_default_key
# below writes 0644 itself, 0755 only for a file that had the owner's
# execute bit: a conf.d file is a repo artifact, #3981.)
chmod -R a+rX fixture/active/conf.d

# Register `bench_trigger` in the active root _defaults.yaml — the
# synthetic-v* generator only knows DB-domain metrics (mysql_*, pg_*,
# etc.), but our bench-run-{i} tenants override `bench_trigger`. Without
# a default entry the exporter reads no row for the override (lists
# key="bench_trigger" reason=unconsumed) and never emits user_threshold{
# metric="bench_trigger"} → alert rule never matches → driver T3/T4
# poll forever (60s × 4 polls × 31 runs = workflow timeout territory).
#
# v2.8.0 Phase B Track A A6: when the generator ran above with
# `--extra-defaults bench_trigger=50`, this step is idempotent (the
# `if "bench_trigger:" in text: skipping` branch fires). It remains as
# a guard for the OTHER path — pre-existing fixtures (customer-anon or
# previously-generated trees) where the generator was never invoked
# and the orchestrator is still responsible for the registration.
#
# Diagnosed via partial artifact from cancelled run #24944542524:
# per-run-*.json showed T1+T2 advance correctly (PR #86 fix worked) but
# T3=0, T4=0 → alert never fired → metric absent from Prometheus.
#
# `_defaults.yaml` lives at root of conf.d/ (root scope per ADR-201).
# Append `bench_trigger: 50` if the file already exists; else create it.
# Value 50 is below driver fire-phase actual=200 (alert fires) and
# above driver resolve-phase actual=50 (alert resolves) … wait, no:
# resolve sets actual=50 which is NOT > 50, so alert resolves correctly.
# Setting default to 50 means bench-run-N tenants without explicit
# override would also have threshold 50 — irrelevant since each tenant
# config sets its own override before driver pushes actual.
DEFAULTS_FILE="fixture/active/conf.d/_defaults.yaml"
# Helper handles the three cases (existing-with-key / existing-without-key /
# missing-file) and is idempotent — re-running this orchestrator after a
# successful generator run is a no-op (key already present).
python3 "$REPO_ROOT/scripts/ops/inject_default_key.py" \
    "$DEFAULTS_FILE" \
    bench_trigger \
    50

# ---------------------------------------------------------------------------
# Step 3: pre-create bench-run-{0..COUNT} placeholder tenants.
#
# Sentinel value (bench_trigger: "1") differs from what driver.py writes
# during the fire phase (bench_trigger: "100"). This guarantees the
# first fire-phase fixture write produces a real content-hash diff so
# `diffAndReload` actually triggers and `last_reload_complete_unixtime_
# seconds` advances → driver's T2 poll succeeds.
#
# History: first CI run (24937326270) wrote "100" here AND in the
# driver, producing identical bytes. Watcher saw mtime change, scan
# computed identical hash, no reload triggered → driver polled T2
# until timeout (60s) for every run, taking ~5 min/run × 6 runs before
# 30-min workflow timeout cancelled. Per-run-*.json all showed
# `T2_unix_ns: 0, stage_ab_skipped: true` for fire phase, the
# diagnostic that pinpointed the bug.
echo "[bench-e2e] pre-creating $((COUNT + 1)) bench-run-* placeholder tenants (sentinel value differs from driver write)"
for i in $(seq 0 "$COUNT"); do
    cat > "fixture/active/conf.d/bench-run-${i}.yaml" <<EOF
tenants:
  bench-run-${i}:
    bench_trigger: "1"
EOF
done

# ---------------------------------------------------------------------------
# Step 4: run compose stack until driver exits.
# ---------------------------------------------------------------------------
mkdir -p bench-results
echo "[bench-e2e] launching docker-compose (driver runs $((COUNT + 1)) cycles)..."
_stack_started=1
COUNT="$COUNT" E2E_FIXTURE_KIND="$FIXTURE_KIND" \
    docker compose up --build --abort-on-container-exit driver

# Driver exit code propagates via --abort-on-container-exit.
# If we get here, it succeeded.

# ---------------------------------------------------------------------------
# Step 5: aggregate.
# ---------------------------------------------------------------------------
echo "[bench-e2e] aggregating per-run JSONs..."
agg_args=(--results-dir bench-results --gate-threshold-pct "$GATE_THRESHOLD_PCT")
if [[ -n "$BASELINE_GLOB" ]]; then
    agg_args+=(--baseline-glob "$BASELINE_GLOB")
fi
python3 aggregate.py "${agg_args[@]}"

# ---------------------------------------------------------------------------
# Step 6: cleanup. Mark done so the EXIT trap doesn't double-down.
# ---------------------------------------------------------------------------
echo "[bench-e2e] tearing down stack..."
_save_logs
docker compose down -v
_cleanup_done=1

echo "[bench-e2e] done. Aggregate JSON in $BENCH_DIR/bench-results/"
