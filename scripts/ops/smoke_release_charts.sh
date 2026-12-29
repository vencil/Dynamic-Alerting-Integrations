#!/usr/bin/env bash
# smoke_release_charts.sh — install the packaged charts on a fresh kind cluster
# and wait until every pod is ready (release.yaml's `install` job, ADR-505).
#
# The charts are the .tgz files the release will publish; they pin the scanned
# candidate digests, so what starts here is byte for byte what a customer gets,
# before any formal tag exists. Rendering and image scans cannot see a
# container that is refused by kubelet or exits at start.
#
#   threshold-exporter              the sample conf.d, split by the da-tools
#                                   image this release pins
#   da-portal                       default values
#   tenant-api                      direct mode, conf.d cloned from this public
#                                   repository, throwaway OAuth secret
#   rule-packs                      default values; it has no pod, so this
#                                   proves the API server takes every object
#
# Usage:  smoke_release_charts.sh <dir with the .tgz files> <version>
# Needs:  docker, kind, helm. kubectl is the node image's own.
# Exit:   0 all ready; 1 a chart did not install or a pod did not get ready
#         (pod states and logs printed); 2 usage or setup error.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  echo "usage: smoke_release_charts.sh <chart dir> <version>" >&2
  exit 2
fi
CHARTS="$1"
VERSION="$2"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CLUSTER="release-smoke"
CONFD="components/threshold-exporter/config/conf.d"
TIMEOUT="${SMOKE_TIMEOUT:-6m}"
for chart in threshold-exporter da-portal tenant-api rule-packs; do
  [ -f "$CHARTS/$chart-$VERSION.tgz" ] || { echo "::error::no $CHARTS/$chart-$VERSION.tgz" >&2; exit 2; }
done
# shellcheck source=/dev/null
. "$ROOT/toolchain/kind-node-image.env"

WORK="$(mktemp -d)"
KUBECONFIG="$WORK/kubeconfig"
export KUBECONFIG
trap 'kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; rm -rf "$WORK"' EXIT

DA_TOOLS="$(helm show chart "$CHARTS/threshold-exporter-$VERSION.tgz" |
  sed -n 's|^  release.dynamic-alerting.io/da-tools: *"\{0,1\}\(sha256:[0-9a-f]*\)"\{0,1\}$|\1|p')"
[ -n "$DA_TOOLS" ] || { echo "::error::the threshold-exporter chart pins no da-tools digest" >&2; exit 2; }
docker run --rm -u "$(id -u):$(id -g)" -v "$ROOT/$CONFD:/conf.d:ro" -v "$WORK:/work" \
  "ghcr.io/vencil/da-tools@$DA_TOOLS" \
  guard confd-split --config-dir /conf.d --out-dir /work/rendered --namespace threshold-exporter

kind create cluster --name "$CLUSTER" --image "$KIND_NODE_IMAGE" --wait 3m || {
  echo "::error::kind could not create a cluster" >&2; exit 2; }

k() { docker exec -i "$CLUSTER-control-plane" kubectl --kubeconfig /etc/kubernetes/admin.conf "$@"; }

install() {
  local chart="$1"
  shift
  echo "::group::$chart"
  if helm install "$chart" "$CHARTS/$chart-$VERSION.tgz" -n "$chart" --wait --timeout "$TIMEOUT" "$@"; then
    k -n "$chart" get pods -o wide
    echo "::endgroup::"
    return 0
  fi
  echo "::endgroup::"
  echo "::error::$chart $VERSION did not get ready within $TIMEOUT" >&2
  k -n "$chart" get pods -o wide || true
  k -n "$chart" get events --sort-by=.lastTimestamp || true
  for pod in $(k -n "$chart" get pods -o name); do
    k -n "$chart" logs "$pod" --all-containers --prefix --tail=40 || true
  done
  return 1
}

# Every namespace at the level the charts declare (none declares another).
for chart in threshold-exporter da-portal tenant-api rule-packs; do
  k create namespace "$chart"
  k label namespace "$chart" pod-security.kubernetes.io/enforce=restricted
done
k apply --server-side -f - <"$WORK/rendered/configmaps.yaml"
k -n tenant-api create secret generic smoke-oauth2 \
  --from-literal=OAUTH2_PROXY_COOKIE_SECRET="$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')" \
  --from-literal=OAUTH2_PROXY_CLIENT_SECRET=smoke

failed=0
install threshold-exporter -f "$WORK/rendered/values.yaml" || failed=1
install da-portal || failed=1
install tenant-api \
  --set writeBack.mode=direct --set writeBack.directAcknowledgeNotDelivered=true \
  --set gitRepoUrl=https://github.com/vencil/Dynamic-Alerting-Integrations.git \
  --set "confDir.configSubdir=$CONFD" \
  --set oauth2Proxy.createSecret=false --set oauth2Proxy.secretName=smoke-oauth2 || failed=1
install rule-packs || failed=1
[ "$failed" -eq 0 ] || exit 1
echo "threshold-exporter, da-portal, tenant-api and rule-packs $VERSION are installed and ready"
