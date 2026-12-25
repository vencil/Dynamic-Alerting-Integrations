---
title: "Multi-Cluster Tenant Specification"
tags: [architecture, federation, multi-cluster, alerting, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Multi-Cluster Tenant Specification

> **Language / 語言：** [中文](./multi-cluster-tenants.md) | **English (Current)**

> ← [Back to the main document](../architecture-and-design.en.md)

The details of the rules, alerts and checking tools when one tenant runs in several clusters: how the cluster identity is written, how rules are written, presence, the per-cluster meaning of each recipe and alert, and the known false and missed alerts. **What was decided and why** is in [ADR-401](../adr/401-multi-cluster-deployment.en.md).

Section numbers match the items of ADR-401's Contract: where a code comment says "ADR-401 §Contract item 6", the decision is item 6 of the ADR and the details are §6 here. Item 2 (the cluster id) and the decision on the central exporter and edge Prometheus are in the ADR only.

## 1. Where the cluster identity comes from

How to set it (prometheus-operator included) is under "Cluster identity" in the [BYO Prometheus integration guide](../integration/byo-prometheus-integration.en.md#step-1-inject-the-tenant-label).

Prometheus attaches external labels to data as it leaves: alerts sent to Alertmanager, `/federate` and remote write all carry them. So wherever two clusters' series or alerts meet (a central Prometheus, Alertmanager) they are already told apart; a Prometheus that evaluates only its own cluster has no such label on its series, and the rules' groupings read as per tenant.

What changes once it is set:

- **Upgrade order does not matter.** Rules work on series without `da_cluster`, with the same results as without clusters; data starts carrying the label once the external label is set on the Prometheus it leaves.
- **Alerts gain a label at the Alertmanager end.** Once the external label is set, Alertmanager treats the alert with the new label as a different alert: the new one appears and notifies once right away, the old one disappears only when it expires, and the two coexist in between.
- **Existing silences still work.** A silence matches on the labels it lists; an extra label on the alert does not affect it.
- **The cluster is not visible locally in an edge cluster.** In an edge Prometheus's queries, the `ALERTS` series and `$labels.da_cluster` in alert annotations, it is empty; the value appears only once the data reaches Alertmanager or the centre.

## 3. Collapsing the thresholds to one set

Federated from another cluster, the series of thresholds, maintenance state and tenant metadata also carry `da_cluster`; rules always collapse them with `by(tenant)` first and apply them to each of the tenant's clusters with `on(tenant) group_left` (`group_left` lets one series on the right match many on the left), so the result is the same either way.

When each cluster has its own threshold-exporter federated to the centre, the centre collapses them with `by(tenant)`, taking the larger value; if they differ, the centre uses a set that is not any single cluster's own.

## 4. How rules are written

`check_cluster_identity.py` (pre-commit) checks clause 4 of the decision on each rule's syntax tree; a rule that deliberately looks across clusters declares so directly above the rule with `# da_cluster: tenant-wide <finding kind> (<labels>) — <reason>`, as `TenantExporterReplicaDown` does.

A rule that sums "all instances of the tenant" (for example lock waits or deadlock counts) sums each cluster separately and compares each with the threshold.

## 5. The cluster on alerts, dedup and notifications

**The label's value has two sources.** An alert that already carries `da_cluster` from the series it read has that value; one that does not gets the external label of the Prometheus that sends it, i.e. "the cluster of the Prometheus that evaluated this rule". An alert that reads only threshold-exporter series (for example "tenant has no thresholds configured") carries the second kind of value: it is about the whole tenant, and the cluster on the label only says which Prometheus computed it.

**Dedup.** How the two inhibit rules pair alerts is in [Config-Driven Design §2.8](./config-driven.en.md#28-severity-dedup); what happens when the warning and the critical of one `metric_group` differ in cluster scope is in [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md#consequences-and-known-limitations). `check_metric_group_pairs.py` (pre-commit) checks that the cluster scope is the same for the warning and critical alerts of every `metric_group` in the rule packs, with the same judgement as `check_cluster_identity.py`; both without the label is allowed — evaluated by one Prometheus, they leave it with the same value (or none) and still pair.

**Notifications.** The default grouping, what each built-in template shows, how to add `da_cluster` to `group_by` and the two costs of doing so are in the [BYO Alertmanager integration guide](../integration/byo-alertmanager-integration.en.md#notifications-when-a-tenant-runs-in-several-clusters). Tenant self-service alerts (`Custom_*`) go through a separate route whose grouping is fixed at `[tenant, alertname]`, and the tenant's `group_by` does not apply to them.

The default is not changed to per-cluster grouping for two reasons:

- Whether a tenant's route carries `group_by` depends on whether the deployment's `_routing_defaults`, the routing profile and the tenant's own `_routing` end up with a value (the `_defaults.yaml` that `da-tools init` generates has one); only tenants left without a value (no layer gave one, or the tenant overrode it with `null` or an empty list) fall back to the root route's grouping, so changing the platform default would affect only those tenants, not all.
- Alerts about the whole tenant become one notification per Prometheus when several Prometheus servers evaluate the same rules (the first cost in the integration guide).

## 6. Presence per cluster

### How to declare

The full rules of `_expected_exporters` (the kinds available, layering, refused values, `kind@cluster` and the characters of a cluster id) are in [Config-Driven Design §2.2](./config-driven.en.md#boundary-enforcement-rules). In addition, about clusters: a cluster id is case-sensitive; a cluster whose `da_cluster` value contains other characters (for example `/` or `:`) cannot be declared per cluster today.

### Declaration example

Tenant `db-a`'s configuration:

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

### Where it is evaluated

- **Per-cluster presence must be evaluated where series carry `da_cluster`.** That is the central Prometheus that collects every cluster's data; in a layered rule deployment the alert rules live there anyway. In a deployment where each cluster evaluates alert rules itself with a shared tenant configuration, local series carry no `da_cluster`, and `kind@cluster` there reads as the kind alone: if an exporter of that kind is present locally, every declared cluster counts as present; if not, one alert fires per declared cluster of that kind, naming clusters the local Prometheus cannot see. Such deployments should write kinds only, with each cluster having its own tenant configuration. Worse, if an edge Prometheus writes `da_cluster` on its scrape jobs itself and evaluates with a shared tenant configuration, local series carry only the local cluster, and every other declared cluster alerts permanently even when all are healthy.
- **A presence series without `da_cluster` counts as present for every declared cluster.** The other side of the previous item: if the central Prometheus also scrapes tenant exporters directly, those local series silence every declared cluster. For per-cluster judgment, write `da_cluster` on that scrape job.

## 7. Onboarding checks

- `da-tools federation-check edge` reads the configuration of the actual Prometheus, and its `edge_cluster_identity` check fails when `external_labels.da_cluster` has no value.
- `cluster_identity` in `da-tools byo-check prometheus` checks the same thing; its results and exit codes when the label is unset, the configuration cannot be read, or the target is a query layer (Thanos Querier, VictoriaMetrics) are in the [BYO Prometheus integration guide](../integration/byo-prometheus-integration.en.md#end-to-end-verification-checklist).
- `da-tools onboard --scrape-config`, analysing an existing `prometheus.yml`, prints a WARN on stderr when there is no value; the three verdicts of `cluster_identity` are in the [CLI reference](../cli-reference.en.md#onboard).
- This repository's own Prometheus configuration is checked for the same thing by `check_scrape_reachability.py` (`CLUSTER-IDENTITY`).

## Tenant self-service alerts

The per-cluster meaning of `Custom_*` alerts; the summary written for tenants is in the [tenant guide](../getting-started/for-tenants.en.md).

- Except `absence`, every recipe computes and compares per (tenant, cluster): one that takes the maximum (`threshold`) uses that cluster's own value; one that sums (`rate`) adds only that cluster's series; one that computes a ratio (`ratio`, the ratio mode of `forecast`, `slo_burn_rate`) takes numerator and denominator from that cluster only; quantiles (`p99_latency`) and trend prediction (`forecast`) are also computed per cluster.
- The long window, short window and bad-event floor of `slo_burn_rate` must hold in the same cluster; one cluster's long window does not combine with another cluster's short window into an alert.
- The "equals a code" form (`op: "=="`) fires once per matching cluster.
- The alert carries `da_cluster` with that cluster's own value; thresholds and maintenance state stay one per tenant (clause 3 of the decision).
- So on a Prometheus that collects several clusters' data, an alert that crosses the threshold only when two clusters are added does not fire (40/s in each cluster against 50/s: no alert), and a ratio diluted by another cluster's traffic still fires (`east` has no errors and a hundred times `west`'s traffic, `west`'s error ratio is 10% against 5%: combined about 0.1%, per cluster `west` alerts with value 10%).
- On a single Prometheus whose series carry no `da_cluster`, results are the same as without clusters.
- **The `absence` recipe keeps "present in any cluster counts".** A recipe has nowhere to declare which clusters the metric should appear in, and per clause 6 of the decision, without a declaration appearing in at least one cluster counts as present. So it alerts only when none of the tenant's clusters has the metric; a cluster missing it while another still has it does not alert. With edge evaluation, an edge records only whether its own cluster has a sample, and central decides. The alert is about the whole tenant and carries no cluster as computed (the cluster added on sending is that of the Prometheus that evaluated it, as at the start of §5). The compiled rule file writes `# da_cluster: tenant-wide by-drops-cluster (tenant) — …` directly above this rule, saying it deliberately judges across clusters.
- **A custom alert cannot target one cluster.** A recipe's `selectors` and `selectors_re` do not accept `da_cluster`; that custom-alert entry is refused at load, and the tenant's other custom alerts still load. The reason is that series carry this label only where clusters' data meet: the same configuration would look at only the named cluster on a central Prometheus, but match no series at all in a deployment where each cluster evaluates its own rules, so the alert would never fire and nothing would say so.

## The two Kubernetes checks

"A custom-recipe disk alert is configured but there is no matching data" (`CustomRecipeDiskInert`) is per (tenant, cluster), and "A version-specific threshold is configured but there is no version data" (`VersionAwareThresholdInert`) is per cluster; neither needs a declaration of clusters. When each fires, when it does not, and how to fix it:

- `CustomRecipeDiskInert`: the [BYO Prometheus integration guide](../integration/byo-prometheus-integration.en.md#when-it-breaks-the-customrecipediskinert-alert). A cluster where the tenant has no running pods does not alert.
- `VersionAwareThresholdInert`: [version-aware thresholds](../scenarios/version-aware-thresholds.en.md#for-platform-operators-ksm-allowlist-remediation). It looks only at container CPU version thresholds; a tenant that set only memory version thresholds is outside this alert's scope.

### False and missed alerts

These two checks assume both kinds of data from one cluster carry the same `da_cluster`. The two kinds are "has running pods" and the data compared against it (disk data, pod-label data); they come through the same Prometheus, so either both carry it or neither does. When the assumption breaks, the result can be a false alert or a missed one.

- False alert: one kind carries `da_cluster` and the other does not, or one cluster arrives both through a labelled federation path and an unlabelled local scrape with the compared data on only one path; the alert then fires for a cluster that is actually fine (it would not without clusters).
- Missed alert: compared data arriving under the identity of "another cluster" can cancel the alert. For example, cluster A's pod data carries no label and really has no pod-label data, while cluster B's pod-label data also carries no label; B's data is then taken as A's.

The lenient rule "data without `da_cluster` counts for every cluster" (which the exporter-absence alert has) is deliberately not used here: with it, data from the cluster the central Prometheus scrapes itself would mask another cluster that really lacks data. When the central Prometheus's own cluster (unlabelled) coexists with federated clusters (labelled), each side is judged separately and correctly.

## Alerts that deliberately look across clusters

- The aggregate alert "exporters of many tenants absent at once" (`MassExporterOutage`) counts per (tenant, kind); one kind counts as one however many clusters it is declared for, the alert the rule computes carries no `da_cluster` (at Alertmanager it carries only the cluster of the Prometheus that evaluated it), and it does not say which cluster has the mass absence.
- The alert "the tenant still has a healthy scrape target but one of them is down" (`TenantExporterReplicaDown`) deliberately keeps matching across clusters: when one cluster of a kind-only tenant is entirely down, as long as that cluster's scrape targets are still discovered and read `up=0`, this is the only signal. If the targets themselves are gone (for example the Service was removed), this alert does not fire either, and for a kind-only tenant the exporter-absence alert (`TenantExporterAbsent`) also stays silent because another cluster answers: that case has no signal at all unless the tenant declares per cluster.
- The alert "the tenant has no writable primary" (`MariaDBNoPrimary`) fires per cluster, but its question "does this tenant have a writable node in another cluster" deliberately looks across clusters: when one replication set is stretched over two clusters (the primary in one, replicas in the other), the replica-only cluster need not alert. The cost: with an independent replication set in each of two clusters, a cluster that lost its primary while one of its replicas' IO threads is still connected to its source stays quiet because of the other cluster's primary.
- The three partition-owner alerts (`PartitionOwnerUnmatched`, `PartitionOwnerDatabaseUnseen`, `PartitionOwnerDatabaseAmbiguous`) deliberately judge the whole tenant; see [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md) for why.

The `absence` recipe of tenant self-service alerts is not per cluster either; see "Tenant self-service alerts".

## Analysis and migration in da-tools

`diagnose`, `backtest` and `threshold-recommend` judge per cluster. `da-tools migrate` keeps the customer's groupings as written and adds no `da_cluster`; a `by(...)` / `on(...)` that names `tenant`, `instance`, `pod`, `namespace` or `node` without `da_cluster` is only flagged in the report, for a person to decide whether to add it, and the migrated rules are loaded on the edge (or a single Prometheus).

## Tests

- Clause 4 of the decision: `tests/rulepacks/rule-pack-cluster-masking_test.yaml` (with one cluster healthy and another broken, only the broken one alerts), `tests/rulepacks/test_cluster_metamorphic.py` (every rule-pack test replayed with a cluster label), `tests/dx/fixtures/custom_alerts_promtool/per_cluster.yaml` (every self-service alert recipe over two clusters, including the cases under "Tenant self-service alerts")
- Clause 5 of the decision: `tests/alertmanager-inhibit/inhibit_semantics_test.go` (dedup), `tests/lint/test_check_metric_group_pairs.py` (one cluster scope within a `metric_group`)
- Clause 6 of the decision: `tests/rulepacks/rule-pack-liveness-per-cluster_test.yaml`, `components/threshold-exporter/app/pkg/config/expected_exporters_test.go`
- Clause 7 of the decision: `tests/ops/test_federation_check.py`, `tests/ops/test_byo_check.py`, `tests/ops/test_onboard_platform.py`, `tests/lint/test_check_scrape_reachability.py`
- The two Kubernetes checks: the cases with `da_cluster` in `tests/rulepacks/rule-pack-kubernetes-sentinels-per-cluster_test.yaml`; the single-Prometheus case in cases F and F2 of `tests/rulepacks/rule-pack-kubernetes-sentinel_test.yaml`

## Implementation

- Checks on rules (pre-commit): `scripts/tools/lint/check_cluster_identity.py`, `scripts/tools/lint/check_metric_group_pairs.py`
- Presence rules: `rule-packs/rule-pack-liveness.yaml`
- Compiling self-service alerts: `components/threshold-exporter/app/pkg/config/custom_alert_compile.go`
- Onboarding checks: the tools listed in §7
