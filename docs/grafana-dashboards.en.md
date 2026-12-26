---
title: "Grafana Dashboard Guide"
tags: [observability, grafana, dashboards]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: en
---

# Grafana Dashboard Guide

> **Language / 語言：** [中文](./grafana-dashboards.md) | **English (Current)**

For platform engineers and SREs: which dashboards ship with the platform, how to import them, and which views are easy to misread.
What each panel measures and where its thresholds sit is written in the panel's own description (the ⓘ next to its title), so it is not repeated here.

## Which one to open

| You want to know | Dashboard | File (`k8s/03-monitoring/`) |
|---|---|---|
| Is the platform healthy? How many tenants, and who is silenced or in maintenance? | Platform Overview | `dynamic-alerting-overview.json` |
| Which tenant's threshold is far from everyone else's? | Fleet Threshold Distribution | `fleet-threshold-distribution.json` |
| During a migration, compare the values of two metrics | Shadow Monitoring Progress | `shadow-monitoring-dashboard.json` |
| Are revoked federation tokens still revoked? | Federation Revocation Reconciler ([ADR-406](adr/406-detecting-a-silently-undone-federation-token-revocation.en.md)) | `federation-revocation-dashboard.json` |
| How much metric traffic do tenants pull, and how much is rejected? | Federation Audit ([ADR-404](adr/404-tenants-pull-their-own-metrics-back.en.md)) | `federation-audit-dashboard.json` |
| How much do tenants query logs, how fast, and how much is rejected? | Tenant Log Query ([ADR-405](adr/405-tenants-query-their-own-logs-on-the-platform.en.md)) | `tenant-log-query-dashboard.json` |

The Grafana deployed from `k8s/03-monitoring/` already includes Federation Revocation Reconciler, plus a MariaDB Overview. Import the others when you need them.

## Import

**From the UI**: Grafana → **Dashboards** → **New** → **Import**, upload the JSON from the table above and pick your Prometheus datasource.

**Load automatically from a ConfigMap**: use this when your Grafana runs the dashboard sidecar and finds ConfigMaps by the label `grafana_dashboard=1`.

```bash
# One dashboard
da-tools grafana-import --dashboard k8s/03-monitoring/dynamic-alerting-overview.json --namespace monitoring

# A whole directory
da-tools grafana-import --dashboard-dir ./dashboards --namespace monitoring
```

⚠️ The Grafana deployed from `k8s/03-monitoring/` has no sidecar; import from the UI there.

After a platform upgrade, import the new JSON again. Shadow Monitoring Progress can be deleted once the migration is over.

## Easy to misread

### Platform Overview: collapse replicas in your own queries

threshold-exporter runs several replicas, and each exports its own copy of every `user_*` metric. A plain `count(user_threshold)` is multiplied by the replica count, so merge them first:

```promql
count(max without(instance, pod) (user_threshold))
```

### Fleet Threshold Distribution: the outlier table is only a hint

An outlier is a value more than 1.5 interquartile ranges outside the quartiles, which only means something for one metric and one severity at a time. Do not take the outlier table at face value in these three cases:

| Case | What you see | Look at instead |
|---|---|---|
| Most tenants use the platform default | Every tenant that changed the value is marked as an outlier | The "All tenants" table sorted by deviation, and the histogram |
| Few tenants (Tenants shows ❌ or ⚠) | Real extremes are missed, or small differences are flagged | The histogram and the raw values |
| A tenant turned the threshold off (`"disable"`) | The tenant does not appear at all | Compare `count by(tenant) (user_threshold)` with your tenant list |

"High" does not always mean looser: it does when the rule is `metric > threshold`, and the opposite when it is `<`.

### Shadow Monitoring Progress: the tenant and count panels can be empty

They look for series labelled `migration_status="shadow"`, which `da-tools migrate` does not write. **A 0 does not mean the migration is done**; whether you can cut over is decided by `da-tools validate`, see the [Shadow Monitoring SOP](shadow-monitoring-sop.en.md).

### Federation Revocation Reconciler: all green does not make the alert a false alarm

- **Read Tamper status together with Reconciler freshness and Evidence channel.** When either of those is not green, a green Tamper status is an old value, or no evidence is arriving at all.
- **The alerts recover later than the panels.** The alerts for suspected tampering, a refused revocation list and a missing revocation list fire on "happened in the past hour"; the panels show the present. Green panels with an alert still firing are expected; follow the alert's runbook.

### Federation Audit and Tenant Log Query: two statuses are not rejections

`client_aborted` (the user cancelled) and `backend_error` (a fault in the platform) do not count as rejections. For backend faults, see Backend Errors in Federation Audit and the traffic-by-status graph in Tenant Log Query.

## A panel shows no data

1. Press **Test** on the Grafana datasource page to confirm it reaches Prometheus.
2. Query `up{job="threshold-exporter"}` in Prometheus. No result, or `0`, means threshold-exporter is not being scraped; see [BYO Prometheus integration](integration/byo-prometheus-integration.en.md).
3. `up` is `1` but `user_threshold` returns nothing: no tenant has a threshold in effect. Check conf.d with `da-tools validate-config`.
4. The metric exists but the panel is empty: check the time range at the top right. The federation and log dashboards only have data once that feature is enabled and has traffic.
