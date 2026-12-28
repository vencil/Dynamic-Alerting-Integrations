---
title: "Common Custom Alert Patterns"
tags: [custom-alerts, alerting, integration]
audience: [tenant, domain-expert, platform-engineer]
version: v2.9.0
lang: en
---
# Common Custom Alert Patterns

> **Language / 語言：** **English (Current)** | [中文](./custom-alert-patterns.md)
>
> For people who already write `_custom_alerts`: what to write for status codes, several instances, short spikes and metrics that disappear. If this is your first one, start with the [tenant guide](../getting-started/for-tenants.en.md). For every recipe and field, see the [recipe notes](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md).

| I want to… | Go to |
|---|---|
| Alert when a certain error code appears | [Error codes and status codes](#error-codes-and-status-codes) |
| Know which instance is judged when there are many | [How several instances are judged](#how-several-instances-are-judged) |
| Ignore a short spike, or catch it | [Short spikes](#short-spikes) |
| Also be told when the exporter stops | [A metric disappears](#a-metric-disappears) |
| Know who gets the notification | [Who receives it](#who-receives-it) |

## Error codes and status codes

First see where the code is.

**The code is in a label (prefer this form)**, for example `mysql_errno_total{errno="1236"}`, whose value is a running count. Use `rate`; it fires when the error happened again in the last 5 minutes:

```yaml
- recipe: rate
  name: semisync_err_1236
  metric: mysql_errno_total
  selectors: {errno: "1236"}
  op: ">"
  window: 5m
  threshold: "0:critical"
```

- For several codes, replace `selectors` with `selectors_re: {errno: "1236|1032|1156"}`; one entry is enough.
- ⚠️ Do not compare with `> 0` in `threshold`. A running count does not go back to zero, so the alert keeps firing until the exporter restarts.
- Some exporters create the series only when the first error happens. In that case the alert fires from the second error on.

**The code is the value**, for example `mysql_semisync_master_last_errno` with the value 1236. Use `==` in `threshold`:

```yaml
- recipe: threshold
  name: semisync_errno_1236
  metric: mysql_semisync_master_last_errno
  op: "=="
  window: 5m
  threshold: "1236:critical"
```

- It fires when any instance has this code.
- One entry compares one code, and each entry counts toward the tenant's limit. If you have many codes, ask the platform team to turn the value into a label with `metric_relabel_configs` in the scrape configuration.
- Some exporters keep the last code forever, so the alert does not stop after the repair. Check first that it goes back to zero.

## How several instances are judged

When one metric has several instances (pods, servers), each recipe judges them differently:

| Recipe | How it judges |
|---|---|
| `threshold`, and `forecast` without `capacity_metric` | Fires when **any one** instance crosses the threshold |
| `rate`, `ratio`, `p99_latency`, `slo_burn_rate`, and `forecast` with `capacity_metric` | Looks at the tenant's instances **taken together** |
| `absence` | Fires only when **all** of them are gone |
| `gauge_ratio` | You choose; the default is any one |
| `change` | You choose; the default is taken together |

For the last two, choose with `instances`: `per_instance_any` is any one, `tenant_total` is taken together.

⚠️ "Taken together" covers one cluster only (the same `da_cluster` label). A tenant with 60 requests per second in each of two clusters does not reach a threshold of 100.

**`gauge_ratio` with `per_instance_any`** needs two metrics with exactly the same labels, which usually means they come from the same exporter. If the labels differ there is no result, so the alert never fires, and there is no error message. To see whether PostgreSQL connections or container memory are used up, use the platform's built-in alerts instead of combining metrics yourself.

**Which one to choose for `change`**:

| | `tenant_total` (default) | `per_instance_any` |
|---|---|---|
| Scaling up or down | Counts as a change | No effect |
| A pod gets a new name | No effect | The new pod is judged only after one `window` |

## Short spikes

By default `threshold` looks only at the current value, and then `window` does not affect the result. To look at a period of time, add `reduce`:

| `reduce` | Within `window` | Good for |
|---|---|---|
| `last` (default) | Only the current value | Most cases |
| `avg` | Fires when the average crosses | Ignoring short spikes |
| `max` | With `>`: fires if it happened once | Catching spikes that end quickly |
| `min` | With `>`: fires only if every value received crosses | Confirming that it stays high. A new series can meet this with a single value |

`op: "=="` works only with `last`. The other recipes do not support `reduce`.

## A metric disappears

When an exporter stops, its metrics disappear, and no alert that compares a value fires. It looks as if everything were fine. Add an `absence` entry:

```yaml
- recipe: absence
  name: errno_exporter_gone
  metric: mysql_semisync_master_last_errno
  window: 10m
  threshold: "0:critical"
```

- **Use it only for metrics that normally always have a value.** A metric that appears only on errors is normally gone, so this would keep giving false alarms.
- **It fires only when all instances are gone.** To watch a single one, name it in `selectors` with a fixed name, such as a StatefulSet pod. This does not work for Deployment pods, because their names change.
- **For a metric with many series, narrow it with `selectors`**, for example by `instance`. Otherwise every evaluation reads all the series.
- It does not fire during maintenance mode.

## Who receives it

Custom alerts are sent according to the tenant's `_routing`, including its routes for specific alerts.

⚠️ If a tenant has no `_routing` and inherits no platform default route, **nobody receives them**; they can only be seen in the Alertmanager UI. `da-tools generate-routes` warns about such tenants. Choose one:

- Add [`_routing`](notification-routing.en.md) for the tenant.
- If you only want a record, write `mode: silent` on that alert.
- Ask the platform team to connect a notification channel to the `custom-alerts-firehose` receiver in Alertmanager.

## Related

- [Disk and endpoint alerts](infrastructure-and-endpoint-alerts.en.md): complete steps for disks filling up and unusual disk activity
- [Custom alert specification](../design/custom-alerts.en.md): the condition each recipe compiles to
- [Custom rule governance](../custom-rule-governance.en.md): what to do when no recipe fits
