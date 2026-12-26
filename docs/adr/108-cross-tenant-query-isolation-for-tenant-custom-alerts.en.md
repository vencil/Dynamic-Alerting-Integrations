---
title: "ADR-108: Cross-tenant query isolation for tenant custom alerts: neutralized at the compile-time boundary, evaluation-time ruler isolation deferred"
tags: [adr, threshold-exporter, custom-alerts, security, multi-tenant]
audience: [platform-engineers, security, sre]
version: v2.9.0
lang: en
---
# ADR-108: Cross-tenant query isolation for tenant custom alerts: neutralized at the compile-time boundary, evaluation-time ruler isolation deferred

> **Language / 語言：** **English (Current)** | [中文](./108-cross-tenant-query-isolation-for-tenant-custom-alerts.md)

## Status

**Accepted** (2026-07-05)

## Decision in brief

**A tenant's custom alert must not read another tenant's data. This is enforced at compile time, not at evaluation time.**

- **Compile time** is the step that turns the custom alerts a tenant declares (`_custom_alerts`) into Prometheus rules; **evaluation time** is the later step in which Prometheus queries data according to those rules.

## Background

The class of problem to prevent is this: when a tenant operator (ordinary write permission on their own tenant, no escalation needed) declares a custom alert, any unvalidated input that reaches the generated rules enters the trusted context in which Prometheus evaluates rules. That context can issue queries, so it can read **another tenant's** time series. Input that makes the rule file fail to load blocks rule updates while the old rules keep being evaluated (an availability risk).

The root fix is isolation at evaluation time: when the ruler queries, it sees only that tenant's data. That needs a point in the ruler's query path where a tenant scope can be injected, and Prometheus's own ruler evaluates directly in process and has no such point. The platform's Prometheus is a single replica running the unmodified upstream image. That leaves two choices: stop the input at the compile boundary outside the ruler, or replace the ruler.

## Decision

- The platform keeps one shared Prometheus and **vectorized rules**: one alert shape (a recipe plus its parameter combination) produces one set of rules no matter how many tenants declare it. The rules evaluate across all tenants, then match each tenant's own threshold through the `tenant` label (see [ADR-105](105-custom-alert-engine.en.md)).
- Every value a tenant fills in is validated **before** it is written into a rule. Only recipes the platform wrote can be chosen; name fields (metric, alert name, label names) are limited to a character set; enumerated fields to their enumeration; numbers to a format and a range. Selector values may not contain template characters, are escaped before being written, and cannot pin the labels the platform reserves. A value may not contain characters Prometheus refuses in a string literal (invalid UTF-8 and U+FFFD), and a `selectors_re` value must also compile as a regular expression in Prometheus. The labels and annotations produced may contain only template fragments the platform wrote itself.
- Moving isolation to evaluation time (a ruler whose query scope is per tenant) is **not done now**. It is re-evaluated when any one of four conditions holds; see "Conditions for re-evaluation" below.

### Example: a valid declaration and the rules it produces

Tenant `db-b` declares a custom alert in conf.d, filling in only the fields the platform defines and writing no PromQL:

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

The compiled rules contain no tenant id. The metric side reads every tenant that sends this metric and aggregates per tenant, then uses `and on(tenant)` to keep only the tenants for which threshold-exporter serves a threshold row (`user_threshold`) of this shape, so the number of recorded series follows the number of declarations, not the number of tenants sending the metric. The core rule then matches each tenant's threshold with `on(tenant)`. A tenant that does not declare this shape has no threshold series: the metric side does not record it, the core rule cannot match it, and it never fires:

```text {.quote src="rule-packs/recipes/examples/rule-pack-custom-alerts.yaml"}
      - record: custom:metric:threshold__mysql_global_status_threads_connected__gt__w5m__for1m
        expr: |-
          (
          max by(tenant, version, da_cluster) (
          label_replace(label_replace(max by(tenant, version, da_cluster) (mysql_global_status_threads_connected), "__version", "$1", "version", "(.*)"), "version", "default", "version", "^$")
          )
          )
          and on(tenant)
            user_threshold{component="custom", metric="mysql_global_status_threads_connected", recipe_id="threshold__mysql_global_status_threads_connected__gt__w5m__for1m"}
      - record: custom:threshold__mysql_global_status_threads_connected__gt__w5m__for1m:warning:core
        expr: |-
          (
            custom:metric:threshold__mysql_global_status_threads_connected__gt__w5m__for1m
            > on(tenant) group_left(name, mode)
              custom:threshold:threshold__mysql_global_status_threads_connected__gt__w5m__for1m{version="default", severity="warning"}
          )
          unless on(tenant)
          (user_state_filter{filter="maintenance"} == 1)
```

A series without a `version` counts as `default`. A tenant may serve both one without a version and one with `version="default"`, so the rows are first aggregated as served, their own `version` is kept in `__version` while the absent one is filled in, and the same aggregation then merges them: both count, and the filled-in labels never become equal, which would make the whole rule fail for every tenant.

If the same tenant writes PromQL into the metric field (`app_queue_depth{tenant="db-a"}`), or pins another tenant with a selector (`selectors: {tenant: db-a}`), that declaration is rejected and produces no rule, while its other declarations compile as usual. Compiling a config tree that contains both with `scripts/tools/dx/compile_custom_alerts.py` prints (excerpt, path shortened):

```text
  ⚠ tenant=db-b _custom_alerts[1] name='evil': rejected by the exporter, not compiled: selector label "tenant" is reserved and may not be pinned
  ⚠ tenant=db-b _custom_alerts[3] name='evil3': rejected by the exporter, not compiled: metric "app_queue_depth{tenant=\"db-a\"}" is not a bare metric name (^[a-zA-Z_][a-zA-Z0-9_]*$); label filtering must use selectors/selectors_re, never inline PromQL
✅ Compiled 1 shape(s) → …/pack.yaml
```

Written through tenant-api (`PUT /api/v1/tenants/{id}/custom-alerts`), the same declarations are refused before the write: HTTP 400, error code `INVALID_BODY`, with `violations` listing each refused declaration, and nothing is written.

## Decision details

### Stopping input at the compile boundary

The shared Prometheus and the vectorized rules stay. The interception sits on the synchronous write and generation paths, so injection is already impossible when the rules are produced:

- **One judgement, three entry points.** The validation logic is threshold-exporter's Go code (`components/threshold-exporter/app/pkg/config/custom_alert.go`); field enumerations, character sets and reserved labels are collected in the recipe contract file `components/threshold-exporter/app/pkg/config/recipe_contract.json`. tenant-api calls it before writing (`ValidateTenantCustomAlerts`; `PUT .../custom-alerts`, whole-tenant config writes and batch writes all pass through it). The exporter uses it when loading config to decide which declarations get threshold series; a rejected one is not served, logs one ERROR and counts in `da_custom_alert_parse_errors`. The compiler (`da-guard compile-custom-alerts`, run by `compile_custom_alerts.py`) produces rules only for declarations the exporter actually serves or that are switched off. So a declaration edited directly in conf.d, bypassing tenant-api, goes through the same judgement.
- **Only templates the platform wrote pass.** Before output, the compiler checks every rule's labels and annotations: anything other than `{{ $value | printf "%.Nf" }}`, `{{ $labels.X }}` and the fixed templates that read the metadata of the alert's own tenant — any other template action or a backtick — is a hard failure.
- **A contract file with missing fields refuses to start.** If the recipe contract file lacks the list of reserved labels or of forbidden template characters, or the list is empty, parsing fails and the program does not start; it does not degrade into "accept everything".
- **`promtool check rules` is the last line of defence, not the main one.** CI runs `promtool check rules` on the generated `rule-packs/recipes/examples/rule-pack-custom-alerts.yaml`; for a deployer's own conf.d, `da-guard` parses every rule with Prometheus' PromQL parser before it writes them. The main defence is the synchronous validation above; relying on asynchronous CI alone would leave an exposure window between write, compile and reload.
- **A selector value is confirmed loadable by Prometheus in the same judgement.** Two things: the value contains no character a PromQL string literal refuses (invalid UTF-8 and U+FFFD; when the JSON tenant-api receives itself contains invalid UTF-8, it is refused before decoding); and a `selectors_re` value compiles the way Prometheus loads a `=~` matcher (parsed with Perl syntax, then compiled with anchors at both ends). A declaration that fails is rejected like any other invalid field: tenant-api returns 400, the exporter does not serve it, the compiler skips it with a warning. This check exists for availability, not isolation: escaping already guarantees that a value cannot leave its string, but if a single selector in the rule pack fails to load, Prometheus's rule manager refuses every rule file of that load and keeps the previous rules, so no later rule change takes effect.

**The cost in platform features.** This restriction blocks nothing the platform needs today, but the cost is not zero: the platform's own annotations use one query function, reading the metadata of the alert's tenant (`runbook_url`, `owner`, `tier`) through a fixed template, and it is allowed because the allowlist compares that template character by character. To add a new query to custom-alert templates, the platform has to change the allowlist and its tests, through code review. This is a deliberate trade-off. Prometheus has no server switch that turns off template query functions, so "never let unvalidated tenant input reach a template that can call a query" is the only form that can be achieved.

**Per-cluster evaluation.** When one tenant runs in several clusters ([ADR-401](401-multi-cluster-deployment.en.md)), the metric-side aggregation keeps the cluster label `da_cluster`, so the same tenant's series from two clusters are neither merged nor matched with each other; thresholds and maintenance flags are still matched per tenant. The absence recipe is the exception: it is judged for the whole tenant. `da_cluster` is a reserved label too, and a tenant cannot pin it with a selector: pinning it would not break isolation, but in deployments where each cluster evaluates rules itself, series do not carry this label and the alert would silently never fire.

### Evaluation-time isolation and vectorization are mutually exclusive for shared rules

Vectorization runs one rule over the whole TSDB and splits by the `tenant` label with `on(tenant) group_left` only **after** evaluation; tenant identity lives in the data. Evaluation-time isolation is the opposite: other tenants' series are removed **before** matching, the shared match degrades into each tenant against itself, rules have to be evaluated once per tenant, and the rule count grows with the number of tenants again (the cost vectorization deliberately removes; see ADR-105). The platform's existing rule packs also rely heavily on this cross-tenant matching (hundreds of `on(tenant…)`).

Putting only tenant custom alerts into a per-tenant isolated ruler while the platform rule packs stay vectorized does not escape it either: that part still needs a separate ruler that queries over HTTP, so the structural cost is paid all the same, only for fewer rules. This hybrid changes where the cost lands, not whether there is one.

### Evaluation-time isolation is not built ahead of need, but the direction is set

The main situation that would need evaluation-time isolation is tenants being able to write queries beyond the fixed recipes (raw PromQL or a restricted query language). Whether that capability enters the roadmap is uncertain, so it is not built ahead. The direction is set first: if it is done later, it is done together with a ruler migration. If the platform moves to a separate ruler that queries over HTTP, put a label proxy in front of it (the platform already has one); if it moves to Mimir/Cortex, use their native per-tenant evaluation.

## Conditions for re-evaluation

Evaluation-time isolation is re-evaluated when any one of these holds. The first has the largest effect once it holds, but whether it happens depends on an uncertain roadmap; the second and third are things the platform itself can see or control and are more likely to come first.

| Condition | Explanation |
|---|---|
| **Tenants gain new query expressiveness** | When tenants can write queries beyond "fixed recipe + validated parameters", boundary validation can no longer guarantee "valid declaration → PromQL that does not cross tenants". Raw PromQL needs evaluation-time isolation in practice; a restricted query language does not necessarily, since a compiler that can fully and safely rewrite the syntax tree may still hold the line at compile time. So this condition means "re-evaluate the isolation problem", not "switch to evaluation-time isolation". |
| **The same class of defect appears again within the current model** | Within the current fixed-recipe model, with compile-time validation in place, another unvalidated input is found reaching the evaluation context. Once is a bug, twice is a pattern, and that would support a structural boundary in the ruler. |
| **The platform migrates its alerting backend for another reason** | Moving to Mimir/Cortex/Thanos Ruler for multi-cluster, ruler high availability or long-term storage brings a per-tenant point or an HTTP query path with it; the trade-off between vectorization and isolation must be decided deliberately in that migration, not patched in afterwards. |
| **Compliance or a customer requires provable ruler-layer isolation** | Boundary validation is a mitigation, not proof of isolation; a hard compliance requirement flips the cost-benefit. |

**Deployments that bring their own Prometheus/Thanos are outside the scope of evaluation-time isolation.** They load the same vectorized rule packs into their own Thanos Ruler and see every tenant through Thanos Querier (see the [BYO Prometheus integration guide](../integration/byo-prometheus-integration.en.md)). They have no per-tenant ruler isolation either, and rely on compile-time validation in the same way. No decision above about evaluation-time isolation covers them.

## Consequences and known limitations

- **What gets easier**: a cross-tenant read goes from "input penetrates to the rule" to "stopped at the compile boundary"; the platform keeps vectorization, where the rule count grows with the number of shapes, with no architecture change.
- **New tenant input is not protected automatically.** This is boundary-shaped protection and covers only the input currently under validation. Any new tenant-controllable input (one more label field, one more numeric parameter) that reaches rule generation needs its own validation. The itemized list of protected input stays in the code comments at the validation points and in the recipe contract file and is not enumerated in this public document: listing it publicly hands out a map of the attack surface, and directly usable bypass details are left out for the same reason.
- **A tenant can name any metric.** The metric field is limited only by character set, not to "metrics that belong to this tenant". Isolation comes from matching: a rule fires only for series carrying that tenant's `tenant` label. The scrape config puts the `tenant` label on the series; when infrastructure metrics such as those of cAdvisor, kubelet and kube-state-metrics lack it, the rule derives it from `namespace`; a series with neither label (such as the node-level `kube_node_status_condition`) matches no tenant and never fires (see [ADR-402](402-tenant-mapping-topologies.en.md)). If the scrape config labels wrongly, this isolation is wrong with it.
- **The maintenance flag is per tenant.** When one tenant runs in several clusters, turning on maintenance blocks its custom alerts in every cluster.

Held by these tests:

| Behaviour | Test |
|---|---|
| Declarations with PromQL in the metric field, a selector pinning a reserved label (including `tenant` and `da_cluster`) and the like are rejected | `TestCustomAlert_ValidationNegatives` in `components/threshold-exporter/app/pkg/config/custom_alert_test.go` |
| Output labels and annotations contain only platform templates | `TestAssertTemplateSafe` in `custom_alert_compile_test.go` |
| Every label the rules aggregate or match tenant metrics on is a reserved label | `TestCompiledAggregationKeysOnTenantMetricsAreReserved` in `custom_alert_compile_test.go` |
| Each recipe aggregates and matches per cluster | `TestCompiledRulesKeepTheClusterPerRecipe` and `TestSloCorePairsItsWindowsPerCluster` in `custom_alert_compile_test.go` |
| Whether a selector value passes agrees with the Prometheus parser's verdict on the emitted selector; values that cannot load are refused at all three entry points | `TestSelectorValues_MatchPrometheusParser` and `TestSelectorRegex_ExporterAndCompilerRefuse` in `custom_alert_selector_value_test.go`; tenant-api's `TestPutCustomAlerts_UnloadableSelectorValueRejected400` |
| A contract file missing the reserved-label or forbidden-character list refuses to start | `TestParseRecipeContract_FailsClosed` in `recipe_contract_test.go` |
| tenant-api answers an invalid declaration with 400 and the violations, and writes nothing | `TestPutCustomAlerts_InvalidRecipe400WithViolations` in `components/tenant-api/internal/handler/tenant_custom_alerts_test.go` |

The rejection of selector values containing template characters (`rejectTemplateMetachars`) has no direct unit test at present; the output-side template check stops the same class of result.

## Alternatives considered

| Aspect | Switch to a ruler that evaluates per tenant | Label proxy on the ruler's query path | Compile-time boundary validation (chosen) |
|---|---|---|---|
| Closes cross-tenant reads at the root | Yes (the evaluation context is narrowed) | Yes (the tenant condition is forced onto ruler queries) | Not a root fix, but removes the input that can inject |
| Compatible with vectorization | No, rule count grows with tenants | No, needs per-tenant rules | Yes, unchanged |
| Requires leaving Prometheus itself | Yes (Mimir/Cortex, or sharding per tenant) | Yes (a separate ruler that queries over HTTP) | No |
| New components and operational load | Very high (replaces the alerting backend) | High (a separate ruler plus proxy wiring, backend unchanged) | Low (validation plus one CI check) |
| Effect on existing platform rule packs | High (shared evaluation is affected throughout) | Medium to high (same assumption) | None |
| Time to close this class of injection | Quarters | Quarters | Days |

The first two cost the same in vectorization; they differ in platform. Switching the ruler means switching the whole alerting backend, while the label proxy adds only a separate ruler and reuses the proxy the platform already has, an order less operational load.

The core trade-off: evaluation-time isolation buys real isolation and also covers future recipe features that might bring queries back, at the price of the platform's most important scaling property (with many tenants, the rule count grows only with the number of shapes). Compile-time validation closes the injecting input at near-zero cost and without touching the architecture; its weakness is generality (each new input needs its own validation). The problem is input injection, not something inherent in the architecture, so compile-time validation is enough to close it; the generality of evaluation-time isolation is bought when a feature that needs it is actually about to ship.

## Related

- [ADR-105](105-custom-alert-engine.en.md) — custom alerts and vectorized compilation
- [ADR-401](401-multi-cluster-deployment.en.md) — one tenant running in several clusters
- [ADR-105](105-custom-alert-engine.en.md) §11 — the SLO burn rate recipe, which does not widen tenant query expressiveness
- [BYO Prometheus integration guide](../integration/byo-prometheus-integration.en.md)
- [#1013](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1013) — full architecture evaluation of evaluation-time isolation (topologies, in-depth analysis of each approach, integration cost)
