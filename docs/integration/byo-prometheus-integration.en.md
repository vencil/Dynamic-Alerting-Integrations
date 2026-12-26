---
title: "Bring Your Own Prometheus (BYOP) — Existing Monitoring Infrastructure Integration Guide"
tags: [integration, prometheus, byop]
audience: [platform-engineer, sre]
version: v2.9.0
lang: en
---
# Bring Your Own Prometheus (BYOP) — Existing Monitoring Infrastructure Integration Guide

> **Audience**: Platform Engineers, SREs
> **Prerequisite Reading**: [Architecture and Design](../architecture-and-design.md) §1–§3 (Vector matching and Projected Volume principles)
> **Version**: v2.9.0

> **Language / 語言:** **English (Current)** | [中文](byo-prometheus-integration.md)

---

## Overview

This platform adopts a **non-invasive** design philosophy. If your organization already operates a self-managed Prometheus, Thanos, or VictoriaMetrics cluster, **you do not need to replace it**—your existing scrape configs, recording rules, and dashboards are fully preserved. No team retraining or operational workflow overhaul is required.

Simply complete the following **3 minimal integration steps** (approximately 12 minutes total), and your existing monitoring infrastructure will be ready to enable the dynamic threshold alerting engine:

| Step | Action | Estimated Time |
|------|--------|----------------|
| 1 | Inject `tenant` label | ~5 minutes |
| 2 | Scrape `threshold-exporter` | ~2 minutes |
| 3 | Mount Rule Pack ConfigMaps | ~5 minutes |

After integration, your Prometheus will gain: 1 relabel config, 1 scrape job, and one ConfigMap per Rule Pack (selectively mounted). **All existing scrape jobs, recording rules, and alerting rules remain completely unaffected.**

```mermaid
graph LR
    subgraph YP["Your Existing Prometheus"]
        P["Prometheus<br/>Server"]
    end

    subgraph NS["Your Namespaces"]
        T1["Tenant A<br/>(namespace)"]
        T2["Tenant B<br/>(namespace)"]
    end

    subgraph DA["Dynamic Alerting (Added)"]
        TE["threshold-exporter<br/>×2 HA :8080"]
        RP["Rule Pack<br/>ConfigMaps"]
    end

    NS -->|"① relabel_configs<br/>namespace → tenant"| P
    TE -->|"② scrape job<br/>/metrics"| P
    RP -->|"③ projected volume<br/>mount to /etc/prometheus/rules/"| P

    style DA fill:#e8f4fd,stroke:#1a73e8
    style YP fill:#f5f5f5,stroke:#666
```

---

## Prerequisite: Why Is the `tenant` Label Required?

The platform's core mechanism relies on `group_left` vector matching to compare **real-time tenant metrics** with **dynamic thresholds** emitted by `threshold-exporter`:

```promql
# Simplified example: trigger alert when connection usage (% of max_connections) exceeds the tenant's custom threshold
tenant:mysql_connection_usage:percent
  > on(tenant) group_left()
tenant:alert_threshold:mysql_connection_usage_percent
```

This requires both sides of the metrics to carry the **same `tenant` label**. The `user_threshold` metrics emitted by `threshold-exporter` inherently carry the `tenant` label, and Recording Rules normalize it into the `tenant:alert_threshold:*` series. However, metrics from your database exporters (such as mysqld_exporter, redis_exporter) **do not carry the `tenant` label by default**. If the `tenant` labels don't match, `group_left` silently returns an empty vector—no error message, no warning, and all alerts fail to fire. This is the hardest-to-diagnose failure mode: everything appears normal until alerting is actually needed.

---

## Step 1: Inject the `tenant` Label

### Objective

Ensure that your existing Prometheus-scraped database metrics all carry the `tenant` label, enabling them to be matched with `threshold-exporter`'s threshold vectors.

### Method: Using K8s Service Discovery's relabel_configs

In your existing `scrape_configs` (specifically the jobs scraping database exporters), add the following `relabel_configs`:

**Option A — Use Namespace as tenant name** (Recommended for 1:1 tenant-to-namespace architecture)

```yaml
scrape_configs:
  # ⛔ The job must be named tenant-exporters: every tenant rule pack selects
  # up{job="tenant-exporters"}, so under any other name healthy tenants page as absent.
  - job_name: "tenant-exporters"
    scrape_interval: 10s
    kubernetes_sd_configs:
      - role: endpointslice              # one target per pod, so a dead one reads up 0
    relabel_configs:
      # Keep only Services with the scrape annotation
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      # Pre-filter namespaces that cannot be tenants, to scrape less; which ones ARE tenants is
      # decided by the conf.d declarations, so the regex must cover every declared tenant's namespace
      - source_labels: [__meta_kubernetes_namespace]
        action: keep
        regex: "db-.+"                    # ← Adjust to a pattern covering all your tenant namespaces
      # Leave platform components to Step 2's platform-components: a platform chart in a
      # tenant namespace scraped here too would read job="tenant-exporters", lost to the platform alerts
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
      # Keep each pod's target on the annotated port only (the annotation must name the port the pod listens on)
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      # ⭐ Core: Inject namespace name as tenant label
      - source_labels: [__meta_kubernetes_namespace]
        target_label: tenant
      # #4763: the namespace the tenant's exporter runs in (diagnose finds its Pods by it, also when tenant is rewritten)
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
      # Which Service and pod a series came from; leave instance as Prometheus sets it (<pod IP>:<port>)
      - source_labels: [__meta_kubernetes_service_name]
        target_label: service
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
    metric_relabel_configs:
      # Names only the platform serves (thresholds, recorded results, kube-state-metrics, ...): never from a tenant's exporter
      - source_labels: [__name__]
        action: drop
        regex: "(custom|namespace_job|namespace_pod|rule_pack_kubernetes|tenant|tenant_consumergroup|tenant_consumergroup_topic|tenant_instance|tenant_version):.*|(alertmanager_|container_|da_|federation_revocation_|kube_|kubelet_|prometheus_|tenant_api_|vector_).*|custom_recipe_info|federation_gateway_revocation_load_errors|federation_gateway_revoked_set_missing|federation_gateway_revoked_set_reload_rejected|rule_pack_builtin_defaults_info|tenant_expected_exporter|tenant_federation_requests_total|tenant_log_query_requests_total|tenant_metadata_info|threshold_exporter_config_info|up|user_severity_dedup|user_silent_mode|user_slo_objective|user_state_filter|user_threshold|user_threshold_unset"
```

> **Series names only the platform serves** ([#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)): the closing `metric_relabel_configs` drops series a tenant's exporter serves under the platform's own names: threshold-exporter's series (thresholds, maintenance, silences, tenant metadata), what the recording rules write, and the series of kube-state-metrics, the kubelet and the other platform components. The rules select these by name. Let in, they allow a tenant to put itself in maintenance outside `conf.d`, and to stop other tenants' alerts. Every job that scrapes tenant exporters needs this step, with the regex copied as is. The prefixes `alertmanager_`, `container_`, `da_`, `federation_revocation_`, `kube_`, `kubelet_`, `prometheus_`, `tenant_api_` and `vector_` are dropped whole; an application's own names such as `user_logins_total` or `tenant_orders_total` are unaffected. Scrape kube-state-metrics and the platform components in jobs of their own, not in this one.

> **The standard tail** ([#4883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4883)): the `namespace`, `pod` and `job` labels the scrape contract reads have one fixed spelling. The last step that writes the label is a verbatim copy from its meta label (`source_labels: [__meta_kubernetes_…]` → `target_label`, no `regex` or `replacement`), immediately followed by a `keep` requiring it non-empty. Nothing may rewrite it afterwards (`metric_relabel_configs` included), the job may not set `honor_labels: true`, and no step may write a `__meta_*` label (except a `labelmap` of Kubernetes labels or annotations onto their own names). A target whose meta label is empty (an endpoint with no Pod, say) is therefore dropped rather than scraped with the exporter's own `pod`. `check_scrape_reachability` judges any other spelling red, even one with the same result. That check reads only this repo's own `k8s/03-monitoring/configmap-prometheus.yaml`, never your Prometheus config, so it has no exemption mechanism: a config of yours spelled otherwise is not refused by any tool, but what reads these labels (`diagnose`'s Pod check, say) is then not guaranteed.

> **Prerequisites (per-pod scrape)**: Prometheus ≥ 2.42 (the scrape config uses `keepequal`, the rule packs use `keep_firing_for`), and its ServiceAccount needs list/watch on `endpointslices` in `discovery.k8s.io` (without it service discovery is empty and `TenantExporterJobAbsent` fires). A Service's `prometheus.io/port` must name the port **the pod listens on**; a Service without that annotation is not scraped. `instance` is `<pod IP>:<port>`: silences or dashboards written against `instance=<namespace>` must use `tenant` instead.

**Option B — Use custom Label as tenant name** (For architectures where multiple tenants share a namespace)

```yaml
relabel_configs:
  # Read tenant name from the Service's K8s label
  - source_labels: [__meta_kubernetes_service_label_tenant]
    target_label: tenant
```

> **⚠️ Important**: The value of the `tenant` label must exactly match the tenant name in the `threshold-exporter` ConfigMap (e.g., `db-a`, `db-b`). Use the names generated by `scaffold_tenant.py` as the baseline.

> **Cluster identity `da_cluster`**: the shipped rules evaluate per (tenant, cluster) ([ADR-401](../adr/401-multi-cluster-deployment.en.md)). One line under this Prometheus' `global.external_labels` is all it takes — nothing in the scrape jobs (the one exception is at the end of this note: a central Prometheus that also scrapes tenant exporters itself):
>
> ```yaml
> global:
>   external_labels:
>     da_cluster: cluster-a   # this cluster's id; a single cluster sets it too, one fixed value
> ```
>
> With prometheus-operator it goes in the Prometheus CR's `spec.externalLabels`. Prometheus adds external labels to alerts sent to Alertmanager, to `/federate` and to remote write, so both alerts and a central Prometheus can tell clusters apart. Once it is live, `da-tools byo-check prometheus --prometheus <url>` (or `da-tools federation-check edge --prometheus <url>`) checks that this line is set: both read the configuration the running Prometheus loaded and fail when `external_labels.da_cluster` has no value. A tenant that declares the exporters it expects per cluster (`_expected_exporters: [mariadb@cluster-a, mariadb@cluster-b]`) writes this value after `@`; per-cluster absence is judged on the central Prometheus that receives every cluster's data (the known limits in [ADR-401](../adr/401-multi-cluster-deployment.en.md)). When the central Prometheus **also** scrapes tenant exporters directly, `global.external_labels.da_cluster` does not label the series it scrapes locally (an external label is added only to data that leaves the Prometheus); that scrape job has to set `da_cluster` itself (`labels` under `static_configs`, or `relabel_configs`). Otherwise the presence series without `da_cluster` counts as present for every cluster declared for that tenant and kind, and an absent cluster does not alert. A deployment that receives data through federation only changes nothing and keeps using the edge's external label.

### Verification

```bash
# Confirm metrics carry the tenant label
curl -s 'http://<your-prometheus>:9090/api/v1/query?query=up{tenant!=""}' \
  | jq '.data.result[] | {tenant: .metric.tenant, instance: .metric.instance}'
```

**✅ Success Criteria**: Each tenant's metrics carry the correct `tenant` label value. If no results, check target discovery and relabel_configs.

### Advanced: Flexible Tenant-Namespace Mapping

Option A assumes 1:1 (one namespace = one tenant). The platform also supports other mapping patterns:

- **N:1 (multiple Namespaces → one Tenant)**: For example, `db-a-read` and `db-a-write` unified as `db-a`. Use regex to extract the tenant prefix:
  ```yaml
  - source_labels: [__meta_kubernetes_namespace]
    target_label: tenant
    regex: "(db-[^-]+).*"
    replacement: "$1"
  ```

- **Shared Namespace (one Namespace → multiple Tenants, each with its own exporter)**: use Option B with Service labels/annotations to distinguish tenants.
- **One database instance → multiple Tenants (1:N)**: not supported yet; planned ([#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)). Until then, write `metric_relabel_configs` at scrape time yourself; see [ADR-402](../adr/402-tenant-mapping-topologies.en.md).

**Key Constraint**: Regardless of mapping strategy, the `tenant` label value must exactly match the tenant key in the `threshold-exporter` ConfigMap. See [Design Document §2.3](../design/config-driven.en.md#23-tenant-namespace-mapping) and [ADR-402](../adr/402-tenant-mapping-topologies.en.md) for details.

---

## Step 2: Scrape threshold-exporter

### Objective

Enable your Prometheus to know where to read dynamic threshold metrics (the `user_threshold` series).

### Configuration

Add a new scrape job to your `prometheus.yml`:

```yaml
scrape_configs:
  # ... your existing jobs ...

  # ⭐ Platform components (threshold-exporter and the rest): discovered by the platform
  # label the chart puts on the Service, with no namespace list — found wherever the
  # chart is installed (helm -n).
  - job_name: "platform-components"
    scrape_interval: 15s
    kubernetes_sd_configs:
      - role: endpointslice              # one target per pod, so a dead one reads up 0
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: keep
        regex: "platform"
      # Keep each pod's target on the annotated port only
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      # ⛔ job from the Service name: the platform alerts select up{job="threshold-exporter"}, the final job label
      - source_labels: [__meta_kubernetes_service_name]
        target_label: job
      - source_labels: [job]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
      # The platform alerts group and join on namespace, as a ServiceMonitor writes it
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
```

> **Do not scrape the Service address statically**: `static_configs` with `threshold-exporter.monitoring.svc…:8080` is one target, and each scrape lands on whichever replica the Service picks. A dead replica never reads `up 0`, and `ThresholdExporterTooFewReplicas` (fewer than 2 replicas with `up == 1`) keeps firing for a healthy pair. The job above has one target per pod; both replicas serve the same thresholds, and the rules aggregate them away.

> **Prerequisites**: as in Step 1, Prometheus ≥ 2.42 and `endpointslices` list/watch for its ServiceAccount.

> **Who can set the platform label**: the job above keeps a Service labelled `dynamic-alerting.io/scrape: platform` in any namespace, and believes the `tenant` it serves. Whoever can set that label can serve thresholds and maintenance state for any tenant. Where tenants can create or change Services, apply the optional admission policy: such a Service is then allowed only in a namespace marked as the platform's. It needs Kubernetes 1.30 or later. Label the namespaces before applying it, or those platform charts can no longer be installed or upgraded.
>
> ```bash
> # 1. List the Services that carry the label: each one should be a platform chart's. Delete
> #    any that is not — the policy does not remove what already exists
> #    (Prometheus reads every symbol in a label key as `_`, so look-alike keys count too)
> kubectl get svc -A -o json | jq -r '.items[]
>   | select(any((.metadata.labels // {}) | to_entries[]; .value == "platform"
>       and (.key | gsub("[^a-zA-Z0-9]"; "_")) == "dynamic_alerting_io_scrape"))
>   | "\(.metadata.namespace)/\(.metadata.name)"'
> # 2. Mark every platform namespace listed above
> kubectl label namespace monitoring dynamic-alerting.io/platform=true
> # 3. Apply the policy (a file in this repository)
> kubectl apply -f k8s/admission/platform-scrape-label.yaml
> # 4. Run step 1 again: a Service labelled before the policy applied is not removed
> ```
>
> The restriction holds only while tenants cannot create namespaces, change a namespace's labels, or change the policy and its binding ([Cross-Tenant ConfigMap Hardening Baseline](../cross-tenant-configmap-hardening.en.md) §2.1, second rule). Do not install a platform chart in a tenant's namespace: once that namespace is marked, its tenant is no longer restricted.

> **NetworkPolicy**: the chart creates a NetworkPolicy for the exporter that, by default, restricts ingress to the metrics port **without restricting the source** (`networkPolicy.allowExternal: true`) — the chart cannot know your Prometheus's pod labels, and a wrong guess silently cuts the scrape. To admit only your Prometheus, set `networkPolicy.allowExternal: false` and fill in `networkPolicy.prometheusNamespace` (the namespace it runs in) and `networkPolicy.prometheusPodLabels` (its pod labels); both must be non-empty, or the chart refuses to render.

### Verification

```bash
# Confirm target status is UP and threshold metrics are queryable
curl -s 'http://<your-prometheus>:9090/api/v1/query?query=up{job="threshold-exporter"}' \
  | jq '.data.result[] | {instance: .metric.instance, up: .value[1]}'

curl -s 'http://<your-prometheus>:9090/api/v1/query?query=user_threshold{component="mysql", metric="connection_usage_percent"}' \
  | jq '.data.result[] | {tenant: .metric.tenant, value: .value[1]}'
```

**✅ Success Criteria**: `up{job="threshold-exporter"}` has one series per replica (2 by default, each with its own `instance`), all `1`; `user_threshold` metrics are queryable. A single series usually means the Service address is still scraped.

---

## Step 3: Mount Rule Pack ConfigMaps

### Objective

Load pre-written Recording Rules + Alert Rules into your Prometheus to enable dynamic threshold matching.

### Available Rule Packs

<!-- BYO_RULEPACK_TABLE_START -->
| ConfigMap Name | Contents | Rules |
|---|---|---|
| `prometheus-rules-mariadb` | `mariadb-recording.yml`, `mariadb-alert.yml` | 19R + 24A |
| `prometheus-rules-kubernetes` | `kubernetes-recording.yml`, `kubernetes-alert.yml` | 58R + 28A |
| `prometheus-rules-redis` | `redis-recording.yml`, `redis-alert.yml` | 17R + 20A |
| `prometheus-rules-mongodb` | `mongodb-recording.yml`, `mongodb-alert.yml` | 11R + 13A |
| `prometheus-rules-elasticsearch` | `elasticsearch-recording.yml`, `elasticsearch-alert.yml` | 16R + 17A |
| `prometheus-rules-oracle` | `oracle-recording.yml`, `oracle-alert.yml` | 15R + 13A |
| `prometheus-rules-db2` | `db2-recording.yml`, `db2-alert.yml` | 18R + 13A |
| `prometheus-rules-clickhouse` | `clickhouse-recording.yml`, `clickhouse-alert.yml` | 20R + 15A |
| `prometheus-rules-postgresql` | `postgresql-recording.yml`, `postgresql-alert.yml` | 15R + 18A |
| `prometheus-rules-kafka` | `kafka-recording.yml`, `kafka-alert.yml` | 12R + 8A |
| `prometheus-rules-rabbitmq` | `rabbitmq-recording.yml`, `rabbitmq-alert.yml` | 16R + 13A |
| `prometheus-rules-jvm` | `jvm-recording.yml`, `jvm-alert.yml` | 12R + 10A |
| `prometheus-rules-nginx` | `nginx-recording.yml`, `nginx-alert.yml` | 9R + 9A |
| `prometheus-rules-blackbox` | `blackbox-recording.yml`, `blackbox-alert.yml` | 8R + 6A |
| `prometheus-rules-platform` | `platform-alert.yml` | 1R + 68A |
| `prometheus-rules-liveness` | `liveness-alert.yml` | 1R + 7A |
| `prometheus-rules-operational` | `operational-alert.yml` | 0R + 3A |
<!-- BYO_RULEPACK_TABLE_END -->

> ℹ️ This table is generated by `scripts/tools/dx/generate_byo_rulepack_table.py` from the projected volume in `k8s/03-monitoring/deployment-prometheus.yaml` (ConfigMap names and file lists) plus the Rule Pack source YAML (rule counts). **Do not edit it by hand** — the `byo-rulepack-table-check` hook will reject that. Mount a new Rule Pack into the projected volume and the row appears here on its own.

> **You only need to mount rule packs relevant to your environment.** For example, if you only use MariaDB and Redis, mount only those two. Unmounted rule packs incur near-zero evaluation cost even if mounted (no matching metrics), but selective mounting keeps configurations clear.

### Configuration: Direct ConfigMap Mounting

Mount rule pack ConfigMaps to your Prometheus Pod and declare the read paths in the configuration.

**Step 3a — Create the rule ConfigMaps**

```bash
for f in k8s/03-monitoring/configmap-rules-*.yaml; do kubectl apply -f "$f"; done
kubectl get configmap -n monitoring | grep prometheus-rules
```

These files are fixed to `monitoring`. The ConfigMaps must be in the same namespace as Prometheus; if yours is different, use this instead:

```bash
for f in k8s/03-monitoring/configmap-rules-*.yaml; do
  sed 's/^  namespace: monitoring$/  namespace: <the namespace Prometheus runs in>/' "$f" | kubectl apply -f -
done
```

If a rule pack that the next step requires is missing, the Prometheus Pod does not start; if an `optional: true` one is missing, Prometheus starts normally without those rules.

**Step 3b — Modify Prometheus Deployment/StatefulSet**

`platform`, `liveness` and `operational` are required, and must not be `optional: true`; mount the database rule packs you need.

Add a Projected Volume (or individual Volumes) to your Prometheus's `volumes` section:

```yaml
# Projected Volume (recommended: consolidates all rule packs into a single mount point)
volumes:
  - name: dynamic-alert-rules
    projected:
      sources:
        - configMap:
            name: prometheus-rules-mariadb
            optional: true                     # ← Do not prevent Prometheus startup if rule pack is missing
            items:
              - key: mariadb-recording.yml
                path: mariadb-recording.yml
              - key: mariadb-alert.yml
                path: mariadb-alert.yml
        - configMap:
            name: prometheus-rules-redis
            optional: true
            items:
              - key: redis-recording.yml
                path: redis-recording.yml
              - key: redis-alert.yml
                path: redis-alert.yml
        # ... Add the other database packs you need, and the three required ones
```

Add to the Prometheus container's `volumeMounts`:

```yaml
volumeMounts:
  - name: dynamic-alert-rules
    mountPath: /etc/prometheus/rules/dynamic-alerts
    readOnly: true
```

**Step 3c — Modify prometheus.yml**

Declare the new rules directory in `rule_files`:

```yaml
rule_files:
  - "/etc/prometheus/rules/*.yml"                    # Your existing rules (do not touch)
  - "/etc/prometheus/rules/dynamic-alerts/*.yml"     # ⭐ Added: Dynamic threshold rule packs
```

**Step 3d — Trigger Prometheus Reload**

```bash
# Method 1: Via lifecycle API (requires --web.enable-lifecycle)
curl -X POST http://<your-prometheus>:9090/-/reload

# Method 2: Send SIGHUP
kill -HUP $(pidof prometheus)
```

### Verification

```bash
# Confirm rules are loaded and no evaluation errors
curl -s 'http://<your-prometheus>:9090/api/v1/rules' \
  | jq '[.data.groups[].rules[] | select(.lastError != "")] | length'
# Expected: 0 (no errors)
```

**✅ Success Criteria**: All rule groups are loaded, no evaluation errors, and recording rules produce normalized metrics correctly.

---

## End-to-End Verification Checklist

After completing the three steps above, use the automated verification tool for one-command end-to-end checking:

```bash
# Automated verification (recommended)
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090

# JSON output (for CI)
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090 --json
```

The tool automatically checks: cluster identity (`external_labels.da_cluster`) → tenant label injection → threshold-exporter scrape → user_threshold metrics → Rule Pack loading → recording rules output → vector matching → MariaDB `max_connections`. Displays `PASS` when all items pass.

The first item, `cluster_identity`, reads the configuration this Prometheus actually loaded (`/api/v1/status/config`): it passes and shows the value when `global.external_labels.da_cluster` has one; with no value it fails (exit code `1`) and the message says where to add it, a single cluster included (see "Cluster identity" in Step 1). When the configuration cannot be read (an endpoint error, an answer in the wrong shape, an answer that is not a Prometheus configuration) the item is also listed as failed, the message says "not read" rather than "not set", and the exit code is `2`. Pointed at a query layer (Thanos Querier, VictoriaMetrics, for example), where the endpoint has no `/api/v1/status/config` (HTTP 404), the item is a skip that does not affect the exit code, and its message tells you to check each Prometheus behind it with `da-tools federation-check edge --prometheus <url>`; this behaviour has not been measured against a real Thanos or VictoriaMetrics.

When the configuration is read, the next item, `external_labels_tenant`, checks that the same external labels do **not** contain `tenant`: Prometheus adds every external label to each alert it sends to Alertmanager, so `tenant` there puts a tenant on every platform alert, and an inhibit a tenant's alert triggers can then silence them. With a value it fails (exit code `1`) and the message names the value; the scrape writes `tenant` on tenant series, so no external label is needed ([#4434](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4434)). `federation-check edge` makes the same judgement as `edge_external_tenant`, and `onboard-platform` prints a `WARN` line in Phase 3 when it reads one, with the exit code unchanged.

The next item, `reserved_series`, checks that every scrape job in the same configuration that writes `tenant` (and any job named `tenant-exporters`) drops the series names only the platform serves (explained in Step 1). A `keep` list of your own that already shuts these names out passes; only `keep` / `drop` steps that match on `__name__` alone are read. A `tenant` that comes from `labelmap`, `file_sd` or the exporter itself is not seen, so check such a job yourself. A job whose `metrics_path` ends in `/federate` or `/probe`, or that discovers nodes, is not judged. Otherwise it fails (exit code `1`), and the message names the job and the step to add. `federation-check edge` makes the same judgement as `edge_reserved_series` ([#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)).

The last item runs only when `mysql_global_status_threads_connected` exists (otherwise it is a skip): MariaDB connection usage is `threads_connected ÷ max_connections`, and the denominator `mysql_global_variables_max_connections` comes from mysqld_exporter's `global_variables` collector (on by default, `--collect.global_variables`). An instance that lacks it, or reads 0, drops out of the ratio and its `MariaDBHighConnections` / `Critical` never fire, so the item is a warn that names the collector.

> **Manual verification**: If you need step-by-step manual confirmation, the core verification is the vector matching test:
> ```bash
> curl -s 'http://<prometheus>:9090/api/v1/query?query=tenant%3Amysql_connection_usage%3Apercent%20-%20on(tenant)%20tenant%3Aalert_threshold%3Amysql_connection_usage_percent' \
>   | jq '.data.result[] | {tenant: .metric.tenant, diff: .value[1]}'
> # Empty result → tenant label mismatch, go back and check Step 1
> ```

---

## Quick Verification with da-tools CLI

Beyond the `byo-check` automated verification above, `da-tools` provides additional diagnostic tools:

```bash
export PROMETHEUS_URL=http://prometheus.monitoring.svc.cluster.local:9090

# Check specific alert status
da-tools check-alert MariaDBHighConnections db-a

# Observe existing metrics, get threshold recommendations
da-tools baseline --tenant db-a --duration 300

# Tenant health check (exporter status + operational mode)
da-tools diagnose db-a

# One-stop config validation (YAML + schema + routes + custom rules)
da-tools validate-config --config-dir /data/conf.d
```

> **Tip**: `da-tools` doesn't require cloning the entire project, just `docker pull ghcr.io/vencil/da-tools:v2.9.0` is enough.

---

## Advanced: Disk-Fill Alerts (Disk-Fill Recipes, requires CSI)

Let tenants self-serve "disk is filling up" alerts — a `forecast` (predict exhaustion N hours out) or `ratio` (usage over a threshold) recipe over a PVC's `kubelet_volume_stats_*` metrics. This is an **optional** capability with one **hard prerequisite** — read the prerequisite before deciding to enable it.

### Prerequisite: a CSI driver implementing NodeGetVolumeStats

`kubelet_volume_stats_*` is produced by the kubelet via CSI's `NodeGetVolumeStats`. **Without it, the metrics simply do not exist** — a disk recipe compiles fine but **never fires** in the cluster (fail-silent).

- ❌ kind's default `local-path` (hostPath) does **not** implement it → zero volume-stats.
- ✅ Cloud CSI drivers (EBS / PD / Azure Disk…) and `csi-driver-host-path` do → metrics flow normally.
- **How to check**: query your Prometheus — if `kubelet_volume_stats_available_bytes` returns **no** series at all, your storage backend has no kubelet MetricsProvider. To confirm cluster capability *before* configuring scraping, see the internal spike [`tests/manual/disk-stats-spike/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/tests/manual/disk-stats-spike) (it deploys a PVC + pod and checks directly whether the kubelet emits volume-stats).

> **Why only 1:1 tenant attribution** (disk / PVC / node infrastructure metrics do not support N:1): see [ADR-402 Tenant-Mapping Topologies](../adr/402-tenant-mapping-topologies.md).

### Step A: Scrape kubelet volume-stats

volume-stats carry `namespace` and `persistentvolumeclaim` natively, not `tenant`. Add a scrape job for the kubelet's main `/metrics` endpoint that keeps the tenant namespaces' series. **Do not** write `namespace` into `tenant`: the platform's rules and recipes derive the tenant from `namespace` (one namespace, one tenant), the way kube-state-metrics' series are read. A `tenant` written at scrape makes a tenant's custom rules select nothing on these series, and `byo-check` warns about it. `namespace` is a **native metric label** on kubelet metrics, so the keep goes in `metric_relabel_configs`:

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
      # Pre-filter volume-stats of non-tenant namespaces (same idiom as Step 1; only a pre-filter:
      # the packs judge just the tenants declared in conf.d, and CustomRecipeDiskInert names a declared one dropped here)
      - source_labels: [namespace]
        action: keep
        regex: "db-.+"                     # ← change to a pattern covering ALL your cluster's tenant namespaces!
      - source_labels: [__name__]
        action: keep
        regex: "kubelet_volume_stats_.*"
```

> The platform's own reference deployment already ships this job; for the full runnable version see `kubelet-volume-stats` in [`k8s/03-monitoring/configmap-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-prometheus.yaml). The job needs `nodes/proxy` RBAC (same as the existing kubelet-cadvisor job). On a non-CSI cluster it is **harmless** — the `metric_relabel_configs` keeps drop everything to 0 series.

### Step B: A tenant declares a disk recipe

Declare it in the tenant's conf.d `_custom_alerts` (forecast ratio mode — predict the PVC filling within the horizon):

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

For the full example (threshold / rate / ratio / p99 / absence / `==` recipes) see [`recipes/examples/conf.d/shop-a.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/examples/conf.d/shop-a.yaml); for recipe syntax, per-mode semantics, and safe-adoption guidance (incl. the dead-exporter blind spot) see [Custom Rule Governance](../custom-rule-governance.md). After editing, recompile the rule pack with [`da-tools compile-custom-alerts --config-dir <your conf.d> --out <rule pack>`](../cli-reference.en.md#compile-custom-alerts) and have Prometheus load it (`make custom-alerts-compile` compiles only this repository's own conf.d).

### Step C: Verify

```bash
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090
```

`byo-check`'s disk-recipe step checks whether **tenants that declared a disk recipe AND have Running pods actually receive volume-stats from their namespaces**. When they don't, it names what to check: CSI and the scrape job.

**✅ Pass criteria**: the disk-recipe step is `pass` (or `skip` when no tenant has declared a disk recipe yet).

### When it breaks: the `CustomRecipeDiskInert` alert

Even if you skip the byo-check above, the platform has a runtime safety net: when a tenant has **declared a disk recipe, has a Running pod, but the attributed volume-stats are absent**, `CustomRecipeDiskInert` fires and lists the three most common causes in order:

1. the workload mounts no persistent volume (most common; e.g. a stateless Pod, a PVC stuck `Pending`, or a StatefulSet missing `volumeClaimTemplates`) → check the tenant's deployment;
2. the kubelet volume-stats scrape job is missing, or it does not keep the tenant's namespace (Step A skipped);
3. the CSI driver does not implement NodeGetVolumeStats (prerequisite unmet).

When one tenant runs in several clusters, this alert is judged per cluster ([ADR-401](../adr/401-multi-cluster-deployment.en.md), "One tenant in several clusters"): on a Prometheus that holds every cluster's data, it fires once for each cluster where the tenant has a Running pod and no volume-stats, and the alert's `da_cluster` and annotations say which one; "no volume-stats" means either of `kubelet_volume_stats_available_bytes` and `kubelet_volume_stats_capacity_bytes` is missing, so finding one of them is not enough; volume-stats in another cluster do not keep it quiet. Check the three causes above in that cluster.

> **Capability boundary (honest)**: volume-stats reflect the tenant's view of **logical** quota. A thin-provisioned backing pool that is physically full (while `volume_stats` still reports free space and I/O has frozen) is out of scope for this alert and should be defended by the platform SRE via `node_filesystem_*` / CSI controller metrics (the infrastructure view).

---

## Advanced: Disk IOPS / Throughput Alerts (Per-Container Disk I/O Recipes)

Let tenants alert on disk-I/O spikes — runaway queries, backup storms, and similar anomalies — with a `rate` recipe over `container_fs_*` (read/write ops or bytes).

> **⚠ Understand the boundaries first (honest)**: this signal is **weaker than capacity (disk-fill) and environment-dependent** — confirm it works on YOUR cluster before relying on it:
> - **Per-CONTAINER, NOT per-PVC**: `container_fs_*` comes from cAdvisor's cgroup blkio and **cannot be tied to a specific PVC** ([cAdvisor #3588](https://github.com/google/cadvisor/issues/3588)). A multi-PVC pod can't be split — you only see the container total.
> - **Network storage is invisible**: cgroup blkio only counts block-layer I/O. **Network volumes (NFS / EFS / Azure Files) go through the network stack, bypass blkio → `container_fs` is always 0** ([cAdvisor #1702](https://github.com/google/cadvisor/issues/1702)). Such environments **cannot** use this alert (byo-check says so loudly).
> - **It is not saturation**: raw IOPS/throughput ≠ "disk saturated" (that is node-level %util / latency — a platform-SRE concern, not splittable per tenant). Use it as an **anomaly-relative-to-baseline** signal (`da-tools baseline` for a recommended threshold), not an absolute SLA.

### Step A: Scrape container_fs

The platform's reference `kubelet-cadvisor` job already adds `container_fs_{reads,writes}_total` + `_bytes_total` to its keep and drops `container=""`/`"POD"` (to avoid pod-root double-counting); it writes no `tenant`, for the reason given in the disk-fill Step A — see the `kubelet-cadvisor` job in [`k8s/03-monitoring/configmap-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-prometheus.yaml). A BYO Prometheus should mirror it (tight keep + container drop; do NOT use a broad `container_fs_.*` — the `device` label blows up cardinality). The same keep must also include `container_cpu_cfs_throttled_periods_total` + `container_cpu_cfs_periods_total` (the data source for the CFS-throttle alert `PodContainerCPUThrottled`; only cpu-limited containers emit them, a cardinality subset of the cpu-usage series, #944).

### Step B: A tenant declares an IOPS recipe

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: rate
        name: disk_write_iops_high
        metric: container_fs_writes_total      # ops/s; use _bytes_total for throughput
        op: ">"
        window: 5m
        threshold: "500:warning"               # ★ derive from da-tools baseline, don't guess
        selectors:
          container: "mariadb"                 # ★ strongly recommended: pin to the DB container (avoid sidecar noise)
```

> The recipe aggregates to the tenant level (`sum by(tenant, …) (rate(...))`), collapsing device/pod; `selectors.container` pins it to your DB container so you only see its I/O.

### Step C: The Fidelity Gate (mandatory before relying on it)

Whether container_fs can actually **see** I/O on your cluster is answerable only empirically. BEFORE relying on this alert:

```bash
# 1) Run a representative load (your real workload, or sysbench/pgbench)
# 2) During it, confirm container_fs tracks the load via byo-check:
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090
#   step5_disk_iops_recipe_prereq:
#     pass → container_fs arrives for the declaring tenants = the signal is high-fidelity, safe to enable
#     fail → none arrives (not scraped, or storage bypasses blkio) → unusable here, do not rely on it
```

**✅ Pass criteria**: byo-check's `step5` is `pass`, and during the load `rate(container_fs_reads_total{namespace="<you>"}[5m])` **or** `..._writes_total` shows sane non-zero values (a read-heavy workload need only show reads — matching the gate's reads-OR-writes). **If it fails / both are 0, honestly do NOT enable it** — an I/O alert that measures nothing is more dangerous than none.

> **Re-run after infrastructure changes**: a cgroup version change (v1→v2 migration) or a storage-driver swap alters the underlying blkio accounting — re-running this fidelity gate re-verifies that container_fs is still high-fidelity on the new setup, with no static assumption to trust.

### When it breaks: byo-check step5 reports fail

Check in order: (1) is `container_fs_*` in the cadvisor scrape keep, and is the tenant's namespace kept (Step A); (2) does your storage go over the network (NFS/EFS) and thus **bypass cgroup blkio** — then container_fs is structurally 0, and the platform SRE should monitor node-level `node_disk_*` instead; (3) is the tenant workload actually writing to disk (baseline should be non-zero under load).

> **Node-level saturation is platform-SRE scope**: true "disk saturated" (%util, await/latency) is node/device-level and can't be split per tenant — the platform SRE monitors it with `node_disk_*`. It is out of scope for this tenant recipe (same as disk-fill's thin-provisioning boundary).

---

## Advanced: Endpoint Probes (blackbox_exporter)

The `prometheus-rules-blackbox` rule pack asks whether an endpoint can be reached from outside: failed probes, certificates about to expire, slow answers. It needs a [blackbox_exporter](https://github.com/prometheus/blackbox_exporter) that you deploy, and a job that hands it the endpoints. For the design and its trade-offs see [ADR-111](../adr/111-endpoint-probes.en.md).

### Step A: Add the Probe Job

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
      # what is actually connected to is blackbox_exporter: write your address
      - target_label: __address__
        replacement: "blackbox-exporter.monitoring:9115"
      # ⛔ the rules read only the probes with job="tenant-exporters"
      - target_label: job
        replacement: tenant-exporters
```

- One `targets` entry per endpoint; the endpoints of one tenant can share a group.
- When several modules or several blackbox_exporters probe one endpoint, give each job a label that tells them apart (`module`, for example); otherwise their results land in one series. The endpoint fails when any of them fails.
- Whoever maintains the Prometheus configuration maintains the endpoint list. Do not let tenants fill in `target`: blackbox_exporter connects to any address it is given, services inside the cluster included. Do not expose its `/probe` publicly either.
- Only a module that verifies certificates (the default) can tell that a certificate is not valid. For certificates signed by an internal CA, name that CA in the module's `tls_config.ca_file`.

With Prometheus Operator, use a `Probe` resource instead; see [Prometheus Operator Integration](operator-prometheus-integration.en.md).

### Step B: Declare the Tenant and Its Thresholds

```yaml
tenants:
  db-a:
    _expected_exporters: [blackbox]          # alerts when probing stops altogether; add it to the list you already have
    blackbox_cert_expiry_days: "21"          # optional, 14 days by default; lower it for certificates that live only days
    blackbox_probe_duration_seconds: "2"     # no default; without it there is no slow-probe alert
```

### Step C: Verify

```bash
# One row per endpoint, value 1
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=probe_success{job="tenant-exporters"}' | jq '.data.result[] | {tenant: .metric.tenant, endpoint: .metric.instance, value: .value[1]}'
```

When a probe fails, run it once by hand with the same module; `debug=true` lists every step: `curl -G 'http://<blackbox_exporter>:9115/probe' -d module=http_2xx -d debug=true --data-urlencode 'target=https://shop.example.com/healthz'`.

## Advanced: Integration with Thanos / VictoriaMetrics

The platform's rule packs use only standard PromQL, so Thanos Ruler and vmalert load them as is. VictoriaMetrics evaluates a few cases differently from Prometheus (the recorded differences are in §3.1 and §3.2 of the [VictoriaMetrics integration guide](victoriametrics-integration.en.md)):

**Thanos**: Rule packs can be loaded into Thanos Ruler. Ensure Thanos Querier can query both tenant metrics and `threshold-exporter` metrics (both StoreAPIs must be registered).

**VictoriaMetrics**: Use vmalert to load rule packs. Threshold metrics are scraped via VMAgent's `scrape_configs` (configuration method identical to native Prometheus).

---

## Prometheus Operator Integration

> Using Prometheus Operator (kube-prometheus-stack)? See the [Prometheus Operator Integration Guide](prometheus-operator-integration.en.md) for complete CRD generation tools, validation procedures, and GitOps integration guidance.

---

## FAQ

**Q: After integration, do I need to restart Prometheus?**
A: No. If you enable `--web.enable-lifecycle`, `curl -X POST /-/reload` performs a hot reload. ConfigMap changes are also automatically synced to Pod mount paths by Kubelet (typically 1–2 minute delay).

**Q: Can I mount only some rule packs?**
A: Yes, add only the ones you need; optional rule packs use `optional: true`, and an unmounted one has no impact on Prometheus. The liveness, operational and platform packs are required: always mount them, without `optional`, or Silent Mode and the tenant-exporter liveness alerts disappear without a trace.

**Q: kube-state-metrics and cAdvisor are scraped for the whole cluster; must I narrow them to the tenants' namespaces first?**
A: The verdicts are the same; the query cost is not. The Kubernetes rule pack keeps only the tenants' namespaces, but Prometheus has to read every series before it can drop the rest. Measured on one machine with 50 tenants and two containers per pod, one evaluation of all its recording rules (every 15 seconds by default) takes 0.04 s with only the tenants scraped, 0.26 s with 1,000 other pods, 1.7 s with 5,000 and 3.5 s with 10,000. With thousands of other pods, keep only the tenants' namespaces at scrape time. Keep the series without a `namespace` label too (`kube_node_*` and the like): the pack uses them as the CPU denominator and for node conditions, and a plain `keep` on `namespace` drops them.

**Q: Will my existing alerting rules conflict?**
A: No. Dynamic threshold rule packs use independent metric namespaces (`user_threshold`, `user_state_filter`, `tenant:*` recording rules) and won't conflict with your existing rules. However, we recommend running both in parallel during the Shadow Monitoring phase (see [Shadow Comparison and Cutover](../shadow-monitoring-sop.md)) before switching.

**Q: Does threshold-exporter need to be deployed in my cluster?**
A: Yes. `threshold-exporter` must access tenant ConfigMaps, so it must be deployed in the same cluster, by default in the `monitoring` namespace; the chart's resources follow `helm -n`, and the platform Prometheus discovers the Service by its `dynamic-alerting.io/scrape: platform` label in any namespace. It is a lightweight Go binary deployed as HA ×2 replicas with extremely low resource consumption (< 50MB RSS).

**Q: What if I use a multi-cluster Thanos architecture?**
A: `threshold-exporter` is deployed in the data cluster (near tenant ConfigMaps). Thanos Sidecar automatically uploads threshold metrics to the Object Store. Rule packs are loaded into Thanos Ruler, which performs cross-cluster vector matching via Thanos Querier.
