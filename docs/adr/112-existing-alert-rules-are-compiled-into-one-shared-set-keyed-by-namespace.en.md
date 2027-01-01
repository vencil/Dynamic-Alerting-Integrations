---
title: "ADR-112: Existing alert rules are compiled into one shared set keyed by namespace"
tags: [adr]
audience: [platform-engineers]
lang: en
---

# ADR-112: Existing alert rules are compiled into one shared set keyed by namespace

> **Language / 語言：** [中文](./112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.md) | **English (Current)**

## Status

**Accepted** (2026-12-31)

## Decision in brief

**When one chart is installed many times and every install brings its own copy of the alert rules, those copies are compiled into one set shared by all tenants. Tenants are told apart by the `namespace` written at scrape time, and thresholds come from conf.d.** Customers do not change their scrape configuration. When threshold-exporter is down, the shared rules keep the last thresholds for an hour and then fall back to the chart's own numbers. A rule that cannot be compiled is kept as it is and listed with the reason; it does not hold up the others.

## Background

Many teams use one Helm chart to install a database per service, and every install creates its own `PrometheusRule` (the Kubernetes object the Prometheus Operator loads alert rules from). CloudNativePG's `cluster` chart, for example, brings 19 alerts; installed into 100 namespaces that is 1,900 rules that differ only in the namespace name. This causes three problems:

- **Evaluation cost grows with the number of tenants.** The same expression is computed once per tenant.
- **Thresholds cannot be tuned.** The numbers are fixed in the chart's templates; a tenant can only switch an alert off.
- **A mistake in a rule affects everyone.** When a rule lacks its namespace condition, one tenant's fault fires every copy, each labelled as its own tenant.

`da-tools migrate` moves one tenant at a time and keeps the rules as they are: 1,900 rules stay 1,900 rules. It also needs a `tenant` label on the data, which the scrape configuration of such charts does not write. Switching to the platform's rule packs means comparing rule by rule, and changes how the alerts behave.

## Decision

### 1. Identical rules become one

Rules that are the same once the namespace in each copy is replaced by a placeholder become one rule. In the merged rule:

- The selector changes from `namespace="shop-002"` to `namespace!=""`; a rule that lacked the namespace condition gets one.
- Aggregations and matches include `namespace`, so each tenant is computed separately.
- The alert name, `for` and the other labels stay, and `tenant` is added so notification routing can use it.

Adding a missing namespace condition changes behaviour, so each case is listed in the report for the customer to confirm. When several chart versions are installed, expressions that differ are kept as separate rules, each applied only to the namespaces running that version.

Charts often write the name they were installed under into a condition, such as `pod=~"pg-[0-9]+"`, so tenants that chose different names no longer have the same rule. The name then goes into the list of enrolled tenants as well (section 3); the shared rule reads the name off the value of `pod` and keeps only what matches the name of that namespace. The price is extra work on every series, so rules are written this way only where the names really differ. A condition whose values can be split in two ways is not converted, and that tenant keeps a rule of its own: with the name `pg-1` and the condition `pg-1-[0-9]+.*`, `pg-1-0` could also belong to an install named `pg`.

### 2. Only the `namespace` written at scrape time identifies a tenant

Prometheus writes `namespace` from the target when it scrapes, and renames a label of the same name that the application sends, so an application cannot pose as another. **This does not hold when the scrape configuration sets `honorLabels: true`**: the application's label then overrides the scrape's. A rule does not say which target it reads, so the tool only lists the targets with this setting, among the scrape configuration and monitor objects it is given, for the customer to confirm; components that report other workloads' data, such as kube-state-metrics, need it. Labels an application writes itself (such as `team`) cannot identify a tenant.

Which tenant a namespace belongs to follows the declaration in [ADR-402](./402-tenant-mapping-topologies.en.md). The first version supports one install of the chart per namespace; namespaces with two or more are listed in the report and not converted.

### 3. Enrolled tenants are written in the rule file

The namespaces that already use the shared rules are recorded in `migrated:tenant_namespace:info`, generated at compile time, one constant row per namespace. It is not read from threshold-exporter, so the rules still know which tenants to watch while the exporter is down; alerts that detect missing data, such as "the whole database is offline", need it too. Switching a whole namespace over or back means editing this list. To roll back a single rule, do not take the namespace off the list, because its other shared rules would stop too: leave that namespace's copy of the rule out of the input and generate again, and that shared rule no longer covers it.

### 4. Thresholds come from three layers

The chart's numbers go into conf.d as platform defaults, and a tenant overrides them in its own file. A rule takes, in order:

| Order | When | Threshold |
|---|---|---|
| 1 | the exporter is up | the live value |
| 2 | the exporter has been down for up to an hour | the last value |
| 3 | down for longer | the chart's own number, written in the rule |

When the exporter still serves a tenant's `da_tenant_namespace` but not a given threshold, the tenant has disabled that alert, and nothing is filled in.

### 5. Checks to pass before switching

1. **Thresholds compared per tenant**: for every tenant and rule, the value in conf.d equals the chart's number, or the alert is explicitly disabled. The new defaults apply to every tenant, so also check that none goes over the limit on threshold rows because of them, including tenants that are not migrating.
2. **History replay**: the old and new expressions are each queried over the same period on the customer's Prometheus and compared per tenant; rules that never triggered in that period are listed.
3. **Fault injection**: for rules that never triggered, data that triggers them is injected and the old and new results are compared. A rule that does not pass stays on the old copy and does not hold up the others.
4. **A short parallel run**: the new rules go live without notifying, and are compared with the old alerts before the switch.

[ADR-109](./109-fault-injection-validation-of-alert-rules.en.md) does not require old and new to be equivalent, because it deals with migrations where the old rules are not available. Here they are, so they are compared directly.

### Example

Input, one copy per namespace:

```yaml
- alert: HighConn
  expr: |
    sum by (pod) (cnpg_backends_total{namespace="shop-002"})
      / max by (pod) (cnpg_pg_settings_setting{name="max_connections",namespace="shop-002"}) * 100
    > 80
  for: 5m
  labels: {severity: warning}
```

Output, one copy for all tenants; `migrated:tenant_namespace:info` has one row per namespace, of which one is shown:

```yaml
- record: migrated:tenant_namespace:info
  expr: vector(1)
  labels: {tenant: shop-002, namespace: shop-002}
- record: migrated:threshold:warning_high_conn
  expr: |-
    max by (tenant) (user_threshold{component="migrated",metric="warning_high_conn",severity="warning"})
    or on (tenant) (
      max by (tenant) (last_over_time(user_threshold{component="migrated",metric="warning_high_conn",severity="warning"}[1h]))
      unless on (tenant) da_tenant_namespace
    )
    or on (tenant) (
      (max by (tenant) (0 * migrated:tenant_namespace:info + 80))
      unless on (tenant) last_over_time(da_tenant_namespace[1h])
    )
- alert: HighConn
  expr: |-
    (sum by (pod, namespace) (cnpg_backends_total{namespace!=""}) / max by (pod, namespace) (cnpg_pg_settings_setting{name="max_connections",namespace!=""}) * 100)
    > on (namespace) group_left (tenant) (
      migrated:tenant_namespace:info * on (tenant) group_left () migrated:threshold:warning_high_conn
    )
  for: 5m
  labels: {severity: warning}
```

The chart's number goes into conf.d, under a key made of the severity and the alert name; the report lists the actual keys:

```yaml
defaults:
  migrated_warning_high_conn: 80
```

All three tenants use 90% of their connections. `shop-001` keeps the threshold, `shop-002` sets 95, and `shop-003` disables this alert. The exporter goes down at minute 60:

| Time | Tenants firing |
|---|---|
| minute 30 | `shop-001` |
| minute 90 (down for 30 minutes) | `shop-001` |
| minute 135 (down for 75 minutes) | `shop-001`, `shop-002`, `shop-003` |

## Consequences and known limitations

- **When the exporter is down for more than an hour, tenants' adjustments are lost.** Alerts that were raised or disabled may fire more; ones that were lowered go back to the higher number and may fire late or not at all. `ThresholdExporterAbsent` notifies the platform about a minute into the outage.
- **An alert disabled within the hour before the outage may fire again during it.** Its old threshold is still inside the one-hour window, so layer 2 takes it as the last value until it is more than an hour old. A number changed in that time is not affected; the new value is used.
- **One tenant's bad data can fail a whole shared rule.** When two metrics are divided or matched and one tenant (or a namespace not enrolled yet) has duplicate series, Prometheus fails the entire rule, and no tenant gets that alert. The old rules were computed separately and did not have this risk. Failed evaluations therefore need an alert.
- **Deploy conf.d first, then the rules.** The other way round, the exporter already serves the tenant but not yet the new threshold, which reads as disabled. Check 1 in section 5 stops this.
- **A replay proves only what triggered.** A wrong threshold that was not crossed in that period does not show, which is why thresholds are compared separately.
- **Not every rule has a tunable threshold.** Rules that judge missing data or a boolean state have no number to tune; they are shared but not adjustable.
- **The platform's rule packs still read the `tenant` label.** A customer who later moves to a rule pack still has to change the scrape configuration.

## Alternatives considered

- **Keep one copy per tenant and change only the labels**: the simplest, and one tenant's bad data does not affect others. But evaluation cost and rule count stay the same and thresholds stay fixed. Rules that cannot be compiled use this.
- **Require customers to add `tenant` in the scrape configuration**: consistent with the rule packs. But every release has to change, and the value is usually copied from the namespace, so isolation is no stronger.
- **Identify tenants by a label the application writes**: no scrape change. But when an application gets it wrong or poses as another, the alert goes to another tenant and the real one never sees it.
- **Switch straight to the platform's rule packs**: the customer's rules need no more maintenance. But the alert conditions differ, so comparing old with new cannot validate them; customers can choose this after moving.
- **Use the chart's number whenever there is no live threshold**: a shorter rule. But a disabled alert has no live threshold either, and would start firing again.
- **Fill in nothing while the exporter is down**: the shortest rule. But all shared alerts of all tenants go silent together, including "the database is offline".
- **An in-cluster operator that converts automatically**: customers run no command. But the result bypasses the review of configuration changes, and the operator permanently holds permission to read and write rules. A command-line tool comes first.

## Related

- [ADR-402](./402-tenant-mapping-topologies.en.md) — which tenant a namespace belongs to
- [ADR-109](./109-fault-injection-validation-of-alert-rules.en.md) — fault-injection validation
- [ADR-105](./105-custom-alert-engine.en.md) — alerts tenants add themselves
- [Migration guide](../migration-guide.en.md)
- [Prometheus `honor_labels`](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#scrape_config)
