---
title: "ADR-100: Gauge ratio recipe"
tags: [adr, threshold-exporter, custom-alerts, alerting]
audience: [platform-engineers, sre, domain-experts]
version: v2.9.0
lang: en
---

# ADR-100: Gauge ratio recipe

> **Language / 語言：** [中文](./100-gauge-ratio-recipe.md) | **English (Current)**

## Status

**Accepted**（2026-12-20）

## Decision

**Add a platform-authored recipe (a custom alert's shape: the tenant fills in the parameters, the platform compiles the rules; see [ADR-105](105-custom-alert-engine.en.md)), `gauge_ratio`: the current value of one gauge divided by the current value of another, compared with a fractional threshold. The tenant chooses how several instances are judged with the `instances` field: `per_instance_any` (the default: divide per instance, fire when any one crosses) or `tenant_total` (the tenant's sum of the numerator over its sum of the denominator).** Typical uses are a PVC's used/capacity bytes and a connection pool's active/max.

- **A new recipe name, not a mode of `ratio`.** `ratio` divides the rates of two counters (`rate()/rate()`); on gauges it computes the rate of change of two nearly constant values, the `> 0` guard drops the denominator, and the alert stays silent. A mode field on `ratio` would be skipped by an older tool that does not check for unknown fields: it would still compile a ratio of rates, compute a different recipe_id, and say nothing. A new recipe name is refused outright by every version as an unknown recipe.
- **The values of `instances` are the platform's two existing instance semantics** (the `instances` enum of the recipe contract, `recipe_contract.json`). The value is in the recipe_id (`inst_<value>`), the default written out too: the two judgements of one metric pair are two rules, and a later change of the default cannot rename an existing rule. The field name is generic on purpose: a later recipe that lets the tenant choose its semantic takes the same field.
- **The threshold is a fraction, only required to be above 0 and not capped at 1**: some numerators can exceed their denominator (an overcommitted resource's usage over its quota).
- **Denominator guard**: the denominator side carries `> 0`, so a denominator of 0 or less yields no value rather than `+Inf`.
- **Counters are refused**: a metric name ending in `_total`, `_bucket` or `_created` (counters, histogram buckets and creation times) is rejected with an error that points to `ratio`. `_count` and `_sum` are not: gauges such as `pg_stat_activity_count` end in `_count` too.
- **No `window` and no `reduce`**: the current value is compared, and how long it must hold is `for`. A `window`, `reduce`, `horizon`, `capacity_metric` or other recipes' fields are refused, not skipped.
- **`selectors`/`selectors_re` apply to the numerator and the denominator alike.** Both modes take `group_by`.

### Example

The declaration (an excerpt of the example tree, `rule-packs/recipes/examples/conf.d/shop-a.yaml`):

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: gauge_ratio
        name: pvc_almost_full
        metric: kubelet_volume_stats_used_bytes
        denominator_metric: kubelet_volume_stats_capacity_bytes
        op: ">"
        threshold: "0.9:critical"
        for: 5m
        group_by: [persistentvolumeclaim]
```

Its recipe_id is `gauge_ratio__kubelet_volume_stats_used_bytes__gt__den_kubelet_volume_stats_capacity_bytes__inst_per_instance_any__for5m__gb_persistentvolumeclaim`. The metric side `da-tools compile-custom-alerts --config-dir rule-packs/recipes/examples/conf.d --out <pack>` compiles (without the filter that keeps the declaring tenants):

```promql
max by(tenant, version, da_cluster, persistentvolumeclaim) (
  (label_replace(kubelet_volume_stats_used_bytes{version!="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_used_bytes{version!="", tenant!=""})
  /
  ((label_replace(kubelet_volume_stats_capacity_bytes{version!="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_capacity_bytes{version!="", tenant!=""}) > 0)
)
or
label_replace(max by(tenant, version, da_cluster, persistentvolumeclaim) (
  (label_replace(kubelet_volume_stats_used_bytes{version="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_used_bytes{version="", tenant!=""})
  /
  ((label_replace(kubelet_volume_stats_capacity_bytes{version="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_capacity_bytes{version="", tenant!=""}) > 0)
), "version", "default", "version", "^$")
```

Series with a `version` and series without one are read apart, and only the latter are given `default`. Relabelled together, a tenant that serves both one without a version and one with `version="default"` would make the whole rule fail for every tenant.

The kubelet's metrics carry only `namespace`, so both sides take the tenant from it. With `op` `<`/`<=` the aggregation is `min`: under one threshold `max > t` means "some instance is > t" and `min < t` means "some instance is < t".

One tenant mounts two PVCs: the 10GB one holds 9.5GB (0.95), the 500GB one 100GB (0.2). Judged per instance there are two ratios; the 0.95 one fires, and the alert carries `persistentvolumeclaim="small"`. Summed first, (9.5 + 100) / (10 + 500) ≈ 0.21 would not fire. These numbers are the first case of the promtool test `tests/dx/fixtures/custom_alerts_promtool/gauge_ratio.yaml`.

With `instances: tenant_total` (the example tree's `pool_saturated`, `db_pool_active_connections` over `db_pool_max_connections`), the metric side is the ratio of the tenant's sums:

```promql
label_replace(sum by(tenant, da_cluster) (db_pool_active_connections)
  /
(sum by(tenant, da_cluster) (db_pool_max_connections) > 0), "version", "default", "version", "^$")
```

The same compiler code builds the base of `forecast`'s ratio mode.

## Context

Capacity and saturation alerts are mostly the ratio of two gauges: a PVC's used and capacity bytes, a pool's in-use and maximum connections. None of the platform's recipes fitted: `threshold` reads one metric; `ratio` divides counter rates; `forecast`'s ratio mode predicts when a line will be crossed and does not answer "is it at 90% now". Using `ratio` for disk capacity gives an alert that never fires.

A tenant usually has several instances (several PVCs, several pods' pools), and the two readings are both reasonable and answer the opposite way:

- **Per instance**: any PVC about to fill must page; a large empty disk must not hide a small full one. This requires the numerator's and the denominator's series to pair up one-to-one: two gauges one exporter writes as a pair (the kubelet's volume used/capacity) do.
- **The tenant's sums**: a resource a set of pods shares is judged on the total; numerator and denominator are summed before dividing, and the instances need not pair up.

The recipe contract already declares one of these two semantics (`per_instance_any`, `tenant_total`) for every recipe, and `forecast` switches on whether `capacity_metric` is present. Both are of real use for `gauge_ratio`, so both are offered and the tenant chooses.

## Consequences and known limits

- **Per instance pairs only two gauges with exactly the same labels.** Each numerator series is divided by the denominator series whose labels (all but the metric name) are the same. A pair whose labels differ pairs nothing, the result is empty, and the alert **stays silent**:
  - `pg_stat_activity_count` (with `datname`, `state`) over `pg_settings_max_connections`: to tell whether connections are exhausted, use the platform rule pack `rule-pack-postgresql.yaml`'s `tenant:pg_connection_usage:ratio` (it divides per server, then takes the tenant's maximum). `tenant_total` pairs on tenant and cluster only and compares all the tenant's connections with all its limits, so it fits only the tenant's total usage: it hides a single full server — two servers with a limit of 100 each and 100 and 0 connections give 0.5.
  - cAdvisor's `container_memory_working_set_bytes` over kube-state-metrics' `kube_pod_container_resource_limits`: **neither mode fits.** `kube_pod_container_resource_limits` tells cpu, memory and other resources apart by its `resource` label, so `tenant_total` adds the limits of different resources together; the numerator also holds pod-level cgroup series (`container=""`), counted twice. `selectors` apply to both sides, so `resource="memory"` filters out the whole numerator, which has no such label. The result is not silence but a **wrong number, with no error**. Use the platform's `rule-pack-kubernetes.yaml` for this pair.

  Pairs that need a pool chosen before dividing, such as JVM heap, belong to `rule-pack-jvm.yaml`'s heap alerts, where the platform writes the pairing and the aggregation.
- **Not supported**: a tenant-chosen `on()`/`ignoring()` pairing, different selectors for the numerator and the denominator, negative regex selectors. The first two amount to letting the tenant write PromQL's matching syntax; when needed, use a platform rule pack.
- **The counter check reads the name's suffix only.** A counter that does not follow the naming convention (no `_total`) passes, and compiles to a ratio that moves with process uptime. `_count` and `_sum` are neither refused nor warned about: the exporter has no "warn but accept" validation channel, and one is not worth adding for this.
- **A denominator of 0 yields no value, so nothing fires**, `op: "<"` included. A vanished denominator needs its own `absence` alert.
- **The recipe_id is one segment longer** than other recipes' (`inst_per_instance_any` or `inst_tenant_total`), so that the two judgements never share an ID.
- **No would-fire preview yet**: the portal's recipe-builder offers `instances`, but the preview supports only `threshold` and `absence` and answers `supported: false` for `gauge_ratio`, as for `ratio`.
- **Existing rules are unaffected**: the new recipe_id prefix matches no existing ID, and the rules the existing recipes compile to are unchanged to the character.

## Alternatives considered

| Option | Why not |
|---|---|
| A mode field on `ratio` (e.g. `kind: gauge`) | An older tool that does not check for unknown fields skips it, still compiles `rate()/rate()` under a different recipe_id, and the alert is silent; a new recipe name is refused loudly by an older tool |
| Per instance only | Every pair whose labels differ (`pg_stat_activity_count` over `pg_settings_max_connections`) pairs nothing, with no way around it |
| The tenant's sums only | A large empty disk hides a small full one — exactly what the PVC alert must avoid (ADR-105 §10) |
| A fixed `max` per instance | With `op: "<"` (e.g. the free fraction below a floor) every instance would have to be below before it fires, not "any instance"; choosing `max`/`min` by the op is what the declared semantic means |
| Let the tenant write `on()`/`ignoring()` | Opens PromQL's matching syntax and widens the tenant's query expressiveness ([ADR-108](108-cross-tenant-query-isolation-for-tenant-custom-alerts.md)); pairs whose labels differ are the platform rule packs' |
| Offer `window`/`reduce` | The first version expresses persistence with `for`; smoothing comes when it is asked for, reusing `threshold`'s `reduce` |

## Related

- [ADR-105](105-custom-alert-engine.en.md) — custom alerts, the recipe contract, §10 disk and PVC alerts
- [ADR-105](105-custom-alert-engine.en.md) §11 — the same kind of decision for another recipe (a new recipe, its declaration, its guardrails)
- [Custom rule governance §8](../custom-rule-governance.en.md) — instance semantics (`per_instance_any`/`tenant_total`)
- [`rule-packs/recipes/gauge_ratio.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/gauge_ratio.yaml) — the recipe's human-readable contract
- [#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990) — feature tracking
