---
title: "Scenario: Incremental Migration Playbook"
tags: [scenario, migration, adoption, playbook]
audience: [platform-engineer, sre]
version: v2.9.0
lang: en
---

# Scenario: Incremental Migration Playbook

> **Language / 語言：** **English (Current)** | [中文](./incremental-migration-playbook.md)

> **v2.9.0** | Related docs: [`migration-guide.md`](../migration-guide.md), [`shadow-monitoring-cutover.md`](shadow-monitoring-cutover.md), [`architecture-and-design.md` §2](../architecture-and-design.md)

## Overview

This playbook guides enterprises through migrating from an existing messy Prometheus + Alertmanager setup to the Dynamic Alerting platform **incrementally, with zero downtime**. The core principle is the **"Strangler Fig Pattern"**: build a clean overlay without cleaning the swamp first.

Each phase is **independently valuable**—you can stop at any phase without system breakage. Migration speed is entirely in your control.

## Prerequisites

- Running Prometheus instance (`http://prometheus:9090`)
- Running Alertmanager (`http://alertmanager:9093`)
- Kubernetes cluster (Kind, EKS, GKE, etc.)
- `da-tools` image pushed to private registry or publicly available (`ghcr.io/vencil/da-tools:v2.9.0`)
- At least one namespace for monitoring (e.g., `monitoring`, `observability`)

## Migration Timeline (Typical Case)

| Phase | Effort | Risk | Duration |
|-------|--------|------|----------|
| Phase 0: Audit & Assessment | 1 person-day | Read-only, no change to the existing system | 1 day |
| Phase 1: Pilot Domain Deployment | 2 person-days | Low | 3-5 days |
| Phase 2: Dual-Run Validation | 1 person-day (monitoring) | Low | 1-2 weeks |
| Phase 3: Cutover | 0.5 person-day | Low | 4 hours |
| Phase 4: Expand & Cleanup | 1 person-day × N domains | Low | 2-3 weeks per domain |
| **Total (5 domains)** | **~15 person-days** | **Low** | **2-3 months** |

---

## Phase 0: Audit & Assessment

**Goal**: Understand your current monitoring setup without changing anything. This phase is **read-only**: it reads your config files and queries Prometheus, and changes nothing in the existing system.

### Step 0.1: Analyze Existing Alertmanager Configuration

Run a command to analyze your Alertmanager routing tree, receiver count, and identify any tenant-like labels:

```bash
da-tools onboard \
  --alertmanager-config alertmanager.yaml \
  --output-dir onboard-audit
```

**Expected output**: stderr lists whether each receiver carries a tenant matcher (`Found N tenant route(s) (of M total)`, one `SKIP` line per receiver without one; redirect `2>` to keep it — stdout alone only carries the list of written files), and the directory `onboard-audit/` is written (`-o/--output-dir` takes a **directory**; a file name yields a directory of that name) containing `phase1-routing/routing-summary.csv`: per tenant route, the receiver type, `group_wait` / `group_interval` / `repeat_interval`, and the severity-dedup verdict. When tenant routes are found there is also one `.onboard/conf.d/<tenant>.yaml` routing snippet per tenant (a draft, never served), and `onboard-hints.json`. Analysis points:
- Receiver count → potential tenant count
- Existing group_wait / repeat_interval → reference values for Dynamic Alerting routing guardrails
- Inhibit rules → whether to migrate to Dynamic Alerting severity dedup

### Step 0.2: Analyze Existing Prometheus Alert Rules

Analyze existing rules, categorize by type (Recording Rules / Alerting Rules), and identify migration candidates:

```bash
da-tools onboard \
  --rule-files /etc/prometheus/rules.d/ \
  --output-dir rule-audit
```

`--rule-files` takes one or more paths (files or directories; a directory is walked recursively for `*.yaml` / `*.yml`), so rule files in several places can all be listed. It expands no glob: for a wildcard leave it unquoted and let the shell expand it; a quoted `'rules.d/*.yaml'` is taken as one path that is not there, rc=2. In a Kubernetes Job the `args` do not go through a shell, so give a directory. ⚠️ The v2.9.0 image still takes the value as one glob and one value only, and a directory selects no file there (a WARN, exit code 1); on that image give a quoted glob (`'rules/*.yaml'`) or a single file. <!-- image-caveat: v2.9.0 -->

**Expected output**: stderr prints a scan summary (`Scanned N file(s), M rule(s) in K group(s)`, how many alert rules are parseable / unparseable, how many recording rules), and these are written:
- `rule-audit/phase2-rules/migration-plan.csv`: one row per alert rule with metric, threshold, operator, suggested aggregation, and `status` (`perfect` converts directly, `complex` needs a human check, `unparseable` could not be parsed)
- `rule-audit/.onboard/conf.d/_defaults.yaml`: platform defaults inferred from the existing thresholds. ⚠️ Thresholds of `complex` rules are included too — check them against `migration-plan.csv` before merging; the file is not written when every rule is `unparseable`

Order the migration by `status`: `perfect` first, `complex` checked one by one, `unparseable` last or kept as original rules.

### Step 0.3: Scan Active Alerts in Cluster

Scan all active scrape targets in Prometheus to understand what's actually being monitored:

```bash
mkdir -p conf.d && echo 'defaults: {}' > conf.d/_defaults.yaml
da-tools blind-spot \
  --config-dir conf.d \
  --prometheus http://prometheus:9090 \
  --json-output \
  > blind-spot-report.json
```

**Expected output**: `blind-spot-report.json` is an array with one element per exporter kind (`kind`) inferred from scrape job names: `live_instances` (instances in the cluster), `monitored_tenants` (tenants that declare this kind in `_expected_exporters`), and `status`. No tenant config exists yet (the conf.d holds only an empty `_defaults.yaml`: a `--config-dir` that does not exist, or an empty directory, is refused with exit 2), so every recognised DB type is `blind_spot`; instances whose job name maps to no DB type land in `unrecognized`. This list is the candidate pool when picking the pilot domain in Step 0.4; score the matrix's `rule_pack_coverage` by checking these DB types against the [Rule Packs README](../rule-packs/README.md). When Prometheus is unreachable (or answers in the wrong shape) there is no blind-spot list: `blind-spot-report.json` is empty (since [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558); read the exit code first), stderr one `ERROR: Prometheus query failed: …` line, and the exit code is 2 ([#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133); it used to output `[]` at exit code 0).

### Step 0.4: Decision Matrix — Select Pilot Domain

Based on Phase 0.1-0.3 outputs, fill out a decision matrix to select your pilot domain (typically the cleanest metrics or most obvious pain point):

```yaml
candidates:
  redis-prod:
    metrics_cleanliness: 9/10
    rule_pack_coverage: 9/10
    pain_points: "Alert noise, 15% false positive rate"
    team_readiness: "High"
    recommendation: "✓ PRIMARY CHOICE"

  mariadb-prod:
    metrics_cleanliness: 7/10
    rule_pack_coverage: 8/10
    pain_points: "Alert latency >10min, affects RTO"
    recommendation: "✓ SECONDARY CHOICE"

  custom-app:
    metrics_cleanliness: 3/10
    rule_pack_coverage: 1/10
    recommendation: "✗ Migrate in Phase 4 last"
```

**Selection guidance**: Prioritize domains with rule-pack coverage >= 8/10, avoid highly customized business rules early, prioritize domains with obvious pain points to quickly demonstrate value.

### Phase 0 Rollback

No rollback needed. This phase is read-only; no system changes made.

---

## Phase 1: Pilot Domain Deployment

**Goal**: Deploy the selected domain (e.g., Redis) on the Dynamic Alerting platform, running parallel to existing alerts. Rule Pack alerts start evaluating; until a tenant route exists they land on whatever route of the legacy Alertmanager config matches (see Step 1.8).

### Step 1.1: Generate Tenant Configuration

Based on Phase 0 decision, use the `scaffold` command to generate initial configuration:

```bash
mkdir -p conf.d/

da-tools scaffold \
  --tenant redis-prod \
  --db redis \
  --non-interactive \
  --output-dir scaffold_output
cp scaffold_output/.scaffold/conf.d/redis-prod.yaml conf.d/
```

**Expected output**: `scaffold_output/.scaffold/conf.d/redis-prod.yaml` (`conf.d/redis-prod.yaml` once copied) contains recording rules config and routing config (initially disabled), and writes no threshold (omitted = the platform's value; keys with no platform value get one in Step 1.2); the same draft directory also gets `_defaults.yaml` (a root template: `dimensions`, `state_filters`, no threshold), and `scaffold_output/` gets `scaffold-report.txt`. The draft is in a dot-directory and is never served ([#4014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4014)). `-o/--output-dir` takes a **directory** — writing `--output conf.d/redis-prod.yaml` yields a directory named `redis-prod.yaml` with the tenant file one level inside it.

### Step 1.2: Edit Threshold Configuration

Based on Phase 0.2 audit results, adjust threshold parameters to match existing rule logic. **Prioritize conservative settings**; refine after data collection in Phase 2.

### Step 1.3: Deploy threshold-exporter

The chart is published as an OCI artifact ([ADR-400](../adr/400-oci-registry-over-chartmuseum.en.md)). Tenant config stays in `conf.d/` and the chart renders no ConfigMap: split conf.d into immutable ConfigMap shards with `da-tools guard confd-split` ([ADR-207](../adr/207-configuration-split-into-immutable-configmaps.en.md)), server-side apply them, then run `helm upgrade` with the shard list; one exporter serves every tenant. Full steps: [GitOps deployment §3](../integration/gitops-deployment.en.md#3-configmap-assembly).

⚠️ Every rule-pack threshold is built into the exporter, so the root `_defaults.yaml` needs no redis key added ([#3924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3924)). No redis key has a platform value: a key is served once the tenant gives it a value, and a key it does not set is not served and its alert does not fire. Which keys have no platform value: the `platform_defaults` row of `da-tools validate-config --config-dir conf.d`.

```yaml {.confd}
# conf.d/redis-prod.yaml
tenants:
  redis-prod:               # keep the rest Step 1.1 generated; only the thresholds are shown
    redis_memory_used_bytes: "8589934592"
    redis_connected_clients: "200"
    redis_evicted_keys_rate: "100"
    redis_replication_lag: "30"
```

⚠️ The published chart 2.9.0 does not know `thresholdConfig.configMaps` yet and ignores the list (see the ⛔ in [GitOps CI integration §3.2](gitops-ci-integration.en.md#32-helm)), and the v2.9.0 da-tools image has no `confd-split`: these steps ship with the next exporter/chart release.

```bash
# --out-dir must not be inside conf.d
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config --namespace monitoring --custom-alert-rules configmap
kubectl apply --server-side -n monitoring -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -n monitoring -f .build/threshold-config/values.yaml
```

Re-run the three steps on every conf.d change; the new shards make the exporter pick up the new config through a rolling restart.

### Step 1.4: Put a `tenant` Label on the Database Metrics

Rule Packs join metrics to thresholds with `on(tenant)`, so the Redis exporter's scrape job must inject a `tenant` label through relabeling; see the [BYO Prometheus Integration Guide](../integration/byo-prometheus-integration.en.md) (option A: namespace as tenant). Without this step the Rule Pack alerts cannot fire.

⚠️ After the relabel, alerts from **legacy rules** written directly on these metrics also carry `tenant="redis-prod"`. This affects Phase 2 routing; see Step 2.2.

### Step 1.5: Verify Metrics Emission

```bash
kubectl port-forward -n monitoring svc/threshold-exporter 8080:8080 &
curl -s http://localhost:8080/metrics | grep 'user_threshold{component="redis"'
```

**Expected** (one row per redis key the tenant gives a value; `component` is the part of the key before the first `_`, `metric` is the rest):

```
user_threshold{component="redis",metric="connected_clients",severity="warning",tenant="redis-prod"} 200
user_threshold{component="redis",metric="evicted_keys_rate",severity="warning",tenant="redis-prod"} 100
user_threshold{component="redis",metric="memory_used_bytes",severity="warning",tenant="redis-prod"} 8.589934592e+09
user_threshold{component="redis",metric="replication_lag",severity="warning",tenant="redis-prod"} 30
```

### Step 1.6: Mount Rule Pack

The Rule Pack ConfigMap is generated in the repo; apply it directly:

```bash
kubectl apply -f k8s/03-monitoring/configmap-rules-redis.yaml
```

The platform's Prometheus Deployment already mounts `prometheus-rules-redis` at `/etc/prometheus/rules/` through a Projected Volume (`optional: true`), so it loads once applied. For your own Prometheus, see the [BYO Prometheus Integration Guide](../integration/byo-prometheus-integration.en.md) for mounting.

### Step 1.7: Verify Recording Rules

```bash
kubectl port-forward -n monitoring svc/prometheus 9090:9090 &
curl -s 'http://localhost:9090/api/v1/query?query=tenant:redis_memory_used_bytes:max'
curl -s 'http://localhost:9090/api/v1/query?query=tenant:alert_threshold:redis_memory_used_bytes'
```

**Expected**: both queries return series with `tenant="redis-prod"`. The first is the data side (needs the Step 1.4 relabel); the second is the threshold side (needs the defaults added in Step 1.3).

### Step 1.8: Check Where New Alerts Go Today

Before any tenant route exists, new alerts land on the first matching route of the existing Alertmanager config, usually the root receiver. Test it against your current config with `amtool`:

```bash
amtool config routes test --config.file=alertmanager.yaml \
  alertname=RedisHighMemory tenant=redis-prod severity=warning
```

With a legacy config that has only a root receiver `legacy-default` plus one `severity="critical"` → `legacy-pager` sub-route, the output is `legacy-default`: Rule Pack alerts already show up in the legacy channel. Legacy and new alerts both carry `tenant`, so `tenant` alone cannot keep new alerts out of legacy channels; the only way is an extra route matching the Rule Pack's alertnames, and that only works when legacy rules do not reuse those names.

### Phase 1 Verification Checklist

- [ ] threshold-exporter deployed, 2 Pods running
- [ ] `/metrics` shows the `user_threshold{component="redis",…}` rows
- [ ] Redis metrics carry the `tenant` label
- [ ] Rule Pack mounted, no errors in Prometheus logs
- [ ] Both recording-rule queries return data
- [ ] Current destination of new alerts checked with `amtool config routes test`

### Phase 1 Rollback

```bash
helm uninstall threshold-exporter -n monitoring
kubectl delete -f k8s/03-monitoring/configmap-rules-redis.yaml
# then remove the Step 1.4 relabel config and reload Prometheus
```

---

## Phase 2: Dual-Run Validation

**Goal**: Run new and old alerts simultaneously, compare quality. Collect data over 1-2 weeks, verify Dynamic Alerting alert quality equals or exceeds existing system.

### Step 2.1: Generate Alertmanager Routing

First add `_routing` to the tenant file (full receiver schema: [BYO Alertmanager Integration Guide](../integration/byo-alertmanager-integration.en.md)):

```yaml
# conf.d/redis-prod.yaml
tenants:
  redis-prod:
    redis_memory_used_bytes: "8589934592"
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
        channel: "#da-pilot"
      group_wait: 30s
      group_interval: 5m
      repeat_interval: 4h
```

Then preview the result merged into the legacy config (nothing written):

```bash
da-tools generate-routes \
  --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yaml --dry-run
```

**Expected output**: `Found 1 tenant(s) with routing config: redis-prod`, then the complete merged `alertmanager.yml`. The generated route matches `tenant="redis-prod"` and sends to the `tenant-redis-prod` receiver, plus two inhibit rules where the tenant's critical suppresses its warning (one for alerts carrying `da_cluster`, one for alerts without it). The tool always generates **every** tenant in conf.d that has `_routing`; generating a single tenant is not implemented yet, and a tenant without `_routing` gets no route.

The generator no longer emits a fragment to paste in yourself: a run without a mode flag is exit 2, and the output is always the complete merged config ([#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211)). Your legacy config is the source (`--base-config`) and the merged result a separate output: your routes, receivers and inhibit rules in the legacy config are kept as written and the generated ones added; the output cannot be used as a base again. ⚠️ The v2.9.0 image has no `--output-alertmanager`, and its `--apply` and `--output-configmap --base-config` replace `route.routes` whole (every legacy sub-route disappears), so do not merge with that image during dual-run <!-- image-caveat: v2.9.0 -->

### Step 2.2: Prepare Dual-Run Configuration

The merge always orders `route.routes` as: the four platform routes → **the legacy config's own sub-routes, in their order** → the tenant routes. So the legacy sub-routes come before `tenant-redis-prod`: the legacy `severity="critical"` sub-route has no `continue` and takes redis-prod's criticals first, so the new channel misses them; and a warning no legacy sub-route claims falls to the tenant route, so `legacy-default` misses it. For dual-run, where both sides receive, make one change to the legacy config first — wrap its existing sub-routes in a parent route with no matchers, `continue: true`, and the original root receiver:

```bash
cp alertmanager.yaml alertmanager.yaml.backup-phase1
```

```yaml
# alertmanager.yaml (the dual-run base: only the route.routes level changed)
route:
  receiver: legacy-default
  group_by: [alertname]
  routes:
  - receiver: legacy-default             # added by hand: parent of the legacy sub-routes
    continue: true                       # added by hand: go on to the tenant routes afterwards
    routes:
    - matchers: ['severity="critical"']  # legacy sub-route, unchanged
      receiver: legacy-pager
receivers:
- name: legacy-default
  webhook_configs: [{url: 'http://legacy.example/default'}]
- name: legacy-pager
  webhook_configs: [{url: 'http://legacy.example/pager'}]
```

Within the legacy config this parent behaves as before: when a sub-route matches, the sub-route delivers; when none does, the parent itself delivers to `legacy-default` (what falling back to the root receiver used to do). The only difference is `continue: true`: after delivering, matching goes on to the later routes, so the tenant route receives the alert too.

Then merge the tenant routing in:

```bash
da-tools generate-routes --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yaml -o alertmanager.merged.yaml
```

The resulting `route.routes` is the four platform routes, the parent route above, then `tenant="redis-prod"` → `tenant-redis-prod`; receivers gain `tenant-redis-prod` and the four platform receivers, and inhibit_rules gains redis-prod's critical-suppresses-warning rule. The legacy receivers and inhibit rules stay as written. `alertmanager.yaml` is the source and `alertmanager.merged.yaml` the output; keep them apart: when conf.d changes later, run the command above again on `alertmanager.yaml` (the source). Do not pass `alertmanager.merged.yaml` as `--base-config` — its first line marks it as an output, and it is refused (exit 1), and `-o` naming the source itself is refused too (exit 2). To change the legacy config, edit `alertmanager.yaml` as well and regenerate. ⚠️ While the platform's `watchdog-heartbeat` receiver is wired to nothing, a `watchdog_undelivered` WARN is printed (under `--strict`, exit 1 and nothing written); during dual-run you can accept that WARN, and wire it in the base per [Alerting-plane self-liveness](../integration/alerting-plane-self-liveness.en.md) before the cutover.

After merging, check the syntax, then test each kind of alert:

```bash
amtool check-config alertmanager.merged.yaml
amtool config routes test --config.file=alertmanager.merged.yaml \
  alertname=RedisHighMemory tenant=redis-prod severity=warning
amtool config routes test --config.file=alertmanager.merged.yaml \
  alertname=RedisDownLegacy tenant=redis-prod severity=critical
```

**Expected**: the first test prints `legacy-default,tenant-redis-prod`, the second `legacy-pager,tenant-redis-prod`; legacy alerts without `tenant="redis-prod"` still reach only `legacy-default` or `legacy-pager`. During dual-run both channels receive the tenant's old and new alerts; tell the Rule Pack ones apart by alertname (list: [Rule Pack Alert Reference](../rule-packs/ALERT-REFERENCE.en.md)).

### Step 2.3: Preflight Check

```bash
da-tools generate-routes --config-dir conf.d/ --validate
amtool check-config alertmanager.merged.yaml
```

**Expected**: `--validate` checks the tenants' `_routing` (receiver shape, timing guardrails, routing-profile references and domain policies) and exits 0 when there are no errors; `amtool check-config` validates the whole merged config. `da-tools shadow-verify preflight` belongs to the migrate / shadow flow (it checks the prefix mapping, `migration_status: shadow` rules and the Alertmanager shadow intercept) and does not apply here.

Then deploy `alertmanager.merged.yaml` (update the ConfigMap or config file as your deployment requires) and reload; until it is loaded, Alertmanager keeps running the legacy config and the tenant channel receives nothing:

```bash
curl -X POST http://localhost:9093/-/reload
```

### Step 2.4: Monitor Dual-Run (1-2 weeks)

Let the system run in parallel for 1-2 weeks, observe alerts in both Slack channels:

```bash
# Run quality assessment daily
da-tools alert-quality \
  --prometheus http://prometheus:9090 \
  --tenant redis-prod \
  --period 24h \
  --json \
  > alert-quality-$(date +%Y-%m-%d).json
```

**Expected output**: `tenants[]` in the JSON has one entry per alertname for the tenant: noise (fires per unit time), staleness (days since last fire), average resolution time, the share suppressed by inhibits / silences, and a good / warn / bad grade, plus a tenant score and a `summary`. The tool does not compare new alerts with old ones and has no false-positive rate.

### Step 2.5: Summarize & Decide

Based on dual-run data, make cutover decision:

**Decision Criteria**:
- No Rule Pack alert is graded `bad` in `alert-quality`, or every `bad` one has a known cause and an adjusted threshold
- Every legacy alert for the domain that needed action has a matching Rule Pack alert in the new channel (compare the two channels occurrence by occurrence)
- On-call confirms the new alerts' content (summary, runbook) can replace the old ones

If all three criteria met, proceed to Phase 3 cutover. If uncertain, extend dual-run or rollback.

### Phase 2 Rollback

If dual-run validation fails, restore Phase 1 end state: overwrite the Alertmanager config with the Step 2.2 backup (update the ConfigMap or config file as your deployment requires), then reload:

```bash
curl -X POST http://localhost:9093/-/reload
```

---

## Phase 3: Cutover

**Goal**: Remove the pilot domain's legacy alert rules and send the pilot tenant's alerts only to the new receiver, making Dynamic Alerting the primary alert source. System experiences no interruption.

`da-tools cutover` does **not** apply to this flow: it is the cutover tool of the migrate / shadow flow, it requires the readiness JSON from `validate_migration`, and what it does (delete the `shadow-monitor` Job and the `prometheus-rules-old` ConfigMap, remove the `migration_status` label) targets objects this flow never creates. Use the manual steps below; for the migrate / shadow flow see [Shadow Monitoring Cutover](shadow-monitoring-cutover.en.md).

### Step 3.1: Dry-Run Cutover Rehearsal

Before executing, check both configs offline:

```bash
cp prometheus-rules.yaml prometheus-rules.yaml.backup-phase3
cp alertmanager.yaml alertmanager.yaml.backup-phase3

# 1. Legacy rules: using the migration-plan.csv from Step 0.2, delete the pilot
#    domain's legacy alert rules from prometheus-rules.yaml (each whole rule,
#    expr and labels included), then check the format
promtool check rules prometheus-rules.yaml

# 2. Alertmanager: in the source alertmanager.yaml, stop Step 2.2's parent route
#    from matching the pilot tenant (one matchers line, below), then regenerate
#    from the source and test
da-tools generate-routes --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yaml -o alertmanager.merged.yaml
amtool config routes test --config.file=alertmanager.merged.yaml \
  alertname=RedisHighMemory tenant=redis-prod severity=warning
amtool config routes test --config.file=alertmanager.merged.yaml \
  alertname=RedisDownLegacy tenant=redis-prod severity=critical
amtool config routes test --config.file=alertmanager.merged.yaml \
  alertname=OtherDown severity=critical
```

```yaml
# alertmanager.yaml (the source): only Step 2.2's parent route changes
  - receiver: legacy-default
    matchers: ['tenant!="redis-prod"']   # cutover: the pilot tenant skips the legacy routes
    continue: true                       # kept: the next domain's dual-run needs it
    routes:
    - matchers: ['severity="critical"']
      receiver: legacy-pager
```

**Expected**: `promtool` reports `SUCCESS`; the first two `amtool` tests print only `tenant-redis-prod`, and the third (a legacy alert without `tenant`) still prints `legacy-pager`. The change goes into the source `alertmanager.yaml`, not `alertmanager.merged.yaml`: the output is regenerated from the source every time, so an edit made to the output is gone on the next run.

**Verify dry-run output**: Confirm only the pilot domain's legacy alert rules were removed and other domains' rules remain; confirm the destination of other alerts (those without `tenant="redis-prod"`) did not change. When the next domain cuts over, add it to the same matcher (e.g. `tenant!~"redis-prod|mariadb-prod"`).

### Step 3.2: Execute Cutover

After confirming dry-run, apply `prometheus-rules.yaml` and the `alertmanager.merged.yaml` regenerated in Step 3.1 to the cluster (update the ConfigMaps or config files as your deployment requires), then reload:

```bash
kubectl rollout restart deployment/prometheus -n monitoring
curl -X POST http://localhost:9093/-/reload
```

### Step 3.3: Comprehensive Health Check

After cutover, confirm the Rule Pack alerts still evaluate:

```bash
da-tools check-alert RedisHighMemory redis-prod \
  --prometheus http://prometheus:9090
```

**Expected output**: the alert's current state for `redis-prod` (firing / pending / inactive). ⚠️ `da-tools diagnose` always checks for `app=mariadb` Pods in the tenant's namespace, so for a Redis tenant it returns `Pod not found` and `status: error`; do not use it for this step.

### Step 3.4: Confirm Old Alerts No Longer Delivered

List the pilot tenant's current alerts and the receivers they go to through the Alertmanager v2 API:

```bash
curl -sG http://localhost:9093/api/v2/alerts \
  --data-urlencode 'filter=tenant="redis-prod"' \
  | jq -r '.[] | "\(.labels.alertname) → \([.receivers[].name] | join(","))"'
```

**Expected**: only Rule Pack alertnames, each going only to `tenant-redis-prod`. ⚠️ Alertmanager removed the v1 API in v0.27.0; `/api/v1/alerts` answers HTTP 410.

### Phase 3 Verification Checklist

- [ ] `promtool check rules` and `amtool check-config` both pass
- [ ] No errors in Prometheus and Alertmanager logs after cutover
- [ ] `check-alert` returns the Rule Pack alert's state
- [ ] In Alertmanager the pilot tenant has only Rule Pack alerts, sent only to the new receiver
- [ ] Alert flow in corresponding Slack channel is stable (no duplicates, no gaps)

### Phase 3 Rollback

If cutover fails, restore the two Step 3.1 backups (`*.backup-phase3`), regenerate `alertmanager.merged.yaml` from the restored source, apply it and reload: legacy rules fire again and the parent route matches the pilot tenant again, returning to dual-run.

```bash
da-tools generate-routes --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yaml -o alertmanager.merged.yaml
kubectl rollout restart deployment/prometheus -n monitoring
curl -X POST http://localhost:9093/-/reload
```

---

## Phase 4: Expand & Cleanup

**Goal**: Based on pilot success, migrate other domains in bulk; complete legacy config cleanup; hand over documentation.

### Step 4.1: Migrate Next Domain (Loop)

Repeat Phases 1-3 to migrate the next domain (e.g., MariaDB):

```bash
da-tools scaffold \
  --tenant mariadb-prod \
  --db mariadb \
  --non-interactive \
  --output-dir scaffold_output
# The outputs are in scaffold_output/.scaffold/conf.d/ (a draft, never served); move only
# the tenant file — _defaults.yaml is a template, do not overwrite the platform
# defaults tuned in Step 1.2
cp scaffold_output/.scaffold/conf.d/mariadb-prod.yaml conf.d/

# Edit thresholds
# Add the new tenant to the same
#   values file and helm upgrade the same release (no second exporter needed)
# Relabel, mount the Rule Pack
# Generate routes, dual-run validation 1-2 weeks
# Execute cutover
```

Each domain independently goes through complete Phase 1-3; no need to wait for others.

### Step 4.2: Full Validation

After all domains migrated, validate all configs:

```bash
da-tools validate-config \
  --config-dir conf.d/ \
  --json \
  > validation-report.json

# Expected: exit code 0 (any failed check exits 1 — no extra flag needed).
# validation-report.json is a list of checks, each shaped like
#   {"check": "schema", "status": "pass", "details": [...]}
# status is pass / warn / fail; the run passes when no check is fail.
```

### Step 4.3: Batch Diagnosis

Run health checks on all tenants (the tenant list is discovered from the ConfigMaps the threshold-exporter Deployment mounts, i.e. the shards applied above):

```bash
da-tools batch-diagnose \
  --prometheus http://prometheus:9090 \
  --json \
  > batch-diagnose.json
```

**Expected**: one entry per tenant with `status` `healthy` or `error`. ⚠️ The per-tenant check is `diagnose`, which always looks for `app=mariadb` Pods, so non-MariaDB tenants come out as `error` (`Pod not found`); check those with `check-alert` one by one. Batch diagnosis does not read conf.d and does not query Alertmanager.

### Step 4.4: Clean Up Legacy Configuration

Each domain's legacy alert rules were already deleted in its own Phase 3. After all domains are migrated, confirm the legacy rule file holds only rules you keep on purpose (for example, domains a Rule Pack does not fit), check its format, then apply it:

```bash
cp prometheus-rules.yaml prometheus-rules.yaml.backup-phase4
promtool check rules prometheus-rules.yaml
```

⚠️ Do not delete rules with `grep -v`: it only removes the lines containing the keyword, leaving broken rules without `expr` (`promtool` reports `field 'expr' must be set in rule`), and rules whose names lack the keyword (such as the MariaDB domain's `MySQL…`) are not removed at all.

### Step 4.5: Clean Up Test Tenants

Remove any test or pilot tenants:

```bash
find conf.d -name 'tenant-*.yaml'
da-tools offboard test-domain-1 --config-dir conf.d/            # pre-check
da-tools offboard test-domain-1 --config-dir conf.d/ --state state.json --execute  # actually offboard (--state: the output of kubectl exec deploy/tenant-api -c tenant-api -- tenant-api state show)
da-tools validate-config --config-dir conf.d/
```

### Step 4.6: Update Documentation & Handover

Update internal docs to record migration completion details:

```bash
cat > migration-report.yaml << 'EOF'
migration_summary:
  start_date: 2026-03-18
  completion_date: 2026-05-20
  duration_weeks: 9

domains_migrated:
  - name: redis-prod
    phase_3_date: 2026-04-01
    quality_improvement: "75% latency reduction, 100% false positive elimination"
  - name: mariadb-prod
    phase_3_date: 2026-04-23
    quality_improvement: "60% latency reduction"

legacy_rules_removed: 127
total_cardinality_reduction: "18%"

lessons_learned:
  - "Pick the cleanest-metrics domain as pilot to accelerate early learning"
  - "During dual-run validation, actively communicate quality improvements to alert receivers"
  - "Extend Phase 2 beyond 2 weeks to cover diverse alert scenarios"
EOF
```

---

## Checks before upgrading the platform

A new platform version may read conf.d differently from the old one: all YAML is read by Go (yaml.v3), so unquoted `yes` / `no` / `on` / `off` are strings rather than booleans, and the exporter does not serve a file it cannot read ([ADR-203](../adr/203-conf-d-is-parsed-once.en.md) §8). So before every upgrade of da-tools and threshold-exporter, run the checks below on your own conf.d in CI, with the **new** version's tools. The commands are written as `da-tools`; run each with the image of the version being compared (for the `docker run` form see [Docker Usage Pattern](../cli-reference.en.md#docker-usage-pattern)).

### Check 1: validate conf.d with the new da-guard

```bash
# run with the new da-tools image (it ships da-guard)
da-tools guard defaults-impact --config-dir conf.d/
```

Read the exit code (full definitions under [`guard`](../cli-reference.en.md#guard)):

| Exit code | Meaning | What to do before upgrading |
|---|---|---|
| 0 | No error-level finding | Ready to upgrade |
| 1 | An error-level finding | Fix it as the report says |
| 3 | Files the new exporter will not serve, each listed in the report (files it cannot decode under "Files the exporter cannot parse", files it fails to read under "Files the exporter cannot read"); the route generator and tenant-api refuse them too (all three use the same verdict) | Fix or remove these files before upgrading |
| 4 | The tree holds content only the route generator judges (undecided) | Counts as 0: routing and domain policy are judged by `da-tools generate-routes --config-dir conf.d/ --validate --strict`, which always runs; only its success passes (see the example below) |

guard judges only its own part. Routing and domain policy are judged by the route generator, and the generator can fail on a tree guard passes with 0 (for example, `_defaults.yaml` and `_defaults.yml` both at the root: guard exits 0, `generate-routes --validate --strict` exits 1). So the strict validation **always runs**, not only when guard exits 4; the result passes only when guard is 0 or 4 and the strict validation succeeds, and fails in every other case. This is the logic of this repo's `.github/workflows/guard-defaults-impact.yml`: after guard, each tree also runs the generator, a non-zero generator fails the run, and guard's 4 counts as 0 because the generator has run. A CI shell runs as `bash -e` by default, so a non-zero command stops the step; both exit codes are therefore taken under `set +e`:

```bash
set +e
da-tools guard defaults-impact --config-dir conf.d/
guard_rc=$?
da-tools generate-routes --config-dir conf.d/ --validate --strict
gen_rc=$?
set -e
# 4 (undecided) counts as 0: what only the generator judges, the generator judged above
if [ "$guard_rc" -eq 4 ]; then guard_rc=0; fi
if [ "$gen_rc" -ne 0 ]; then
  echo "route generator (generate-routes --validate --strict) exit $gen_rc" >&2
  exit 1
fi
if [ "$guard_rc" -ne 0 ]; then
  echo "da-guard exit $guard_rc" >&2
  exit 1
fi
```

### Check 2: render with the old and new images, compare the output

Generate the Alertmanager routing config from the same conf.d once with the version you run today and once with the version you are upgrading to, then compare the two:

```bash
set -e
out="$(mktemp -d)"            # a fresh directory each run: never compares a file left by the last one
trap 'rm -rf "$out"' EXIT
# run with the current version's image
da-tools generate-routes --config-dir ./conf.d --output-configmap -o "$out/routes-current.yaml"
# run with the new version's image
if ! da-tools generate-routes --config-dir ./conf.d --output-configmap -o "$out/routes-new.yaml"; then
  echo "the new version refuses this conf.d: see Check 1's result" >&2
  exit 1
fi
cur="$out/routes-current.yaml"; new="$out/routes-new.yaml"
if [ ! -e "$cur" ] && [ ! -e "$new" ]; then
  echo "neither version produced routing output: the same"
elif [ ! -e "$new" ]; then
  echo "the current version produced routing output, the new one did not: they differ" >&2
  exit 1
elif [ ! -e "$cur" ]; then
  echo "the new version produced routing output, the current one did not: they differ" >&2
  exit 1
elif ! diff -q "$cur" "$new" > /dev/null; then
  echo "the rendered output differs (the full diff is not printed in the CI log; see below)" >&2
  exit 1
else
  echo "the rendered output is the same"
fi
```

When running with `docker run`, mount the temporary directory into the container so the output files can be written to it. Both runs use `--output-configmap` (no `--base-config`, so assembled on the built-in base): the new version exits 2 without a mode flag, and this mode exists in both versions, so the two outputs are of the same kind.

- **The new version refuses the tree**: `generate-routes` exits non-zero and writes no output file, so there is nothing to compare. The example fails the job right there; the reason is in Check 1 (the new da-guard's exit code and the files it names). If the current version already refuses it, `set -e` fails the job on the first command.
- **No output file**: on a tree with no tenants, the current version (v2.9.0) exits 0 and writes no output file, while the new one still writes the merged output (the built-in base and the platform routes only). Output from only one version counts as a difference, and the message says which version produced none — expected on such a tree when comparing these two versions.
- **A difference**: the example only asks `diff -q` whether the outputs differ and fails the job; it does not print the full diff into the CI log, because the output holds the webhook URLs of tenants' `_routing.receiver` (a Slack `api_url`, for example), and printing it writes them into the log. To see the full diff, run the same two `generate-routes` commands with the two images on your machine or in an access-controlled environment, then `diff -u`. The output files hold those URLs too: do not upload them as public CI artifacts.

The comparison shows where the rendered output changed, but not which change in reading caused it; to attribute it, look at the source at that place (for example, `send_resolved: yes` is a string in the new version and is refused; write `true`).

### Check 3: the threshold rows the old and new exporters serve

From [#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832) on, the readers build in the thresholds the platform arms by default: a key the tree does not write is served at the platform's value, so after the upgrade the same conf.d may serve a few more rows per tenant. Read the same tree once with each exporter image and compare the `user_threshold` rows of `/metrics` (their labels are tenant, component, metric and severity, plus the labels of the tenants' dimensional keys and their `_re` regex labels — no webhook URLs, but the dimension values land in the CI log):

```bash
set -e
out="$(mktemp -d)"
trap 'docker rm -f exp-current exp-new > /dev/null 2>&1; rm -rf "$out"' EXIT
docker run -d --name exp-current -p 18080:8080 -v "$PWD/conf.d:/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:<current version> -config-dir /conf.d
docker run -d --name exp-new -p 18081:8080 -v "$PWD/conf.d:/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:<new version> -config-dir /conf.d
for side in current:18080 new:18081; do
  name="${side%%:*}"; port="${side##*:}"
  # the exporter answers /metrics only once it has loaded conf.d
  for i in $(seq 1 60); do
    curl -sf "http://127.0.0.1:$port/metrics" > "$out/$name.prom" && break
    sleep 1
  done
  [ -s "$out/$name.prom" ] || { echo "the $name exporter did not answer: docker logs exp-$name" >&2; exit 1; }
  grep '^user_threshold{' "$out/$name.prom" | sort > "$out/$name.txt" || true
done
echo "rows the new version adds (or serves at another value):"; comm -13 "$out/current.txt" "$out/new.txt"
echo "rows the new version drops (or serves at another value):"; comm -23 "$out/current.txt" "$out/new.txt"
```

Each line is a series with its value, so a row whose value changed shows up once on each side. An added row is not an added alert: an alert also needs its rule pack deployed and its metric present. Handle unwanted keys in step 2 of the upgrade order below.

### Upgrade order for the built-in thresholds

Coming from a version without the built-in layer (for example v2.9.0), work in this order ([#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832) decision 9):

1. Run the three checks above and confirm the added rows; then run `da-tools migrate-builtin-defaults --config-dir conf.d` with the new da-tools (no `--apply`, preview only): it lists the keys that the root switches off today with `null` or an `optional_overrides:` listing, which the new version starts serving at the platform's value.
2. In **one change**, do three things: upgrade threshold-exporter, the platform rule pack and tenant-api; move CI to the new da-tools; and handle the default-armed keys you do not want — for the whole platform write `<key>: disable` in the root `_defaults.yaml`'s `defaults:`, for one tenant write `disable` in its file, and change the keys step 1 listed the same way. With GitOps that is one commit changing the image tags and conf.d; with `helm upgrade`, first apply the ConfigMaps cut from the new conf.d, then change the chart, the images and the shard list in one `helm upgrade`. A deployment that kept its config in chart values (`thresholdConfig.defaults` and the like) first moves it to conf.d as the [migration guide](../migration-guide.en.md) describes. When one conf.d feeds several clusters, they upgrade together in that change.
3. Only **once everything is upgraded**, with every cluster's exporter `da_config_builtin_defaults_info{digest}` equal to da-tools', remove the copies: `da-tools migrate-builtin-defaults --config-dir conf.d --apply --exporter-digest <cluster A digest> --exporter-digest <cluster B digest>`, one flag per cluster in a single command (run separately with one digest each, the gate cannot see the other clusters; see [`migrate-builtin-defaults`](../cli-reference.en.md#migrate-builtin-defaults)).

Step 2 cannot be split. A released older exporter that reads a root `disable` drops the whole root `_defaults.yaml` (measured on v2.9.0) and every tenant's threshold rows go with it, so a root `disable` cannot come before the exporter upgrade; the new da-guard reports a default-armed key that the root `optional_overrides:` only lists as `root_optional_builtin` (exit 1), so a tree written that way does not pass the new CI unchanged; and upgrading the exporter first and the tree later lets the unwanted alerts fire before the tree changes. With mounted shards, an old pod keeps reading the old shards during the rolling update; a deployment that mounts its own mutable ConfigMap still has a window of a minute or two in which a pod not yet replaced may read the new content. The platform rule pack's `BuiltinDefaultsDigestMismatch` alert fires while an exporter has not been upgraded (without the platform rule pack, compare the components' digest metrics yourself).

Step 3 cannot come earlier: an older reader without the built-in layer that reads a tree with the copies removed finds no value for those keys, and the alerts stay silent without an error. To roll back to an older version, first put the copies back; take the root `disable` out in the same change that rolls the image back (taken out earlier, the still-running new exporter serves the platform's value), and switch the keys you want off back to the older version's spelling (a root `null` or an `optional_overrides:` listing).

---

## Emergency Rollback Procedures

> **Applies to**: structural bug discovered after customer cutover (e.g. parser eats labels / Dangling Guard false positives / mass false alerts) requiring batch reversal of a Base Infrastructure PR plus multiple tenant PRs.
> Distinct from per-phase 0/1/2/3 rollback above (single-domain pilot retreat); this section covers post-cutover reversal of a whole batch of PRs (one Base PR plus tenant PRs) with cascading defaults and hierarchical dependencies.
>
> **Added in v2.8.0**.

### Rollback order: strict reverse of merge order

**Do NOT click "Revert" arbitrarily on GitHub** — under hierarchical layout cascading defaults have inter-dependencies; out-of-order rollback triggers cycling reloads and intermediate-state false alerts. The correct order is the strict reverse of the merge order:

| Merge phase (forward) | Rollback phase (reverse) |
|---|---|
| 1. `[Base Infrastructure PR]` — `_defaults.yaml` changes | **rollback step 4** (last) |
| 2. cascading defaults (outer → inner) | **rollback step 3** (inner → outer reverse) |
| 3. tenant PR chunk 1 (`Blocked by: #base-pr`) | **rollback step 2** (parallel with chunks 4-N) |
| 4. tenant PR chunks 2-N | **rollback step 1** (first) |

**Why inner first**: if you revert outer `_defaults.yaml` before tenant PRs, inner tenants briefly land in a hybrid state — "outer defaults already reverted, tenant override still present" — and the inheritance graph's merged_hash will not match any pre-Base-PR historical value.

### WatchLoop debounce verification (linked to v2.7.0 metrics)

During a rollback wave, git-sync applies multiple commits sequentially within ~50-300ms, firing consecutive fsnotify events. The `config_debounce.go` sliding-window debounce must collapse the entire wave into a **single** reload — intermediate state must NOT fire alerts.

**Verification metrics** (added in v2.8.0, PR #75):

```promql
# During rollback wave, sliding window should collapse all reload triggers into one fire:
# 1 fire ⇒ 1 reloadDuration sample; multiple fires ⇒ multiple samples (bad signal)
increase(da_config_reload_duration_seconds_count[5m])

# debounce_batch sum should approximate the count of files changed in the wave;
# sum/count = "average coalescing rate"
# 1 = no coalescing (every event fires alone); wave size = perfect coalescing
sum(rate(da_config_debounce_batch_size_sum[5m]))
  /
sum(rate(da_config_debounce_batch_size_count[5m]))
```

### Staging rehearsal mandatory (T-2 weeks before cutover)

**No formal cutover without a passed rehearsal first** — written into the cutover checklist as a hard gate (Customer Delivery milestone calendar).

Rehearsal contents:
1. Apply one full batch of PRs in customer's staging environment (any size, minimum 1 Base PR + 5 tenant PRs)
2. **Immediately** trigger reverse-order rollback (no cooldown wait)
3. Measure each segment: per-PR review/merge/git-sync apply/WatchLoop settle in seconds; end-to-end time for entire rollback to converge `merged_hash` back to the pre-Base-PR state
4. Fill data into the "rollback time budget" table below; if production cutover measures > 1.5× of rehearsed budget, treat as anomaly and abort

### Rollback time budget (based on Phase 1 baseline @ 1000-tenant, PR #59)

> **Source**: `config_hierarchy_bench_test.go` PR #59 baseline (1000/2000/5000-tenant scaling characterization).
> **Scope**: ≤ 1000 tenants = baseline; 2000-5000 use the §"Phase 1 scaling characterization" linear extrapolation (5×=4.6-5.4×).

| Rollback action | 1000-tenant budget | 5000-tenant budget | Source |
|---|---|---|---|
| Single tenant PR revert + git-sync apply | < 5s | < 5s | git-sync polling 5s + scan_dir ≈ 51-273ms |
| Single `_defaults.yaml` revert (region-level) → 21t affected @ 1000 / 105t @ 5000 | < 600ms reload | < 1.5s reload | BlastRadius bench 266ms / 1308ms |
| Full wave rollback (Base PR + 10 tenant PRs + 2 cascading defaults) | < 90s | < 4 min | git-sync poll × N + reload × N |
| `merged_hash` convergence verification | < 30s | < 2 min | `da-tools tenant-verify --all` |

**Threshold**: measurements > 1.5× of the table = anomaly → **pause rollback**, inspect `da_config_reload_duration_seconds` p99 and `da_config_blast_radius_tenants_affected{effect="applied"}` distribution; escalate to maintainer if abnormal.

### Verification checklist (tick each after rollback completes)

```
[ ] 1. All N PRs reverted (git log --oneline | head -N all "Revert ..." commits)
[ ] 2. git-sync applied all reverts (kubectl exec git-sync -- git rev-parse HEAD == expected SHA)
[ ] 3. da_config_reload_trigger_total{reason="defaults"} delta from wave start ≈ tenants whose merged_hash only the defaults changes moved (one per tenant, not per file; a tenant whose own file changed in the same reload counts under source)
[ ] 4. da_config_reload_duration_seconds_count delta from wave start == 1 (debounce coalesced correctly)
[ ] 5. da_config_blast_radius_tenants_affected{effect="applied"} delta sum ≈ expected affected-tenant count
[ ] 6. Sample 5 tenants: da-tools tenant-verify <id> --expect-merged-hash <pre-base-snapshot> (exit 0 = pass; exit 1 = mismatch / tenant not found / duplicate declaration → go to the rollback decision; exit 2 = nothing was verified (bad arguments, wrong conf.d path, da-guard unavailable, crash, or another tenant in the tree declared twice so the whole tree is refused — stderr names the cause) → fix the command or the tree and re-run item 6, never roll back on it)
[ ] 7. ALERTS{severity!="info"} count over last 10 min ≤ pre-wave baseline + 5%
[ ] 8. Alertmanager Silenced alerts list is empty (no leftover silences obscuring observation)
```

**Item 6 is the core**: checksums must return to the pre-Base-PR `merged_hash`. Any mismatch = drift (some tenant PR partially reverted, or some cascading defaults missed). Capture a pre-Base-PR snapshot with `da-tools tenant-verify --all --json > pre-base.json` first, then compare after rollback to pinpoint drifted tenants. If da-tools was upgraded between the snapshot and the rollback, check that both sides use the same `merged_hash` rules: upgrading to the version that counts one value per threshold ([ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.en.md) §7) changes some tenants' `merged_hash`, so retake the snapshot after upgrading. Exit 1 with the tenant marked duplicate (with `--json`: `"error": "duplicate"` plus a `files` list; without it: `status: ERROR — duplicate` plus `declared in:` lines) is not hash drift but a **duplicate declaration**: the tenant appears in every file listed (e.g. a file the rollback failed to delete), so the tool refuses to compute a hash — remove the tenant's extra declaration so it lives in exactly one file, then re-run item 6 (a file may declare other tenants too; delete the whole file only when nothing else in it must stay). `--all` also exits 1 on a duplicate declaration (other tenants are still listed, but without a `merged_hash`: da-guard refuses such a tree as a whole); resolve it before taking the snapshot. Exit 2 is never a verification result: stderr names the reason; fix it and re-run.

> ⚠️ **Exit codes changed in [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) (breaking)**: earlier versions used "2 = mismatch, 1 = command or environment error". An item 6 runbook or script copied from an earlier version reads the new 1 (mismatch) as "not 2" and skips the rollback decision — update it to item 6 above.

### Tools not yet implemented (not scheduled)

- `make rollback-dryrun` Makefile target — one-command staging rehearsal in customer environment that auto-fills the time-budget table above

Until it exists, run the procedures in this section by hand; this section is also its specification.

---

## Frequently Asked Questions

### Q1: Do I need to clean up scrape config before migration?

**A**: No cleanup, but one addition: the database exporters' scrape jobs must inject a `tenant` label through relabeling (Step 1.4). Beyond that, Dynamic Alerting's Recording Rules create a clean abstraction over existing scrape config, aggregating and normalizing each exporter's metrics into standard metrics. You can incrementally improve scrape config after migration completes.

### Q2: What if one domain fails during migration?

**A**: Each domain is independent. If Redis cutover fails, restore the legacy rules and Alertmanager config from `*.backup-phase3` as in "Phase 3 Rollback"; other domains (MariaDB, Kafka, etc.) continue unaffected. `da-tools cutover` has no rollback option (not implemented yet), and it belongs to the migrate / shadow flow. Re-evaluate the issue and retry once fixed.

### Q3: How long does the entire migration take?

**A**: Phase 0 (audit) 1 day; Phase 1-3 per domain 2-3 weeks (Phase 2 usually 1-2 weeks); Phase 4 cleanup 2-3 days. Typical 5-domain migration takes 2-3 months.

### Q4: How do I monitor threshold-exporter performance?

**A**: `threshold-exporter` itself exposes Prometheus metrics. `da_config_scan_duration_seconds` shows config scan time, `da_config_reload_duration_seconds` shows reload time, and `count(user_threshold)` shows how many threshold rows are currently emitted.

### Q5: What if I get duplicate alerts (both old and new)?

**A**: In Phase 2 the source wraps the legacy sub-routes in a parent route with `continue: true`, so both channels receive the tenant's old and new alerts; that is the dual-run design (see Step 2.2). Phase 3 deletes the old rules, makes that parent route skip the pilot tenant with `tenant!="…"`, and regenerates the merged file, which eliminates the duplicates (see Step 3.1).

### Q6: What if a Rule Pack doesn't fit my domain?

**A**: Keep it in the old config. Dynamic Alerting supports incremental migration—some domains use Rule Packs, others stay on legacy rules.

---

## Migration Timeline (Typical 5-Domain Case)

| Phase | Duration |
|-------|----------|
| Phase 0 (global audit) | 1 day |
| Phase 1-3 (Redis) | 3 weeks |
| Phase 1-3 (MariaDB) | 2 weeks |
| Phase 1-3 (Kafka) | 2 weeks |
| Phase 1-3 (JVM) | 1.5 weeks |
| Phase 1-3 (Custom) | 2.5 weeks |
| Phase 4 (cleanup) | 2 days |
| **Total** | **~11 weeks (2.5 months)** |

---

## Related Resources

| Resource | Relevance |
|----------|-----------|
| [Migration Guide (tool-level reference)](../migration-guide.md) | ⭐⭐⭐ |
| [Scenario: Shadow Monitoring Full-Auto Cutover Workflow](shadow-monitoring-cutover.md) | ⭐⭐⭐ |
| [Architecture & Design §2.13 Performance Architecture](../architecture-and-design.md) | ⭐⭐⭐ |
| [da-tools CLI Reference](../cli-reference.md) | ⭐⭐ |
| [Scenario: Tenant Complete Lifecycle Management](tenant-lifecycle.md) | ⭐⭐ |
| [Scenario: GitOps CI/CD Integration Guide](gitops-ci-integration.md) | ⭐⭐ |
| [Scenario: Hands-on Lab Tutorial](hands-on-lab.md) | ⭐⭐ |
