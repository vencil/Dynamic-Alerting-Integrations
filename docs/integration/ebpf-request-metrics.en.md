---
title: "Request Errors and Latency with eBPF"
tags: [integration, prometheus, custom-alerts, ebpf]
audience: [platform-engineer, sre]
lang: en
---
# Request Errors and Latency with eBPF

> **Language / 語言：** **English (Current)** | [中文](./ebpf-request-metrics.md)

[OBI](https://opentelemetry.io/docs/zero-code/obi/) (OpenTelemetry eBPF Instrumentation) watches a program's HTTP requests and database calls from the Linux kernel. Without changing the application or adding an SDK, tenants can set [custom alerts](custom-alert-patterns.en.md) on HTTP error rate and latency.

⚠️ **Read the [limitations](#limitations) first.** While OBI is down, error-rate and latency alerts stay quiet; `ObiNotMeasuring` from step 3 tells you. [What it costs](#what-it-costs) has only been measured on CI virtual machines; run it in a test cluster with your own traffic first and compare CPU and p99 with and without it.

## Before you start

- Nodes run Linux 5.8 or later (RHEL family: 4.18 or later) with a kernel that supports BTF.
- You accept OBI's privileges: root or several kernel capabilities, and sight of every process on the node. The platform's charts do not include OBI; you deploy and upgrade it.
- You have one cluster. The central Prometheus of a multi-cluster setup does not receive these metrics yet.
- Each namespace belongs to one tenant. When its name differs from the tenant ID, [declare its owner](byo-prometheus-integration.en.md#other-mappings) first.

## 1. Deploy OBI

Follow the [official Kubernetes steps](https://opentelemetry.io/docs/zero-code/obi/setup/kubernetes/) to run it as a DaemonSet in the `obi` namespace, with the image pinned to one version (this guide was tested with v1.0.1). Keep other DaemonSets out of that namespace: the alert in step 3 uses its node count to tell whether a node lacks OBI. The scrape job finds it only if:

- The pods carry the label `app.kubernetes.io/name: obi`.
- Container port `8999` is named `metrics`.
- It uses the configuration below, with `team-*` changed to your tenant namespaces.

```yaml
# OBI configuration file
discovery:
  instrument:
    - k8s_namespace: "team-*"
    - k8s_namespace: obi              # OBI measures itself too; the alert in step 3 needs it
      exe_path: "*/obi"
  default_exclude_instrument:         # replaces the default list, which excludes OBI itself
    - exe_path: "*otelcol*"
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
- ⛔ Keep both the `obi` entry under `instrument` and `default_exclude_instrument`; without either, `ObiNotMeasuring` fires all the time. This also lifts the default exclusion of namespaces such as `monitoring` and `kube-system`, so do not change `team-*` to `*`.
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

## 3. Add the rules

A `ratio` alert applies its selectors to both the numerator and the denominator, so the 5xx responses need a metric of their own before their share of all requests can be computed. `ObiNotMeasuring` tells the platform team when OBI is not measuring. Load them into Prometheus:

```yaml
groups:
  - name: obi-http-errors
    rules:
      - record: obi_http_server_request_errors_count
        expr: obi_http_server_request_duration_seconds_count{http_response_status_code=~"5.."}
  - name: obi-health
    rules:
      - alert: ObiNotMeasuring        # OBI is not measuring
        expr: |
          group by (node) (up{job="obi"})
            unless on (node) group by (node) (obi_http_server_request_duration_seconds_count{namespace="obi"})
          or absent(up{job="obi"})
          or max(kube_daemonset_status_desired_number_scheduled{namespace="obi"}) > count(group by (node) (up{job="obi"}))
        for: 5m
        labels:
          severity: warning
          alert_source: platform
        annotations:
          summary: "OBI is not measuring{{ with $labels.node }} on node {{ . }}{{ end }}: error-rate and latency alerts on obi_ metrics stay quiet"
          summary_zh: "OBI 沒有在量{{ with $labels.node }}（節點 {{ . }}）{{ end }}：用 obi_ 指標的錯誤率與延遲告警不會響"
          runbook_url: "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/integration/ebpf-request-metrics.md#obinotmeasuring"
```

Keep the `obi_` prefix of the error count and its `namespace` label; without them the tenant is not recognised.

`ObiNotMeasuring` fires when OBI is there but has not measured itself, when there is no OBI at all, or when a node that should run OBI has none (this one needs kube-state-metrics). It carries `alert_source: platform` and reaches you only once you [set who receives platform alerts](alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts). You pasted these rules yourself: after an upgrade, compare them with the current guide and paste them again.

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
      - recipe: p99_latency           # request p99 above 1 s
        name: http_p99
        metric: obi_http_server_request_duration_seconds
        quantile: "0.99"
        op: ">"
        window: 5m
        threshold: "1:warning"
```

- **To watch one service**, add `selectors: {k8s_owner_name: <Deployment name>}` to either alert. Without it all of the tenant's services count together, and a busy one hides a small one.
- **With few requests the ratio jumps**: one error among 5 requests in 5 minutes is 20%. Give such a service a longer `window`.
- **Keep a p99 threshold below 10 seconds**: OBI's last bucket ends there, so slower requests count as 10 seconds.

Afterwards recompile the rules and load them, as in [GitOps deployment](gitops-deployment.en.md). The available metrics (in seconds, each with `_bucket`, `_count` and `_sum`):

| Metric | Measures | Main labels |
|---|---|---|
| `obi_http_server_request_duration_seconds` | HTTP requests the service receives | `http_route`, `http_response_status_code` |
| `obi_http_server_request_errors_count` (the rule in step 3; this name only) | How many of them answered 5xx | As above |
| `obi_http_client_request_duration_seconds` | HTTP requests the service sends | `http_response_status_code` |
| `obi_db_client_operation_duration_seconds` | The service's database calls. ⛔ For troubleshooting only, [not for alerts](#do-not-alert-on-database-metrics) | `db_system_name`, `db_operation_name`, `server_address`, `error_type` |

The metric picker of the management UI does not list them; copy the names from this table. For MariaDB too, `db_system_name` is `mysql`.

### Do not alert on database metrics

`obi_db_client_operation_duration_seconds` shows which service calls which database and which operation is slow. An alert on it would fire for nothing and miss real trouble:

- **It misses successful queries.** When a connection was opened before OBI began to watch the service, OBI may not know the statements already prepared on it and then does not count them, while failed queries still count. [Upstream lists this limit](https://github.com/open-telemetry/opentelemetry-ebpf-instrumentation/blob/v1.0.1/devdocs/features.md) for MySQL, PostgreSQL and MSSQL; we have reproduced it on PostgreSQL. The error rate can then read 100%, and slow queries do not show. This happens after OBI restarts, and also to a newly deployed service: OBI needs a few seconds to begin watching a new process, and most services connect as soon as they start. It lasts until the service reconnects.
- **It counts almost no errors while the database is down.** With no connection there is no query to count.

To see what a database problem does to users, watch HTTP error rate and latency; for the database itself, use its exporter and [rule pack](../design/rule-packs.en.md).

## 5. Verify

One row per container, including OBI itself on every node; `pod` is `<namespace>.<pod>.<container>`:

```bash
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=count by (node, exported_instance) (obi_http_server_request_duration_seconds_count)' \
  | jq '.data.result[] | {node: .metric.node, pod: .metric.exported_instance, series: .value[1]}'
```

With no data, check in this order: is `up{job="obi"}` `1`, has the service received requests since OBI started, was `team-*` changed, does every entry of the configuration have `instance`.

### ObiNotMeasuring

While it fires, error-rate and latency alerts from that node cannot be trusted. When it names no node, there is no OBI at all, or a node lacks one.

1. `kubectl -n obi get pods -o wide`: does the node have an OBI pod, and is it restarting or unschedulable?
2. If it runs, read `kubectl -n obi logs <pod>` and check that the configuration of step 1 still has the `obi` entry and `default_exclude_instrument`.
3. If both are fine, delete the pod so that it restarts. It should be back in the query above within about a minute.

When the alert clears, OBI measures itself again, no more than that. Run the query above once more and check that every service with traffic is there.

## What it costs

<!-- OBI_OVERHEAD_START -->

| What OBI is doing | Requests/s | CPU OBI uses | Extra CPU in the application | Extra CPU on the machine | p50 added | p99 added |
|---|---:|---:|---:|---:|---:|---:|
| Watching another service on the node, not this one | 500 | 2m | 5m (5m to 9m) | 18m (9m to 25m) | 0.01 ms (0.01 ms to 0.02 ms) | not measurable |
| Watching another service on the node, not this one | 2,000 | 2m | 22m (12m to 25m) | 55m (28m to 59m) | 0.02 ms (0.01 ms to 0.02 ms) | 0.02 ms (0.01 ms to 0.03 ms) |
| Watching this Go service | 500 | 8m | 38m (21m to 42m) | 52m (33m to 54m) | 0.05 ms (0.04 ms to 0.06 ms) | 0.06 ms (0.05 ms to 0.09 ms) |
| Watching this Go service | 2,000 | 29m | 132m (74m to 152m) | 164m (97m to 184m) | 0.05 ms (0.03 ms to 0.05 ms) | 0.11 ms (0.04 ms to 0.17 ms) |
| Watching this service with kernel probes only (how it watches other languages) | 500 | 9m | 13m (11m to 20m) | 32m (27m to 52m) | 0.03 ms (0.02 ms to 0.03 ms) | not measurable |
| Watching this service with kernel probes only (how it watches other languages) | 2,000 | 29m | 49m (31m to 65m) | 110m (73m to 157m) | 0.03 ms (0.01 ms to 0.03 ms) | 0.08 ms (0.06 ms to 0.15 ms) |

OBI v1.0.1, measured 2027-01-01 on 3 GitHub Actions VMs (4 CPUs each), 5 rounds on each, 20 seconds per cell. Each number is the median of all rounds, with the range of the machines' medians in brackets; 1000m is one CPU. The application is a Go service that does almost nothing: without OBI, at 2,000 requests/s, its p50 is 0.16 ms and its p99 0.24 ms. "The machine" includes the load generator running on it. A cell is not measurable when fewer than nine rounds in ten changed in the same direction. OBI's memory, read after each load, was at most 312 MiB; its peak at startup was not measured. It counted at least 99.95% of the requests.

<!-- OBI_OVERHEAD_END -->

- **Much of the extra CPU counts as the application's**, not OBI's, because the probes run inside its process; a Go service shows it most. If the application has a CPU limit, make sure it has room before you turn OBI on.
- **Services OBI does not watch are affected too**, because its kernel probes run for every TCP connection on the node.
- **More requests cost more CPU.** The added latency is under 0.2 ms, which only shows on services that were already fast.
- Not measured: database calls, TLS, services actually written in other languages, many watched services on one node, and higher request rates.

## Limitations

- **When OBI stops, every tenant's `absence` alert fires at once**, while error-rate and latency alerts go quiet. While `ObiNotMeasuring` fires, those `absence` alerts may be false; the platform does not mute them, because the service may really be down.
- **`ObiNotMeasuring` does not see**: a single pod that is missed, OBI getting stuck on a new large program after it was healthy, and measurement broken only for languages other than Go (OBI is a Go program, so it measures itself the Go way). Without kube-state-metrics it does not see a single node that lacks OBI either.
- **Upstream lists a [known problem](https://github.com/open-telemetry/opentelemetry-ebpf-instrumentation/blob/v1.0.1/TELEMETRY.md): after a pod starts or restarts, its metrics may stay missing until OBI restarts.** The cause is not confirmed. We restart many pods every week, on one node with little traffic, and have not reproduced it. After each deployment, run the query of step 5 and check that every pod with traffic is listed; if one is missing, restart OBI on its node.
- **A hung request does not show up in latency** until it ends. Pair every latency alert with an error-rate alert.
- **`absence` alerts suit only services with constant traffic.** After 5 minutes without requests OBI removes the series, which looks the same as the service being gone.
- **Once a service sends metrics with an OpenTelemetry SDK, OBI stops measuring it by default**; read the SDK's metrics instead.
- **A request that passes nginx and then the application counts once in each.** To look at one of them, use `k8s_owner_name` as in step 4.
- Routes, database names and database host names appear in labels; full SQL text does not.
