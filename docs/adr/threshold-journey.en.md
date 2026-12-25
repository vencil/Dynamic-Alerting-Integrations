---
title: "The Journey of One Threshold"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: en
---
# The Journey of One Threshold

> **Language / 語言：** **English (Current)** | [中文](./threshold-journey.md)

This page follows one number through the whole platform: from tenant `shop` writing "tell me when MariaDB connections go above 70%" to the person on call receiving a notification. Each step says only what happens; why it is designed that way is in the ADR it links to. Afterwards, back in the [reading order](README.en.md#reading-order), you will know which part of the road each ADR is about.

```mermaid
flowchart LR
    A["1. Write the setting<br/>YAML in conf.d"] --> B["2. Apply the defaults"]
    B --> C["3. Deliver to the cluster"]
    C --> D["4. Become a metric<br/>threshold-exporter"]
    D --> E["5. Compare with real usage<br/>Prometheus"]
    E --> F["6. Send the notification<br/>Alertmanager"]
    C -- "_routing becomes a route" --> F
```

## 1. Write the setting

`shop` is a **tenant**: a group of services that share one alerting configuration. By default one Kubernetes namespace is one tenant; when metrics are scraped, the namespace's name is written into the `tenant` label, and every later step tells tenants apart by that label ([ADR-402](402-tenant-mapping-topologies.en.md); for the characters a name may use, see [ADR-202](202-single-source-for-the-legal-tenant-id-character-set.en.md)).

A tenant's configuration is a YAML file in the `conf.d/` directory tree. `shop` belongs to finance, so its file is `conf.d/finance/shop.yaml` ([ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)):

```yaml {.quote src="tests/fixtures/threshold-journey/conf.d/finance/shop.yaml"}
tenants:
  shop:
    mysql_connection_usage_percent: "70"
    mysql_connection_usage_percent_critical: "90"
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/shop"
```

It says three things: raise a warning when connections go above 70% of the limit, raise a critical alert above 90%, and send notifications to this webhook.

You can edit the file yourself or change it in the portal, the platform's web interface. In that case tenant-api, the portal's backend, checks permissions and opens a PR for you; once merged, the change still has to be deployed (step 3) before it takes effect. A local trial can be set to commit directly instead ([ADR-301](301-tenant-api-writes-tenant-config-back-to-git.en.md), [ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)).

## 2. Apply the defaults

`shop` wrote only the values it cares about; the levels above fill in the rest. One threshold may be set at several levels, and the one closest to the tenant wins ([ADR-201](201-conf-d-defaults-are-inherited-level-by-level.en.md)):

| Level | Warning threshold for connection usage |
|---|---|
| Built into the platform | 80 |
| `conf.d/finance/_defaults.yaml` | 75 |
| `conf.d/finance/shop.yaml` | **70** ← this one is used |

Another finance tenant that writes nothing gets 75. The root of `conf.d/` may also hold a `_defaults.yaml` for every tenant; this example has none. One Go parser reads the files and applies the levels, and every other program asks it for the result, so there are never two interpretations ([ADR-203](203-conf-d-is-parsed-once.en.md)).

## 3. Deliver to the cluster

A file merged into Git has no effect until it is deployed. The same `conf.d/` tree goes two ways:

- **Thresholds** go to threshold-exporter, the service that turns thresholds into metrics. One command splits the whole tree into a few immutable ConfigMaps; the deployment applies them first and then upgrades the chart. threshold-exporter then restarts pod by pod: an old pod leaves only after a new one has read its configuration and started serving ([ADR-207](207-configuration-split-into-immutable-configmaps.en.md)).
- **`_routing`** goes to Alertmanager. The route generator (`da-tools generate-routes`) turns the `_routing` of all tenants into one Alertmanager configuration, which is deployed separately ([ADR-403](403-operator-native-integration-path.en.md)).

Alerting rules are not part of this: they are installed with the platform and do not change with tenant configuration.

## 4. Become a metric

threshold-exporter reads the configuration and serves every threshold as a Prometheus metric. The two numbers of `shop` become:

```text {.quote src="tests/fixtures/threshold-journey/metrics.txt"}
user_threshold{component="mysql",metric="connection_usage_percent",severity="critical",tenant="shop"} 90
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="shop"} 70
```

This is the key to the whole design: **a threshold is data, not a number written into a rule.** Adding a tenant or changing a threshold therefore touches no alerting rule, and all tenants share one set of rules.

## 5. Compare with real usage

Meanwhile, the MariaDB exporter keeps reporting the current number of connections and the limit. Prometheus first uses rules the platform ships to reduce each side to one number per tenant:

- `tenant:mysql_connection_usage:percent`: connections ÷ limit, taking the busiest database when there are several.
- `tenant:alert_threshold:mysql_connection_usage_percent`: the warning threshold from step 4, that is, 70.

Then it compares them, matching both sides by the `tenant` label:

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- alert: MariaDBHighConnections
  expr: |
    (
      tenant:mysql_connection_usage:percent
      > on(tenant) group_left
      tenant:alert_threshold:mysql_connection_usage_percent
    )
    unless on(tenant)
    (user_state_filter{filter="maintenance"} == 1)
  for: 2m
```

How to read it: the alert fires when, for 2 minutes, this tenant's connection usage is above its own threshold and the tenant is not in maintenance. `user_state_filter` is the flag threshold-exporter serves when a tenant turns maintenance on in its configuration ([ADR-107](107-alerts-during-planned-maintenance-and-operations.en.md)). A rule of the same shape handles critical and compares with 90.

Suppose usage at `shop` keeps climbing:

| Connection usage | Alerts firing |
|---|---|
| 60% | None |
| 78% | Warning. The built-in 80 would not fire yet; the 70 that `shop` wrote does |
| 93% | Warning and critical |

## 6. Send the notification

A firing alert goes to Alertmanager. Where it is sent comes from `_routing` in step 1. The route generator turns it into a route (if `tenant` is `shop`, hand it to `tenant-shop`) plus the receiver `tenant-shop`:

```yaml {.quote src="tests/fixtures/threshold-journey/alertmanager.golden.yml"}
- matchers:
  - tenant="shop"
  receiver: tenant-shop
```

```yaml {.quote src="tests/fixtures/threshold-journey/alertmanager.golden.yml"}
- name: tenant-shop
  webhook_configs:
  - url: https://hooks.example.com/shop
```

At 78% the person on call receives the warning. At 93% both alerts exist, but from then on only the critical one is notified: when the serious alert for the same tenant and the same metric is already there (both rules carry the same `metric_group` label), the reminder is no longer sent ([ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md)). Only the notification is held back; both alerts stay in Prometheus' records and can be looked up later.

## Side roads

The main road is these six steps. Most other ADRs describe what happens when one step meets a special case:

| If… | At step | Read |
|---|---|---|
| Old and new versions of a container need different CPU or memory thresholds | 1, 5 | [ADR-102](102-version-aware-thresholds-via-a-version-label.en.md) |
| Several tenants share one Oracle or DB2, and each wants the alerts of its own tablespaces | 1, 5 | [ADR-110](110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md) |
| The platform does not ship the alert you want | 1, 5 | [ADR-105](105-custom-alert-engine.en.md) |
| A group of tenants shares routing or has compliance limits | 1, 6 | [ADR-104](104-cross-domain-routing-profiles-and-domain-policies.en.md) |
| Planned maintenance is coming and nobody wants the noise | 1, 5, 6 | [ADR-107](107-alerts-during-planned-maintenance-and-operations.en.md) |
| Prometheus or Alertmanager itself is down | 5, 6 | [ADR-106](106-alerting-plane-self-liveness.en.md) |
| There are several clusters | 3, 5, 6 | [ADR-401](401-multi-cluster-deployment.en.md) |
| The Prometheus Operator manages rules and Alertmanager configuration | 3, 6 | [ADR-403](403-operator-native-integration-path.en.md) |

Next, start with the first section of the reading order: [ADR-402 Tenant Mapping Topologies](402-tenant-mapping-topologies.en.md).
