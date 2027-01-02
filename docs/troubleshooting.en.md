---
title: "Troubleshooting"
tags: [troubleshooting, operations]
audience: [platform-engineer, sre, tenant]
lang: en
---

# Troubleshooting

> **Language / 語言：** [中文](./troubleshooting.md) | **English (Current)**

Common situations after the platform is live. For problems during a migration, see [shadow comparison and cutover](shadow-monitoring-sop.en.md).

**If a platform alert is firing, read its own `description` first.** The cause, the impact and the fix are written there; all of them are listed in the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md). This page helps you get from what you see to where to look.

| What you see | Where to look |
|---|---|
| You changed a threshold and alerts behave as before | [A config change has no effect](#a-config-change-has-no-effect) |
| You changed a rule and the alert behaves as before | [A rule change has no effect](#a-rule-change-has-no-effect) |
| A tenant's thresholds disappeared from `/metrics` | [A tenant's thresholds are gone](#a-tenants-thresholds-are-gone) |
| A tenant's alert should fire but does not | [An alert does not fire](#an-alert-does-not-fire) |
| Your own query shows twice the threshold | [Thresholds are doubled](#thresholds-are-doubled) |
| Platform alerts fire in Prometheus but nobody is told | [Platform alerts send no notification](#platform-alerts-send-no-notification) |
| You use the Prometheus Operator and rules are not loaded | [The Prometheus Operator does not load the rules](#the-prometheus-operator-does-not-load-the-rules) |
| `CronJobLastRunFailed` is firing | [CronJobLastRunFailed](#cronjoblastrunfailed) |
| `ChargebackQueryLogOff` is firing | [ChargebackQueryLogOff](#chargebackquerylogoff) |
| `MassExporterOutage` is firing | [MassExporterOutage](#massexporteroutage) |
| `PrometheusRuleEvaluationsMissed` is firing, or alerts are late across the board | [PrometheusRuleEvaluationsMissed](#prometheusruleevaluationsmissed) |
| `PrometheusNotificationsDropped` is firing | [PrometheusNotificationsDropped](#prometheusnotificationsdropped) |
| Saving from the portal or the API fails | [tenant-api rejects a write](#tenant-api-rejects-a-write) |
| The PR is merged but the page shows the old value | [The old value is still shown after a merge](#the-old-value-is-still-shown-after-a-merge) |

## A config change has no effect

Compare the config fingerprints to see which version the exporter serves:

```bash
for p in $(kubectl -n monitoring get pods -l app=threshold-exporter -o name); do
  kubectl get --raw "/api/v1/namespaces/monitoring/pods/${p#pod/}:8080/proxy/metrics" | grep '^da_config_info'
done
da-tools guard effective --config-dir conf.d/ > effective.json; echo "exit code: $?"
jq '{config_hash, parse_failed, unreadable}' effective.json
```

**The exit code is not 0**: do not compare fingerprints yet. The exporter cannot read the files listed in `parse_failed` and `unreadable` and skips them, so they are not in effect even when the fingerprints match. Fix them with `da-tools validate-config` first.

**Every Pod matches your local value**: the new config is live. The problem is in the rules or the routing; go to [An alert does not fire](#an-alert-does-not-fire).

**A Pod shows a different value**: the new config has not reached that Pod.

1. With Helm, config does not update by itself. After editing conf.d, regenerate the ConfigMaps and run `helm upgrade`; the pods are then replaced. See the [GitOps deployment guide](integration/gitops-deployment.en.md) for the steps, and `kubectl -n monitoring rollout status deployment/threshold-exporter` to see whether the replacement finished.
2. If the replacement does not finish, the new pod usually cannot read the config and does not start, while the old one keeps serving. Read what the pod that is not Ready says:

   ```bash
   kubectl -n monitoring get pods -l app=threshold-exporter
   kubectl -n monitoring logs <the pod that is not Ready>
   ```

3. If conf.d is mounted into the pod without Helm (git-sync, for example), check for `ConfigScanFailing` or `ConfigReloadFailing`. The most common cause is **the same tenant written in two files**: this holds back changes for every tenant, not just that one. The `duplicate tenant ID` line in the log names both files.

## A rule change has no effect

Prometheus does not notice on its own that a rule file changed; something has to tell it to reload. In the platform's deployment that is `config-reloader`, in the same pod. See which part has stopped:

```bash
kubectl -n monitoring exec deploy/prometheus -c prometheus -- grep -r '<what you changed>' /etc/prometheus/rules
kubectl -n monitoring get pods -l app=prometheus
kubectl -n monitoring logs deploy/prometheus -c config-reloader --tail=20
kubectl -n monitoring logs deploy/prometheus -c prometheus | grep 'loading groups failed'
```

| What you see | What to do |
|---|---|
| The container still has the old content | The new ConfigMap has not arrived. If you just applied it, wait a minute or two; with GitOps, check that it synced |
| `config-reloader` is not running or keeps restarting | If it never started, run `kubectl -n monitoring describe pod <pod>` and check for a failed image pull; if it keeps restarting, read its log. No rule change takes effect until it is fixed |
| The log has `loading groups failed` | A rule file has an error, and Prometheus went back to the old rules. That line names the file and position; fix it and apply again. `PrometheusConfigReloadFailed` also fires |
| `config-reloader` is running but logged no recent reload | It may be stuck, and **no alert fires** for that. Run `kubectl -n monitoring rollout restart deployment/prometheus` |

When `ConfigReloaderHighRestarts` or `ConfigReloaderNotStarting` fires, check the `pod` on the alert first: the Alertmanager pod has a `config-reloader` too. If that is the broken one, notification routing is what stopped updating; run the commands against that pod.

A change to `prometheus.yml` itself always needs a restart of the Prometheus pod: `config-reloader` only watches the rules directory.

If you run your own Prometheus without `config-reloader`, see [BYO Prometheus integration](integration/byo-prometheus-integration.en.md).

## A tenant's thresholds are gone

When other tenants are fine and only some are missing, a file usually cannot be read. The exporter skips it and keeps serving the rest.

```bash
da-tools validate-config --config-dir conf.d/
```

It names the broken file. The alert that fires tells you which kind it is:

| Alert | What is broken | Who is affected |
|---|---|---|
| `ConfigParseFailure` | A tenant file has a syntax error | The tenants in that file |
| `ConfigFilesUnreadable` | A file or directory cannot be read (permissions, a dangling link) | The tenants inside it |
| `ConfigDefaultsUnusable` | `_defaults.yaml` | Every tenant that inherits from it |
| `ConfigPlatformFilesUnusable` | `_profiles.yaml` and similar files at the root | Tenants that use the profile |

Fix the file and deploy again; no extra restart is needed.

When the file is read but one of its values does not take effect as written, one of these fires instead:

| Alert | What is wrong | Effect |
|---|---|---|
| `ConfigValuesNotServed` | The value is not a number, its severity is misspelled, a schedule window is malformed, or one dimensional key is written in two spellings (label order or spacing) | That value is not used: the default above it is, or there is no threshold when there is no default. A bad window only loses that window; of two spellings, one is used. An exact duplicate key is not this alert: the whole file is then refused, see the table above |
| `ConfigRetiredThresholdKey` | A retired threshold key is still written after an upgrade | The value triggers no platform alert. The exporter log says which key to write instead and whether the unit changed |

To find the file, use `da-tools guard effective --config-dir conf.d/` for the first (see `not_served`), and `grep -rn <key> conf.d/` for the second.

## An alert does not fire

An alert compares data with a threshold. If either side is missing it does not fire, and nothing reports an error. Query each side in Prometheus to see which one is missing:

```promql
user_threshold{tenant="<tenant>"}
{__name__=~"tenant:.+", tenant="<tenant>"}
```

The first is the thresholds, the second the data the rule packs compute. If both are there, look at the alert's current state:

```bash
da-tools check-alert <alert name> <tenant> --prometheus http://localhost:9090
```

`inactive` only means it is not firing. A misspelled alert name or a rule that is not loaded is also `inactive`; check on Prometheus' Rules page that the rule exists.

Common causes:

- **No data**: the tenant has no matching exporter, or the exporter stopped. Silence for a database you do not run is normal.
- **No threshold**: the value is `"disable"`, or the key is misspelled. `da-tools explain-keys --config-dir conf.d/ --tenant <tenant>` shows who reads each key.
- **Silenced or in maintenance**: check `_silent_mode` and `_state_maintenance`. A silenced alert is still visible in Prometheus but sends no notification; in maintenance most alerts do not appear in Prometheus either, but rules marked `maintenance: page` (a whole cluster down, for example) still fire.
- **It fires, but goes elsewhere**: `da-tools explain-route --config-dir conf.d/ --tenant <tenant>` shows who receives it.

## Thresholds are doubled

The exporter runs several replicas, and each one emits the same `user_threshold`. A threshold is a setting, equal on every replica, so take the `max`, never the `sum`:

```promql
max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"})
```

The shipped rules already do this. Only rules and queries you write yourself need care.

## Platform alerts send no notification

Alerts about the platform itself **are not sent to anyone as shipped**, because the platform cannot know where to send them. Check whether that is the reason:

```bash
kubectl exec -n monitoring deploy/alertmanager -- \
  amtool config routes test --config.file=/etc/alertmanager/alertmanager.yml \
  alertname=ThresholdExporterAbsent severity=critical alert_source=platform
```

- It returns `default`: not connected yet. Set a receiver as described in [The platform's own alerts](integration/alerting-plane-self-liveness.en.md#3-receive-the-platforms-other-alerts).
- It returns `platform-enforced`: connected. Check the two items below.

Connected, but still nothing arrives:

1. **The receiver was skipped.** When its settings are wrong or its domain is not on the allowlist, the generator skips it and only prints a warning. Always pass `--policy` when validating, otherwise domains are not checked: `da-tools validate-config --config-dir conf.d/ --policy <the policy file you deploy with>`.
2. **Alertmanager was not reloaded**; see [Connect your own Alertmanager](integration/byo-alertmanager-integration.en.md#3-deploy-and-reload).

The `Watchdog` heartbeat is a separate path; see [The platform's own alerts](integration/alerting-plane-self-liveness.en.md).

## The Prometheus Operator does not load the rules

```bash
kubectl get prometheus -A -o jsonpath='{.items[0].spec.ruleSelector}{"\n"}{.items[0].spec.ruleNamespaceSelector}{"\n"}'
kubectl get prometheusrules -n monitoring --show-labels
```

| What you find | Fix |
|---|---|
| The `PrometheusRule` lacks a label that `ruleSelector` requires | Generate again with it: `da-tools operator-generate --rule-packs-dir rule-packs/ --selector-label release=<your release> --output-dir ./crds/`, then `kubectl apply -f ./crds/` (with GitOps, commit it) |
| The rules' namespace is not covered by `ruleNamespaceSelector` | Generate with `--namespace` set to a covered namespace |
| `kubectl api-versions` does not list `monitoring.coreos.com/v1` | Install or upgrade the Prometheus Operator CRDs |

`da-tools operator-check` finds a missing CRD and counts the rules, but **it does not notice a label mismatch**; use the two commands above for that. To go back to ConfigMap mode, see [Go back to ConfigMap mode](integration/prometheus-operator-integration.en.md#go-back-to-configmap-mode).

## CronJobLastRunFailed

The latest run of a CronJob in `monitoring`, or of one this project's charts ship, failed. The alert's `owner_name` is its name and `namespace` is where it runs. **Not urgent**; handle it in working hours.

```bash
kubectl get jobs -n <namespace> --sort-by=.status.startTime | grep <owner_name>   # newest at the bottom
kubectl logs -n <namespace> job/<failed job> --tail=50
kubectl get cronjob <owner_name> -n <namespace> \
  -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[*].image}{"\n"}'
```

| What the log says | What to do |
|---|---|
| `No such file or directory`, or an unknown command | The image is too old to contain the program the job runs. Use a newer image |
| It cannot reach a service | Check that the service is healthy and that NetworkPolicy allows the traffic |
| You do not need this CronJob for now | `kubectl patch cronjob <owner_name> -n <namespace> -p '{"spec":{"suspend":true}}'`; the alert clears once it is suspended |

After the fix, run it once by hand to confirm. One success clears the alert, and you do not have to delete the failed job:

```bash
kubectl create job --from=cronjob/<owner_name> <owner_name>-manual-$(date +%s) -n <namespace>
```

## MassExporterOutage

More than 5 tenants and more than 10% of the exporters stopped answering at the same time. This is almost always **something shared**, such as nodes, the network or the image registry.

⛔ **Do not fix tenants one by one.** Restarting single exporters does not solve the problem and only delays it.

```bash
kubectl get nodes                                             # any NotReady or SchedulingDisabled?
kubectl get events -A --sort-by=.lastTimestamp | tail -30     # recent drains, rolling updates, failed image pulls
# Port-forward Prometheus to localhost:9090 first; one kind of error usually stands out
curl -s localhost:9090/api/v1/targets | jq -r '.data.activeTargets[]
  | select(.labels.job=="tenant-exporters" and .health!="up") | .lastError' \
  | sort | uniq -c | sort -rn | head
```

Fix the shared cause: restore the nodes, repair the network or NetworkPolicy, repair the registry. Exporters usually recover on their own and the alert clears with them.

If it is none of these:

- **Other scrape targets are failing too**: check Prometheus itself first.
- **You just removed a batch of tenants**: their `_expected_exporters` is still in conf.d. Remove it and the alert clears.
- **You want to know which cluster**: this alert is not per cluster. Read `da_cluster` on the `TenantExporterAbsent` alerts firing with it. This needs your metrics to carry `da_cluster`; without it, a single missing cluster goes unnoticed.

## ChargebackQueryLogOff

The billing job `chargeback-aggregator` is on, but Prometheus writes no query log, so what tenants query right now is **not recorded and cannot be recovered later**. The query log is off by default; you are most likely to see this after an upgrade when you already billed for queries.

- **You bill for queries**: add `query_log_file: /dev/stderr` to `global` in the Prometheus configuration, then send Prometheus `POST /-/reload`; no restart is needed. The alert clears once `prometheus_engine_query_log_enabled` is 1.
- **You do not**: remove `chargeback-aggregator`, or suspend it: `kubectl patch cronjob chargeback-aggregator -n <namespace> -p '{"spec":{"suspend":true}}'`.

A Prometheus that does not scrape itself never fires this alert. Then the daily job fails, and [`CronJobLastRunFailed`](#cronjoblastrunfailed) tells you.

## PrometheusRuleEvaluationsMissed

Within the last 25 minutes a rule group took longer to evaluate than its interval, so Prometheus skipped the next round, for more than 5 minutes or again and again. Alerts of that group fire and resolve late. A single missed round now and then does not fire this alert.

**It may be over by the time this fires.** To see whether rounds were missed in the last 5 minutes, query `increase(prometheus_rule_group_iterations_missed_total[5m]) > 0`; no result means it has recovered.

First find out which groups are slow and whether Prometheus has enough CPU. Port-forward Prometheus to `localhost:9090` and query:

```promql
# evaluation time as a share of the interval; near or above 1, rounds are missed
topk(5, prometheus_rule_group_last_duration_seconds / prometheus_rule_group_interval_seconds)
# CPUs in use; right at the limit means there are too few
rate(process_cpu_seconds_total{job="prometheus"}[5m])
```

| What you see | What to do |
|---|---|
| Many groups are slow and CPU sits at the limit | Raise the CPU of Prometheus. For usage by tenant count, see [Benchmarks](benchmarks.en.md#3-capacity-how-to-size-it) |
| Many tenants are down at the same time | An outage means more alerts to evaluate, so every round is slower. Deal with the outage first; if this still fires afterwards, add CPU |
| Only rules you added yourself are slow | Simplify the rule, or give its group a longer `interval` |

## PrometheusNotificationsDropped

Within the last 25 minutes Prometheus could not deliver alerts to Alertmanager and gave up, for more than 5 minutes or again and again. The `alertmanager` label says which one (older Prometheus versions have no such label; on 2.42 this fires only when none of them can be reached).

**Alertmanager may be back by the time you get this**: with only one, this alert cannot be delivered until it is. To see whether alerts were dropped in the last 5 minutes, query `increase(prometheus_notifications_dropped_total[5m]) > 0`; no result means it has recovered.

If another Alertmanager receives the alerts, notifications are unaffected; if there is only one, **nobody received** the alerts of that period, so look at the `/alerts` page of Prometheus first to see what is firing.

```bash
kubectl -n monitoring logs deploy/prometheus -c prometheus | grep -iE 'Error sending alert|dropping alerts' | tail
kubectl -n monitoring get pods -l app=alertmanager
kubectl -n monitoring describe pod -l app=alertmanager | grep -A5 'Last State'
```

| What you see | What to do |
|---|---|
| `Last State` of Alertmanager is `OOMKilled` | Raise the memory of Alertmanager. Its usage jumps when many tenants go down at once; for how much, see the [capacity table](benchmarks.en.md#alertmanager-memory) |
| `connection refused`, a timeout or an unknown host | Check that the Alertmanager pod is Ready and that no NetworkPolicy blocks it |
| A 4xx or 5xx response | Read the Alertmanager log |
| `Alert notification queue full` | Alertmanager takes alerts in too slowly; check its CPU and memory first |

When no Alertmanager can be reached, this alert cannot be delivered either. The [`Watchdog` heartbeat](integration/alerting-plane-self-liveness.en.md) is what notices that.

## tenant-api rejects a write

Look at `code` in the response. When a write is rejected, nothing was written.

| `code` | Meaning | What to do |
|---|---|---|
| `GENERATOR_FINDINGS` | The config as a whole would be invalid after this write | Follow `findings[]`. `related: true` was caused by this write; `pre_existing: true` was already broken and has to be fixed first |
| `BAD_REQUEST` with a message starting `key verdict:` | A key nobody reads, usually a typo | Rename or remove it as the message says |
| `GENERATOR_BUSY` | There was no time to judge this write | Send it again after `Retry-After`; if it keeps happening, look at the `GeneratorJudgement*` alerts |
| `GENERATOR_REJECTED` | The write cannot be judged, and sending it again gives the same result | Read `reason`; split a batch that is too large |
| `VALIDATOR_UNAVAILABLE`, `POLICY_UNAVAILABLE` | The checking container or the policy file is unusable | Read `reason` and the `TenantApiPolicyUnavailable` alert |
| `TENANT_TREE_UNREADABLE` | conf.d contains a dangling link, which blocks **every** write; no alert fires | Fix or remove the link in Git |
| `TENANT_STORE_FAULT` | tenant-api's copy of conf.d contains an unreadable file, which blocks **every** write | See the `TenantApiStoreUnreadable` alert; the log names the file |
| `TENANT_FILE_DIRTY` | Someone changed the file outside tenant-api without committing | See below |
| `CONFLICT` | Someone else changed it first | Refresh and save again. If it keeps happening, see the [next section](#the-old-value-is-still-shown-after-a-merge) |

Retrying does not clear `TENANT_FILE_DIRTY`. In the repo that tenant-api mounts, look at the change and decide whether to keep it. If the tenant file is clean, check the `_`-prefixed files at the conf.d root; they block writes too:

```bash
git status -- <tenant file> '<conf.d>/_*'
git restore --staged --worktree -- <tenant file>   # discards the change; commit it instead to keep it
```

`git restore` does nothing for a file that `git status` lists as untracked (`??`); commit or delete it. If `git status` is clean and the write is still rejected, see [A file was changed but not committed](api/tenant-api-hardening.en.md#a-file-was-changed-but-not-committed-tenant_file_dirty).

For the other codes, see [Tenant API: when you get an error](api/tenant-api-hardening.en.md#when-you-get-an-error).

## The old value is still shown after a merge

In PR mode tenant-api updates from the remote at a fixed interval. After about 20 minutes without an update, `TenantApiBaseSyncStale` fires; until it recovers, writes to the tenants that changed can keep returning `CONFLICT`.

```bash
kubectl -n <namespace> logs deployment/tenant-api | grep 'not brought up to the remote base'
```

| `error` contains | What to do |
|---|---|
| Connection, timeout or authentication failures | Check the network and `writeBack.token`. Restart the pod after changing the token |
| `origin has no branch` | The branch in `writeBack.baseBranch` does not exist |
| `holds commits the remote does not have` | There is a local commit the remote lacks. Find its origin with `git log` first; ⚠️ do not just push it, it may contain a credential that was removed on purpose. Export what you want to keep with `git format-patch`, merge it from another clone, then drop the local copy with the `git reset` command in the message |
| `prepare the changed files` | Usually a full disk |
| `bring the serving tree up to the base` | A file cannot be replaced (read-only mount, permissions); the message names it |
| `filter`, `diff` or `merge` driver | See [A driver in the Git configuration](api/tenant-api-hardening.en.md#a-driver-in-the-git-configuration-git_driver_configured) |
