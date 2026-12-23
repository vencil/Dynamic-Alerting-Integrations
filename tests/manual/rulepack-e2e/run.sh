#!/usr/bin/env bash
# ADR-102 §3 kind e2e (deployment prerequisite) — reproduces the version-join prerequisite proof.
#
# What it proves (the one thing promtool's synthetic kube_pod_labels CANNOT):
#   1. DEFAULT kube-state-metrics emits ZERO kube_pod_labels samples →
#      version-aware thresholds are INERT, and emits kube_pod_info for every pod
#      → the rule pack's CPU and memory alerts still have a row per pod
#      (namespace_pod:app_version:info falls back to it).
#   2. With --metric-labels-allowlist=pods=[app.kubernetes.io/version], KSM emits
#      kube_pod_labels{...,label_app_kubernetes_io_version="vN"} — the EXACT label
#      name the join relabels into `version`. This is why
#      k8s/03-monitoring/deployment-kube-state-metrics.yaml carries that arg.
#
# Requires: kind + kubectl + a reachable docker daemon. ~2 min.
# Run:  bash tests/manual/rulepack-e2e/run.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLUSTER="${KIND_CLUSTER:-adr024-e2e}"
PF_PORT="${PF_PORT:-18080}"
ALLOWLIST='--metric-labels-allowlist=pods=[app.kubernetes.io/version]'

cleanup() { kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; }
trap cleanup EXIT

echo "== create kind cluster $CLUSTER =="
# Node image (= Kubernetes version) comes from the SSOT, not kind's default.
unset KIND_NODE_IMAGE  # an exported value must not stand in for the file
source "$HERE/../../../toolchain/kind-node-image.env"
: "${KIND_NODE_IMAGE:?toolchain/kind-node-image.env did not set KIND_NODE_IMAGE}"
kind create cluster --name "$CLUSTER" --image "${KIND_NODE_IMAGE}" --wait 90s >/dev/null

echo "== deploy KSM (default, NO allowlist) + versioned pods =="
kubectl apply -f "$HERE/ksm-and-versioned-pods.yaml" >/dev/null
kubectl -n kube-system rollout status deploy/kube-state-metrics --timeout=120s >/dev/null
kubectl -n db-a wait --for=condition=Ready pod/app-v1-x pod/app-v2-y pod/app-noversion --timeout=90s >/dev/null

scrape() {
  kubectl -n kube-system port-forward svc/kube-state-metrics "${PF_PORT}:8080" >/tmp/ksm-pf.log 2>&1 &
  local pf=$!; sleep 4
  curl -s "localhost:${PF_PORT}/metrics" || true
  kill "$pf" 2>/dev/null || true
}

echo "== ASSERT 1: default KSM exposes NO version labels (feature would be inert) =="
if scrape | grep -q 'label_app_kubernetes_io_version='; then
  echo "UNEXPECTED: default KSM exposed version labels — assumption changed"; exit 1
fi
default_metrics="$(scrape)"
if grep -q '^kube_pod_labels{' <<<"$default_metrics"; then
  echo "UNEXPECTED: default KSM exposed kube_pod_labels — assumption changed"; exit 1
fi
for pod in app-v1-x app-v2-y app-noversion; do
  grep -qE "^kube_pod_info\{namespace=\"db-a\",pod=\"${pod}\"" <<<"$default_metrics" \
    || { echo "FAIL: default KSM has no kube_pod_info for ${pod}: its CPU and memory alerts would be silent"; exit 1; }
done
echo "  ✓ default KSM: kube_pod_info for every pod (the version-less fallback)"
echo "  ✓ default KSM: zero version labels (confirms the silent-inert risk)"

echo "== apply the fix: $ALLOWLIST =="
kubectl -n kube-system patch deploy kube-state-metrics --type=json \
  -p "[{\"op\":\"add\",\"path\":\"/spec/template/spec/containers/0/args\",\"value\":[\"$ALLOWLIST\"]}]" >/dev/null
kubectl -n kube-system rollout status deploy/kube-state-metrics --timeout=90s >/dev/null

echo "== ASSERT 2: allowlisted KSM exposes label_app_kubernetes_io_version=v1/v2 =="
got="$(scrape | grep -oE 'label_app_kubernetes_io_version="[^"]*"' | sort -u | tr '\n' ' ')"
echo "  got: $got"
echo "$got" | grep -q 'v1' && echo "$got" | grep -q 'v2' \
  || { echo "FAIL: expected v1 AND v2 version labels"; exit 1; }
echo "  ✓ allowlisted KSM: version relabel source present with exact key name"

echo "== ASSERT 3: allowlist-ON KSM emits a BASE kube_pod_labels series for the =="
echo "==           version-LESS pod (sentinel scale-to-zero discriminator basis)  =="
if scrape | grep -qE '^kube_pod_labels\{namespace="db-a",pod="app-noversion"'; then
  echo "  ✓ version-less pod has a base kube_pod_labels series → 'zero pod-label"
  echo "    series' uniquely means 'allowlist off', not 'no version pods running'"
else
  echo "FAIL: expected a base kube_pod_labels series for app-noversion"; exit 1
fi

echo "== PASS: version-join prerequisite + sentinel discriminator validated end-to-end =="
