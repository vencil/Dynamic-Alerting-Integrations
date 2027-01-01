---
title: "Request Errors and Latency with eBPF (Trial)"
tags: [integration, prometheus, custom-alerts, ebpf]
audience: [platform-engineer, sre]
lang: en
---
# Request Errors and Latency with eBPF (Trial)

> **Language / 語言：** **English (Current)** | [中文](./ebpf-request-metrics.md)

[OBI](https://opentelemetry.io/docs/zero-code/obi/) (OpenTelemetry eBPF Instrumentation) watches a program's HTTP requests and database calls from the Linux kernel. Without changing the application or adding an SDK, tenants can set [custom alerts](custom-alert-patterns.en.md) on error rate and latency.

⚠️ **This is a trial feature, not recommended for production yet.** [What it costs](#what-it-costs) has only been measured on CI virtual machines; run it in a test cluster with your own traffic first and compare CPU and p99 with and without it.

## Before you start

- Nodes run Linux 5.8 or later (RHEL family: 4.18 or later) with a kernel that supports BTF.
- You accept OBI's privileges: root or several kernel capabilities, and sight of every process on the node. The platform's charts do not include OBI; you deploy and upgrade it.
- You have one cluster. The central Prometheus of a multi-cluster setup does not receive these metrics yet.
- Each namespace belongs to one tenant. When its name differs from the tenant ID, [declare its owner](byo-prometheus-integration.en.md#other-mappings) first.

## 1. Deploy OBI

Follow the [official Kubernetes steps](https://opentelemetry.io/docs/zero-code/obi/setup/kubernetes/) to run it as a DaemonSet in the `obi` namespace. The scrape job finds it only if:

- The pods carry the label `app.kubernetes.io/name: obi`.
- Container port `8999` is named `metrics`.
- It uses the configuration below, with `team-*` changed to your tenant namespaces.

```yaml
# OBI configuration file
discovery:
  instrument:
    - k8s_namespace: "team-*"
prometheus_export:
  port: 8999
  features: [application_red]
attributes:
  kubernetes:
    enable: true
  select:
    http.server.request.duration:
      include: ["instance", "k8s.namespace.name", "k8s.owner.name", "http.route", "http.response.status_code"]
    http.client.request.duration:
      include: ["instance", "k8s.namespace.name", "k8s.owner.name", "http.response.status_code"]
    db.client.operation.duration:
      include: ["instance", "k8s.namespace.name", "k8s.owner.name", "db.system.name", "db.operation.name", "db.namespace", "server.address", "error.type"]
```

- ⛔ Keep `instance` in every entry: the next step tells tenants apart by it, and a metric without it is dropped entirely.
- Do not add `server.address` to `http.client`: every external host the application calls multiplies the series.
- Do not instrument ClickHouse: OBI's documentation says it may crash.

## 2. Add the scrape job

```yaml
scrape_configs:
  - job_name: "obi"
    honor_labels: false               # ⛔ never true: OBI's instance has to become exported_instance
    kubernetes_sd_configs:
      - role: pod
        namespaces:
          names: ["obi"]
    relabel_configs:
      - source_labels: [__meta_kubernetes_pod_label_app_kubernetes_io_name, __meta_kubernetes_pod_container_port_name]
        regex: obi;metrics
        action: keep
      - source_labels: [__meta_kubernetes_pod_node_name]
        target_label: node
    metric_relabel_configs:
      # Keep only the HTTP and database metrics
      - source_labels: [__name__]
        regex: (http|db)_.+
        action: keep
      # ★ The tenant comes only from exported_instance (<namespace>.<pod>.<container>)
      - regex: tenant|namespace
        action: labeldrop
      - source_labels: [exported_instance]
        regex: ([a-z0-9-]+)\.[a-z0-9.-]+\.[a-z0-9-]+
        target_label: namespace
      # Drop series whose namespace is not recognised
      - source_labels: [namespace]
        regex: .+
        action: keep
      # By the obi_ prefix, custom alerts derive the tenant from namespace
      - source_labels: [__name__]
        regex: (.+)
        target_label: __name__
        replacement: obi_$1
```

⛔ **Do not tell tenants apart by `k8s_namespace_name`.** Anyone can change it with a `resource.opentelemetry.io/k8s.namespace.name` annotation on their own pod and book their metrics to another tenant. The same goes for the other `k8s_*` labels: treat them as hints.

⛔ Do not scrape OBI with the `tenant-exporters` job either: every metric would belong to one tenant.

⛔ **The job that scrapes tenant exporters must drop names starting with `obi_`.** Otherwise a tenant can serve metrics of the same name and keep its own alerts quiet during an incident. Replace that job's `metric_relabel_configs` with [the current example](byo-prometheus-integration.en.md), then check that `reserved_series` passes in `da-tools byo-check`.

## 3. Add the rule for the error count

A `ratio` alert applies its selectors to both the numerator and the denominator, so the 5xx responses need a metric of their own before their share of all requests can be computed. Load this rule into Prometheus:

```yaml
groups:
  - name: obi-http-errors
    rules:
      - record: obi_http_server_request_errors_count
        expr: obi_http_server_request_duration_seconds_count{http_response_status_code=~"5.."}
```

Keep the `obi_` prefix and the `namespace` label; without them the tenant is not recognised.

## 4. Tenants set alerts

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: ratio                 # more than 5% are 5xx
        name: http_5xx
        metric: obi_http_server_request_errors_count
        denominator_metric: obi_http_server_request_duration_seconds_count
        op: ">"
        window: 5m
        threshold: "0.05:critical"
      - recipe: p99_latency           # PostgreSQL call p99 above 0.5 s
        name: pg_p99
        metric: obi_db_client_operation_duration_seconds
        selectors: {db_system_name: postgresql}
        quantile: "0.99"
        op: ">"
        window: 5m
        threshold: "0.5:warning"
```

Afterwards recompile the rules and load them, as in [GitOps deployment](gitops-deployment.en.md). The available metrics (in seconds, each with `_bucket`, `_count` and `_sum`):

| Metric | Measures | Main labels |
|---|---|---|
| `obi_http_server_request_duration_seconds` | HTTP requests the service receives | `http_route`, `http_response_status_code` |
| `obi_http_server_request_errors_count` (the rule in step 3; this name only) | How many of them answered 5xx | As above |
| `obi_http_client_request_duration_seconds` | HTTP requests the service sends | `http_response_status_code` |
| `obi_db_client_operation_duration_seconds` | The service's database calls | `db_system_name`, `db_operation_name`, `server_address`, `error_type` |

The metric picker of the management UI does not list them; copy the names from this table. For MariaDB too, `db_system_name` is `mysql`.

## 4. Verify

One row per namespace:

```bash
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=count by (namespace, node) (obi_http_server_request_duration_seconds_count)' \
  | jq '.data.result[] | {namespace: .metric.namespace, node: .metric.node, series: .value[1]}'
```

With no data, check in this order: is `up{job="obi"}` `1`, has the service received requests since OBI started, was `team-*` changed, does every entry of the configuration have `instance`.

## What it costs

<!-- OBI_OVERHEAD_START -->

| What OBI is doing | Requests/s | CPU OBI uses | Extra CPU in the application | Extra CPU on the machine | p50 added | p99 added |
|---|---:|---:|---:|---:|---:|---:|
| Watching another service on the node, not this one | 500 | 2m | not measurable (noise 11m) | not measurable (noise 35m) | not measurable (noise 0.04 ms) | not measurable (noise 0.19 ms) |
| Watching another service on the node, not this one | 2,000 | 2m | not measurable (noise 29m) | not measurable (noise 89m) | not measurable (noise 0.03 ms) | not measurable (noise 0.11 ms) |
| Watching a Go service | 500 | 8m | 38m | 52m | 0.05 ms | not measurable (noise 0.19 ms) |
| Watching a Go service | 2,000 | 29m | 132m | 164m | 0.05 ms | 0.11 ms |
| Watching a service in another language | 500 | 9m | 13m | not measurable (noise 35m) | not measurable (noise 0.04 ms) | not measurable (noise 0.19 ms) |
| Watching a service in another language | 2,000 | 29m | 49m | 110m | not measurable (noise 0.03 ms) | not measurable (noise 0.11 ms) |

OBI v1.0.1, measured 2027-01-01 on 3 GitHub Actions VMs (4 CPUs each), 5 rounds on each, 20 seconds per cell, medians; 1000m is one CPU. The application is a Go service that does almost nothing: without OBI, at 2,000 requests/s, its p50 is 0.16 ms and its p99 0.24 ms. "Another language" is the same service with OBI's Go-specific probes turned off. A difference no larger than the largest one between two measurements without OBI is shown as not measurable. The machines differ a lot: watching a Go service at 2,000 requests/s, the extra CPU in the application ranged from 74m to 152m. OBI's memory peaked at 312 MiB, and it counted at least 99.95% of the requests.

<!-- OBI_OVERHEAD_END -->

- **Much of the extra CPU counts as the application's**, not OBI's, because the probes run inside its process; a Go service shows it most. If the application has a CPU limit, make sure it has room before you turn OBI on.
- **More requests cost more CPU.** The p50 added was about the same at both rates, so services that were already fast are affected most in proportion.
- Database calls and higher request rates were not measured.

## Limitations

- **A hung request does not show up in latency** until it ends. Pair every latency alert with an error-rate alert.
- **`absence` alerts suit only services with constant traffic.** After 5 minutes without requests OBI removes the series, which looks the same as the service being gone.
- **When OBI stops, every tenant's `absence` alert fires at once**, while error-rate and latency alerts go quiet. Alert on OBI itself separately; `up` is not enough, as it is already `1` while OBI is still analysing programs at startup.
- **Once a service sends metrics with an OpenTelemetry SDK, OBI stops measuring it by default**; read the SDK's metrics instead.
- **A request that passes nginx and then the application counts once in each.** To look at one of them, use `selectors: {k8s_owner_name: <name>}`.
- Routes, database names and database host names appear in labels; full SQL text does not.
