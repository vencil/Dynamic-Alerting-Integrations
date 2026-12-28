# threshold-exporter chart

> 中文：[README.md](README.md)

Deploys threshold-exporter, which turns each tenant's thresholds in conf.d into Prometheus metrics.

- **Install command and version**: [component README, "部署"](../../components/threshold-exporter/README.md#部署) (Chinese; the commands stand on their own)
- **Every value**: [VALUES.md](VALUES.md)
- **Upgrading from an older chart** (`thresholdConfig.tenants`, `defaults`, `existingConfigMap`): [moving to shards](../../docs/integration/gitops-deployment.en.md#moving-from-an-older-chart-to-shards). Besides the old `thresholdConfig` keys, delete two more things from the values you saved: `ruleLabels`, `receiverTemplate` and `secretRef` under `rules.operator` (the chart refuses them), and an `image.tag` pinned to the old version (the new pods would not start)

## Before you install

- **conf.d is not written in values.** Assemble it into ConfigMap shards with `make configmap-assemble` or `da-tools guard confd-split`, then hand the generated `values.yaml` to the chart. Without the list the render fails and names the steps.
- **A misspelled value fails the install** instead of being ignored (`values.schema.json`).
- **The chart ships no alerting rules.** Mount the Rule Packs into Prometheus yourself: [bring your own Prometheus](../../docs/integration/byo-prometheus-integration.en.md).

## Values you are most likely to change

| Key | When |
|---|---|
| `thresholdConfig.configMaps` | Required; passed in by the file the assembly step writes |
| `rules.mode` | `operator` with the Prometheus Operator: creates a ServiceMonitor |
| `rules.operator.serviceMonitor.labels` | Your kube-prometheus-stack release has another name than `kube-prometheus-stack` |
| `networkPolicy.allowExternal` | `false` to admit only your Prometheus; then set its namespace and pod labels |
| `configValidation.enabled` | Someone may change the ConfigMaps without going through CI: checks them on a schedule |
| `resources` | You serve many thresholds, or two Prometheus servers scrape: see [How much memory and CPU](#how-much-memory-and-cpu) |
| `startupProbe.failureThreshold` | Raise it when a large configuration takes over 10 minutes to load |
| `logProjectionReader.enabled` | You use [`vector`](../vector/README.en.md) to give tenants their own logs |

## How much memory and CPU

It depends on how many threshold series the exporter serves. Ask Prometheus:

```promql
max(count by(instance) (user_threshold))
```

Then look it up. Raise memory and CPU together: with too little CPU the scrape times out even when memory is sufficient.

| Series | `resources.limits.memory` | `resources.limits.cpu` |
|---|---|---|
| Up to 36,000 | default (256Mi) | default (200m) |
| 90,000 | 512Mi | 500m |
| 180,000 | 1Gi | 1 |
| 360,000 | 2Gi | 2 |

- Measured with two Prometheus servers scraping at the same time. The test data has 36 series per tenant, so 36,000 series is about 1,000 tenants.
- At 75% of the memory limit the process reclaims memory harder, so that it is not killed. The chart works this value out from the limit, so you normally leave `exporter.goMemLimit` alone; lowering it on its own makes scrapes slower.

**Memory that creeps up is not necessarily a leak.** Look at `go_memstats_heap_objects`: flat means the process is holding on to memory it has not returned to the system yet; only a steady rise is worth [reporting](https://github.com/vencil/Dynamic-Alerting-Integrations/issues).

**Slow startup**: the exporter answers only after it has loaded the whole configuration; `da_config_initial_load_duration_seconds` says how long that took. A single file with thousands of tenants is especially slow, so split it first; `da_config_max_tenants_per_file` gives the tenant count of the largest file.

## What it creates

- A Deployment (with a PodDisruptionBudget from two replicas up), a Service and a NetworkPolicy, all in the release namespace.
- `shardOwner.enabled` (on by default): an init container makes the pod's ReplicaSet an owner of the shards it mounts, so Kubernetes collects old ones. Permissions and manual cleanup: [conf.d shard design](../../docs/design/conf-d-configmap-shards.md) (Chinese).
- A configuration change is a rolling restart, because shard names carry a content hash.
- Shards are kept for as far back as `kubectl rollout undo` reaches. `helm rollback` can go further; re-apply that version's shards first.
