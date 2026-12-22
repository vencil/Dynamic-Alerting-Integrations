"""What the shipped rule packs do not watch: the metric families whose alerts
are delegated to kube-prometheus (#5089).

Repo tools only — the scrape gate and the coverage-page generator read it, no
da-tools command does, so it stays out of the shipped `_lib_metric_sources`.
"""
from __future__ import annotations

import _lib_metric_sources

#: Metric families whose alerts are delegated to kube-prometheus: the health
#: of the hosts and of the cluster's own components is the platform team's,
#: one alert per node or per component, and upstream already ships it. A
#: shipped rule pack does not read them. prefix -> the group of
#: DELEGATED_GROUPS that owns it; None = the prefix is carved out of a longer
#: delegated one (longest prefix wins). ⛔ The one list: the scrape gate
#: (check_scrape_reachability.py, OUT-OF-SCOPE) holds the packs to it and
#: dx/generate_alert_coverage.py prints it into docs/design/alert-coverage.
DELEGATED_FAMILIES: "dict[str, str | None]" = {
    "node_": "host",
    "apiserver_": "control-plane",
    "etcd_": "control-plane",
    "scheduler_": "control-plane",
    "workqueue_": "control-plane",
    "rest_client_": "control-plane",
    "coredns_": "control-plane",
    "kubeproxy_": "control-plane",
    "kubelet_": "control-plane",
    # A PVC is a namespaced object: its usage is the tenant's.
    "kubelet_volume_stats_": None,
    **{prefix: "cluster-object"
       for prefix in _lib_metric_sources.KSM_CLUSTER_SCOPED_PREFIXES},
}

#: group -> (zh, en): what it is and where its alerts come from.
DELEGATED_GROUPS: "dict[str, tuple[str, str]]" = {
    "host": ("主機：CPU、記憶體、磁碟、網路（node-exporter 的告警）",
             "Hosts: CPU, memory, disk, network (node-exporter's alerts)"),
    "control-plane": (
        "叢集元件：API server、etcd、scheduler、controller-manager、kubelet、CoreDNS、kube-proxy"
        "（kubernetes-mixin 的告警）",
        "Cluster components: API server, etcd, scheduler, controller-manager, kubelet, CoreDNS, "
        "kube-proxy (kubernetes-mixin's alerts)"),
    "cluster-object": (
        "不屬於任何 namespace 的物件：Node、PersistentVolume、StorageClass 等"
        "（kubernetes-mixin 的告警）",
        "Objects that belong to no namespace: Node, PersistentVolume, StorageClass and the like "
        "(kubernetes-mixin's alerts)"),
}

#: The delegated metrics a shipped pack reads all the same, by exact name:
#: each is turned into a per-tenant answer (which tenant is hit), not into an
#: alert on the node. metric -> (zh, en) reason. EXIT-LOCKED: a name no pack
#: reads is an error of the scrape gate.
DELEGATED_READS: "dict[str, tuple[str, str]]" = {
    "kube_node_status_condition": (
        "節點失聯或反覆進出時，通知在該節點上有執行中 Pod 的租戶",
        "tells the tenants with a running pod on a node that it is down or flapping"),
    "kube_node_status_allocatable": (
        "容器沒設 CPU limit 時，以節點可分配量當 CPU 使用率的分母",
        "the denominator of a container's CPU percentage when it sets no CPU limit"),
}


def delegated_group(metric: str) -> "str | None":
    """The DELEGATED_GROUPS key that owns *metric*'s alerts, or None when the
    metric is the shipped packs' to read. Longest prefix wins."""
    best = max((p for p in DELEGATED_FAMILIES if metric.startswith(p)), key=len, default=None)
    return None if best is None else DELEGATED_FAMILIES[best]
