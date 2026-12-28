---
title: "How Configuration Works: conf.d"
tags: [architecture, config-driven, design]
audience: [platform-engineer, devops, tenant]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# How Configuration Works: conf.d

> **Language / 語言：** [中文](./config-driven.md) | **English (Current)**

All tenant settings are YAML files in the `conf.d/` directory. threshold-exporter reads that directory and serves each tenant's thresholds as Prometheus metrics; the rule packs compare those metrics with the actual values. So adding a tenant or changing a threshold means editing YAML, never writing PromQL.

| I want to know | Read |
|---|---|
| How to write thresholds: two levels, by time of day, by label, with an expiry | [Writing thresholds](thresholds.en.md) |
| Silencing, maintenance, ownership, declaring exporters | [Tenant setting keys](tenant-reserved-keys.en.md) |
| Who gets notified | [Notification routing](../integration/notification-routing.en.md) |
| How to add my own alerts | [Custom alerts](custom-alerts.en.md) |
| Which value wins when directories are nested | [Inheritance and merging](conf-d-inheritance.en.md) |

## A minimal example

```text
conf.d/
├── _defaults.yaml    # written by the platform team: defaults for every tenant
├── shop.yaml         # tenant shop
└── blog.yaml         # tenant blog
```

```yaml
# conf.d/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 75
```

```yaml
# conf.d/shop.yaml
tenants:
  shop:
    mysql_connection_usage_percent: "70"
    container_memory: "disable"
```

```yaml
# conf.d/blog.yaml
tenants:
  blog: {}
```

The result:

| Tenant | MySQL connection usage | Container memory |
|---|---|---|
| `shop` | 70, its own value | off, no alert |
| `blog` | 75, from `_defaults.yaml` | 85, built into the platform |

threshold-exporter serves metrics like these:

```text
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="shop"} 70
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="blog"} 75
```

## Three ways to write a value

| Write | Result |
|---|---|
| A number | That value is used |
| Nothing | The value from the level above; if there is none, the platform's built-in value |
| `"disable"` | Off |

⚠️ Some thresholds have no built-in value, because a sensible number depends on your environment. Leaving such a key out means **there is no threshold and the alert never fires**. The `platform_defaults` row of `da-tools validate-config --config-dir conf.d` shows the current state of every key.

## Whose value wins

From highest to lowest:

1. The tenant file
2. `tenants:` in a platform file (a root file whose name starts with `_`): a value the platform gives one tenant
3. The profile the tenant picks with `_profile`
4. The `_defaults.yaml` nearest to the tenant, then upwards to the root
5. The platform's built-in value

## What goes in which file

| File | Written by | May contain |
|---|---|---|
| `<tenant id>.yaml` | Tenant | `tenants:` |
| Root `_defaults.yaml` | Platform | `defaults:`, `dimensions:`, `namespace_tenants:`, `state_filters:`, `optional_overrides:`, `max_metrics_per_tenant:`, `profiles:`, `tenants:`, `_routing_defaults`, `_routing_enforced` |
| Other root `_*.yaml` files (such as `_profiles.yaml`) | Platform | `profiles:`, `tenants:`, `_routing_defaults`, `_routing_enforced` |
| `_defaults.yaml` in a subdirectory | Platform | `defaults:`, `_routing_defaults` |
| `_routing_profiles.yaml`, `_domain_policy.yaml` | Platform | Shared notification settings and limits on them; see [ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.en.md) |

- A block in the wrong file has no effect. The exporter usually logs a WARN but starts as normal, so check in CI.
- A tenant may be written in only one tenant file. If two files declare it, the whole directory fails to load.
- Each tenant serves at most 500 thresholds; change that with `max_metrics_per_tenant`.

For every field, see [`platform-defaults.schema.json`](../schemas/platform-defaults.schema.json) and [`tenant-config.schema.json`](../schemas/tenant-config.schema.json).

## How a change takes effect

**Deployed with the Helm chart**: the configuration is stored as a set of immutable ConfigMaps. Changed content means a new name, so the Deployment does a rolling restart and the new Pods use the new configuration. For the steps, see [managing configuration with Git](../integration/gitops-deployment.en.md).

**A directory you mount yourself that changes in place**: the exporter reloads without a restart.

- It scans every 30 seconds (`--reload-interval`). When the content has changed it waits another 300 milliseconds (`--scan-debounce`), then loads. ⚠️ Keep `--scan-debounce` shorter than `--reload-interval`, or the load never happens.
- The new configuration replaces the old one as a whole; you never see half of each.
- When the directory cannot be read, or a tenant is written in two files, nothing changes and the previous configuration stays in use.

⚠️ **One broken tenant file does not keep its old values**: the tenants in that file disappear from `/metrics` and all their threshold alerts stop, while other tenants carry on. `ConfigParseFailure` and `ConfigFilesUnreadable` tell you which kind of problem it is; for what to do, see [troubleshooting](../troubleshooting.en.md).

## Check what is actually in effect

```bash
da-tools guard effective --config-dir conf.d/
```

It lists each tenant's final settings, which file each value came from, and any value that was written but not served, with the reason. To check before merging:

```bash
da-tools validate-config --config-dir conf.d/
```

For the metrics that watch the exporter itself, see the [threshold-exporter README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#監看-exporter).

## Why it is designed this way

- Defaults inherited level by level: [ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md)
- How to nest directories: [ADR-200](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)
- Swapping configuration through immutable ConfigMaps: [ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md)
