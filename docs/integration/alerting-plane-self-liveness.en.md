---
title: "The Platform's Own Alerts — Heartbeat and Platform Monitoring"
tags: [operator, alerting, observability, prometheus, alertmanager, watchdog]
audience: [platform-engineer, sre]
version: v2.9.0
lang: en
---

# The Platform's Own Alerts

> **Language / 語言：** [中文](./alerting-plane-self-liveness.md) | **English (Current)**

The monitoring platform can break too. This page gets you notified when it does. There are two paths, and **you have to connect both yourself**:

| What to notice | How | Step |
|---|---|---|
| Prometheus or Alertmanager is completely down | The heartbeat stops, and a service **outside the platform** notifies you | [1](#1-set-up-the-external-heartbeat), [2](#2-confirm-you-are-notified-when-the-heartbeat-stops) |
| An exporter, the management API, federation or another component fails | Platform monitoring alerts, sent where you choose | [3](#3-receive-the-platforms-other-alerts) |

Set up the heartbeat before the other alerts. Done the other way round, you will soon receive a "webhook cannot be delivered" alert.

For the reasons behind this design, see [ADR-106](../adr/106-alerting-plane-self-liveness.en.md).

## 1. Set up the external heartbeat

The platform has an alert called `Watchdog` that always fires. Alertmanager sends it out every 3 minutes. When the outside service has not heard from it for a while, it notifies you.

1. Prepare a heartbeat monitor **somewhere that does not go down with this cluster**, such as Healthchecks.io, Better Stack, a PagerDuty heartbeat, or a service in another cluster.
2. Set its timeout to **5 minutes** and turn on a grace period for the first heartbeat. Five minutes is the sending interval plus a 2-minute margin for network jitter and Prometheus restarts.
3. Put the URL it gives you in a Secret. The URL contains a token, so keep it out of ConfigMaps and Git:

   ```bash
   kubectl create secret generic watchdog-heartbeat -n monitoring \
     --from-literal=watchdog-heartbeat-url="$HEARTBEAT_URL" \
     --dry-run=client -o yaml | kubectl apply -f -
   ```

If you deployed with the platform's own `k8s/03-monitoring/`, that is all. To change the URL later, repeat step 3; Alertmanager needs no reload, but the new value takes 1 to 2 minutes to apply.

⚠️ Applying the whole `k8s/03-monitoring/` directory again resets the URL to a placeholder, because it contains `secret-watchdog-heartbeat.yaml`. Repeat step 3 afterwards.

**With your own Alertmanager**, also mount the Secret at `/etc/alertmanager/secrets/watchdog-heartbeat/`, add this receiver to your config, and [generate the config again](byo-alertmanager-integration.en.md#2-generate-the-merged-config):

```yaml
receivers:
  - name: watchdog-heartbeat
    webhook_configs:
      - url_file: /etc/alertmanager/secrets/watchdog-heartbeat/watchdog-heartbeat-url
        send_resolved: false
```

The generator adds the heartbeat's route and always puts it first, so you do not write it.

### The cluster cannot reach the outside

When the heartbeat cannot get out, do it the other way round: have a monitoring system **outside** the cluster poll `/-/ready` on Prometheus and Alertmanager. Kubernetes' own probes are no substitute: they only restart the Pod or stop sending it traffic, and never notify anyone.

## 2. Confirm you are notified when the heartbeat stops

Do this once in a test environment:

1. Confirm that the outside service receives the heartbeat.
2. Stop Prometheus: `kubectl scale deploy/prometheus --replicas=0 -n monitoring`
3. Wait more than 5 minutes. The outside service should notify you.
4. Restore it with `kubectl scale deploy/prometheus --replicas=1 -n monitoring` and confirm that the heartbeat returns.

⛔ **Never silence the heartbeat.** When you silence all alerts, add the condition `alertname!="Watchdog"`, or the outside service will wrongly report the platform as down.

⛔ Do not write an inhibit rule whose source is `Watchdog`. It always fires, so it would mute the matching alerts forever, and the generator does not always catch this.

## 3. Receive the platform's other alerts

Every platform monitoring alert carries `alert_source="platform"` (except `Watchdog`). Name a receiver in `_defaults.yaml` at the root of `conf.d/`:

```yaml
_routing_enforced:
  enabled: true
  receiver:
    type: webhook
    url: https://noc.example.com/platform-alerts
  match:
    - 'alert_source="platform"'
  group_by: ["alertname"]
```

After you [generate and load the config again](byo-alertmanager-integration.en.md#2-generate-the-merged-config), check where a platform alert goes:

```bash
kubectl exec -n monitoring deploy/alertmanager -- \
  amtool config routes test --config.file=/etc/alertmanager/alertmanager.yml \
  alertname=ThresholdExporterAbsent severity=critical alert_source=platform
```

If the answer includes `platform-enforced`, it is connected. Any other name alone (`default` in the config shipped with the platform) means it is not.

- There can be only one enforced notification. If you already use it for tenants' critical alerts, write the platform route in your own Alertmanager config, matching `alert_source="platform"`.
- Do not put `{{tenant}}` in this receiver. Most platform alerts have no tenant and would not be sent.
- Four platform alerts carry a tenant (`TenantMetricsOverLimit`, `CustomAlertReplicasDisagree`, `FederationRejectionRateAnomaly`, `FederationGatewayBackendErrors`). They already go to that tenant; once connected, the NOC gets a copy too.
- Start with a channel that wakes nobody and watch it for a week.

### How to write the condition

| To receive | Write | Not |
|---|---|---|
| Platform alerts | `alert_source="platform"` | `tenant=""`: a few platform alerts carry a tenant and would be missed |
| Tenant alerts shipped with the platform | `alert_source="tenant"` | `tenant=~".*"`: alerts without a tenant match too |
| Everything but the platform's, including rules you wrote | `alert_source!="platform"` | `alert_source=""`: misses the tenant alerts shipped with the platform |

The same goes for silencing a tenant by hand: add `alert_source!="platform"` so that you do not mute platform alerts with it.

### Alerts that fire right after connecting

- `ThresholdExporterAbsent` and `TenantExporterJobAbsent` keep firing until those components are deployed.
- `ThresholdExporterDown` and `ThresholdExporterAbsent` each send one when every exporter is down. "Critical mutes warning" does not apply to platform alerts.

## 4. Check the notification path with your own synthetic probe

If you already run blackbox_exporter or a probe of your own, you can send a test alert through Alertmanager. Alerts carrying `component="synthetic-probe"` go only to `synthetic-receiver` and notify nobody:

```bash
curl -sS -X POST http://localhost:9093/api/v2/alerts -H 'Content-Type: application/json' \
  -d '[{"labels": {"alertname": "SyntheticProbe", "component": "synthetic-probe", "severity": "none"}}]'

amtool alert query --alertmanager.url=http://localhost:9093 --receiver=synthetic-receiver
```

Seeing `SyntheticProbe` means that Alertmanager receives alerts and routes them correctly. `synthetic-receiver` sends nowhere by default; to check that notifications really get out, point it at your probe's receiving end in your config. The platform does not send these test alerts itself.

## Troubleshooting

The first three rows only hold if Prometheus scrapes Alertmanager's `/metrics`. If it does not, `AlertmanagerWebhookNotificationsFailing` never fires.

| Symptom | Cause and fix |
|---|---|
| `AlertmanagerWebhookNotificationsFailing` is firing | Some webhook cannot be delivered. Most often the heartbeat Secret has not been filled in; it can also be an expired URL or a firewall. The `k8s/03-monitoring/network-policies.yaml` shipped with the platform only allows port 443 and DNS; add SMTP or other ports yourself. The alert cannot tell receivers apart, so any tenant's broken webhook triggers it too; check the Alertmanager log |
| The outside service reports no heartbeat, and the alert above **is firing** | The heartbeat cannot get out, but the platform is alive. Check the Secret and outbound network |
| The outside service reports no heartbeat, and the alert above **is not firing** | Prometheus or Alertmanager may really be down. Check `/-/ready` from outside the cluster; if both are fine, check that the outside timeout is not shorter than 5 minutes |
| Connected, but platform alerts still do not arrive | See [Troubleshooting](../troubleshooting.en.md#platform-alerts-send-no-notification) |

## Related

- [Notification routing and receivers](notification-routing.en.md#platform-enforced-notifications)
- [High availability design](../design/high-availability.en.md)
