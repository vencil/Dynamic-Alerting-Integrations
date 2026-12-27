---
title: "ADR-111: Endpoint probes: tenants' endpoints are probed by blackbox_exporter and judged by a shipped rule pack"
tags: [adr, rule-pack, alerting]
audience: [platform-engineers, sre]
version: v2.9.0
lang: en
---

# ADR-111: Endpoint probes: tenants' endpoints are probed by blackbox_exporter and judged by a shipped rule pack

> **Language / 語言：** [中文](./111-endpoint-probes.md) | **English (Current)**

## Status

**Accepted** (2026-12-23)

## Decision in brief

**The platform ships a blackbox rule pack that judges whether a tenant's endpoints can be reached from outside. blackbox_exporter (the Prometheus project's prober: it sends one real request to a given address and reports the result) does the probing; deploying it and keeping the list of endpoints is the job of whoever runs Prometheus.** That makes blackbox a new exporter kind: a tenant can write it in `_expected_exporters`, and the existing `TenantExporterAbsent` alerts when probing stops altogether.

## Background

Every other rule pack reads metrics that a service reports about itself. When DNS points to the wrong place, a load balancer has no healthy backend, or a certificate has expired, those metrics can all look normal while users cannot connect. Only a real connection from outside shows these conditions.

The `component="synthetic-probe"` route of [ADR-106](./106-alerting-plane-self-liveness.en.md) is something else: it lets a test alert travel the notification pipeline to verify that alerts reach people. This ADR is about tenants' endpoints.

## Decision

Endpoints reach the rule pack through fixed labels, and the pack judges each endpoint. An example first.

### Example

The probe job in Prometheus (full configuration: [Disk and Endpoint Alerts](../integration/infrastructure-and-endpoint-alerts.en.md#endpoint-probes)):

```yaml
static_configs:
  - targets: ["https://shop.example.com/healthz"]
    labels:
      tenant: db-a                # ★ the tenant this endpoint belongs to
relabel_configs:
  # ...
  - target_label: __address__
    replacement: "blackbox-exporter.monitoring:9115"
  - target_label: job
    replacement: tenant-exporters
```

The rule that judges it:

```yaml {.quote src="rule-packs/rule-pack-blackbox.yaml"}
      - record: tenant_instance:probe_success:avg5m
        expr: |
          min by(tenant, da_cluster, instance) (
            avg_over_time(probe_success{job="tenant-exporters"}[5m])
          )
          and on(tenant, da_cluster, instance)
          probe_success{job="tenant-exporters"}
# ...
      - alert: BlackboxProbeFailed
        expr: |
          tenant_instance:probe_success:avg5m < 0.6
        for: 2m
```

An endpoint goes from 200 to a constant 503; the alert sent about 4 minutes later:

```yaml {.quote src="tests/rulepacks/rule-pack-blackbox_test.yaml"}
          - exp_labels: {tenant: db-a, instance: "https://down", severity: critical, maintenance: page, alert_source: tenant}
# ...
              description: "0% of the probes in the last 5 minutes succeeded; last HTTP status 503 (0 means no HTTP response)"
```

### 1. Three fixed labels hand an endpoint to the rules

| Label | Value | Purpose |
|---|---|---|
| `job` | `tenant-exporters` | The rules read only this job, as for every other tenant exporter |
| `tenant` | The tenant the endpoint belongs to | Decides who is alerted and whose thresholds apply |
| `instance` | The probed endpoint | The alert names the endpoint |

If you already run blackbox_exporter, your existing job has another name, so installing the rule pack does not add alerts by surprise. To have those probes judged, add the three labels.

### 2. Four conditions, one alert per endpoint

| Condition | Alert | Fires when | Threshold |
|---|---|---|---|
| Probe failed | `BlackboxProbeFailed` (critical) | More than 40% of the last 5 minutes' probes failed | Fixed |
| Certificate expires soon | `BlackboxCertExpirySoon` (warning) | Days left are below the threshold and at least 3 | `blackbox_cert_expiry_days`, 14 by default |
| Certificate about to be invalid | `BlackboxCertExpiryCritical` (critical) | Fewer days left than the threshold | 3 days; `blackbox_cert_expiry_days` when it is set lower |
| Slow answer | `BlackboxSlowProbe`, `BlackboxSlowProbeCritical` | The 5-minute average duration is above the threshold | The warning reads `blackbox_probe_duration_seconds`, the critical `blackbox_probe_duration_seconds_critical`; neither has a default, each is on once set |

- **No connection and a bad status code are one alert.** The probe module (a set of checks in the blackbox_exporter configuration) decides what a success is; when the status code does not match, `probe_success` is 0. With two alerts, an endpoint that sometimes answers 503 and sometimes times out would keep resetting both timers, and possibly neither would fire. The alert's description gives the status code of the failing probe.
- **The rule reads the share of failures and does not require every probe to fail.** One lost probe does not fire; an endpoint that fails two of three does.
- **One alert per endpoint.** Endpoints are separate services. With one alert per tenant, a second endpoint that breaks while the first is still down would send no new notification.
- **The expiry date is read from the verified certificate chain.** Servers often also send an old root certificate that clients no longer need, and taking the earliest expiry of everything sent would raise a false alarm. A module that does not verify certificates has no verified chain; only then is the earliest date used. The rule takes the lowest value of the last hour: when one backend behind a load balancer missed the renewal, probes reach it only now and then. In exchange, the alert resolves about an hour after a renewal.
- **14 days and 3 days**: a 90-day certificate with automatic renewal is usually replaced with about 30 days left, a 45-day one with about 15, so one still in place at 14 days means renewal is broken. The 3-day level needs no tenant configuration, because clients refuse the connection as soon as a certificate expires; setting `blackbox_cert_expiry_days` to `disable` turns off only the warning.
- **The slow-probe average counts successful probes only.** A failed probe lasts as long as its timeout, and counting it would report "cannot connect" as "slow".
- **Slow probes have no default**: a normal duration depends on what the endpoint does and on network distance, and no single value fits every endpoint.

## Consequences and known limitations

- **When the prober's own network fails, every endpoint it probes alerts at once.** The rules cannot tell a broken endpoint from a prober that cannot get out. Each tenant is its own notification group, so these are not merged into one.
- **An endpoint that is not probed has no alert.** Removing an endpoint from the list, or never adding it, gives no signal. `TenantExporterAbsent` fires only when none of the tenant's endpoints has a probe result, and only if the tenant declared `blackbox`.
- **Intermittent failures below 40% do not fire**, for example one broken backend of three.
- **Certificates that live only days need a lower threshold first.** A certificate that is normally renewed with less than 3 days left (one valid for 24 hours, for example) otherwise keeps the critical alert firing. Set `blackbox_cert_expiry_days` below the days left at renewal; under 3, the critical alert follows it and there is no warning any more.
- **All endpoints of a tenant share one set of thresholds.** Lowering it for short-lived certificates lowers it for the tenant's other certificates too.
- **While one endpoint of a tenant is critically slow, slow-probe warnings of its other endpoints are not sent.** Severity deduplication works per tenant; another endpoint that also becomes critical still notifies.
- **A certificate that is already invalid shows up as `BlackboxProbeFailed`.** A module that verifies certificates fails during the handshake and no longer reports an expiry date.
- **Keep the probe interval at 60 seconds or less.** Otherwise 5 minutes hold too few samples and one failure weighs too much.
- **During maintenance** `BlackboxProbeFailed` and `BlackboxCertExpiryCritical` still notify; the certificate warning and slow probes do not, as in the other rule packs ([ADR-107](./107-alerts-during-planned-maintenance-and-operations.en.md)).
- **blackbox_exporter connects to any address it is given.** That is why tenants cannot fill in the endpoint list themselves, and why `/probe` must not be exposed publicly.

## Alternatives considered

| Alternative | Why not |
|---|---|
| The platform deploys and manages blackbox_exporter | Where a probe starts from decides what its result means, and the platform does not know that; the other exporters are deployed by their users too |
| Tenants list endpoints in their own configuration files | A tenant could make the prober connect to any service inside the cluster; it also needs a separate process that turns tenant configuration into Prometheus scrape configuration |
| Discover endpoints from Service annotations | Reaches only addresses inside the cluster and so skips DNS, the load balancer and the certificate, which are what this rule pack is for |
| Keep the user's existing job name instead of requiring `tenant-exporters` | Existing probes without a `tenant` label would raise alerts that belong to no tenant |
| A separate alert for status codes | It fires together with the failed probe, and is a false alarm when a module accepts a status such as 401 |

## Related

- [ADR-103: Notification-layer inhibition](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md) — severity deduplication works per tenant, which is why the two certificate alerts do not take part
- [Alert coverage baseline](../design/alert-coverage.en.md) — failure modes per technology and the alerts that cover them
- [Prometheus Operator Integration](../integration/prometheus-operator-integration.en.md) — the same setup with a `Probe` resource
