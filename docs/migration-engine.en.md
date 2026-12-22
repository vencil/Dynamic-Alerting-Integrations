---
title: "AST Migration Engine Architecture"
tags: [migration, ast-engine]
audience: [platform-engineer, devops]
version: v2.9.0
lang: en
---
# AST Migration Engine Architecture

> **Language / 語言：** **English (Current)** | [中文](migration-engine.md)

> Related docs: [Migration Guide](migration-guide.md) · [Architecture](architecture-and-design.en.md)

---

## Architecture: keep as written, inject on the parse tree

```mermaid
flowchart LR
    A["One tenant's legacy rule file"] --> B["da-read prometheus-rules<br/>(Prometheus' rule loader)"]
    B --> C["da-read promql-shape<br/>(each expression as a parse tree)"]
    C --> D["Pick the injection per selector<br/>(pin_form)"]
    D -->|"any selects no single tenant"| H["rc 2, each listed, nothing written"]
    D --> E["da-read promql-pin<br/>inject matchers on the parse tree"]
    E --> F["lint_custom_rules<br/>(self-lint)"]
    F -->|"ERROR"| H
    F -->|"✅"| G["migrated rule file + mapping + report"]

    style G fill:#c8e6c9,stroke:#2e7d32
    style H fill:#ffcdd2,stroke:#c62828
```

`da-tools migrate` (`migrate_rule.py`, [#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)) does not convert rules: each rule's expr semantics, `for`, labels, annotations and alertname are kept as written. It does three things — injects tenant isolation into every selector; adds the `tenant: <tenant>` label, and `da_migrated: "true"` on alerts (the series' own `component` is kept), and the `owner` and `expiry` annotations; and appends an expiry companion alert `MigratedRulesExpiring` (`vector(time()) > <expiry − 14 days>`, which reads no metric; it carries no `da_migrated`, so it routes as the tenant's other alerts and arrives in the shadow period too). ⚠️ Breaking ([#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)): it used to write `component: migrated`.

Expressions are read only by Prometheus' own parser (`da-read`, the same code as the deployed Prometheus), never by scanning text. The injection is done on Prometheus' parse tree too (`da-read promql-pin`), the approach of prom-label-proxy and the Prometheus Operator's `enforcedNamespaceLabel`; each expr in the rule file is the injected expression as Prometheus prints it.

## Injection

The metric a selector reads decides (`_lib_metric_sources.pin_form`, the platform's one answer):

| Metric | Injected |
|--------|----------|
| A metric whose series carry `tenant` (including customer metrics whose source the platform does not know) | `tenant="<tenant>"` |
| kube-state-metrics series of a namespaced object (for example `kube_pod_*`), and cAdvisor's and the kubelet's infrastructure series (`container_*`, `kubelet_*`): they name the tenant by `namespace` and carry no `tenant` | `namespace="<tenant>", tenant=""` |
| kube-state-metrics series of a cluster-scoped object (for example `kube_node_*`), kube-state-metrics' own series (`kube_state_metrics_*`), Prometheus' / Alertmanager's own series, series every scrape target yields (for example `up`, `go_*`), an alert's own series (`ALERTS`) | refused: no injection selects one tenant; this is a platform-level rule |

A `tenant` / `namespace` matcher already in the expression that is not the equality above is refused; so is a selector that names no metric by equality (which series it reads is not known).

## What Is Migrated

- **Recording rules**: recording rules of the same file that the migrated alerts read (transitively) are migrated too, with a `tenant` label, renamed `migrated:<tenant>:<original name>` (the tenant's `-` written `_`), and every migrated rule reading them is rewritten with the new name — the migrated rule file is loaded on the same Prometheus as the legacy rules, and under the same name legacy alerts would read the migrated record's series, or two rules would write one set of series; reading a record the file does not define is refused (migrate it with the file that defines it); a record no migrated alert reads is not migrated and is listed in the report.
- **Platform-rule facts**: every alert is migrated. Alerts of the platform Rule Packs (those the threshold registry declares) that read the same raw metric (directly or through recording rules) are listed in the report as facts: the threshold key each compares against, that key's platform default or "no platform default, silent until the tenant sets it", or "compares against no threshold". None is a reason not to migrate — a platform alert reading the same metric does not cover the tenant's alert (its key may have no default, its condition may differ), and an alert left unmigrated is invisible to shadow comparison. After cutover, both enabled means both send; to stop one, delete the migrated rule, or set the threshold key the platform alert compares against to disable (a platform alert comparing against no threshold has no key to set) ([#4481](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4481)).
- **Multi-cluster**: a `by(...)` / `on(...)` in the original expression that names `tenant`, `instance`, `pod`, `namespace` or `node` without `da_cluster`, or a `without(...)` / `ignoring(...)` that names `da_cluster`, is flagged in the report: on a Prometheus holding several clusters' data it pairs or merges same-named series of different clusters, for a human to confirm. The tool only detects, never rewrites: whether to add `da_cluster` depends on whether both sides of the match carry the label, which the parse tree cannot tell ([ADR-004](adr/004-federation-central-exporter-first.en.md)).

## Refusals and Self-Lint

If any rule is refused — a selector that selects no single tenant, a conflicting matcher, a record read from outside the file, a record whose new name is already taken, a vector operation whose matching the migrated record's added `tenant` would change, a `tenant` / `da_migrated` label already written with another value, `owner` / `expiry` written as labels, an `owner` / `expiry` annotation that differs from the flag, an `--owner` holding `{{` (annotations are templates), an alert whose expression keeps `da_migrated` (a matcher, `by` / `on` / `group_left`, or `label_replace` / `label_join` / `count_values` writing it), an alert or group named like the expiry companion — every reason is listed, exit 2, and no file is written. There is no fallback: falling back to the original expression would ship a rule with no tenant scope.

Before writing, the tool runs `lint_custom_rules` on its own output (tenant isolation, owner / expiry governance; `--policy` overrides the policy); any ERROR is likewise exit 2 with nothing written; WARNs go in the report. Only migrated alerts may write `da_migrated`: any other tenant rule writing it is a lint ERROR.

## Outputs and Load Point

Under `-o` (all YAML in the dot-prefixed `.migration/`, which conf.d readers skip whole):

- `.migration/migrated/<tenant>/rules.yml` — the migrated rule file. ⛔ It is loaded by **the customer's Prometheus that scrapes the raw metrics**: a single Prometheus, or the edge in a federation setup (namespace-only kube-state-metrics series are not federated to central, so loaded centrally those rules never fire). It is not mounted in the reference stack's projected volume, the same as [ADR-008](adr/008-operator-native-integration-path.en.md)'s custom alerts.
- `.migration/mapping/<tenant>.yaml` — per rule its group, alert or record, and the instant selectors before (`legacy`) and after (`pinned`) injection; a record also carries `migrated_record` (its new name), and the expiry alert carries `added: true`. The shadow comparison reads this file: [`validate`](cli-reference.en.md#validate) takes it through `--mapping`, first counts the series of every `legacy` / `pinned` selector pair, then compares the sets of alerts the legacy side and the `da_migrated="true"` side fire ([#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227); an `added: true` alert is not compared). ⚠️ The v2.9.0 image's validate is still the numeric comparison reading the old `prefix-mapping.yaml`, not this file. <!-- image-caveat: v2.9.0 -->
- `migration-report-<tenant>.txt` — the migration report (one per tenant). With no rule to migrate only the report is printed and nothing is written; if `-o` still holds that tenant's rule file or mapping from an earlier run, a `[WARN]` names them.

**Cutover**: `da_migrated="true"` alerts first go to a name-only shadow receiver in Alertmanager; once the tenant sets `_routing_migrated: active` they follow the tenant's other alerts ([`generate-routes`](cli-reference.en.md#generate-routes)). The other platform routes (Watchdog, custom isolation, synthetic probe, sentinel sink) exclude `da_migrated`, and so does the source of every inhibit rule the generator writes or the repo's own base ships: a migrated alert is not taken by those routes and mutes nothing through those rules. An inhibit rule you wrote in your own base without the gate is refused under `--strict` (exit code 1); without `--strict` it is kept after a WARN and can still mute. The cost: after cutover a migrated alert with `component=custom` does not go through the custom isolation, and a migrated critical does not dedup the platform's warning (the other direction is kept) ([#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)). After the shadow comparison, a human decides on promotion to platform rules or recipes.

Full flags and exit codes: [`cli-reference.en.md#migrate`](cli-reference.en.md#migrate).

---

> This document was extracted from [`architecture-and-design.en.md`](architecture-and-design.en.md).

## Related Resources

| Resource | Relevance |
|----------|-----------|
| ["AST 遷移引擎架構"](./migration-engine.md) | ⭐⭐⭐ |
| ["Migration Guide — From Traditional Monitoring to Dynamic Alerting Platform"] | ⭐⭐ |
| ["Shadow Monitoring SRE SOP"] | ⭐⭐ |
| ["da-tools CLI Reference"] | ⭐⭐ |
| ["GitOps Deployment Guide"] | ⭐⭐ |
| ["Grafana Dashboard Guide"] | ⭐⭐ |
