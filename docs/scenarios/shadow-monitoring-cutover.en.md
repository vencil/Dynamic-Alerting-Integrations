---
title: "Scenario: Shadow Monitoring — From Alert Health Assessment to Automated Cutover"
tags: [scenario, shadow-monitoring, cutover, alert-quality]
audience: [platform-engineer, sre, devops, tenant]
version: v2.9.0
lang: en
---
# Scenario: Shadow Monitoring — From Alert Health Assessment to Automated Cutover

> **Language / 語言：** **English (Current)** | [中文](./shadow-monitoring-cutover.md)

> **v2.9.0** | Related docs: [`shadow-monitoring-sop.md`](../shadow-monitoring-sop.md), [`migration-guide.md`](../migration-guide.md), [`CLI Reference`](../cli-reference.en.md)

This guide covers the end-to-end workflow from alert quality assessment through full migration cutover: Phase 0 (assessment) → Phase 1–6 (migration & cutover).

## Phase 0: Alert Quality Assessment (No Deployment Required)

Before deciding to migrate, use `da-tools alert-quality` to quantify your existing alert health. This tool connects directly to your existing Prometheus — no Dynamic Alerting components need to be deployed.

### Quality Metrics

| Metric | Measures |
|--------|----------|
| **Noise Score** | Firings per time unit |
| **Stale Score** | Days since last fire |
| **Resolution Latency** | Average firing → resolved time |

The report marks each alert GOOD / WARN / BAD; the thresholds are constants in `alert_quality.py` and are not copied here.

### Run Quality Scan

```bash
# Scan all tenants, analyze past 30 days
docker run --rm --network host \
  ghcr.io/vencil/da-tools:v2.9.0 alert-quality \
  --prometheus http://localhost:9090 \
  --period 30d

# Single tenant + JSON output
da-tools alert-quality --prometheus http://localhost:9090 --period 30d \
  --tenant db-a --json > audit-report.json
```

### Decide Based on Results

| Score Range | Recommended Action |
|-------------|-------------------|
| **80–100** | Existing alert quality is good. Evaluate if you need Dynamic Alerting's governance and multi-tenant capabilities |
| **50–79** | Room for improvement. Gradually migrate WARN/BAD alerts to benefit from auto-suppression + scheduled thresholds |
| **0–49** | Systematic alert overhaul needed. Proceed to full Shadow Monitoring → Cutover workflow (Phase 1–6) |

Optional: Integrate quality scanning into CI (weekly cron job) to track alert quality trends.

---

## Problem

Organizations migrating from legacy alerting systems (vendor-specific rule sets or manual threshold maintenance) face core risks:

- **Rule behavior discrepancies**: Are new rules truly equivalent to old ones? Do they produce identical metrics?
- **Downtime-free migration**: Cannot interrupt alerting services during cutover
- **Long verification windows**: New and old rules must run in parallel for 1–2 weeks of observation
- **Manual cutover is error-prone**: Multiple system interactions (Prometheus rules, Alertmanager, ConfigMap reloads) create operational complexity

## Solution: Automated Shadow Monitoring Cutover

Dynamic Alerting provides an end-to-end migration workflow:

1. **Compliance scanning** (`onboard_platform.py`) — Parse the legacy Alertmanager config and rule files, generate routing snippets and a migration plan
2. **Rule migration** (`migrate_rule.py`) — Migrate old rules verbatim into migrated rules (tenant isolation injected into every selector; the alerts carry a `da_migrated: "true"` label)
3. **Parallel validation** (`validate_migration.py`) — Continuously compare new vs old outputs until auto-detecting convergence
4. **One-click cutover** (`cutover_tenant.py`) — In order: stop the shadow monitor job, delete the old recording rules, write `_routing_migrated: active` into the tenant's conf.d file and print the command that re-generates the routes, then confirm the tenant's threshold metrics exist
5. **Rollback** — The tool has no automatic rollback; if cutover fails, restore by hand per [Shadow Monitoring SOP §7.2](../shadow-monitoring-sop.en.md) (`cutover_tenant.py` prints the same pointer when it fails)

## Workflow Diagram

```mermaid
graph LR
    A["Existing Alerts<br/>(Legacy System)"] -->|Import| B["onboard_platform.py<br/>Reverse-engineer"]
    B -->|Generate| C["migration-plan.csv<br/>Migration plan"]
    C -->|Reference| D["migrate_rule.py<br/>Migrate rules"]
    D -->|Deploy| E["New Rules<br/>da_migrated: true<br/>(AM sends to migrated-alerts-shadow)"]
    A -->|Run in parallel| E
    E -->|Validate| F["validate_migration.py<br/>--watch continuous check"]
    F -->|7+ days zero delta| G["cutover-readiness.json<br/>Auto-generated<br/>(auto-detect-convergence)"]
    G -->|Manual confirm| H["cutover_tenant.py<br/>--readiness-json<br/>--dry-run"]
    H -->|Preview| I{Looks good?}
    I -->|Yes| J["cutover_tenant.py<br/>Execute cutover"]
    I -->|No| K["Adjust config<br/>Re-validate"]
    K -->|Re-check| F
    J -->|Step 1–2| L["Stop shadow-monitor job<br/>Delete old recording rules"]
    L -->|Step 3| M["conf.d tenant file:<br/>_routing_migrated: active"]
    M -->|Step 4| N["Re-generate routes<br/>generate-routes"]
    N -->|Step 5| O["Confirm tenant threshold metrics<br/>count(user_threshold)"]
    O -->|Pass| P["Cutover complete ✓"]
    O -->|Fail| Q["Manual rollback<br/>(SOP §7.2)"]
    Q -->|Restore| E
```

## Key Decision Points

### 1. Convergence Detection

The legacy rules and the migrated rules are deemed to "behave the same" when:

| Condition | Verification | Notes |
|-----------|--------------|-------|
| **Same alert sets** | In every round's window both sides fired the same alert series (firing and pending compared apart), with a clean pre-check and nothing unverifiable | Comparison key and tenant ownership: [validate](../cli-reference.en.md#validate) |
| **Continuous period** | 7 consecutive days of zero mismatches | Spans full business week |
| **Peak/valley coverage** | Timestamps cover peak and off-peak hours | Validates scaling scenarios |
| **All tenants** | Every tenant has validation data | No orphaned tenants |
| **Operational mode** | normal (not silent/maintenance) | Ensures platform runs normally |

**Auto-convergence detection** :

```bash
# validate_migration.py auto-detects and generates cutover-readiness.json
python3 scripts/tools/ops/validate_migration.py \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://localhost:9090 \
  --watch --interval 300 --rounds 4032 \
  --auto-detect-convergence --stability-window 5
  # stability-window=5: 5 consecutive clean rounds (every rule loaded, a clean pre-check, no mismatch, nothing unverifiable) → convergence declared; this only shows the flags: 5 rounds cover about 4 × --interval, the 7-day setting is in Phase 3
```

Output: `validation_output/cutover-readiness.json` (fields `ready`, `timestamp`, `tenant`, `round_count`, `stability_window`, `clean_rounds`, `last_round`, `recommendation`). `cutover` accepts only a readiness of the same tenant. Use `da-tools shadow-verify convergence --readiness-json <path>` to auto-interpret.

### 2. Comparison Window

`validate` compares alert sets, not values, so there is no tolerance to tune. Each round both sides query `max_over_time(ALERTS{…}[<interval>])`, the series that fired within this round's window; the window is `--interval`. A window rather than an instant value, because instant values raise false mismatches when the two Prometheus servers evaluate out of phase; the cost is that a lag shorter than one round is not seen.

| Setting | Constraint |
|---------|------------|
| `--interval` | Neither side's rule groups may be evaluated less often (the window could hold no evaluation), or the exit code is 2 |
| `--prometheus` | The Prometheus holding the migrated rules |
| `--legacy-prometheus` | The Prometheus holding the legacy rules; defaults to `--prometheus` |

With the legacy rules still on the customer's original Prometheus, name the two sides apart:

```bash
python3 scripts/tools/ops/validate_migration.py \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://edge-prometheus:9090 \
  --legacy-prometheus http://legacy-prometheus:9090 \
  --watch
```

### 3. Rollback Triggers

Post-cutover, these conditions call for an immediate manual rollback per [SOP §7.2](../shadow-monitoring-sop.en.md) (the tool has no automatic rollback):

| Condition | Detection | Rollback action |
|-----------|-----------|-----------------|
| **Alert firing mismatch** | `check-alert` returns firing state discrepancy | Restore old rules + re-run validate |
| **Notification delivery failure** | Alertmanager queue backlog or webhook errors | Restore old AM config |
| **Tenant mode anomaly** | `diagnose` shows operational_mode ≠ normal | Halt cutover, retry after recovery |
| **Metric missing** | New rule metrics suddenly stop | Restore old rules, check Prometheus |

## Step-by-Step Workflow

### Phase 1: Preparation (Day -1)

```bash
# 1.1 Back up current alert config
cp -r conf.d conf.d.bak
cp -r alertmanager.yml alertmanager.yml.bak

# 1.2 Scan and analyze current config
python3 scripts/tools/ops/onboard_platform.py \
  --alertmanager-config alertmanager.yml \
  --rule-files /path/to/old_rules/ \
  --output-dir migration_input/
# --rule-files takes files or directories (one or more) and expands no glob;
# a directory is walked for *.yaml / *.yml
# On the v2.9.0 image a directory selects no file: give a quoted glob ('/path/to/old_rules/*.yaml')
# Output (migration_input/):
#   - onboard-hints.json (tenant list, routing hints, DB types; written only when
#     the Alertmanager config has tenant routes)
#   - phase1-routing/routing-summary.csv: routing summary per tenant route
#   - .onboard/conf.d/<tenant>.yaml: a routing snippet (a draft, never served)
#   - phase2-rules/migration-plan.csv (per old alert rule: metric, threshold, suggested
#     aggregation, and status: perfect converts directly / complex needs a human check / unparseable)
#   - .onboard/conf.d/_defaults.yaml (platform defaults inferred from the old
#     thresholds; includes complex rules' thresholds — check each before merging)

# 1.3 Verify environment readiness
python3 scripts/tools/ops/validate_config.py \
  --config-dir conf.d/ \
  --policy .github/deployment-policy.yaml
```
<!-- image-caveat: v2.9.0 -->

> Running `validate_config.py` directly needs da-guard: run `make da-guard-build` and set `DA_GUARD_BINARY=.build/da-guard` first (the da-tools image ships it); see [validate-config's prerequisite](../cli-reference.en.md#validate-config).

### Phase 2: Transformation (Day 0)

> Running `migrate_rule.py` directly needs three binaries, da-read, da-guard and da-crdecode: build them and set the variables as in [the migration guide §4](../migration-guide.en.md#4-migrate-existing-rules-da-tools-migrate).

```bash
# 2.1 Execute rule migration (input is one tenant's legacy Prometheus rule file, one file per run)
python3 scripts/tools/ops/migrate_rule.py /path/to/old_rules/alerts.yaml \
  --tenant db-a --owner team-db --expiry 2027-03-31 --output-dir migration_output/
# Output (migration_output/):
#   - .migration/migrated/db-a/rules.yml (rules kept verbatim, tenant isolation injected; alerts
#     carry the da_migrated: "true" label and owner / expiry annotations, plus
#     MigratedRulesExpiring, which carries no da_migrated)
#   - .migration/mapping/db-a.yaml (each rule's selectors before and after injection;
#     validate_migration reads it through --mapping)
#   - migration-report-db-a.txt (migration report)
# Platform-level rules that select no single tenant (kube_node_*, up) are refused: exit 2,
# nothing written.
# ⚠️ The migrate in the v2.9.0 image is still the old conversion engine (platform
#    recording / alert rules, a tenant conf.d file, prefix-mapping.yaml); on that image
#    the outputs in this section do not apply.

# 2.2 Deploy the new rules (shadow state): hand the rule file to the Prometheus that
#     scrapes the raw metrics (the edge in a federation setup) to load
#     (environment-specific: ConfigMap or Helm)

# 2.3 Re-generate the Alertmanager routes: the shadow route of migrated alerts (da_migrated="true")
#     is generated by generate-routes and goes to migrated-alerts-shadow, which notifies no one; do not hand-write it
da-tools generate-routes --config-dir conf.d --apply

# 2.4 Reload Prometheus and Alertmanager
kubectl rollout restart deployment prometheus -n monitoring
kubectl rollout restart deployment alertmanager -n monitoring
```
<!-- image-caveat: v2.9.0 — the "migrate in the v2.9.0 image" comment in the block above -->

### Phase 3: Validation (Days 1–14)

`validate_migration.py` reads the `.migration/mapping/db-a.yaml` migrate writes and makes the comparisons below every round by itself, with no manual query (**matching alert counts are not convergence**: it compares every alert series):

1. **Whether the rules are loaded**: the legacy side must have the same-named alert rules without `da_migrated` loaded, the migrated side the migrated rules of `db-a`; a side without them, or a rule group evaluated less often than `--interval`, is exit code 2.
2. **Whether each selector selects data**: every `legacy` / `pinned` pair in the mapping is counted once on its side. Legacy with series and pinned with none is an injection that selects nothing (commonly a recording rule of another rule file whose producer does not write `tenant`): exit code 2, named; neither side with series → unverifiable.
3. **The alerts' label sets**: both sides query `max_over_time(ALERTS{…}[<interval>])`, firing and pending compared apart. The comparison key is (tenant, `da_cluster`, alertname, state) plus the series' other labels, with `tenant`, `da_migrated` and `alertstate` removed (the series' own `component` is kept). The legacy side's tenant is the alert's `tenant`, else its `namespace`; neither → unverifiable; a legacy alert of another tenant is listed as `other_tenant`, not a mismatch. The added expiry alert `MigratedRulesExpiring` (`added: true` in the mapping) has no legacy counterpart and is not compared.

What cannot be verified never passes; cutting over then takes `cutover --force`.

```bash
# 3.1 Start parallel validation (2017 consecutive clean rounds write cutover-readiness.json and stop: after the first round each round waits 300 s, so 2017 rounds = 2016 waits = at least 7 days; convergence counts rounds. The queries of each round leave small gaps between windows: the coverage is not seamless)
python3 scripts/tools/ops/validate_migration.py \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://localhost:9090 \
  --watch --interval 300 --rounds 4032 \
  --auto-detect-convergence --stability-window 2017 \
  -o validation_output/

# 3.2 Daily inspection (automated via shadow-verify)
da-tools shadow-verify runtime \
  --report-csv validation_output/validation-report.csv \
  --prometheus http://localhost:9090
# A mismatch or an unverifiable row is a FAIL; see shadow-monitoring-sop.md §5 for troubleshooting
```

### Phase 4: Pre-Cutover Verification (Day 14+)

```bash
# 4.1 Convergence verification
da-tools shadow-verify convergence \
  --report-csv validation_output/validation-report.csv \
  --readiness-json validation_output/cutover-readiness.json \
  --prometheus http://localhost:9090

# 4.2 Dry-run mode (--dry-run)
python3 scripts/tools/ops/cutover_tenant.py \
  --readiness-json validation_output/cutover-readiness.json \
  --tenant db-a --config-dir conf.d \
  --prometheus http://localhost:9090 \
  --dry-run

# Expected output (stderr; lists the kubectl commands it would run and the file step 3 would write, changes and writes nothing):
# ▸ Stop Shadow Monitor Job...
#   [dry-run] kubectl delete job shadow-monitor -n monitoring --ignore-not-found=true
#   ✓ (dry-run)
# ▸ Remove old Recording Rules...
#   [dry-run] kubectl delete configmap prometheus-rules-old -n monitoring --ignore-not-found=true
#   ✓ (dry-run)
# ▸ Set _routing_migrated: active in conf.d...
#   [dry-run] would write conf.d/db-a.yaml: tenants.db-a._routing_migrated: active
#   ✓ (dry-run)
# ▸ Print the Alertmanager route re-generation commands...
#   Re-generate the Alertmanager routes from the same conf.d root; until then the tenant's migrated alerts still go to migrated-alerts-shadow:
#     da-tools generate-routes --config-dir conf.d --apply --namespace monitoring
#     # GitOps: da-tools generate-routes --config-dir conf.d --output-configmap --namespace monitoring --base-config <your-alertmanager.yml> -o <file>, then commit and apply it
#   ✓ routes NOT yet re-generated: run one of the commands above
# ▸ Verify tenant health...
#   [dry-run] query http://localhost:9090 for tenant=db-a health
#   ✓ (dry-run)
#
# ✅ Cutover steps completed.
# ⚠️  The tenant's migrated alerts still go to migrated-alerts-shadow until the routes are re-generated: run the generate-routes command of step 4.
# Next: run 'da-tools batch-diagnose' for full health report.

# 4.3 Confirm preview and execute cutover
```

### Phase 5: Cutover Execution (Day 14+)

```bash
# 5.1 Execute single-tenant cutover
python3 scripts/tools/ops/cutover_tenant.py \
  --readiness-json validation_output/cutover-readiness.json \
  --tenant db-a --config-dir conf.d \
  --prometheus http://localhost:9090

# Expected flow (auto-executed: the same five steps as 4.2, this time running kubectl and writing conf.d/db-a.yaml):
# ▸ Stop Shadow Monitor Job...
#   ✓ <kubectl's output>
# ▸ Remove old Recording Rules...
#   ✓ <kubectl's output>
# ▸ Set _routing_migrated: active in conf.d...
#   ✓ conf.d/db-a.yaml: tenants.db-a._routing_migrated: active written
# ▸ Print the Alertmanager route re-generation commands...
#   Re-generate the Alertmanager routes from the same conf.d root; until then the tenant's migrated alerts still go to migrated-alerts-shadow:
#     da-tools generate-routes --config-dir conf.d --apply --namespace monitoring
#     # GitOps: da-tools generate-routes --config-dir conf.d --output-configmap --namespace monitoring --base-config <your-alertmanager.yml> -o <file>, then commit and apply it
#   ✓ routes NOT yet re-generated: run one of the commands above
# ▸ Verify tenant health...
#   ✓ tenant=db-a: <N> threshold metrics active
#
# ✅ Cutover steps completed.
# ⚠️  The tenant's migrated alerts still go to migrated-alerts-shadow until the routes are re-generated: run the generate-routes command of step 4.
# Next: run 'da-tools batch-diagnose' for full health report.
# If any step fails it prints ❌ Cutover failed at step: <step> with the reason, and points to SOP §7.2 for rollback.

# 5.2 Re-generate the routes with the command step 4 printed: only then do db-a's migrated alerts leave migrated-alerts-shadow
da-tools generate-routes --config-dir conf.d --apply --namespace monitoring

# 5.3 Batch cutover multiple tenants (one at a time; one readiness per tenant; re-generate the routes once all are done)
for tenant in db-a db-b db-c; do
  echo "[INFO] Cutting over $tenant..."
  python3 scripts/tools/ops/cutover_tenant.py \
    --readiness-json "validation_output/$tenant/cutover-readiness.json" \
    --tenant "$tenant" --config-dir conf.d \
    --prometheus http://localhost:9090

  sleep 60  # 60-second interval between tenants to avoid Prometheus reload conflicts
done

# 5.4 Verify all cutovers succeeded (multi-tenant health report)
python3 scripts/tools/ops/batch_diagnose.py \
  --tenants db-a,db-b,db-c \
  --prometheus http://localhost:9090
```

### Phase 6: Cleanup (Day 15+)

```bash
# 6.1 Verify old rules completely removed: both objects cutover deleted should be gone (NotFound)
#     batch-diagnose has no shadow-leftover check (not implemented yet); query kubectl directly
kubectl get job shadow-monitor -n monitoring
kubectl get configmap prometheus-rules-old -n monitoring

# 6.2 Clean up migration artifacts and backups
rm -rf migration_input/ migration_output/ validation_output/
rm -rf conf.d.bak alertmanager.yml.bak
```

## Common Scenarios and Responses

### Scenario 1: Alert-Set Mismatch During Validation

**Symptom**: `validation-report.csv` shows persistent `mismatch` entries (an alert series firing on one side only)

**Diagnosis and fix**: see the mismatch / unverifiable diagnosis tables in [Shadow Monitoring SOP §5](../shadow-monitoring-sop.en.md). Common causes are different label sets on the two sides' alerts, an injection that selects fewer series, and another same-named legacy rule that was not migrated. After the fix, re-transform the rules and restart validation (a new watch cycle + 7 days zero-mismatch).

### Scenario 2: Alert Doesn't Fire Post-Cutover

**Symptom**: `check-alert` returns `no active alerts`

**Diagnosis**:

```bash
# Check if new rules are evaluated
curl -s http://localhost:9090/api/v1/rules | \
  jq '.data.groups[] | select(.name | contains("custom_"))'

# Check if Alertmanager is still blocking
kubectl logs -n monitoring deployment/alertmanager | grep "custom_" | tail -10

# Check tenant operational mode
python3 scripts/tools/ops/diagnose.py db-a
```

**Common causes**:

| Cause | Fix |
|-------|-----|
| New rules not loaded by Prometheus | Confirm ConfigMap reload completed, wait 1–2 eval intervals |
| Migrated alerts still go to `migrated-alerts-shadow` | Confirm the tenant file's `_routing_migrated` is `active` and the routes were re-generated and applied after it (`generate-routes --config-dir conf.d --apply`); written to conf.d but not re-generated, Alertmanager still runs the old routes |
| Tenant in silent/maintenance mode | Wait for `expires` to elapse for automatic recovery, or clear it manually |
| Threshold set too high | Use `baseline_discovery.py` to re-suggest thresholds |

### Scenario 3: Need Immediate Rollback

**Operation**:

```bash
# 3.1 Immediately block new rule notifications (temporary)
kubectl patch configmap alertmanager-config -n monitoring \
  --patch-file alertmanager-block-custom.patch  # Temporarily intercept custom_* alerts

# 3.2 Execute full rollback: cutover has no rollback option (not implemented yet); follow
#     shadow-monitoring-sop.md §7.2 to restore the old recording rules by hand, set the tenant file's
#     _routing_migrated back to shadow (or delete it) and re-generate the routes, then restart validate_migration

# 3.3 Root cause analysis
# - Check new rule logic for bugs
# - Check threshold-exporter configuration
# - Check Rule Pack for conflicts
```

## Real-World Cases and Time References

### Case 1: Standard Single-Tenant Migration (Tenant DB-A)

| Phase | Work | Duration | Notes |
|-------|------|----------|-------|
| Preparation | onboard + migrate | 2h | Includes tool learning curve on first run |
| Validation | 7 days continuous | 7d | Spans complete business cycle |
| Cutover | cutover + verification | 30m | Fully automated |
| Cleanup | Remove artifacts + final check | 1h | Includes backup verification |
| **Total** | | **7.5 days** | |

### Case 2: Multi-Tenant Batch Migration (DB-A, DB-B, DB-C)

| Phase | Duration | Notes |
|-------|----------|-------|
| Unified prep (Day -1) | 2h | Single onboard; multiple migrates (serial exec, but parallel feasible) |
| Unified validation (Days 1–7) | 7d | All tenants monitored in same validate job |
| Batch cutover (Day 8) | 1.5h | 3 × 30m, 1 min between tenants |
| **Total** | **7.5 days** | Same as single tenant (validation phase dominates) |

### Case 3: Mismatch Discovered and Fixed (Day 3 anomaly)

| Operation | Duration |
|-----------|----------|
| Detect mismatch (monitoring) | Automatic |
| Diagnose root cause | 2h |
| Adjust migrate params + re-transform | 1h |
| Restart validation | 7d |
| **Total additional** | **7 days** |

## Advanced Options

### Option A: Accelerated Validation (--stability-window shortened)

To accept higher risk and speed up validation:

```bash
# Declare convergence at 289 consecutive clean rounds (288 waits of 300 s = at least 1 day)
python3 scripts/tools/ops/validate_migration.py \
  --mapping migration_output/.migration/mapping/db-a.yaml \
  --prometheus http://localhost:9090 \
  --watch --interval 300 --rounds 576 \
  --auto-detect-convergence --stability-window 289

# The validation period drops from 7 days to 1 day; keep --rounds above --stability-window to leave room to converge
# Risk: a short observation misses alerts that fire only at business peaks, off-peak or in maintenance windows
```

**When to use**: Test environments, low-risk tenants (e.g., dev)

### Option B: --force Skip Readiness Check

When manual validation is thorough, skip the readiness verdict:

```bash
# Proceed even when the readiness JSON says ready: false
python3 scripts/tools/ops/cutover_tenant.py \
  --readiness-json validation_output/cutover-readiness.json \
  --tenant db-a --config-dir conf.d \
  --prometheus http://localhost:9090 \
  --force
```

`--force` only skips the `ready` verdict; `--readiness-json` is still required, and omitting it exits with rc=2 (`the following arguments are required: --readiness-json`).

**When to use**: Manual CSV review confirms 7 days zero-mismatch; test/dev environments

**Avoid when**: Production, critical tenants

## Checklist

Before starting migration:

- [ ] Current config backed up (`conf.d.bak`, `alertmanager.yml.bak`)
- [ ] `validate_config.py` passes
- [ ] `onboard_platform.py` complete, its output (`phase2-rules/migration-plan.csv` etc.) reviewed
- [ ] `migrate_rule.py` complete, new rules deployed
- [ ] Alertmanager routes re-generated and applied with `generate-routes` (including `migrated-alerts-shadow` for migrated alerts)
- [ ] Prometheus reload complete
- [ ] `validate_migration.py` running without errors

Before cutover:

- [ ] `cutover-readiness.json` generated (or manual verification of 7 days zero-mismatch)
- [ ] `--dry-run` preview shows no anomalies
- [ ] Pagerduty/Slack notification paths tested (prevent alert loss during cutover)
- [ ] On-call SRE confirmed available for 1-hour rollback window if needed

After cutover:

- [ ] `check-alert` verification passes
- [ ] `diagnose` shows no anomalies
- [ ] Old rules completely removed
- [ ] Backups archived

## Interactive Tools

> 💡 **Interactive Tools** — The following tools can be tested directly in the [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/):
>
> - [Config Diff](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-diff.jsx) — Compare configuration changes
> - [Migration Simulator](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/migration-simulator.jsx) — Simulate rule transformation and validation
> - [Self-Service Portal](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/self-service-portal.jsx) — Preview which alerts fire for a tenant config (Alert Preview tab)

## Related Resources

| Resource | Relevance |
|----------|-----------|
| ["Scenario: Automated Shadow Monitoring Cutover Workflow"](shadow-monitoring-cutover.en.md) | ⭐⭐⭐ |
| ["Verified Scenarios"](verified-scenarios.en.md) | ⭐⭐ |
| ["Shadow Monitoring SRE SOP"](../shadow-monitoring-sop.en.md) | ⭐⭐ |
| ["da-tools CLI Reference"](../cli-reference.en.md) | ⭐⭐ |
| ["Grafana Dashboard Guide"](../grafana-dashboards.en.md) | ⭐⭐ |
| ["Scenario: Same Alert, Different Semantics — Platform/NOC vs Tenant Dual-Perspective Notifications"](alert-routing-split.en.md) | ⭐⭐ |
| ["Scenario: Multi-Cluster Federation Architecture — Central Thresholds + Edge Metrics"](multi-cluster-federation.en.md) | ⭐⭐ |
| ["Scenario: Complete Tenant Lifecycle Management"](tenant-lifecycle.en.md) | ⭐⭐ |
