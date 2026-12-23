---
title: "ADR-401: Multi-Cluster Deployment"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: en
---

# ADR-401: Multi-Cluster Deployment

> **Language / 語言：** **English (Current)** | [中文](401-multi-cluster-deployment.md)

**Decision in brief**: multi-cluster deployments use "central exporter + edge Prometheus": one threshold-exporter runs in the central cluster and manages every tenant's thresholds, and alert rules are evaluated centrally; the normalisation part of the Rule Packs can be split off and evaluated at the edges. The "one exporter per edge cluster" architecture is deferred. When one tenant runs in several clusters, each Prometheus names its cluster with the external label `da_cluster`, and rules and alerts are computed per (tenant, cluster).

## Status

**Accepted** (2026-04-07)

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

### Example of splitting a Rule Pack

The central Prometheus scrape configuration (scraping the local threshold-exporter, pulling series that carry `tenant` from each edge with `/federate`, or using `remote_write` instead) is in §4.1 and §4.2 of the [Federation Integration Guide](../integration/federation-integration.en.md); this ADR does not keep a second copy.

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

Per cluster are: the rule packs, Alertmanager's warning/critical dedup, the exporter-absence alerts (when the tenant declares per cluster, clause 6), the two Kubernetes "configured but no matching data" checks and tenant self-service alerts (`Custom_*`, except the `absence` recipe). Among the tools, `da-tools federation-check`, `byo-check` and `onboard` point out a Prometheus without `da_cluster` (clause 7); `diagnose`, `backtest` and `threshold-recommend` judge per cluster; `migrate` keeps the customer's groupings as written and only flags those without `da_cluster`. What is not per cluster is listed under "Known limitations of one tenant in several clusters".

#### Contract

1. **Where the cluster identity comes from.** Each Prometheus sets `da_cluster: <cluster id>` under `global.external_labels`, one line per Prometheus; scrape jobs write nothing. Prometheus attaches external labels to data as it leaves: alerts sent to Alertmanager, `/federate` and remote write all carry them. So wherever two clusters' series or alerts meet (a central Prometheus, Alertmanager) they are already told apart; a Prometheus that evaluates only its own cluster has no such label on its series, and the rules' groupings read as per tenant. A single-cluster deployment sets it too, to a fixed value.
2. **Cluster id.** Unique across the platform, one per cluster, stable over time; Prometheus replicas of the same cluster (an HA pair) use the same value. A deployment that already sets `external_labels.cluster` per the [Federation integration guide](../integration/federation-integration.en.md) uses the same value for `da_cluster`, next to it.
3. **Thresholds stay one per tenant.** Thresholds, maintenance state and tenant metadata come from threshold-exporter, one set per tenant, not per cluster. Federated from another cluster, these series also carry `da_cluster`; rules always collapse them with `by(tenant)` first and apply them to each of the tenant's clusters with `on(tenant) group_left` (`group_left` lets one series on the right match many on the left), so the result is the same either way. This assumes every cluster sends the same thresholds.
4. **How rules are written.** When the input is an aggregation of tenant-exporter series, a `by(...)` that contains any of `tenant`, `instance`, `pod`, `namespace`, `node` must also contain `da_cluster`. The same holds for a match (`on(...)`) whose two sides are both such series. `check_cluster_identity.py` (pre-commit) checks this on each rule's syntax tree; a rule that deliberately looks across clusters declares so directly above the rule with `# da_cluster: tenant-wide <finding kind> (<labels>) — <reason>`, as `TenantExporterReplicaDown` does.
5. **Alerts carry `da_cluster`.** Every alert sent to Alertmanager has this label: an alert that already carries it from the series it read has that value; one that does not gets the external label of the Prometheus that sends it, i.e. "the cluster of the Prometheus that evaluated this rule". Alertmanager's warning/critical dedup ([ADR-103](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md)) includes it, so same-named alerts in two clusters do not suppress each other. Dedup pairs two alerts only when both carry `da_cluster` or neither does, so the warning and the critical of one `metric_group` must have the same cluster scope: the results their rules compute both carry `da_cluster`, or neither does. When one is per cluster and the other is about the whole tenant, on a Prometheus whose series carry `da_cluster` the two do not pair, and the warning is still notified while the critical fires. `check_metric_group_pairs.py` (pre-commit) checks this for the warning and critical alerts of every `metric_group` in the rule packs, with the same judgement of cluster scope as `check_cluster_identity.py`; both without the label is allowed — evaluated by one Prometheus, they leave it with the same value (or none) and still pair. Notification grouping (`group_by`, which decides which alerts are combined into one notification) is unchanged by default: when the same alert fires in several clusters at once it is one notification holding each cluster's alert; whether the alerts are listed one by one with their `da_cluster` depends on the receiver's template (see known limitations). A deployment or tenant that wants one notification per cluster adds `da_cluster` to its own `group_by`. Tenant self-service alerts (`Custom_*`) are the exception: they go through a separate route whose grouping is fixed at `[tenant, alertname]`, and the tenant's `group_by` does not apply to them. An alert that reads only threshold-exporter series (for example "tenant has no thresholds configured") carries the second kind of value: it is about the whole tenant, and the cluster on the label only says which Prometheus computed it.
6. **"Expected but absent" is judged per cluster.** A tenant can declare in its configuration which clusters it expects to appear in; with a declaration, any declared cluster that does not report raises an alert. Without one, appearing in at least one cluster counts as present. The declaration goes in the tenant's top-level `_expected_exporters` (see [ADR-302](./302-multi-tenant-grouping-architecture.en.md)), which lists the kinds of exporter the tenant runs: an entry with only a kind (`mariadb`) declares no cluster; an entry written `kind@cluster` (`mariadb@edge-a`) declares "this cluster must have an exporter of this kind reporting", the cluster being the `da_cluster` value of that cluster's Prometheus. One kind is written one way only; writing it both ways is refused. A cluster id may use only letters, digits, `.`, `_` and `-` (starting and ending with a letter or digit, at most 63 characters, case-sensitive); a cluster whose `da_cluster` value contains other characters (for example `/` or `:`) cannot be declared per cluster today. The per-cluster absence alert (`TenantExporterAbsent`) carries the declared cluster as `da_cluster`. The platform has no list of clusters and does not check that a declared cluster exists: a misspelt cluster id results in an absence alert for that non-existent cluster.
7. **A Prometheus without `da_cluster` is caught at onboarding.** `da-tools federation-check edge` reads the configuration of the actual Prometheus, and its `edge_cluster_identity` check fails when `external_labels.da_cluster` has no value; `da-tools byo-check prometheus` also reads the loaded configuration, and its `cluster_identity` check fails with exit code 1 when there is no value (2 if the same run has a caller error); against a query layer that answers 404 (Thanos Querier, VictoriaMetrics) the check is skipped, and each Prometheus is checked with `federation-check edge` instead. `da-tools onboard --scrape-config`, analysing an existing `prometheus.yml`, prints a WARN on stderr when there is no value and writes the verdict to `cluster_identity` in `scrape-analysis.yaml` (`set`, `missing`, or `unknown` when the file has no `global` section). This repository's own Prometheus configuration is checked for the same thing by `check_scrape_reachability.py` (`CLUSTER-IDENTITY`). These checks all look at one place and need not work out what relabeling would produce.

These clauses are held by the following tests: `tests/rulepacks/rule-pack-cluster-masking_test.yaml` (with one cluster healthy and another broken, only the broken one alerts), `tests/rulepacks/test_cluster_metamorphic.py` (every rule-pack test replayed with a cluster label) and `tests/dx/fixtures/custom_alerts_promtool/per_cluster.yaml` (every self-service alert recipe over two clusters) hold clause 4; `tests/alertmanager-inhibit/inhibit_semantics_test.go` holds the dedup of clause 5, and `tests/lint/test_check_metric_group_pairs.py` holds the one cluster scope within a `metric_group`; `tests/rulepacks/rule-pack-liveness-per-cluster_test.yaml` and `components/threshold-exporter/app/pkg/config/expected_exporters_test.go` hold clause 6; `tests/ops/test_federation_check.py`, `tests/ops/test_byo_check.py`, `tests/ops/test_onboard_platform.py` and `tests/lint/test_check_scrape_reachability.py` hold clause 7.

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

What a per-cluster declaration looks like (clause 6). Tenant `db-a`'s configuration:

```yaml
tenants:
  db-a:
    _expected_exporters: [mariadb@edge-a, mariadb@edge-b, redis]
```

`edge-a`'s MariaDB exporter disappears, `edge-b`'s is still there, and the Redis exporter runs only in `edge-b`. The series on the central Prometheus:

```text
tenant_expected_exporter{tenant="db-a", pack="mariadb", expected_cluster="edge-a"}  1
tenant_expected_exporter{tenant="db-a", pack="mariadb", expected_cluster="edge-b"}  1
tenant_expected_exporter{tenant="db-a", pack="redis"}                               1
mysql_up{job="tenant-exporters", tenant="db-a", da_cluster="edge-b"}                1
redis_up{job="tenant-exporters", tenant="db-a", da_cluster="edge-b"}                1
```

Three minutes later there is one alert: `TenantExporterAbsent{tenant="db-a", pack="mariadb", da_cluster="edge-a"}`. Neither `edge-b`'s MariaDB nor Redis (declared by kind only) alerts. With the same series, if the tenant writes only `_expected_exporters: [mariadb, redis]`, nothing alerts: one exporter reporting in `edge-b` counts as present. These two cases are L1 and L2 of `tests/rulepacks/rule-pack-liveness-per-cluster_test.yaml` (the test names its clusters `east` and `west`).

## Consequences and known limitations

### Central exporter architecture

- There is one threshold deployment to manage: the exporter is made highly available with multiple replicas, and edge Prometheus servers don't depend on each other and need no coordination logic.
- Under edge evaluation, when an edge recording rule reads a series threshold-exporter serves, the edge must federate that series from the centre; the `da-tools rule-pack-split` report lists them in `validation.edge_central_inputs`. Examples are the Kubernetes rule pack's tenant set ("Tenant attribution of infrastructure metrics" in [ADR-402](./402-tenant-mapping-topologies.en.md)) and the thresholds of tenant self-service alerts; [Federation Integration Guide](../integration/federation-integration.en.md) §8.4 lists what each rule pack needs.
- If demand for "one exporter per edge cluster" turns out high, part of the design has to be reworked.

### Known limitations of one tenant in several clusters

- **Upgrade order does not matter.** Rules work on series without `da_cluster`, with the same results as without clusters; data starts carrying the label once the external label is set on the Prometheus it leaves.
- **Alerts gain a label at the Alertmanager end.** Once the external label is set, Alertmanager treats the alert with the new label as a different alert: the new one appears and notifies once right away, the old one disappears only when it expires, and the two coexist in between.
- **Existing silences still work.** A silence matches on the labels it lists; an extra label on the alert does not affect it.
- **The cluster is not visible locally in an edge cluster.** In an edge Prometheus's queries, the `ALERTS` series and `$labels.da_cluster` in alert annotations, it is empty; the value appears only once the data reaches Alertmanager or the centre.
- **Not applicable when one Prometheus directly scrapes several clusters.** An external label has only one value. Such a deployment writes `da_cluster` on each cluster's scrape jobs itself (a value already on a series takes precedence over the external label); the lint does not check that form.
- **Thresholds must be the same in every cluster.** When each cluster has its own threshold-exporter federated to the centre, the centre collapses them with `by(tenant)`, taking the larger value; if they differ, the centre uses a set that is not any single cluster's own.
- **Sums are per cluster.** A rule that sums "all instances of the tenant" (for example lock waits or deadlock counts) sums each cluster separately and compares each with the threshold.
- **Tenant self-service alerts (`Custom_*`) are judged per cluster.** Except `absence`, every recipe computes and compares per (tenant, cluster): one that takes the maximum (`threshold`) uses that cluster's own value; one that sums (`rate`) adds only that cluster's series; one that computes a ratio (`ratio`, the ratio mode of `forecast`, `slo_burn_rate`) takes numerator and denominator from that cluster only; quantiles (`p99_latency`) and trend prediction (`forecast`) are also computed per cluster. The long window, short window and bad-event floor of `slo_burn_rate` must hold in the same cluster; one cluster's long window does not combine with another cluster's short window into an alert. The "equals a code" form (`op: "=="`) fires once per matching cluster. The alert carries `da_cluster` with that cluster's own value; thresholds and maintenance state stay one per tenant (clause 3). So on a Prometheus that collects several clusters' data, an alert that crosses the threshold only when two clusters are added does not fire (40/s in each cluster against 50/s: no alert), and a ratio diluted by another cluster's traffic still fires (`east` has no errors and a hundred times `west`'s traffic, `west`'s error ratio is 10% against 5%: combined about 0.1%, per cluster `west` alerts with value 10%). On a single Prometheus whose series carry no `da_cluster`, results are the same as without clusters. These cases are held by `tests/dx/fixtures/custom_alerts_promtool/per_cluster.yaml`.
- **The `absence` recipe keeps "present in any cluster counts".** A recipe has nowhere to declare which clusters the metric should appear in, and per clause 6, without a declaration appearing in at least one cluster counts as present. So it alerts only when none of the tenant's clusters has the metric; a cluster missing it while another still has it does not alert. With edge evaluation, an edge records only whether its own cluster has a sample, and central decides. The alert is about the whole tenant and carries no cluster as computed (the cluster added on sending is that of the Prometheus that evaluated it, as in the second half of clause 5). The compiled rule file writes `# da_cluster: tenant-wide by-drops-cluster (tenant) — …` directly above this rule, saying it deliberately judges across clusters.
- **A custom alert cannot target one cluster.** A recipe's `selectors` and `selectors_re` do not accept `da_cluster`; that custom-alert entry is refused at load, and the tenant's other custom alerts still load. The reason is that series carry this label only where clusters' data meet: the same configuration would look at only the named cluster on a central Prometheus, but match no series at all in a deployment where each cluster evaluates its own rules, so the alert would never fire and nothing would say so.
- **Per-cluster presence must be evaluated where series carry `da_cluster`.** That is the central Prometheus that collects every cluster's data; in a layered rule deployment the alert rules live there anyway. In a deployment where each cluster evaluates alert rules itself with a shared tenant configuration, local series carry no `da_cluster`, and `kind@cluster` there reads as the kind alone: if an exporter of that kind is present locally, every declared cluster counts as present; if not, one alert fires per declared cluster of that kind, naming clusters the local Prometheus cannot see. Such deployments should write kinds only, with each cluster having its own tenant configuration. Worse, if an edge Prometheus writes `da_cluster` on its scrape jobs itself and evaluates with a shared tenant configuration, local series carry only the local cluster, and every other declared cluster alerts permanently even when all are healthy.
- **A presence series without `da_cluster` counts as present for every declared cluster.** The other side of the previous item: if the central Prometheus also scrapes tenant exporters directly, those local series silence every declared cluster. For per-cluster judgment, write `da_cluster` on that scrape job.
- **The two Kubernetes "configured but no matching data" checks are judged per cluster and need no declaration.** "A custom-recipe disk alert is configured but there is no matching data" (`CustomRecipeDiskInert`) is per (tenant, cluster): if the tenant has running pods in a cluster and that cluster has none of its disk data, the alert fires for that cluster, and data in another cluster does not count; a cluster where the tenant has no running pods does not alert. "A version-specific threshold is configured but there is no version data" (`VersionAwareThresholdInert`) is per cluster: it fires once for each cluster where a tenant with such a threshold has pods but there is no pod-label data at all. It looks only at container CPU version thresholds; a tenant that set only memory version thresholds is outside this alert's scope (its thresholds equally have no effect without pod labels, but this alert does not point that out). A cluster that runs only other tenants does not alert; there are no version thresholds to apply there. Both alerts carry `da_cluster`, and their annotations name the cluster. On a single Prometheus where no series carries `da_cluster`, `VersionAwareThresholdInert` does not fire while every tenant with a version threshold has no pods, even if other tenants have pods and there is no pod-label data; it fires once that tenant's first pod appears. The cases with `da_cluster` are held by `tests/rulepacks/rule-pack-kubernetes-sentinels-per-cluster_test.yaml`; the single-Prometheus case by cases F and F2 of `tests/rulepacks/rule-pack-kubernetes-sentinel_test.yaml`.
- **These two checks assume both kinds of data from one cluster carry the same `da_cluster`.** The two kinds are "has running pods" and the data compared against it (disk data, pod-label data); they come through the same Prometheus, so either both carry it or neither does. When the assumption breaks, the result can be a false alert or a missed one. False alert: one kind carries `da_cluster` and the other does not, or one cluster arrives both through a labelled federation path and an unlabelled local scrape with the compared data on only one path; the alert then fires for a cluster that is actually fine (it would not without clusters). Missed alert: compared data arriving under the identity of "another cluster" can cancel the alert. For example, cluster A's pod data carries no label and really has no pod-label data, while cluster B's pod-label data also carries no label; B's data is then taken as A's. The lenient rule "data without `da_cluster` counts for every cluster" (which the exporter-absence alert has) is deliberately not used here: with it, data from the cluster the central Prometheus scrapes itself would mask another cluster that really lacks data. When the central Prometheus's own cluster (unlabelled) coexists with federated clusters (labelled), each side is judged separately and correctly.
- **What is not per cluster.** The aggregate alert "exporters of many tenants absent at once" (`MassExporterOutage`) counts per (tenant, kind); one kind counts as one however many clusters it is declared for, the alert the rule computes carries no `da_cluster` (at Alertmanager it carries only the cluster of the Prometheus that evaluated it), and it does not say which cluster has the mass absence. The `absence` recipe of tenant self-service alerts is not per cluster (see above). The alert "the tenant still has a healthy scrape target but one of them is down" (`TenantExporterReplicaDown`) deliberately keeps matching across clusters: when one cluster of a kind-only tenant is entirely down, as long as that cluster's scrape targets are still discovered and read `up=0`, this is the only signal. If the targets themselves are gone (for example the Service was removed), this alert does not fire either, and for a kind-only tenant the exporter-absence alert (`TenantExporterAbsent`) also stays silent because another cluster answers: that case has no signal at all unless the tenant declares per cluster. The alert "the tenant has no writable primary" (`MariaDBNoPrimary`) fires per cluster, but its question "does this tenant have a writable node in another cluster" deliberately looks across clusters: when one replication set is stretched over two clusters (the primary in one, replicas in the other), the replica-only cluster need not alert. The cost: with an independent replication set in each of two clusters, a cluster that lost its primary while one of its replicas' IO threads is still connected to its source stays quiet because of the other cluster's primary. The three partition-owner alerts (`PartitionOwnerUnmatched`, `PartitionOwnerDatabaseUnseen`, `PartitionOwnerDatabaseAmbiguous`) deliberately judge the whole tenant; see [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md) for why. `da-tools migrate` keeps the customer's groupings as written and adds no `da_cluster`; a `by(...)` / `on(...)` that names `tenant`, `instance`, `pod`, `namespace` or `node` without `da_cluster` is only flagged in the report, for a person to decide whether to add it, and the migrated rules are loaded on the edge (or a single Prometheus).
- **Maintenance mode covers the whole tenant.** One cluster cannot be put into maintenance alone.
- **Clusters cannot have different thresholds.** A tenant uses one set of thresholds in all its clusters.
- **Notifications are not split per cluster by default.** The platform ships no notification templates; what you see is Alertmanager's built-in template output. When two clusters fire at once, the email body, PagerDuty details and webhook payload list each alert with its `da_cluster`; the one-line title is `[FIRING:2] <alert name> <tenant> (<other common labels>)`, without the cluster (when only one cluster fires the title does show the cluster, because it is then a label common to the whole group). The built-in Slack template has only a title and no body, so when two clusters fire at once you cannot tell which two; use a custom template that lists the alerts one by one. In PagerDuty one group is one incident, resolved only after every cluster recovers. Why the default is unchanged: whether a tenant's route carries `group_by` depends on whether the deployment's `_routing_defaults`, the routing profile and the tenant's own `_routing` end up with a value (the `_defaults.yaml` that `da-tools init` generates has one); only tenants left without a value (no layer gave one, or the tenant overrode it with `null` or an empty list) fall back to the root route's grouping, so changing the platform default would affect only those tenants, not all; the other reason is the first cost below.
- **Adding `da_cluster` to `group_by` has two costs.** First, alerts about the whole tenant (second half of clause 5) carry the cluster of the Prometheus that evaluated them, so when several Prometheus servers evaluate the same rules there is one notification per Prometheus. Second, changing a route's `group_by` on a running Alertmanager re-notifies every group currently firing on that route (the group key changes), and a receiver keyed by group (PagerDuty) opens new incidents; Alertmanager does not resolve the old incidents (recovery notifications go to the new key), so they must be closed by hand. For configuration, see the [BYO Alertmanager integration guide](../integration/byo-alertmanager-integration.en.md).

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
- **Add `da_cluster` only where labels such as `instance` already exist, keeping tenant-level aggregations one across clusters.** Far fewer places to change. But in a layered rule deployment (this ADR's edge evaluation, §8 of the [Federation integration guide](../integration/federation-integration.en.md)), tenant-level recording rules are computed at each edge: two edges each send a same-named series to the centre, giving a result different from "everything evaluated centrally". Per cluster is the coarsest granularity that gives the same result under both deployment styles. Ratio rules also cannot combine the edges' ratios back into the whole tenant's ratio.
- **No support, and block tenants that span clusters.** Blocking would need a cluster identity first; and DR pairs and multi-site deployments are exactly the typical N:1 scenarios.

## Implementation

- `da-tools federation-check` verifies the edge cluster, the central cluster, or end to end (`edge` / `central` / `e2e`).
- `da-tools rule-pack-split` splits Rule Packs into an edge part and a central part, and can output the PrometheusRule CRDs (Kubernetes custom resources) used by the Prometheus Operator (`--operator`).
- `da-tools operator-generate --kustomize` generates a `kustomization.yaml` listing all CRD files; `da-tools drift-detect --mode operator` compares the PrometheusRule CRDs on a cluster with local files.
- The cluster identity checks: `scripts/tools/lint/check_cluster_identity.py` and `scripts/tools/lint/check_metric_group_pairs.py` (pre-commit), plus the onboarding checks of clause 7.

## Related

- [ADR-103](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) — severity dedup inhibit rules, matched per cluster
- [ADR-402](./402-tenant-mapping-topologies.en.md) — tenant-to-namespace mapping (1:1, N:1); tenant attribution of infrastructure metrics
- [ADR-403](./403-operator-native-integration-path.en.md) — how Rule Packs are mounted into Prometheus (ConfigMap or Operator)
- [ADR-302](./302-multi-tenant-grouping-architecture.en.md) — `_expected_exporters`
- [Federation Integration Guide](../integration/federation-integration.en.md) — detailed integration steps
- [BYO Alertmanager integration guide](../integration/byo-alertmanager-integration.en.md)
- [Scenario: Multi-Cluster Federation](../scenarios/multi-cluster-federation.en.md) — a multi-cluster deployment walkthrough
