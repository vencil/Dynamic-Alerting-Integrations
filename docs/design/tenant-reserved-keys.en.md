---
title: "Tenant Setting Keys: Silencing, Maintenance, Dedup and More"
tags: [config-driven, silence, maintenance, reference]
audience: [tenant, platform-engineer]
lang: en
parent: config-driven.en.md
---
# Tenant Setting Keys

> **Language / 語言：** [中文](./tenant-reserved-keys.md) | **English (Current)**

Keys starting with `_` in a tenant file are not thresholds but the tenant's other settings. [`tenant-config.schema.json`](../schemas/tenant-config.schema.json) is authoritative for the exact syntax. For thresholds, see [writing thresholds](thresholds.en.md).

## All keys

<!-- BEGIN GENERATED reserved keys: scripts/tools/dx/sync_schema.py --update; DO NOT EDIT -->

Keys a tenant may write:

| Key | What it does | Allowed in a profile |
|---|---|---|
| `_custom_alerts` | The tenant's own alerts. See [custom alerts](custom-alerts.en.md) | yes |
| `_expected_exporters` | Which exporters this tenant runs; an alert fires when one disappears. See [Declaring exporters](#declaring-exporters) | yes |
| `_log_projection` | Whether to copy this tenant's platform logs into its own partition: `enable` or `disable` (default). See [tenant log isolation](tenant-log-isolation.en.md) | yes |
| `_metadata` | Owner, tier, runbook URL, environment and similar facts. See [Tenant metadata](#tenant-metadata) | yes |
| `_partition_owners` | Hand tablespaces of a shared database to other tenants. See [shared-database partitions](shared-database-partitions.en.md) | no |
| `_profile` | Apply a shared set of thresholds. See [Profile expansion](conf-d-inheritance.en.md#profile-expansion) | no |
| `_routing` | Who gets notified and how often. See [Notification routing](../integration/notification-routing.en.md) | no |
| `_routing_migrated` | Whether alerts migrated from old rules notify: `shadow` (default, they do not) or `active` | no |
| `_routing_profile` | Apply a shared set of notification settings. See [ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.en.md) | no |
| `_severity_dedup` | When a critical fires, do not also notify the warning for the same metric. See [Severity dedup](#severity-dedup) | no |
| `_silent_mode` | Stop notifications while alerts still fire and are recorded. See [Silencing](#silencing-no-notification-but-still-recorded) | yes |
| `_state_<filter>` | Turn a state filter on or off; the usual one is `_state_maintenance`. See [Maintenance](#maintenance-alerts-do-not-fire) | yes |

Keys only the platform writes (top level of the root `_defaults.yaml`):

| Key | What it does |
|---|---|
| `_policies` | Rules that check tenant configuration, run by `da-tools evaluate-policy` |
| `_routing_defaults` | Notification settings for tenants without their own `_routing`; a subdirectory's `_defaults.yaml` may carry it too |
| `_routing_enforced` | Platform notifications a tenant cannot turn off. See [Platform-enforced notifications](../integration/notification-routing.en.md#platform-enforced-notifications) |

<!-- END GENERATED reserved keys -->

A `_` key that is not listed has no effect, and the checks refuse it. None of these keys can be written by time of day (`overrides:`) the way a threshold can.

## Silence or maintenance

| | Alert | History | Notification | When to use |
|---|---|---|---|---|
| Silence `_silent_mode` | fires | kept | not sent | You already know and do not want more messages, but want the record |
| Maintenance `_state_maintenance` | most do not fire, [a few still do](#maintenance-alerts-do-not-fire) | none for those that do not fire | sent only for those that fire | Planned work, when most alerts mean nothing |

You can also start and end both in the Portal's tenant manager without editing YAML; see the [tenant guide](../getting-started/for-tenants.en.md).

### Silencing: no notification but still recorded

```yaml
tenants:
  shop:
    _silent_mode:
      target: "warning"
      expires: "2099-01-31T00:00:00Z"
      reason: "known issue, upgrade next week"
```

- `target` is `warning`, `critical` or `all`; `disable` turns it off. Without an expiry you can write a single word, such as `_silent_mode: "all"`.
- It covers the whole tenant, in every cluster.
- The platform's own alerts are not affected.
- To mute a single custom alert, see [custom alerts](custom-alerts.en.md).

### Maintenance: alerts do not fire

One-off maintenance:

```yaml
tenants:
  shop:
    _state_maintenance:
      enabled: true
      expires: "2099-01-31T06:00:00Z"
      reason: "database upgrade"
```

A fixed weekly window, in **UTC**; a window that crosses midnight belongs to the day it starts:

```yaml
tenants:
  shop:
    _state_maintenance:
      recurring:
        - weekdays: [sun]
          window: "02:00-06:00"
          reason: "weekly patching"
```

- **Not every alert stops.** Alerts such as "the whole cluster is down" or "the exporter is gone" still fire, because you need to know when the work goes wrong. Whether each alert fires during maintenance is in the *In maintenance* column of the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md); the reasoning is in [ADR-107](../adr/107-alerts-during-planned-maintenance-and-operations.en.md).
- The root `_defaults.yaml` must have `maintenance` under `state_filters:`, or this key has no effect. A configuration generated by `da-tools init` has it; if you wrote your own, add:

  ```yaml
  state_filters:
    maintenance: {reasons: [], severity: "info", default_state: "disable"}
  ```

What each form does:

| Write | Result |
|---|---|
| `"enable"`, or `enabled: true` | On; until `expires` if given |
| Only `expires` | On until then |
| Only `recurring` | On only inside each window |
| `enabled: true` or `expires`, plus `recurring` | Both apply independently; `expires` does not limit the weekly windows |
| `"disable"`, or `enabled: false` | Off, weekly windows included |

`enabled` takes only an unquoted `true` or `false`; you can write `target: "enable"` instead.

### Expiry and mistakes

- Write `expires` with date, time and time zone, such as `2099-01-31T06:00:00Z`. Everything returns to normal when it passes, and a `TenantConfigEvent` alert reminds you to delete the setting.
- ⚠️ An unreadable value does **not** turn on silence or maintenance, and alerts keep notifying. Before you start work, confirm the current state with `da-tools diagnose`.

## Severity dedup

When the warning and the critical for one metric fire together, only the critical is notified by default. Prometheus keeps the record of both; only the notification differs.

To receive both, turn it off:

```yaml
tenants:
  shop:
    _severity_dedup: "disable"
```

- Alerts are matched on the tenant, the cluster (`da_cluster`) and the alert's `metric_group`. A critical in one cluster does not hold back a warning in another.
- For dedup in your own rules, give the warning and critical pair the same `metric_group`, and pick a name the rule packs do not use. Alerts without `metric_group` take no part.
- Dedup is done by inhibit rules the route generator writes into the Alertmanager configuration, so a change takes effect only after you regenerate it. Do not put those two rules in your base configuration; the generator refuses them.

For the rules themselves and the reasoning, see [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md).

## Tenant metadata

```yaml
tenants:
  shop:
    _metadata:
      owner: "shop-dba"
      tier: "tier-1"
      runbook_url: "https://wiki.example.com/{{tenant}}"
      environment: "production"
      domain: "retail"
```

| Field | Used for |
|---|---|
| `owner`, `tier`, `runbook_url` | Added to every alert of this tenant; `runbook_url` may contain `{{tenant}}` |
| `environment`, `domain` | tenant-api uses them to decide who may see and change this tenant |
| `region`, `tags`, `groups` | Search and grouping |

⚠️ Write it as key-value lines, as above. If it is written as one string, or any field has the wrong type, the whole `_metadata` is ignored.

## Declaring exporters

```yaml
tenants:
  shop:
    _expected_exporters: [mariadb, redis]
```

Once declared, `TenantExporterAbsent` fires when that kind of exporter disappears entirely. Without a declaration it does not; you only get a reminder to declare it while the exporter is still there (`TenantExporterUndeclared`; not for `jvm`).

- The available names are under `exporterKind` in [`tenant-config.schema.json`](../schemas/tenant-config.schema.json).
- When a tenant runs in several clusters and each must have one, write `kind@cluster`: `[mariadb@east, mariadb@west]`. The cluster name is the `da_cluster` of that cluster's Prometheus: 1–63 letters, digits, `.`, `_` or `-`, starting and ending with a letter or digit, case-sensitive. With the kind alone, an answer from any cluster is enough. Do not use both forms for one kind.
- When the platform lists its clusters under `clusters:` in the root `_defaults.yaml` (for example `clusters: [east, west]`), da-guard refuses a cluster name that is not on the list, and tenant-api refuses one a write adds; for one already in the file and left alone, or one from a profile or a platform file, tenant-api only gives a notice. The platform must list a new cluster before a tenant can declare it. ⚠️ Without that list, a misspelled name is not refused; it becomes an absence alert for that cluster. For the conditions, see [tenants in several clusters](multi-cluster-tenants.en.md).
- ⚠️ If any entry in the list is wrong, the whole list is ignored.
