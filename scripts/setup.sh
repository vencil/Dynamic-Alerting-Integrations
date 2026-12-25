#!/bin/bash
# ============================================================
# setup.sh — 部署環境到 Kind Cluster
# ============================================================
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/_lib.sh"

NODE="${CLUSTER_NAME}-control-plane"

# A proxy on this machine's loopback is out of reach from inside a container, so
# the node cannot pull and `docker build` cannot download: such a host pulls for
# both. Linux only, where dockerd shares this loopback (not Docker Desktop's VM).
PROXY="${HTTPS_PROXY:-${https_proxy:-}}"
loopback_proxy() {
  [ "$(uname)" = Linux ] &&
    [[ "${PROXY}" =~ ^([A-Za-z0-9]+://)?([^@/]*@)?(127\.[0-9.]+|localhost|\[::1\])(:|/|$) ]]
}

# kind_config: the kind configuration for this Docker host; on cgroup v2 that is
# kind's default. On cgroup v1 the kubelet refuses to start unless told otherwise, and a
# host that old or that restricted may not let containerd lower a container's
# oom_score_adj, without which no control plane pod starts.
kind_config() {
  printf '%s\n' 'kind: Cluster' 'apiVersion: kind.x-k8s.io/v1alpha4'
  [ "$(docker info --format '{{.CgroupVersion}}')" = 1 ] || return 0
  cat <<'YAML'
containerdConfigPatches:
- |-
  [plugins."io.containerd.cri.v1.runtime"]
    restrict_oom_score_adj = true
kubeadmConfigPatches:
- |
  kind: KubeletConfiguration
  failCgroupV1: false
YAML
}

# import_images: read manifests on stdin, put every image they name by digest on
# the node. Not `kind load`: it drops the digest the manifests ask for, and fails
# on a multi-arch image of which only this platform was pulled.
import_images() {
  local ref base platform
  platform="$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')"
  for ref in $(grep -oE 'image: *"?[^" ]+@sha256:[0-9a-f]{64}' | sed -E 's/image: *"?//' | sort -u); do
    docker exec "${NODE}" crictl inspecti -q "${ref}" &>/dev/null && continue
    base="${ref%@*}"
    [[ "${base##*/}" == *:* ]] && base="${base%:*}"
    # The node files an image under its full name: a first part with neither a
    # dot nor a port is not a registry, and Docker Hub's own images are library/.
    if [[ "${base}" != */* ]]; then base="docker.io/library/${base}"
    elif [[ "${base%%/*}" != *[.:]* ]]; then base="docker.io/${base}"; fi
    log "Importing ${ref%@*}"
    docker pull -q --platform "${platform}" "${ref}" >/dev/null
    docker save "${ref}" | docker exec -i "${NODE}" ctr -n k8s.io images import \
      --platform "${platform}" --digests --base-name "${base}" - >/dev/null
    docker exec "${NODE}" crictl inspecti -q "${ref}" &>/dev/null || {
      err "${ref} was imported but the node does not find it by digest: Docker must use the containerd image store (docker info: driver-type io.containerd.snapshotter.v1)"
      return 1; }
  done
}

# cat_manifests <directory>: its *.yaml as one stream.
cat_manifests() { local f; for f in "$1"/*.yaml; do echo "---"; cat "${f}"; echo; done; }

# mariadb_passwords <instance>: helm values with the passwords the chart leaves
# empty. Those of an existing release are kept: they are in its data volume.
mariadb_passwords() {
  local key value
  echo "mariadb:"
  for key in rootPassword:MARIADB_ROOT_PASSWORD exporterPassword:MARIADB_PASSWORD; do
    # `|| return`: errexit is off inside a command substitution.
    value="$(kubectl get secret mariadb-credentials -n "$1" --ignore-not-found \
      -o "go-template={{index .data \"${key#*:}\" | base64decode}}")" || return
    [ -n "${value}" ] || value="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
    echo "  ${key%%:*}: \"${value}\""
  done
}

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
  kind create cluster --name "${CLUSTER_NAME}" --image "${KIND_NODE_IMAGE}" \
    --config <(kind_config) --wait 60s
fi
ensure_kubeconfig

# 2. 部署 Namespaces
log "Creating namespaces..."
kubectl apply -f "${K8S_DIR}/00-namespaces/"

# 3. 部署 MariaDB (Helm)
HELM_DIR="${PROJECT_ROOT}/helm/mariadb-instance"
log "Deploying MariaDB instances..."
for inst in db-a db-b; do
  if loopback_proxy; then
    helm template "${HELM_DIR}" -f "${PROJECT_ROOT}/helm/values-${inst}.yaml" | import_images
  fi
  # Not piped straight in: helm would install what a failed read left of it.
  passwords="$(mariadb_passwords "${inst}")"
  helm upgrade --install "mariadb-${inst}" "${HELM_DIR}" \
    -n "${inst}" -f "${PROJECT_ROOT}/helm/values-${inst}.yaml" -f - --wait <<<"${passwords}"
  log "✓ ${inst} deployed"
done

# 4. 部署 Monitoring Stack
log "Deploying Monitoring Stack..."
if loopback_proxy; then
  cat_manifests "${K8S_DIR}/03-monitoring" | import_images
fi
# Only the manifests: the directory also holds Grafana dashboards (*.json), and
# `kubectl apply -f <directory>` exits 1 on them.
cat_manifests "${K8S_DIR}/03-monitoring" | kubectl apply -f -
if loopback_proxy; then
  # Grafana installs this plugin from grafana.com before it serves, and exits
  # when it cannot (deployment-grafana.yaml).
  warn "Grafana starts without the VictoriaLogs plugin: it cannot download it here."
  kubectl set env deploy/grafana -n monitoring GF_PLUGINS_PREINSTALL_SYNC-
fi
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
BUILD_ARGS=()
if loopback_proxy; then BUILD_ARGS=(--network host --build-arg HTTPS_PROXY); fi
HTTPS_PROXY="${PROXY}" docker buildx build --load ${BUILD_ARGS[@]+"${BUILD_ARGS[@]}"} -t threshold-exporter:dev \
    -f "${PROJECT_ROOT}/components/threshold-exporter/app/Dockerfile" "${PROJECT_ROOT}"

# 5.2 載入到 Kind 節點 (直接 memory stream，避免 tar disk I/O)
log "Loading image into Kind cluster..."
kind load docker-image threshold-exporter:dev --name "${CLUSTER_NAME}"
if loopback_proxy; then  # what `make component-deploy` installs next to it
  helm template "${PROJECT_ROOT}/helm/threshold-exporter" \
    -f "${PROJECT_ROOT}/environments/local/threshold-exporter.yaml" \
    --set 'thresholdConfig.configMaps={unused}' | import_images
fi
