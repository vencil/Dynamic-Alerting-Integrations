#!/bin/bash
# ============================================================
# benchmark.sh — 自動化效能基準測試
# Usage: ./scripts/benchmark.sh [--json] [--under-load [--tenants N]] [--scaling-curve]
#        [--routing-bench [--tenants N]] [--alertmanager-bench] [--reload-bench]
#
# Modes:
#   (default)          Idle-state benchmark — collect current cluster metrics
#   --under-load       Roll out CONFDIR plus N synthetic tenants (ADR-207
#                      shards, helm upgrade), measure perf, roll CONFDIR back.
#                      Includes scrape duration, inject-to-series latency
#                      (JSON: reload_latency_s), memory delta
#   --tenants N        Number of synthetic tenants (default: 100, max: 2000)
#   --scaling-curve    Measure rule evaluation time with every Rule Pack, then
#                      with 3 and with 6 of them removed
#   --routing-bench    Route generation scaling — scaffold N tenants, measure
#                      generate_alertmanager_routes.py wall time + output size
#   --alertmanager-bench  Alertmanager notification latency under load — measure
#                         route matching + inhibit rule evaluation overhead
#   --reload-bench     Alertmanager config reload E2E latency — ConfigMap patch
#                      → config-reloader detect → /-/reload → new routes active
# ============================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "${SCRIPT_DIR}/_lib.sh"

# The exporter's scrape job and namespace: the Prometheus `job` label is its
# Service name, and `namespace` is where bench_synth_tenants.py's inject
# rewrites the Deployment (its NAMESPACE; tests/ops/test_benchmark_synth_seen.py
# holds the two equal).
EXPORTER_JOB="threshold-exporter"
EXPORTER_NS="monitoring"

# --- Options ---
JSON_MODE=false
UNDER_LOAD=false
SCALING_CURVE=false
ROUTING_BENCH=false
ALERTMANAGER_BENCH=false
RELOAD_BENCH=false
SYNTH_TENANTS=100
while [[ $# -gt 0 ]]; do
  case "$1" in
    --json) JSON_MODE=true; shift ;;
    --under-load) UNDER_LOAD=true; shift ;;
    --scaling-curve) SCALING_CURVE=true; shift ;;
    --routing-bench) ROUTING_BENCH=true; shift ;;
    --alertmanager-bench) ALERTMANAGER_BENCH=true; shift ;;
    --reload-bench) RELOAD_BENCH=true; shift ;;
    --tenants) SYNTH_TENANTS="${2:-100}"; shift 2 ;;
    *) shift ;;
  esac
done
# No leading 0: bash arithmetic would read `010` as octal 8.
if ! [[ "${SYNTH_TENANTS}" =~ ^[1-9][0-9]*$ ]]; then
  err "--tenants must be a whole number >= 1 without leading zeros (got: ${SYNTH_TENANTS})"
  exit 1
fi

# --- Cleanup ---
PF_PID=""
AM_PF_PID=""
cleanup() {
  [[ -n "${PF_PID}" ]] && kill "${PF_PID}" 2>/dev/null || true
  [[ -n "${AM_PF_PID}" ]] && kill "${AM_PF_PID}" 2>/dev/null || true
  kill_port 9090
  kill_port 9093
}
trap cleanup EXIT

# --- Preflight ---
preflight_check
ensure_kubeconfig

# --- Port-forward to Prometheus ---
kill_port 9090
sleep 1

# Forward 9090 to the running Prometheus pod and wait for it. Called again after
# a restart: a port-forward is bound to the pod it was opened on.
connect_prometheus() {
  [[ -n "${PF_PID}" ]] && kill "${PF_PID}" 2>/dev/null || true
  PF_PID=""
  local pod
  for _ in $(seq 1 30); do
    # A pod being deleted still answers "Running": take one that is not.
    pod=$(kubectl get pods -n monitoring -l app=prometheus \
      -o go-template='{{range .items}}{{if not .metadata.deletionTimestamp}}{{.metadata.name}}{{"\n"}}{{end}}{{end}}' \
      2>/dev/null | head -1 || true)
    if [[ -n "${pod}" ]] && kubectl wait -n monitoring --for=condition=Ready "pod/${pod}" --timeout=10s >/dev/null 2>&1; then
      kubectl port-forward -n monitoring "pod/${pod}" 9090:9090 &>/dev/null &
      PF_PID=$!
      for _ in $(seq 1 5); do
        curl -sf -o /dev/null http://localhost:9090/-/ready 2>/dev/null && return 0
        sleep 1
      done
      kill "${PF_PID}" 2>/dev/null || true
      PF_PID=""
    fi
    sleep 2
  done
  return 1
}

if ! connect_prometheus; then
  err "Prometheus not reachable. Is the cluster running? (make setup)"
  exit 1
fi

# ============================================================
# Query helper
# ============================================================
prom_query() {
  local query="$1"
  curl -sf http://localhost:9090/api/v1/query \
    --data-urlencode "query=${query}" 2>/dev/null
}

# The query behind prom_synth_seen: per tenant, whether the injected exporter
# has a user_threshold sample of a synth-NNNN tenant scraped after SINCE_NS
# (epoch nanoseconds, as `date +%s%N` prints them). Compared to the fraction
# of a second: a sample scraped earlier in the second the inject started is
# not this run's. Only the exporter's own job and namespace count: another
# target serving a tenant of the same name is not the one the inject rewrote.
synth_seen_query() {
  local since_ns="$1"
  [[ "${since_ns}" =~ ^[0-9]{19}$ ]] || { echo "synth_seen_query: not epoch nanoseconds: ${since_ns}" >&2; return 2; }
  printf 'count by (tenant) (timestamp(user_threshold{job="%s", namespace="%s", tenant=~"synth-[0-9]{4}"}) > %s.%s)' \
    "${EXPORTER_JOB}" "${EXPORTER_NS}" "${since_ns:0:10}" "${since_ns:10}"
}

# How many of synth-0000 .. synth-(N-1) have a sample scraped after SINCE_NS
# (synth_seen_query): this run's tenants, by name, from this rollout. A series
# of an earlier target can stay selectable until its stale marker is written;
# its samples are older than SINCE_NS. Prometheus' clock is compared with this
# host's (the same machine on a kind cluster).
prom_synth_seen() {
  local n="$1" since_ns="$2" query result
  query=$(synth_seen_query "${since_ns}") || { echo 0; return; }
  result=$(prom_query "${query}" \
    | python3 -c "
import sys, json
try:
  got = {r['metric'].get('tenant') for r in json.load(sys.stdin)['data']['result']}
  print(len(got & {f'synth-{i:04d}' for i in range(${n})}))
except Exception: print(0)
" 2>/dev/null) || result=0
  echo "${result:-0}"
}

# Extract single scalar value from instant query
prom_scalar() {
  local query="$1" default="${2:-0}"
  local result
  result=$(prom_query "${query}" | python3 -c "
import sys, json
try:
  r = json.load(sys.stdin)['data']['result']
  print(float(r[0]['value'][1]) if r else '${default}')
except: print('${default}')
" 2>/dev/null) || result="${default}"
  echo "${result}"
}

# Extract count of result vector
prom_count() {
  local query="$1" default="${2:-0}"
  local result
  result=$(prom_query "${query}" | python3 -c "
import sys, json
try:
  r = json.load(sys.stdin)['data']['result']
  print(len(r))
except: print('${default}')
" 2>/dev/null) || result="${default}"
  echo "${result}"
}

# ============================================================
# Collect metrics
# ============================================================
DATE=$(date '+%Y-%m-%d %H:%M:%S')

# --- Rule Evaluation ---
TOTAL_RULES=$(prom_scalar 'sum(prometheus_rule_group_rules)')
RULE_GROUPS=$(prom_scalar 'count(prometheus_rule_group_rules)')
EVAL_TIME_S=$(prom_scalar 'sum(prometheus_rule_group_last_duration_seconds)')
EVAL_TIME_MS=$(python3 -c "print(f'{float(${EVAL_TIME_S})*1000:.1f}')" 2>/dev/null || echo "N/A")
P50_S=$(prom_scalar 'avg(prometheus_rule_group_duration_seconds{quantile="0.5"})' '0')
P50_MS=$(python3 -c "print(f'{float(${P50_S})*1000:.2f}')" 2>/dev/null || echo "N/A")
P99_S=$(prom_scalar 'avg(prometheus_rule_group_duration_seconds{quantile="0.99"})' '0')
P99_MS=$(python3 -c "print(f'{float(${P99_S})*1000:.2f}')" 2>/dev/null || echo "N/A")

# --- Resource Usage ---
PROM_CPU=$(prom_scalar 'rate(process_cpu_seconds_total{job="prometheus"}[5m])' '0')
PROM_CPU_FMT=$(python3 -c "print(f'{float(${PROM_CPU}):.3f}')" 2>/dev/null || echo "N/A")
PROM_MEM_B=$(prom_scalar 'process_resident_memory_bytes{job="prometheus"}' '0')
PROM_MEM_MB=$(python3 -c "print(f'{float(${PROM_MEM_B})/1024/1024:.1f}')" 2>/dev/null || echo "N/A")

# threshold-exporter memory — cascade: container cAdvisor → Go heap alloc
EXPORTER_MEM_SOURCE="RSS"
EXPORTER_MEM_JSON=$(prom_query 'container_memory_working_set_bytes{container="threshold-exporter"}' | python3 -c "
import sys, json
try:
  r = json.load(sys.stdin)['data']['result']
  pods = [{'pod': i['metric'].get('pod','?'), 'mb': round(float(i['value'][1])/1024/1024,1)} for i in r]
  print(json.dumps(pods) if pods else '[]')
except: print('[]')
" 2>/dev/null || echo "[]")
if [[ "${EXPORTER_MEM_JSON}" == "[]" ]]; then
  EXPORTER_MEM_SOURCE="heap"
  EXPORTER_MEM_JSON=$(prom_query "go_memstats_alloc_bytes{job=\"${EXPORTER_JOB}\"}" | python3 -c "
import sys, json
try:
  r = json.load(sys.stdin)['data']['result']
  pods = [{'pod': i['metric'].get('instance','?'), 'mb': round(float(i['value'][1])/1024/1024,1)} for i in r]
  print(json.dumps(pods) if pods else '[]')
except: print('[]')
" 2>/dev/null || echo "[]")
fi

EXPORTER_MEM_DISPLAY=$(python3 -c "
import json
pods = json.loads('${EXPORTER_MEM_JSON}')
if pods:
  print(' + '.join(f\"{p['mb']}MB\" for p in pods))
else:
  print('N/A')
" 2>/dev/null || echo "N/A")

# --- Storage & Cardinality ---
# TSDB storage = head chunks + WAL
TSDB_HEAD_B=$(prom_scalar 'prometheus_tsdb_head_chunks_storage_size_bytes' '0')
TSDB_WAL_B=$(prom_scalar 'prometheus_tsdb_wal_storage_size_bytes' '0')
TSDB_SIZE_B=$(python3 -c "print(float(${TSDB_HEAD_B}) + float(${TSDB_WAL_B}))" 2>/dev/null || echo "0")
TSDB_SIZE_MB=$(python3 -c "print(f'{float(${TSDB_SIZE_B})/1024/1024:.1f}')" 2>/dev/null || echo "N/A")

ACTIVE_SERIES=$(prom_scalar 'prometheus_tsdb_head_series' '0')
ACTIVE_SERIES_FMT=$(python3 -c "print(f'{int(float(${ACTIVE_SERIES})):,}')" 2>/dev/null || echo "N/A")

UT_SERIES=$(prom_count 'user_threshold' '0')
TENANTS=$(prom_scalar 'count(count by(tenant)(user_threshold))' '0')
TENANTS_INT=$(python3 -c "print(int(float(${TENANTS})))" 2>/dev/null || echo "0")

# --- Scrape Duration ---
SCRAPE_DUR_S=$(prom_scalar "scrape_duration_seconds{job=\"${EXPORTER_JOB}\"}" '0')
SCRAPE_DUR_MS=$(python3 -c "print(f'{float(${SCRAPE_DUR_S})*1000:.1f}')" 2>/dev/null || echo "N/A")

# --- Scaling Estimate (100 tenants) ---
UT_PER_TENANT=0
if [[ "${TENANTS_INT}" -gt 0 ]]; then
  UT_PER_TENANT=$(python3 -c "print(int(${UT_SERIES} / ${TENANTS_INT}))" 2>/dev/null || echo "0")
fi
EST_UT_100=$(python3 -c "print(${UT_PER_TENANT} * 100)" 2>/dev/null || echo "0")
EST_SERIES_100=$(python3 -c "
base = int(float(${ACTIVE_SERIES})) - ${UT_SERIES}
est = base + ${EST_UT_100}
print(f'{est:,}')
" 2>/dev/null || echo "N/A")
EST_MEM_DELTA_MB=$(python3 -c "
# ~2KB per series (Prometheus rule of thumb)
delta_series = ${EST_UT_100} - ${UT_SERIES}
print(f'{delta_series * 2 / 1024:.0f}')
" 2>/dev/null || echo "N/A")

# ============================================================
# Under-Load Mode: synthetic tenants + metric collection
# ============================================================
UL_STATUS="skipped"
UL_TENANTS_INJECTED=0
UL_MEM_BEFORE_MB="N/A"
UL_MEM_AFTER_MB="N/A"
UL_MEM_DELTA_MB="N/A"
UL_SCRAPE_DUR_MS="N/A"
UL_RELOAD_LATENCY_S="N/A"
UL_EVAL_TIME_MS="N/A"
UL_UT_SERIES_AFTER=0
UL_ACTIVE_SERIES_AFTER=0

if [[ "${UNDER_LOAD}" == true ]]; then
  # Validate tenant count
  if [[ "${SYNTH_TENANTS}" -gt 2000 ]]; then
    warn "Capping synthetic tenants to 2000 (requested: ${SYNTH_TENANTS})"
    SYNTH_TENANTS=2000
  fi

  log "Under-load mode: generating ${SYNTH_TENANTS} synthetic tenants..."

  # --- Snapshot: before ---
  UL_MEM_BEFORE_B=$(prom_scalar 'process_resident_memory_bytes{job="prometheus"}' '0')
  UL_MEM_BEFORE_MB=$(python3 -c "print(f'{float(${UL_MEM_BEFORE_B})/1024/1024:.1f}')" 2>/dev/null || echo "N/A")

  # --- Inject synthetic tenants: one `synth-NNNN.yaml` per tenant, added to a
  # copy of CONFDIR (the tree the cluster runs: make exports the one
  # `make component-deploy` deployed), split into ADR-207 shards and rolled
  # out with helm. Refused unless the live Deployment mounts exactly CONFDIR's
  # shards. Cleanup redeploys CONFDIR's shards.
  BENCH_SYNTH="${SCRIPT_DIR}/ops/bench_synth_tenants.py"
  BENCH_CONFDIR="${CONFDIR:-${SCRIPT_DIR}/../components/threshold-exporter/config/conf.d}"
  SYNTH_DIR=$(mktemp -d)
  SYNTH_STATE="${SYNTH_DIR}/state.json"
  # pending → ok | failed. A failed cleanup is not run again (the EXIT trap
  # does not start a second 5-minute rollout) and keeps answering 1, so the
  # trap does not delete SYNTH_DIR: the state file is the retry's input.
  SYNTH_CLEANUP=pending
  synth_cleanup() {
    [[ "${SYNTH_CLEANUP}" == ok ]] && return 0
    [[ "${SYNTH_CLEANUP}" == failed ]] && return 1
    [[ -s "${SYNTH_STATE}" ]] || return 0
    if python3 "${BENCH_SYNTH}" cleanup --state-file "${SYNTH_STATE}"; then
      SYNTH_CLEANUP=ok
      return 0
    fi
    SYNTH_CLEANUP=failed
    err "Synthetic tenant cleanup FAILED — the exporter may still serve the synthetic tenants; ${SYNTH_STATE} records the original shards (kept for you). Retry with: python3 ${BENCH_SYNTH} cleanup --state-file ${SYNTH_STATE} (an interrupted helm leaves the release pending-upgrade: helm rollback threshold-exporter -n monitoring first). A retry cannot help when the cleanup above said the Deployment mounts neither the injected nor the original shards: something was deployed since; delete the shards it lists by hand"
    return 1
  }
  # ⚠️ NOT GUARDED: no test runs this trap wiring or the cleanup `exit 1` below.
  trap 'if synth_cleanup; then rm -rf "${SYNTH_DIR}"; fi; cleanup' EXIT

  RELOAD_START=$(date +%s%N)
  python3 "${BENCH_SYNTH}" inject --config-dir "${BENCH_CONFDIR}" \
    --tenants "${SYNTH_TENANTS}" --state-file "${SYNTH_STATE}"

  # --- Wait for the new exporter pods' series (the rollout above waited for
  # the pods to be ready; this waits for Prometheus to scrape them). Done when
  # each of this run's synthetic tenants, by name, has a sample scraped after
  # the inject started (prom_synth_seen) ---
  info "Waiting for the synthetic tenants' series (up to 90s)..."
  RELOAD_OK=false
  for i in $(seq 1 30); do
    SEEN_SYNTH=$(prom_synth_seen "${SYNTH_TENANTS}" "${RELOAD_START}")
    if [[ "${SEEN_SYNTH}" -ge "${SYNTH_TENANTS}" ]] 2>/dev/null; then
      RELOAD_OK=true
      break
    fi
    sleep 3
  done

  if [[ "${RELOAD_OK}" == true ]]; then
    RELOAD_END=$(date +%s%N)
    UL_RELOAD_LATENCY_S=$(python3 -c "print(f'{(${RELOAD_END} - ${RELOAD_START}) / 1e9:.1f}')" 2>/dev/null || echo "N/A")
    log "Synthetic tenant series seen ${UL_RELOAD_LATENCY_S}s after the inject started"
  else
    UL_RELOAD_LATENCY_S="N/A"  # not measured: JSON reload_latency_s is null
    warn "Only ${SEEN_SYNTH:-0} of ${SYNTH_TENANTS} synthetic tenants have series after 90s — latency not measured; collecting the other metrics anyway"
  fi

  UL_TENANTS_INJECTED=${SYNTH_TENANTS}

  # --- Wait for Prometheus to scrape new metrics (2 cycles) ---
  sleep 35

  # --- Snapshot: after ---
  UL_MEM_AFTER_B=$(prom_scalar 'process_resident_memory_bytes{job="prometheus"}' '0')
  UL_MEM_AFTER_MB=$(python3 -c "print(f'{float(${UL_MEM_AFTER_B})/1024/1024:.1f}')" 2>/dev/null || echo "N/A")
  UL_MEM_DELTA_MB=$(python3 -c "print(f'{(float(${UL_MEM_AFTER_B}) - float(${UL_MEM_BEFORE_B}))/1024/1024:.1f}')" 2>/dev/null || echo "N/A")

  UL_SCRAPE_DUR_S=$(prom_scalar "scrape_duration_seconds{job=\"${EXPORTER_JOB}\"}" '0')
  UL_SCRAPE_DUR_MS=$(python3 -c "print(f'{float(${UL_SCRAPE_DUR_S})*1000:.1f}')" 2>/dev/null || echo "N/A")

  UL_UT_SERIES_AFTER=$(prom_count 'user_threshold' '0')
  UL_ACTIVE_SERIES_AFTER=$(prom_scalar 'prometheus_tsdb_head_series' '0')

  UL_EVAL_TIME_S=$(prom_scalar 'sum(prometheus_rule_group_last_duration_seconds)')
  UL_EVAL_TIME_MS=$(python3 -c "print(f'{float(${UL_EVAL_TIME_S})*1000:.1f}')" 2>/dev/null || echo "N/A")

  # --- Cleanup: redeploy CONFDIR's shards, delete the synthetic ones ---
  info "Cleaning up synthetic tenants..."
  if ! synth_cleanup; then
    exit 1
  fi
  rm -rf "${SYNTH_DIR}"

  UL_STATUS="completed"
  log "Under-load benchmark complete."
fi

# ============================================================
# Scaling Curve Mode: measure eval time with every Rule Pack, then with fewer
# ============================================================
SC_STATUS="skipped"
SC_DATA=""

if [[ "${SCALING_CURVE}" == true ]]; then
  log "Scaling curve mode: measuring rule evaluation with every Rule Pack, then with fewer..."

  # What each step removes; every other pack stays loaded in all three points.
  # The pack count a point is labelled with is read from Prometheus when it
  # is measured, never written here.
  STEP1_CMS="prometheus-rules-oracle prometheus-rules-db2 prometheus-rules-clickhouse"
  STEP2_CMS="prometheus-rules-redis prometheus-rules-mongodb prometheus-rules-elasticsearch"
  # #3471: which files are the rules ConfigMaps (restored at the end) is the
  # one declaration (_lib_consumer_read.CONFIGMAP_RULES), not a glob of this
  # script's own. ⛔ Listed HERE, before anything is deleted: a listing that
  # fails after the first delete would leave the cluster half torn down. An
  # undeclared YAML (or two files of one pack) stops the run, named, rc 2.
  RULE_CM_FILES=$(python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import _lib_consumer_read as c
try:
    files = c.CONFIGMAP_RULES.files_under(sys.argv[2])
except c.ConsumerReadError as e:
    print("ERROR: cannot list the rules ConfigMaps: " + c.error_text(e), file=sys.stderr)
    sys.exit(2)
for f in files:
    print(f)
' "${SCRIPT_DIR}/tools" "${SCRIPT_DIR}/..") || exit 2

  # A rule_group label is <file>;<group>, and a pack's files are
  # <pack>-recording.yml and <pack>-alert.yml.
  PACKS_QUERY='count(count by(pack) (label_replace(prometheus_rule_group_rules, "pack", "$1", "rule_group", ".*/(.+)-(?:recording|alert)[.]yml;.*")))'

  # --- Measure with every pack loaded ---
  sleep 20  # ensure stable eval metrics
  SC_ALL_PACKS=$(prom_scalar "${PACKS_QUERY}" N/A)
  SC_ALL_GROUPS=$(prom_scalar 'count(prometheus_rule_group_rules)' N/A)
  SC_ALL_RULES=$(prom_scalar 'sum(prometheus_rule_group_rules)' N/A)
  SC_ALL_EVAL_S=$(prom_scalar 'sum(prometheus_rule_group_last_duration_seconds)' N/A)
  SC_ALL_EVAL_MS=$(python3 -c "print(f'{float(${SC_ALL_EVAL_S})*1000:.1f}')" 2>/dev/null || echo "N/A")

  # --- Remove the first three → measure ---
  info "Removing oracle, db2, clickhouse..."
  for cm in ${STEP1_CMS}; do
    kubectl delete configmap "${cm}" -n monitoring --ignore-not-found >/dev/null 2>&1
  done
  # Trigger Prometheus config reload
  kubectl delete pod -l app=prometheus -n monitoring --wait=false >/dev/null 2>&1 || true
  SC_CONNECTED=true
  connect_prometheus || SC_CONNECTED=false
  sleep 45  # 2 eval cycles

  SC_MID_PACKS=$(prom_scalar "${PACKS_QUERY}" N/A)
  SC_MID_GROUPS=$(prom_scalar 'count(prometheus_rule_group_rules)' N/A)
  SC_MID_RULES=$(prom_scalar 'sum(prometheus_rule_group_rules)' N/A)
  SC_MID_EVAL_S=$(prom_scalar 'sum(prometheus_rule_group_last_duration_seconds)' N/A)
  SC_MID_EVAL_MS=$(python3 -c "print(f'{float(${SC_MID_EVAL_S})*1000:.1f}')" 2>/dev/null || echo "N/A")

  # --- Remove three more → measure ---
  info "Removing redis, mongodb, elasticsearch..."
  for cm in ${STEP2_CMS}; do
    kubectl delete configmap "${cm}" -n monitoring --ignore-not-found >/dev/null 2>&1
  done
  kubectl delete pod -l app=prometheus -n monitoring --wait=false >/dev/null 2>&1 || true
  connect_prometheus || SC_CONNECTED=false
  sleep 45

  SC_LOW_PACKS=$(prom_scalar "${PACKS_QUERY}" N/A)
  SC_LOW_GROUPS=$(prom_scalar 'count(prometheus_rule_group_rules)' N/A)
  SC_LOW_RULES=$(prom_scalar 'sum(prometheus_rule_group_rules)' N/A)
  SC_LOW_EVAL_S=$(prom_scalar 'sum(prometheus_rule_group_last_duration_seconds)' N/A)
  SC_LOW_EVAL_MS=$(python3 -c "print(f'{float(${SC_LOW_EVAL_S})*1000:.1f}')" 2>/dev/null || echo "N/A")

  # --- Restore all Rule Packs ---
  info "Restoring all Rule Pack ConfigMaps..."
  # The files listed before the first delete (RULE_CM_FILES, above).
  while IFS= read -r f; do
    [ -n "${f}" ] || continue
    kubectl apply -f "${f}" -n monitoring >/dev/null 2>&1
  done <<< "${RULE_CM_FILES}"
  kubectl delete pod -l app=prometheus -n monitoring --wait=false >/dev/null 2>&1 || true
  connect_prometheus || SC_CONNECTED=false
  sleep 30
  log "Rule Packs restored."

  SC_STATUS="completed"
  SC_DATA=$(python3 -c "
import json
data = [
    {'rule_packs': int(float('${SC_LOW_PACKS}')), 'rule_groups': int(float('${SC_LOW_GROUPS}')), 'total_rules': int(float('${SC_LOW_RULES}')), 'eval_time_ms': float('${SC_LOW_EVAL_MS}') if '${SC_LOW_EVAL_MS}' != 'N/A' else None},
    {'rule_packs': int(float('${SC_MID_PACKS}')), 'rule_groups': int(float('${SC_MID_GROUPS}')), 'total_rules': int(float('${SC_MID_RULES}')), 'eval_time_ms': float('${SC_MID_EVAL_MS}') if '${SC_MID_EVAL_MS}' != 'N/A' else None},
    {'rule_packs': int(float('${SC_ALL_PACKS}')), 'rule_groups': int(float('${SC_ALL_GROUPS}')), 'total_rules': int(float('${SC_ALL_RULES}')), 'eval_time_ms': float('${SC_ALL_EVAL_MS}') if '${SC_ALL_EVAL_MS}' != 'N/A' else None}
]
print(json.dumps(data))
" 2>/dev/null || echo "[]")

  if [[ "${SC_CONNECTED}" != true ]]; then
    warn "Prometheus did not come back after a restart: the scaling curve is not measured."
    SC_STATUS="failed"
    SC_DATA="[]"
  elif [[ "${SC_DATA}" == "[]" || "${SC_DATA}" == *null* ]]; then
    # A query with no answer is N/A (above), never 0.
    warn "A Prometheus query had no answer: the scaling curve is not measured."
    SC_STATUS="failed"
    SC_DATA="[]"
  fi
  log "Scaling curve benchmark complete."
fi

# ============================================================
# Routing Bench: scaffold N synthetic tenants → generate routes
# ============================================================
RB_STATUS="skipped"
RB_DATA=""

if [[ "${ROUTING_BENCH}" == true ]]; then
  log "Routing bench: measuring route generation for 2/${SYNTH_TENANTS} tenants..."

  CONF_DIR="${SCRIPT_DIR}/../components/threshold-exporter/config/conf.d"
  TOOLS_DIR="${SCRIPT_DIR}/tools"
  # The route generator exits 2 without any of its Go readers: da-guard
  # (parse-tree, ADR-203), da-read and da-crdecode (the shipped platform
  # rules). Each is built from this checkout unless its DA_*_BINARY is set;
  # a failed build stops here by name.
  # shellcheck source=ops/_da_binaries.sh
  . "${SCRIPT_DIR}/ops/_da_binaries.sh"
  ensure_da_binary da-guard || exit 2
  ensure_da_binary da-read || exit 2
  ensure_da_binary da-crdecode || exit 2
  RB_TMPDIR=$(mktemp -d)
  trap "rm -rf ${RB_TMPDIR}; cleanup" EXIT

  RB_RESULTS=()
  for N_TENANTS in 2 10 50 ${SYNTH_TENANTS}; do
    # Deduplicate: skip if SYNTH_TENANTS is in {2,10,50}
    if [[ "${N_TENANTS}" -ne 2 && "${N_TENANTS}" -ne 10 && "${N_TENANTS}" -ne 50 && "${N_TENANTS}" -eq "${SYNTH_TENANTS}" ]] || \
       [[ "${N_TENANTS}" -eq 2 || "${N_TENANTS}" -eq 10 || "${N_TENANTS}" -eq 50 ]]; then

      RB_TENANT_DIR="${RB_TMPDIR}/conf-${N_TENANTS}"
      mkdir -p "${RB_TENANT_DIR}"

      # Copy defaults
      cp "${CONF_DIR}/_defaults.yaml" "${RB_TENANT_DIR}/"

      # Generate N synthetic tenant YAMLs with routing + severity_dedup
      python3 -c "
import yaml, os, stat
RECEIVER_TYPES = ['webhook', 'email', 'slack', 'teams', 'rocketchat', 'pagerduty']
for i in range(${N_TENANTS}):
    name = f'bench-{i:04d}'
    rtype = RECEIVER_TYPES[i % len(RECEIVER_TYPES)]
    tenant = {
        'mysql_connection_usage_percent': str(50 + i % 50),
        # threads-shaped 20-59 (see the synth-tenant generator note above; #1231)
        'mysql_threads_running': str(20 + i % 40),
        '_routing': {
            'receiver': {'type': rtype},
            'group_by': ['alertname', 'severity'],
            'group_wait': '30s',
            'group_interval': '5m',
            'repeat_interval': '4h',
        },
        '_severity_dedup': {'mysql': True},
    }
    # Add receiver-specific fields
    if rtype == 'webhook':
        tenant['_routing']['receiver']['url'] = f'https://hooks.bench.local/{name}'
    elif rtype == 'email':
        tenant['_routing']['receiver']['to'] = [f'{name}@bench.local']
        tenant['_routing']['receiver']['smarthost'] = 'smtp.bench.local:587'
    elif rtype in ('slack', 'teams', 'rocketchat'):
        tenant['_routing']['receiver']['url'] = f'https://{rtype}.bench.local/{name}'
    elif rtype == 'pagerduty':
        tenant['_routing']['receiver']['service_key'] = f'pk-bench-{i:04d}'

    # Add routing overrides for every 5th tenant
    if i % 5 == 0:
        tenant['_routing']['overrides'] = [
            {'alertname': 'MariaDBHighConnections', 'receiver': {'type': 'webhook', 'url': f'https://escalation.bench.local/{name}'}},
        ]

    data = {'tenants': {name: tenant}}
    path = '${RB_TENANT_DIR}/' + f'{name}.yaml'
    with open(path, 'w') as f:
        yaml.dump(data, f, default_flow_style=False)
    os.chmod(path, 0o600)
print(f'Generated ${N_TENANTS} tenant configs → ${RB_TENANT_DIR}/')
" 2>/dev/null

      # Measure route generation (5 rounds, report median)
      RB_TIMES=""
      RB_LINES=0
      RB_ROUTES=0
      RB_INHIBITS=0
      for round in $(seq 1 5); do
        RB_START=$(date +%s%N)
        RB_GEN_RC=0
        # #1211: the routing-fragment mode is gone; time the merge every
        # output mode runs (built-in base, then Alertmanager's loader, da-read,
        # on the result).
        RB_OUTPUT=$(python3 "${TOOLS_DIR}/ops/generate_alertmanager_routes.py" --config-dir "${RB_TENANT_DIR}" --output-alertmanager --dry-run 2>"${RB_TMPDIR}/gen.err") || RB_GEN_RC=$?
        RB_END=$(date +%s%N)
        # A failed run times nothing: report it instead of a duration and
        # zero routes that read like a measurement.
        if [[ "${RB_GEN_RC}" -ne 0 ]]; then
          err "route generator exited ${RB_GEN_RC} at N=${N_TENANTS}:"
          cat "${RB_TMPDIR}/gen.err" >&2
          exit 1
        fi
        RB_ELAPSED_MS=$(python3 -c "print(f'{(${RB_END} - ${RB_START}) / 1e6:.1f}')" 2>/dev/null || echo "0")
        RB_TIMES="${RB_TIMES} ${RB_ELAPSED_MS}"

        if [[ "${round}" -eq 1 ]]; then
          RB_LINES=$(echo "${RB_OUTPUT}" | wc -l)
          # Parse counts from summary line: "--- N route(s), M receiver(s), K inhibit rule(s) ---"
          summary_line=$(echo "${RB_OUTPUT}" | grep -E -- '--- [0-9]+ route' || echo "")
          if [[ -n "${summary_line}" ]]; then
            RB_ROUTES=$(echo "${summary_line}" | grep -oP '(\d+) route' | grep -oP '\d+')
            RB_INHIBITS=$(echo "${summary_line}" | grep -oP '(\d+) inhibit' | grep -oP '\d+')
          else
            RB_ROUTES=$(echo "${RB_OUTPUT}" | grep -c '  - matchers:' 2>/dev/null || echo "0")
            RB_INHIBITS=$(echo "${RB_OUTPUT}" | grep -c 'target_matchers:' 2>/dev/null || echo "0")
          fi
        fi
      done

      RB_MEDIAN=$(python3 -c "
vals = sorted([float(x) for x in '${RB_TIMES}'.split()])
n = len(vals)
print(f'{vals[n//2]:.1f}')
" 2>/dev/null || echo "N/A")

      RB_RESULTS+=("{\"tenants\": ${N_TENANTS}, \"wall_time_ms\": ${RB_MEDIAN}, \"output_lines\": ${RB_LINES}, \"routes\": ${RB_ROUTES}, \"inhibit_rules\": ${RB_INHIBITS}}")
      info "  N=${N_TENANTS}: ${RB_MEDIAN}ms, ${RB_LINES} lines, ${RB_ROUTES} routes, ${RB_INHIBITS} inhibit rules"
    fi
  done

  RB_DATA=$(python3 -c "
import json
items = [$(IFS=,; echo "${RB_RESULTS[*]}")]
print(json.dumps(items))
" 2>/dev/null || echo "[]")

  RB_STATUS="completed"
  log "Routing bench complete."
fi

# ============================================================
# Alertmanager Bench: notification latency + inhibit overhead
# ============================================================
AM_STATUS="skipped"
AM_NOTIFICATION_LATENCY_MS="N/A"
AM_ALERTS_RECEIVED=0
AM_NOTIFICATIONS_SENT=0
AM_INHIBITED=0
AM_ROUTE_MATCH_P99_MS="N/A"

if [[ "${ALERTMANAGER_BENCH}" == true ]]; then
  log "Alertmanager bench: measuring notification latency and inhibit overhead..."

  # Port-forward to Alertmanager
  kill_port 9093
  sleep 1
  AM_POD=$(kubectl get pods -n monitoring -l app=alertmanager -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)
  if [[ -z "${AM_POD}" ]]; then
    warn "Alertmanager pod not found, skipping alertmanager-bench"
  else
    kubectl port-forward -n monitoring "pod/${AM_POD}" 9093:9093 &>/dev/null &
    AM_PF_PID=$!

    # Wait for Alertmanager
    for i in $(seq 1 10); do
      curl -sf -o /dev/null http://localhost:9093/-/ready 2>/dev/null && break
      sleep 2
    done

    if curl -sf -o /dev/null http://localhost:9093/-/ready 2>/dev/null; then
      # Collect Alertmanager internal metrics via Prometheus
      # (Alertmanager metrics are scraped by Prometheus if configured,
      #  otherwise fall back to direct Alertmanager /metrics endpoint)

      # --- Notification latency ---
      AM_LATENCY_S=$(prom_scalar \
        'histogram_quantile(0.99, sum(rate(alertmanager_notification_latency_seconds_bucket[5m])) by (le))' '0')
      AM_NOTIFICATION_LATENCY_MS=$(python3 -c "
v = float('${AM_LATENCY_S}')
print(f'{v*1000:.1f}' if v > 0 else 'N/A')
" 2>/dev/null || echo "N/A")

      # --- Alerts received vs notifications sent ---
      AM_ALERTS_RECEIVED=$(prom_scalar \
        'sum(increase(alertmanager_alerts_received_total[5m]))' '0')
      AM_ALERTS_RECEIVED=$(python3 -c "print(int(float('${AM_ALERTS_RECEIVED}')))" 2>/dev/null || echo "0")

      AM_NOTIFICATIONS_SENT=$(prom_scalar \
        'sum(increase(alertmanager_notifications_total[5m]))' '0')
      AM_NOTIFICATIONS_SENT=$(python3 -c "print(int(float('${AM_NOTIFICATIONS_SENT}')))" 2>/dev/null || echo "0")

      AM_NOTIFICATIONS_FAILED=$(prom_scalar \
        'sum(increase(alertmanager_notifications_failed_total[5m]))' '0')
      AM_NOTIFICATIONS_FAILED=$(python3 -c "print(int(float('${AM_NOTIFICATIONS_FAILED}')))" 2>/dev/null || echo "0")

      # --- Inhibited alerts (from Alertmanager /api/v2/alerts) ---
      AM_INHIBITED=$(curl -sf http://localhost:9093/api/v2/alerts 2>/dev/null | python3 -c "
import sys, json
try:
    alerts = json.load(sys.stdin)
    print(sum(1 for a in alerts if a.get('status', {}).get('state') == 'suppressed'))
except: print(0)
" 2>/dev/null || echo "0")

      # --- Active inhibit rules count (from config) ---
      AM_INHIBIT_RULES=$(curl -sf http://localhost:9093/api/v2/status 2>/dev/null | python3 -c "
import sys, json
try:
    status = json.load(sys.stdin)
    cfg = status.get('config', {}).get('original', '')
    sys.path.insert(0, '${SCRIPT_DIR}/tools')
    from _lib_yaml_strict import strict_safe_load
    parsed = strict_safe_load(cfg)
    rules = parsed.get('inhibit_rules', [])
    print(len(rules))
except: print(0)
" 2>/dev/null || echo "0")

      # --- Alertmanager peer mesh info ---
      AM_CLUSTER_PEERS=$(prom_scalar 'alertmanager_cluster_members' '0')
      AM_CLUSTER_PEERS=$(python3 -c "print(int(float('${AM_CLUSTER_PEERS}')))" 2>/dev/null || echo "0")

      AM_STATUS="completed"
      log "Alertmanager bench complete."
    else
      warn "Alertmanager not reachable after 20s, skipping"
    fi
  fi
fi

# ============================================================
# Reload Bench: Alertmanager config reload E2E latency
# ============================================================
RL_STATUS="skipped"
RL_LATENCIES=""
RL_MEDIAN_MS="N/A"
RL_ROUNDS=5

if [[ "${RELOAD_BENCH}" == true ]]; then
  log "Reload bench: measuring Alertmanager config reload E2E latency (${RL_ROUNDS} rounds)..."

  # Port-forward to Alertmanager if not already
  if [[ -z "${AM_PF_PID}" ]]; then
    kill_port 9093
    sleep 1
    AM_POD=$(kubectl get pods -n monitoring -l app=alertmanager -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)
    if [[ -n "${AM_POD}" ]]; then
      kubectl port-forward -n monitoring "pod/${AM_POD}" 9093:9093 &>/dev/null &
      AM_PF_PID=$!
      for i in $(seq 1 10); do
        curl -sf -o /dev/null http://localhost:9093/-/ready 2>/dev/null && break
        sleep 2
      done
    fi
  fi

  if curl -sf -o /dev/null http://localhost:9093/-/ready 2>/dev/null; then
    CONF_DIR="${SCRIPT_DIR}/../components/threshold-exporter/config/conf.d"
    TOOLS_DIR="${SCRIPT_DIR}/tools"

    # Get current Alertmanager config reload timestamp
    RL_BASE_TS=$(prom_scalar 'alertmanager_config_last_reload_success_timestamp_seconds' '0')

    for round in $(seq 1 ${RL_ROUNDS}); do
      # Snapshot: last successful reload timestamp (from Alertmanager /metrics)
      RL_BEFORE_TS=$(curl -sf http://localhost:9093/metrics 2>/dev/null | \
        grep 'alertmanager_config_last_reload_success_timestamp_seconds' | \
        grep -oP '\d+\.?\d*$' || echo "0")

      # Touch ConfigMap to trigger reload — add a harmless annotation
      RL_PATCH_START=$(date +%s%N)
      kubectl annotate configmap alertmanager-config -n monitoring \
        "benchmark.reload-bench/round=${round}-$(date +%s)" --overwrite >/dev/null 2>&1

      # Trigger explicit reload via lifecycle API
      curl -sf -X POST http://localhost:9093/-/reload >/dev/null 2>&1

      # Poll for reload success (config-reloader sidecar or explicit reload)
      RL_RELOAD_OK=false
      for poll in $(seq 1 20); do
        RL_AFTER_TS=$(curl -sf http://localhost:9093/metrics 2>/dev/null | \
          grep 'alertmanager_config_last_reload_success_timestamp_seconds' | \
          grep -oP '\d+\.?\d*$' || echo "0")
        if python3 -c "exit(0 if float('${RL_AFTER_TS}') > float('${RL_BEFORE_TS}') else 1)" 2>/dev/null; then
          RL_RELOAD_OK=true
          break
        fi
        sleep 0.5
      done

      RL_PATCH_END=$(date +%s%N)
      if [[ "${RL_RELOAD_OK}" == true ]]; then
        RL_ELAPSED_MS=$(python3 -c "print(f'{(${RL_PATCH_END} - ${RL_PATCH_START}) / 1e6:.1f}')" 2>/dev/null || echo "N/A")
        RL_LATENCIES="${RL_LATENCIES} ${RL_ELAPSED_MS}"
      else
        warn "Round ${round}: reload not confirmed within 10s"
        RL_LATENCIES="${RL_LATENCIES} N/A"
      fi
    done

    RL_MEDIAN_MS=$(python3 -c "
vals = sorted([float(x) for x in '${RL_LATENCIES}'.split() if x != 'N/A'])
if vals:
    print(f'{vals[len(vals)//2]:.1f}')
else:
    print('N/A')
" 2>/dev/null || echo "N/A")

    # Also measure generate_alertmanager_routes.py --apply E2E (if cluster has routes)
    RL_APPLY_MS="N/A"
    if [[ -d "${CONF_DIR}" ]]; then
      RL_APPLY_START=$(date +%s%N)
      python3 "${TOOLS_DIR}/generate_alertmanager_routes.py" \
        --config-dir "${CONF_DIR}" --apply --yes --namespace monitoring >/dev/null 2>&1 || true
      RL_APPLY_END=$(date +%s%N)
      RL_APPLY_MS=$(python3 -c "print(f'{(${RL_APPLY_END} - ${RL_APPLY_START}) / 1e6:.1f}')" 2>/dev/null || echo "N/A")
    fi

    RL_STATUS="completed"
    log "Reload bench complete. Median: ${RL_MEDIAN_MS}ms, --apply E2E: ${RL_APPLY_MS}ms"
  else
    warn "Alertmanager not reachable, skipping reload-bench"
  fi
fi

# ============================================================
# Output
# ============================================================
if [[ "${JSON_MODE}" == true ]]; then
  python3 -c "
import json
data = {
  'timestamp': '${DATE}',
  'cluster': '${CLUSTER_NAME}',
  'rule_evaluation': {
    'total_rules': int(float('${TOTAL_RULES}')),
    'rule_groups': int(float('${RULE_GROUPS}')),
    'eval_time_ms': float('${EVAL_TIME_MS}') if '${EVAL_TIME_MS}' != 'N/A' else None,
    'p50_ms': float('${P50_MS}') if '${P50_MS}' != 'N/A' else None,
    'p99_ms': float('${P99_MS}') if '${P99_MS}' != 'N/A' else None
  },
  'resource_usage': {
    'prometheus_cpu_cores': float('${PROM_CPU_FMT}') if '${PROM_CPU_FMT}' != 'N/A' else None,
    'prometheus_memory_mb': float('${PROM_MEM_MB}') if '${PROM_MEM_MB}' != 'N/A' else None,
    'exporter_pods': json.loads('${EXPORTER_MEM_JSON}'),
    'exporter_memory_source': '${EXPORTER_MEM_SOURCE}',
    'scrape_duration_ms': float('${SCRAPE_DUR_MS}') if '${SCRAPE_DUR_MS}' != 'N/A' else None
  },
  'storage_cardinality': {
    'tsdb_storage_mb': float('${TSDB_SIZE_MB}') if '${TSDB_SIZE_MB}' != 'N/A' else None,
    'active_series': int(float('${ACTIVE_SERIES}')),
    'user_threshold_series': int('${UT_SERIES}'),
    'tenants': int('${TENANTS_INT}'),
    'series_per_tenant': int('${UT_PER_TENANT}')
  },
  'scaling_estimate_100_tenants': {
    'est_user_threshold_series': int('${EST_UT_100}'),
    'est_total_series': int(float('${ACTIVE_SERIES}')) - int('${UT_SERIES}') + int('${EST_UT_100}'),
    'est_additional_memory_mb': float('${EST_MEM_DELTA_MB}') if '${EST_MEM_DELTA_MB}' != 'N/A' else None
  },
  'under_load': {
    'status': '${UL_STATUS}',
    'synthetic_tenants': int('${UL_TENANTS_INJECTED}'),
    'reload_latency_s': float('${UL_RELOAD_LATENCY_S}') if '${UL_RELOAD_LATENCY_S}' != 'N/A' else None,
    'memory_before_mb': float('${UL_MEM_BEFORE_MB}') if '${UL_MEM_BEFORE_MB}' != 'N/A' else None,
    'memory_after_mb': float('${UL_MEM_AFTER_MB}') if '${UL_MEM_AFTER_MB}' != 'N/A' else None,
    'memory_delta_mb': float('${UL_MEM_DELTA_MB}') if '${UL_MEM_DELTA_MB}' != 'N/A' else None,
    'scrape_duration_ms': float('${UL_SCRAPE_DUR_MS}') if '${UL_SCRAPE_DUR_MS}' != 'N/A' else None,
    'eval_time_ms': float('${UL_EVAL_TIME_MS}') if '${UL_EVAL_TIME_MS}' != 'N/A' else None,
    'user_threshold_series': int('${UL_UT_SERIES_AFTER}'),
    'active_series': int(float('${UL_ACTIVE_SERIES_AFTER}')) if '${UL_ACTIVE_SERIES_AFTER}' != '0' else None
  } if '${UL_STATUS}' != 'skipped' else None,
  'scaling_curve_status': '${SC_STATUS}',
  'scaling_curve': json.loads('${SC_DATA}') if '${SC_STATUS}' != 'skipped' else None,
  'routing_bench': json.loads('${RB_DATA}') if '${RB_STATUS}' != 'skipped' else None,
  'alertmanager_bench': {
    'status': '${AM_STATUS}',
    'notification_latency_p99_ms': float('${AM_NOTIFICATION_LATENCY_MS}') if '${AM_NOTIFICATION_LATENCY_MS}' != 'N/A' else None,
    'alerts_received_5m': int('${AM_ALERTS_RECEIVED}'),
    'notifications_sent_5m': int('${AM_NOTIFICATIONS_SENT}'),
    'notifications_failed_5m': int('${AM_NOTIFICATIONS_FAILED}'),
    'inhibited_alerts': int('${AM_INHIBITED}'),
    'active_inhibit_rules': int('${AM_INHIBIT_RULES}'),
    'cluster_peers': int('${AM_CLUSTER_PEERS}')
  } if '${AM_STATUS}' != 'skipped' else None,
  'reload_bench': {
    'status': '${RL_STATUS}',
    'reload_latency_median_ms': float('${RL_MEDIAN_MS}') if '${RL_MEDIAN_MS}' != 'N/A' else None,
    'apply_e2e_ms': float('${RL_APPLY_MS}') if '${RL_APPLY_MS}' != 'N/A' else None,
    'rounds': int('${RL_ROUNDS}')
  } if '${RL_STATUS}' != 'skipped' else None
}
print(json.dumps(data, indent=2))
"
else
  echo ""
  echo "==========================================================="
  echo "  Dynamic Alerting Platform - Performance Benchmark"
  echo "  Date: ${DATE}  Cluster: ${CLUSTER_NAME}"
  echo "==========================================================="
  echo ""
  echo "  Rule Evaluation"
  printf "    %-26s %s\n" "Total Rules" "${TOTAL_RULES%.*}"
  printf "    %-26s %s\n" "Rule Groups" "${RULE_GROUPS%.*}"
  printf "    %-26s %sms\n" "Eval Time / Cycle" "${EVAL_TIME_MS}"
  printf "    %-26s %sms\n" "p50 per-group" "${P50_MS}"
  printf "    %-26s %sms\n" "p99 per-group" "${P99_MS}"
  echo ""
  echo "  Resource Usage"
  printf "    %-26s %s cores\n" "Prometheus CPU (5m avg)" "${PROM_CPU_FMT}"
  printf "    %-26s %sMB RSS\n" "Prometheus Memory" "${PROM_MEM_MB}"
  printf "    %-26s %s %s\n" "Exporter Memory (x2 HA)" "${EXPORTER_MEM_DISPLAY}" "${EXPORTER_MEM_SOURCE}"
  printf "    %-26s %sms\n" "Scrape Duration" "${SCRAPE_DUR_MS}"
  echo ""
  echo "  Storage & Cardinality"
  printf "    %-26s %sMB\n" "TSDB Storage" "${TSDB_SIZE_MB}"
  printf "    %-26s %s\n" "Active Series" "${ACTIVE_SERIES_FMT}"
  printf "    %-26s %s (%s per tenant)\n" "user_threshold Series" "${UT_SERIES}" "${UT_PER_TENANT}"
  printf "    %-26s %s\n" "Tenants" "${TENANTS_INT}"
  echo ""
  echo "  Scaling Estimate (100 tenants)"
  printf "    %-26s ~%s series (+%s)\n" "Est. user_threshold" "${EST_UT_100}" "$((EST_UT_100 - UT_SERIES))"
  printf "    %-26s ~%s\n" "Est. Total Series" "${EST_SERIES_100}"
  printf "    %-26s ~%sMB\n" "Est. Additional Memory" "${EST_MEM_DELTA_MB}"

  if [[ "${UL_STATUS}" != "skipped" ]]; then
    echo ""
    echo "  Under-Load Results (${UL_TENANTS_INJECTED} synthetic tenants)"
    printf "    %-26s %ss\n" "Inject → Series Latency" "${UL_RELOAD_LATENCY_S}"
    printf "    %-26s %sMB → %sMB (Δ %sMB)\n" "Prometheus Memory" "${UL_MEM_BEFORE_MB}" "${UL_MEM_AFTER_MB}" "${UL_MEM_DELTA_MB}"
    printf "    %-26s %sms\n" "Scrape Duration (after)" "${UL_SCRAPE_DUR_MS}"
    printf "    %-26s %sms\n" "Eval Time (after)" "${UL_EVAL_TIME_MS}"
    printf "    %-26s %s → %s\n" "user_threshold Series" "${UT_SERIES}" "${UL_UT_SERIES_AFTER}"
    printf "    %-26s %s\n" "Active Series (after)" "${UL_ACTIVE_SERIES_AFTER}"
  fi

  if [[ "${SC_STATUS}" != "skipped" ]]; then
    echo ""
    echo "  Rule Evaluation Scaling Curve"
    printf "    %-14s %-14s %-14s %s\n" "Rule Packs" "Rule Groups" "Total Rules" "Eval Time"
    printf "    %-14s %-14s %-14s %s\n" "----------" "-----------" "-----------" "---------"
    python3 -c "
import json
for row in json.loads('${SC_DATA}'):
    et = f\"{row['eval_time_ms']}ms\" if row['eval_time_ms'] is not None else 'N/A'
    print(f\"    {row['rule_packs']:<14} {row['rule_groups']:<14} {row['total_rules']:<14} {et}\")
" 2>/dev/null
  fi

  if [[ "${RB_STATUS}" != "skipped" ]]; then
    echo ""
    echo "  Route Generation Scaling"
    printf "    %-12s %-16s %-14s %-12s %s\n" "Tenants" "Wall Time" "Output Lines" "Routes" "Inhibit Rules"
    printf "    %-12s %-16s %-14s %-12s %s\n" "-------" "---------" "------------" "------" "-------------"
    python3 -c "
import json
for row in json.loads('${RB_DATA}'):
    wt = f\"{row['wall_time_ms']}ms\"
    print(f\"    {row['tenants']:<12} {wt:<16} {row['output_lines']:<14} {row['routes']:<12} {row['inhibit_rules']}\")
" 2>/dev/null
  fi

  if [[ "${AM_STATUS}" != "skipped" ]]; then
    echo ""
    echo "  Alertmanager Notification Performance"
    printf "    %-30s %s\n" "Notification Latency (p99)" "${AM_NOTIFICATION_LATENCY_MS}ms"
    printf "    %-30s %s\n" "Alerts Received (5m)" "${AM_ALERTS_RECEIVED}"
    printf "    %-30s %s\n" "Notifications Sent (5m)" "${AM_NOTIFICATIONS_SENT}"
    printf "    %-30s %s\n" "Notifications Failed (5m)" "${AM_NOTIFICATIONS_FAILED}"
    printf "    %-30s %s\n" "Inhibited Alerts (current)" "${AM_INHIBITED}"
    printf "    %-30s %s\n" "Active Inhibit Rules" "${AM_INHIBIT_RULES}"
    printf "    %-30s %s\n" "Cluster Peers" "${AM_CLUSTER_PEERS}"
  fi

  if [[ "${RL_STATUS}" != "skipped" ]]; then
    echo ""
    echo "  Alertmanager Config Reload Latency (${RL_ROUNDS} rounds)"
    printf "    %-30s %sms\n" "Reload Latency (median)" "${RL_MEDIAN_MS}"
    printf "    %-30s %sms\n" "--apply E2E (generate+merge)" "${RL_APPLY_MS}"
  fi

  echo ""
  echo "==========================================================="
  log "Benchmark complete. Use --json for machine-readable output."
fi
