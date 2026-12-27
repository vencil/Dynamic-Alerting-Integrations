---
title: "Writing Thresholds"
tags: [thresholds, config-driven, reference]
audience: [tenant, platform-engineer]
version: v2.9.0
lang: en
parent: config-driven.en.md
---
# Writing Thresholds

> **Language / 語言：** [中文](./thresholds.md) | **English (Current)**

Thresholds go in the tenant file, one key per line. For which value applies when you leave a key out, and where files go, see [how configuration works](config-driven.en.md). For the available keys and the platform's values, see the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md).

```yaml
tenants:
  shop:
    mysql_connection_usage_percent: "70"           # warning above 70%
    mysql_connection_usage_percent_critical: "90"  # critical above 90%
    container_memory: "disable"                    # do not want this alert
```

Numbers are decimal, such as `70`, `-1.5` or `1e3`, and are quoted in tenant files. `1_000`, `0x1F`, `NaN` and `Inf` are not numbers here.

## Warning and critical

| You want | Write |
|---|---|
| Warning only | `<key>: "70"`; when the platform defaults have `<key>_critical`, also add `<key>_critical: "disable"` |
| Both levels | `<key>: "70"` plus `<key>_critical: "90"` |
| Critical only | `<key>: "90:critical"`, and no `<key>_critical` |
| Critical off | `<key>_critical: "disable"` |
| Everything off | `<key>: "disable"`; `<key>_critical` and per-label values are switched off too |

- ⚠️ Do not write both `"90:critical"` and `<key>_critical`. They become the same metric, and the whole `/metrics` page fails.
- `"disable:critical"` does not switch off critical; it is an unreadable value.
- `<key>_critical` fires only if the rule pack has a matching critical alert; the alert reference shows which do.

When both levels fire, only critical is notified by default; see [severity dedup](tenant-reserved-keys.en.md#severity-dedup).

## By time of day

When a nightly batch pushes connections up, use a looser value for those hours:

```yaml
tenants:
  shop:
    mysql_connection_usage_percent:
      default: "70"
      overrides:
        - window: "14:00-22:00"    # UTC; 22:00–06:00 in Taipei
          value: "90"
```

- ⚠️ Times are in **UTC**, as `HH:MM-HH:MM`. A window may cross midnight, such as `22:00-06:00`.
- The end minute is not included: `01:00-09:00` lasts until 08:59.
- When windows overlap, the one written first wins. A window fully covered by earlier ones never applies, and the checks refuse it.
- `value` may also be `"disable"`, which switches the alert off for those hours only.
- Only thresholds can be written this way. For weekly maintenance, see [maintenance](tenant-reserved-keys.en.md#maintenance-alerts-do-not-fire).

## With an expiry

Give a temporary change an end time, so nobody has to remember to undo it:

```yaml
tenants:
  shop:
    mysql_replication_lag:
      default: "300"
      expires: "2099-01-31T00:00:00Z"
      reason: "database move"
```

After it expires, the value from the next level applies (platform file, profile, `_defaults.yaml`, built-in value), and a `TenantConfigEvent` alert reminds you to delete the block. ⚠️ If no other level has a value, the expired value **stays in use**, so the alert does not disappear silently.

## By label

One key can have different values per label. Quote the key:

```yaml
tenants:
  shop:
    "container_cpu{version='v2'}": "90"
```

⚠️ **First make sure the rules use that label.** In the shipped rule packs, only `container_cpu` and `container_memory` are compared per `version`; see [version-aware thresholds](../integration/version-aware-thresholds.en.md). The other packs compare per tenant and ignore labels; to alert on a single instance, use a [custom alert](custom-alerts.en.md).

When your own rules read a label, the platform team first declares it in the root `_defaults.yaml`; an undeclared label is not served:

```yaml
dimensions:
  oracle_tablespace_used_percent: [tablespace, tablespace_re]
```

```yaml
tenants:
  shop:
    "oracle_tablespace_used_percent{tablespace='USERS'}": "85"
    "oracle_tablespace_used_percent{tablespace=~'SYS.*'}": "95"
```

With `=~` and a regular expression, the served label name gets a `_re` suffix and its value is the expression:

```text
user_threshold{component="oracle",metric="tablespace_used_percent",severity="warning",tablespace_re="SYS.*",tenant="shop"} 95
```

The exporter does no matching; your rule does it with `label_replace` and `=~`.

## What happens when a value is wrong

One bad value does not stop the exporter, so let `da-tools validate-config` catch it in CI:

| What is wrong | What the exporter does |
|---|---|
| Unreadable value | Uses the root `_defaults.yaml` value, or else the platform's built-in value; with neither, it serves nothing and the alert never fires. ⚠️ It does not use the value from a subdirectory or a profile |
| Unreadable `_critical` or per-label value | Does not serve that one |
| Malformed window, or start equal to end | Ignores that window |
| Misspelled key, or undeclared label | Serves nothing |

If CI did not catch it, look at `not_served` in `da-tools guard effective --config-dir conf.d/`: it lists every value that was not served as written, and why.
