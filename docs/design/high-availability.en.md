---
title: "High Availability Design"
tags: [architecture, high-availability, design]
audience: [platform-engineer, sre]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---

# High Availability Design

> **Language / 語言：** **English (Current)** | [中文](high-availability.md)

threshold-exporter runs two replicas by default. This page says what that guarantees, what to watch for when writing rules, and what to do when one of the related alerts fires.

If an alert brought you here, go to [Handling the alerts](#handling-the-alerts). For how you learn that Prometheus or Alertmanager itself is down, see [The platform's own alerts](../integration/alerting-plane-self-liveness.en.md).

## What the default deployment guarantees

| Situation | Result | How |
|---|---|---|
| Updating config or version | A replica is always serving | New Pods start before old ones stop (`maxUnavailable: 0`) |
| Draining a node | At least one Pod stays | PodDisruptionBudget `minAvailable: 1` |
| A node fails | The other replica keeps serving, if the two are on different nodes | The two Pods are placed on different nodes where possible |

**Not guaranteed**:

- Spreading is a preference, not a rule. With too few nodes both Pods land on the same one.
- The PDB covers deliberate actions such as a drain, not a node failure, and it is not created when `replicaCount` is 1.

## Use max for thresholds in rules

Each replica emits the same `user_threshold`. A threshold is a setting, equal on every replica, so take the `max`; with `sum` the threshold doubles and the alert stops firing.

```yaml
- record: tenant:alert_threshold:mysql_connection_usage_percent
  expr: |
    max by(tenant) (
      user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"}
    )
```

The database's own metrics are not affected; keep using `sum` where it is right. `check_ha_threshold_aggregation.py` checks the shipped rules.

## Showing tenant details in a notification

`tenant_metadata_info` (owner, runbook_url, tier) is also emitted once per replica. **Do not join it in a rule**; query it in the annotation:

```yaml
annotations:
  runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
```

A join makes these fields part of the alert's identity, so changing one restarts the alert's timer. `check_metadata_annotations.py` rejects such a join.

For a minute or two during a config update one replica may be new and the other old, and the notification shows one of the two. Whether the alert fires is not affected.

## Handling the alerts

The commands assume the release is in `monitoring`. Look at the Pods first:

```bash
kubectl -n monitoring get pods -l app=threshold-exporter -o wide
kubectl -n monitoring logs deployment/threshold-exporter --tail=50
```

### ThresholdExporterDown

At least one replica cannot be scraped. Query `up{job="threshold-exporter"}` in Prometheus first: if there is still a `1`, the other replica is serving and alerting is not affected yet; if every value is `0`, go straight to the next section.

- The Pod is not `Running`: `kubectl describe pod` shows why.
- The Pod is fine: Prometheus cannot reach it. Check the NetworkPolicy and the error on Prometheus' Targets page.

### ThresholdExporterAbsent

**No replica can be scraped, so every tenant threshold alert has stopped.** Handle this first.

1. No Pods: `kubectl -n monitoring get events --sort-by=.lastTimestamp`. Common causes are an image that cannot be pulled and a mounted config ConfigMap that does not exist.
2. Just deployed: `helm rollback threshold-exporter -n monitoring` returns to the previous release.
3. The Pods are fine: check Prometheus' scrape config; the job must be named `threshold-exporter`.

### ThresholdExporterTooFewReplicas

Fewer than two replicas can be scraped; losing one more stops everything. Find the missing one as described above. It also fires when `replicaCount` was set to 1.

### ThresholdExporterHighRestarts

More than 3 restarts within an hour. See why the last one ended:

```bash
kubectl -n monitoring get pod <pod> -o jsonpath='{.status.containerStatuses[0].lastState.terminated.reason}{"\n"}'
kubectl -n monitoring logs <pod> --previous --tail=50
```

For `OOMKilled`, raise the memory limit; see [How much memory and CPU](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.en.md#how-much-memory-and-cpu).

### CustomAlertReplicasDisagree

The replicas have served different content for the same custom alert for over 10 minutes. **That alert does not fire meanwhile.** Compare the value per Pod and restart the one still on the old config:

```promql
user_threshold{component="custom", tenant="<tenant>"}
```
