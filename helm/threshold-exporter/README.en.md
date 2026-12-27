# threshold-exporter chart

> 中文：[README.md](README.md)

Deploys threshold-exporter, which turns each tenant's thresholds in conf.d into Prometheus metrics.

- **Install command and version**: [component README, "部署"](../../components/threshold-exporter/README.md#部署) (Chinese; the commands stand on their own)
- **Every value**: [VALUES.md](VALUES.md)
- **Upgrading from an older chart** (`thresholdConfig.tenants`, `defaults`, `existingConfigMap`): [moving to shards](../../docs/integration/gitops-deployment.en.md#moving-from-an-older-chart-to-shards)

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
| `startupProbe.failureThreshold` | Raise it when a large configuration takes over 10 minutes to load |
| `logProjectionReader.enabled` | You use [`vector`](../vector/README.en.md) to give tenants their own logs |

## What it creates

- A Deployment (with a PodDisruptionBudget from two replicas up), a Service and a NetworkPolicy, all in the release namespace.
- `shardOwner.enabled` (on by default): an init container makes the pod's ReplicaSet an owner of the shards it mounts, so Kubernetes collects old ones. Permissions and manual cleanup: [conf.d shard design](../../docs/design/conf-d-configmap-shards.md) (Chinese).
- A configuration change is a rolling restart, because shard names carry a content hash.
- Shards are kept for as far back as `kubectl rollout undo` reaches. `helm rollback` can go further; re-apply that version's shards first.
