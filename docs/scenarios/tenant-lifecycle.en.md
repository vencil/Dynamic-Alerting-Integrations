---
title: "Scenario: Complete Tenant Lifecycle Management"
tags: [scenario, tenant-lifecycle]
audience: [all]
version: v2.9.0
lang: en
---
# Scenario: Complete Tenant Lifecycle Management

> **Language / 語言：** **English (Current)** | [中文](./tenant-lifecycle.md)

> **v2.9.0** | Related docs: [`getting-started/for-platform-engineers.md`](../getting-started/for-platform-engineers.md), [`getting-started/for-tenants.md`](../getting-started/for-tenants.md), [`architecture-and-design.md` §2.1](../architecture-and-design.md)

## Overview

This document describes the complete lifecycle of a tenant in the Dynamic Alerting platform, from **launch** to **offboarding**:

- **Preparation Phase** (Pre-Launch): Assess requirements, plan alert strategy
- **Onboarding Phase**: Establish configuration, deploy rules, verify alerts
- **Operation Phase**: Daily monitoring, threshold tuning, mode management
- **Migration Phase**: Migrate from legacy system (optional)
- **Offboarding Phase**: Complete cleanup and archival

## Lifecycle Flowchart

```mermaid
graph TD
    A["New Tenant Request<br/>DBA submits"] -->|Evaluate| B["Preparation Phase<br/>- Database type<br/>- Exporter plan<br/>- Initial thresholds"]
    B -->|Approved| C["Choose onboarding path"]

    C -->|New system| D["Path 1: New Tenant"]
    C -->|Legacy system| E["Path 2: Migrating Tenant"]

    D -->|onboard| F["Onboarding Phase<br/>- scaffold_tenant.py<br/>- Config generation<br/>- Rule Pack deploy"]
    E -->|migrate| G["Migration Phase<br/>- onboard_platform.py<br/>- migrate_rule.py<br/>- shadow monitoring"]

    F -->|Verify| H["Verify launch<br/>diagnose + check-alert"]
    G -->|Verify| H

    H -->|Pass| I["Operation Phase<br/>- Daily monitoring<br/>- Threshold tuning<br/>- baseline_discovery"]

    I -->|Daily ops| J["Operation State Machine<br/>Normal / Silent / Maintenance"]

    J -->|Migration needed| K["Second migration<br/>If rule conversion<br/>or new exporter"]

    J -->|Offboarding request| L["Offboarding Phase<br/>- deprecate_rule.py<br/>- offboard_tenant.py<br/>- Config cleanup"]

    K -->|Migration complete| J
    L -->|Complete| M["Archive<br/>Retain audit logs"]
```

## Path 1: New Tenant Onboarding (No Migration)

For tenants being set up from scratch (no legacy rule conversion needed).

### Phase 1.1: Preparation (Day -7 ~ -1)

#### 1.1.1 Gather Requirements

```bash
# Confirm with tenant/DBA using form or ticket

□ Tenant name: e.g., db-product-01
□ Database type: PostgreSQL / MySQL / MongoDB / Redis / etc
□ Namespaces: ns-prod, ns-staging (can be multiple)
□ Cluster: Single cluster / Multi-cluster (multi-cluster: use "Multi-Cluster Federation" scenario)
□ Exporter status: Already exists / Need deployment
□ Initial threshold reference: Baseline data / Industry standard / Vendor recommendation
□ Notification recipients: DBA team email / Slack channel / Other
□ Priority: Tier-1 / Tier-2 / Tier-3 (affects alert severity and notification frequency)
□ Special needs: Silent mode planning / Maintenance windows / Custom annotations
```

#### 1.1.2 Initialize Tenant Config Framework

```bash
# Use interactive mode
da-tools scaffold

# Or non-interactive with parameters
da-tools scaffold \
  --tenant db-product-01 \
  --db postgresql \
  --namespaces ns-prod,ns-staging \
  --non-interactive \
  --output-dir scaffold_output
# When --output-dir already exists, that tree must pass da-guard's whole-tree
# check before anything is written: any path da-guard names ends the run with
# exit 2, every such path named, nothing written
# Copy only the tenant file: _defaults.yaml is a template, do not overwrite the
# platform's existing defaults
cp scaffold_output/.scaffold/conf.d/db-product-01.yaml conf.d/

# Output (scaffold_output/):
# - .scaffold/conf.d/db-product-01.yaml (tenant config framework; .scaffold/conf.d/ is a draft, never served)
# - .scaffold/conf.d/_defaults.yaml (root template: dimensions, state_filters, no threshold; do not overwrite the one in conf.d)
# - relabel_configs-db-product-01.txt (Prometheus relabel snippet for multi-namespace mapping)
# - scaffold-report.txt (planning document)
```

#### 1.1.3 Plan Rule Packs and Exporters

`scaffold_output/scaffold-report.txt` lists the Rule Packs for this DB type (all preloaded on the platform). Select required Rule Packs based on DB type (see [Rule Packs README](../rule-packs/README.md)), and confirm corresponding Exporters are deployed or in deployment plan.

#### 1.1.4 Negotiate Initial Thresholds with DBA

Three strategies:

| Strategy | Approach | Use Case |
|----------|----------|----------|
| **A: Platform Defaults** | Use `_defaults.yaml` directly | Quick launch, may need tuning initially |
| **B: Tenant-Specific** | Set values in `conf.d/<tenant>.yaml` | Aligns with operations (recommended) |
| **C: Observe & Adjust** | Start with defaults, then `da-tools baseline --tenant <t> --duration 604800` after 1 week | Most conservative |

### Phase 1.2: Onboarding (Day 0)

#### 1.2.1 Deploy and Verify

```bash
# 1. Verify config correctness
da-tools validate-config --config-dir conf.d/

# 2. Apply config to ConfigMap (see migration-guide §1 for injection methods)
kubectl create configmap threshold-config --from-file=conf.d/ -n monitoring --dry-run=client -o yaml | kubectl apply --server-side --force-conflicts -f -

# 3. One-command comprehensive health check
da-tools diagnose db-product-01
# Expected: ✓ Configuration loaded, ✓ Metrics present, ✓ Alert rules loaded, ✓ Routing configured
```

Verification includes: threshold-exporter loaded, Prometheus metrics present, Rule Pack alert rules evaluating, Alertmanager routing configured.

#### 1.2.2 One-Command Verification

```bash
# Comprehensive health check
da-tools diagnose db-product-01 \
  --prometheus http://localhost:9090

# Expected output:
# ✓ Configuration loaded
# ✓ Metrics present: 50+
# ✓ Alert rules: 15+
# ✓ Operational mode: normal
# ✓ Notification channel: verified
# ✓ Health score: 95%
```

### Phase 1.3: Production Verification (Days 0–3)

```bash
# Monitor for 3 days to ensure no false positives or missed alerts

# Daily check
da-tools diagnose db-product-01

# View live alerts
curl -s http://prometheus:9090/api/v1/alerts | \
  jq '.data.alerts[] | select(.labels.tenant == "db-product-01")'

# Verify notifications arrive
# - Confirm DBA received test notifications
# - Verify notification format is complete and actionable
```

## Path 2: Migrating Tenant (From Legacy System)

For tenants already running on other platforms needing migration to Dynamic Alerting. See scenario "Automated Shadow Monitoring Cutover Workflow".

**Quick summary**:

| Phase | Work | Duration |
|-------|------|----------|
| Prep | onboard_platform.py (scan legacy rules) | 2h |
| Migrate | migrate_rule.py (verbatim migration, tenant isolation injected) | 2h |
| Validate | validate_migration.py (7 days parallel test) | 7d |
| Cutover | cutover_tenant.py (one-click switch) | 30m |

## Phase 2: Operation (Day 4+)

### 2.1 Daily Monitoring and Maintenance

#### 2.1.1 Daily Check

```bash
# Run every morning
da-tools diagnose db-product-01
da-tools check-alert MariaDBHighConnections db-product-01

# Checklist
□ operational_mode: normal / silent / maintenance
□ alert_count: Any abnormal increase or disappearance?
□ metric_lag: Any metric delay?
□ notification_backlog: Notification queue healthy?
```

#### 2.1.2 Weekly Aggregation

```bash
# Generate multi-tenant health report weekly
da-tools batch-diagnose \
  --output weekly-report.json

# Report includes:
# - Health scores for all tenants
# - Alert firing trends
# - Problem tenant list
# - Recommended adjustments
```

### 2.2 Threshold Tuning

#### Detect False Positives

```bash
# Observe historical patterns, get threshold suggestions
da-tools baseline --tenant db-product-01 --duration 604800
# Adjust thresholds in conf.d/<tenant>.yaml based on p95/p99 recommendations
```

#### Detect Missed Alerts

```bash
# Confirm metric exists + rule evaluates + threshold set
da-tools diagnose db-product-01
da-tools check-alert PostgreSQLHighConnections db-product-01
# If threshold too high, lower and verify
```

#### Backtest Threshold Changes

```bash
# Before modifying, backtest impact using historical data (compare new vs old config)
da-tools backtest --config-dir conf.d --baseline conf.d-old --lookback 7d
```

### 2.3 Operational Mode Management

Dynamic Alerting provides Normal / Silent / Maintenance three-state operational modes, all supporting `expires` auto-expiry. For full design and YAML syntax, see [Core Design §2.7](../design/config-driven.en.md#27-three-state-operational-modes).

Common operations:

```bash
# 1. Enable silent mode (during maintenance): positional <tenant> <key> <value>; the key is _silent_mode
#    Patches the ConfigMap directly via hot-reload, bypassing GitOps; waits for every exporter pod to reload and verifies, rolling back otherwise (exit codes: cli-reference §patch-config)
#    ⚠️ A key starting with `_` is checked only for other tenants and parse failures: this tenant's own series changes are just listed on stderr, so a mistake (a wrong `_profile`, say) is not rolled back automatically
#    ⚠️ Replace expires with this maintenance window's end (a future RFC3339 UTC time); 2099 is only a stand-in so the line works as pasted
da-tools patch-config db-product-01 _silent_mode '{target: all, expires: "2099-12-31T23:59:59Z"}'
#    If no expiry is needed, use a scalar instead: warning / critical / all (never ends on its own; clear it manually)
#    da-tools patch-config db-product-01 _silent_mode warning

# 2. Verify current mode (after the exporter reloads and Prometheus scrapes; returns maintenance if the tenant is also in maintenance)
da-tools diagnose db-product-01
# Output includes: "operational_mode": "silent:all" (silent:warning / silent:critical when only one severity is muted;
# the operational_mode field appears only when an active maintenance or silence is found)

# 3. Maintenance done: clear silent mode early
da-tools patch-config db-product-01 _silent_mode disable
```

⚠️ `expires` must be a full RFC3339 timestamp (with `T` and a zone, e.g. `2099-12-31T23:59:59Z`; quoting it is recommended). When the exporter cannot parse it, it logs a WARN (on every scrape) and **ignores the whole setting** — nothing is silenced and alerts keep notifying ([#2000](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2000)); always confirm with the `diagnose` in step 2 above that the tenant really entered silent mode. Common parse failures: a quoted date with no time (`"2099-12-31"`), or a space between date and time (`2099-12-31 23:59:59+00:00`). If `expires` is already in the past, the silence counts as expired as soon as it is written: nothing is muted, and a `da_config_event{event="silence_expired"}` event is emitted instead. Keep a space after `target:`; the JSON form (`{"target": …}`) is not recognized.

Recurring maintenance windows are written in the tenant config and evaluated by the threshold-exporter itself: inside a window, alerts labelled `maintenance: mute` do not fire, with no Alertmanager silence involved ([#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)). Times are UTC, and a window that crosses midnight belongs to the day it starts on; the old `cron` + `duration` form is refused (the whole value is not read and maintenance is not on).

```yaml
tenants:
  db-product-01:
    _state_maintenance:
      recurring:
        - weekdays: [sun]          # sun mon tue wed thu fri sat
          window: "02:00-06:00"    # UTC
          reason: weekly patching
```

## Phase 3: Special Operations

### 3.1 Custom Rules

For tenant-specific monitoring needs not covered by default Rule Packs, deploy custom rules.

```bash
# 1. Write custom rules (Prometheus PromQL), in the tenant's directory: its name is the tenant (#4136)
mkdir -p rule-packs/custom/db-product-01
cat > rule-packs/custom/db-product-01/custom-rules.yaml <<'EOF'
groups:
  - name: custom-db-product-01
    rules:
      - alert: CustomHighQueryTime
        expr: |
          histogram_quantile(0.95,
            sum by(le, tenant) (rate(query_duration_seconds_bucket{tenant="db-product-01"}[5m]))
          ) > 10
        for: 5m
        labels:
          tenant: db-product-01
        annotations:
          summary: "Query latency p95 > 10s on {{ $labels.tenant }}"
          owner: team-product
          expiry: "2027-06-30"
EOF

# 2. Validate custom rules
da-tools lint rule-packs/custom/ --ci

# 3. Deploy: hand the rule file to your Prometheus to load (how depends on your setup: ConfigMap or Helm).
#    It must be loaded by the Prometheus that scrapes the raw metrics: a single Prometheus,
#    or the edge in a federation setup (the raw series are not necessarily federated
#    to central, so loaded centrally this rule may never fire).
#    That Prometheus's rule_files must cover this file (its extension is .yaml).
#    ⚠️ This is a bare groups: rule file, not a k8s object: it cannot be kubectl-applied;
#    the reference stack's projected volume does not mount it either (see below).

# 4. Verify loaded (query the Prometheus that loads it)
curl -s http://prometheus:9090/api/v1/rules | \
  jq '.data.groups[] | select(.name | contains("custom-"))'
```

The reference stack's Prometheus (`k8s/03-monitoring`) reads only the platform Rule Packs' `prometheus-rules-<pack>` ConfigMaps from its projected volume; a custom rule file is not among them. This is the same as [ADR-005](../adr/005-projected-volume-for-rule-packs.en.md)'s handling of the tenant custom-alert ConfigMap `prometheus-rules-custom-alerts`, and the same way the migrated rule file from [`migrate`](../cli-reference.en.md#migrate) is loaded.

### 3.2 Multi-Namespace Tenants

For tenants running across multiple namespaces (prod-ns + staging-ns), specify in config:

```yaml
# conf.d/db-product-01.yaml
tenants:
  db-product-01:
    _namespaces: ["prod-ns", "staging-ns", "canary-ns"]
    # threshold-exporter aggregates metrics from all namespaces
    # E.g., pg_connections aggregates connection counts across all namespaces
```

### 3.3 Cross-Cluster Tenants (Multi-Cluster Scenario)

For tenants with data across multiple K8s clusters, reference "Multi-Cluster Federation" scenario. Core principles:

1. Each edge cluster deploys DB exporters
2. Central collects metrics via federation or remote-write
3. Central manages thresholds and alerting centrally

```yaml
# conf.d/db-product-01.yaml (central)
tenants:
  db-product-01:
    _namespaces: ["prod-ns"]   # which edge namespaces this tenant owns
    pg_connections: "70"
    _routing:
      receiver:
        type: webhook
        url: "https://noc.example.com/asia/alerts"
```

## Phase 4: Offboarding

### 4.1 Prepare and Execute

```bash
# 1. Notify stakeholders (recommend 7-day advance notice)
# 2. Back up config
cp conf.d/db-product-01.yaml conf.d.archive/

# 3. Automated offboarding (recommended)
da-tools offboard db-product-01 --config-dir conf.d            # Pre-check (the default; writes nothing)
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json   # group / view / federation subset references live in the state store, read by tenant-api
da-tools offboard db-product-01 --config-dir conf.d --state state.json --execute  # Execute: deletes conf.d/db-product-01.yaml

# 4. Offboard legacy custom rules (if migrated; without --execute it only previews)
da-tools deprecate custom_pg_connections custom_pg_replication_lag --config-dir conf.d --execute
```

### 4.2 Verify and Archive

```bash
# Confirm tenant fully removed
curl -s 'http://prometheus:9090/api/v1/query?query={tenant="db-product-01"}' | jq '.data.result | length'
# Expected: 0

# Archive backups
tar czf archive/db-product-01-offboarding-$(date +%Y%m%d).tar.gz conf.d.archive/
```

## Common Scenarios

### Scenario A: Standard PostgreSQL Tenant (New Onboarding)

| Item | Content |
|------|---------|
| Tenant name | db-analytics |
| Database | PostgreSQL 13 |
| Namespace | analytics-prod |
| Initial Rule Pack | postgresql (required) + shared (required) |
| Initial thresholds | Use defaults |
| Onboarding time | 1–2 hours |
| First adjustment | Day 3–7 based on operational patterns |

### Scenario B: Multi-Database Tenant (PostgreSQL + Redis)

| Item | Content |
|------|---------|
| Tenant name | db-cache-01 |
| Database | PostgreSQL + Redis (multi-exporter) |
| Initial Rule Pack | postgresql + redis + shared |
| Exporter | postgres_exporter + redis_exporter (dual deployment) |
| Onboarding time | 2–3 hours (dual exporter config) |

### Scenario C: Cross-Cluster Tenant (Multi-Cluster Federation)

| Item | Content |
|------|---------|
| Tenant name | db-global |
| Deployment | 3 edge clusters (Asia + Europe + Americas) |
| Config | One in central, three edge relabel configs |
| Rule Pack | Complete set in central; each edge scrapes exporters |
| Onboarding time | 4–6 hours (3 edge clusters to configure) |
| Reference | "Multi-Cluster Federation" scenario |

### Scenario D: Migrating Tenant (From Legacy System)

| Item | Content |
|------|---------|
| Tenant name | db-legacy |
| Legacy system | Nagios / Zabbix / Custom alerting |
| Migration flow | onboard → migrate → validate (7 days) → cutover |
| Duration | 7.5 days (validation dominates) |
| Reference | "Automated Shadow Monitoring Cutover Workflow" scenario |

## Tool Quick Reference

| Tool | Purpose | Common command |
|------|---------|--------|
| **scaffold_tenant.py** | New tenant onboarding | `--tenant <name> --db <type> --non-interactive --output-dir scaffold_output` (then copy only the tenant file into conf.d, see 1.1.2) |
| **diagnose.py** | Health check | `<tenant> --prometheus <url>` |
| **check_alert.py** | Alert status query | `<alertname> <tenant>` |
| **baseline_discovery.py** | Threshold suggestions | `--tenant <name> --duration 604800` |
| **backtest_threshold.py** | Test threshold changes | `--tenant <name> --metric <key> --old-value 80 --new-value 75` |
| **batch_diagnose.py** | Multi-tenant report | `--output report.json` |
| **lint_custom_rules.py** | Custom rule validation | `rule-packs/custom/` |
| **offboard_tenant.py** | Tenant offboarding | `<name> --config-dir conf.d/ --state <tenant-api state show JSON>` (pre-check only by default, `--execute` deletes; without `--state`, or when a record it uses carries a `problem`, `--execute` also needs `--skip-state-check`; no archiving — `cp` first, see 4.1) |
| **deprecate_rule.py** | Rule offboarding | `rule-name-1 rule-name-2 --config-dir conf.d/ --execute` (without `--config-dir` it points at a path inside the repo) |
| **onboard_platform.py** | Pre-migration scan | `--alertmanager-config <am.yml> --rule-files <rules-dir> --output-dir migration_input/`(on the v2.9.0 image a directory selects no file: give a quoted glob) <!-- image-caveat: v2.9.0 --> |
| **migrate_rule.py** | Verbatim rule migration | `<legacy-rules.yaml> --tenant <name> --owner <owner> --expiry <YYYY-MM-DD> --output-dir migration_output/` |
| **validate_migration.py** | Parallel migration test (compares the sets of alerts the legacy and migrated rules fire) | `--mapping migration_output/.migration/mapping/<tenant>.yaml --watch --auto-detect-convergence` |
| **cutover_tenant.py** | Migration switch | `--tenant <name> --readiness-json file.json --dry-run` |

## Checklist

### Before New Tenant Onboarding

- [ ] Requirements complete (database type, namespaces, notification method)
- [ ] scaffold_tenant.py output reviewed
- [ ] Rule Pack selection confirmed
- [ ] Initial thresholds negotiated (or decision made for defaults+Day 3 tuning)
- [ ] Exporter deployment plan confirmed

### After New Tenant Onboarding

- [ ] validate_config.py passes
- [ ] diagnose.py shows normal output (health score > 80%)
- [ ] Metrics and alert rules verified
- [ ] Alertmanager routing verified
- [ ] DBA received test notification and confirmed

### Before Migrating Tenant Starts

- [ ] onboard_platform.py scan complete
- [ ] migrate_rule.py migration complete, rule file loaded by the Prometheus that scrapes the raw metrics (or the edge)
- [ ] validate_migration.py running
- [ ] Shadow rules deployed
- [ ] Alertmanager shadow route configured

### Before Migrating Tenant Cutover

- [ ] 7 days zero-mismatch (or cutover-readiness.json auto-generated)
- [ ] --dry-run preview confirms correctness
- [ ] On-call SRE confirmed available
- [ ] Rollback plan prepared

### Before Tenant Offboarding

- [ ] Stakeholders notified (7-day advance notice)
- [ ] Config and data backed up
- [ ] Historical data queried and saved
- [ ] No other workflows depend on this tenant

### After Tenant Offboarding

- [ ] offboard_tenant.py executed
- [ ] Archival complete (backups uploaded to long-term storage)
- [ ] Cleanup verified (no orphaned config or rules)

## Interactive Tools

> 💡 **Interactive Tools** — The following tools can be tested directly in the [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/):
>
> - [Tenant Manager](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/tenant-manager.jsx) — Step-by-step tenant lifecycle management and onboarding
> - [Config Diff](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-diff.jsx) — Compare configuration changes during lifecycle
> - [Alert Simulator](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/alert-simulator.jsx) — Test alert firing across tenant phases

## Related Resources

| Resource | Relevance |
|----------|-----------|
| ["Scenario: Complete Tenant Lifecycle Management"](tenant-lifecycle.en.md) | ⭐⭐⭐ |
| ["Verified Scenarios"](verified-scenarios.en.md) | ⭐⭐ |
| ["Scenario: Same Alert, Different Semantics — Platform/NOC vs Tenant Dual-Perspective Notifications"](alert-routing-split.en.md) | ⭐⭐ |
| ["Scenario: Multi-Cluster Federation Architecture — Central Thresholds + Edge Metrics"](multi-cluster-federation.en.md) | ⭐⭐ |
| ["Scenario: Automated Shadow Monitoring Cutover Workflow"](shadow-monitoring-cutover.en.md) | ⭐⭐ |
