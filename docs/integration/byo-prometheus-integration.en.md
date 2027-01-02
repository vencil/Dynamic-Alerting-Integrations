---
title: "Connect Your Own Prometheus"
tags: [integration, prometheus, byop]
audience: [platform-engineer, sre]
lang: en
---
# Connect Your Own Prometheus

> **Language / 語言：** **English (Current)** | [中文](./byo-prometheus-integration.md)

You already run Prometheus and do not have to replace it. Add two scrape jobs, mount the rule packs, and the platform's dynamic thresholds work. Most of your existing rules and dashboards stay as they are; only those that select database exporters by `job` or `instance` have to change (see step 1).

If you use Prometheus Operator (kube-prometheus-stack), follow [Prometheus Operator integration](prometheus-operator-integration.en.md) instead.

## Before you start

- **Prometheus ≥ 2.42**, with a ServiceAccount that can list and watch `endpointslices` in `discovery.k8s.io`. Without that permission it finds nothing to scrape.
- **threshold-exporter installed in the same cluster**; see the [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.md).
- A way to run `da-tools`; see [Docker usage](../cli-reference.en.md#how-to-run-it).

Replace `localhost:9090` in the commands with your Prometheus address, or port-forward first.

⛔ **Set the cluster name first.** The rules evaluate per cluster, so a single cluster needs it too:

```yaml
global:
  external_labels:
    da_cluster: cluster-a   # this cluster's id; a single cluster sets it too, one fixed value
```

The label travels with alerts and with data sent across clusters. A central Prometheus that also scrapes tenants' exporters itself needs an extra step; see [tenants in several clusters](../design/multi-cluster-tenants.en.md).

## Step 1: Scrape the tenants' exporters

💡 **Rather not write scrape config by hand?** With one namespace per tenant and Prometheus 2.43 or later, the chart in step 3 also creates the two jobs of steps 1 and 2. Read the table below, follow [Limit who can set the platform label](#limit-who-can-set-the-platform-label) in step 2, then do step 3 and come back to run the checks of these two steps.

The rules pair "the value now" with "this tenant's threshold" by the `tenant` label. Database exporters do not carry that label, so it is added at scrape time. ⛔ When the labels do not match there is no error message; the alerts simply never fire.

First decide where `tenant` comes from. Its value must equal the tenant name in `conf.d`:

| Your setup | What to do |
|---|---|
| One namespace per tenant (recommended) | Copy the job below |
| Several namespaces belong to one tenant | Change the step that writes `tenant`; see [Other mappings](#other-mappings) |
| Tenants share a namespace, each with its own exporter | Same as above |
| One database serves several tenants | Copy the job below, then declare who owns which partition; see [Other mappings](#other-mappings) |

```yaml
scrape_configs:
  # ⛔ This job writes tenant, so it must be named tenant-exporters: the rules trust no
  # other job's tenant, and under any other name healthy tenants page as absent.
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
        regex: "shop|payments|db-a"        # ← your tenant namespaces; any names work
      # Leave platform components to Step 2's platform-components: a platform chart in a
      # tenant namespace scraped here too would read job="tenant-exporters", lost to the platform alerts
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
      # Keep each pod's target on the annotated port only (the annotation must name the port the pod listens on)
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      # Read the annotated path when metrics are not at /metrics
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_path]
        action: replace
        target_label: __metrics_path__
        regex: (.+)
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

When you copy it, change only the namespace `regex`: list your tenant namespaces separated by `|`, and add new tenants as they come. The namespaces can have any names, but this example uses the name of the namespace as the tenant ID, so **the tenant ID in `conf.d` must equal it**: for the namespace `shop`, the tenant ID is `shop` (to map to a different name, see [Other mappings](#other-mappings)). `conf.d` decides who is a tenant; this line only keeps other services from being scraped as tenants. The rest is there for a reason:

- **The job name** must be `tenant-exporters`: the rules trust the `tenant` of this job only. A job of yours that already scrapes these exporters, with a `namespace` and no `tenant` on the series, can stay as it is: the rules find the tenant from `namespace_tenants:` in `conf.d` (undeclared, the tenant of the same name). The `relabel_configs` of that job must write `namespace`, without `honor_labels`; otherwise an exporter can claim another tenant's namespace. When both jobs scrape one exporter, its `instance` must be the same in both, or it counts twice. That takes threshold-exporter v2027.1.0 or later.
- **The `namespace` and `pod` steps** stay last, as written. `da-tools diagnose` finds Pods by them.
- **`metric_relabel_configs`** drops series that use the platform's own names. Without it a tenant can send thresholds or maintenance state itself and affect other tenants. Every job that scrapes tenants' exporters needs it.
- Scrape kube-state-metrics and the platform components in other jobs, not in this one.

Each exporter's Service needs two annotations: `prometheus.io/scrape: "true"`, and `prometheus.io/port` with **the port the Pod really listens on**. Without the port it is not scraped.

⚠️ With this job, `job` is always `tenant-exporters` and `instance` is `<Pod IP>:<port>`. Rules, silences and dashboards that select by the old `job` or `instance` find nothing; use `tenant` instead.

Check that every tenant has a row and `up` is `1`:

```bash
curl -s http://localhost:9090/api/v1/query --data-urlencode 'query=up{job="tenant-exporters"}' \
  | jq '.data.result[] | {tenant: .metric.tenant, instance: .metric.instance, up: .value[1]}'
```

Each tenant also has to list its exporters in `conf.d` with `_expected_exporters` (for example `[mariadb]`). Without it nothing alerts when an exporter disappears altogether, and the tenant receives `TenantExporterUndeclared`.

### Other mappings

**Several namespaces belong to one tenant**, for example `shop-read` and `shop-write` both count as `shop`. Keep the step that writes `tenant` and add this one after it; namespaces that do not match keep their own name:

```yaml
- source_labels: [__meta_kubernetes_namespace]
  target_label: tenant
  regex: "(.+)-(?:read|write)"        # ← your suffixes
  replacement: "$1"
```

**Tenants share a namespace**: put a `tenant` label on each Service, and replace the step that writes `tenant` with:

```yaml
- source_labels: [__meta_kubernetes_service_label_tenant]
  target_label: tenant
- source_labels: [tenant]
  action: keep
  regex: .+
```

Services without the label are not scraped. ⚠️ Whoever can change this label can make their metrics count as another tenant's, so limit who can change it.

**One database serves several tenants**: tablespace usage of Oracle and DB2 can be handed to other tenants with `_partition_owners`; see [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md). All other metrics still count toward the database's owner.

⛔ The mappings above work for database metrics only. By default, Kubernetes alerts such as CPU, memory and disk read only **the namespace named exactly like the tenant ID**. When the names differ, state which tenant each namespace belongs to in the `_defaults.yaml` at the `conf.d` root:

```yaml
namespace_tenants:
  shop-prod: shop
  shop-read: shop
```

- threshold-exporter must be newer than v2.9.0; v2.9.0 and older do not read this declaration, so upgrade first.
- A listed tenant has only the namespaces listed for it; to keep the one named like its ID, list it too.
- Only this file counts; the section has no effect in a tenant file.
- Alerts a tenant writes in `_custom_alerts` read this section too, once the rule pack is recompiled with the new da-tools.
- For [PromQL rules a tenant writes itself](../custom-rule-governance.en.md) on metrics such as disk and CPU, `da-tools lint` needs `--config-dir` to check them against this section.
- Before giving a namespace to another tenant, change or remove the former tenant's PromQL rules that name that namespace and reload them; rules already loaded do not follow the declaration.
- Afterwards, confirm with `da-tools byo-check prometheus`: it lists the tenants that have no Pod in a namespace of their own.

For the reasons and limits, see [ADR-402](../adr/402-tenant-mapping-topologies.en.md).

## Step 2: Scrape threshold-exporter

Add one more job. It finds its targets by the platform label on the Service, whichever namespace the chart is in:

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

⛔ Do not write the Service address in `static_configs`. That is a single target, so a missing replica goes unnoticed and the replica-count alert keeps firing.

Check that there is one row per replica (2 by default) with `up` at `1`, and that every tenant has thresholds:

```bash
curl -s http://localhost:9090/api/v1/query --data-urlencode 'query=up{job="threshold-exporter"}' \
  | jq '.data.result[] | {instance: .metric.instance, up: .value[1]}'
curl -s http://localhost:9090/api/v1/query --data-urlencode 'query=count by(tenant) (user_threshold)' \
  | jq '.data.result[] | {tenant: .metric.tenant, thresholds: .value[1]}'
```

### Limit who can set the platform label

This job trusts any Service labelled `dynamic-alerting.io/scrape: platform`. Whoever can set that label can send thresholds and maintenance state for any tenant.

If tenants can create or change Services in the cluster, apply the admission policy (Kubernetes 1.30 or later). It allows such a Service only in a namespace marked as the platform's. ⚠️ Mark the namespaces before applying it, or the platform's charts cannot be installed:

```bash
# 1. List the Services that carry the label: each one should be a platform chart's. Delete
#    any that is not — the policy does not remove what already exists
#    (Prometheus reads every symbol in a label key as `_`, so look-alike keys count too)
kubectl get svc -A -o json | jq -r '.items[]
  | select(any((.metadata.labels // {}) | to_entries[]; .value == "platform"
      and (.key | gsub("[^a-zA-Z0-9]"; "_")) == "dynamic_alerting_io_scrape"))
  | "\(.metadata.namespace)/\(.metadata.name)"'
# 2. Mark every platform namespace listed above
kubectl label namespace monitoring dynamic-alerting.io/platform=true
# 3. Apply the policy (the file is in this repository; clone it first)
kubectl apply -f k8s/admission/platform-scrape-label.yaml
# 4. Run step 1 again: a Service labelled before the policy applied is not removed
```

It only works if tenants cannot create namespaces, change a namespace's labels, or change this policy (see [Permissions not to give](../cross-tenant-configmap-hardening.en.md#permissions-not-to-give)). Do not install a platform chart in a tenant's namespace either.

### Limit who can reach the exporter

The chart's NetworkPolicy restricts the port but not the source by default. To admit only your Prometheus, set `networkPolicy.allowExternal: false` and fill in both `networkPolicy.prometheusNamespace` and `networkPolicy.prometheusPodLabels`.

## Step 3: Load the rule packs

⚠️ Alerts start going out as soon as the rules load. If your Prometheus is already connected to your Alertmanager, [connect Alertmanager](byo-alertmanager-integration.en.md) first, so that it runs the generated config: `Watchdog` always fires, and `TenantSilentWarning` and `TenantSilentCritical` are signals for silent mode. Without that they all go to your default receiver.

**1. Install the rule-packs chart.** For `-n`, use the namespace Prometheus runs in: a Pod can mount only ConfigMaps of its own namespace.

```bash
helm install rule-packs oci://ghcr.io/vencil/charts/rule-packs --version 0.0.0-dev -n monitoring \
  --set 'scrape.tenantNamespaces={shop,payments,db-a}'
```

- For `--version`, use a version newer than v2.9.0 from [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases); older ones do not have this chart. You can also clone this repository and use `./helm/rule-packs` without `--version`.
- `scrape.tenantNamespaces` lists the tenants' namespaces; the chart writes scrape config only when it is set. If you wrote the jobs of steps 1 and 2 yourself, leave it out, or everything is scraped twice.
- Each rule pack is one ConfigMap. You can keep the ones you do not use, because a pack without its exporter does not fire. The exception is `kubernetes`: if you scrape cAdvisor but not kube-state-metrics, `PodStateMetricsMissing` tells you so. To leave a pack out, see the [chart's README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/rule-packs/README.en.md).
- If you applied ConfigMaps of the same names with `kubectl apply` before, add `--take-ownership` (Helm 3.17 or later) so that the chart manages them.

The install prints what to paste in steps 2 and 3 below, with every rule pack listed. To see it again, run `helm get notes rule-packs -n monitoring`.

**2. Mount them into Prometheus.** `platform`, `liveness` and `operational` are required, without `optional`: if they are missing, silent mode and the "exporter is gone" alerts disappear without a trace. Excerpt:

```yaml
volumes:
  - name: dynamic-alerting
    projected:
      sources:
        # required: do not write optional
        - configMap: {name: prometheus-rules-platform}
        - configMap: {name: prometheus-rules-liveness}
        - configMap: {name: prometheus-rules-operational}
        # the other packs
        - configMap: {name: prometheus-rules-mariadb, optional: true}
        - configMap: {name: prometheus-rules-redis, optional: true}
        # ...
  - name: dynamic-alerting-scrape          # only with scrape.tenantNamespaces
    configMap: {name: prometheus-scrape-dynamic-alerting}
```

```yaml
volumeMounts:
  - name: dynamic-alerting
    mountPath: /etc/prometheus/rules/dynamic-alerts
    readOnly: true
  - name: dynamic-alerting-scrape          # only with scrape.tenantNamespaces
    mountPath: /etc/prometheus/scrape/dynamic-alerts
    readOnly: true
```

**3. Have Prometheus read those directories.**

```yaml
rule_files:
  - "/etc/prometheus/rules/*.yml"                    # your existing rules
  - "/etc/prometheus/rules/dynamic-alerts/*.yml"     # added
scrape_config_files:                                 # only with scrape.tenantNamespaces; Prometheus 2.43 or later
  - "/etc/prometheus/scrape/dynamic-alerts/*.yml"    # added
```

**4. Reload.**

```bash
curl -X POST http://localhost:9090/-/reload     # needs --web.enable-lifecycle
```

If that is not enabled, send `SIGHUP` to the Prometheus process. Step 2 changes the Pod, so Prometheus restarts once. Later, when you upgrade the chart or a ConfigMap changes, wait 1 to 2 minutes for it to reach the Pod, then reload.

Some packs need more data:

| To use | Also do |
|---|---|
| `kubernetes` | Scrape kube-state-metrics and cAdvisor; see [Kubernetes metrics](#kubernetes-metrics) |
| `blackbox`, disk alerts | See [Disk and endpoint alerts](infrastructure-and-endpoint-alerts.en.md) |
| Tenants' custom alerts | Also mount `prometheus-rules-custom-alerts`; see [GitOps deployment](gitops-deployment.en.md) |

### Kubernetes metrics

Two jobs in [`configmap-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-prometheus.yaml) can serve as examples:

- **`monitoring-components`** scrapes kube-state-metrics. It only looks in the `monitoring` namespace; change that if yours is elsewhere. kube-state-metrics needs the argument `--metric-labels-allowlist=pods=[app.kubernetes.io/version]`, or thresholds set per version have no effect.
- **`kubelet-cadvisor`** scrapes containers' CPU, memory and disk I/O. The `db-.+` in the example is the demo environment's naming. Replace it with your tenant namespaces, or remove that step (which also stores the other namespaces' data). A tenant that is missed receives `ContainerMetricsMissing`. Prometheus' ServiceAccount needs list and watch on `nodes`, and get on `nodes/proxy`; see [`rbac-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/rbac-prometheus.yaml).

⛔ Only one job may scrape each kind of metric. If you already scrape cAdvisor or kube-state-metrics, keep your job and do not add another: scraping twice doubles CPU and memory usage and raises false alerts. Check that your job keeps the metrics needed and does not write `tenant`.

## Verify

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
```

⛔ `PASS` alone is not enough, because a `⚠` does not make it fail. Go through the lines:

- There is no `✗`, and you have looked into every `⚠`.
- `step1_tenant_label` lists your tenants. A `⚠` means no tenant exporter is scraped, or a target lacks `tenant`.

For each check and the exit codes, see the [CLI reference](../cli-reference.en.md#byo-check).

Then confirm that values and thresholds really pair up. With MariaDB as the example, this query should return one row per tenant; no result means `tenant` does not match or nothing is scraped:

```bash
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=tenant:mysql_connection_usage:percent - on(tenant) group_left() tenant:alert_threshold:mysql_connection_usage_percent' \
  | jq '.data.result[] | {tenant: .metric.tenant, diff: .value[1]}'
```

Your old alerting rules do not conflict, because the metric names differ. To replace them, [run both side by side first](../shadow-monitoring-sop.en.md).

**Next**: [connect your own Alertmanager](byo-alertmanager-integration.en.md) so that alerts reach each tenant.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The step 1 query returns nothing | Missing `endpointslices` permission, a namespace `regex` that does not cover the tenant, or a Service without the annotations |
| `cluster_identity` fails | `da_cluster` is not set; see [Before you start](#before-you-start) |
| `external_labels_tenant` fails | `external_labels` contains `tenant`; remove it. It makes platform alerts look like one tenant's, so they can be silenced |
| `reserved_series` fails | A job scraping tenants' exporters lacks the `metric_relabel_configs` from step 1 |
| `step3c_mysql_max_connections` warns | mysqld_exporter does not send `max_connections`, so the connection usage alerts never fire. Enable `--collect.global_variables` |
| `step6_infra_tenant_label` warns | The job for cAdvisor or the kubelet writes `tenant`; remove that. These series identify the tenant by `namespace` only |
| `step8_tenant_namespace` warns | The listed tenants have no Pod in a namespace of their own, so no Kubernetes alert fires for them. Their own namespaces are the ones declared in `namespace_tenants:`, or the one of the same name when none is; see [other mappings](#other-mappings) |
| The Prometheus Pod does not start | One of the three required ConfigMaps is missing or in another namespace |
| Only one row for threshold-exporter | It is still scraped by Service address; see step 2 |
| Rule evaluation is slow | The cluster has thousands of Pods that belong to no tenant. cAdvisor can be limited to the tenants' namespaces. For kube-state-metrics keep the namespaces of the tenants **and of the platform components** (such as `monitoring`), plus the series without a `namespace` label (such as `kube_node_*`), or the platform's own alerts stop working |

## With Thanos or VictoriaMetrics

The rule packs use only standard PromQL.

- **Thanos**: load the packs into Thanos Ruler and make sure the Querier sees both the tenants' metrics and the thresholds. Against a Querier, `byo-check` cannot read the cluster name and skips that check; run `da-tools federation-check edge` against each Prometheus behind it.
- **VictoriaMetrics**: the scrape configuration is the same, and vmalert loads the rules. For its flags, how to verify, and the few results that differ from Prometheus, see [Connect VictoriaMetrics](victoriametrics-integration.en.md).

If several clusters each have a Prometheus, see [Several Clusters: Manage Alerts Centrally](federation-integration.en.md).

## Rule pack list

"R" is recording rules, "A" is alerting rules. This table is generated; do not edit it by hand.

<!-- BYO_RULEPACK_TABLE_START -->
| ConfigMap Name | Contents | Rules |
|---|---|---|
| `prometheus-rules-mariadb` | `mariadb-recording.yml`, `mariadb-alert.yml` | 19R + 25A |
| `prometheus-rules-kubernetes` | `kubernetes-recording.yml`, `kubernetes-alert.yml` | 58R + 31A |
| `prometheus-rules-redis` | `redis-recording.yml`, `redis-alert.yml` | 18R + 21A |
| `prometheus-rules-mongodb` | `mongodb-recording.yml`, `mongodb-alert.yml` | 11R + 15A |
| `prometheus-rules-elasticsearch` | `elasticsearch-recording.yml`, `elasticsearch-alert.yml` | 18R + 18A |
| `prometheus-rules-oracle` | `oracle-recording.yml`, `oracle-alert.yml` | 15R + 13A |
| `prometheus-rules-db2` | `db2-recording.yml`, `db2-alert.yml` | 18R + 13A |
| `prometheus-rules-clickhouse` | `clickhouse-recording.yml`, `clickhouse-alert.yml` | 20R + 15A |
| `prometheus-rules-postgresql` | `postgresql-recording.yml`, `postgresql-alert.yml` | 16R + 18A |
| `prometheus-rules-kafka` | `kafka-recording.yml`, `kafka-alert.yml` | 12R + 8A |
| `prometheus-rules-rabbitmq` | `rabbitmq-recording.yml`, `rabbitmq-alert.yml` | 16R + 14A |
| `prometheus-rules-jvm` | `jvm-recording.yml`, `jvm-alert.yml` | 12R + 10A |
| `prometheus-rules-nginx` | `nginx-recording.yml`, `nginx-alert.yml` | 9R + 9A |
| `prometheus-rules-blackbox` | `blackbox-recording.yml`, `blackbox-alert.yml` | 8R + 6A |
| `prometheus-rules-platform` | `platform-alert.yml` | 2R + 76A |
| `prometheus-rules-liveness` | `liveness-recording.yml`, `liveness-alert.yml` | 4R + 7A |
| `prometheus-rules-operational` | `operational-alert.yml` | 0R + 3A |
<!-- BYO_RULEPACK_TABLE_END -->
