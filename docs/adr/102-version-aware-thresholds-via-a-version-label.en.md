---
title: "ADR-102: Version-aware thresholds via a version label"
tags: [adr, threshold-exporter, rule-pack, alerting]
audience: [platform-engineers, contributors, sre]
version: v2.9.0
lang: en
---

# ADR-102: Version-aware thresholds via a version label

> **Language / 語言：** [中文](./102-version-aware-thresholds-via-a-version-label.md) | **English (Current)**

## Status

**Accepted** (2026-05-30)

## Decision in brief

**A tenant adds `{version="..."}` to a threshold key, and the alert compares each pod with the threshold for the version it actually runs; a version nobody declared keeps the threshold written without a version (called `default`).** The version comes from the pod's `app.kubernetes.io/version` label. Only `container_cpu` and `container_memory` of the kubernetes rule pack (a set of alerting rules the platform ships) support it today.

## Background

A rolling upgrade runs the old and the new version at the same time, and tenants often want a stricter threshold for the new one. With a single threshold, tightening it before the upgrade raises false alarms on the old version, and tightening it afterwards leaves the new version judged by the old standard for a while. Tenants need to commit a rule to config before it takes effect, have it take effect with the upgrade, and be able to answer "which version is running, and which threshold is it compared with" when investigating.

Two existing constraints shape the design: tenants only write numbers in YAML, never PromQL (Prometheus' query language); and `user_threshold`, the Prometheus metric threshold-exporter serves thresholds as, could already carry extra dimension labels.

The scheduled thresholds of [config-driven design](../design/config-driven.en.md) section 2.6 are a separate mechanism; one tenant can use both:

| | Scheduled threshold | Version-aware threshold |
|---|---|---|
| Switches on | A UTC time window, repeated daily | The metric's `version` label, not time |
| Typical use | Relaxed at night, 22:00–06:00 | A tighter CPU threshold once v2 is live |

## Decision

Versions are expressed as a `version` label on the threshold key; the rules compare per version, and an undeclared version falls back to default. An example first, then the details point by point.

### Example

Tenant config (v2 tightened to 60, every other version stays at 70):

```yaml
tenants:
  db-a:
    container_cpu: "70"
    container_cpu{version="v2"}: "60"
```

What `/metrics` of threshold-exporter (the component that turns tenant config into Prometheus metrics) serves:

```text
user_threshold{component="container",metric="cpu",severity="warning",tenant="db-a"} 70
user_threshold{component="container",metric="cpu",severity="warning",tenant="db-a",version="v2"} 60
```

The result for three pods:

| Pod's version | CPU usage | Threshold compared | Result |
|---|---|---|---|
| `v2` | 65% | 60 | Fires; the alert carries `version="v2"` |
| `v1` | 65% | 70 (falls back to default) | Does not fire |
| No version label | 75% | 70 (falls back to default) | Fires; the alert carries `version="default"` |

### 1. Per-version thresholds are a `version` dimension label, not a new schema

The switch happens by itself: once a pod is upgraded its metrics carry the new `version`, and the rule's join (pairing two sets of series by label) finds that version's threshold. During a rolling upgrade old and new pods run side by side, each compared with its own version's threshold. The tenant changes nothing at the moment of the upgrade.

- **It uses the existing dimension mechanism**: the exporter serves a series with the labels written on the threshold key. Which threshold may carry which dimension is decided by `dimensions` in the threshold registry (`rule-packs/threshold-registry.yaml`), which generates `dimensions:` in the root `_defaults.yaml`.
- **`{version="..."}` on a threshold that does not declare the dimension is not served**: the shared key verdict (`da-guard key-verdict`) reads it as `unread` (`dimension_undeclared`; `no_row` when it is written on a `_critical` key or the platform does not declare the threshold at all), and tenant-api refuses the write.
- **A version must match `^[a-z0-9][a-z0-9._-]*$`**: tenant-api refuses to write an empty string, upper case, a value with a space, or a regex match (`=~`). A literal `version="default"` is reserved for the fallback branch and is refused too.

*Trade-off*: without a new YAML block such as `versioned:`, the config parser every tenant goes through stays as it is; in return, one threshold's versions are spread over a few neighbouring keys.

### 2. What the rule pack does: attach the version, fall back to default, one rule per severity

CPU metrics from cAdvisor (the container metrics source built into the kubelet) carry no version. The kubernetes rule pack's recording rules (queries Prometheus computes ahead of time and stores as new series) join kube-state-metrics' `kube_pod_labels` to bring the pod's version label in as `version`; a pod without label data gets its row from `kube_pod_info`, without a version. Every aggregation after that keeps it. Then both the threshold side and the metric side fill an empty `version` with `default`:

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
      - record: tenant_version:alert_threshold:container_cpu
        expr: |
          label_replace(
            max by(tenant, version, severity) (
              user_threshold{component="container", metric="cpu"}
            ),
            "version", "default", "version", "^$"
          )
```

Each severity has one core rule, shaped "exact match, or fall back to default":

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
      - record: rule_pack_kubernetes:pod_container_high_cpu_warning:core
        expr: |
          (
            (
              tenant_version:pod_weakest_cpu_percent:vlabeled
              > on(tenant, version) group_left()
                tenant_version:alert_threshold:container_cpu{severity="warning"}
            )
            or
            (
              (
                tenant_version:pod_weakest_cpu_percent:vlabeled
                unless on(tenant, version)
                  tenant_version:alert_threshold:container_cpu{severity="warning"}
              )
              > on(tenant) group_left()
                tenant_version:alert_threshold:container_cpu{version="default", severity="warning"}
            )
          )
```

- **Falling back to default**: a tenant declares a version only where it needs a different threshold, and a new release never runs without one. `group_left()` keeps the metric's real version, so an alert that fell back still says which version it is.
- **One rule per severity**: with the severity fixed, the right-hand side has one row per (tenant, version). One rule for all severities would match several rows for the same version; the join becomes many-to-many and the whole rule fails to evaluate.
- **Maintenance ignores the version**: the alert appends `unless on(tenant) (user_state_filter{filter="maintenance"} == 1)` to the core rule, so a tenant in maintenance is silent for every version at once.

**Metadata is an annotation, never an alert label.** threshold-exporter serves a tenant's `runbook_url`, `owner` and `tier` as `tenant_metadata_info` (always 1). No rule pack brings those values into alert labels; annotations read them at evaluation time with one query template:

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
          runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
```

The reason is a stable alert identity: the exporter's replicas reload config on their own, so for a minute or two after a tenant changes its metadata they can serve different values. Joined into labels, the alert's labels would flip between the two and `for:` (how long the condition must hold before firing) would restart. In an annotation the worst case is showing one replica's value; a tenant without metadata shows an empty string and the alert still fires. `check_metadata_annotations.py` pins the form; details are in section 4.3 of the [HA design](../design/high-availability.en.md).

### 3. Deployment prerequisite: kube-state-metrics must expose pod labels

**kube-state-metrics must run with `--metric-labels-allowlist=pods=[app.kubernetes.io/version]`.** By default it sends no pod label at all. The two ways to get it wrong have the same effect but are detected differently:

- **Not set at all**: there is no `kube_pod_labels` row, so the pods come from `kube_pod_info`; none has a version and all are compared with `default`. Version thresholds have no effect, thresholds without a version work as usual.
- **Set, but without the version label**: same effect, but `kube_pod_labels` has data, so the runtime alert does not see it.

Three safeguards:

- **The runtime alert `VersionAwareThresholdInert`**: fires after 10 minutes when a tenant declares a CPU version threshold, its pods run, and that cluster has no `kube_pod_labels` at all.
- **The CI check `check_ksm_version_allowlist.py`**: every kube-state-metrics Deployment under the repo's `k8s/` must allowlist `app.kubernetes.io/version`; it covers the second case, which the runtime alert cannot see.
- **The deployment shipped in the repo already sets it** (`k8s/03-monitoring/deployment-kube-state-metrics.yaml`).

A tenant can check for itself with tenant-api's `GET /api/v1/tenants/{id}/versions`: which version thresholds are really served, which versions its pods run, and whether version data exists.

## Consequences and known limitations

- **A mistyped version silently falls back to default.** `v22` written for `v2` is a valid value and is served; no pod ever matches it. `/versions` lists such versions, which no pod runs, under `orphaned`.
- **Only `container_cpu` and `container_memory` are in scope.** Other rule packs' rules do not group by `version`. `container_cpu_throttle` already has rules of the same shape but declares no `version` dimension, so it always compares with `default`. To open it: add `dimensions: [version]` to it in the threshold registry, run `python3 scripts/tools/lint/check_threshold_registry.py --regen`, and remove its exception from `_KEPT_BUT_NOT_SERVED` in `tests/shared/test_dimension_registry.py`.
- **`VersionAwareThresholdInert` looks at CPU only.** When a tenant declares version thresholds for memory only, or nobody declares any, a kube-state-metrics missing the setting raises no such alert.
- **Truncation has a fixed order.** When a tenant exceeds `max_metrics_per_tenant` (the cap on its threshold rows), the exporter sorts before cutting: thresholds without a version come first and are kept first; versioned ones are cut from the lexicographic tail of their labels. Every scrape cuts the same rows, so alerts do not flicker.
- **Dashboards and queries must allow for `version`.** Once a tenant writes version keys, a `user_threshold` query without aggregation returns extra series carrying `version`.
- **Alerts carry no runbook_url, owner or tier label.** Alertmanager config that routes or inhibits by tenant uses `tenant`.

Tests that hold this behaviour: `tests/rulepacks/rule-pack-kubernetes_test.yaml` (pods without a version label use default), `tests/rulepacks/rule-pack-kubernetes-version-aware_test.yaml` (old and new versions side by side, and the fallback), `TestResolveAtWithStats_DeterministicTruncation` (fixed truncation).

## Alternatives considered

| Option | Why not |
|---|---|
| Thresholds with effective dates (`from`/`until`) | YAML collects dates long past, and time does not follow the actual progress of a gradual rollout |
| An API that writes the "current version" | A second source of state, briefly inconsistent when called mid-rollout; the version on the metric is the fact |
| Merging a threshold PR at upgrade time | A merge switches in an instant and cannot follow a gradual rollout; helm rollback does not revert the PR either |
| Filling values with `or on() vector(0)` | Affects downstream aggregation and raises false alarms on "alert when 0" rules; an empty `version` is filled with `default` instead |
| Joining metadata into alert labels | Would allow routing by owner or tier, but the alert identity flips and `for:` restarts while replicas disagree |

## Related

- [ADR-103: Notification-layer suppression](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) — deduplicating a warning/critical pair
- [ADR-201: `_defaults.yaml` inheritance](201-conf-d-defaults-are-inherited-level-by-level.en.md) — directory-tree inheritance of thresholds
- [ADR-105: Custom alert engine](105-custom-alert-engine.en.md) — custom-alert thresholds also travel as `user_threshold`, without a `version`
- [ADR-205: Unread keys judged by readers](205-keys-no-reader-reads-are-judged-by-measurement.en.md) — how `unread` is decided
- [Version-aware thresholds guide](../scenarios/version-aware-thresholds.en.md) — declaring, checking, and repairing kube-state-metrics
- [#423](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/423) — feature tracking
