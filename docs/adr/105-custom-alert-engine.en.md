---
title: "ADR-105: Custom alert engine — tenants pick a recipe and fill in parameters, the platform compiles the rules"
tags: [adr, threshold-exporter, custom-alerts, alerting, slo, gitops]
audience: [platform-engineers, contributors, sre]
version: v2.9.0
lang: en
---

# ADR-105: Custom alert engine — tenants pick a recipe and fill in parameters, the platform compiles the rules

> **Language / 語言：** [中文](./105-custom-alert-engine.md) | **English (Current)**

## Status

**Accepted** (2026-05-30)

## Decision

**For alerts the standard rule packs (the alerting rules the platform ships) do not cover, a tenant picks one of the platform's recipes (parameterised alert templates) and fills in its parameters; the platform compiles it into Prometheus rules. Tenants write YAML only, never PromQL (Prometheus' query language).**

Thresholds and rules travel separately and meet in Prometheus: threshold-exporter serves the tenant's threshold as a `user_threshold` series; for each alert shape the compiler generates one set of rules shared by every tenant, which matches each tenant to its own threshold by the `tenant` label. A tenant in maintenance does not fire.

### Example

Tenant config (`db-b` in the development sample conf.d, excerpt):

```yaml {.quote src="components/threshold-exporter/config/conf.d/db-b.yaml"}
tenants:
  db-b:
# ...
    _custom_alerts:
      # threshold (page): MariaDB connection count climbing toward the cap.
      - recipe: threshold
        name: mariadb_conns_high
        metric: mysql_global_status_threads_connected
        op: ">"
        window: 5m
        threshold: "150:warning"
        mode: page
```

The threshold series threshold-exporter serves:

```text
user_threshold{component="custom",metric="mysql_global_status_threads_connected",mode="page",name="mariadb_conns_high",recipe_id="threshold__mysql_global_status_threads_connected__gt__w5m__for1m",severity="warning",tenant="db-b"} 150
```

The alert rule the compiler generates for this shape (excerpt; `make configmap-assemble` writes the same rule for the conf.d it deploys):

```yaml {.quote src="rule-packs/recipes/examples/rule-pack-custom-alerts.yaml"}
      - alert: Custom_threshold__mysql_global_status_threads_connected__gt__w5m__for1m
        expr: custom:threshold__mysql_global_status_threads_connected__gt__w5m__for1m:warning:core
        for: 1m
        labels:
          severity: warning
          maintenance: mute
          alert_source: tenant
          tenant: '{{ $labels.tenant }}'
          recipe: threshold
          component: custom
          mode: '{{ $labels.mode }}'
```

`recipe_id` identifies the alert's **shape**, made of the recipe, metric, operator, window, `for` (how long the condition must hold before firing) and so on. Tenants declaring the same shape share this rule; the threshold is not part of the shape.

### 1. Version-aware thresholds

See [ADR-102](102-version-aware-thresholds-via-a-version-label.en.md) §1.

### 2. Versions in the rule pack, and alert metadata

See [ADR-102](102-version-aware-thresholds-via-a-version-label.en.md) §2. A custom alert's metadata (runbook_url, owner, tier) is an annotation as well.

### 3. Custom alerts: parameterised recipes written by the platform, no PromQL from tenants

- **The recipe library**: each recipe has one document for people; the list is in the [recipe library README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md). *Trade-off*: tenants can express only what the library offers; in return, valid parameters always produce valid PromQL.
- **Where a recipe is declared: one source per tenant, never merged.** The exporter looks in order at the tenant's own `_custom_alerts`, the tenant's entry under `tenants:` in a root platform file (such as `_platform.yaml`), and the profile the tenant is bound to (a config that several tenants can share), and stops at the first one found.
- **A `_custom_alerts` in `_defaults.yaml` or at the top level of a root platform file is not served**; da-guard (the tool that checks conf.d) reports the former as an error. ⚠️ Under `defaults:` in the root `_defaults.yaml` it is worst: the whole file fails to decode, and its other defaults are not served either.
- **Alerts shared by a group of tenants go in a profile**:

  ```yaml {.quote src="rule-packs/recipes/examples/conf.d/_profiles.yaml"}
  profiles:
    finance:
      _custom_alerts:
        - recipe: ratio
          name: payment_failure_ratio
          metric: payment_failed_total
          denominator_metric: payment_attempts_total
          op: ">"
          window: 5m
          threshold: "0.01:critical"
  ```

  In the same example tree, `pay-a` writes only `_profile: finance` and serves `payment_failure_ratio`; `pay-b` binds the same profile but also writes its own list, and serves only its own `pending_settlements_high`.
- **The compiler compiles exactly the list the exporter serves.** Whether an entry is valid or a duplicate, and what its recipe_id and PromQL are, is decided by one Go code (§9), so no entry has a served threshold and no rule. The compiler skips an entry the exporter rejects with a warning and compiles the rest.
- **Metric name hints**: tenant-api's `GET /api/v1/tenants/{id}/metrics` lists the metrics carrying the tenant's label in the last 24 hours, as options for the portal's recipe form. It asks Prometheus every time and keeps no list of its own; a tenant may create an alert for a metric that will only appear later, so the backend does not refuse a metric that does not exist. The backend builds the tenant condition of the query; a tenant can supply only a name prefix with a restricted character set, so it never sees another tenant's metrics. Traffic is bounded by the API's existing per-caller rate limit, with no second limiter.
- **The backend owns the write**: the portal only sends JSON to `PUT /api/v1/tenants/{id}/custom-alerts`; tenant-api edits the YAML and keeps its comments. The request carries the hash of the file as it was read (`X-DA-Base-Hash`); if someone changed the file since, the answer is 409.

### 4. Vectorized compilation: rule count grows with the number of shapes

For each shape the compiler generates one set of rules, "metric `> on(tenant) group_left(name, mode)` threshold", covering every tenant that declares it; so the rule count follows shapes, not tenants.

This holds only for tenants sharing a metric: tenant A's `order_created_total` and tenant B's `payment_failed_total` are always two sets of rules. The "rule count does not grow with tenants" measured in [benchmarks.md](../benchmarks.en.md) therefore applies to the standard rule packs only, and custom alerts rely on guardrails:

- **At most 20 threshold rows per tenant**: one `slo_burn_rate` counts as two; disabled entries and entries from a profile do not count. Beyond it tenant-api refuses the write and da-guard blocks it in CI (`custom_alert_over_cap`).
- **Checks on the compiled output**: CI uses promtool (Prometheus' rule checking tool) to run fire and no-fire tests on the rules the recipes compile into, and confirms that the committed rule pack matches conf.d.
- **There is no global rule-count budget yet**: its value has to be derived from measured rule evaluation time.

### 5. Two-layer validation: one Go code, one tenant at write time and the whole tree in CI

At write time tenant-api validates that tenant's `_custom_alerts` (formats, enums, reserved labels, ranges, the per-tenant cap) and answers 400 listing the violations, so bad input never reaches the repo. A field the recipe contract does not have is invalid too: skipping it would serve a different alert, the one without that setting. The exporter judges by the same rules entry by entry, so a wrong entry costs only itself. CI generates rules for the whole tree with `da-guard compile-custom-alerts` and then runs the tests of §4. When the compiler does not know a declaration's recipe, field or enum value, and overwriting would delete existing rules of the same recipe and metric, it refuses and lists those rules: usually the tool is too old, not the pack. The price is that one such wrong declaration blocks regenerating the whole tree until it is corrected; one written through tenant-api never gets this far.

*Trade-off*: the tenant-api and exporter images carry no promtool. Tenants write no PromQL, so all promtool could add is catching an error in a template, which is the platform's problem and left to CI. Checks that need the whole tree also run only in CI: tenant-api's local tree is not current until GitOps syncs, and judging on it would let things through by mistake.

### 6. Silence and routing isolation

- **`mode: silent` uses a sentinel plus inhibit, not a route to an empty receiver**, the same as [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md): a sentinel is an alert whose only job is to suppress others, and inhibit is Alertmanager's rule "while the source alert exists, mute the target's notifications". The compiler generates `CustomRecipeSilent`, one per silent (tenant, alert name), which mutes only that alert's notifications. The muted alert is still in Prometheus' `ALERTS` series, so `silent` means visible on dashboards only.
- **Routing isolation**: every custom alert carries `component: custom` and is taken by a dedicated Alertmanager route that passes nothing on (`continue: false`), so a tenant's alert storm cannot flood the platform on-call channel. A tenant with `_routing` gets its alerts at its own receiver; without it they land in `custom-alerts-firehose`, which notifies nobody, and are visible only in the Alertmanager UI and `ALERTS`.

### 7. Forecast recipe: when will the trend run out

`forecast` answers "at the current trend, will it run out within N hours". Using `predict_linear` (linear extrapolation) directly raises false alarms easily, so the platform blocks their sources first:

- **Two modes**: with `capacity_metric` it is ratio mode, predicting whether "available ÷ capacity" falls below the threshold; without it, it predicts whether a gauge (a current value that can go up and down) crosses an absolute threshold.
- **The platform derives the lookback**: `max(2 × horizon, 1h)`. The tenant only picks `horizon` (how far ahead, an enumerated value from `1h` to `48h`), because the lookback is the easiest setting to get wrong.
- **Cold-start gate**: evaluation needs more than 3 samples in the lookback, so slopes do not jump around right after a deployment.
- **Ratio mode also requires the current ratio to be below 0.5**: this blocks write bursts on disks with plenty of room. The threshold must therefore lie in (0, 0.5); tenant-api refuses an entry outside it and the exporter does not serve it.

For example, ratio mode with `horizon: 4h` compiles to `predict_linear(…[28800s], 14400)` (8 hours back, 4 hours ahead) with the two conditions `< 0.5` and `count_over_time(…[28800s]) > 3`.

**`for` is part of the shape.** It is a fixed property of the rule and cannot arrive with the data the way `mode` does; left out of the shape, one of two tenants sharing a rule would have its `for` ignored. It is limited to `0s`, `1m`, `5m`, `15m`, `30m`, `1h` (default `1m`), so arbitrary values cannot inflate the number of shapes.

### 8. Recipe lifecycle: active, deprecated, eol

A recipe's status decides whether tenants may keep using it:

- **active**: normal use.
- **deprecated**: still compiles and may still be added; the compiler prints a warning and the portal marks it.
- **eol**: existing declarations still compile, so retiring a recipe never deletes a deployed alert; but a write may not expand its use.

**eol blocks expansion only.** In one write, the number of entries using an eol recipe may not exceed what the file has now: adding one or switching to another eol recipe is blocked; changing parameters, renaming and deleting are allowed. It deliberately does not block "any write containing an eol recipe": an eol recipe left over from two years ago would then stop a tenant from adding an emergency alert during an incident. The check is on the write side because only tenant-api sees both the current and the new content; CI cannot tell which declarations are new and can only warn.

The compiler generates `custom_recipe_info{recipe_id, severity, recipe, status}` for each shape and severity in use; joined with usage, it shows how a retirement is progressing:

```promql
count by(recipe_id)(count by(recipe_id, tenant)(user_threshold{component="custom"}))
  * on(recipe_id) group_left(recipe, status) max by(recipe_id, recipe, status) (custom_recipe_info)
```

**eol is not an emergency stop.** To stop a harmful recipe at once, delete it from the recipe contract file (§9): entries using it become an unknown recipe, their thresholds are no longer served, their rules no longer generated, and new writes are refused too.

### 9. One copy of the recipe rules: the Go implementation and the recipe contract file

tenant-api's write check, the exporter serving thresholds, CI compiling rules, and recipe-preview (the service that tries a recipe on recent data to see whether it would fire) all decide "is it valid, which shape is it, what PromQL does it produce" with one Go code (`components/threshold-exporter/app/pkg/config/`), rather than several implementations plus a comparison test: a comparison can only sample, and what it misses drifts apart. The portal's form only gives instant hints in the browser; tenant-api decides what is valid.

The **data** in the rules (each recipe's fields, enums, defaults, formats, ranges, lifecycle status, the per-tenant cap, parameter descriptions) is in the recipe contract file `recipe_contract.json` in the same directory, embedded into the binary at build time. Every copy elsewhere is generated by `scripts/tools/dx/gen_recipe_contract.py`, whose `--check` turns red on any difference:

| Generated | Used for |
|---|---|
| The custom-alert entry definitions in `docs/schemas/tenant-config.schema.json` | Editor hints, schema checks |
| The portal's `recipe-enums.json`, `recipe-status.json` | Options and status marks in the recipe form |
| Status, multi-instance semantics and parameter descriptions in `rule-packs/recipes/*.yaml` | Documents for people |
| The longest forecast lookback in `.github/custom-rule-policy.yaml` | The query range limit of the custom rule lint |
| The format constants in `scripts/tools/_lib_constants.py` | Format checks in the Python tools |

### 10. Disk and PVC alerts

| The question | The recipe |
|---|---|
| What share is used now (used ÷ capacity) | `gauge_ratio` ([ADR-100](100-gauge-ratio-recipe.en.md)) |
| When will it fill up at this trend | `forecast` in ratio mode |
| Free bytes below some value | `threshold` |
| IOPS, throughput | `rate` |

⚠️ **Do not compute utilization with `ratio`.** It divides the growth rates of two counters (cumulative values that only go up); on gauges such as disk capacity the denominator's rate is about 0 and is filtered out, so the alert never fires, without an error.

- **Granularity**: the capacity metrics `kubelet_volume_stats_*` have one set of series per PVC (a Kubernetes persistent disk); the I/O metrics `container_fs_*` have one per container, cannot be traced to a specific PVC, and stay 0 on network storage such as NFS (see [BYO Prometheus integration](../integration/byo-prometheus-integration.en.md)).
- **Prerequisite**: the PVC's CSI driver (the storage driver) must implement `NodeGetVolumeStats`, or the kubelet sends no capacity metrics.
- **Tenant attribution**: these metrics, as the platform scrapes them, carry only `namespace`; the compiled rules derive the tenant from it, one namespace per tenant ("Tenant attribution of infrastructure metrics" in [ADR-402](402-tenant-mapping-topologies.en.md)).
- **Judging each disk**: with `group_by: [persistentvolumeclaim]` any one PVC reaching the threshold fires, and the alert names it. Without it, the ratio mode of `forecast` first sums the whole tenant, and a 10GB disk that is 99% full is hidden by a 500GB disk that is 10% full. `group_by` accepts only this value; `absence` and `slo_burn_rate` do not support it.
- **Missing data must be reported**: when a tenant declares a disk recipe and its pods run but that cluster has no capacity metrics for it, `CustomRecipeDiskInert` fires after 15 minutes and goes to the tenant (the usual cause is a workload that mounts no PVC). In CI, `check_scrape_reachability.py` also confirms that every metric the rules use is collected by a scrape config in the repo.

### 11. SLO burn-rate recipe

The burn rate of an SLO (service level objective) is how fast the error budget is consumed: 1 means it runs out exactly at the end of the period, 14.4 means a 30-day budget is gone in about two days. `slo_burn_rate` expands one declaration into the multi-window alerts of chapter 5 of Google's SRE Workbook:

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: slo_burn_rate
        name: checkout_availability
        metric: checkout_requests_errors_total
        denominator_metric: checkout_requests_total
        objective: "99.9"
```

`metric` is the counter of bad events, `denominator_metric` the counter of all events, `objective` the SLO target in percent. It compiles into two alerts:

| Tier | Severity | Error-rate threshold (30-day budget) | Fires when all of these hold |
|---|---|---|---|
| fast | critical | 14.4 × 0.001 = 0.0144 | The 1h and 5m error rates are both above it, with more than 10 bad events in 5m |
| slow | warning | 6 × 0.001 = 0.006 | The 6h and 30m error rates are both above it, with more than 60 bad events in 30m |

- **`objective` replaces `threshold`**: a string in (0, 100), or `"disable"` to turn it off. The exporter works out the thresholds before serving them, so changing the objective creates no new rule. The original value is served as `user_slo_objective` for dashboards and debugging.
- **The multipliers follow from budget consumption**: fast is "2% of the budget in 1 hour", slow is "5% in 6 hours". `slo_period` is `28d` (multipliers 13.44 and 5.6) or `30d` (default).
- **`min_events` (default 10) protects low traffic**: one or two failures among a handful of requests should wake nobody; the slow tier's floor is 6 times as high. It is part of the shape, so changing it adds a set of rules (12 per shape, against 4–6 for the other recipes with one severity).
- **Sharing through a profile is recommended**: a tenant that wants a different objective must write its own list, which uses 2 rows of its cap and replaces the profile's list entirely.
- **With several clusters, each is judged on its own**: error rates and bad-event counts are computed per `da_cluster` (the cluster identity label), and the conditions must hold in the same cluster.
- **Maintenance stops the alerts, not the measurement**: error rates and bad-event counts are still recorded.
- **Severity deduplication**: both tiers carry the same `metric_group`, so when both fire, the critical mutes the warning's notifications.
- **Infrastructure-wide outages**: the alerts carry `slo_burn: "true"`, which an inhibit rule can target. Whether to mute them then is an organisational decision; the platform provides a template only (section 2.7 of [config-driven design](../design/config-driven.en.md)) and does not enable it.

Known limits:

- **Only the "bad events ÷ all events" type** (availability) is supported. A latency-percentile SLO needs different conditions on the numerator and denominator, but `selectors` applies to both; a data-freshness SLO is a time difference, not a ratio. Both wait for the first customer who needs them.
- **Two tiers are a deliberate simplification**: in the Workbook the 6× tier also wakes someone up; here it is a warning, because at that speed a 30-day budget still lasts 5 days and handling it the same day is enough.
- **The portal has no form for this recipe**, only a hint to write the YAML; the platform also ships no SLO dashboard and does not manage error budget policy. The form waits for the first customer actually using this recipe, the dashboard comes after the form, and the full four tiers wait for the first customer asking for finer grading.

## Background

The standard rule packs do not cover the alerts of every domain and application layer, so tenants need to define their own without being forced to write PromQL. SLO burn rate is the clearest example: getting from an SLO table to correct rules takes several windows, multiplier arithmetic, combined conditions and low-traffic protection, which suits a recipe written by the platform.

## Consequences and known limitations

- ⚠️ **The deployer must load the compiled rules into Prometheus.** `make configmap-assemble` (`da-guard confd-split --custom-alert-rules configmap`) writes the rules and the config from one conf.d, and the reference deployment mounts that ConfigMap; your own Prometheus must mount it too. When the rules are not loaded, thresholds are served, the rules do not exist, and the alerts never fire. Compiling from anything but the conf.d the exporter actually loads gives shapes that do not match, with the same result. When either lasts 15 minutes, `CustomAlertRulesNotLoaded` in the platform pack fires and names the shape and severity that have no rule. It sees only the Prometheus that evaluates it: with rules split across clusters ([ADR-401](401-multi-cluster-deployment.en.md)), it does not notice an edge that did not load its part, nor, with recording and alerting rules in two files, that only the recording file was loaded.
- **Changing `mode` or `name` pauses that one alert briefly.** Both are labels on the alert, and the rule uses them only once the exporter's replicas serve the same values. That normally takes a minute or two; if a replica is stuck on the old config the pause lasts, and `CustomAlertReplicasDisagree` fires after 10 minutes of disagreement (see section 3.1 of [VictoriaMetrics integration](../integration/victoriametrics-integration.en.md)).
- **One tenant can have only one alert per shape and severity.** Of duplicates, the exporter serves the first only.

## Alternatives considered

| Option | Why not |
|---|---|
| Tenants write PromQL, or get a restricted query language | Breaks the declarative-only constraint and would reopen cross-tenant isolation ([ADR-108](108-cross-tenant-query-isolation-for-tenant-custom-alerts.en.md)) |
| A declaration in `_defaults.yaml` applies to the whole subtree | One recipe would take effect on the whole subtree at once, and how a tenant opts out is undefined |
| The compiler has its own copy of the judgment, or the Python compiler stays and is aligned by comparison tests | Two implementations drift apart, and a comparison can only sample |
| The contract file is a JSON Schema that Go reads | The Go module has no JSON Schema library; the schema is generated, so letting it drive the code reverses the direction |
| `_custom_alerts` changes from a list to a map keyed by name | Affects the exporter, tenant-api, the portal and the compiler; with a single source there is no merging by name to support either |
| SLO: tenants combine several `ratio` alerts themselves | Recipes cannot be joined with "and", and one SLO would use up several rows of the cap |
| SLO: adopt Sloth or Pyrra (open-source tools that generate rules from SLO declarations) | Each SLO gets rules of its own that tenants cannot share, and it bypasses conf.d and severity deduplication |
| SLO: work out the threshold from the objective in PromQL | The multipliers would be written into the rule, making `slo_period` part of the shape |

## Related

- [ADR-100](100-gauge-ratio-recipe.en.md), [ADR-101](101-change-recipe.en.md) — the decisions on the `gauge_ratio` and `change` recipes
- [ADR-204](204-config-diff-compares-rendered-output.en.md) — the effect of a conf.d change
- [Recipe preview design](../design/recipe-would-fire-preview.en.md) — the recipe-preview service
- [#741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/741) — custom alerts; [#692](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/692) — disk alerts; [#1092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1092) — SLO burn rate
