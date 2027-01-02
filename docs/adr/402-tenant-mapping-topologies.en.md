---
title: "ADR-402: Tenant Mapping Topologies (1:1, N:1)"
tags: [adr, architecture]
audience: [platform-engineers]
lang: en
---

# ADR-402: Tenant Mapping Topologies (1:1, N:1)

> **Language / 語言：** **English (Current)** | [中文](402-tenant-mapping-topologies.md)

## Status

**Accepted** (2026-03-16)

## Decision in brief

**A series belongs to the tenant of its `namespace`. The platform declares in conf.d which tenant a namespace belongs to, and a tenant with no declaration is the namespace named like its id. This holds for database metrics and for infrastructure metrics such as disk, PVC and node. When an exporter is not in its tenant's namespace, or the data goes to a central Prometheus from several clusters, the platform's scrape job (`tenant-exporters`) writes `tenant` at scrape time instead.** Supported are one namespace per tenant (1:1, the default) and several namespaces per tenant (N:1). When one instance holds several tenants (1:N), Oracle and DB2 tablespace usage moves to its tenant during rule evaluation, see [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md); for other metrics with a partition label, users rewrite `tenant` at scrape time themselves.

## Background

In enterprise environments, the mapping between database instances and tenants is not always one-to-one:

| Topology | Description | Typical scenarios |
|:---------|:------------|:------------------|
| **1:1** | One namespace/instance maps to one tenant | Independently deployed microservices, dedicated DB |
| **N:1** | Several namespaces/instances aggregate to one tenant | One tenant in several clusters, DR pairs, read-write splitting |
| **1:N** | One instance holds several logical tenants | Oracle multi-schema, DB2 multi-tablespace, shared RDS |

**1:N.** A shared instance's metrics carry only `instance`, not a tenant; the tenant hides in labels such as `schema` or `tablespace`, or is not on the metric at all. The exporter does not know how the instance is divided among tenants. For the rule packs to apply different thresholds to different tenants on the same instance, `tenant` has to be on the series the rule packs read.

**Infrastructure metrics.** The scrape configuration can label the database metrics of several namespaces with one `tenant`, but infrastructure metrics (disk, PVC, node) carry only `namespace` and never see that setting:

- **Going by the name alone misses alerts.** When the pods of tenant `db-a` run in `db-a-read` and `db-a-write`, looking for a namespace named after the tenant id finds no series, and the alert never fires. Namespace names are usually settled long before, and cannot be changed for the sake of alerts.
- **Going by the name alone also picks the wrong tenant.** Whoever creates a tenant whose id happens to be the name of someone else's namespace receives that namespace's alerts.
- **1:N is impossible in principle.** A PVC cannot be split between tenants by schema or tablespace.

## Decision

Two topologies are supported:

1. **1:1 (default)**: one namespace is one tenant; no extra configuration.
2. **N:1**: several namespaces belong to one tenant. Declare it once in conf.d; database and Kubernetes alerts both follow it, see "[Tenant attribution of infrastructure metrics](#tenant-attribution-of-infrastructure-metrics)". When the platform's scrape job writes `tenant`, the `relabel_configs` of that job must label these namespaces with the same tenant too; `scaffold_tenant.py --namespaces ns1,ns2` produces that snippet.

### Tenant attribution of database metrics

The rule packs accept an exporter's series from two sources:

- **The platform's scrape job (`job="tenant-exporters"`)**: the `tenant` on the series is used.
- **Any other job**: the series has no `tenant`, and it is taken from the declaration in conf.d by `namespace`. A namespace nobody declared is not read.

So an exporter that is already scraped needs no change to its scrape configuration, as long as its series carry `namespace`. The scrape configuration must write that `namespace` (a target label), and the job must not set `honor_labels`: otherwise the `namespace` an exporter serves itself is believed, and one tenant can put its series under another. Blackbox probes are the exception: a probe's namespace is the prober's, not that of the endpoint's owner, so only the platform's scrape job counts.

**A `tenant` on another job's series is not believed, and the series is not read.** When the scrape configuration does not write `tenant`, the value is the one the exporter itself sends; believing it would let one tenant file its data under another's name.

**When both sources scrape the same exporter, only the platform's job is used.** A sum is then not doubled. The same exporter means the same `namespace`, cluster and `instance`; one that only your job scrapes is still read, so exporters can move to the platform's job one at a time. When both jobs use Kubernetes service discovery and leave `instance` alone, its value is `<Pod IP>:<port>` in both. When one of them rewrites `instance`, one exporter counts as two and a sum doubles: write the same value in both, or keep one job.

A rule pack's author writes the metric name alone; a generator writes this read into every rule, and its check mode refuses any other spelling.

Example: conf.d has a tenant `shop` and no other declaration, and Prometheus holds these three series:

```text
redis_up{job="redis-metrics", namespace="shop", instance="a"} 0
redis_up{job="redis-metrics", namespace="lab", instance="b"} 0
redis_up{job="redis-metrics", namespace="dev", instance="c", tenant="shop"} 0
```

Only the first alerts, for `shop`. `lab` is no tenant's namespace; the `tenant` of the third was written by the exporter. `tests/rulepacks/tenant-from-namespace_test.yaml` pins these cases.

The mapping is the recording rule `tenant:exporter_namespace:info`, computed from `da_tenant_namespace`. When threshold-exporter stops, it keeps what it held until threshold-exporter is back, so a database that goes down in the meantime still alerts. The exception is Prometheus itself being down for more than an hour during that time: the mapping is then lost until threshold-exporter is back.

When one namespace holds several tenants, each with its own exporter, the scrape configuration writes `tenant` from a Service label or annotation ([connecting your own Prometheus](../integration/byo-prometheus-integration.en.md#other-mappings)); each exporter still belongs to one tenant, which is 1:1.

A common case of N:1 is one tenant running in several clusters. Each Prometheus then also says which cluster it is in, and rules are computed per (tenant, cluster); see "One tenant in several clusters" in [ADR-401](./401-multi-cluster-deployment.en.md). The infrastructure alerts described below are judged per cluster too; the namespace declaration is not per cluster, so one namespace name belongs to the same tenant in every cluster.

**When one instance holds several tenants (1:N, for example several schemas on one Oracle), partition-level metrics are attributed by the instance owner's declaration and moved to their tenant at rule evaluation; see [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md).** A shared instance's metrics are of two kinds: those carrying a partition label (`tablespace`, `schema` and the like) can be given to tenants; instance-level ones (connections, memory, wait events, the liveness check) belong to the whole instance and go to its owner, the namespace's tenant. What is supported today is Oracle and DB2 tablespace usage: the owner writes in its own `_partition_owners` "which tablespace of which database (`db_name`) goes to which tenant", threshold-exporter serves `da_partition_owner`, the tablespace recording rules move the series to that tenant with a join, and an undeclared one stays with the owner.

The rule packs read the scraped series itself, so a separate parallel series carrying `tenant` does not change which tenant an alert lands on (see "Alternatives considered"). Nor can each schema run its own exporter: the platform's Oracle and DB2 exporter configurations (`rule-packs/exporters/`) read instance-wide views (Oracle's `v$session` and `dba_tablespace_usage_metrics`, DB2's `MON_GET_DATABASE`), so every exporter would send the same numbers: duplicate alerts and multiplied connections.

For other metrics that carry a partition label, **write `metric_relabel_configs` at scrape time yourself** (relabel rules Prometheus applies to every scraped series before storing it): rewrite `tenant` from the label that tells tenants apart on the series. The platform neither produces nor checks this snippet.

### Example: `metric_relabel_configs` for a shared instance

Add it under the scrape job of the shared instance. `metric_relabel_configs` is applied after `relabel_configs`, so it overrides the `tenant` written from the namespace.

The example uses tablespace series only to show the snippet. For Oracle and DB2 tablespace usage use `_partition_owners` instead; **the two cannot be applied to the same series**: the relabel rewrites `tenant` at scrape time, so a declaration's key (owner, `db_name`, tablespace) matches no series and the partition is not moved; while the owner still has other tablespace series of that database (such as `SYSTEM` below, which stays with it), `PartitionOwnerUnmatched` alerts the owner.


```yaml
metric_relabel_configs:
  # One shared Oracle: tablespaces APP_A_* belong to db-a, APP_B_* to db-b
  - source_labels: [tablespace]
    regex: "APP_A_.*"
    target_label: tenant
    replacement: db-a
  - source_labels: [tablespace]
    regex: "APP_B_.*"
    target_label: tenant
    replacement: db-b
```

Scraped series (the metric and its labels are those the platform's Oracle exporter configuration `rule-packs/exporters/oracle.yaml` defines):

```text
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="APP_A_DATA", type="PERMANENT", db_name="ORCL", dbid="1234567890"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="APP_B_DATA", type="PERMANENT", db_name="ORCL", dbid="1234567890"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="SYSTEM", type="PERMANENT", db_name="ORCL", dbid="1234567890"}
query_interval{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", query="oracle_liveness"}
```

Series stored in Prometheus:

```text
oracledb_tablespace_used_percent{db_name="ORCL", dbid="1234567890", instance="oracle-prod-01:9161", namespace="db-shared", tablespace="APP_A_DATA", tenant="db-a", type="PERMANENT"}
oracledb_tablespace_used_percent{db_name="ORCL", dbid="1234567890", instance="oracle-prod-01:9161", namespace="db-shared", tablespace="APP_B_DATA", tenant="db-b", type="PERMANENT"}
oracledb_tablespace_used_percent{db_name="ORCL", dbid="1234567890", instance="oracle-prod-01:9161", namespace="db-shared", tablespace="SYSTEM", tenant="db-shared", type="PERMANENT"}
query_interval{instance="oracle-prod-01:9161", namespace="db-shared", query="oracle_liveness", tenant="db-shared"}
```

A tablespace no rule matches (`SYSTEM`) and a series without `tablespace` (the `query_interval{query="oracle_liveness"}` the liveness check reads) keep their original `tenant`: an instance-level metric cannot be given to any one schema tenant.

### Tenant attribution of infrastructure metrics

**Which tenant a namespace belongs to is declared by the platform under `namespace_tenants:` (namespace → tenant) in the `_defaults.yaml` at the conf.d root. A tenant that is not listed there is the namespace named like its id; a tenant that is listed has exactly the namespaces listed for it.**

The namespace is the key, so a namespace never has two tenants, while a tenant can have several namespaces. The section has no effect in a tenant's own file: claiming a namespace means receiving its alerts, and nothing in the data shows whether a claim is right, so only the platform decides. When an entry is wrong (an invalid name, an undeclared tenant), that namespace belongs to nobody, the tenant does not fall back to its own name, and `da-guard` reports an error; falling back would turn a typo into someone else's alerts.

threshold-exporter serves the complete mapping, including the tenants that use their own name, as `da_tenant_namespace{tenant, tenant_namespace}`, so rules reading it need no default of their own.

Example: the root `_defaults.yaml` holds this section, and conf.d also has a tenant `db-a` that is not in it:

```yaml
namespace_tenants:
  shop-prod: shop
  shop-read: shop
```

threshold-exporter serves three series, so the Kubernetes pack counts the pods of `shop-prod` and `shop-read` for `shop`, while `db-a` keeps the namespace of its own name; a namespace called `shop` belongs to no tenant:

```text
da_tenant_namespace{tenant="db-a", tenant_namespace="db-a"} 1
da_tenant_namespace{tenant="shop", tenant_namespace="shop-prod"} 1
da_tenant_namespace{tenant="shop", tenant_namespace="shop-read"} 1
```

The self-service alerts of [ADR-105](105-custom-alert-engine.en.md) let tenants set conditions on the platform's infrastructure metrics (for example kubelet's `kubelet_volume_stats_*`). These metrics come from cAdvisor, the kubelet and kube-state-metrics, and natively carry only `namespace`, not `tenant`.

**No scrape writes `tenant` on them; wherever a tenant is needed it is derived from `namespace`.** The kubelet scrape jobs of the Prometheus configuration the platform ships (`k8s/03-monitoring/configmap-prometheus.yaml`) keep only namespaces that start with `db-` and write no `tenant`; a self-managed Prometheus and the Prometheus Operator's kubelet ServiceMonitor need not write it either. The derivation happens in three places:

- The platform rule packs' recording rules (queries Prometheus computes ahead of time and stores as new series) take `tenant` from the mapping above with a join.
- The self-service alert compiler, reading such a metric, keeps a `tenant` a series already carries and otherwise takes it from the mapping above with a join. The compiled pack records its own `custom:tenant_namespace:info`, the same set as the Kubernetes pack's, so it works without the Kubernetes pack too. Which metrics these are is set by the `metric_prefixes` of the packs without `presence` in `rule-packs/threshold-registry.yaml` (kubernetes): `container_`, `kube_`, `kubelet_`.
- A tenant's own rules select such series with `namespace="<the tenant's namespace>", tenant=""`; `tenant="<tenant>"` is refused by the custom-rule lint, since it selects nothing.

**Which namespaces count as tenants is decided by the tenants declared in conf.d (the tenant configuration directory), not by the namespace name.** The Kubernetes rule pack first turns `da_tenant_namespace` into the tenant set `tenant:namespace_declared:info` (one row per namespace with its `tenant`, no `da_cluster`), every rule that needs a tenant joins that set with `* on(namespace) group_left(tenant)`, and a namespace outside the set is not read. While a Prometheus has no `da_tenant_namespace` (the exporter, or an edge's federation job, is not updated yet), the set is built from `tenant_metadata_info` by name instead. The scrape configuration the platform ships still keeps only namespaces starting with `db-`, but only to scrape fewer series; it does not decide tenant identity. A declared tenant whose namespace does not start with `db-` gets no data under the shipped configuration, and the watchdog alert `CustomRecipeDiskInert` points this out; an undeclared namespace, even one starting with `db-`, is not judged by the Kubernetes rule pack.

The set's source exists only on the Prometheus that scrapes threshold-exporter. In a multi-cluster deployment ([ADR-401](./401-multi-cluster-deployment.en.md), [multi-cluster integration guide](../integration/federation-integration.en.md#step-4-split-the-kubernetes-pack-onto-the-edges)) threshold-exporter is on central while the Kubernetes pack's recording rules run on the edges, so each edge adds a federation job that pulls `da_tenant_namespace` and `tenant_metadata_info` from central; central in turn excludes both when pulling from the edges, otherwise a tenant would have two copies. The `da-tools rule-pack-split` report lists the central series edge rules read in `validation.edge_central_inputs`. An edge that pulls neither has no tenants for the Kubernetes pack, and all of its alerts stay silent; central's `KubernetesTenantScopeMissing` reports "this cluster has tenant exporters reporting but sends back no tenant set".

Under central evaluation across clusters, the edges send only series that carry `tenant`, plus the cAdvisor (`container_*`) and kubelet (`kubelet_*`) series of the tenant namespaces; the custom alerts derive the tenant from `namespace` centrally ([multi-cluster integration guide](../integration/federation-integration.en.md#step-3-send-the-data-to-central)). kube-state-metrics' raw series are not sent, so a custom alert reading `kube_*` does not fire in such a deployment, and the Kubernetes pack's recording rules always run on the edges.

Example: when the kubelet serves `kubelet_volume_stats_available_bytes{namespace="db-a", persistentvolumeclaim="data"}` and the matching `_capacity_bytes`, the recording rule the watchdog alert reads yields `tenant:kubelet_volume_stats:count{tenant="db-a"}`; a series with `tenant` but no `namespace` counts for no tenant (cases B and B2 of `tests/rulepacks/rule-pack-kubernetes-custom-disk-inert_test.yaml`).

Example: conf.d declares `db-a` and `shop-a`, neither listed under `namespace_tenants:`, and the cluster also has an undeclared `db-x`. `tenant:namespace_declared:info` holds only `{namespace="db-a"}` and `{namespace="shop-a"}`; `db-x`'s pods count for no tenant. `shop-a` has a disk alert configured and running pods, but the shipped scrape configuration filters out its kubelet metrics, so `CustomRecipeDiskInert{tenant="shop-a"}` fires; an undeclared namespace in the same situation does not (cases K and L of the same test file, and `tests/rulepacks/rule-pack-kubernetes-tenant-scope_test.yaml`).

## Consequences and known limitations

### Shared instances

These are the limitations of that `metric_relabel_configs` snippet; the first two (instance-level metrics cannot be split, only the owner declares the exporter) hold for [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)'s partition declarations as well, whose other limitations are listed there.

- **`metric_relabel_configs` can split only series that carry a tenant label.** Instance-level metrics (the liveness check, the connection count of the whole instance) stay with the namespace's tenant, and alerts reading them do not reach the schema tenants.
- **Only the namespace's tenant declares the exporter.** The series the exporter liveness check reads (for Oracle, `query_interval{query="oracle_liveness"}`) has no tablespace label and stays with the namespace's tenant. A schema tenant that declares `oracle` in `_expected_exporters` has no liveness series of its own, so `TenantExporterAbsent` keeps firing for it.
- **The user maintains the snippet.** The platform neither produces nor checks it; a regex that matches nothing leaves the series on its original `tenant` without an error. The author has to know how schemas map to the exporter's labels.
- **Nothing reads an `_instance_mapping.yaml` in the config directory.** threshold-exporter never read it, and the tools that produced and discovered it are removed. Leaving it causes no error and has no effect; it can be deleted.

### Database metrics

- **The series must carry `namespace`.** A series without it that the platform's job did not scrape belongs to no tenant: it never alerts, and nothing points that out.
- **An exporter outside its tenant's namespace needs the platform's scrape job.** For example exporters gathered in one namespace, or an exporter for RDS.
- **With several clusters the edges still write `tenant`.** Only the Prometheus that evaluates the alerts has the mapping, and what an edge sends to central is selected by `tenant`.
- **When the platform's job scrapes only one of several exporters in a namespace, the same metric from other jobs is not read.** Scrape all exporters of one kind in a namespace with one job.
- **`jvm_*` and `nginx_*` of ordinary applications in a tenant's namespace are judged too.** An application that sends metrics of those names is treated like the exporter.

### Infrastructure metrics

- **For rules tenants write themselves, the lint has to see the conf.d.** `da-tools lint` and `migrate` read the mapping only with `--config-dir`; without it they go by the name: `lint` refuses the rules on such metrics of a tenant whose namespace is not named like its id; `migrate` refuses only rules that name another namespace, and rewrites one that names none to read the namespace of the same name, which is the wrong one.
- **Rules tenants write themselves do not follow the declaration.** Such a rule has the namespace fixed in its selector. After the namespace is given to another tenant, the former tenant's loaded rules can still read it until they are changed and reloaded; `lint` sees the files, not what Prometheus has loaded. So deal with the former tenant's rules first, then change the declaration. Rule packs and `_custom_alerts` read the mapping at every evaluation and are not affected.
- **The declaration is not per cluster.** One namespace name that belongs to different tenants in two clusters cannot be declared.
- **Without a declaration, whoever can create a tenant can obtain the alerts of the namespace with that name.** To prevent it, declare that namespace for the tenant it really belongs to.
- **When two namespaces of one tenant have a pod, PVC or workload of the same name, the alert takes the worse of the two instead of separating them.** These alerts carry the tenant and the object's name, not `namespace`.
- **When the root `_defaults.yaml` fails to parse, the declarations go with it and every tenant falls back to the namespace of the same name** until the file is fixed; the parse failure itself raises an alert.
- **No alert reminds you of a missing declaration.** `NamespaceTenantScrapeMismatch` fires when a declaration contradicts the tenant the scrape configuration writes; a namespace without a declaration leaves nothing to compare. The watchdog alert `CustomRecipeDiskInert` of [ADR-105](105-custom-alert-engine.en.md) looks only for running pods in namespaces already mapped to a tenant, so it does not point out a missing entry; check this at onboarding.
- **Tiered evaluation adds a deployment contract.** Edges must pull `da_tenant_namespace` and `tenant_metadata_info` from central. An edge that pulls only the latter goes by the name and ignores the declarations, and central's `KubernetesTenantScopeStale` names that cluster; when one pulls neither, central's `KubernetesTenantScopeMissing` fires, but until its `for: 10m` elapses that cluster's Kubernetes alerts are silent. The set also empties once threshold-exporter has stopped reporting for more than 5 minutes; `ThresholdExporterAbsent` alerts during that time.
- **Query cost.** The tenant scope is decided by a join, so Prometheus must select the series of every namespace first and then match, instead of dropping them in the selector; rule evaluation reads more series on a large cluster. While the scrape-side `db-` filter stays, the difference is limited.

## Alternatives considered

### Where the `tenant` of a database metric is written

- **Always at scrape time**: the simplest rules. But every team that already runs Prometheus has to change its scrape configuration and replace its job, and the rules and dashboards that select the old `job` with it; an N:1 mapping is written twice, in the scrape configuration and in conf.d.
- **Convert every metric into another series that carries `tenant`**: rules only change a name. But each tenant's exporter series are stored twice, and a list of metrics has to be kept; one missing from it neither alerts nor reports an error.
- **Use `tenant` when the series has it, the mapping otherwise**: one condition less. But a `tenant` the exporter itself sends would be believed.
- **Believe only the platform's job, map everything else by `namespace`** (chosen): what is already scraped stays as it is, and the mapping is written once. The cost is one more join per read and longer rule files, which the generator maintains.

### Which layer splits a shared instance by tenant

- **Recording rules producing parallel series that carry `tenant`**: neither the exporter nor the scrape configuration changes. But the rule packs read `tenant` on the original series; the parallel series has another name, so alerts still land on the namespace's tenant. Wiring it in would mean every rule pack reading the parallel series, and the split part of the series would also be doubled.
- **Built into the exporter**: one component does it all, but the exporter's job is turning YAML configuration into metrics; mapping is data normalization and does not belong there. A mapping change would require restarting the exporter, affecting every tenant's metrics, and in an HA deployment two exporters would have to keep identical mappings.
- **In Alertmanager**: affects only the notification path, but it is too late: Alertmanager handles only alerts that have already fired and cannot split at the metric level; tools such as Grafana query Prometheus directly and never see the mapping.
- **An external proxy**: fully decoupled, but adds a component, latency and operational complexity.
- **One exporter per schema**: no mapping needed. But the platform's exporter configurations read instance-wide views, so every exporter sends the same numbers: duplicate alerts and multiplied connections.
- **Writing `tenant` at scrape time** (still the approach for metrics the partition declarations do not cover): the rule packs need no change and the series count does not double. But it carries the same trade-off as for infrastructure metrics: it holds only if every kind of installation (the Prometheus the platform ships, a self-managed one, the Prometheus Operator's ServiceMonitor) does it, a change needs a reload, a regex that matches nothing raises no error, and the platform cannot check the configuration in effect. The cost is under "Shared instances" in "Consequences and known limitations".
- **Joining the tenant at rule evaluation from partition ownership** (adopted, [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)): the declarations live in conf.d and are emitted by threshold-exporter with hot reload, with no change to the Prometheus configuration and independent of the installation, in line with the choice to derive infrastructure metrics' tenant in rules. Declarations use exact values, so one partition declared twice can be refused when the configuration is read. The cost is one join in each partition-level rule, generated by the rule-pack tooling.

### Where the tenant of an infrastructure metric is written

- **Write `namespace` into `tenant` at scrape time**: rules could read `tenant` directly. But it holds only if every kind of install does it, and the platform controls only the Prometheus configuration it ships. In a Prometheus Operator install the kubelet ServiceMonitor comes from the upstream chart (kube-prometheus-stack); Helm replaces a list wholesale when it is overridden, so a customer adding one relabel must copy the upstream default drops too, and those defaults change with the chart version, which the platform's docs cannot keep up with. On an install that skips it, rules reading these metrics select no series and never alert. kube-state-metrics' metrics are read by `namespace` anyway, and having both ways left no single answer to whether these metrics carry `tenant`.
- **Derive it from `namespace` in the rules** (chosen): independent of the install, and the same as how kube-state-metrics' metrics are read. The cost is a derivation in every rule that reads such metrics, owned by the rule packs' recording rules and the self-service alert compiler; a tenant's own rules are checked by the lint.

### Which namespaces count as tenants

- **Recognize them by a regular expression on the namespace name (for example `db-.+`)**: simple, and filtered in the selector. But the tenant list then exists twice, once in conf.d and once in the regex; when they disagree the tenants the pack judges differ from the tenants the platform knows, and writing a tenant naming convention into rules breaks the rule that rules must not hardcode tenants.
- **Intersect on central**: edges need no tenant list. But edges must send the series of every namespace to central, so federation traffic and central's series count grow with the number of namespaces in a cluster instead of the number of tenants.
- **Let each edge configure its own regex**: no federation needed. But each cluster holds its own tenant list, the same problem as the first option, only more copies.
- **Require the tenant id to equal the namespace name**: nothing to declare and the simplest rules. But namespaces usually exist before the platform does, renaming one means redeploying, and one tenant with two namespaces, as in read-write splitting, is impossible.
- **Read a label or annotation on the namespace**: built into Kubernetes, with no change to conf.d. But kube-state-metrics does not send namespace labels by default, and whoever can edit the namespace decides who receives its alerts, out of sight of the platform's configuration review.
- **Let tenants claim namespaces in their own files**: no platform involvement. But no data can verify a claim, so a mistake or malice takes someone else's alerts.
- **Join with the tenant set declared in conf.d** (chosen): one tenant list, consistent with the other rule packs. The cost is one more entry written by the platform when a namespace is not named like the tenant id, two series federated from central to the edges under tiered evaluation, and the query cost listed above.

## Related

- [ADR-401](./401-multi-cluster-deployment.en.md) — multi-cluster deployment: the cluster identity `da_cluster` when one tenant spans clusters
- [ADR-403](./403-operator-native-integration-path.en.md) — rule packs distributed by projected volume
- [ADR-105](105-custom-alert-engine.en.md) — self-service alerts and infrastructure metrics
- [Multi-cluster integration guide](../integration/federation-integration.en.md)
- [Prometheus Recording Rules](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/)
- [Prometheus `metric_relabel_configs`](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#metric_relabel_configs)
