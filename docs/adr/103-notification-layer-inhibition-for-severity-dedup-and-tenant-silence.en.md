---
title: "ADR-103: Notification-Layer Inhibition for Severity Dedup and Tenant Silence"
tags: [adr, architecture]
audience: [platform-engineers]
lang: en
---
# ADR-103: Notification-Layer Inhibition for Severity Dedup and Tenant Silence

> **Language / 語言：** **English (Current)** | [中文](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)

## Status

**Accepted** (2026-03-13)

## Decision in brief

The platform has two reasons to send fewer notifications: when the same condition fires both a warning and a critical alert, only the critical one is notified (severity dedup); and when a tenant is set to silent, nothing is notified (Silent). Both are handled at the notification layer by Alertmanager inhibit rules (`inhibit_rules`): alerts fire as usual and stay in the TSDB as usual; they just aren't notified. Severity dedup uses the critical alert as the inhibit source; Silent uses a sentinel alert that stands for the tenant's state.

## Terms

- **Inhibit rule**: an Alertmanager setting. While an alert matching the "source" conditions is firing, alerts matching the "target" conditions are not notified; the labels listed under `equal` must have the same value on both sides for the rule to apply. An inhibited alert still exists; it just isn't notified.
- **TSDB**: Prometheus's time-series database. When an alert fires, Prometheus writes an `ALERTS` series that can be queried later.
- **Rule Pack**: a set of Prometheus rule files (recording rules and alert rules) shipped with the platform, one file per database or purpose, such as `rule-pack-mariadb.yaml`.
- **Severity dedup**: when one condition fires alerts at several severities, only the highest-severity notification is sent.
- **`metric_group`**: a label on alert rules that pairs the warning and critical alerts for the same condition (the two have different alert names).
- **Sentinel alert**: an alert that does not signal a fault; it only says "this tenant is currently in this state". The platform's sentinel alerts always carry `severity: none` and `component: sentinel`.
- **Flag metric**: a metric with value 1 that threshold-exporter emits from a tenant's settings, such as `user_silent_mode`. Remove the setting and the metric disappears.
- **Base config**: the Alertmanager config the generator merges into (your own config, `--base-config`); the generator's output = the base + the part generated from conf.d.

## Background

In two situations an alert should fire, but not every one of them should reach a person:

1. **Severity dedup**: the platform's thresholds come in two levels, warning and critical. When CPU usage is above both 70% (warning) and 90% (critical), for example, the on-call engineer only needs the critical notification.
2. **A tenant's operational state**: a tenant is in one of three states. Normal fires and notifies as usual; Silent fires alerts as usual but sends no notifications; Maintenance keeps alert rules labelled `maintenance: mute` from firing. The state has to switch dynamically with the tenant's settings, and troubleshooting has to show which state blocked a notification.

Both can be done in one of two places:

- **The PromQL layer**: add a condition such as `unless` to the alert rule so the alert does not fire.
- **The Alertmanager layer**: the alert fires as usual, and `inhibit_rules` blocks its notification.

## Decision

**Severity dedup and Silent are both handled at the Alertmanager notification layer with inhibit rules.** Prometheus keeps the full record of every alert; Alertmanager only decides whether to notify. Maintenance is not part of this decision: it needs the rule itself not to fire (see the out-of-scope list under Consequences and Known Limitations).

### Severity dedup

The inhibit rules are not written by hand: `generate_alertmanager_routes.py` reads the tenant settings in conf.d/ and generates **two** rules covering every tenant — while a critical alert is firing for a tenant, the warning of the same tenant, the same `metric_group` and the same cluster is not notified. The rule count does not grow with the number of tenants. A tenant that sets `_severity_dedup: "disable"` goes into an exclusion list on the target side of both rules (`tenant!~"<list>"`) and gets both notifications; when no tenant has dedup on, no rule is generated.

The cluster is identified by the `da_cluster` label on the alert (each Prometheus sets it in `external_labels.da_cluster`, see [ADR-401](./401-multi-cluster-deployment.en.md)). The two rules differ only in how they read that label:

1. **Both sides carry `da_cluster`** (`da_cluster=~".+"`): `equal` is `tenant`, `metric_group`, `da_cluster`. When a tenant runs in several clusters, a critical in one cluster does not inhibit another cluster's warning — that warning is the other cluster's only notification.
2. **Neither side carries `da_cluster`** (`da_cluster=""`, i.e. the Prometheus has not set that external label): `equal` is `tenant`, `metric_group`, pairing across the whole tenant.

An alert with the label and one without never pair. A single rule that puts `da_cluster` in `equal` without any presence matcher would pair exactly the same way (Alertmanager treats "missing on both sides" as equal). There are two rules because this project requires every label in `equal` to have a presence matcher on at least one side, so that a label both alerts lack is never quietly taken as equal; writing "neither carries it" as its own rule means that check needs no exception.

Only the generator produces these two rules. If the base config holds a dedup rule the generator itself writes (one of the current two, the single rule without cluster scope, or the one-rule-per-tenant shape; matched against what the generator rebuilds: how a matcher is written does not matter, but the exclusion list must be written the generator's way — sorted, de-duplicated), the generator refuses to merge (exit code 1, nothing written): the rule would pass into the output unchanged and override `_severity_dedup` from conf.d, defeating `disable`. Such a base is usually an older output passed back as the source. The other checks still apply, such as the Watchdog heartbeat never being inhibited and every `equal` label having a presence matcher.

Severity dedup of the platform's and the tenants' alerts belongs to the generator alone; a general inhibit rule an operator writes in the base covers only the operator's own alerts. Take the common "critical inhibits warning, compare `cluster` only": its source matches any tenant's critical, so it inhibits the platform's self-monitoring warnings and other tenants' warnings, and overrides `_severity_dedup: "disable"`. The generator decides by the rule's source, reading the rule alone and no list of alert names (top to bottom, the first row that applies):

| The rule's source | What the target must do | Otherwise |
|---|---|---|
| Only tenant alerts match: it requires a `tenant`, or `alert_source="tenant"` | Exclude the platform's alerts: `alert_source!="platform"` | Refused (exit code 1, nothing written) |
| No tenant alert matches, such as `alert_source="platform"` or `tenant=""` | Anything | — |
| It names its alerts by `alertname`, such as `NodeDown` | Exclude the platform's alerts: `alert_source!="platform"` | A warning, with `--strict` too |
| The rest: any alert may match, such as `severity="critical"` alone | Exclude the platform's and the tenants' alerts: `alert_source=""` | A warning; refused with `--strict` |

For a source that does not require a `tenant`, a rule whose `equal` has `alertname` is not checked: it inhibits only alerts of the same name, and no tenant alert shipped with the platform shares a name with a platform alert. A source that names its alerts only gets a warning because the name does not tell whether the alert is a tenant's, and inhibiting tenant alerts during a large outage is a legitimate policy.

A hand-written rule whose source requires a `tenant` and whose target already excludes the platform's alerts remains operator policy: whether it overrides `_severity_dedup` is not checked.

Exception: legacy rules that `da-tools migrate` carries over unchanged fire alerts carrying `da_migrated="true"`. Both rules require `da_migrated=""` on the source, so such a critical inhibits no warning (during the migration shadow period it coexists with the legacy rule's alert and must not do the inhibiting in its place). The other direction is unchanged: a critical without the marker still inhibits a migrated warning of the same tenant and `metric_group`.

### Severity dedup example

Input: two tenants; `shop` keeps the default, `batch` turns dedup off.

```yaml
# conf.d/shop.yaml
tenants:
  shop:
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/alerts"
```

```yaml
# conf.d/batch.yaml
tenants:
  batch:
    _severity_dedup: "disable"
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/batch"
```

```bash
python3 scripts/tools/ops/generate_alertmanager_routes.py --config-dir conf.d/ --output-alertmanager --dry-run
```

Output (excerpt): two rules, with `batch` in the exclusion list of both.

```
  INFO: batch: severity_dedup disabled, excluded from the severity dedup inhibit rule
...
inhibit_rules:
- source_matchers:
  - severity="critical"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=~".+"
  - da_migrated=""
  target_matchers:
  - severity="warning"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=~".+"
  - tenant!~"batch"
  - alert_source!="platform"
  equal:
  - tenant
  - metric_group
  - da_cluster
- source_matchers:
  - severity="critical"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=""
  - da_migrated=""
  target_matchers:
  - severity="warning"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=""
  - tenant!~"batch"
  - alert_source!="platform"
  equal:
  - tenant
  - metric_group
```

How to read it: while a tenant (say `shop`) has a critical alert firing, warning alerts of the same tenant, the same `metric_group` and the same `da_cluster` are not notified (first rule); for alerts without `da_cluster`, warnings of the same tenant and the same `metric_group` are not notified (second rule). `batch`'s warnings are not a target of either rule. `tenant!~` is a regular-expression match that Alertmanager anchors to the whole value, so `batch` does not exclude `batch2`. On the alert-rule side, paired alerts must carry the same `metric_group`: in the Rule Packs, for example, `MariaDBHighConnections` (warning) and `MariaDBHighConnectionsCritical` (critical) both carry `metric_group: "mysql_connection_usage_percent"`.

### Tenant silence: the sentinel alert

The inhibit source for Silent is not the business alert itself but a sentinel alert saying "this tenant is silenced", in three steps:

1. **threshold-exporter**: reads the tenant settings and emits the flag metric `user_silent_mode` (one series per severity being silenced).
2. **Prometheus**: alert rules in `rule-pack-operational.yaml` read the flag and produce the sentinel alerts `TenantSilentWarning` and `TenantSilentCritical`.
3. **Alertmanager**: inhibit rules take the sentinel alert as the source and the same tenant's alerts of that severity as the target, and block the notifications.

Business alert rules therefore never need to know what state a tenant is in. The route generator writes the inhibit rules into every output, whatever conf.d holds. The base config does not need them; where it holds the same rule, in the current spelling or an older one, the generator replaces it with its own. Were they written by hand in the base, a missing rule would leave every tenant's silence without effect, and nothing would say so.

- **The target leaves out platform alerts**: the target side carries `alert_source!="platform"`. Every platform self-monitoring alert carries `alert_source="platform"`, so a tenant's silence cannot block them; tenant Rule Pack alerts (`alert_source="tenant"`) and alerts with no `alert_source` label (rules tenants write themselves) are all targets. The Watchdog heartbeat alert carries no `alert_source`, but its severity is `none`, so it is not a target in the first place.
- **The whole tenant, not one cluster**: `equal` holds only `tenant`. The sentinel is computed from threshold-exporter series, so the `da_cluster` it carries only says which Prometheus evaluated it, not which cluster the silenced alert came from; with `da_cluster` in `equal`, a tenant's silence would hold in one cluster only.
- **Migrated alerts are not a source**: the source side carries `da_migrated=""`, so an alert carried over by `da-tools migrate` that happens to have the same name cannot silence the tenant's alerts.
- **The sentinel itself is not notified**: a sentinel carries the tenant label, so without something to tell it apart it would be routed to the tenant or the on-call center as a notification. The generator puts a `component="sentinel"` route ahead of the tenant routes that sends it to a receiver that notifies no one, `sentinel-sinkhole`; inhibition does not look at routing, so the silence still works. Every `severity: none` alert (except Watchdog) must carry `component: sentinel`, and a test holds this.

The same pattern also silences a single custom alert (`CustomRecipeSilent`, with `equal` on `tenant` and `name`).

### Tenant silence example

Input: tenant `db-a` wants to silence only warning-level notifications (what each value means is in [tenant setting keys](../design/tenant-reserved-keys.en.md#silence-or-maintenance)).

```yaml
tenants:
  db-a:
    _silent_mode: "warning"
```

threshold-exporter's `/metrics` output (excerpt from the exporter's test):

```text {.quote src="components/threshold-exporter/app/collector_test.go"}
user_silent_mode{target_severity="warning",tenant="db-a"} 1
```

`rule-pack-operational.yaml` turns it into a sentinel alert. The exporter runs several replicas, each sending its own series; `max without(instance, pod)` collapses them into one alert per tenant:

```yaml {.quote src="rule-packs/rule-pack-operational.yaml"}
- alert: TenantSilentWarning
  expr: max without(instance, pod) (user_silent_mode{target_severity="warning"}) == 1
  labels:
    severity: none
    maintenance: page
    alert_source: tenant
    component: sentinel
    tenant: "{{ $labels.tenant }}"
```

The Alertmanager inhibit rule:

```yaml {.quote src="k8s/03-monitoring/configmap-alertmanager.yaml"}
- source_matchers:
    - alertname="TenantSilentWarning"
    - tenant=~".+"
    - da_migrated=""
  target_matchers:
    - severity="warning"
    - tenant=~".+"
    - alert_source!="platform"
  equal: ["tenant"]
```

Result: `db-a`'s warning alerts fire as usual and stay in the TSDB, but their notifications are blocked; critical alerts are notified as usual. Remove `_silent_mode` and the flag metric disappears, the sentinel alert resolves, and notifications resume.

## Consequences and known limitations

**What we gain**

- The TSDB keeps the record of every alert: you can still query how often the warning fired, regardless of whether the critical fired at the same time, and what happened during a silence.
- Alert rules don't each carry dedup or state logic; both are managed in one place, in Alertmanager. Adding another "block notifications only" state does not touch business alert rules: add a flag, a sentinel alert rule and an inhibit rule.
- Changing an inhibit rule only needs an Alertmanager config reload, not a Prometheus restart.
- The Alertmanager UI shows which alerts are inhibited, and shows the sentinel alerts too: troubleshooting sees the original state and which tenant is in which state, rather than just alerts disappearing.

**What we take on**

- Dedup has to stay aligned with the labels on alert rules: if a pair of alerts lacks `metric_group`, or the two sides carry different values, the inhibit rule does not apply and two notifications go out. A pair also has to have one cluster scope: for the warning and the critical of one `metric_group`, the results their rules compute both carry `da_cluster`, or neither does; when one is per cluster and the other is about the whole tenant, neither inhibit rule pairs them, and the warning is still notified while the critical fires. CI checks both with `check_metric_group_pairs.py` (how cluster scope is judged is in clause 5 of [ADR-401](./401-multi-cluster-deployment.en.md)); what it does not cover — pairs whose names don't match, ways of writing a rule the check misjudges, and tenant self-service alerts and `da-tools migrate` output, which are not in the files it reads — is listed in the description at the top of that file.
- The Kubernetes Rule Pack's 4 container alert pairs (`PodContainerHighCPU`, `PodContainerHighMemory`, `PodContainerCPUThrottled`, `ContainerOOMKilled` and their `…Critical` counterparts) each carry one fixed `metric_group`. When one tenant runs two `version`s at once, a critical on one version inhibits the warning on the other. Adding `version` to `equal` would also require a `version=~".+"` presence matcher, which would drop every alert without a `version` label out of dedup, so this residual is accepted ([#1199](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1199)).
- Alerts without a `metric_group` or `tenant` label do not take part in dedup: the source and target of both rules require both labels to be present.
- Alerts from a Prometheus that has not set `external_labels.da_cluster` keep pairing across the whole tenant: when two clusters both lack the label, a critical in one still inhibits the other's warning. When a tenant runs in several clusters, every Prometheus must set the label.
- The dedup rules state who is out: an alert carrying `tenant` for a tenant that is not in conf.d (one not onboarded yet, say) is deduplicated too. The more tenants turn dedup off, the longer the exclusion list; it is still two rules.
- A general hand-written inhibit rule needs `alert_source=""` to pass `--strict`. These cases are not detected:
    - Every alert without `alert_source` that the operator or a tenant wrote counts as "the operator's own" and they still inhibit each other, even when they carry a `tenant`.
    - A rule with `alertname` in `equal`: a tenant's own alert that shares a platform alert's name inhibits it. The name of a tenant custom alert holds neither the tenant nor the severity, so a critical of one custom alert inhibits other tenants' warnings of the same kind; listing `tenant` in `equal` too prevents that.
    - A source that names a tenant alert (`alertname="TenantSilentWarning"` alone) only gets a warning.
- Inhibition needs its source alert to be present. A restart of Alertmanager loses every alert, and until Prometheus has sent them all again neither silence nor dedup holds; `group_wait` does not help, because an alert that has been firing for a while does not wait for it. The reference deployment therefore sets `--dispatch.start-delay=90s`, so nothing is notified in the first 90 seconds after a restart; the cost is that new alerts in that time are late too. Without the flag (Alertmanager 0.30 or later), any restart may notify a silenced tenant. How to set it: [BYO Alertmanager](../integration/byo-alertmanager-integration.en.md#3-deploy-and-reload).
- Silent adds the sentinel-alert layer, which is conceptually more complex: troubleshooting has to look at the exporter's flag metric, the sentinel alert rule and the inhibit rule together.

**Out of scope**

- **Maintenance does not use inhibit rules.** An inhibit rule only blocks notifications, so an inhibited alert still fires and stays in the TSDB; maintenance mode needs the rule itself not to fire. An alert rule labelled `maintenance: mute` ends its expr with `unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`, so while a tenant has maintenance on via `_state_maintenance` it does not fire and leaves no record in the TSDB; an alert labelled `maintenance: page` fires as usual during maintenance. The behaviour matrix for the three states, `expires` auto-expiry and the setting syntax are in [tenant setting keys](../design/tenant-reserved-keys.en.md#silence-or-maintenance).
- **Severity dedup has no sentinel alert.** The dedup itself is the two critical→warning rules above. Which tenants have it on is shown by the `user_severity_dedup` metric; an alert that fires for every tenant with the default setting would only add evaluation cost.

## Alternatives considered

### Handle it in PromQL (rejected)

Add a "don't fire while critical exists" condition to every warning rule, or wrap every business alert rule in a "don't fire while the silent flag exists" condition. The rules are self-contained and the idea is simple, but:

- A filtered alert never fires, so the TSDB has no record of it, and you can't later reconstruct the full state for a period.
- Users only see alerts disappear; they can't see the original multi-severity state or which state blocked them, which makes troubleshooting harder.
- Every alert rule needs this condition added by hand, which is easy to miss for new rules; when a Rule Pack changes, all these conditions have to change with it.

### Deduplicate at the receiving end (rejected)

Let each receiver filter for itself. This decouples from Alertmanager, but the same logic has to be implemented once per receiver and can't be managed centrally.

### Handle silence in Alertmanager routing (rejected)

Route a silenced tenant's alerts to a receiver that notifies no one. This needs no change to alert rules, but complex tenant-level logic is hard to express there.

## Related

- [Silence or maintenance](../design/tenant-reserved-keys.en.md#silence-or-maintenance) — how the two differ, `expires` and the syntax
- [Severity dedup](../design/tenant-reserved-keys.en.md#severity-dedup) — how a tenant sets it
- [ADR-403: Operator-Native Integration Path](./403-operator-native-integration-path.en.md) — sentinel alert rules ship in the Rule Packs, delivered as that ADR describes
- [`generate_alertmanager_routes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/ops/generate_alertmanager_routes.py) — the generator of the inhibit rules and the sentinel route
- [`rule-packs/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/README.md) — Rule Pack overview
