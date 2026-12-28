---
title: "ADR-101: Change recipe"
tags: [adr, threshold-exporter, custom-alerts, alerting]
audience: [platform-engineers, sre, domain-experts]
lang: en
---

# ADR-101: Change recipe

> **Language / 語言：** [中文](./101-change-recipe.md) | **English (Current)**

## Status

**Accepted**（2026-12-21）

## Decision in brief

**Add a platform-authored recipe (a custom alert's shape: the tenant fills in the parameters, the platform compiles the rules; see [ADR-105](105-custom-alert-engine.en.md)), `change`: a gauge's value now set against its value `window` ago, the change compared with a signed threshold. The tenant picks the measure with `measure` — a delta (`delta`, the default) or a fraction (`percent`) — and, with the same `instances` field as `gauge_ratio`, how several instances are compared: `tenant_total` (the default: sum, then subtract) or `per_instance_any` (each series against its own past, firing when any one crosses).** Typical uses: available replicas down by more than two within an hour, a worker pool's ready count down 30% within half an hour.

## Background

"How much did it change since a while ago" is a common class of alert: available replicas suddenly fewer, queue consumers halved, a cache's entry count collapsing. Every recipe the platform had compares a current value (`threshold`, `gauge_ratio`), a counter's rate (`rate`, `ratio`) or a prediction (`forecast`), so a tenant could only approximate with a fixed threshold — noisy or late wherever the baseline moves over time or with the tenant's size.

Elsewhere: Datadog's change monitor compares a window's value with an earlier one, as a delta or a percentage; in Prometheus and Grafana it is the `offset` modifier (read the value as of some time earlier) and a subtraction, or the `delta()` function. `delta()` does not fit: it extrapolates linearly over the range, so it is not "now minus then"; it works per series only, while `tenant_total` needs "the sum now minus the sum then"; and it reads every sample in the range, far dearer over 24 hours than `offset`'s two instants.

With several instances both readings are reasonable, and they give opposite answers on scaling and renames (see the table under "Decision"), so both are offered, through the `instances` field `gauge_ratio` already has and the one enum of the recipe contract. The default is `tenant_total`: a pod is renamed on every rolling update in Kubernetes, so the per-instance blind spot (a series renamed within `window` is not seen) is hit more often, while the false alarms of scaling can be tuned with the threshold and `for`, or avoided per instance. This default differs from `gauge_ratio`'s (`per_instance_any`); the contract's `instances` already declares the default per recipe.

## Decision

- **`measure: delta`**: now minus `window` ago, in the metric's unit. **`measure: percent`**: (now − then) ÷ then, the threshold written as a fraction (`-0.3` = dropped 30%, `0.5` = rose 50%), the same form as `gauge_ratio`'s threshold. A gauge that is not negative falls at most to 0, a change of −1, so a percent threshold under −1, or −1 with `<`/`>=` (never or always crossed), is refused; "fell to 0" is `op: "<="` with `-1`. `measure` is always in the recipe_id (its default written out).
- **The direction is the threshold's sign and the `op`**: a drop is `op: "<"` with a negative threshold, a rise `op: ">"` with a positive one. There is no absolute-value mode.
- **`min_base` (percent only, optional)**: where the value `window` ago is below it, there is no result and no alert, so a small base such as 5 → 1 is not read as −80%. It is a quoted decimal (e.g. `"10"`) above 0, with no leading or trailing zero and no exponent; it enters the recipe_id as `minb<value>` (`.` written `_`), only when set. A value `window` ago of 0 or less yields nothing with or without `min_base` — never ±Inf or NaN.
- **`window` takes only an enum** — `15m`, `30m`, `1h`, `6h`, `24h` (in the recipe contract) — and is in the recipe_id; **`for` must be shorter than `window`**, or the declaration is refused.
- **Both ways of taking the difference** (`instances`):
  - `tenant_total` (default): `sum by(tenant) (M) - sum by(tenant) (M offset W)`; the fraction is `sum(M) / (sum(M offset W) > 0) - 1`. A renamed pod changes nothing; scaling in or out reads as a change.
  - `per_instance_any`: each series `M - M offset W` (the fraction `M / (M offset W > 0) - 1`), then `max` (`>`, `>=`) or `min` (`<`, `<=`) by the `op`. Scaling changes nothing; a series renamed within `window` is invisible.
- **Counters are refused**: a metric name ending in `_total`, `_bucket` or `_created` is rejected with a message pointing to `rate`; the check is shared with `gauge_ratio`.
- **It refuses** `denominator_metric`, `capacity_metric`, `reduce`, `horizon`, `quantile`, `objective`, `slo_period` and `min_events`. `measure` and `min_base` are `change`'s own fields: every other recipe refuses them too. `group_by` works in both modes.

### Example

The declaration (from the example tree, `rule-packs/recipes/examples/conf.d/shop-a.yaml`):

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: change
        name: replicas_dropped
        metric: kube_deployment_status_replicas_available
        op: "<"
        window: 1h
        threshold: "-2:critical"
        for: 5m
```

Its recipe_id is `change__kube_deployment_status_replicas_available__lt__w1h__delta__inst_tenant_total__for5m`. The metric side `da-tools compile-custom-alerts --config-dir rule-packs/recipes/examples/conf.d --out <pack>` compiles (without the "declaring tenants only" filter):

```promql
label_replace(sum by(tenant, da_cluster) ((kube_deployment_status_replicas_available{tenant=""} * on(namespace) group_left(tenant) custom:tenant_namespace:info or kube_deployment_status_replicas_available{tenant!=""}))
  -
sum by(tenant, da_cluster) ((kube_deployment_status_replicas_available{tenant=""} offset 1h * on(namespace) group_left(tenant) custom:tenant_namespace:info or kube_deployment_status_replicas_available{tenant!=""} offset 1h)), "version", "default", "version", "^$")
```

kube-state-metrics' series carry only `namespace`, so both reads — now and an hour ago — look up the namespace's tenant in `custom:tenant_namespace:info` ([ADR-402](402-tenant-mapping-topologies.en.md)), and the `offset` is on every selector. The tenant's two Deployments had 6 + 4 replicas and `api` drops to 3: an hour on the value is 7 − 10 = −3, below −2, and after 5 minutes it fires with the description `changed by -3.00 over the last 1h`.

A percent, per-instance declaration with `min_base`:

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: change
        name: workers_dropped
        metric: worker_pool_ready
        instances: per_instance_any
        measure: percent
        min_base: "10"
        op: "<"
        window: 30m
        threshold: "-0.3:warning"
        for: 5m
```

Its recipe_id is `change__worker_pool_ready__lt__w30m__percent__minb10__inst_per_instance_any__for5m`, and its metric side:

```promql
min by(tenant, version, da_cluster) (
label_replace(label_replace(min by(tenant, version, da_cluster) (
  worker_pool_ready
  /
  (worker_pool_ready offset 30m >= 10)
  - 1
), "__version", "$1", "version", "(.*)"), "version", "default", "version", "^$")
)
```

A series without a `version` counts as `default`. A tenant may serve both one without a version and one with `version="default"`, so the rows are first aggregated as served, their own `version` is kept in `__version` while the absent one is filled in, and the same aggregation then merges them: both count, and the filled-in labels never become equal, which would make the whole rule fail for every tenant.

The same metric as the tenant's sums (the example tree's `workers_dropped_total`, no `min_base`):

```promql
label_replace(sum by(tenant, da_cluster) (worker_pool_ready)
  /
(sum by(tenant, da_cluster) (worker_pool_ready offset 30m) > 0)
  - 1, "version", "default", "version", "^$")
```

What the two give on the same data (the cases of the promtool test `tests/dx/fixtures/custom_alerts_promtool/change.yaml`):

| Situation | `tenant_total` | `per_instance_any` |
|---|---|---|
| Pool a 20 → 12, b stays at 20 | (32 − 40) ÷ 40 = −0.2, silent | a is −0.4, fires |
| Scale-in: three pools at 20, b and c removed, a stays at 20 | (20 − 60) ÷ 60 ≈ −0.67, **fires (a false alarm: nothing broke)** | a is 0, b and c have no value now, silent |
| Rename: pool a (20) replaced by a2, which has 2 | (2 − 20) ÷ 20 = −0.9, fires | a has no value now, a2 none 30m ago: **invisible** |
| Pool a 5 → 1 | −0.8, fires (no `min_base`) | 5 < `min_base` 10, not judged |

## Consequences and known limitations

- **`tenant_total` reads scaling as a change.** Scaling in reads as a drop, scaling out as a rise, though nothing broke, by the scaling ratio: three instances down to one is −67%. For a workload an autoscaler resizes often, use `per_instance_any`, or a metric the instance count does not move.
- **`per_instance_any` cannot see a series renamed within `window`.** A new series is judged once it has a value `window` ago; a drop that comes with the rename does not fire meanwhile. A changed `version` label after an upgrade is a rename too, per instance. `tenant_total` does not group by `version`, so the sums before and after an upgrade still subtract.
- **Cold start: no sample `window` ago, no result, no alert.** A newly appeared metric is silent for its first `window`. Only the raw metric counts, not when the declaration was made: a declaration newly added on a long-existing metric compares at once.
- **`percent` yields nothing where the value `window` ago is 0 or less.** A metric that grows from 0 needs `delta`.
- **`window` has five values, up to 24 hours.** The rule evaluator must keep at least `window` plus 5 minutes of data; Prometheus keeps 15 days by default, and the deployment this project ships sets 7 days, too short for a `7d` window. Week over week (`7d`) is deferred: the current window grammar has no `d`, and the evaluator's retention in a multi-cluster deployment has to be checked first.
- **`for` must be shorter than `window`.** With `for` equal to `window`, by the time the alert fires the value `window` ago is already after the change, so it no longer compares the change itself.
- **Smoothing both ends is deferred; the first version reads both ends instantly and refuses `reduce`.** A spike of a single sample is held off by `for`: the custom alert group sets no interval of its own, so it is evaluated at the evaluator's global interval (15s in the shipped Prometheus config, which also scrapes every 15s); a single sample at either end is the value read only until the next scrape replaces it, while the default `for` of 1m needs the condition to hold through a minute of evaluations. That holds wherever the metric is scraped more often than `for`. What it does not hold off: `for: 0s`, a metric scraped rarely, and a gauge that keeps oscillating (a queue depth, say).
  - **The shape it will take**: as in [Datadog's change alert](https://docs.datadoghq.com/monitors/types/change-alert/) (`pct_change(avg(last_5m),last_30m)`), the range a value is read over is set apart from how far back it is compared: `reduce` picks the aggregation and a field of its own sets the range, a contract enum that enters the recipe_id, the same range at both ends. Unwritten, both ends are read instantly as now and existing recipe_ids stay, so adding it later is not a breaking change.
  - **Not taken**: a range equal to `window` compares "this period's average against the last", a different alert; a fixed fraction of `window` is a hard-coded number with no precedent.
  - **Reopen when**: tenants report false alarms `for` does not hold off, or extending coverage meets a change alert on a gauge that keeps oscillating.
- **The counter check reads only the name suffix**, as in `gauge_ratio`: a counter that does not follow the naming convention is not caught. Counters use `rate`; there is no `increase` mode in the first version.
- **No would-fire preview yet**: the portal's recipe-builder takes every parameter of this recipe but `selectors`, `selectors_re` and `group_by`; the preview answers `supported: false` for `change`, as for `ratio`.
- **Existing rules are unaffected**: the new recipe's recipe_id prefix matches no existing ID, and every existing recipe compiles to the same rules as before.

## Alternatives considered

| Option | Why not |
|---|---|
| A mode field on `threshold` | An older tool that does not check for unknown fields skips it, compiles a current-value threshold with another recipe_id, and says nothing; a new recipe name is refused outright by an older tool |
| PromQL's `delta()` | It extrapolates linearly over the range, so it is not "now minus then"; per series only, so no difference of sums; a long window reads every sample in it |
| `increase` (a counter's growth) in the first version | Counters have `rate`; `increase` is extrapolated too, and behaves differently from a gauge's difference across resets, easy to misread in one recipe |
| An absolute-value mode (rise or drop) | The threshold's sign and the `op` already say the direction; when both are wanted, two declarations, which often want different thresholds anyway |
| `percent` thresholds as percentages (`-30`) | Inconsistent with `gauge_ratio`'s fractions, and 100× off the value PromQL computes, easy to misread beside Grafana |
| Any duration as `window` | The offset decides how much data must be kept, and `for` has to be comparable with it; an enum makes both checkable |
| One way of taking the difference only | Scaling and renames get opposite answers from the two (the example's table); some workloads fit only one |

## Related

- [ADR-100](100-gauge-ratio-recipe.en.md) — the `instances` field, the counter check, and the same reasons for a new recipe name rather than a mode field
- [ADR-105](105-custom-alert-engine.en.md) — custom alerts and the recipe contract
- [Common custom alert patterns](../integration/custom-alert-patterns.en.md#how-several-instances-are-judged) — instance semantics (`per_instance_any` / `tenant_total`)
- [`rule-packs/recipes/change.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/change.yaml) — the recipe's human-readable contract
- [#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990) — feature tracking
