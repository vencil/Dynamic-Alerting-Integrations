---
title: "Grafana Dashboard Guide"
tags: [monitoring, grafana, dashboard, operations]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: en
---

# Grafana Dashboard Guide

> **Language / 語言：** **English (Current)** | [中文](./grafana-dashboards.md)

> **v2.9.0** | Audience: Platform Engineers, SREs, DevOps
>
> Related docs: [Architecture] · [Troubleshooting] · [Shadow Monitoring SOP]

This document introduces the six Grafana Dashboards provided by the Dynamic Alerting platform, with guidance on deployment, usage, and troubleshooting.

## Overview

Dynamic Alerting provides six operations-oriented Dashboards:

| Name | Purpose | Audience |
|------|---------|----------|
| **Dynamic Alerting — Platform Overview** | Platform health, tenant state, threshold distribution | Platform Engineer / NOC |
| **Fleet Threshold Distribution** | Cross-tenant threshold **value** distribution + statistical outlier detection (platform-governance view) | Platform Engineer / SRE |
| **Shadow Monitoring Progress** | Old vs. new recording rule convergence during migration | SRE / Migration Lead |
| **Federation Revocation Reconciler** | Federation revocation un-revoke detection (ADR-406) health + chaos-4 scenario view | Platform Engineer / SRE / Security |
| **Federation Audit — Tenant Federation** | Federation data-plane audit: request rate / rejection layering / per-tenant share (ADR-404) | Platform Engineer / SRE |
| **Tenant Log Query — Federation** | Tenant log-query plane: query rate / P95 latency / rejection rate (ADR-405, victorialogs mode) | Platform Engineer / SRE |

### Built-in vs. Operator-Selected Import (positioning)

The shipped Grafana (`k8s/03-monitoring/`) deliberately uses **selective embed**: only **two** dashboards are embedded in `configmap-grafana.yaml` and mounted into the provisioning directory by `deployment-grafana.yaml`, so they **auto-provision** on platform apply (built-in); the remaining five in this catalog are imported by the operator on demand (each chapter's Method A: UI import / Method B: `da-tools grafana-import` sidecar).

| Delivery | Dashboard | Rationale |
|----------|-----------|-----------|
| **Built-in (auto-provision)** | **MariaDB Overview** (uid `mariadb-overview`; exists only as a ConfigMap embed with no standalone JSON, hence not listed in this catalog) | Showcase first screen: the first thing you see after platform apply is the health of the monitored database (up / connections / QPS / InnoDB buffer pool) — also where the try-local one-click experience's alert red light lands |
| **Built-in (auto-provision)** | **Federation Revocation Reconciler** (Dashboard 4 in this doc, Method C) | Security-alert observation surface: the seven platform alerts for un-revoke detection ([ADR-406](./adr/406-detecting-a-silently-undone-federation-token-revocation.md)) ship with the platform, so the matching field view must exist the moment the pager fires — it must not depend on an operator remembering a manual import |
| **Operator-selected (Method A / B)** | The remaining five: Dashboard 1 (Platform Overview), 2 (Shadow Monitoring), 3 (Fleet Threshold Distribution), 5 (Federation Audit), 6 (Tenant Log Query) | Adopt as needed: Shadow only matters during a migration (removed after cutover), the Fleet governance view has limited value at low tenant counts, and Dashboards 5/6 only have data when the corresponding federation plane is enabled; many environments also attach their own Grafana rather than the shipped one — embedding everything by default would only produce no-data blank boards |

---

## Dashboard 1: Dynamic Alerting — Platform Overview

### Deployment

#### Method A: Grafana UI Import

1. Grafana sidebar → **Dashboards** → **New** → **Import**
2. Upload JSON file: `k8s/03-monitoring/dynamic-alerting-overview.json`
3. Select Prometheus datasource, click **Import**

#### Method B: ConfigMap Sidecar Auto-deployment

```bash
# Use grafana-import tool to automatically create ConfigMap and label it
da-tools grafana-import \
  --dashboard k8s/03-monitoring/dynamic-alerting-overview.json \
  --name grafana-dashboard-overview --namespace monitoring
```

The sidecar will automatically detect the `grafana_dashboard=1` label and mount the ConfigMap to Grafana's provisioning directory.

### Panel Quick Reference (Stat Panels)

threshold-exporter runs several replicas and the platform's Prometheus scrapes every pod ([#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)), so every `user_*` series arrives once per replica, differing only in `instance`/`pod`. Each panel collapses the replicas with `max without(instance, pod)` before counting, so the numbers are tenant configuration counts, not multiplied by the replica count.


| # | Panel | PromQL | Normal | Troubleshooting |
|---|-------|--------|--------|-----------------|
| 1 | Active Tenants | `count(count by(tenant) (user_threshold))` | Non-zero | Sudden drop→check config or reload |
| 2 | Total Thresholds | `count(max without(instance, pod) (user_threshold))` | Stable non-zero | Drop>10%→check exporter/scrape |
| 3 | Warning/Critical | `count(max without(instance, pod) (user_threshold{severity="warning\|critical"}))` | Critical 20-40% | Critical>50%→check Rule Pack |
| 4 | Silent Mode | `count(max without(instance, pod) (user_silent_mode)) or vector(0)` | 0 or planned maintenance | Unexpected>0→check `_silent_mode` |
| 5 | Maintenance Mode | `count(max without(instance, pod) (user_state_filter{filter="maintenance"}))` | 0 or planned maintenance | Unexpected>0→check `_state_maintenance` |
| 6 | Dedup Enabled | `count(max without(instance, pod) (user_severity_dedup{mode="enable"})) or vector(0)` | Most tenants (on by default) | Lower than expected→check `_severity_dedup`; a tenant set to `disable` sends no series, so disabled tenants cannot be counted from this metric |

---

#### 7-8. Tenant State Overview (Table) + Thresholds by Component (BarChart)

- **Tenant State Overview**: Aggregated tenant view showing threshold counts and operational states (silent/maintenance/dedup). Click columns to sort and locate anomalies.
- **Thresholds by Component**: `count by(component) (max without(instance, pod) (user_threshold))` — Distribution across component types, reflecting infrastructure composition.

---

#### 9-10. Thresholds per Tenant (BarChart) + Active State Filters (Table)

- **Thresholds per Tenant**: `count by(tenant) (max without(instance, pod) (user_threshold))` — Threshold count per tenant. Turns red near 500 limit (Cardinality Guard). See [Architecture §2](./architecture-and-design.en.md#2-core-design-config-driven-architecture).
- **Active State Filters**: `max without(instance, pod) (user_state_filter)` — Detailed list of active state filters (maintenance, crashloop, etc.), typically empty except during planned maintenance.

---

#### 11. Threshold Changes (1h) (TimeSeries)

`sum by(tenant) (changes(user_threshold[10m]))` — Threshold changes per tenant in past hour. Spikes after config push are normal; frequent spikes (every few minutes) indicate repeated ConfigMap edits.

---

### Usage Tips

1. **Time Range:** Default is `now-1h`. Click top-right time selector to switch to 6h, 24h, 7d, etc.

2. **No Data issues:** If panel shows empty or "No Data", verify:
   - Prometheus datasource connection (Grafana → Configuration → Data sources)
   - Metrics exist in Prometheus (query `user_threshold` in Prometheus UI)

3. **Export data:** Click panel top-right menu → Download → CSV for reports.

---

## Dashboard 2: Shadow Monitoring Progress

### Deployment

#### Method A: Grafana UI Import

1. Grafana sidebar → **Dashboards** → **New** → **Import**
2. Upload JSON file: `k8s/03-monitoring/shadow-monitoring-dashboard.json`
3. Select Prometheus datasource, click **Import**

#### Method B: ConfigMap Sidecar Auto-deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/shadow-monitoring-dashboard.json \
  --name grafana-dashboard-shadow --namespace monitoring
```

### Panel Reference

This dashboard tracks old vs. new recording rule convergence during shadow monitoring migration. Can be safely removed after cutover.

#### 1. Shadow Rules Active (Stat)

**PromQL:** `count({migration_status="shadow"}) or vector(0)`

**Meaning:** Count of recording rule metric series tagged with `migration_status=shadow`.

**Normal state:** Pre-migration non-zero (old rules), shadow non-zero (coexisting), post-cutover 0.

**Anomaly:** Still > 0 after cutover → Check old rules not deleted; expected shadow rules but 0 → Verify `migration_status: shadow` label. See [SOP].

**Related docs:** See [Shadow Monitoring SOP]

---

#### 2. Per-Tenant Shadow Status (Table)

**PromQL:** `count by(tenant) ({migration_status="shadow"})` (instant query)

**Meaning:** Shadow rule count per tenant. Verify all participating tenants have shadow rules deployed.

**Normal state:** During migration each tenant > 0, pre-cutover all non-empty.

**Anomaly:** Tenant 0 or missing → Shadow rules not deployed; expected tenant absent → Check config custom rule.

---

#### 3. Inhibited Shadow Alerts (Stat)

**PromQL combination:**
- `count(ALERTS{migration_status="shadow", alertstate="pending"}) or vector(0)` → Pending
- `count(ALERTS{migration_status="shadow", alertstate="firing"}) or vector(0)` → Firing

**Meaning:** Shadow alerts suppressed by Alertmanager inhibit. During shadow period, inhibit rules suppress old rule alerts (prevent duplicate notifications).

**Normal state:** > 0 during shadow period (old alerts suppressed).

**Anomaly:** 0 during shadow → Check inhibit rule config; Pending > Firing → alert awaiting evaluation cycles, typically OK.

**Related config:** See [Shadow Monitoring Cutover]

---

#### 4. Old vs New Metric Comparison (TimeSeries)

**PromQL:**
- `$old_metric{tenant=~"$tenant"}`
- `$new_metric{tenant=~"$tenant"}`

**Meaning:** Side-by-side comparison of old and new recording rule outputs over time. Converging lines indicate successful migration.

**How to use:**

1. Configure top Template Variables:
   - **Tenant:** Select tenants to check (multi-select)
   - **Old Metric:** Enter old metric name, e.g., `mysql_global_status_threads_connected`
   - **New Metric:** Enter new metric name, e.g., `tenant:custom_mysql_global_status_threads_connected:max`

2. Interpret the graph:
   - Lines overlap → Perfect match (green light, ready to cutover)
   - Lines close with consistent trend → Possible sample rate or aggregation difference (evaluate acceptability)
   - Lines diverged or inverted → Migration logic broken (red flag, needs fixing)

**Normal state:** Lines overlap or track closely, difference < 5%.

**Anomaly:** Lines diverged or inverted → Check new rule PromQL; line breaks suddenly → Exporter or scrape job failed. See generic checklist.

---

#### 5. Delta Trend |old - new| (TimeSeries)

**PromQL:** `abs($old_metric{tenant=~"$tenant"} - $new_metric{tenant=~"$tenant"})`

**Meaning:** Absolute difference between old and new metrics. Should trend toward 0. Color-coded:
- Green (delta < 0.01): Negligible error, converged
- Yellow (0.01 ≤ delta < 0.1): Acceptable range
- Red (delta ≥ 0.1): Significant difference, needs review

**Normal state:** Smooth decline trending to 0 (green line).

**Anomaly:** Persistently red (delta > 0.1) → New rule PromQL wrong; sudden spike → Exporter data quality degraded. Green ≥ 24h safe to cutover; red persistent needs fix. See [Cutover Decision].

**Related docs:** See [Shadow Monitoring Cutover Decision Criteria]

---

### Template Variables

To modify variable definitions (e.g., add tenant or change metric names), click Dashboard top-left ⚙️ (Settings) → **Variables**.

| Variable | Type | Purpose |
|----------|------|---------|
| `tenant` | Query (multi-select) | Dynamically extract tenant list from `{migration_status="shadow"}` |
| `old_metric` | Textbox | Enter old metric name manually |
| `new_metric` | Textbox | Enter new metric name manually |
| `DS_PROMETHEUS` | Datasource (Prometheus) | Prometheus datasource |

---

### Usage Tips

1. **Multi-tenant comparison:** Select multiple tenants to simultaneously view convergence progress.

2. **Time range:** Default is `now-7d`. Adjust for longer period to view entire shadow phase trend.

3. **Refresh frequency:** Top-right menu can set auto-refresh (default off). Recommend 30s or 1m during shadow phase for real-time monitoring.

4. **Save checkpoint:** Before cutover, screenshot or click Dashboard menu → **Share** → copy URL.

---

## Dashboard 3: Fleet Threshold Distribution

> **File:** `k8s/03-monitoring/fleet-threshold-distribution.json` · **uid:** `fleet-threshold-distribution` · **Source:** [#655](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/655) ([#659](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/659) last-mile activation epic)

### Motivation

threshold-exporter already exports every tenant's threshold as a queryable series `user_threshold{tenant, metric, component, severity}` (the value *is* the threshold), but the platform never had a **cross-tenant governance view** to consume it. This dashboard upgrades "alerting host" into active "**platform governance / SRE advisory**": for a given `(metric, severity)`, see at a glance which tenants sit far from the fleet consensus — set too strict (→ alert fatigue) or too loose (→ under-protected).

> **Why compare per `(metric, severity)`?** Threshold scales differ wildly across metrics/severities (latency ms vs CPU % vs connection counts; warning vs critical). Mixing them in one chart is meaningless → the `$metric` / `$severity` / `$component` template variables pin every comparison to a single scale.

### Deployment

#### Method A: Grafana UI Import

1. Grafana left nav → **Dashboards** → **New** → **Import**
2. Upload JSON file: `k8s/03-monitoring/fleet-threshold-distribution.json`
3. Select the Prometheus datasource, click **Import**

#### Method B: ConfigMap Sidecar Auto-deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/fleet-threshold-distribution.json \
  --name grafana-dashboard-fleet-threshold --namespace monitoring
```

### Panel Quick Reference

| Region | Panel | Description |
|--------|-------|-------------|
| Top row | **Tenants (sample adequacy) / P50 / P95 / IQR / Tukey fences / Outliers** | Population snapshot for the `(metric, severity)`: tenant sample adequacy (❌/⚠/✓), median, P95, interquartile range, outlier fences, outlier count (✓ 0 / ⚠ ≥1). Symbol meanings in the accessibility note below |
| Mid left | **Threshold value distribution (Histogram)** | Distribution of every tenant's current threshold — reveals the bimodality or long tail the average hides. The tallest bar is usually the platform default |
| Mid right | **Fleet quantile band over time (P5/P50/P95)** | Drift of the distribution over time. A widening band = growing cross-tenant disagreement; a P50 creeping up over weeks = the "**threshold rot**" signal (a tenant loosened during an incident and never tightened back) |
| Bottom left | **All tenants — value & deviation** (Table) | Every tenant's current value + signed deviation from the median, sorted — context inventory |
| Bottom right | **⚠️ Statistical outliers** (Table) | Only tenants beyond the 1.5×IQR fence (with `side=high/low`) — the action list. Empty when healthy |

> **Readable without colour (accessibility):** the top-row "sample adequacy" and "Outliers" panels don't rely on colour alone — each pairs a **symbol + text**: sample adequacy `❌ Sparse (<4)` / `⚠ Marginal (4-7)` / `✓ Adequate (>=8)`, Outliers `✓ 0` / `⚠ ≥1`. Red-green-colourblind operators can still read the severity — colour is reinforcement only, never the sole channel. (Per WCAG 1.4.1; an a11y golden in `tests/dx/test_fleet_threshold_dashboard.py` pins "every colour tier has a symbol" against regression.)

### Reading Outliers (industry best practice)

- **Use Tukey 1.5×IQR fences, not a fixed "outside P95".** A fixed P95 cut always flags ~5% of tenants (even when the fleet is healthy); Tukey fences (`P75 + 1.5·IQR` / `P25 − 1.5·IQR`) flag only **genuine** statistical outliers — the table is empty when the population is healthy.
- **Use robust statistics (median / IQR), not mean / stddev.** Outliers themselves corrupt the mean and standard deviation; the median and interquartile range are insensitive to them — exactly the quantities a fleet-governance view should use.
- **Direction is intentionally not hardcoded.** `side=high` (larger value) means "more permissive → under-protected" when the rule is `metric > threshold`; but if a metric's rule is `<` (e.g. free memory, success rate) the meaning inverts. The dashboard shows both tails and assumes no direction for you — confirm against the rule pack (tenant-agnostic discipline: don't bake per-metric semantics in).

### ⚠️ Reliability: two regimes where Tukey outlier detection degenerates

Tukey fences need a distribution with **genuine spread** to work. Two common regimes break them — when that happens the **outlier table is only a statistical hint, not the final word**, so read the distribution chart and deviation table below instead. The top-row **Tenant sample adequacy** tier (❌/⚠/✓) is what warns you:

- **Degeneration 1 — most tenants share one value (mode-heavy, the common case).** When most tenants sit on the platform default, the default fills the median region → IQR = 0 → the fence collapses to the median → **every customizer is flagged** (measured: 40 default + 10 customizers → all 10 flagged). The outlier table is noisy here; **use the "All tenants — value & deviation" table** (sorted by deviation magnitude) + the histogram instead — both are robust to mode-heavy data and are the primary view.
- **Degeneration 2 — small sample.** At low tenant counts (red/yellow Tenants panel) it is unreliable in both directions — it can **miss a real extreme** (N=3 `[50,60,2000]` flags nothing) and **over-flag a trivial deviation** (N=4 `[50,50,50,51]` flags the 51). At low N trust the histogram and raw values over the outlier flag.

> Both degeneration boundaries are pinned by goldens in `tests/dx/test_fleet_threshold_dashboard.py` (pin known limits) so any future change to the behaviour is a conscious decision, not silent drift. A more robust relative-deviation method (e.g. `> k×median`) is deferred — adopt it only if the outlier table proves too noisy in practice.

### ⚠️ Known blind spot: disabled thresholds are invisible

The **disable** state (`mysql_connection_usage_percent: "disable"`) is `continue`d at resolve time and emits **no `user_threshold` series at all** (the "absent = disabled" convention, see `components/threshold-exporter/app/pkg/config/resolve.go`). So the **most exposed tenants — the ones that turned alerting off — are completely invisible here**. This dashboard answers "are the tenants that *did* set a threshold setting it sensibly", not "who isn't monitoring at all". The latter needs a different signal (e.g. comparing `count by(tenant)(user_threshold)` against the tenant roster).

### Hand-off to the Recommender (#656)

This dashboard is the **passive** governance view — use the distribution data to judge whether the real Day-2 pain is fatigue or under-protection *before* committing to further investment. The top-row **P50 (median)** gives the fleet's "consensus center" for this threshold (a robust statistic); the [threshold recommender](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/656) likewise leans on robust percentiles when it proactively suggests, but **over different data** — the recommender computes P50/P95/P99 of a tenant's *observed metric* history, whereas this chart computes the distribution of *every tenant's configured threshold*. The two are complementary: this chart's outlier table is the manual precursor to the recommender's "suggest tightening/loosening to ~X" push.

---

## Dashboard 4: Federation Revocation Reconciler

> **File:** `k8s/03-monitoring/federation-revocation-dashboard.json` · **uid:** `federation-revocation` · **Source:** [#1002](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1002) ([ADR-406](./adr/406-detecting-a-silently-undone-federation-token-revocation.md) §偵測主體 / [#924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/924))

### Motivation

The [ADR-406](./adr/406-detecting-a-silently-undone-federation-token-revocation.md) federation-reconciler (`_federation_revocation_reconciler.py`) periodically reconciles the off-store revocation event log against the live revoked set to detect **un-revokes** (a write-capable attacker silently dropping a not-yet-expired revocation), and exposes eleven **platform-global, zero-label** metrics on `/metrics` (job=`federation-reconciler`, port 9099). Those metrics previously had only alerts consuming them, no operational view. This dashboard is that **field view** — it lays out the [runbook](internal/federation-revocation-reconciler-runbook.md)'s five chaos-validation scenarios on one page, with panel thresholds **aligned 1:1 to the seven platform alerts** (see the mapping below) so the dashboard and the pager agree on what is bad.

> **Why no `$tenant` variable?** All eleven metrics are platform-global with no tenant label (un-revoke detection is a platform-level control, not per-tenant) — so this dashboard neither needs nor has a tenant dropdown.

### Deployment

#### Method A: Grafana UI Import

1. Grafana left nav → **Dashboards** → **New** → **Import**
2. Upload JSON file: `k8s/03-monitoring/federation-revocation-dashboard.json`
3. Select the Prometheus datasource, click **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/federation-revocation-dashboard.json \
  --name grafana-dashboard-federation-revocation --namespace monitoring
```

#### Method C: Built-in (shipped with Grafana)

This dashboard is **baked into the shipped Grafana**: the JSON is also embedded in `k8s/03-monitoring/configmap-grafana.yaml` (data key `federation-revocation-dashboard.json`) and mounted into the provisioning directory by `deployment-grafana.yaml`, so it appears automatically on platform apply with no manual import. The standalone file is the SOT; a drift-guard in `tests/dx/test_federation_revocation_dashboard.py` pins the embedded copy identical to it.

### Panel Quick Reference

| Region | Panel | PromQL (key part) | Normal | Anomaly |
|--------|-------|-------------------|--------|---------|
| Top row | **Tamper status** | `federation_revocation_tamper_suspected` | ✓ Clean (0) = clean, but a live all-clear **only when Reconciler freshness is green**; on a fail-closed/stale pass it holds its last value, so read it together with freshness | 🔴 Tamper (>0) = suspected un-revoke |
| Top row | **Reconciler freshness** | `time() - ..._last_reconcile_timestamp_seconds` | ✓ Fresh (<1800s) | 🔴 Stale (≥1800s) = detection is blind |
| Top row | **Evidence channel** | `federation_revocation_channel_up` | ✓ Evidence flowing (1) = the channel is live, which is what makes a clean Tamper status mean anything | 🔴 Channel dead (0) = the evidence path is severed and detection is reporting all-clear over an empty feed |
| Top row | **Gateway fail-open** | `federation_gateway_revocation_load_errors` | ✓ OK (0) | 🟡 Fail-open (>0) = the list cannot be read and the previous set is kept: revocations issued since are not in force; a cold-started worker enforces none |
| Top row | **Coverage integrity** | `federation_revocation_events_dropped` | ✓ Intact (0) | 🟡 Schema drift (>0) = coverage eroded |
| Second row | **Revoked-set contract — file** | `federation_revocation_live_set_rejected_lines` | ✓ Conforming (0) | 🔴 Set not loading (>0) = the gateway is refusing the whole revoked set, so **every revocation issued since is unenforced**; Tamper status will **not** show it (that compares against the FILE, which does contain the newer revocations) |
| Second row | **Revoked-set reload — gateway** | `federation_gateway_revoked_set_reload_rejected` | ✓ Loading (0) | 🔴 Reload refused (>0) = the gateway's own record of refusing; ⛔ **cold start**: a pod whose FIRST load hit the violation has no revoked set at all (fail-open posture). Observes a **different plane** from the cell to its left (the two ends read different kubelet projections of the same ConfigMap), so either can be non-zero alone |
| Second row | **Revoked-set — MISSING** | `federation_gateway_revoked_set_missing` | ✓ Present (0) | 🔴 Absent — file gone (>0) = the file is **gone**. What the gateway enforces meanwhile follows `revokedSet.onMissing` ([#996](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/996)): under the default `keep`, a worker that had loaded a set keeps it (frozen, like the two cells to its left); a worker that never loaded one (the pod started into the missing file), or any worker under `allow`, holds **nothing**, so every revoked token is honoured until its TTL; under `deny` such a worker answers 503. The second half of the gateway's warning names which. Causes: the delete/unmount of the projected key named in ADR-406 §相鄰破口, or a namespace mismatch ([#1313](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1313) — a ConfigMap is namespace-scoped, so the volume only resolves one in the gateway's **own** namespace). ⚠️ **Two producers since [#1316](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1316)**: the Envoy container (request-path — an idle gateway never reports) and the `federation-store-preflight` init-container (**once per pod start**, and its message names the namespace to fix). The preflight's contribution is a single sample, so this panel — and the alert — can fall back to 0 while the mount is still wrong |
| Row 1 | **Reconciler staleness / error rate / events checked** | staleness (with 1800 line), `rate(...reconcile_errors_total[5m])`, `..._events_checked` | staleness sawtooths near 0, error rate flat 0 | staleness climbing + error rate >0 = fail-closed |
| Row 2 | **Events dropped / erosion ratio** | `..._events_dropped`, `dropped / clamp_min(checked + dropped, 1)` | both 0 | >0 = schema-drift; ratio uses `clamp_min` to avoid 0/0=NaN |
| Row 3 | **Gateway read failures** | `federation_gateway_revocation_load_errors` (with >0 line) | flat 0 | >0 = the list cannot be read (previous set kept); oscillation near the `for:2m` boundary = beat-frequency |
| Row 4 | **Suspected un-revokes (headline)** | `federation_revocation_tamper_suspected` (large, with >0 line) | flat 0 | **any** excursion >0 = critical security event (latched since #1238; it need not be sustained) |
| Row 5 | **Heartbeat canary — 30m window liveness** | `..._channel_up` (0/1) + `..._heartbeats_seen` | channel_up flat 1, heartbeats_seen around 5-6 | heartbeats_seen decaying to 0 with channel_up dropping to 0 = the evidence channel is severed; a **cliff to 0** usually means a producer-side event rename or a Vector selector change |

> **Readable without colour (accessibility):** all nine stat panels (five top-row + the two #1235 second-row panels and the #1236 missing-set panel + the erosion ratio) don't rely on colour alone — every colour tier pairs a **symbol + text** (✓ / 🔴 / 🟡). Per WCAG 1.4.1; an a11y golden in `tests/dx/test_federation_revocation_dashboard.py` pins "every colour tier has a symbol" against regression.

### Chaos-5 Scenario Mapping

This dashboard is the field view for the five scenarios in the [runbook](internal/federation-revocation-reconciler-runbook.md)'s "pre-GA chaos validation":

| Scenario | Primary metric | Healthy | Anomaly |
|----------|---------------|---------|---------|
| **fail-open** | `gateway_revocation_load_errors` | 0 | >0 (fires at `for:2m`) |
| **fail-closed** | `reconcile_errors_total`↑ and `last_reconcile_timestamp` frozen | staleness ≈ 0 | staleness > 1800 |
| **schema-drift** | `events_dropped` (+ erosion ratio) | 0 | >0 (visible, not silent) |
| **beat-frequency (拍頻)** | `gateway_load_errors` oscillation at the `for:2m` boundary | no flap | repeated in/out of firing at the boundary → tune `for:` or interval |
| **evidence-channel severance** ([#1234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1234)) | `channel_up` + `heartbeats_seen` | 1 / around 5-6 | 0 / 0 (fires at `for:15m`) = detection has **no input**; ⛔ validate the reverse too: blocking VictoriaLogs egress must leave `channel_up` at its previous value and fire only `ReconcileStale` |

### Alignment with Alerts

Panel thresholds follow the revocation alerts (`FederationRevocation*` / `FederationGateway*Revo*`) in [rule-pack-platform.yaml](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/rule-pack-platform.yaml) (the platform pack source; the deployed `configmap-rules-platform.yaml` is generated from it); nothing tests the two against each other, so thresholds, `for` and severity are whatever the rules file says. ⛔ What separates these alerts is **what the enforcement plane still holds**: `FederationGatewayRevocationLoadFailure` (unreadable) and `FederationRevocationLiveSetRejected` / `FederationGatewayRevokedSetReloadRejected` (read and refused) are the same posture — the previous revoked set stays in force, nothing extra is let through, but **every revocation issued since is unenforced** (the refused pair uses `for: 10m` = one 300s reconcile interval plus an equal margin; the condition is persistent, so a long window costs nothing). The exception is a cold start: a worker whose first load fails has no previous set and enforces an empty one. `FederationGatewayRevokedSetMissing` is the only one that EMPTIES the enforcement plane: the file is gone, so every revoked token is honoured until its TTL — critical rather than `LoadFailure`'s warning, because the exposure is active rather than frozen (#1236). IR steps are in the [runbook](internal/federation-revocation-reconciler-runbook.md).

⛔ **Since #1238, "the panel and the pager use the same values" holds for the THRESHOLD only, no longer for the firing semantics — a green board while the pager is red is expected, not a contradiction.** `TamperSuspected` / `RevokedSetReloadRejected` / `RevokedSetMissing` are now **latched** (`max_over_time(...[1h]) > 0`): the panels graph the **raw gauge, i.e. the current state**, which returns to 0 on the very next reconcile pass (300s), while the alert asks whether it was **ever** non-zero in the last hour and therefore keeps firing for up to an hour after the gauge clears. Their `for:` values are no longer filters either (under a latch a single sample already satisfies them), only latency. **On call, a clean board is NOT sufficient grounds to dismiss the page** — read the alert's own ACTIVE SINCE and the matching runbook section instead. The reason all three gauges are recomputed per pass, so a bounded event cannot outlast its own `for:`, is in [ADR-406 §鎖存告警](adr/406-detecting-a-silently-undone-federation-token-revocation.md).

---

## Dashboard 5: Federation Audit — Tenant Federation

> **File:** `k8s/03-monitoring/federation-audit-dashboard.json` · **uid:** `federation-audit` · **Source:** [#511](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/511) ([ADR-404](./adr/404-tenants-pull-their-own-metrics-back.md) federation data-plane audit)

### Motivation

The audit view of the tenant federation ([ADR-404](./adr/404-tenants-pull-their-own-metrics-back.md)) data plane. Every panel derives from **a single** counter: `tenant_federation_requests_total{tenant, status}`, emitted by the audit-metrics sidecar (Vector) in `helm/federation-gateway` from the Envoy audit access log. The six status enum values use fixed colours across the whole dashboard (`ok` green / `client_aborted` blue / `rate_limited` yellow / `auth_failed` orange / `bad_request` light orange / `backend_error` red), so panels can be cross-read directly. No template variables; default time range `now-6h`.

### Deployment

#### Method A: Grafana UI Import

1. Grafana left nav → **Dashboards** → **New** → **Import**
2. Upload JSON file: `k8s/03-monitoring/federation-audit-dashboard.json`
3. Select the Prometheus datasource, click **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/federation-audit-dashboard.json \
  --name grafana-dashboard-federation-audit --namespace monitoring
```

### Panel Quick Reference

| Region | Panel | PromQL (key part) | Reading |
|--------|-------|-------------------|---------|
| Top row | **Federation Requests /s (5m)** (Stat) | `sum(rate(tenant_federation_requests_total[5m]))` | Total federation request rate across all tenants |
| Top row | **Rejection Rate (5m)** (Stat) | rate of the three rejected statuses (`rate_limited\|auth_failed\|bad_request`) ÷ total rate (`clamp_min` guards divide-by-zero) | Platform rejection rate; **deliberately excludes `client_aborted`** (a client cancelling its own query is not a platform rejection) and `backend_error` (a platform fault, see Backend Errors); counts the same statuses as the `FederationRejectionRateAnomaly` alert (test-enforced), but the alert is per tenant over 10m; yellow ≥20%, red ≥50% |
| Top row | **Active Federation Tenants** (Stat) | `count(count by(tenant) (tenant_federation_requests_total)) or vector(0)` | Distinct tenants that have sent at least one federation request |
| Top row | **Backend Errors /s (5m)** (Stat) | `sum(rate(...{status="backend_error"}[5m]))` | Storage-backend 5xx — **a platform fault, not a tenant rejection**; red ≥0.05 req/s |
| Row 1 | **Request Rate by Status** (TimeSeries, stacked) | `sum by(status) (rate(...[5m]))` | Traffic composition stacked by status enum |
| Row 1 | **Requests by Status (1h)** (PieChart, donut) | `sum by(status) (increase(...[1h]))` | Share per status over the last hour |
| Row 2 | **3-Layer Rejection Rate** (TimeSeries) | three series: `status="rate_limited"` / `status=~"auth_failed\|bad_request"` / `status="backend_error"` | Which layer rejects (ADR-404 §三層資源防護): gateway rate-limit (429) → auth / request rejected (4xx) → storage backend error (5xx) |
| Row 2 | **Requests per Tenant (5m rate)** (BarChart, horizontal) | `sum by(tenant) (rate(...[5m]))` | Watch for one tenant dominating the gateway |
| Row 3 | **Per-Tenant Request Breakdown** (Table, paginated) | `sum by(tenant, status) (rate(...[10m]))` (instant) | One row per tenant × status |

---

## Dashboard 6: Tenant Log Query — Federation

> **File:** `k8s/03-monitoring/tenant-log-query-dashboard.json` · **uid:** `tenant-log-query` · **Source:** [#609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/609) ([ADR-405](./adr/405-tenants-query-their-own-logs-on-the-platform.md) tenant log-query plane)

### Motivation

The observability view of the tenant log-query plane ([ADR-405](./adr/405-tenants-query-their-own-logs-on-the-platform.md); when the federation-gateway runs in **victorialogs mode**). Both source metrics are emitted by the audit-metrics sidecar (Vector) in `helm/federation-gateway` from the Envoy audit access log:

- `tenant_log_query_requests_total{account_id, project_id, status}` (counter) — query volume and outcome
- `tenant_log_query_duration_ms` (histogram) — query latency

The tenant axis is `account_id` (the **verified VictoriaLogs partition key**, ≥1000); `project_id` is always 0 under the current platform-operational projection (hidden in the breakdown table). No template variables; default time range `now-6h`.

### Deployment

#### Method A: Grafana UI Import

1. Grafana left nav → **Dashboards** → **New** → **Import**
2. Upload JSON file: `k8s/03-monitoring/tenant-log-query-dashboard.json`
3. Select the Prometheus datasource, click **Import**

#### Method B: ConfigMap Sidecar Auto-Deployment

```bash
da-tools grafana-import \
  --dashboard k8s/03-monitoring/tenant-log-query-dashboard.json \
  --name grafana-dashboard-tenant-log-query --namespace monitoring
```

### Panel Quick Reference

| Region | Panel | PromQL (key part) | Reading |
|--------|-------|-------------------|---------|
| Top row | **Log Queries /s (5m)** (Stat) | `sum(rate(tenant_log_query_requests_total[5m]))` | Total query rate across all account partitions |
| Top row | **Rejection Rate (5m)** (Stat) | rate of the three rejected statuses (`rate_limited\|auth_failed\|bad_request`) ÷ total rate (`clamp_min` guards divide-by-zero) | **Deliberately excludes `client_aborted`** (a Grafana/LogsQL UI cancelling its own query is not a platform rejection) and `backend_error` (a platform fault); counts the same statuses as the `TenantLogQueryRejectionRateAnomaly` alert (test-enforced), but the alert is per tenant over 10m; yellow ≥20%, red ≥50% |
| Top row | **Active Log-Query Tenants** (Stat) | `count(sum by(account_id) (rate(...[5m])) > 0) or vector(0)` | Account partitions **active within the last 5m window** (rate > 0) — window-active, not all-time |
| Top row | **Query Latency P95 (5m)** (Stat) | `histogram_quantile(0.95, sum by(le) (rate(tenant_log_query_duration_ms_bucket[5m])))` | Cross-tenant query latency P95. Bounded by VictoriaLogs `-search.maxQueryDuration=25s` (< gateway route 30s) — **a P95 approaching 25s means queries are hitting the storage abort ceiling**; yellow ≥5s, red ≥20s |
| Row 1 | **Request Rate by Status** (TimeSeries, stacked) | `sum by(status) (rate(...[5m]))` | Stacked by status enum (same colours as Dashboard 5) |
| Row 1 | **Query Latency Heatmap (duration_ms)** (Heatmap) | `sum by(le) (rate(..._bucket[5m]))` (`format: heatmap`) | Latency distribution over time; **`le` is preserved in the grouping** — strip it in the `sum` and the heatmap / `histogram_quantile` break (the PromQL topology-label trap) |
| Row 2 | **Queries per Tenant (5m rate)** (BarChart, horizontal) | `sum by(account_id) (rate(...[5m]))` | Watch for one tenant dominating the log-query gateway |
| Row 2 | **Per-Tenant Query Latency P95 (5m)** (BarChart, horizontal) | `histogram_quantile(0.95, sum by(account_id, le) (rate(..._bucket[5m])))` | Per-account P95; `le` must be grouped alongside `account_id` for buckets to aggregate correctly per tenant |
| Row 3 | **Per-Tenant Query Breakdown** (Table, paginated) | `sum by(account_id, status) (rate(...[10m]))` (instant) | One row per account × status |

---

## Troubleshooting

### General Diagnostic Steps

```bash
# 1. Prometheus connectivity
curl -sf http://localhost:9090/-/healthy

# 2. Metric existence
curl -s 'http://localhost:9090/api/v1/query?query=user_threshold' | jq '.data.result | length'

# 3. Grafana datasource (UI: Configuration → Data sources → Prometheus → Test)
```

### Common Symptoms

| Symptom | Troubleshooting Direction |
|---------|--------------------------|
| Panel shows "No Data" | Verify Prometheus datasource + metric existence + time range coverage |
| Tenant data suddenly disappears | Check tenant config + reload logs + scrape status |
| Cardinality alert (>500) | `kubectl logs` search for truncate → disable unnecessary custom rules |
| Shadow lines don't converge | Compare old/new PromQL logic + label structure + aggregation differences |
| Dashboard refresh sluggish | Check Prometheus query performance (`-w '%{time_total}'`) + Grafana logs |

---

## Integration & Extension

### Links to Other Dashboards

- **Dynamic Alerting Overview** top-left has links to key docs (Troubleshooting, Architecture)
- **Shadow Monitoring Dashboard** panel titles include doc links (click to navigate related SOP)

---

## Maintenance & Lifecycle

### Regular Checks

- **Weekly:** Monitor Cardinality (Panel 9) for approaching limits
- **Monthly:** Verify Active Tenants (Panel 1) match expectations
- **During maintenance:** Monitor Silent/Maintenance Mode panels for suppression effectiveness

### Upgrade Dashboard

When platform version upgrades, panels may be added/modified. Compare old/new JSON then update ConfigMap:

```bash
diff -u k8s/03-monitoring/dynamic-alerting-overview.json.old \
          k8s/03-monitoring/dynamic-alerting-overview.json

kubectl create configmap grafana-dashboard-overview \
  --from-file=dynamic-alerting-overview.json=k8s/03-monitoring/dynamic-alerting-overview.json \
  -n monitoring --dry-run=client -o yaml | kubectl apply -f -
```

### Remove Shadow Dashboard

After cutover (all old rules removed), safely delete Shadow Monitoring Dashboard:

```bash
# In Grafana UI: Dashboards → Shadow Monitoring Progress → top-right menu → Delete

# Or via ConfigMap:
kubectl delete configmap grafana-dashboard-shadow -n monitoring
```

---

## API Endpoint Health Monitoring

In addition to the dashboards above, we recommend using **Blackbox Exporter** to monitor threshold-exporter API endpoint availability, ensuring the alerting pipeline's foundational health.

### Monitoring Targets

| Endpoint | Purpose | Expected Response | Recommended Interval |
|----------|---------|-------------------|---------------------|
| `/health` | Liveness probe | HTTP 200 | 15s |
| `/ready` | Readiness probe (includes config load status) | HTTP 200 | 15s |
| `/metrics` | Prometheus metrics endpoint | HTTP 200 + contains `user_threshold` | 30s |
| `/api/v1/config` | Runtime config API | HTTP 200 + text/plain | 60s |

### Blackbox Exporter Configuration

```yaml
# blackbox.yml
modules:
  http_threshold_exporter:
    prober: http
    timeout: 5s
    http:
      valid_http_versions: ["HTTP/1.1", "HTTP/2.0"]
      valid_status_codes: [200]
      method: GET
      fail_if_body_not_matches_regexp:
        - "user_threshold"   # /metrics endpoint should contain this metric
```

```yaml
# prometheus.yml — scrape_configs snippet
- job_name: "blackbox-threshold-exporter"
  metrics_path: /probe
  params:
    module: [http_threshold_exporter]
  static_configs:
    - targets:
        - "http://threshold-exporter:8080/health"
        - "http://threshold-exporter:8080/ready"
        - "http://threshold-exporter:8080/metrics"
  relabel_configs:
    - source_labels: [__address__]
      target_label: __param_target
    - source_labels: [__param_target]
      target_label: instance
    - target_label: __address__
      replacement: blackbox-exporter:9115
```

### Recommended Alert Rule

```yaml
# rule-packs/platform-health.yml (optional extension)
- alert: ThresholdExporterEndpointDown
  expr: probe_success{job="blackbox-threshold-exporter"} == 0
  for: 2m
  labels:
    severity: critical
  annotations:
    summary: "threshold-exporter endpoint {{ $labels.instance }} is unreachable"
    description: "Blackbox probe failed for 2 consecutive minutes, potentially affecting the alerting pipeline."
```

### Grafana Panel Recommendations

Add a new row (Row: API Health) to the Platform Overview Dashboard with the following panels:

| Panel | Query | Visualization |
|-------|-------|---------------|
| Endpoint Status | `probe_success{job="blackbox-threshold-exporter"}` | Stat (green/red) |
| Response Latency | `probe_duration_seconds{job="blackbox-threshold-exporter"}` | Time series |
| SSL Cert Expiry | `probe_ssl_earliest_cert_expiry - time()` | Stat (days) |
| Uptime (24h) | `avg_over_time(probe_success{...}[24h]) * 100` | Gauge (percentage) |

---

## Related Resources

| Resource | Purpose |
|----------|---------|
| [Architecture & Design] | Platform design and core concepts |
| [Troubleshooting] | Common issues and troubleshooting |
| [Shadow Monitoring SOP] | Complete shadow monitoring guide |
| [Shadow Monitoring Cutover] | Cutover criteria and automation |
| [API Endpoints] | threshold-exporter API endpoint reference |
| [Prometheus Targets](http://localhost:9090/targets) | Real-time scrape status |
| [Prometheus Rules](http://localhost:9090/rules) | Recording and alert rule listing |

---

**Version:** | **Last updated:** 2026-07-05
