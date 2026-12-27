---
title: "Custom Alert Specification"
tags: [architecture, custom-alerts, alerting, slo, threshold-exporter, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Custom Alert Specification

> **Language / 語言：** [中文](./custom-alerts.md) | **English (Current)**

> ← [Back to main doc](../architecture-and-design.en.md)

How a tenant's `_custom_alerts` is declared and written, what is validated at write time, the conditions, gates and allowed values each recipe compiles into, and when the related alerts fire. **What was decided and why**, with a full example of one declaration going from config to threshold series to rule, is in [ADR-105](../adr/105-custom-alert-engine.en.md). What each recipe is for, its parameters and the declaration syntax are in the [recipe library README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md).

A recipe is a parameterised alert template written by the platform; a shape is made of the recipe, metric, operator, window, `for` and so on, without the threshold. Tenants declaring the same shape share one set of rules, and `recipe_id` is the string that identifies it.

Section numbers are those of ADR-105: where a code comment says "ADR-105 §3", the decision is in §3 of the ADR and the details in §3 of this page. §1 (version-aware thresholds), §2 (alert metadata) and §6 (silence and routing isolation) are in the ADR only.

## 3. Declaring and writing

Which place a tenant's entries are taken from is in [ADR-105 §3](../adr/105-custom-alert-engine.en.md#3-custom-alerts-parameterised-recipes-written-by-the-platform-no-promql-from-tenants).

**Places and forms that are written but not served**:

- A `_custom_alerts` in a `_defaults.yaml` (at any level, at the top or under `defaults:`): there is no subtree inheritance, and da-guard (the tool that checks conf.d) reports it as an error. ⚠️ Under `defaults:` in the root `_defaults.yaml` it is worst: the whole file fails to decode, and its other defaults are not served either.
- A `_custom_alerts` at the top level of a root platform file (such as `_platform.yaml`).
- A `_custom_alerts` written as a scalar, even a string whose text is a list: it serves no entry and counts as a parse error, and the write gate refuses it too. An empty string is the exception: it declares nothing and counts as no error.

Dropped entries are counted in `da_custom_alert_parse_errors`. The count does not tell whether an entry that is switched off (such as `threshold: disable`) is valid: some of its errors are not counted, and the write gate and da-guard let them through as well. Read the verdict of `compile-custom-alerts` instead, which lists an invalid entry as `rejected` and writes no rule for it. The compiler skips an entry the exporter rejects with a warning and compiles the rest.

**Alerts shared by a group of tenants go in a profile**:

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

**The tenant-api endpoints**:

- `GET /api/v1/tenants/{id}/metrics` lists the metrics carrying the tenant's label in the last 24 hours, as options for the recipe form. A tenant may create an alert for a metric that will only appear later, so the backend does not refuse a metric that does not exist.
- `PUT /api/v1/tenants/{id}/custom-alerts` writes the list. The request carries the hash of the file as it was read (`X-DA-Base-Hash`); if someone changed the file since, the answer is 409.

## 4. Vectorized compilation

Why the rule count follows the number of shapes, and the guardrails, are in [ADR-105 §4](../adr/105-custom-alert-engine.en.md#4-vectorized-compilation-rule-count-grows-with-the-number-of-shapes). The compiler groups the declarations by shape and generates one set of rules per shape:

- **What makes up the shape**: recipe, metric, op, window, quantile, denominator, selectors, plus the parameters written into the rule such as `for`, `horizon` and `min_events`; the full list is in the "哪些宣告會共用一條規則" (which declarations share a rule) section of the [recipe library README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md), in Chinese.
- **Label filters** can only be written in the two maps `selectors` (`=`) and `selectors_re` (`=~`), which the compiler assembles: it validates the keys and escapes the values, which blocks PromQL injection.

The compiled rules also have these properties:

- The alert name is the fixed name of the shape, shared by the tenants declaring it.
- The tenant decides the severity; each shape gets only the severities someone declared. `slo_burn_rate` is the exception: its severities are fixed by the recipe (§11).
- `mode` (`page` or `silent`) is not part of the shape; it comes from the threshold series into a label on the alert through `group_left(name, mode)`. Two tenants on the same shape with different modes share one rule and are still each handled by their own `mode`.
- A custom alert's threshold carries no `version` label; the rule treats it as `default`.

## 5. Validation

- **At write time (tenant-api)**: formats, enums, reserved labels, ranges and the per-tenant cap. An invalid write is answered with 400, listing the violations.
- **CI**: generates rules for the whole tree with `da-guard compile-custom-alerts`, then tests them with promtool. When the compiler refuses to overwrite, it lists the rules concerned; when that happens and what to do is in [compile-custom-alerts in the CLI reference](../cli-reference.en.md#compile-custom-alerts).

### Trying whether it would fire

The portal's custom alert form takes a test value and shows on the spot whether the alert would fire, without saving first. Behind it is `POST /api/v1/tenants/{id}/recipe-preview`: tenant-api checks read permission, then recipe-preview in the same pod decides with the same compiler and promtool.

- **`threshold` and `absence` are supported.** `absence` ignores the test value and always simulates a missing metric. Any other recipe, and any entry that uses `selectors_re`, returns `supported: false`, which does not mean the entry is wrong.
- **It answers "would this value cross the threshold", not "would I be notified".** The input is constant made-up data: it does not look at real metrics, and it does not account for silences or routing.

Deployment, configuration and how it decides are in the [recipe-preview README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/recipe-preview/README.md).

## 7. Forecast recipe

**Two modes**:

- With `capacity_metric` it is ratio mode, predicting whether "available ÷ capacity" falls below the threshold.
- Without it, it predicts whether a gauge (a current value that can go up and down) crosses an absolute threshold.

| Item | Value |
|---|---|
| `horizon` (how far ahead) | An enumerated value from `1h` to `48h` |
| Lookback | `max(2 × horizon, 1h)` |
| Cold-start gate | Evaluation needs more than 3 samples in the lookback |
| Extra condition in ratio mode | The current ratio is below 0.5 |
| Threshold in ratio mode | Because of the row above, it must lie in (0, 0.5); tenant-api refuses an entry outside it and the exporter does not serve it |

For example, ratio mode with `horizon: 4h` compiles to `predict_linear(…[28800s], 14400)` (8 hours back, 4 hours ahead) with the two conditions `< 0.5` and `count_over_time(…[28800s]) > 3`.

**`for`** is limited to `0s`, `1m`, `5m`, `15m`, `30m`, `1h`, default `1m`.

## 8. Recipe lifecycle

What the three statuses mean and what eol blocks are in [ADR-105 §8](../adr/105-custom-alert-engine.en.md#8-recipe-lifecycle-active-deprecated-eol).

The compiler generates `custom_recipe_info{recipe_id, severity, recipe, status}` for each shape and severity in use; joined with usage, it shows how a retirement is progressing:

```promql
count by(recipe_id)(count by(recipe_id, tenant)(user_threshold{component="custom"}))
  * on(recipe_id) group_left(recipe, status) max by(recipe_id, recipe, status) (custom_recipe_info)
```

## 9. Files generated from the recipe contract

Every copy of the recipe contract file `recipe_contract.json` is generated by `scripts/tools/dx/gen_recipe_contract.py`, whose `--check` turns red on any difference:

| Generated | Used for |
|---|---|
| The custom-alert entry definitions in `docs/schemas/tenant-config.schema.json` | Editor hints, schema checks |
| The portal's `recipe-enums.json`, `recipe-status.json` | Options and status marks in the recipe form |
| Status, multi-instance semantics and parameter descriptions in `rule-packs/recipes/*.yaml` | Documents for people |
| The longest forecast lookback in `.github/custom-rule-policy.yaml` | The query range limit of the custom rule lint |
| The format constants in `scripts/tools/_lib_constants.py` | Format checks in the Python tools |

## 10. Disk and PVC alerts

| The question | The recipe |
|---|---|
| What share is used now (used ÷ capacity) | `gauge_ratio` ([ADR-100](../adr/100-gauge-ratio-recipe.en.md)) |
| When will it fill up at this trend | `forecast` in ratio mode |
| Free bytes below some value | `threshold` |
| IOPS, throughput | `rate` |

- **Granularity**: the capacity metrics `kubelet_volume_stats_*` have one set of series per PVC; the prerequisite and the scrape config are in [Disk filling up](../integration/infrastructure-and-endpoint-alerts.en.md#disk-filling-up) of the disk and endpoint alerts page. The I/O metrics `container_fs_*` have one per container; what they cannot see (a specific PVC, network storage such as NFS) is in [Unusual disk reads and writes](../integration/infrastructure-and-endpoint-alerts.en.md#unusual-disk-reads-and-writes) on the same page.
- **`group_by`** accepts only `persistentvolumeclaim`; `absence` and `slo_burn_rate` do not support it.
- **`CustomRecipeDiskInert`** fires after 15 minutes and goes to the tenant. The usual causes and how to check them are in [when it breaks](../integration/infrastructure-and-endpoint-alerts.en.md#when-you-receive-customrecipediskinert).
- In CI, `check_scrape_reachability.py` also confirms that every metric the rules use is collected by a scrape config in the repo.

## 11. SLO burn-rate recipe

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

- **`objective`** is a string in (0, 100), or `"disable"` to turn it off. The original value is served as `user_slo_objective` for dashboards and debugging.
- **The multipliers and `slo_period`**: how the multipliers follow from budget consumption is in [§4.2 of SLOs and error budgets](../alerting-slo-error-budget.en.md#42-burn-rate-measure-how-fast-it-burns-not-whether-it-burned); the multipliers of each `slo_period` (`28d` or `30d`, default `30d`) are in [§5.1 of the same page](../alerting-slo-error-budget.en.md#51-turning-the-4-recipe-into-one-declaration-slo_burn_rate).
- **`min_events`**: the table shows the floors at its default. How it converts to the slow tier is in [§5.1 of the same page](../alerting-slo-error-budget.en.md#51-turning-the-4-recipe-into-one-declaration-slo_burn_rate), and so is how to set it for a service with sustained low traffic.
- **Number of rules**: 12 per shape, against 4–6 for the other recipes with one severity.
- **With several clusters, each is judged on its own**: error rates and bad-event counts are computed per `da_cluster` (the cluster identity label), and the conditions must hold in the same cluster.
- **Maintenance stops the alerts, not the measurement**: error rates and bad-event counts are still recorded.
- **Severity deduplication**: both tiers carry the same `metric_group`, so when both fire, the critical mutes the warning's notifications.
- **Fewer notifications during a large outage**: both alerts carry the label `slo_burn="true"`, so Alertmanager can inhibit them. The platform does not enable this by default, because whether to go quiet during an outage is each team's decision:

    ```yaml
    inhibit_rules:
      - source_matchers:
          - alertname="MassExporterOutage"   # replace with the alert that stands for the overall outage
          - da_migrated=""
        target_matchers:
          - slo_burn="true"
    ```

    It blocks only notifications; the error budget is still measured. There is no `equal`, so it blocks these notifications for **every tenant**. Adding it to this repo's `try-local/alertmanager.yml` or the Alertmanager config under `k8s/` fails `tests/alertmanager-inhibit`: every inhibit rule in those two files must stay within one tenant.

## Loading the rules

`make configmap-assemble` runs `da-guard confd-split --custom-alert-rules configmap` and the rules go into the ConfigMap `prometheus-rules-custom-alerts`; the deployment details are in [GitOps deployment](../integration/gitops-deployment.en.md#split-the-configuration-without-init).

When the rules are not loaded, or were compiled from anything but the conf.d the exporter actually loads, and that lasts 15 minutes, `CustomAlertRulesNotLoaded` in the platform pack fires and names the shape and severity that have no rule. There are two cases it does not notice:

- It sees only the Prometheus that evaluates it: with rules split across clusters ([ADR-401](../adr/401-multi-cluster-deployment.en.md)), it does not notice an edge that did not load its part.
- With recording and alerting rules in two files, it does not notice that only the recording file was loaded.

## Implementation

| Term used here | Code |
|---|---|
| Judging an entry, the per-tenant cap | `components/threshold-exporter/app/pkg/config/custom_alert.go`, `recipe_kind.go` |
| The recipe contract file | `recipe_contract.json`, `recipe_contract.go` in the same directory |
| The compiler | `custom_alert_compile.go` in the same directory; the subcommand `cmd/da-guard/compile_custom_alerts.go`; the Python entry point `scripts/tools/dx/compile_custom_alerts.py` |
| tenant-api editing the YAML, blocking eol expansion | `components/tenant-api/internal/customalerts`; the endpoint is `internal/handler/tenant_custom_alerts.go` |
| Metric name hints | `components/tenant-api/internal/handler/discovery.go`, `internal/federation/fedpolicy/discovery.go` |
| The fire and no-fire tests of the rules | `tests/dx/test_custom_alerts_promtool.py`, `tests/rulepacks/rule-pack-custom-alerts_test.yaml` |
