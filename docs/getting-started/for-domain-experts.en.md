---
title: "Domain Expert (DBA) Guide"
tags: [getting-started, domain-config]
audience: [domain-expert]
lang: en
---
# Domain Expert (DBA) Guide

> **Language / 語言：** **English (Current)** | [中文](./for-domain-experts.md)

For whoever decides when something should alert: read the platform's alert rules, tune them, and add rules for a new metric or database.

| I want to | Look here |
|---|---|
| See an alert really fire first | [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) |
| Understand a Rule Pack | [The three parts of a Rule Pack](#the-three-parts-of-a-rule-pack) |
| Look up the alerts there are | [Alert reference](../rule-packs/ALERT-REFERENCE.en.md) |
| Add a metric or a database | [Common operations](#common-operations) |
| Bring existing rules in | [Migration guide](../migration-guide.en.md) |
| Decide what is worth an alert | [Alert design basics](../alerting-design-fundamentals.en.md) |

## Who is responsible for what

A Rule Pack is a set of Prometheus rules the platform ships, one file per database (such as `rule-packs/rule-pack-mariadb.yaml`).

- **You** own the rules: the PromQL, and what each threshold means and should be.
- **Tenants** own the numbers: they set thresholds in their own file and never touch the rules.

## The three parts of a Rule Pack

Using MariaDB connection usage as the example.

### 1. Turn the raw metric into one value per tenant

```yaml
- record: tenant:mysql_connection_usage:percent
  expr: |
    max by(tenant, da_cluster) (
      100 * mysql_global_status_threads_connected
      / (mysql_global_variables_max_connections > 0)
    )
# ...
- record: tenant:mysql_slow_queries:rate5m
  expr: sum by(tenant, da_cluster) (rate(mysql_global_status_slow_queries[5m]))
```

You write the metric name alone; `make rulepack-regen` replaces it in the pack with the read that finds the tenant (see [ADR-402](../adr/402-tenant-mapping-topologies.en.md#tenant-attribution-of-database-metrics)). The name is always `tenant:<metric>:<function>`. Usage takes `max` (the fullest instance); a rate takes `sum` (the total of the cluster).

### 2. Read the tenant's threshold

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- record: tenant:alert_threshold:mysql_connection_usage_percent
  expr: max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"})
# ...
- record: tenant:alert_threshold:mysql_connection_usage_percent_critical
  expr: max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="critical"})
```

`mysql_connection_usage_percent` in the tenant file is split at its first `_` into `component="mysql"` and `metric="connection_usage_percent"`; one ending in `_critical` has the same labels plus `severity="critical"`.

- ⚠️ Write the split `component` and `metric`. `metric="mysql_connection_usage_percent"` never matches anything.
- Use `max by(tenant)`, not `sum`: with two exporter replicas, `sum` doubles the threshold.

### 3. Compare them, and alert when it is exceeded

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
  labels:
    severity: warning
    maintenance: mute
    alert_source: tenant
    metric_group: "mysql_connection_usage_percent"
    tenant: "{{ $labels.tenant }}"
  annotations:
    summary: "High connections on {{ $labels.tenant }}"
    summary_zh: "{{ $labels.tenant }} 連線數過高"
    platform_summary: "[{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}] {{ $labels.tenant }}: connection threshold breached — review connection pool sizing"
    platform_summary_zh: "[{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}] {{ $labels.tenant }}：連線數閾值超出 — 檢查連線集區大小設定"
# ...
    runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
```

- When a tenant sets the threshold to `"disable"`, or it has no value, there is nothing to compare with and the alert does not fire.
- `maintenance` is required: `mute` means quiet during maintenance, `page` means it still fires. A tool writes the `unless` at the end of `expr` from it; do not write that by hand.
- The long template in `annotations` looks up the runbook, owner and tier the tenant filled in. Copy it as it is.
- `summary` is written for the tenant, `platform_summary` for the NOC.

Why it is built this way is in [Rule Pack design](../design/rule-packs.en.md).

> 💡 The [Rule Pack Matrix](../assets/jsx-loader.html?component=rule-pack-matrix) compares the metrics each pack covers; the [PromQL Tester](../assets/jsx-loader.html?component=promql-tester) finds the rule for an expression.

## Common operations

### Change a platform default

Edit `rule-packs/threshold-registry.yaml`, then regenerate:

```bash
make rulepack-regen
```

When only one tenant needs another value, change that tenant's file; see the [Tenant Guide](for-tenants.en.md#adjusting-thresholds). To try a value against history:

```bash
da-tools backtest --tenant my-tenant --metric mysql_connection_usage_percent \
  --old-value 80 --new-value 90 --lookback 7d --prometheus http://localhost:9090
```

### Add a metric to an existing Rule Pack

1. In `<db>-normalization`, add a rule that prepares the raw metric.
2. In `<db>-threshold-normalization`, add a rule that reads the threshold. For a critical level, add another for `<key>_critical`.
3. Write the alert in the shape of part 3.
4. Declare the threshold under `keys:` in `rule-packs/threshold-registry.yaml`. `arming: default` means the platform gives a value; `operator` means the tenant sets it.
5. Regenerate and check:

```bash
make rulepack-regen
python3 scripts/tools/lint/check_threshold_reachability.py --ci   # every threshold an alert reads is declared
python3 scripts/tools/lint/check_threshold_registry.py --ci       # the generated files are up to date
```

⚠️ A threshold that is not declared has no effect, even if a tenant sets it.

### Create a new Rule Pack

First see whether a [recipe](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md) is enough; it needs no rules. If not, add `rule-packs/rule-pack-<db>.yaml` from the [template in Rule Packs](../rule-packs/README.md), register it under `packs:` in `threshold-registry.yaml`, then do steps 4 and 5 above.

### Bring existing rules in

```bash
da-tools onboard --rule-files rules/ -o onboard_output/          # analyse the existing rules
da-tools migrate rules/alert.yml --tenant db-a \
  --owner team-db --expiry 2027-03-31 -o migration_output/       # move as is, adding only tenant isolation
```

Then run them next to the old rules and switch once they agree; the steps are in [Shadow comparison and cutover](../shadow-monitoring-sop.en.md).

### Check rules a tenant wrote

```bash
da-tools lint rule-packs/custom/ --policy .github/custom-rule-policy.yaml --ci
```

It stops expressions that cost too much, ones that lose the `tenant` label, and alerts without an `owner` or an `expiry`. Without `--ci` it returns 0 even when it finds errors. When to write your own rule, and how to review such rules, is in [Custom rule governance](../custom-rule-governance.en.md).

### Make every tenant follow a rule

Write `_policies` in `_defaults.yaml`:

```yaml
_policies:
  - name: require-routing
    target: "_routing"
    operator: required
    severity: error
  - name: connection-usage-cap
    target: "mysql_connection_usage_percent"
    operator: lte
    value: 95
    severity: warning
```

```bash
da-tools evaluate-policy --config-dir conf.d --ci
```

`severity: warning` is only reported and does not fail `--ci`. The operators and conditions are in the [CLI reference](../cli-reference.en.md#evaluate-policy).

## FAQ

**May I edit the shipped rules directly?** Change `rule-packs/` in a pull request. If you only edit your deployed copy, the next update overwrites it.

**Several tenants should share a set of thresholds?** Use a profile; see the [Platform Engineer Guide](for-platform-engineers.en.md#share-settings-between-tenants).

**Can a threshold change with the time of day?** Yes, in the tenant's own file; see [how to write a threshold](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#閾值的寫法).
