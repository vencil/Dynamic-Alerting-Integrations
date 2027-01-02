---
title: "Connect VictoriaMetrics"
tags: [integration, victoriametrics, vmagent, vmalert, metricsql]
audience: [platform-engineers, sre, vm-operators]
lang: en
---
# Connect VictoriaMetrics

> **Language / 語言：** [中文](./victoriametrics-integration.md) | **English (Current)**

The rule packs use only standard PromQL, so vmalert runs them unchanged. This page covers what VictoriaMetrics (VM below) does differently from Prometheus. For the steps that are the same it links to [Connect your own Prometheus](byo-prometheus-integration.en.md), called "the Prometheus page" below.

⛔ This page assumes **one VM holds the data of one cluster**. If several clusters write to the same VM, leave out `-external.label` in step 2: vmalert overwrites the cluster name already on the data with it, and alerts point at the wrong cluster. For what else that layout involves, see [Tenants across clusters](../design/multi-cluster-tenants.en.md).

| What Prometheus does | Who does it with VM |
|---|---|
| Scrape metrics | vmagent |
| Store and query | Single-node VM, or vminsert, vmselect and vmstorage in a cluster |
| Run rules, send alerts | vmalert |

## Step 1: scrape with vmagent

Follow [step 1](byo-prometheus-integration.en.md#step-1-scrape-the-tenants-exporters) and [step 2](byo-prometheus-integration.en.md#step-2-scrape-threshold-exporter) of the Prometheus page: put `global.external_labels.da_cluster` and the two scrape jobs in vmagent's `-promscrape.config`. Nothing in them changes, because vmagent reads the same format. The permissions are the same too; give them to vmagent's ServiceAccount.

With VM, `da_cluster` is written on every stored series. To confirm none is missing it, this query should return nothing:

```promql
up{da_cluster=""}
```

## Step 2: load the rule packs with vmalert

⚠️ The rules start sending alerts as soon as they are loaded. [Connect Alertmanager](byo-alertmanager-integration.en.md) first, so that it runs the generated config.

Follow [step 3](byo-prometheus-integration.en.md#step-3-load-the-rule-packs) of the Prometheus page to create the ConfigMaps and choose the packs, and mount them into the **vmalert** Pod. `platform`, `liveness` and `operational` are required here as well. vmalert's flags:

```yaml
args:
  - -rule=/etc/prometheus/rules/dynamic-alerts/*.yml
  - -configCheckInterval=1m                        # without it, ConfigMap updates are never loaded
  - -datasource.url=http://victoria-metrics:8428
  - -remoteWrite.url=http://victoria-metrics:8428  # required: recording rule results go here, and alerts read them
  - -remoteRead.url=http://victoria-metrics:8428   # keeps alert state across a vmalert restart
  - -notifier.url=http://alertmanager:9093
  - -external.label=da_cluster=cluster-a           # the same value as in vmagent
```

The URLs differ for a cluster:

| Flag | URL |
|---|---|
| `-datasource.url`, `-remoteRead.url` | `http://vmselect:8481/select/0/prometheus` |
| `-remoteWrite.url` | `http://vminsert:8480/insert/0/prometheus` |

⛔ Leave `-datasource.queryStep` at its default of 5 minutes. With a shorter value, a brief scrape gap is enough to make alerts fire at different times than on Prometheus; see [Differences from Prometheus](#differences-from-prometheus).

## Step 3: monitor vmalert itself

`PrometheusRuleEvaluationFailing`, `PrometheusConfigReloadFailed`, `PrometheusRuleEvaluationsMissed` and `PrometheusNotificationsDropped` in the rule packs read Prometheus' own metrics: **they do not see vmalert's problems**, and once Prometheus is gone they no longer fire. Have vmagent scrape vmalert's `/metrics`, and add these four:

```yaml
groups:
  - name: vmalert-health
    rules:
      - alert: VmalertRuleEvaluationFailing
        expr: |
          sum(increase(vmalert_alerting_rules_errors_total[10m])) > 0
          or sum(increase(vmalert_recording_rules_errors_total[10m])) > 0
        for: 15m
        labels: {severity: critical, alert_source: platform}
        annotations:
          summary: "vmalert fails to run some rules; alerts that depend on them may not fire"
      - alert: VmalertConfigReloadFailed
        expr: vmalert_config_last_reload_successful == 0
        for: 2m
        labels: {severity: warning, alert_source: platform}
        annotations:
          summary: "vmalert could not load the rules and still uses the old ones"
      - alert: VmalertEvaluationsMissed
        expr: increase(vmalert_iteration_missed_total[10m]) > 0
        for: 15m
        labels: {severity: warning, alert_source: platform}
        annotations:
          summary: "vmalert skipped evaluations of rule group {{ $labels.group }}; its alerts came late"
      - alert: VmalertNotificationsFailing
        expr: increase(vmalert_alerts_send_errors_total[10m]) > 0
        for: 15m
        labels: {severity: warning, alert_source: platform}
        annotations:
          summary: "vmalert could not deliver alerts to {{ $labels.addr }}"
```

The last two fire on trouble that lasts more than 5 minutes or keeps coming back, and it may be over by then.

If vmalert stops altogether, these four do not fire; if it can reach no Alertmanager, they fire but are not delivered. The `Watchdog` heartbeat covers both; see [The platform's own alerts](alerting-plane-self-liveness.en.md).

## Step 4: verify

Start single-node VM (vmselect in a cluster) with `-vmalert.proxyURL=http://vmalert:8880`; without it, VM cannot tell which rules are loaded. Then run:

```bash
da-tools byo-check prometheus --prometheus http://victoria-metrics:8428
```

For a cluster the URL is `http://vmselect:8481/select/0/prometheus`. To read the result, see [Verify](byo-prometheus-integration.en.md#verify) on the Prometheus page. Two things differ with VM:

- `cluster_identity` checks whether the stored data has `da_cluster`, not a configuration file. With several clusters in it you get a `⚠`.
- vmagent's configuration cannot be read, so two checks are missing. Make sure yourself that you copied `metric_relabel_configs`, and that `global.external_labels` has no `tenant`.

## Differences from Prometheus

The rules give the same result on both in most cases; only the ones below differ. VM does this by design; none of it is an error.

| Situation | What happens with VM | What to do |
|---|---|---|
| A series has just appeared, an exporter restarted, or scraping resumes after a long gap | Rate alerts (`rate(…) > threshold`, such as `OracleHighWaitTime`) can fire early, by at most one window (5 minutes) | When comparing side by side, VM firing first and Prometheus following within minutes is normal |
| The same | `TenantHAReplicasDegraded` and `WorkloadRolloutStuck` (StatefulSet) fire about 10 minutes later | Right after a deployment or a restart, do not take the absence of alerts to mean the replicas are healthy |
| A counter already has a small value when it first appears, typically on a new VM or when the kube-state-metrics Pod is replaced | VM counts it as growing from 0, so alerts based on `increase` can fire once by mistake. For example, a Pod with 4 to 9 restarts in its lifetime triggers `ThresholdExporterHighRestarts` | Check whether the counter is still growing. If not, it is a false alert and resolves once the window has passed (1 hour in this example) |
| Counting events in a period (`increase`) | VM uses the actual count; Prometheus extrapolates to a slightly higher number. With exactly 5 events in 5 minutes and a threshold of 5, only Prometheus fires | Keep it in mind for single-digit thresholds when the count equals the threshold |
| Every evaluation | By default vmalert queries data from 30 seconds ago (`-rule.evalDelay`), so alerts come about 30 seconds later. Alerts that read recording rules lag one or two more evaluations; groups without an `interval` are evaluated every minute by default | To shorten it, set `-evaluationInterval=15s`, as in the Prometheus configuration the platform ships |
| `-datasource.queryStep` was shortened | After one or two missed scrapes VM treats the data as gone: `absent()` fires early, and alerts with a `for:` start over and fire late | Keep the default. If you must change it, write your own `absent(X)` as `absent_over_time(X[5m])` |

vmalert adds an `alertgroup` label to every alert, holding the rule group's name. It does not affect the platform's routing. To leave it out, add `-disableAlertgroupLabel`.

Every change to the shipped rules is tested on vmalert's engine, and the differences found are listed in [`vm_deviation_catalog.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/vm_deviation_catalog.yaml).

## Move over from your current Prometheus

Replace the storage first, and leave the rules alone until it is stable. If you change both together and the alerts differ, you cannot tell why. Prometheus keeps scraping and notifying the whole time, until step 3 below.

### 1. Send the data to VM as well

| Approach | When | Cost |
|---|---|---|
| Deploy vmagent next to Prometheus and scrape the same targets (recommended) | Most cases | Every target is scraped twice |
| Add `remote_write` to Prometheus, pointing at VM | The targets cannot take a second scrape | Prometheus uses more memory, and you still have to replace it with vmagent before you can shut it down |

Pick one. With both, every sample is written twice.

With `remote_write`, drop what Prometheus computes itself. Otherwise it mixes with what vmalert writes back, in the same series, and the comparison means nothing:

```yaml
remote_write:
  - url: http://victoria-metrics:8428/api/v1/write
    write_relabel_configs:
      - source_labels: [__name__]
        regex: 'ALERTS|ALERTS_FOR_STATE|.+:.+|rule_pack_builtin_defaults_info|custom_recipe_info'
        action: drop
```

This pattern drops the alert state, the recording rules the platform ships, and those compiled from custom alerts. If your own recording rules have names without a colon, add each of them.

Collect for a week, then work out the disk size from VM's `vm_data_size_bytes`; that beats estimating up front. The [official capacity planning](https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#capacity-planning) shows how. Old data does not move by itself. If you need it, import it with the official [vmctl](https://docs.victoriametrics.com/victoriametrics/vmctl/); if not, shut Prometheus down once the old data has expired.

### 2. Run the same rules in vmalert, without notifying

Configure vmalert as in [step 2](#step-2-load-the-rule-packs-with-vmalert), load every rule Prometheus uses today, and replace `-notifier.url` with `-notifier.blackhole`. vmalert then evaluates as usual and writes the alert state to VM, but sends nothing to Alertmanager.

Run this on both sides. The alerts listed should match one by one, not just in number. Their labels should match too; vmalert may only have the extra ones you added with `-external.label`:

```promql
count without (alertgroup) (ALERTS{alertstate="firing"})
```

If they do not, look in [Differences from Prometheus](#differences-from-prometheus) first. Anything not listed there needs an explanation before you go on. Compare for long enough to include a weekend and your regular batch jobs.

### 3. Switch the notifications

**First make both sides send the same labels.** Alertmanager merges alerts only when every label matches, and one missing label can also send an alert down a different route. The query in step 2 does not show such a difference, because some labels are added only on sending. Open Status → Configuration in the Prometheus web UI and copy these two parts:

| In the Prometheus configuration | In vmalert |
|---|---|
| Each entry of `global.external_labels` | One `-external.label=<name>=<value>` per entry |
| `alerting.alert_relabel_configs` | The `-notifier.config` file below. Without this part you do not need the file |

`-notifier.config` replaces `-notifier.url`, so the file must name Alertmanager as well:

```yaml
# notifier.yaml
static_configs:
  - targets: ["alertmanager:9093"]
alert_relabel_configs: []   # replace with the part you copied
```

Then switch in this order; the other way round there is a gap in which nobody is notified:

1. Replace `-notifier.blackhole` with `-notifier.url` (or the `-notifier.config` above) so that vmalert sends to Alertmanager, and add `-disableAlertgroupLabel`.
2. Confirm that vmalert really delivers: its `vmalert_alerts_sent_total` keeps growing and `vmalert_alerts_send_errors_total` does not. Then look in Alertmanager: each alert should appear once. If one appears twice, the labels still differ; do not go on yet.
3. Remove `rule_files` from the Prometheus configuration and reload it. It stops evaluating rules but still answers queries. With Prometheus Operator, change `ruleSelector` so that it selects no rules.

To go back, reverse it: restore `rule_files` and reload first (start Prometheus again if you already shut it down). Wait until its Rules page shows every rule evaluated and the alerts that should fire are firing again, then set vmalert to `-notifier.blackhole`.

### 4. Move whatever queries Prometheus

Add VM as a data source in Grafana and point the dashboards at it. ⚠️ Some dashboards hard-code the data source UID in a variable or an annotation query, where the UI does not show it; search the dashboard JSON itself. Change every other tool that has the Prometheus URL configured, too.

### 5. Shut Prometheus down

**1. Confirm that vmagent scrapes every target.** If you used `remote_write`, deploy vmagent and leave `remote_write` in place for now. Compare the two target lists one by one, including targets that are `down`; equal counts can hide different targets:

```bash
targets() {
  curl -sf "http://localhost:$1/api/v1/targets?state=active" -o "$2.json" &&
  jq -r '.data.activeTargets[] | "\(.labels.job) \(.labels.instance) \(.health)"' "$2.json" > "$2.txt" &&
  sort -o "$2.txt" "$2.txt" && [ -s "$2.txt" ] || { echo "no target list from $2"; return 1; }
}
targets 9090 prometheus && targets 8429 vmagent &&
  diff prometheus.txt vmagent.txt && echo "same targets"
```

Go on only when it prints `same targets`. Lines starting with `<` are targets vmagent misses or sees in another state. If vmagent or Prometheus is sharded, combine the lists of all the shards first.

**2. Remove `remote_write`**, if you used it. Not before step 1: a target vmagent misses would lose its data at once, and its alerts with it.

**3. Stop Prometheus.** Once nobody queries the old data, set the replicas to 0. **Do not run `helm uninstall` yet**:

| Deployed with | Does `helm uninstall` delete the data? |
|---|---|
| `prometheus-community/prometheus` (the chart creates the PVC itself) | Yes. With a StorageClass whose `reclaimPolicy` is `Delete`, it cannot be recovered |
| `kube-prometheus-stack` (Prometheus Operator creates the PVC) | Not by default, unless `persistentVolumeClaimRetentionPolicy.whenDeleted` is set to `Delete` |

With the Operator, set `prometheus.prometheusSpec.replicas: 0`; the Operator reverts a plain `kubectl scale`. ⚠️ If `persistentVolumeClaimRetentionPolicy.whenScaled` is `Delete`, scaling to 0 deletes the data as well, so check that it is still the default, `Retain`.

## Bring your own rules

The [migration guide](../migration-guide.en.md) has the steps for moving rules. With VM, first check whether your rules use anything only MetricsQL has, because `da-tools migrate` rejects such rules:

```bash
da-tools parser import --input prom-rules.yaml --fail-on-non-portable
```

Exit code 0 means every rule also runs on Prometheus. If it is 1, find the rules whose `prom_compatible` is `false` in the output and rewrite them in standard PromQL. The fields are described in the [CLI reference](../cli-reference.en.md#parser).
