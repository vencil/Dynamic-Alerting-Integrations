---
title: "Tenant Guide"
tags: [getting-started, tenant-onboard]
audience: [tenant]
version: v2.9.0
lang: en
---
# Tenant Guide

> **Language / 語言：** **English (Current)** | [中文](./for-tenants.md)

For teams using the platform: tune alert thresholds, choose where notifications go, and pause alerts during maintenance. No PromQL needed.

| I want to | Look here |
|---|---|
| Try it first | [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) opens a Tenant Manager on your own machine |
| Know which alerts already protect me | [What the platform sets for you](#what-the-platform-sets-for-you) |
| Tune thresholds, set notifications, enter maintenance | [Common operations](#common-operations) |
| Know how a number becomes a notification | [The journey of one threshold](../adr/threshold-journey.en.md) |

## Two ways to make a change

- **Tenant Manager**: in the browser. The easiest way, if your platform team has deployed it.
- **YAML**: edit `conf.d/<your tenant>.yaml` and open a pull request.

Both change the same file. When the platform uses PR mode, saving in the UI also opens a pull request, and the change takes effect once it is merged.

## What the platform sets for you

This is enough to start; everything else uses the platform's defaults:

```yaml
# conf.d/my-tenant.yaml
tenants:
  my-tenant: {}
```

As long as your exporter is running, the matching alert rules are already loaded. But **not every threshold has a default**. A few common ones are built into the readers (so you do not see them in a file); the rest fall into two groups:

- **Keys the platform ships no value for** (44 today): they alert only once you set them. **Until then they never fire, and nothing tells you**, because the right value depends on your environment; `mysql_threads_running`, for example, depends on the host's CPU cores.
- **`<key>_critical`** (37 today): adds a critical alert. You can write it without writing the plain key. The "Add critical" button in Tenant Manager shows which keys have one.

To see which protections you are missing:

```bash
da-tools diagnose my-tenant --config-dir conf.d --show-inheritance
```

`resolved` lists the keys that have a value; `declared` lists the ones with none, which do not alert. The Thresholds screen in Tenant Manager also shows how many protections are not on.

For a regular reminder, write `_state_unset_thresholds: "enable"` in your tenant file: you get an info alert when a key has no value or a container has no memory limit. Write `"disable"` for a key you do not need and its reminder stops.

If no reminder arrives, ask the platform team whether `state_filters:` in `_defaults.yaml` has `unset_thresholds`; what `da-tools init` and `da-tools scaffold` generate already does. None is sent during maintenance mode.

## Common operations

### Adjusting thresholds

**Tenant Manager**: press Thresholds on the tenant's card, edit, then Save. Only the keys you changed are touched.

**YAML**:

```yaml
tenants:
  my-tenant:
    mysql_connection_usage_percent: "70"           # warning at 70%
    mysql_connection_usage_percent_critical: "95"  # critical at 95%
    container_memory: "disable"                    # turn this alert off
    # a key you leave out uses the platform's value; if there is none, it does not alert
```

For a value per time of day or per label, see [how to write a threshold](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#閾值的寫法); for one version only, see [version-aware thresholds](../scenarios/version-aware-thresholds.en.md).

> 💡 Not sure what number to use? The [Threshold Calculator](../assets/jsx-loader.html?component=threshold-calculator) works one out from your usual load.

### Adding custom alerts (no PromQL)

When the platform has no alert for something, add your own: pick a template (a recipe) and fill in its parameters. **The easiest way is the Recipe Builder in the [Self-Service Portal](../assets/jsx-loader.html?component=self-service-portal)**, which produces YAML like this:

```yaml
tenants:
  my-tenant:
    _custom_alerts:
      - recipe: threshold
        name: orders_queue_no_consumer      # the queue has no consumer
        metric: rabbitmq_queue_consumers
        selectors: {vhost: "/", queue: orders}
        op: "<"
        window: 5m
        threshold: "1:critical"
        for: 5m
      - recipe: absence
        name: orders_queue_gone             # the queue is gone, or its name is mistyped
        metric: rabbitmq_queue_consumers
        selectors: {vhost: "/", queue: orders}
        window: 5m
        threshold: "1:critical"             # absence uses only the severity
```

⚠️ Four easy mistakes:

- The metric must carry a `tenant` label. Without it the alert never fires, and nothing tells you.
- `absence` fires at once for a metric that has never existed. Make sure the metric has appeared before you add it.
- The result is one value per tenant (one per cluster if you run in several), so the notification does not name the instance. Use `selectors` to watch a particular one.
- Without `_routing`, nobody receives custom alerts.

The metric above has a `queue` label only when RabbitMQ sets `prometheus.return_per_object_metrics = true`. The templates and their parameters are in the [recipe reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md).

### Choosing where notifications go

**Tenant Manager**: press Notifications on the tenant's card, then Customize on what you want to change.

**YAML**:

```yaml
tenants:
  my-tenant:
    _routing:
      receiver:
        type: slack            # or webhook, email, teams, rocketchat, pagerduty
        api_url: {secret: {key: slack-api-url}}
        channel: "#my-team-alerts"
      repeat_interval: "4h"
```

URLs and other credentials live in a Secret, not in the file. For each channel's fields, how to create the Secret, and sending some alerts elsewhere, see [Notification routing and receivers](../integration/notification-routing.en.md).

⚠️ The change takes effect once the platform has regenerated and loaded the Alertmanager config.

### Using the platform's shared settings

If your platform team keeps shared settings, refer to them by name. A key you write yourself wins:

```yaml
tenants:
  my-tenant:
    _profile: "standard-db"               # shared thresholds
    _routing_profile: "team-sre-apac"     # shared notification settings
    mysql_connection_usage_percent: "50"  # overrides the profile
```

### Pausing alerts during maintenance

| | Does the alert fire? | Is a notification sent? | Good for |
|---|---|---|---|
| **Maintenance mode** `_state_maintenance` | No (some, such as database down, still do) | No | Planned maintenance |
| **Silent mode** `_silent_mode` | Yes, and it stays on record | No | Known noise you still want recorded |

**Tenant Manager**: select the tenant, press Maintenance mode or Silent mode, and give an end time.

**YAML**:

```yaml
tenants:
  my-tenant:
    _state_maintenance:
      enabled: true
      expires: "2099-03-15T06:00:00Z"   # ends by itself
      reason: "Planned DB migration"
    _silent_mode:
      target: "warning"                 # warning, critical or all
      expires: "2099-03-13T12:00:00Z"
```

⚠️ Do not quote the value of `enabled`, and do not write the whole value as `"yes"` or `"true"`: that does **not** turn it on. `expires` needs the full date, time and time zone.

For a fixed weekly window use `recurring:`, in UTC; see [operational modes](../design/config-driven.en.md#27-three-state-operational-modes). Which alerts still fire during maintenance is in the maintenance column of the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md).

### Adding a runbook and an owner to notifications

```yaml
tenants:
  my-tenant:
    _metadata:
      runbook_url: "https://wiki.example.com/my-tenant"
      owner: "dba-team"
      tier: "tier-1"
```

### The PostgreSQL primary is not in this cluster

`PostgreSQLNoPrimary` is critical when a cluster has only standbys. If that is by design, write `_state_pg_primary_elsewhere: "enable"` to turn the check off; it applies to all of your clusters. The platform's `state_filters:` must have `pg_primary_elsewhere`; if it does not, ask the platform team to add it.

## Check before you submit

```bash
da-tools validate-config --config-dir conf.d                             # any mistakes?
da-tools config-diff --old-dir conf.d.baseline --new-dir conf.d          # which alerts are affected?
da-tools explain-route --config-dir conf.d --tenant my-tenant            # where will notifications go?
da-tools alert-quality --prometheus http://localhost:9090 --tenant my-tenant   # which alerts are noisy?
```

How to run `da-tools` is in the [CLI reference](../cli-reference.en.md). To create your first tenant file, answer a few questions in `da-tools scaffold`.

> 💡 To check just the syntax in a browser, use the [YAML Playground](../assets/jsx-loader.html?component=playground).

## FAQ

**How long until a change takes effect?** The platform's deployment picks it up after the merge; you do nothing. How long that takes depends on the platform, so ask your platform team.

**Will alerts for databases I do not use bother me?** No. Without that exporter there is no data, and the alert does not fire.

**Which keys can I set?** `diagnose --show-inheritance` above lists them. Units and suggested starting values are at the top of each Rule Pack file, or in the [Schema Explorer](../assets/jsx-loader.html?component=schema-explorer).

**Who is the text in a notification written for?** You: what is wrong, the number, and what to do. The platform team may get a version of its own at the same time; it does not affect yours.

If an alert should have fired and did not, see [Troubleshooting](../troubleshooting.en.md#an-alert-does-not-fire).
