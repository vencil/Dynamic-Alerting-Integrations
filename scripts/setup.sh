#!/bin/bash
# ============================================================
# setup.sh — 部署環境到 Kind Cluster
# ============================================================
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/_lib.sh"

# 0. 重置模式
if [ "${1:-}" = "--reset" ]; then
  warn "Reset mode: Cleaning up old resources..."
  ./scripts/cleanup.sh
  sleep 3
fi

# 1. 檢查 Kind (Dev Container 應已預裝)
if ! command -v kind &>/dev/null; then
  err "Kind not found. Please ensure you are running in the Dev Container."
  exit 1
fi

if kind get clusters 2>/dev/null | grep -q "^${CLUSTER_NAME}$"; then
  log "Cluster '${CLUSTER_NAME}' exists."
else
  warn "Creating cluster '${CLUSTER_NAME}'..."
  # Node image (= Kubernetes version) comes from the SSOT, not kind's default.
  unset KIND_NODE_IMAGE  # an exported value must not stand in for the file
  source "$(cd "$(dirname "$0")/.." && pwd)/toolchain/kind-node-image.env"
  : "${KIND_NODE_IMAGE:?toolchain/kind-node-image.env did not set KIND_NODE_IMAGE}"
  kind create cluster --name "${CLUSTER_NAME}" --image "${KIND_NODE_IMAGE}" --wait 60s
fi
ensure_kubeconfig

# 2. 部署 Namespaces
log "Creating namespaces..."
kubectl apply -f "${K8S_DIR}/00-namespaces/"

# 3. 部署 MariaDB (Helm)
HELM_DIR="${PROJECT_ROOT}/helm/mariadb-instance"
log "Deploying MariaDB instances..."
for inst in db-a db-b; do
  helm upgrade --install "mariadb-${inst}" "${HELM_DIR}" \
    -n "${inst}" -f "${PROJECT_ROOT}/helm/values-${inst}.yaml" --wait
  log "✓ ${inst} deployed"
done

# 4. 部署 Monitoring Stack
log "Deploying Monitoring Stack..."
kubectl apply -f "${K8S_DIR}/03-monitoring/"
# 120s not 60s: the prometheus pod now pulls TWO images (prom/prometheus plus the
# #1246 config-reloader sidecar from quay.io), and kubelet serialises image pulls
# within a pod — a cold node was hitting the old 60s gate and aborting setup.
kubectl rollout status deploy/prometheus -n monitoring --timeout=120s
kubectl rollout status deploy/kube-state-metrics -n monitoring --timeout=60s
log "✓ Monitoring stack deployed"

log "Setup complete! Run 'make status' to check."

# 5. 部署 Threshold Exporter (核心元件)
log "Building and Deploying Threshold Exporter..."

# 5.1 編譯最新影像檔
log "Building image: threshold-exporter:dev..."
# Repo-root context: the builder runs scripts/ops/go_build.sh (#3425), and
# Dockerfile.dockerignore narrows that context — BuildKit only, hence buildx
# (as `make docker-build-all`); --load puts the image where `kind load` reads it.
docker buildx build --load -t threshold-exporter:dev \
    -f "${PROJECT_ROOT}/components/threshold-exporter/app/Dockerfile" "${PROJECT_ROOT}"

# 5.2 載入到 Kind 節點 (直接 memory stream，避免 tar disk I/O)
log "Loading image into Kind cluster..."
kind load docker-image threshold-exporter:dev --name "${CLUSTER_NAME}"