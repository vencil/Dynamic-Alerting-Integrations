---
title: "Troubleshooting and Edge Cases"
tags: [troubleshooting, operations]
audience: [platform-engineer, sre, tenant]
version: v2.9.0
lang: en
---
# Troubleshooting and Edge Cases

> **Language / 語言：** **English (Current)** | [中文](troubleshooting.md)

> Related docs: [Architecture](architecture-and-design.en.md) · [HA Design](architecture-and-design.en.md#4-high-availability-design)

**Find your issue by symptom / role:**

| Symptom | Who it's for | Jump to |
|---------|--------------|---------|
| ConfigMap changed but exporter still shows old value | Platform / SRE | [SHA-256 Hot-Reload Delay](#sha-256-hot-reload-delay) |
| My alert should fire but doesn't | Tenant (diagnosis needs Platform / SRE help) | [Empty Vector Alerts Don't Fire](#empty-vector-alerts-dont-fire) |
| Multi-replica / multi-tenant values double-counted | Platform / SRE | [Dual-Replica Scrape Double-Counting](#dual-replica-scrape-double-counting) |
| Platform self-monitoring alerts are Firing in Prometheus but nobody is notified | Platform / SRE | [Platform Alerts Never Reach Anyone](#platform-alerts-never-reach-anyone) |
| Rules not loaded in an Operator environment | Platform Engineer | [Prometheus Operator Common Issues](#prometheus-operator-common-issues) |
| Every write through tenant-api answers 409 `TENANT_TREE_UNREADABLE` or 500 `TENANT_STORE_FAULT` | Platform Engineer | [Every tenant-api Write Is Refused](#every-tenant-api-write-is-refused-tenant_tree_unreadable--tenant_store_fault) |
| A PR is merged but tenant-api or the pages still show the old value | Platform Engineer | [tenant-api Still Reads Old Values After a Merge](#tenant-api-still-reads-old-values-after-a-merge-tenantapibasesyncstale) |
| A write of one tenant through tenant-api answers 409 `TENANT_FILE_DIRTY` (a batch: 422) | Platform Engineer | [A tenant-api Write Answers TENANT_FILE_DIRTY](#a-tenant-api-write-answers-tenant_file_dirty) |
| A write through tenant-api answers 422 `GENERATOR_FINDINGS`, 429 `GENERATOR_BUSY` / 422 `GENERATOR_REJECTED` or 503 `VALIDATOR_UNAVAILABLE` / `POLICY_UNAVAILABLE` | Platform Engineer | [tenant-api Writes Refused by the Generator Container](#tenant-api-writes-refused-by-the-generator-container-generator_findings--validator_unavailable) |

## SHA-256 Hot-Reload Delay

> 👤 **For:** Platform Engineer / SRE (requires `kubectl` cluster access)

**Scenario:** After ConfigMap update, threshold-exporter still shows old value

```bash
# Diagnosis
$ kubectl get configmap -n monitoring configmap-defaults -o jsonpath='{.metadata.generation}'
5

$ kubectl logs -n monitoring deployment/threshold-exporter | grep "SHA256"
2026-02-26T10:15:32Z SHA256: abc123... (old)
2026-02-26T10:20:45Z SHA256: def456... (updated after 5min)
```

**Cause:** Kubernetes syncs ConfigMap mounts at most every 60 seconds

⚠️ **Still the old value after a minute, and it never updates**: older exporters decided "file unchanged" for a symlinked conf.d entry (a ConfigMap volume's `key -> ..data/key` is one) from the symlink's own mtime only, so a `..data` swap was never seen ([#1969](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1969)). Affected (read from each version's code): v2.1.0–v2.7.x in every directory mode; v2.8.0–v2.9.1 when conf.d has no `_defaults.yaml` / `_defaults.yml` anywhere (flat mode); v2.0.x is not affected. From the fixed version on, both the symlink's and its target's stat are compared. On an affected version, only a restart (item 1 below) helps. ⚠️ The fix covers flat key layouts only: when ConfigMap `items` use a nested path (e.g. `team-a/x.yaml`), kubelet creates only a top-level directory symlink `team-a -> ..data/team-a`, the exporter does not follow directory symlinks, and those files are never loaded at all — a separate issue, tracked in [#1972](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1972). From the version that includes #1972 on, this is no longer silent: on every scan the exporter logs one `WARN: <path> is a symlink to a directory and is not followed; config files under it are NOT loaded` per such directory symlink, and `validate_config`'s `yaml_syntax` names it and FAILs (rc 1). The files are still not loaded; to make them take effect, use flat keys (an `items[].path` without `/`). A directory symlink whose own name looks like a config file (e.g. a `t.YAML` pointing at a directory) does not get this line; it prints the existing `WARN: cannot read <path>: ... is a directory` instead. A symlink to a real directory inside conf.d that the walker reaches anyway (no `.`-prefixed directory on the path) does not warn: those files are already loaded through their real path.

⚠️ **Edits to every tenant are ignored, and the log shows `duplicate tenant ID "<id>": defined in both <file A> and <file B>` every tick**: one tenant id declared in two files makes every scan fail and the whole tree stays at the last good config — edits to ANY tenant are not applied, not just that one; `/ready` still answers 200 and `da_config_reload_trigger_total` does not move ([#2452](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2452)). It happens with or without a `_defaults.yaml`, and either way the log shows one `WARN: cannot check config <config dir>: …` per tick: followed by `hierarchical scan: duplicate tenant ID …` with a `_defaults.yaml`, and directly by `duplicate tenant ID …` without one (flat mode). If a debounced reload was already scheduled, and had not yet run, when the duplicate appeared, its own scan fails once too and the log gains one `ERROR: scan failed: duplicate tenant ID …` line, worded the same in both modes (versions before [#2587](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2587) wrote `ERROR: hierarchical scan failed: …`, in flat mode as well — it does not mean the tree has a `_defaults.yaml`). From the version that includes #2452 on, each failure increments `da_config_scan_failures_total{reason="duplicate_tenant"}`, and once the config has been unscannable for more than 5 minutes the platform alert `ConfigScanFailing` fires (a missing config directory counts as `reason="walk_error"`, one that cannot be listed as `root_unreadable`, and one with no usable config file as `empty_tree` — [#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592); a path-encoded ConfigMap mount that `-config-decode-dir` cannot decode counts as `mount_decode`, and a mount carrying the encoding marker on an exporter without `-config-decode-dir` as `encoded_mount` — turn the chart's `thresholdConfig.pathEncoded` on for that one, [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)). ⚠️ With a `--reload-interval` above about 180s, a single failed tick can fire it too: the two clean scans around it can be up to about two intervals apart, so the config really did go more than 5 minutes without a successful scan. Measured in a tick-by-tick simulation (30s scrape): one failed tick never fires at 180s or below, fires in some cases at 190s and in every case at 200s–420s. Fix: remove one of the two declarations; the next tick reloads the tree, edits made in the meantime included, with no restart, and the alert resolves once that successful tick is scraped.

⚠️ **Single-file mode (`-config` points at one file): an edit does not take effect**: while the file cannot be read or does not parse, the exporter keeps serving the last good config and logs `WARN: cannot check config <file>: …` (or `ERROR: failed to reload config: …`) every tick. From the version that includes [#4414](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4414) on, `da_config_last_reload_successful` reads 0 (alert `ConfigReloadFailing`, warning, after 10 minutes); before it, nothing but the log showed it. Fix: correct the file; the next tick reloads and the gauge returns to 1.

⚠️ **Some tenants (or every tenant's thresholds inherited from `_defaults.yaml`) disappear from `/metrics` while other tenants keep updating**: usually a file or subdirectory that cannot be read (permissions, a dangling symlink, a FIFO / socket / device named like a config file), or a broken `_defaults.yaml`; when only one tenant disappears it can also be **its own tenant file** failing to parse (a syntax error, a tenant body that is not a mapping, a failing generic decode such as a scalar whose explicit tag its text does not satisfy like `!!int abc`, or a duplicate key under an unknown top-level key like `x-anchors:` — rejected whole since [#3063](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3063), so the file's other tenants go with it; `_`-prefixed platform files are exempt, see [#3131](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3131)) — that file's tenants are removed from `/metrics` (unless another file that parses declares them too), the log shows `WARN: skip unparseable file "<path>"` on every scan and `da_config_parse_failure_total{file_basename="<file>"}` rises (alert `ConfigParseFailure`). Before [#1980](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1980), a flat tree (no `_defaults.yaml`) kept its last good values on a hot reload and dropped them only on a restart. An unreadable file is not a scan failure — the rest of the tree still applies — so `ConfigScanFailing` does not fire; the log shows `WARN: cannot read …` / `WARN: cannot stat …` / `WARN: walk error at …` / `WARN: … is a special file (not a regular file) and is not read` every tick (before [#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939), a FIFO named like a config file blocked the scan forever: neither the reload nor any `da-guard` subcommand ever finished). From the version that includes [#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592) on, two state gauges cover it: `da_config_unreadable_files{reason}` (unreadable files / subdirectories; alert `ConfigFilesUnreadable`, critical) and `da_config_defaults_unusable{reason}` (`_defaults.yaml` files that do not parse or cannot be read; alert `ConfigDefaultsUnusable`); from the version that includes [#4415](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4415) on, `da_config_platform_files_unusable` counts root platform files that do not parse, such as `_profiles.yaml` (every tenant electing one of its profiles loses the thresholds the profile gives; alert `ConfigPlatformFilesUnusable`, critical). All of them stay non-zero for as long as the problem lasts and return to 0 on the next tick after the fix. ⚠️ Exception ([#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)): A file the scan has already read (so its prior result can be reused; the exception is a tenant file the scan marked as failing to parse, which is re-read on every scan and is not affected; `_`-prefixed reserved files such as `_defaults.yaml` are not parsed by the scan, so they are affected even when their content fails to parse) whose permissions alone then change (chmod / chown; content, mtime and size untouched) is not re-read by any scan that runs more than the 2 s mtime guard after its mtime — what counts is how old the mtime is at scan time, not when the chmod happened; with the default 30 s scan interval that is almost always the case — the scan reuses its prior result, so none of the WARNs or gauges above appear and its tenants keep being served; it is read and counted only once its mtime or size changes, or the exporter restarts. Conversely, a file an earlier scan already skipped as unreadable is read on the next tick once its permissions are fixed — no restart needed. Fix: correct the file mode / symlink or the YAML; no restart needed.

**Solution:**
1. Force restart: `kubectl rollout restart deployment/threshold-exporter`
2. Or wait for mount sync (typical < 1 minute) — **only when the exporter includes the [#1969](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1969) fix**; on the affected versions listed above waiting never helps, only a restart (item 1) does

## Empty Vector Alerts Don't Fire

> 👤 **For:** Tenant (symptom: my alert didn't fire); the diagnosis commands below need a Platform / SRE's PromQL / cluster access

**Scenario:** Redis has no deployed exporter, but Redis alert rules still evaluate

```promql
# Issue:
redis_memory_usage_percent{job="redis-exporter"} >= on(tenant) group_left
  user_threshold{metric="redis_memory_usage_percent", severity="warning"}

# Right side is empty vector (no Redis data in user_threshold)
# group_left matching fails → alert doesn't fire ✓ Expected behavior
```

**Verification (not an issue):**
```bash
$ kubectl exec -it prometheus-0 -c prometheus -- \
  promtool query instant 'count(redis_memory_usage_percent)'
0  # No Redis metric ✓
```

## Dual-Replica Scrape Double-Counting

> 👤 **For:** Platform Engineer / SRE (scrape config and recording rules)

**Scenario:** Prometheus scrapes from two threshold-exporter replicas, user_threshold values double

```
user_threshold{tenant="db-a", severity="warning"} 30  (from replica-1)
user_threshold{tenant="db-a", severity="warning"} 30  (from replica-2)
# ↓ sum by(tenant) would produce 60 (Wrong!)
```

**Fix:** Ensure all threshold rules use `max by(tenant)`

```yaml
- record: tenant:alert_threshold:slave_lag
  expr: |
    max by(tenant)  # ✓ Not sum
      user_threshold{metric="slave_lag"}
```

**Threshold vs Data — Aggregation Differences:**

This issue applies only to **threshold recording rules**. A threshold is inherently a configuration value (e.g., "connection limit = 100") — regardless of how many exporter replicas report it, the value is identical. Therefore `max by(tenant)` is the only semantically correct aggregation; there is no scenario where `sum` would be needed. The platform enforces this as follows:

1. **Platform Rule Packs**: All threshold recording rules use `max by(tenant)` by design
2. **`migrate_rule.py`**: generates no threshold recording rule — it migrates legacy rules verbatim, only injecting tenant isolation

On the other hand, **data recording rules** use context-dependent aggregation. For example, `mysql_threads_connected` (current connection count) reports the same value from every replica, so `max` is correct. But `rate(requests_total)` (per-second request volume) from distinct sources may require `sum`. Each rule pack's data recording rules choose their own aggregation, not constrained by the threshold aggregation rule described in this section.

## Platform Alerts Never Reach Anyone

> 👤 **For:** Platform Engineer / SRE

**Symptom:** Prometheus `/alerts` shows platform self-monitoring alerts (`ThresholdExporterAbsent`, `TenantApiSingleWriterBreach`, `FederationAuditPipelineSilent`, etc.) as Firing, the Alertmanager UI shows them too — but **nobody is notified**.

**Cause (usually not a fault — just not wired):** the platform self-monitoring rule pack ships with **no delivery**. `Watchdog` rides the index-0 heartbeat lane; **all the others** land in the root `default` receiver, which has **no notifier**, so that is where they stop. This is a deliberate shipping posture (we do not pre-wire alerts to a destination we don't know about).

**Diagnosis:**

```bash
# 1. Confirm Alertmanager actually has the alert (i.e. Prometheus did dispatch it)
kubectl exec -n monitoring deploy/alertmanager -- \
  amtool alert --alertmanager.url=http://localhost:9093

# 2. Ask Alertmanager which receiver this alert would be routed to
kubectl exec -n monitoring deploy/alertmanager -- \
  amtool config routes test --config.file=/etc/alertmanager/alertmanager.yml \
  alertname=ThresholdExporterAbsent severity=critical alert_source=platform
# `default` ⇒ not wired (the normal shipped state); `platform-enforced` ⇒ wired
```

**Fix:** wire it with a platform-wide enforced route — add `match: ['alert_source="platform"']` to `_routing_enforced` in `conf.d/_defaults.yaml` (every alert except `Watchdog` carries that label). For the full example, the `tenant=""` fallback trap, and limitations such as "one enforced route cannot cover both critical and platform", see [BYO Alertmanager Integration Guide §11](integration/byo-alertmanager-integration.en.md#11-delivering-platform-self-monitoring-alerts).

**Still nothing after wiring it?** Rule out, in order:

1. Whether `da-tools validate-config --config-dir conf.d/ --policy .github/deployment-policy.yaml` reports `_routing_enforced` as WARN + skipped (a malformed receiver, or a webhook domain outside the allowlist, **silently skips** the route). ⚠️ **`--policy` is not optional here**: the domain-allowlist check is guarded by `if allowed_domains:` in `_grar_routes.py`, so without a policy file there is no allowlist and the "domain blocked" cause cannot be reproduced — the bare command reports everything as fine.
2. Whether Alertmanager was actually reloaded after regenerating the config (see [§Step 6](integration/byo-alertmanager-integration.en.md#step-6-reload-alertmanager)).
3. Whether you accidentally used mode B (receiver containing `{{tenant}}`) — per-tenant enforced routes carry a `tenant="<name>"` matcher, and **every platform alert except the 3 named next has no tenant, so they are structurally unreachable**. ⚠️ Watch for the opposite symptom on those 3 (`TenantMetricsOverLimit` / `FederationRejectionRateAnomaly` / `FederationGatewayBackendErrors`): they **do** carry tenant and get **delivered into tenant channels** — which presents as "a tenant is complaining about platform alerts they don't understand" rather than "I got nothing". Both failures share one cause; see [BYO guide §11](integration/byo-alertmanager-integration.en.md#11-delivering-platform-self-monitoring-alerts).

⚠️ **Note the inverse failure — "too much" rather than "nothing"**: if some route uses `tenant=~".*"` to mean "all tenants", Alertmanager will **sweep platform alerts into the tenant channel** (a missing label is equivalent to an empty value). Switching to `tenant!=""` only fixes half of it — 3 platform alerts do carry a `tenant` label (`TenantMetricsOverLimit` / `FederationRejectionRateAnomaly` / `FederationGatewayBackendErrors`, the latter two only materialising it at fire time from `sum by (tenant)`). For "tenant alerts only" write the positive `alert_source="tenant"` (every tenant rule pack alert carries it since [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273)). ⚠️ The `tenant!=""` plus `alert_source=""` recommended before #1273 now **matches no tenant alert at all**; change it when you upgrade.

**Related:** the `Watchdog` heartbeat itself failing to egress is a different symptom — see [Alerting-Plane Self-Liveness §⑤ Troubleshooting](integration/alerting-plane-self-liveness.en.md).

---

> This document was extracted from [`architecture-and-design.en.md`](architecture-and-design.en.md).

## Prometheus Operator Common Issues

> 👤 **For:** Platform Engineer (Prometheus Operator deployment environment)

**Scenario:** PrometheusRule not taking effect when using Prometheus Operator (kube-prometheus-stack)

**Diagnosis**:
```bash
# Check if PrometheusRule is loaded
kubectl get prometheusrules -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting

# Check if Prometheus rejected the rule
kubectl logs -n monitoring prometheus-kube-prometheus-stack-prometheus-0 -c prometheus | grep "rule"

# Verify ruleSelector match
kubectl get prometheus -n monitoring -o jsonpath='{.items[0].spec.ruleSelector}'
```

**Common Causes and Fixes**:

1. **ruleSelector label mismatch**
   - Cause: PrometheusRule lacks labels required by the Prometheus CRD
   - Diagnosis: Compare `kubectl get prometheus -n monitoring -o jsonpath='{.items[0].spec.ruleSelector}'` output with PrometheusRule labels
   - Fix: Ensure PrometheusRule includes both `prometheus: kube-prometheus` and `release: kube-prometheus-stack`
   ```bash
   # Use operator-generate to produce correct labels automatically (both are on by default; override with --selector-label when your Helm release is named differently)
   da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir ./crds/
   da-tools operator-generate --rule-packs-dir rule-packs/ --selector-label release=<your-release> --output-dir ./crds/
   # Or manually patch existing CRD
   kubectl label prometheusrule <name> -n monitoring release=kube-prometheus-stack prometheus=kube-prometheus
   ```

2. **Namespace not in Prometheus monitoring scope**
   - Cause: Prometheus CRD's `ruleNamespaceSelector` does not include the target namespace
   - Diagnosis: `kubectl get prometheus -n monitoring -o jsonpath='{.items[0].spec.ruleNamespaceSelector}'`
   - Fix: Extend namespace selector or deploy PrometheusRule to an already-monitored namespace
   ```bash
   # Option A: Deploy CRD to monitoring namespace
   da-tools operator-generate --rule-packs-dir rule-packs/ --namespace monitoring --output-dir ./crds/
   # Option B: Modify Prometheus CRD ruleNamespaceSelector to include target namespace
   kubectl edit prometheus -n monitoring kube-prometheus-stack-prometheus
   # Add target namespace label under spec.ruleNamespaceSelector.matchLabels
   ```

3. **CRD API version mismatch**
   - Cause: the PrometheusRule and ServiceMonitor `operator-generate` emits are `monitoring.coreos.com/v1`, and the cluster does not serve that version (Operator CRDs missing or too old)
   - Diagnosis: `kubectl api-versions | grep monitoring.coreos.com`
   - Fix: install or upgrade the Prometheus Operator CRDs. `--api-version` only applied to the removed AlertmanagerConfig output and now exits 2; routing goes `generate-routes` → Secret → `configSecret` (see [Operator Alertmanager Integration](integration/operator-alertmanager-integration.en.md))

**Rollback Procedure** (from Operator back to ConfigMap mode):
```bash
# 1. Stop Operator management: delete PrometheusRule CRDs (and AlertmanagerConfigs left by older versions)
kubectl delete prometheusrule -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting
kubectl delete alertmanagerconfig -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting
# 2. Restore ConfigMap mode: Helm upgrade to switch rules.mode
helm upgrade threshold-exporter ./helm/threshold-exporter --set rules.mode=configmap
# 3. Verify ConfigMap rules are active
kubectl get configmap -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting
da-tools validate-config --config-dir ./conf.d/
```

> See also: [Operator Prometheus Integration](integration/operator-prometheus-integration.en.md) · [Operator Alertmanager Integration](integration/operator-alertmanager-integration.en.md) · [Operator GitOps Deployment](integration/operator-gitops-deployment.en.md)

## Every tenant-api Write Is Refused (`TENANT_TREE_UNREADABLE` / `TENANT_STORE_FAULT`)

> 👤 **For:** Platform Engineer / maintainers of tools that call tenant-api

**Symptom**: every write through tenant-api is refused with one of these ([#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939)):

- 409 `TENANT_TREE_UNREADABLE` (a batch: 422, `code: TENANT_TREE_UNREADABLE` per op)
- 500 `TENANT_STORE_FAULT` (a batch: 500 whole); the tenant-api log shows `conf.d holds unreadable entries`, and the platform alert `TenantApiStoreUnreadable` or `TenantApiStoreScanStale` fires
- 409 `TENANT_CONFIG_NOT_LOADABLE` with `config_error` `unreadable` or `not_regular_file`

When only a partial update of one tenant (a batch patch, `PUT .../custom-alerts`) is refused with `config_error` `not_round_trippable`, this section does not apply: re-emitting that file would also change content the update does not edit; see [Tenant API hardening §3.9](api/tenant-api-hardening.en.md#39-every-write-asks-the-generator-container-first-2903).

Unlike the exporter's `ConfigFilesUnreadable` (see [SHA-256 Hot-Reload Delay](#sha-256-hot-reload-delay)), this is about the copy of conf.d tenant-api mounts.

Causes and fixes: [Tenant API Hardening §3.8](api/tenant-api-hardening.en.md#38-a-write-is-refused-while-confd-holds-an-entry-that-cannot-be-read-2939).

## tenant-api Still Reads Old Values After a Merge (`TenantApiBaseSyncStale`)

> 👤 **For:** Platform Engineer

**Symptom**: in PR mode a PR has been merged but the pages and the read API still show the old value, and the platform alert `TenantApiBaseSyncStale` fires (about 20 minutes without a sync). Each write fetches the remote's base for itself, so most causes leave writes working, except that a whole-file `PUT` or a custom-alert write of a tenant changed on the remote since the sync stopped keeps answering 409 `CONFLICT`, refreshed or not, until the sync recovers; writes are refused too when the remote cannot be reached or the git configuration names a driver (below).

**How to find out**: look for `not brought up to the remote base` in the tenant-api log and read its `error`:

- Unreachable, timed out or refused authentication: check the network policies, GitHub / GitLab's status and `writeBack.token`; writes answer 503 then too. It catches up on its own once the network is back; a changed token Secret takes effect only in a new pod (`kubectl rollout restart`). When writes keep answering 503 because the fetch times out, raise `tenantApi.gitFetchTimeout`.
- `origin has no branch`: the branch in `writeBack.baseBranch` does not exist on the remote.
- `the local base branch holds commits the remote does not have`: this working directory has commits the remote lacks (for example the same PVC once ran in direct mode). Find out who made them with `git log` first, and that they are not content the remote removed on purpose (a leaked credential, say). Do not push this branch: an unwanted commit below a wanted one would be published with it. Export the ones to keep with `git format-patch origin/<base>`, apply only those in another clone and merge them the usual way; once the remote has them, drop the local ones with the `git reset --hard <commit>` the message gives. tenant-api never drops them itself.
- `prepare the changed files`: the changed files could not be written, usually a full disk.
- `bring the serving tree up to the base`: the working directory holds a file git cannot replace (a read-only mount, permissions); the message names it.
- The message names a `filter` / `diff` / `merge` driver: see [Tenant API Hardening §3.11](api/tenant-api-hardening.en.md).

## A tenant-api Write Answers TENANT_FILE_DIRTY

> 👤 **For:** Platform Engineer / maintainers of tools that call tenant-api

**Symptom**: in direct mode a write of one tenant answers 409 `TENANT_FILE_DIRTY` (a batch: 422, `code: TENANT_FILE_DIRTY` on the op), and a refresh and retry answers the same ([#1535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1535)).

**Cause**: in the repository tenant-api mounts, this tenant file differs from HEAD — someone changed it outside tenant-api without committing, `git add`-ed without committing, deleted it, left an untracked file of that name, or marked its index entry `skip-worktree` / `assume-unchanged`; for a tenant file reached through symlinks, a link on the way or the in-repository target changed counts too. The same difference in an entry at the conf.d root whose name starts with `_` (the root `_defaults.yaml` and the other root platform files) refuses the write too ([#3685](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3685)): run `git status -- '<conf.d>/_*'` (quoted, so git matches it and a deleted file is found too) first to find which one. try-local's seed repository commits only on first start; after you pull an updated `try-local/seed/conf.d/_*`, the root files differ from HEAD and every direct write answers this code: commit or restore those root files in the seed repository.

**Fix**: run `git status -- <tenant file>` in that repository (for the marks, `git ls-files -v -- <tenant file>`), commit or discard the change, then retry: `git restore --staged --worktree -- <tenant file>` for a tracked file, delete an untracked or gitignored file of that name, and for a newly added file commit it to keep it, or `git rm --cached -- <tenant file>` and delete the working-tree file to discard it. Details in [Tenant API Hardening §3.10](api/tenant-api-hardening.en.md#310-a-direct-write-is-refused-while-the-tenant-file-differs-from-head-1535).

## tenant-api Writes Refused by the Generator Container (`GENERATOR_FINDINGS` / `VALIDATOR_UNAVAILABLE`)

> 👤 **For:** Platform Engineers / maintainers of tools that call tenant-api

**Symptom**: a write that changes conf.d is refused ([#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)) and nothing is written:

- 422 `GENERATOR_FINDINGS`: the whole conf.d with the write applied does not pass `generate-routes --validate --strict`. Read the response's `findings[]`: `related: true` ones come from or touch this write; `pre_existing: true` ones were there before it. While a blocking problem sits elsewhere in the tree, every write is refused — fix it through tenant-api when it is in one tenant file whose repair makes the tree pass, otherwise (platform files, files in subdirectories, several tenants at once) in git. To reproduce locally, run `da-tools generate-routes --config-dir <conf.d> --validate --strict` with the container's da-tools version (in `da_generator_build_info`) and the same deployment policy file.
- 429 `GENERATOR_BUSY` (429 `GENERATOR_REJECTED` before [#3202](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3202); `reason` `busy`, `deadline`, `git_read`, `mismatch`, `no_time`): no verdict this time; resend after `Retry-After`. If it persists, check `tenant_api_generator_rejections_total` and the generator container's log.
- 400 `BAD_REQUEST` with a message starting `key verdict: error:`: the key verdict says no reader reads the key (a misspelt key, a `_` key the registry does not list, …; [ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.en.md) §5). Rename or remove it as the message says; one the file already held blocks too, so fix it as well. 429 `key_verdict_no_time` / `key_verdict_deadline` means the verdict ran out of time: resend after `Retry-After`; if it persists, check the generator's `da_generator_judgement_deadline_ratio` (the `GeneratorJudgementNearDeadline` alert).
- 422 `GENERATOR_REJECTED`: `key_verdict_memory` — as `memory` below; on every tenant-file write it usually means the tree has outgrown the size the default limits are supported for (the `GeneratorTreeNearSupportedSize` alert; see "Supported size" in the [CLI reference](cli-reference.en.md)); `key_verdict_error` — see the generator container's log; `too_large` — split the batch; `memory` — see the `GeneratorJudgementMemoryNearLimit` alert and raise the generator's `--memory-limit-bytes` together with the container's memory limit; `normalized` — a `.gitattributes` rule (eol, text, a filter) would rewrite the content before committing it: send it as git stores it (LF under `eol=lf`, say), or change the attributes.
- 503 `VALIDATOR_UNAVAILABLE` / `POLICY_UNAVAILABLE`: `tenant_api_policy_available` is 0 and `TenantApiPolicyUnavailable` fires. By `reason`: `unreachable` — is the generator container running (its image must ship `generator-service`; the chart's default `tools/v2.9.0` does not), under tenant-api's uid; `tool_fault` — tenant-api's log, or the generator's `/v1/status` `tool_fault`, names the program (da-guard / da-read / da-crdecode), its subcommand and why (`not_found`, `not_executable`: mostly a `$DA_*_BINARY` naming the wrong path or a file missing from the image; `stale`: the program is older than the tool); once fixed, the next judgement that runs through makes it ready again (a `rejected` one or a 400 does not); `generator_too_old` — change the image; `policy_unusable` / `policy_unreadable` — repair the deployment policy ConfigMap. `GENERATOR_REJECTED` and these 503s carry only `reason` (one tenant-api does not know is shown as `unknown`); the detail (paths, exception text, the original reason) is in tenant-api's log (`write refused: the generator …`, for batches `batch op refused: …`).

Every response code is described in [Tenant API hardening §3.9](api/tenant-api-hardening.en.md#39-every-write-asks-the-generator-container-first-2903).

---

## Related Resources

| Resource | Relevance |
|----------|-----------|
| ["故障排查與邊界情況"](./troubleshooting.md) | ⭐⭐⭐ |
| ["Grafana Dashboard Guide"] | ⭐⭐⭐ |
| ["da-tools CLI Reference"] | ⭐⭐ |
| ["Threshold Exporter API Reference"](api/README.en.md) | ⭐⭐ |
| ["Performance Analysis & Benchmarks"] | ⭐⭐ |
| ["BYO Alertmanager Integration Guide"] | ⭐⭐ |
| ["Bring Your Own Prometheus (BYOP) — Existing Monitoring Infrastructure Integration Guide"] | ⭐⭐ |
| ["Verified Scenarios"](scenarios/verified-scenarios.en.md) | ⭐⭐ |
