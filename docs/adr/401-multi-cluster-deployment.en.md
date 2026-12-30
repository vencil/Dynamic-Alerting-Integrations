---
title: "ADR-401: Multi-Cluster Deployment"
tags: [adr, architecture]
audience: [platform-engineers]
lang: en
---

# ADR-401: Multi-Cluster Deployment

> **Language / 語言：** **English (Current)** | [中文](401-multi-cluster-deployment.md)

## Status

**Accepted** (2026-04-07)

## Decision in brief

Multi-cluster deployments use "central exporter + edge Prometheus": one threshold-exporter runs in the central cluster and manages every tenant's thresholds, and alert rules are evaluated centrally; the normalisation part of the Rule Packs can be split off and evaluated at the edges. The "one exporter per edge cluster" architecture is deferred. When one tenant runs in several clusters, each Prometheus names its cluster with the external label `da_cluster`, and rules and alerts are computed per (tenant, cluster).

## Terms

- **Federation**: bringing data from several Prometheus servers together in one place. Here it means the platform's own cross-cluster deployment: edge clusters collect metrics, and the central cluster manages thresholds and alerting for all of them.
- **Central cluster / edge cluster**: the central cluster handles unified monitoring and alerting; edge clusters are the Kubernetes clusters that each run their own workloads and databases.
- **Rule Pack**: a set of Prometheus rule files (recording rules and alert rules) shipped with the platform, one file per database or purpose, such as `rule-pack-mariadb.yaml`.
- **Edge normalisation**: the recording rules in a Rule Pack that first turn each database exporter's raw metrics into a uniform shape (for example `tenant:mysql_connection_usage:percent`). Evaluating them in the edge cluster is called edge normalisation.
- **External label**: a label under `global.external_labels` in the Prometheus configuration. Prometheus attaches it to data as it leaves: alerts sent to Alertmanager, `/federate` and remote write all carry it; Prometheus's own local series do not.

## Background

### Deployment architecture

Enterprises usually spread workloads across several Kubernetes clusters and need unified alert management. There are two main architectures for a multi-cluster deployment:

**Central Exporter + Edge Prometheus**

- A single threshold-exporter is deployed in the central cluster and manages thresholds for every edge tenant.
- Data flow: edge Prometheus servers send metrics to the centre via federation scrape or `remote_write`; central Prometheus scrapes the exporter's thresholds and evaluates the alerts centrally.

**Edge Exporter + Central Aggregation**

- Each edge cluster deploys its own threshold-exporter.
- Complexity: N exporter instances, N configurations, plus central coordination logic.

| Criterion | Central Exporter | Edge Exporter |
|:-----|:-----:|:-----:|
| Exporter deployments | 1 | N |
| Configuration complexity | Low | High |
| Use cases covered (estimate at decision time) | ~80% | ~20% |
| Implementation time | Short | Long |

### One tenant across several clusters

One tenant can run in several clusters, for example a multi-site deployment, or a DR pair with one stack at a primary and one at a standby site; this is the typical case of the N:1 topology of [ADR-402](./402-tenant-mapping-topologies.en.md). Two kinds of rule expression go wrong then:

- **Masking.** A liveness check written as "instances expected to exist, minus instances that report success" matches the two sides with `on(tenant, instance)`. When each of two clusters has an instance at the same address (overlapping internal address ranges across clusters are common), the healthy one cancels the failed one and the failed cluster does not alert.
- **Silent merging.** `sum by(tenant)` adds the two clusters together, and `max by(tenant)` keeps only the larger one. The on-call engineer cannot tell which cluster it is, and the value no longer corresponds to any single database.

## Decision

### Central exporter and edge Prometheus

**Adopt the "central exporter + edge Prometheus" architecture.** threshold-exporter is deployed only in the central cluster; alert rules are evaluated centrally. The estimate at decision time was that about four in five enterprises run centrally managed monitoring (one alerting policy, a single exporter handling several clusters), so this architecture covers most cases in less time.

The Rule Packs can be evaluated whole at the centre, or split in two: edge Prometheus servers evaluate the normalising recording rules, and the centre evaluates the threshold-comparison rules and the alerts. `da-tools rule-pack-split` splits by the suffix of the group name:

- a group ending in `-normalization` goes to the edge whole;
- a group ending in `-threshold-normalization` or `-alerts` goes to the centre whole;
- a group following none of these suffixes is split rule by rule: recording rules to the edge, alert rules to the centre.

Either way, the Rule Packs' alerts are evaluated centrally.

The Kubernetes pack is the exception and is split under both: its recording rules read kube-state-metrics' `kube_*` series, which are too many to send to the centre. Evaluated whole at the centre, its CPU, memory and similar alerts never fire.

### Example of splitting a Rule Pack

The central Prometheus scrape configuration (scraping the local threshold-exporter, pulling series that carry `tenant` from each edge with `/federate`, or using `remote_write` instead) is in the [multi-cluster integration guide](../integration/federation-integration.en.md#step-3-send-the-data-to-central); this ADR does not keep a second copy.

Splitting a Rule Pack into an edge and a central part. The input directory `my-packs/` holds only `rule-pack-mariadb.yaml`, which has four groups:

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
groups:
# ...
  - name: mariadb-normalization
# ...
  - name: mariadb-threshold-normalization
# ...
  - name: mariadb-alerts
# ...
  - name: mariadb-unset-thresholds
    rules:
      - alert: MariaDBThresholdNotConfigured
```

```bash
da-tools rule-pack-split --rule-packs-dir my-packs/ --output-dir split-output/
```

`split-output/edge-rules/rule-pack-mariadb.yaml` holds only `mariadb-normalization` and is deployed to the edge; `split-output/central-rules/rule-pack-mariadb.yaml` holds the other three groups and is deployed to the centre (`mariadb-unset-thresholds` follows no suffix and holds only alert rules, so the whole group is central). `split-output/validation-report.json` records each file's split and checks. `tests/ops/test_rule_pack_split_real_packs.py` checks over every Rule Pack in the repository that each rule lands on exactly one side.

### One tenant in several clusters: cluster identity and alert granularity

**One tenant may appear in several clusters. Each Prometheus says which cluster it is in with one external label, `da_cluster`; every rule whose input is tenant-exporter series aggregates and matches per (tenant, da_cluster), and alerts fire once per cluster.**

Per cluster are: the rule packs, Alertmanager's warning/critical dedup, the exporter-absence alerts (when the tenant declares per cluster, clause 6), the two Kubernetes "configured but no matching data" checks and tenant self-service alerts (`Custom_*`, except the `absence` recipe). The per-cluster meaning of each alert, recipe and tool is in the [specification of one tenant in several clusters](../design/multi-cluster-tenants.en.md).

#### Contract

1. **Where the cluster identity comes from.** Each Prometheus sets `da_cluster: <cluster id>` under `global.external_labels`, one line per Prometheus; scrape jobs write nothing. A single-cluster deployment sets it too, to a fixed value. Prometheus attaches this label only as data leaves it, so wherever two clusters' data meet they are told apart, and on a Prometheus that evaluates only its own cluster the rules read as per tenant ([details](../design/multi-cluster-tenants.en.md#1-where-the-cluster-identity-comes-from)).
2. **Cluster id.** Unique across the platform, one per cluster, stable over time; Prometheus replicas of the same cluster (an HA pair) use the same value. A deployment that already sets `external_labels.cluster` per the [multi-cluster integration guide](../integration/federation-integration.en.md) uses the same value for `da_cluster`, next to it.
3. **Thresholds stay one per tenant.** Thresholds, maintenance state and tenant metadata come from threshold-exporter, one set per tenant, not per cluster; rules always collapse them with `by(tenant)` first and apply them to each of the tenant's clusters. This assumes every cluster sends the same thresholds ([when they differ](../design/multi-cluster-tenants.en.md#3-collapsing-the-thresholds-to-one-set)).
4. **How rules are written.** When the input is an aggregation of tenant-exporter series, a `by(...)` that contains any of `tenant`, `instance`, `pod`, `namespace`, `node` must also contain `da_cluster`; the same holds for a match (`on(...)`) whose two sides are both such series. Pre-commit checks this, and a rule that deliberately looks across clusters declares its reason directly above the rule ([how](../design/multi-cluster-tenants.en.md#4-how-rules-are-written)).
5. **Alerts carry `da_cluster`.** Every alert sent to Alertmanager has this label: an alert whose rule computes it already with the label has the cluster of the series it read; one without gets, on sending, the cluster of the Prometheus that evaluated it. Alertmanager's warning/critical dedup ([ADR-103](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md)) includes it, so same-named alerts in two clusters do not suppress each other, and the warning and the critical of one `metric_group` must therefore have the same cluster scope; notification grouping (`group_by`) is unchanged by default ([details](../design/multi-cluster-tenants.en.md#5-the-cluster-on-alerts-dedup-and-notifications)).
6. **"Expected but absent" is judged per cluster.** An entry written `kind@cluster` (`mariadb@edge-a`) in the tenant's `_expected_exporters` (see [ADR-302](./302-multi-tenant-grouping-architecture.en.md)) declares that this cluster must have an exporter of this kind reporting, and an alert fires for that cluster when it does not; with only a kind (`mariadb`), appearing in at least one cluster counts as present. Which clusters exist is declared by the platform under `clusters:` in the conf.d root `_defaults.yaml`, never inferred from the data received; once they are listed, da-guard refuses a cluster id that is not on the list, tenant-api refuses one that a write adds (one already in the file, or from a profile or a platform file, only gets a notice), so the platform must list a new cluster before a tenant can declare it, and central alerts on a listed cluster from which no tenant exporter data arrives, until it is back or taken off the list ([how to list them, and what to watch for](../integration/federation-integration.en.md#get-an-alert-when-an-edge-goes-silent)). `clusters:` is optional: without it, a misspelt cluster id results in an absence alert for that non-existent cluster ([syntax and example](../design/multi-cluster-tenants.en.md#6-presence-per-cluster)).
7. **A Prometheus without `da_cluster` is caught at onboarding.** `da-tools federation-check edge` and `byo-check prometheus` read the configuration of the actual Prometheus and fail when there is no value; `da-tools onboard --scrape-config` prints a WARN when analysing an existing `prometheus.yml`. Against a query layer (Thanos Querier, VictoriaMetrics) `byo-check` skips this check; run `federation-check edge` on each Prometheus instead. These checks all look at one place and need not work out what relabeling would produce ([each check](../design/multi-cluster-tenants.en.md#7-onboarding-checks)).

The tests that hold these clauses are listed under ["Tests" in the specification](../design/multi-cluster-tenants.en.md#tests).

#### Cluster identity examples

This repository's Prometheus configuration (each Prometheus fills in its own value):

```yaml {.quote src="k8s/03-monitoring/configmap-prometheus.yaml"}
global:
# ...
  external_labels:
    da_cluster: lab
```

Tenant `db-a` has one database in each of `edge-a` and `edge-b`, both at address `10.0.0.5:50000`, and the one in `edge-a` fails. The series the central Prometheus receives from the two clusters:

```text
db_expected{tenant="db-a", da_cluster="edge-a", instance="10.0.0.5:50000"}  1
db_expected{tenant="db-a", da_cluster="edge-b", instance="10.0.0.5:50000"}  1
db_up{tenant="db-a", da_cluster="edge-a", instance="10.0.0.5:50000"}        0
db_up{tenant="db-a", da_cluster="edge-b", instance="10.0.0.5:50000"}        1
```

Matching without the cluster identity: no result, no alert (`edge-b`'s success masks `edge-a`).

```promql
max by(tenant, instance) (db_expected)
  unless on(tenant, instance)
max by(tenant, instance) (db_up == 1)
```

Matching with the cluster identity: one result, `{tenant="db-a", da_cluster="edge-a", instance="10.0.0.5:50000"}`.

```promql
max by(tenant, da_cluster, instance) (db_expected)
  unless on(tenant, da_cluster, instance)
max by(tenant, da_cluster, instance) (db_up == 1)
```

`db_expected` and `db_up` are names chosen for illustration, not platform metrics. A real case of the same shape in the rule packs (`DB2DatabaseDown`, with the same instance address in two clusters) is in `tests/rulepacks/rule-pack-cluster-masking_test.yaml`.

The configuration, series and alert of declaring exporters per cluster (clause 6) are under ["Declaration example" in the specification](../design/multi-cluster-tenants.en.md#declaration-example).

## Consequences and known limitations

### Central exporter architecture

- There is one threshold deployment to manage: the exporter is made highly available with multiple replicas, and edge Prometheus servers don't depend on each other and need no coordination logic.
- Under edge evaluation, when an edge recording rule reads a series threshold-exporter serves, the edge must federate that series from the centre; the `da-tools rule-pack-split` report lists them in `validation.edge_central_inputs`. Examples are the Kubernetes rule pack's tenant set ("Tenant attribution of infrastructure metrics" in [ADR-402](./402-tenant-mapping-topologies.en.md)) and the thresholds of tenant self-service alerts; the [multi-cluster integration guide](../integration/federation-integration.en.md#series-the-edges-pull-from-central) lists what each rule pack needs.
- If demand for "one exporter per edge cluster" turns out high, part of the design has to be reworked.

### Known limitations of one tenant in several clusters

- **Not applicable when one Prometheus directly scrapes several clusters.** An external label has only one value. Such a deployment writes `da_cluster` on each cluster's scrape jobs itself (a value already on a series takes precedence over the external label); the lint does not check that form.
- **Maintenance mode covers the whole tenant.** One cluster cannot be put into maintenance alone.
- **Clusters cannot have different thresholds.** A tenant uses one set of thresholds in all its clusters.
- **An alert that crosses the threshold only when two clusters are added does not fire.** The rule packs' sums and tenant self-service alerts are computed in each cluster separately and each compared with the threshold ([meaning per recipe](../design/multi-cluster-tenants.en.md#tenant-self-service-alerts)).
- **The `absence` recipe keeps "present in any cluster counts".** It alerts only when none of the tenant's clusters has the metric; a cluster missing it while another still has it does not alert. The reason is that a recipe has nowhere to declare which clusters the metric should appear in.
- **A custom alert cannot target one cluster.** A recipe's selectors do not accept `da_cluster`; that custom-alert entry is refused at load.
- **A kind-only tenant may get no signal at all.** When a cluster's scrape targets are gone (for example the Service was removed) while another cluster still answers, neither `TenantExporterReplicaDown` nor `TenantExporterAbsent` fires; only declaring per cluster gives a signal.
- **Per-cluster presence must be evaluated where series carry `da_cluster`.** That is the central Prometheus that collects every cluster's data. Deployments where each cluster evaluates alert rules itself with a shared tenant configuration should write kinds only; otherwise, when no exporter of that kind is present locally, one alert fires per declared cluster. Exporter series the central Prometheus scrapes itself without `da_cluster` silence the alert for every declared cluster of that kind, so set `da_cluster` on that scrape job ([results per deployment](../design/multi-cluster-tenants.en.md#where-it-is-evaluated)).
- **The missing-cluster alert covers only clusters with tenant exporters.** A cluster without any, listed under `clusters:`, alerts forever; a deployment where each cluster evaluates alert rules itself alerts on every other listed cluster, and on itself too when its own scrape does not write `da_cluster`, so do not write the list there.
- **The two Kubernetes "configured but no matching data" checks can give a false alert or miss one.** They assume both kinds of data from one cluster carry the same `da_cluster`; when that breaks, they alert falsely or stay silent ([the cases](../design/multi-cluster-tenants.en.md#false-and-missed-alerts)). Separately, `VersionAwareThresholdInert` looks only at container-CPU version thresholds, so a tenant with only memory ones is never reported.
- **Notifications are not split per cluster by default.** The same alert firing in several clusters at once is one notification, and the built-in Slack template does not show which clusters. For one notification per cluster, add `da_cluster` to `group_by`; tenant self-service alerts (`Custom_*`) have a fixed grouping and are not affected. How, and the costs, are in [Notification routing](../integration/notification-routing.en.md#a-tenant-in-several-clusters), and why the default is unchanged is in [§5 of the specification](../design/multi-cluster-tenants.en.md#5-the-cluster-on-alerts-dedup-and-notifications).
- **Migrated customer rules are not computed per cluster automatically.** `da-tools migrate` keeps the customer's grouping and does not add `da_cluster`; it only flags such rules in the report.
- **A few alerts deliberately look across clusters.** `MassExporterOutage` does not say which cluster; with an independent replication set in each of two clusters, the other cluster's primary can keep `MariaDBNoPrimary` quiet. The full list and the reasons are under ["Alerts that deliberately look across clusters" in the specification](../design/multi-cluster-tenants.en.md#alerts-that-deliberately-look-across-clusters).

What changes for alerts, silences and local queries at the edge once the external label is set is in [§1 of the specification](../design/multi-cluster-tenants.en.md#1-where-the-cluster-identity-comes-from); rules work on series without `da_cluster`, and upgrade order does not matter.

## Alternatives considered

### Deployment architecture

| Approach | Verdict | Reason |
|------|------|------|
| Edge exporter + central aggregation | Deferred | Every edge needs its own configuration, and the centre has to track N instances; upgrading N exporters requires coordination; aggregating edge data centrally can produce duplicated or missing data. The estimate at decision time was 6–8 extra weeks of development (instance management framework, aggregation logic, multi-layer configuration validation) |
| Implement both architectures at once | Rejected | Delays the schedule, too much complexity up front, hard to test |
| Implement only the edge architecture | Rejected | Goes against shipping the smallest usable version first, and holds up customer timelines |

### Cluster identity for several clusters

- **Reuse the name `cluster`.** The RabbitMQ and Elasticsearch exporters emit `cluster` themselves (the service's own cluster name), and Prometheus has two behaviors for a clashing label, both wrong here. By default it keeps the value from the scrape configuration and renames the exporter's to `exported_cluster`, so rules reading the exporter's `cluster` read the platform's cluster id instead. With `honor_labels: true` (as on the federation job by which the centre pulls from the edges) it keeps the exporter's value, and the cluster identity is replaced by the service's own cluster name. Hence a platform-specific name.
- **Write `da_cluster` with relabeling on every scrape job.** The advantage is that the series already carry the value when rules are evaluated. But it has to be written in four places (tenant exporters, container metrics, volume metrics, pod-state metrics), one of them restricted to a single Service; when only some are written, container alerts that match two sources fail to match and go silent. Catching such a configuration before deployment would require the checker to work out relabeling results statically, re-implementing Prometheus's behavior, which never ends. And the only place rules actually need the cluster identity is where two clusters' data meet, where the data already carries the external label.
- **Add `da_cluster` only where labels such as `instance` already exist, keeping tenant-level aggregations one across clusters.** Far fewer places to change. But in a layered rule deployment (this ADR's edge evaluation, [multi-cluster integration guide](../integration/federation-integration.en.md#edge-evaluation)), tenant-level recording rules are computed at each edge: two edges each send a same-named series to the centre, giving a result different from "everything evaluated centrally". Per cluster is the coarsest granularity that gives the same result under both deployment styles. Ratio rules also cannot combine the edges' ratios back into the whole tenant's ratio.
- **No support, and block tenants that span clusters.** Blocking would need a cluster identity first; and DR pairs and multi-site deployments are exactly the typical N:1 scenarios.

## Implementation

- `da-tools federation-check` verifies the edge cluster, the central cluster, or end to end (`edge` / `central` / `e2e`).
- `da-tools rule-pack-split` splits Rule Packs into an edge part and a central part, and can output the PrometheusRule CRDs (Kubernetes custom resources) used by the Prometheus Operator (`--operator`).
- `da-tools operator-generate --kustomize` generates a `kustomization.yaml` listing all CRD files; `da-tools drift-detect --mode operator` compares the PrometheusRule CRDs on a cluster with local files.
- For one tenant in several clusters, see ["Implementation" in the specification](../design/multi-cluster-tenants.en.md#implementation).

## Related

- [Specification of one tenant in several clusters](../design/multi-cluster-tenants.en.md) — per-cluster meaning of rules and alerts, presence, onboarding checks, tests and where the code is
- [ADR-103](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) — severity dedup inhibit rules, matched per cluster
- [ADR-402](./402-tenant-mapping-topologies.en.md) — tenant-to-namespace mapping (1:1, N:1); tenant attribution of infrastructure metrics
- [ADR-403](./403-operator-native-integration-path.en.md) — how Rule Packs are mounted into Prometheus (ConfigMap or Operator)
- [ADR-302](./302-multi-tenant-grouping-architecture.en.md) — `_expected_exporters`
- [Multi-cluster integration guide](../integration/federation-integration.en.md) — detailed integration steps
- [Connect your own Alertmanager](../integration/byo-alertmanager-integration.en.md)
