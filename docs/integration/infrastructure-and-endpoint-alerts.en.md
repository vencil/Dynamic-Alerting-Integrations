---
title: "Disk and Endpoint Alerts"
tags: [integration, prometheus, custom-alerts, blackbox]
audience: [platform-engineer, sre]
lang: en
---
# Disk and Endpoint Alerts

> **Language / 語言：** **English (Current)** | [中文](./infrastructure-and-endpoint-alerts.md)

All three kinds of alert are optional, and each needs extra scrape configuration before there is any data. [Connect your own Prometheus](byo-prometheus-integration.en.md) first, then do the ones you need:

| You want to know | You need | See |
|---|---|---|
| A disk is filling up | A CSI driver that reports usage | [Disk filling up](#disk-filling-up) |
| Disk reads or writes are unusual | Local or block storage (not network storage such as NFS) | [Unusual disk reads and writes](#unusual-disk-reads-and-writes) |
| A URL is unreachable, a certificate is about to expire, answers are slow | A blackbox_exporter that you deploy | [Endpoint probes](#endpoint-probes) |

Tenants declare the first two in `_custom_alerts`. After a change, compile the rules again and load them; see [GitOps deployment](gitops-deployment.en.md). For everything you can write there, see [Common custom alert patterns](custom-alert-patterns.en.md).

The first two also require:

- [Kubernetes metrics](byo-prometheus-integration.en.md#kubernetes-metrics) connected and the `kubernetes` rule pack mounted. Without the pack nobody learns that a disk alert has stopped working.
- A namespace belongs to one tenant only. When its name differs from the tenant ID, first [declare whose it is](byo-prometheus-integration.en.md#other-mappings).
- ⛔ A scrape that does **not** write `tenant`: the platform identifies the tenant by `namespace`, and an extra label makes the rules tenants write themselves select nothing.

## Disk filling up

### Requirement: a CSI driver that reports usage

If the storage does not support this, the alert can never fire. Add the job below, then check whether Prometheus has `kubelet_volume_stats_available_bytes`. If it is missing, first make sure that `up{job="kubelet-volume-stats"}` is `1` and that the `regex` covers your namespaces; only then is it the storage:

- Supported: cloud vendors' CSI drivers (EBS, PD, Azure Disk and so on), `csi-driver-host-path`.
- Not supported: `local-path`, the default in kind.

### 1. Scrape the usage

Prometheus' ServiceAccount needs list and watch on `nodes`, and get on `nodes/proxy`; see [`rbac-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/rbac-prometheus.yaml).

```yaml
scrape_configs:
  # ★ kubelet volume-stats (per-PVC disk capacity) — requires CSI NodeGetVolumeStats
  - job_name: "kubelet-volume-stats"
    scheme: https
    tls_config:
      ca_file: /var/run/secrets/kubernetes.io/serviceaccount/ca.crt
      insecure_skip_verify: true
    bearer_token_file: /var/run/secrets/kubernetes.io/serviceaccount/token
    kubernetes_sd_configs:
      - role: node
    relabel_configs:
      # Scrape kubelet /metrics via the apiserver node-proxy (avoids direct-kubelet TLS issues)
      - target_label: __address__
        replacement: kubernetes.default.svc:443
      - source_labels: [__meta_kubernetes_node_name]
        regex: (.+)
        target_label: __metrics_path__
        replacement: /api/v1/nodes/${1}/proxy/metrics
    metric_relabel_configs:
      # Pre-filter volume-stats of non-tenant namespaces (only a pre-filter:
      # the packs judge just the tenants declared in conf.d, and CustomRecipeDiskInert names a declared one dropped here)
      - source_labels: [namespace]
        action: keep
        regex: "shop|payments|db-a"        # ← your tenant namespaces; any names work
      - source_labels: [__name__]
        action: keep
        regex: "kubelet_volume_stats_.*"
```

### 2. The tenant declares the alert

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: forecast
        name: disk_will_fill
        metric: kubelet_volume_stats_available_bytes
        capacity_metric: kubelet_volume_stats_capacity_bytes
        op: "<"
        horizon: 4h                        # predict 4 hours out
        threshold: "0.15:warning"          # available fraction will drop below 15%
        for: 30m                           # require the prediction to persist 30m (smooth transient slope flips)
        group_by: [persistentvolumeclaim]  # evaluate per-PVC (a small near-full volume isn't hidden by a large empty one)
```

### 3. Check

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
```

`step4_disk_recipe_prereq` should be `pass`; it is `skip` while no tenant has declared one. `warn` usually means no running Pod was found for the tenant; check kube-state-metrics.

### When you receive `CustomRecipeDiskInert`

The tenant declared a disk alert and its Pods are running, but the platform sees no disk data for it. Check in this order:

1. **No disk is mounted** (most common): the Pod uses no PVC, the PVC is stuck in `Pending`, or the StatefulSet lacks `volumeClaimTemplates`.
2. **It is not scraped**: the job above is missing, or its `regex` does not cover this namespace.
3. **The storage does not support it**: see the requirement above.

It fires when either `kubelet_volume_stats_available_bytes` or `kubelet_volume_stats_capacity_bytes` is missing, so check both. If the tenant runs in several clusters, read `da_cluster` on the alert and check in that cluster.

⚠️ These numbers are the space the tenant asked for. When an over-committed storage pool runs out of physical space they still look normal, so the platform team has to monitor the storage system separately.

## Unusual disk reads and writes

This catches heavy I/O from runaway queries or backups. Know its limits first:

- **It sees containers, not disks**: the disks of a Pod that mounts several cannot be told apart ([cAdvisor #3588](https://github.com/google/cadvisor/issues/3588)).
- **It cannot see network storage**: the numbers for NFS, EFS and Azure Files are always 0 ([cAdvisor #1702](https://github.com/google/cadvisor/issues/1702)).
- **It does not mean the disk is saturated**: that needs node-level metrics, which the platform team monitors with `node_disk_*`.

### 1. Scrape the I/O

This uses the `kubelet-cadvisor` job from [Kubernetes metrics](byo-prometheus-integration.en.md#kubernetes-metrics); if that is connected, add nothing. Make sure its `regex` covers your namespaces; a tenant that is missed receives `ContainerMetricsMissing`. Do not widen the kept metrics to `container_fs_.*`; the number of series explodes.

### 2. The tenant declares the alert

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: rate
        name: disk_write_iops_high
        metric: container_fs_writes_total      # ops/s; use _bytes_total for throughput
        op: ">"
        window: 5m
        threshold: "500:warning"               # ★ measure the usual value first
        selectors:
          container: "mariadb"                 # ★ strongly recommended: pin to the DB container (avoid sidecar noise)
```

Look up the usual value in Prometheus before choosing a threshold. The alert is judged per cluster, so the query is split by cluster too:

```promql
sum by (da_cluster) (rate(container_fs_writes_total{namespace="db-a", container="mariadb"}[5m]))
```

Set `container` to the database's container so that sidecars are not counted.

### 3. Confirm with real load

⛔ Do this before going live: an alert that cannot see the I/O is more dangerous than none. Run a representative load and check meanwhile:

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
```

Enable the alert only if both hold:

- `step5_disk_iops_recipe_prereq` is `pass`.
- During the load, at least one of `rate(container_fs_reads_total{namespace="db-a"}[5m])` and `rate(container_fs_writes_total{namespace="db-a"}[5m])` shows sensible values.

If not, check in this order: whether the job keeps these metrics and this namespace, whether the storage goes over the network, and whether the load really touches the disk. Repeat this after changing the cgroup version or the storage driver.

## Endpoint probes

The `prometheus-rules-blackbox` rule pack looks at an endpoint from outside: unreachable, certificate about to expire, slow answers. You deploy [blackbox_exporter](https://github.com/prometheus/blackbox_exporter) yourself and mount this rule pack. For the reasons behind the design, see [ADR-111](../adr/111-endpoint-probes.en.md).

### 1. Add the probe job

With Prometheus Operator, use a `Probe` resource instead; see [Prometheus Operator integration](prometheus-operator-integration.en.md).

```yaml
scrape_configs:
  - job_name: "tenant-probes"
    metrics_path: /probe
    params:
      module: [http_2xx]              # a module name in blackbox.yml
    scrape_interval: 30s              # at most 60s: the rules read the share of the last 5 minutes that succeeded
    scrape_timeout: 10s
    static_configs:
      - targets: ["https://shop.example.com/healthz"]
        labels:
          tenant: db-a                # ★ the tenant this endpoint belongs to
    relabel_configs:
      # the endpoint becomes /probe?target=…, and the instance label
      - source_labels: [__address__]
        target_label: __param_target
      - source_labels: [__param_target]
        target_label: instance
      # record the module, so that several modules probing one endpoint do not share a series
      - source_labels: [__param_module]
        target_label: module
      # what is actually connected to is blackbox_exporter: write your address
      - target_label: __address__
        replacement: "blackbox-exporter.monitoring:9115"
      # ⛔ the rules read only the probes with job="tenant-exporters"
      - target_label: job
        replacement: tenant-exporters
```

- One `targets` entry per endpoint; one tenant's endpoints can share a group.
- ⛔ The platform team maintains the endpoint list; do not let tenants fill it in. blackbox_exporter connects to any address it is given, services inside the cluster included. Do not expose its `/probe` publicly either.
- Several modules can probe one endpoint; it counts as failed when any of them fails. When several blackbox_exporters probe it, also give each job a label that tells them apart; otherwise the results mix in one series.
- For certificates signed by an internal CA, name that CA in the module's `tls_config.ca_file`. A module with certificate verification turned off cannot tell that a certificate is invalid.

### 2. The tenant declares thresholds

```yaml
tenants:
  db-a:
    _expected_exporters: [blackbox]          # alerts when probing stops altogether; add it to the list you already have
    blackbox_cert_expiry_days: "21"          # optional, 14 days by default; lower it for certificates that live only days
    blackbox_probe_duration_seconds: "2"     # no default; without it there is no slow-probe alert
```

### 3. Check

One row per endpoint, with value `1`:

```bash
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=probe_success{job="tenant-exporters"}' \
  | jq '.data.result[] | {tenant: .metric.tenant, endpoint: .metric.instance, value: .value[1]}'
```

When a probe fails, ask blackbox_exporter directly from inside the cluster; `debug=true` lists every step:

```bash
curl -G 'http://blackbox-exporter.monitoring:9115/probe' \
  -d module=http_2xx -d debug=true --data-urlencode 'target=https://shop.example.com/healthz'
```
