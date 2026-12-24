---
title: "Federation Integration Guide"
tags: [federation, multi-cluster]
audience: [platform-engineer]
version: v2.9.0
lang: en
---
# Federation Integration Guide

> **Language / 語言：** **English (Current)** | [中文](federation-integration.md)

> **v2.9.0** — Central Evaluation architecture: central threshold-exporter + multi-edge Prometheus scrape. §2–§7 describes Central Evaluation; §8 describes Edge Evaluation.

## 1. Overview

This document describes the deployment architecture of the Dynamic Alerting platform in multi-cluster environments. The core principle is **centralized threshold management with edge-local metrics collection**, implemented through Prometheus federation or remote-write to achieve unified global alerting.

### 1.1 Applicable Scenarios

The Central Evaluation architecture (scope of this document) applies to the following conditions:

- Multiple Kubernetes clusters (edge/branch/regional), each running databases and business workloads
- Need for unified alert threshold management and notification routing
- Central SRE/NOC team responsible for global monitoring
- Each edge cluster already has or will deploy Prometheus + DB exporter

Not applicable: single-cluster deployments (refer directly to main README), Edge Evaluation with Rule Pack stratification (see §8).

### 1.2 Architecture Choice: Central Evaluation vs Edge Evaluation

| Aspect | Central Evaluation | Edge Evaluation |
|--------|--------------------------------|------------------------------|
| threshold-exporter Location | Central cluster | Central cluster (with edge evaluation, edges pull the series of §8.4 from central) |
| Rule Pack Evaluation Location | Central Prometheus | Edge Prometheus |
| Data Transfer | federation / remote-write raw metrics | federation / remote-write recording rule results |
| Latency | Affected by scrape interval × 2 | Near real-time |
| Complexity | Low (single-point deployment) | High (Rule Packs need partitioning) |
| Suitable Scale | < 20 edge clusters | 20+ edge clusters or high-latency cross-region |

This document focuses on the Central Evaluation architecture (§2–§7). The Edge Evaluation architecture (§8) partitions Rule Packs to edge clusters for lower latency at scale.

## 2. Architecture Diagram

```mermaid
graph TB
    subgraph Central["Central Cluster"]
        TE["threshold-exporter<br/>conf.d/*.yaml<br/>×2 HA replicas"]
        CP["Central Prometheus<br/>• scrape threshold-exporter<br/>• federation / remote-write<br/>• Rule Packs (all parts)<br/>• Alert evaluation"]
        AM["Alertmanager<br/>generated routes.yaml"]
        CP -->|"scrape :8080"| TE
        CP -->|alert rules| AM
    end

    subgraph EdgeA["Edge Cluster A"]
        PA["Prometheus + DB exporter<br/>relabel: tenant=db-a, cluster=edge-a"]
    end
    subgraph EdgeB["Edge Cluster B"]
        PB["Prometheus + DB exporter<br/>relabel: tenant=db-b, cluster=edge-b"]
    end
    subgraph EdgeC["Edge Cluster C"]
        PC["Prometheus + DB exporter<br/>relabel: tenant=db-c, cluster=edge-c"]
    end

    PA -->|"federation / remote-write"| CP
    PB -->|"federation / remote-write"| CP
    PC -->|"federation / remote-write"| CP
```

## 3. Edge Cluster Configuration

### 3.1 external_labels

Each edge Prometheus must configure `external_labels` to distinguish the source cluster:

```yaml
# prometheus.yml (edge cluster)
global:
  scrape_interval: 15s
  external_labels:
    cluster: "edge-asia-1"     # Unique cluster identifier
    da_cluster: "edge-asia-1"  # the platform's cluster identity (ADR-401), same value as cluster; rules evaluate per (tenant, cluster)
    environment: "production"   # Optional: environment label
```

### 3.2 Tenant relabel

Edge Prometheus is responsible for adding the `tenant` label to DB exporter metrics. Two common patterns:

**Pattern 1: 1:1 Namespace-Tenant Mapping**

```yaml
scrape_configs:
  - job_name: "tenant-exporters"   # ⛔ Fixed name: tenant rule packs select up{job="tenant-exporters"}
    kubernetes_sd_configs:
      - role: endpointslice
        namespaces:
          names: ["db-a"]
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop                  # platform components are not tenant exporters (see below)
        regex: "platform"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_namespace]
        target_label: tenant
      # #4763: the namespace and Pod the tenant's exporter runs in (diagnose finds its Pods by them, also when
      # tenant is rewritten; in a shared namespace only the Pods its exporters name count)
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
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

**Pattern 2: Pod Label Mapping**

```yaml
scrape_configs:
  - job_name: "tenant-exporters"
    kubernetes_sd_configs:
      - role: endpointslice           # each pod behind the Service is a target, with its pod labels
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_pod_label_tenant]
        target_label: tenant
      # #4763: the namespace and Pod the tenant's exporter runs in (diagnose finds its Pods by them, also when
      # tenant is rewritten; in a shared namespace only the Pods its exporters name count)
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
      - source_labels: [tenant]
        regex: ""
        action: drop   # Drop pods without tenant label
    metric_relabel_configs:
      # Names only the platform serves (thresholds, recorded results, kube-state-metrics, ...): never from a tenant's exporter
      - source_labels: [__name__]
        action: drop
        regex: "(custom|namespace_job|namespace_pod|rule_pack_kubernetes|tenant|tenant_consumergroup|tenant_consumergroup_topic|tenant_instance|tenant_version):.*|(alertmanager_|container_|da_|federation_revocation_|kube_|kubelet_|prometheus_|tenant_api_|vector_).*|custom_recipe_info|federation_gateway_revocation_load_errors|federation_gateway_revoked_set_missing|federation_gateway_revoked_set_reload_rejected|rule_pack_builtin_defaults_info|tenant_expected_exporter|tenant_federation_requests_total|tenant_log_query_requests_total|tenant_metadata_info|threshold_exporter_config_info|up|user_severity_dedup|user_silent_mode|user_slo_objective|user_state_filter|user_threshold|user_threshold_unset"
```

> Both patterns need the Service to carry `prometheus.io/scrape: "true"` and a `prometheus.io/port` naming the pod's port, plus list/watch on `endpointslices`; the `keepequal` action these relabels use exists from Prometheus 2.41 on. The Prometheus that loads the rule packs (the central one under central evaluation; under §8 edge evaluation, the edges too) needs Prometheus ≥ 2.42 (see the prerequisites in [BYO Prometheus Integration](byo-prometheus-integration.en.md)). Services labelled `dynamic-alerting.io/scrape: platform` belong to a platform chart and are dropped: scraped here, their `job` would read `tenant-exporters` and platform alerts such as `up{job="threshold-exporter"}` would lose them.

### 3.3 Applicable Exporters

Edge clusters only need to deploy the corresponding exporter; threshold-exporter is not needed:

Which exporter each pack uses, and where its documentation is: the [exporter table of the Rule Packs](../rule-packs/README.md#exporter-文件連結). Oracle and DB2 use query-exporter with the queries in `rule-packs/exporters/oracle.yaml` and `rule-packs/exporters/db2.yaml`.

> RabbitMQ also needs `prometheus.return_per_object_metrics = true` in `rabbitmq.conf`: without it the plugin sums the queue metrics per node and the queue-level rules have no data.

### 3.4 N:1 Namespace-Tenant Mapping

When multiple namespaces within an edge cluster correspond to the same tenant, use the scaffold tool to auto-generate relabel snippets:

```bash
# Auto-generate Prometheus relabel_configs snippet
python3 scripts/tools/ops/scaffold_tenant.py \
  --tenant db-a --db postgresql --namespaces ns-prod,ns-staging
```

The generated `relabel_configs` snippet can be pasted directly into the edge Prometheus scrape_configs; the tenant YAML does not record the namespaces (`_namespaces` is retired: no reader read it). See `architecture-and-design.md` §2.3 for details.

## 4. Central Cluster Configuration

### 4.1 Option One: Prometheus Federation

Suitable for scenarios with fewer edge clusters (< 10) and where scrape interval double-latency is acceptable.

```yaml
# prometheus.yml (central cluster)
scrape_configs:
  # 1. The local threshold-exporter (HA ×2): one target per pod, job from the Service name
  #    (not the Service address statically: see Step 2 of BYO Prometheus Integration)
  - job_name: "platform-components"
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: keep
        regex: "platform"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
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
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+

  # 2. Federate from edge clusters
  - job_name: "federation-edge-asia-1"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        # Only pull tenant-labeled metrics (DB exporters)
        - '{tenant!=""}'
        # + cAdvisor / kubelet series of the tenant namespaces: they carry the
        #   tenant only as `namespace`; custom recipes read them (#4178)
        - '{__name__=~"(container|kubelet)_.+", namespace=~"db-.+"}'
    static_configs:
      - targets: ["prometheus-edge-asia-1.example.com:9090"]
        labels:
          federated_from: "edge-asia-1"
    scrape_interval: 30s
    scrape_timeout: 25s

  - job_name: "federation-edge-europe-1"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        - '{tenant!=""}'
        - '{__name__=~"(container|kubelet)_.+", namespace=~"db-.+"}'
    static_configs:
      - targets: ["prometheus-edge-europe-1.example.com:9090"]
        labels:
          federated_from: "edge-europe-1"
    scrape_interval: 30s
    scrape_timeout: 25s
```

Important notes:

- `honor_labels: true` ensures that edge `tenant` and `cluster` labels are preserved
- `match[]` uses `{tenant!=""}` to restrict pulling only metrics with tenant label, avoiding pulling edge infrastructure metrics. The second selector is the exception: the cAdvisor (`container_*`) and kubelet (`kubelet_*`) series of the tenant namespaces. They carry the tenant only as `namespace`, not `tenant`, and tenants' custom disk and IOPS recipes read them centrally, the compiler deriving the tenant from `namespace` ([ADR-402 "Tenant attribution of infrastructure metrics"](../adr/402-tenant-mapping-topologies.en.md)). Only the metrics the edge scrape keeps are sent. The `namespace=~"db-.+"` of that selector is a cardinality pre-filter (following the example's namespace naming), not the tenant scope: a `match[]` cannot join another series, and the Kubernetes pack's rules scope themselves to the tenant set declared in conf.d, so the pattern only has to cover the namespaces of every declared tenant. kube-state-metrics (`kube_*`) is not: its series are many and no central rule reads raw KSM, so a custom recipe reading `kube_*` does not fire under central evaluation.
- `scrape_interval` is recommended to be 30s, working with the edge 15s interval to ensure data consistency
- Federation endpoint does not support TLS client cert by default; cross-internet deployments require additional VPN or reverse proxy setup

### 4.2 Option Two: Remote Write

Suitable for scenarios with many edge clusters (10+), needing real-time push, or unstable edge networks.

**Edge Prometheus configuration:**

```yaml
# prometheus.yml (edge cluster)
remote_write:
  - url: "https://central-prometheus.example.com/api/v1/write"
    write_relabel_configs:
      # Only push tenant-labeled metrics, and the cAdvisor / kubelet series of
      # the tenant namespaces (they carry the tenant only as `namespace`, #4178)
      - source_labels: [tenant, __name__, namespace]
        regex: ".+;.*;.*|;(container|kubelet)_.+;db-.+"
        action: keep
    queue_config:
      max_samples_per_send: 5000
      batch_send_deadline: 5s
      min_backoff: 30ms
      max_backoff: 5s
    tls_config:
      cert_file: /etc/certs/client.crt
      key_file: /etc/certs/client.key
```

**Central Prometheus configuration:**

```yaml
# Central Prometheus must enable remote-write receiver
# prometheus.yml
# Add to startup parameters: --web.enable-remote-write-receiver
```

### 4.3 threshold-exporter Configuration

The central cluster's threshold-exporter manages thresholds for all edge tenants:

```yaml
# conf.d/_defaults.yaml (central)
defaults:
  pg_connections: 80
  pg_replication_lag: 30
  mysql_connection_usage_percent: 80  # connection usage (% of max_connections)
  mysql_threads_running: 30  # threads_running saturation (concurrent threads, NOT host CPU%; renamed from mysql_cpu, #1231). The platform ships no default — set it per host (#3778); 30 is only an example

# conf.d/db-a.yaml (edge-asia-1 tenant)
tenants:
  db-a:
    pg_connections: "70"
    pg_connections_critical: "90"
    _routing:
      receiver:
        type: "webhook"
        url: "https://noc.example.com/asia/alerts"

# conf.d/db-b.yaml (edge-europe-1 tenant)
tenants:
  db-b:
    mysql_connection_usage_percent: "60"
    _routing:
      receiver:
        type: "email"
        to: ["dba-europe@example.com"]
        smarthost: "smtp.example.com:587"
        from: "alertmanager@example.com"
```

### 4.4 Rule Pack Deployment

The central Prometheus mounts all Rule Packs (same as single-cluster deployment). Recording rules are evaluated on the central cluster against raw metrics from federated/remote-write sources:

```
Edge mysql_global_status_threads_connected, mysql_global_variables_max_connections{tenant="db-a"}
    → federation/remote-write →
Central recording rule: tenant:mysql_connection_usage:percent = max by(tenant) (...)
Central alert rule: MariaDBHighConnections (matches against tenant:alert_threshold:mysql_connection_usage_percent)
    → Alertmanager → notifies according to db-a's _routing
```

## 5. Prometheus Helm Integration Guide

If using Helm to manage Prometheus (such as kube-prometheus-stack), the following are recommended values configurations. This section describes customer-managed Prometheus Helm chart configuration, not the threshold-exporter chart itself.

### 5.1 externalLabels Injection

```yaml
# values.yaml (kube-prometheus-stack or similar chart)
prometheus:
  prometheusSpec:
    externalLabels:
      cluster: "central-prod"
      da_cluster: "central-prod"   # ADR-401: same value as cluster
      region: "us-east-1"
```

### 5.2 Federation Scrape Injection

```yaml
# values.yaml
prometheus:
  prometheusSpec:
    additionalScrapeConfigs:
      - job_name: "federation-edge-1"
        honor_labels: true
        metrics_path: "/federate"
        params:
          "match[]":
            - '{tenant!=""}'
            - '{__name__=~"(container|kubelet)_.+", namespace=~"db-.+"}'   # §4.1
        static_configs:
          - targets: ["edge-1.example.com:9090"]
```

If using K8s ConfigMap to manage Prometheus directly, add the above `external_labels` and `scrape_configs` sections directly to the `prometheus.yml` ConfigMap (refer to examples in §4.1).

## 6. Verification Checklist

After deployment, verify in the following order:

### 6.1 Edge Clusters

```bash
# Confirm external_labels are in effect
curl -s edge-prometheus:9090/api/v1/status/config | jq '.data.yaml' | grep external_labels

# Confirm tenant label exists
curl -s edge-prometheus:9090/api/v1/query?query=pg_up | jq '.data.result[].metric.tenant'

# Confirm federate endpoint is accessible (federation approach)
curl -s "edge-prometheus:9090/federate?match[]={tenant!=%22%22}" | head -5
```

### 6.2 Central Cluster

```bash
# Confirm edge metrics are received
curl -s central-prometheus:9090/api/v1/query?query=count(pg_up) | jq '.data.result'

# Confirm recording rules produce output
curl -s central-prometheus:9090/api/v1/query?query=tenant:pg_connection_usage:ratio

# Confirm threshold-exporter metrics are normal
curl -s central-prometheus:9090/api/v1/query?query=user_threshold | jq '.data.result | length'

# Confirm alert rules are loaded
curl -s central-prometheus:9090/api/v1/rules | jq '.data.groups[].name'

# Use validate-config for one-stop validation
python3 scripts/tools/ops/validate_config.py \
  --config-dir components/threshold-exporter/config/conf.d/ \
  --policy .github/deployment-policy.yaml \
  --rule-packs rule-packs/ \
  --lint-policy .github/custom-rule-policy.yaml \
  --version-check
```

> Running `validate_config.py` directly needs da-guard: run `make da-guard-build` and set `DA_GUARD_BINARY=.build/da-guard` first (the da-tools image ships it); see [validate-config's prerequisite](../cli-reference.en.md#validate-config).

### 6.3 End-to-End Testing

```bash
# Use check_alert.py to confirm cross-cluster tenant alert status
python3 scripts/tools/ops/check_alert.py MariaDBHighConnections db-a \
  --prometheus http://central-prometheus:9090

# Use diagnose.py to confirm tenant health
python3 scripts/tools/ops/diagnose.py db-b \
  --prometheus http://central-prometheus:9090
```

## 7. Performance Considerations

### 7.1 Federation Latency

Federation's scrape interval is superimposed on the edge's scrape interval. In the worst case, the latency from metric generation to alert firing is:

```
Edge scrape (15s) + federation scrape (30s) + recording rule eval (15s) + alert for duration (30s)
= worst case ~90s
```

For scenarios requiring sub-second response times, consider using remote-write instead (latency ~5-10s).

### 7.2 Cardinality Management

The central Prometheus accumulates metrics from all edge clusters. Each new edge cluster adds cardinality linearly.

Mitigation measures:

- Edge `write_relabel_configs` pushes only `{tenant!=""}` metrics and the tenant namespaces' cAdvisor / kubelet series (§4.2)
- Federation `match[]` restricts pulling scope
- threshold-exporter `max_metrics_per_tenant` limits metrics per tenant (read only from the conf.d root `_defaults.yaml`; the Helm chart has no value for it; unset = 500)
- Monitor `prometheus_tsdb_head_series` to track cardinality trends

### 7.3 High Availability

- threshold-exporter ×2 HA replicas (deduplication with `max by(tenant)` is built-in)
- Central Prometheus recommended to use Thanos/Cortex/VictoriaMetrics for HA + long-term storage
- Alertmanager dual instances + gossip clustering

## 8. Edge Evaluation: Rule Pack Stratification (v2.3.0)

The Edge Evaluation architecture partitions Rule Packs into two layers, enabling edge clusters to perform data normalization locally while the central cluster handles threshold comparison and alerting. Recommended for 20+ edge clusters or high-latency cross-region environments.

### 8.1 Stratification Architecture

| Layer | Deployment | Content | Rule Pack Parts |
|-------|-----------|---------|-----------------|
| Edge | Edge Prometheus | Data Normalization (recording rules) | Part 1: `*-normalization` groups |
| Central | Central Prometheus | Threshold Normalization + Alert Rules | Parts 2+3: `*-threshold-normalization` + `*-alerts` groups |

After edge Prometheus runs Part 1, it pushes only recording rule results (e.g., `tenant:mysql_connection_usage:percent`) through federation/remote-write, significantly reducing cross-cluster data volume. The central cluster, upon receiving normalized metrics, performs comparison against threshold-exporter thresholds and generates alerts. threshold-exporter runs only on central; the edge recording rules of some packs need its tenant list or thresholds, so the edges pull those series back from central (§8.4).

```mermaid
graph TB
    subgraph Edge["Edge Cluster (×N)"]
        EP["Edge Prometheus<br/>Part 1: normalization rules"]
        DB["DB Exporters"]
        DB -->|scrape| EP
    end
    subgraph Central["Central Cluster"]
        TE["threshold-exporter<br/>conf.d/*.yaml"]
        CP["Central Prometheus<br/>Parts 2+3: threshold + alerts"]
        AM["Alertmanager"]
        CP -->|scrape| TE
        CP -->|alert rules| AM
    end
    EP -->|"federation / remote-write<br/>recording rule results"| CP
    CP -->|"federation<br/>series of §8.4"| EP
```

### 8.2 Using da-tools rule-pack-split

`da-tools rule-pack-split` automatically partitions Rule Pack directories into edge and central YAML groups:

```bash
# Basic split
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/

# Output as Operator CRD format
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/ \
    --operator --namespace monitoring

# GitOps mode (sorted keys, deterministic output)
da-tools rule-pack-split --rule-packs-dir rule-packs/ --gitops

# Dry run + JSON report
da-tools rule-pack-split --rule-packs-dir rule-packs/ --dry-run --json
```

Output structure:

```
split-output/
├── edge-rules/
│   ├── rule-pack-mariadb.yaml      # Part 1: mariadb-normalization group
│   ├── rule-pack-redis.yaml        # Part 1: redis-normalization group
│   └── ...
├── central-rules/
│   ├── rule-pack-mariadb.yaml      # Parts 2+3: threshold-normalization + alerts groups
│   ├── rule-pack-redis.yaml
│   └── ...
└── validation-report.json          # Cross-validation report
```

### 8.3 Stratification Validation

After splitting, verify that every metric referenced in central Part 2 recording rules has a corresponding recording output in edge Part 1 rules. The tool includes built-in validation; you can also use `da-tools federation-check` for end-to-end testing:

```bash
# Split with automatic validation (exit code 1 on failure)
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/

# Post-deployment end-to-end verification
da-tools federation-check e2e \
    --prometheus http://central:9090 \
    --edge-urls http://edge-1:9090,http://edge-2:9090
```

### 8.4 Series the Edge Pulls from Central

The Kubernetes pack's recording rules read only the namespaces of the tenants declared in conf.d: they scope with `and on(namespace) tenant:namespace_declared:info`, a tenant set computed from threshold-exporter's `tenant_metadata_info` ([ADR-402 "Tenant attribution of infrastructure metrics"](../adr/402-tenant-mapping-topologies.en.md)). After the split those recording rules run on the edge while threshold-exporter runs only on central, so every edge Prometheus must pull that series back from central. On an edge that does not, the tenant set is empty and no Kubernetes alert of any tenant in that cluster fires.

Three more packs need the same; pull the series of each pack the edge loads:

| Pack loaded on the edge | Pull from central | Without it |
|---|---|---|
| kubernetes | `tenant_metadata_info` | No Kubernetes alert of that cluster fires |
| custom-alerts | `user_threshold`, `user_state_filter` | Custom alerts have no threshold to compare with and never fire; with only `user_state_filter` missing, a tenant in maintenance still gets its custom alerts. `absence` is the exception: central judges it, so it is unaffected |
| oracle, db2 | `da_partition_owner` | In a shared database, a tablespace handed to another tenant still counts for its owner (no effect when no tenant declares `_partition_owners`) |

```yaml
# prometheus.yml (edge cluster)
scrape_configs:
  - job_name: "federation-central-inputs"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        - '{__name__=~"da_partition_owner|tenant_metadata_info|user_state_filter|user_threshold"}'
    static_configs:
      - targets: ["prometheus-central.example.com:9090"]
    scrape_interval: 30s
    scrape_timeout: 25s
```

When central pulls from the edges, exclude the same names; otherwise the edge's copy comes back to central with the edge's cluster label, next to the series central scrapes itself:

```yaml
      "match[]":
        - '{tenant!="", __name__!~"da_partition_owner|tenant_metadata_info|user_state_filter|user_threshold"}'
```

- `da-tools rule-pack-split` lists, per pack, the central-only series its edge rules read: in the NOTE lines of its output and in `validation.edge_central_inputs` of `validation-report.json`. It also prints a `match[]` that covers all of them.
- `da-tools federation-check e2e` finds the central series each edge needs from the recording rules that edge actually loaded, and compares the tenants on both sides; tenants central has and the edge lacks are named, and the check fails. Pull each series whole; do not narrow the `match[]` with `tenant=~`: the tool cannot tell which tenants run in that cluster and fails the check. With `--edge-rules split-output/edge-rules/` it also confirms that every edge loaded all the recording rules in that directory and evaluates them without error.
- The custom-alert recipe `absence` asks whether any of the tenant's clusters has a sample, which only central can see. After the split an edge records only whether its own cluster has one (`custom:present:*`), and the verdict stays on central. A custom-alerts pack compiled by an older da-tools lacks that recording; the split tool prints a WARN, so recompile it first. From then on, whenever you recompile or add an `absence`, update every edge before central: with central first, every tenant gets a false alert; with the edges first, the alert is only silent until central follows.
- With edge evaluation, an `absence` tolerates about 5 minutes without the edge-to-central link, however long its `window` is; in a longer outage, tenants that run only in that cluster get the alert.
- The tenant set reads the last value within 5 minutes, so a short restart of central's threshold-exporter or a missed federation scrape or two does not change the scope; when threshold-exporter is down for longer than 5 minutes every edge's set empties together, and the platform pack's `ThresholdExporterAbsent` alerts.
- Central's `KubernetesTenantScopeMissing` (Kubernetes pack) alerts for a cluster whose tenant exporters reach central while it sends no `tenant:namespace_declared:info`. It does not fire when central evaluates the whole pack itself (no split).

### 8.5 Deployment Steps

1. **Split**: Run `da-tools rule-pack-split` to generate edge/central YAML
2. **Edge deployment**: Deploy `edge-rules/*.yaml` to each edge cluster's Prometheus (ConfigMap or PrometheusRule CRD)
3. **Federation/Remote-Write**: Ensure edge recording rule results are received by the central cluster; every edge pulls the series of §8.4 from central, and central excludes them when pulling from the edges; with remote-write, drop the same names in the edge's `write_relabel_configs` (`action: drop`)
4. **Central deployment**: Deploy `central-rules/*.yaml` to central Prometheus alongside threshold-exporter; the platform pack (`rule-pack-platform.yaml`) is not split and stays on central as is
5. **Verify**: Run `da-tools federation-check e2e` to confirm end-to-end alerting pipeline

### 8.6 Migrating from Central Evaluation to Edge Evaluation

Edges can be prepared one at a time; central's rules switch once. With the full Rule Packs loaded, central computes the recording results itself from the edges' raw metrics; if it also receives the results an edge computed under the same names, the same alert fires twice.

1. First keep the edges' recording results and the series of §8.4 out of central: change central's first `match[]` for the edges to `'{tenant!="", __name__!~".+:.+|da_partition_owner|tenant_metadata_info|user_state_filter|user_threshold"}'` (recording rule names contain a colon, raw metrics do not). Keep the second one of §4.1 (`container` / `kubelet`): without it, custom alerts that read those series fire falsely or not at all. With remote-write, exclude the same names in every edge's `write_relabel_configs`. If the edges already have recording rules of their own that alerts on central read, exclude only the names in `edge-rules/`
2. Edge by edge, deploy `edge-rules/` (Part 1) and add the federation job that pulls the series from central (§8.4). During this time central's full Rule Packs still judge every alert
3. Run `da-tools federation-check e2e --edge-rules split-output/edge-rules/ …` and confirm that `edge_rules_loaded` and every `edge_central_inputs` item of every edge pass
4. When all edges are ready, switch central:
   - With federation: in one change, replace central's Rule Packs with `central-rules/` (Parts 2+3; keep the platform pack) and switch the `match[]` to the one in §8.4
   - With remote-write: first remove the exclusion of the recording results edge by edge (keep excluding the series of §8.4). On central, query `count by(cluster) (count by(cluster, tenant, __name__) ({__name__=~".+:.+", __name__!~"tenant:container_loop(_unmuted)?:by_container", tenant!="", cluster!=""}))`, and replace central's Rule Packs once the number of each `cluster` equals what that edge answers to `count(count by(tenant, __name__) ({__name__=~".+:.+", tenant!=""}))` (the two names left out are computed on central); replacing them before an edge's results arrive gives false `absence` alerts for tenants that run only in that cluster, and no other alerts for it. In between, the same alert may fire twice; in the opposite order, a cluster whose exclusion is still in place has no alerts

After the switch the recording results come from the edges, with labels that differ from the ones central computed (for example the `job` of the federation job), so a firing alert resolves and waits out its `for:` again (see the `for` column of the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md)) before it fires. Switch when no incident is in progress and nobody is changing `_partition_owners`. To go back, restore central's Rule Packs and the exclusion of step 1 together; restoring only the Rule Packs makes alerts fire twice.

## Related Resources

| Resource | Relevance |
|----------|-----------|
| ["Federation Integration Guide"](./federation-integration.md) | ⭐⭐⭐ |
| ["Scenario: Multi-Cluster Federation Architecture — Central Thresholds + Edge Metrics"](../scenarios/multi-cluster-federation.en.md) | ⭐⭐⭐ |
