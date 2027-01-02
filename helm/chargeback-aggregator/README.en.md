# chargeback-aggregator chart

> 中文：[README.md](README.md)

Works out every day how much Prometheus query capacity each tenant used and writes a CSV: samples scanned, execution time, number of queries.

- **Every value**: [VALUES.md](VALUES.md)
- **Enabling it, reading the report, troubleshooting**: [chargeback runbook](../../docs/internal/chargeback-aggregator-runbook.md) (Chinese)

The data comes from Prometheus's query log, not from the gateway's request count. That count gives a huge query and a tiny one the same weight, so it cannot be used for billing.

```
Prometheus query log → vector → victorialogs → daily CronJob → CSV on a PVC
```

## Install

Install [`victorialogs`](../victorialogs/README.en.md) first, turn on Prometheus's query log (off by default) and have [`vector`](../vector/README.en.md) collect it; the steps are in the runbook. When the window holds no query log at all, the Job fails instead of writing an empty report.

```bash
helm install chargeback ./helm/chargeback-aggregator -n monitoring \
  --set victorialogs.auth.existingSecret=victorialogs-chargeback-aggregator
```

Do not add `--wait`: the volume is only bound at the first run. To run it once right away, add `--set manualJob.enabled=true`.

## Values you are most likely to change

| Key | When |
|---|---|
| `schedule`, `windowHours` | Another run time or reporting window |
| `output.retentionDays`, `output.pvcSize` | Keep reports longer |
| `victorialogs.url` | The log store is in another namespace; change `networkPolicy.victorialogsNamespaceLabel` with it, and add `from.namespace` to `chargeback-aggregator` in the `auth.consumers` of [`victorialogs`](../victorialogs/README.en.md), or the connection is blocked |

## Limits

- `tenant=platform` in the report is the platform's own load (alerting rules, operators). **Do not bill it to a customer.**
- It measures usage, not money.
- Once a day, not in real time.
- If the log store was not installed from this repository's chart, or not on port 9428, set `networkPolicy.enabled` to `false` and write your own rule.
