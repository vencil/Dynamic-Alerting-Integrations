# vector chart

> 中文：[README.md](README.md)

Reads platform components' logs on every node, labels them by kind and sends them to [`victorialogs`](../victorialogs/README.en.md). It can also keep a copy of each tenant's own audit records, with internal details removed, for the tenant to query.

- **Every value**: [VALUES.md](VALUES.md)
- **Install order, migration, troubleshooting**: [platform log runbook](../../docs/internal/platform-log-aggregation-runbook.md) (Chinese)
- **How tenants' logs are kept apart**: [tenant log isolation](../../docs/design/tenant-log-isolation.en.md)

## What it collects

| Source | Stored as `log_type` | Content |
|---|---|---|
| federation-gateway, JSON lines | `federation_audit` | The audit record of each federation request |
| federation-gateway, other lines | `gateway_operational` | Envoy's own operating log |
| tenant-api | `federation_evidence` | Token revocation events only; everything else is dropped |
| Sources you add (`additionalSources`) | e.g. `prometheus_query_log` | For [`chargeback-aggregator`](../chargeback-aggregator/README.en.md) |

It is not a general log collector: it takes these components only. `federation_evidence` never reaches a tenant's copy.

## Install

It reads node logs as root, so it needs a namespace of its own (Pod Security `privileged`):

```bash
kubectl apply -f k8s/00-namespaces/namespace-vector.yaml
helm install vector ./helm/vector -n vector \
  --set victorialogs.auth.existingSecret=victorialogs-vector
```

The password in the Secret `victorialogs-vector` must equal the log store's; the [runbook](../../docs/internal/platform-log-aggregation-runbook.md#1-deploy-順序) shows how to create it.

⚠️ **When tenant-api is not in `tenant-api`, or the gateway not in `monitoring`**, set `evidenceChannel.podNamespace` or `evidenceChannel.gatewayNamespace`. On a mismatch that kind of log stops. For the gateway no alert tells you, so query for its rows once after installing.

## Let tenants query their own logs

Off by default. It is switched on in three places:

1. This chart: `logProjection.enabled: true`, and `logProjection.generator.image.tag` (required; a tenant-api version that has the `log-projection` command).
2. The [`threshold-exporter`](../threshold-exporter/README.en.md) chart: `logProjectionReader.enabled: true`, with `namespace` set to this release's namespace.
3. The tenant's conf.d: `_log_projection: enable`.

After that, adding or removing a tenant only changes conf.d; nothing is redeployed. Tenants only get the fields in `tenantProjectionKeepFields`; adding one needs a security review first. Full steps and troubleshooting: [runbook](../../docs/internal/platform-log-aggregation-runbook.md).

## Send a copy to a SIEM

Rows in the log store can be changed. When you need a tamper-proof record, send a copy elsewhere with `additionalSinks`:

```yaml
additionalSinks:
  - name: splunk_compliance
    type: splunk_hec_logs
    inputs: [demux, federation_evidence]
    endpoint: https://splunk.example.com:8088
    default_token: ${SPLUNK_TOKEN}
extraEnv:
  - name: SPLUNK_TOKEN
    valueFrom: {secretKeyRef: {name: splunk-hec, key: token}}
```

- ⛔ List both `inputs`. Without `federation_evidence` the SIEM gets no revocation records, and nothing tells you.
- When the SIEM is slow or down, only events bound for it are dropped; the log store is unaffected. The chart refuses `block`, which would hold the log store up.
- A `${VARIABLE}` that is not provided keeps the pod from starting. Values may not contain `"` or a newline; write a literal `$` in these strings as `$$`.
- Pass only the keys you need with `extraEnv`. `extraEnvFrom` makes the whole Secret referable.

## Change with care

- **`streamFields`**: changing it once data exists stores old and new rows under different indexes and needs a re-index.
- **`source.extraLabelSelector`**: dropping tenant-api cuts the revocation evidence and raises `FederationRevocationEvidenceChannelDown`.
- **`metrics.enabled: false`**: alerts that read Vector's metrics, such as `VectorStoreSinkDroppingEvents`, stop firing; with `logProjection` on, the render fails instead.
