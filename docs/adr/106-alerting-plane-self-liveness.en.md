---
title: "ADR-106: Alerting-Plane Self-Liveness — Detecting When the Alerting System Itself Dies"
tags: [adr, alerting, observability, prometheus, alertmanager, gitops]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: en
---

# ADR-106: Alerting-Plane Self-Liveness — Detecting When the Alerting System Itself Dies

> **Language / 語言：** [中文](./106-alerting-plane-self-liveness.md) | **English (Current)**

## Status

**Accepted** (2026-06-14)

## Decision in brief

The platform keeps sending an always-firing heartbeat alert to a monitor outside the platform, which pages a human when the beat stops arriving; the operator supplies the monitor and its URL, and until they are set this protection does not exist. Environments that cannot reach the outside are polled at their health endpoints from outside the cluster. High availability and large-scale storage are left to the operator; the platform does not build them in.

## Background

A monitoring system cannot monitor itself. The platform ships one Prometheus and one Alertmanager, and every platform self-monitoring alert is evaluated by that Prometheus; when it or Alertmanager dies, none of those alerts fire. The screen is quiet and looks fine, but the whole alerting chain has stopped.

The existing HA design covers only the data plane (threshold-exporter runs two replicas and the rules deduplicate with `max by(tenant)`, see [High Availability](../design/high-availability.en.md)). A tenant can watch its own metrics with an `absence` rule (see [A metric disappears](../integration/custom-alert-patterns.en.md#a-metric-disappears)), but cannot fix a dead platform Prometheus and should not be paged for it. This ADR covers the liveness of the monitoring plane itself, from the platform operator's perspective.

## Decision

1. **A liveness heartbeat goes outside the platform.** An always-firing alert, `Watchdog`, travels a dedicated route placed first in the tree and reaches a heartbeat monitor outside the platform at a fixed cadence; the external monitor pages a human when an expected beat does not arrive.
2. **Air-gapped environments are polled from outside the cluster.**
3. **High availability (HA) and large-scale storage are the operator's job.**

What the operator sets up, how to pick the TTL, and the silence and inhibition no-go zones are in the [Operator Guide](../integration/alerting-plane-self-liveness.en.md).

### Example: the heartbeat's rule, route and receiver

The rule: the expression is always true, so the alert is always firing.

```yaml {.quote src="rule-packs/rule-pack-platform.yaml"}
      - alert: Watchdog
        expr: vector(1)
        labels:
          severity: none
        annotations:
          summary: "Alerting pipeline heartbeat — if this stops reaching the external monitor, Prometheus/Alertmanager is down"
```

The Alertmanager config: `Watchdog` is the first entry in `routes`, with its own grouping and cadence, and `continue: false` stops matching there; the receiver reads the heartbeat URL from a mounted Secret.

```yaml {.quote src="k8s/03-monitoring/configmap-alertmanager.yaml"}
route:
  group_by: ["alertname", "tenant"]
# ...
  routes:
# ...
    - matchers:
        - alertname="Watchdog"
        - da_migrated=""
      group_by: ["alertname"]
      group_wait: 0s
      group_interval: 1m
      repeat_interval: 3m
      receiver: "watchdog-heartbeat"
      continue: false
# ...
receivers:
# ...
  - name: "watchdog-heartbeat"
# ...
    webhook_configs:
      - url_file: /etc/alertmanager/secrets/watchdog-heartbeat/watchdog-heartbeat-url
        send_resolved: false
```

The result: `promtool test rules tests/rulepacks/platform-watchdog_test.yaml` asserts that `Watchdog` is firing at minute 0 and at minute 30, with `severity: none` as its only label, and needs no input series. Alertmanager sends the first beat at once (`group_wait: 0s`) and resends every 3 minutes (`repeat_interval: 3m`). The external monitor has a 5-minute timeout: if Prometheus dies, Alertmanager dies, or the signal cannot leave the cluster (firewall, certificate), nothing arrives within 5 minutes and the external monitor pages a human.

### 1. A liveness heartbeat goes outside the platform

An alert that always fires, and whose stopping is the signal, is what the industry calls a *Watchdog*; monitoring that trips when the signal stops is a dead-man's switch.

**The receiver must be outside the platform.** A receiver in the same cluster or network as Prometheus dies with it.

**The route must come first.** Alertmanager matches routes top-down, and a broader earlier route with `continue: false` (the isolation route for tenant custom alerts, for example) would take `Watchdog` first. Every time the route generator (`da-tools generate-routes`) produces a config, it removes every `Watchdog` route and puts exactly one back in first place. The route groups by `[alertname]` instead of inheriting the root's `[alertname, tenant]`, so grouping does not disturb the cadence; `da_migrated=""` keeps same-named legacy-rule alerts moved over by `da-tools migrate` off this route.

**Silences and inhibition must not stop the heartbeat.** A beat that has entered the first route can still be dropped before sending, by a silence (the wildcard silence applied during a major incident to stem an alert storm) or by `inhibit_rules` (for example, a cluster-down alert suppressing all routine alerts), and the outside then falsely alarms "platform dead". Alertmanager has no setting that exempts an alert from inhibition, and `severity: none` only keeps it out of inhibitions that target a severity, so two constraints are used instead:

- **Inhibition rules are checked by the route generator.** When it assembles the final config, it refuses to produce output if all the `target_matchers` of some `inhibit_rules` entry match `Watchdog` as Alertmanager receives it. The labels matched against are `alertname="Watchdog"` and `severity="none"`; in addition, Prometheus adds its external labels to every alert, and the value of the cluster label `da_cluster` cannot be known from the config, so any matcher on it is judged to match: an inhibition that targets a cluster by `da_cluster` alone is rejected too and needs an extra `alertname!="Watchdog"`. For example, `target_matchers: ['severity=~".*"']` gets:

  ```text
  ADR-106 invariant violated: inhibit rule(s) would suppress the always-firing Watchdog heartbeat (inhibit_rules[0] target=['severity=~".*"']). No inhibit_rules target_matchers may match alertname="Watchdog" — the heartbeat must always reach the external dead-man's-switch. Remove or narrow the rule (see the alerting-plane self-liveness runbook).
  ```

- **Silences are constrained by an operator rule.** No silence may target `alertname="Watchdog"`, and a wildcard silence must explicitly exclude it. Nothing checks this mechanically.

**The external timeout must be longer than the resend interval**, to absorb network latency and the delay when rule evaluation falls behind under heavy load. With `repeat_interval: 3m`, 5 minutes is recommended, plus a grace period for the first beat so a platform restart does not raise a false alarm.

**The heartbeat URL is configuration, not a hard dependency.** The URL embeds a token and is not written into the ConfigMap: the receiver reads the mounted Secret through `url_file` at send time, so rotation needs no Alertmanager reload. The Secret ships with a placeholder; while sends fail, `AlertmanagerWebhookNotificationsFailing` fires to tell the operator to configure it. The route generator also checks whether the `watchdog-heartbeat` receiver is wired to any notifier: if not, it prints a warning; when the config is assembled on the operator's own base (`--base-config`, or the cluster's config on `--apply`) and `--strict` is given, it becomes an error with exit code 1. To send to two external monitors, add several `webhook_configs` to this receiver rather than splitting the route: the generator puts back only one, and in a hand-written config a second route is cut off by the first one's `continue: false`.

### 2. Air-gapped environments: poll the health endpoints from outside the cluster

A fully air-gapped environment (a financial intranet, a factory edge) cannot send a heartbeat out; instead, an upper-layer network monitoring system outside the cluster periodically probes `/-/ready` and `/-/healthy` on Prometheus and Alertmanager. This is not a Kubernetes readiness / liveness probe: that only restarts the Pod or takes it out of the Service, sends no alert outside, and cannot help when the network is cut or the whole node dies.

### 3. HA and large-scale storage are the operator's job

The platform does not build multi-replica Prometheus / Alertmanager or large-scale time-series storage into the product. The platform owns only rules and authorization and stays neutral about the storage backend, so the same rules run on any compatible backend; a production operator is expected to bring their own highly available monitoring stack; the shipped sample deployment stays single-replica, as a demonstration.

### How the remaining platform alerts reach a person

The route above covers only `Watchdog`; the remaining platform self-monitoring alerts use existing mechanisms:

- Every one except `Watchdog` carries `alert_source: platform`, so platform alerts with no tenant label can be selected by a positive condition; `Watchdog` deliberately does not carry it, so the heartbeat is not pulled into a second delivery path (`TestPlatformAlertSourceContract` checks both directions).
- By default nothing is delivered: they land in the root `default` receiver, which has no notifier. To receive them, the operator uses `_routing_enforced` (the platform-wide enforced route) matching `alert_source="platform"`, see [The platform's own alerts](../integration/alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts).

## Consequences and known limitations

- **One rule plus one route, with no new component**, closes the "the alerting system died and nobody knew" blind spot without conflicting with the customer's storage backend.
- **The external heartbeat is a dependency the operator supplies.** While the Secret holds the placeholder there is no heartbeat protection; the fallback for air-gapped environments is external polling of the health endpoints.
- **`AlertmanagerWebhookNotificationsFailing` does not distinguish receivers.** Its expression filters only on `integration="webhook"`, so any tenant's broken webhook also fires it. It is set to `warning` with `for: 15m`.
- **The heartbeat proves only that the engine is alive, not that rule evaluation is correct.** When the compile pipeline for tenant custom alerts or an exporter quietly breaks, `Watchdog` does not see it; that is the runtime canary's job (see "Not done yet").
- **The inhibition check has three gaps.** It covers only configs the route generator assembles, so hand edits to `alertmanager.yml` are not checked; the generator does not know external labels the customer adds besides `da_cluster` (for example `region`), so an inhibition that targets by such a label alone passes, yet suppresses that cluster's heartbeat once live; silences have no mechanical check at all.
- **An outage in the single-replica sample deployment needs manual recovery.**

Supporting checks:

- **pint**: CI runs the `alerts/template` check on every rule pack source (the platform rule pack included), catching "an aggregation drops a label the alert template uses, so the alert never fires"; the config is in `.pint.hcl`.
- **Backend compatibility**: on every PR all promtool test data runs through VictoriaMetrics' `vmalert-tool unittest`, and a difference not registered in `tests/rulepacks/vm_deviation_catalog.yaml` fails; comparisons against a real backend also run when the version pin changes and nightly, see [backend-compat-baseline.md](../internal/backend-compat-baseline.md).
- **Synthetic-probe interop**: an alert carrying `component="synthetic-probe"` always lands in `synthetic-receiver` with `continue: false` (except legacy-rule alerts moved over by `da-tools migrate`), so a customer can verify end-to-end delivery with their own prober without paging anyone, see [The platform's own alerts](../integration/alerting-plane-self-liveness.en.md#4-check-the-notification-path-with-your-own-synthetic-probe).

## Alternatives considered

- **A self-hosted heartbeat monitor that dies with the platform**: in the same cluster or network it dies with it. To self-host, it must sit in a genuinely independent cluster or machine.
- **Using the existing log pipeline as the heartbeat source**: the log store does not evaluate alerts, so this means building another stack; and it sits inside the platform, so it is not an external anchor.
- **`promql-compliance-tester` for backend compatibility**: it runs a fixed, generic PromQL suite and cannot verify the expressions the platform itself compiles (`and on()`, `group_left`, `max by` and so on).
- **The canary as a CI gate**: it overlaps heavily with the existing absence tests, the label contract and the routing tests; CI has no exporter, so the series must be synthesized, and what is verified shrinks to the test data itself.

## Not done yet, each with its trigger

| Item | What | Trigger |
|---|---|---|
| Resident deployment of the runtime canary | A permanent fake tenant plus an always-firing dead-man's switch (`CustomAlertPipelineCanaryDown`) catching the silent death of an exporter or the compile pipeline that `Watchdog` cannot see; the design is in "How the runtime canary would work" below | Before a major rewrite of rule compilation or multi-tenant routing; or after the first production "alert evaluation silently failed" incident |
| A platform-built end-to-end synthetic probe | The platform itself emits a synthetic alert through Prometheus → Alertmanager → outside; the interop surface is usually enough | A "rule evaluation silently failed" incident still occurs after the heartbeat and the canary are live |
| Temporal extrapolation on the backend | Whether `predict_linear` extrapolates correctly on the customer's backend; dense test data cannot show it | No set trigger; still open |

The axis of the trade-off: customers mostly already run a mature monitoring product, and the product being replaced sets the bar for how far to go. So the design and a runnable example needed at evaluation time (cheap) come first, and resident components (expensive) wait for their trigger; capabilities the customer already has are reached through interop, not rebuilt.

### How the runtime canary would work

**What it closes.** A tenant's custom alert fires only after a whole chain works: the conf.d declaration → the exporter serving the threshold → Prometheus scraping it → the compiled rule being loaded and evaluated. `Watchdog` is `vector(1)` and does not go through that chain. A rule that is not loaded is reported by `CustomAlertRulesNotLoaded` (see the [custom alert specification](../design/custom-alerts.en.md#loading-the-rules)). But when a live exporter stops serving custom thresholds, or the metric scrape breaks, the only symptom is "no alerts", which looks the same as everything being healthy. That is the part the canary covers.

**The approach.** Reserve a fake tenant and declare, the same way a real tenant does, an alert that is always true: the platform constantly emits `canary_pipeline_heartbeat` with the value 1, and the threshold is 0. `mode: silent` keeps it from notifying anyone.

```yaml {.quote src="tests/rulepacks/runtime-canary-recipe/platform-canary.yaml"}
tenants:
  platform-canary:
    _custom_alerts:
    - {recipe: threshold, name: pipeline_heartbeat, metric: canary_pipeline_heartbeat, op: ">", window: 5m, threshold: "0:warning", mode: silent}
```

A hand-written platform rule fires once that alert's recording rule has been gone for 5 minutes:

```yaml {.quote src="tests/rulepacks/runtime-canary.meta.rules.yaml"}
  - alert: CustomAlertPipelineCanaryDown
    expr: absent(custom:threshold__canary_pipeline_heartbeat__gt__w5m__for1m:warning:core{tenant="platform-canary"})
    for: 5m
```

**Two design choices:**

- **The declaration goes in conf.d, not straight into a rule.** A rule written directly bypasses the exporter and the compiler, so the canary would keep firing when they break.
- **It watches the recording rule, not `ALERTS`.** A silent tenant also has `CustomRecipeSilent`, which looks only at the threshold. Matching `ALERTS` by tenant would be satisfied by it, and a lost heartbeat metric would go unnoticed. Nor is `absent()` multiplied by a metric such as `up` to gain labels: when that metric disappears in the same failure, the alert would not fire.

**What it cannot see.** When the rules as a whole fail to load, the canary and the rule watching it disappear together. The same happens when Prometheus stops entirely, which the external timeout for `Watchdog` detects.

**What a permanent deployment still needs:**

- A source that constantly emits `canary_pipeline_heartbeat`. The preferred one is the exporter itself, which adds no component.
- Someone receiving `CustomAlertPipelineCanaryDown`, and cover from the inhibition check. Today that check protects only `Watchdog`; a rule such as "suppress every critical alert when the cluster is down" would suppress this one too.
- The reserved tenant kept out of maintenance mode (its recording rule would disappear and trigger a false alert) and out of quotas.

**What can be verified today.** `promtool test rules tests/rulepacks/runtime-canary_test.yaml` checks three things: the canary fires while the heartbeat is present; another tenant on the same rule with an extreme value does not affect the canary's row; and `CustomAlertPipelineCanaryDown` fires after the exporter stops serving the threshold. CI runs it every time, on rules produced by the real compiler.

## Related

- [The platform's own alerts](../integration/alerting-plane-self-liveness.en.md) — heartbeat setup, TTL, silence and inhibition no-go zones, troubleshooting
- [High Availability](../design/high-availability.en.md) — data-plane HA (complementary)
- [The platform's own alerts](../integration/alerting-plane-self-liveness.en.md#4-check-the-notification-path-with-your-own-synthetic-probe)
- Implementation: the rule is in `rule-packs/rule-pack-platform.yaml`; the route and receiver are generated by `scripts/tools/ops/_grar_routes.py` and assembled by `scripts/tools/ops/_grar_render.py`, and the inhibition check is in `scripts/tools/ops/_grar_validate.py`; the shipped Alertmanager config is `k8s/03-monitoring/configmap-alertmanager.yaml`, and the placeholder Secret is `k8s/03-monitoring/secret-watchdog-heartbeat.yaml`
