---
title: "How a Rule Pack Is Built"
tags: [architecture, rule-packs, design]
audience: [platform-engineer, devops]
lang: en
parent: architecture-and-design.en.md
---
# How a Rule Pack Is Built

> **Language / 語言：** **English (Current)** | [中文](rule-packs.md)

A rule pack is the full set of alert rules for one service. This page explains its structure, for anyone who needs to read, change or add a pack.

| You want to | Go to |
|---|---|
| Deploy or disable a pack, or write your own (Chinese) | [Rule Packs](../rule-packs/README.md) |
| Know which failures alert | [Alert coverage](alert-coverage.en.md) |
| Set thresholds | [Tenant guide](../getting-started/for-tenants.en.md) |

## Three kinds of rule

The excerpts are from the MariaDB pack.

### 1. Shape the metric

Turn the exporter's raw metric into one value per tenant, named `tenant:<metric>:<function>`. This is what an author writes; in the pack, a tool has replaced each metric name with the read that finds the tenant.

```yaml
- record: tenant:mysql_connection_usage:percent
  expr: |
    max by(tenant, da_cluster) (
      100 * mysql_global_status_threads_connected
      / (mysql_global_variables_max_connections > 0)
    )
```

Choose how to combine instances by what you need to know: `max` for the worst instance (such as usage), `sum` for the total (such as queries per second). `da_cluster` is the cluster: a tenant that runs in several clusters is computed per cluster, see [multi-cluster deployment](../adr/401-multi-cluster-deployment.en.md).

### 2. Read the threshold

Thresholds come from `user_threshold`, served by threshold-exporter.

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- record: tenant:alert_threshold:mysql_connection_usage_percent
  expr: max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"})
```

Always `max` here, never `sum`: the exporter runs two replicas, and adding them up doubles the threshold. See [Use max for thresholds in rules](high-availability.en.md#use-max-for-thresholds-in-rules).

### 3. Compare, and decide whether to alert

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- alert: MariaDBHighConnections
  expr: |
    (
      tenant:mysql_connection_usage:percent
      > on(tenant) group_left
      tenant:alert_threshold:mysql_connection_usage_percent
    )
    unless on(tenant)
    (user_state_filter{filter="maintenance"} == 1)
  for: 2m
  labels:
    severity: warning
    maintenance: mute
    alert_source: tenant
    metric_group: "mysql_connection_usage_percent"
    tenant: "{{ $labels.tenant }}"
```

- **A tenant sets the threshold to `disable`**: the threshold does not exist, so the alert never fires.
- **`maintenance`**: required, `mute` or `page`; whether the alert fires while the tenant is in maintenance mode. `generate_rulepack_derived.py` writes the last two lines of `expr` from it.
- **Reading an exporter's metric**: write the metric name alone, for example `max by(tenant) (redis_up)`. The same tool replaces it with the read that finds the tenant, see [ADR-402](../adr/402-tenant-mapping-topologies.en.md#tenant-attribution-of-database-metrics).
- **`tenant`, `metric_group`**: Alertmanager deduplicates on them. Without them, a critical alert does not silence the warning about the same problem.
- **`alert_source`**: `tenant` for a tenant's alert, `platform` for the platform's own; routing uses it to tell them apart.
- **`runbook_url`, owner, tier**: not labels; they are looked up in annotations, see [Showing tenant details in a notification](high-availability.en.md#showing-tenant-details-in-a-notification).

## Why each pack has its own ConfigMap

Teams can change their own pack without conflicting with each other, and one pack can be disabled by itself. Prometheus mounts them all into one directory with a projected volume.

## The packs

The counts are computed from the source rule files. Alerts that tenants define themselves (`custom-alerts`) are compiled from your conf.d and not counted.

<!-- RULE_PACK_INVENTORY_START -->
| Rule Pack | ConfigMap Name | Recording Rules | Alert Rules |
|-----------|----------------|-----------------|-------------|
| MariaDB / MySQL | `prometheus-rules-mariadb` | 19 | 25 |
| PostgreSQL | `prometheus-rules-postgresql` | 16 | 18 |
| Redis | `prometheus-rules-redis` | 18 | 21 |
| MongoDB | `prometheus-rules-mongodb` | 11 | 14 |
| Elasticsearch | `prometheus-rules-elasticsearch` | 18 | 18 |
| Oracle Database | `prometheus-rules-oracle` | 15 | 13 |
| IBM DB2 | `prometheus-rules-db2` | 18 | 13 |
| ClickHouse | `prometheus-rules-clickhouse` | 20 | 15 |
| Apache Kafka | `prometheus-rules-kafka` | 12 | 8 |
| RabbitMQ | `prometheus-rules-rabbitmq` | 16 | 14 |
| JVM | `prometheus-rules-jvm` | 12 | 10 |
| Nginx | `prometheus-rules-nginx` | 9 | 9 |
| Blackbox | `prometheus-rules-blackbox` | 8 | 6 |
| Kubernetes | `prometheus-rules-kubernetes` | 58 | 31 |
| Exporter Liveness | `prometheus-rules-liveness` | 4 | 7 |
| Operational | `prometheus-rules-operational` | 0 | 3 |
| Platform Self-Monitoring | `prometheus-rules-platform` | 2 | 76 |
| **Total** | | **256** | **301** (= **557** rules) |
<!-- RULE_PACK_INVENTORY_END -->

## Notifications in Chinese and English

Every annotation can have a Chinese version with the suffix `_zh`:

| Annotation | Reader |
|---|---|
| `summary`, `summary_zh` | Tenant, one-line summary |
| `description`, `description_zh` | Tenant, details |
| `platform_summary`, `platform_summary_zh` | Platform on-call, in notifications sent by platform enforced routing |

Alertmanager templates use `or` to take the Chinese text first and fall back to English:

```go
{{ range .Alerts -}}
{{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }}: {{ or .Annotations.summary_zh .Annotations.summary }}
{{ or .Annotations.description_zh .Annotations.description }}
{{ or .Annotations.platform_summary_zh .Annotations.platform_summary }}
{{ end }}
```

Loop with `range .Alerts` rather than reading `.CommonAnnotations`: when one notification holds several alerts, an annotation that differs between them comes out blank.

For each receiver type see [`configmap-alertmanager.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-alertmanager.yaml). In `rule-packs/`, an alert with English text must have the Chinese version too; `bilingual-annotations-check` blocks a missing one.

## The JVM pack: how GC time is computed

`jvm_gc_time_percent` is compared with the share of time the tenant's **busiest JVM** spends in GC pauses (5-minute average), not with a sum.

| Exporter | Metric read |
|---|---|
| Micrometer (Spring Boot Actuator) | `jvm_gc_pause_seconds_sum`, plus `jvm_gc_concurrent_phase_time_seconds_sum{gc="G1 Concurrent GC"}` |
| client_java, jmx_exporter (1.0 and later) | `jvm_gc_collection_seconds_sum`, except where `gc` ends in `Cycles` (the application keeps running during those) |

When a JVM exposes both, only Micrometer is used. If the reading looks wrong:

- **Too high**: Micrometer is too old and counts concurrent phases as pauses. Shenandoah needs 1.7.0 or later, ZGC 1.8.0, generational ZGC 1.12.4 or later (1.12.x), or 1.13.0 or later (1.11.x does not support it). These versions come from reading Micrometer's source, not from testing each one.
- **Too low on G1**: Micrometer is older than 1.11 and lacks the `gc` label, so Remark and Cleanup pauses are missed.
- **Too low otherwise**: the exporter adds a label to these metrics, which splits one JVM into several.
