# federation-gateway chart

> 中文：[README.md](README.md)

The only entry point for tenants that pull metrics or logs from outside the platform. It verifies the token, checks whether it was revoked, applies rate limits, writes an audit record, then forwards to the backend. It is [Envoy](https://www.envoyproxy.io/) underneath.

- **Every value**: [VALUES.md](VALUES.md)
- **How tenants use it**: [read back their own metrics and logs](../../docs/integration/tenant-federation.en.md)
- **When it alerts**: [revocation runbook](../../docs/internal/federation-revocation-reconciler-runbook.md), [rotating the signing key](../../docs/internal/federation-key-rotation-runbook.md) (both Chinese)
- **Design**: [federation architecture](../../docs/design/tenant-metrics-federation.en.md), [ADR-404](../../docs/adr/404-tenants-pull-their-own-metrics-back.en.md)

## Choose a mode

| `mode` | Backend | Also needed |
|---|---|---|
| `prom-label-proxy` (default) | Prometheus, Thanos, single-node VictoriaMetrics | [`federation-proxy`](../federation-proxy/README.en.md) |
| `vm-cluster` | A VictoriaMetrics cluster. Tenant ids must be numbers from 1 to 4294967295 | — |
| `victorialogs` | The platform's [`victorialogs`](../victorialogs/README.en.md), for tenants querying their logs | `jwt.audience: tenant-federation-logs` |

A gateway serves one mode. To offer both metrics and logs, install two; see [Offer both metrics and logs](#offer-both-metrics-and-logs).

## Install

Needs Kubernetes 1.29 or newer, with federation enabled in tenant-api and a key generated ([steps](../../docs/internal/federation-key-rotation-runbook.md), Chinese).

```sh
helm install federation-gateway ./helm/federation-gateway -n monitoring \
  --set-file jwt.jwks=federation-jwks.json \
  --set upstream.host=federation-proxy.monitoring.svc \
  --set auditLog.enabled=false
```

`auditLog.enabled=false` only turns the request metrics off; audit records still go to stdout. To turn metrics on, build the logrotate image from [`audit-sidecar/Dockerfile`](audit-sidecar/Dockerfile) (none is published), then set `auditLog.image.repository` and `auditLog.image.tag`.

### Offer both metrics and logs

Install the metrics gateway as above, then a second one for logs in the **same namespace**:

```sh
helm install federation-gateway-logs ./helm/federation-gateway -n monitoring \
  --set fullnameOverride=federation-gateway-logs \
  --set mode=victorialogs \
  --set jwt.audience=tenant-federation-logs \
  --set-file jwt.jwks=federation-jwks.json \
  --set upstream.host=victorialogs.monitoring.svc \
  --set upstream.port=9428 \
  --set victorialogs.auth.existingSecret=victorialogs-federation-gateway \
  --set auditLog.enabled=false
```

- **The name must start with `federation-gateway-`**, or the install fails. The platform recognises a gateway's audit records by it.
- **Both share one revocation list**, so one revocation covers both. ⛔ Do not put either in another namespace: it gets no list there, and revoked tokens keep working.
- **The two kinds of token are not interchangeable.** Each is issued for metrics or for logs (`capability`), and the other gateway answers 403.
- **Each has its own address**: the Services are `federation-gateway` and `federation-gateway-logs`.
- When you rotate the signing key, update `jwt.jwks` on both.
- With the [tenant log projection](../vector/README.en.md) on, set `tenantProjectionRatePerTenant` in `helm/vector` to `1280` (the two gateways together; the default 640 covers one). Without it, a busy tenant's own copy of the audit records misses some rows; the platform's copy is unaffected.

Request metrics and alerts tell the two apart by the `job` label, which is the Service name.

## Check before going live

- ⛔ **The revocation list must be in the same namespace.** When tenant-api is elsewhere, set its `federation.store.namespace` to this chart's namespace; [`federation-reconciler`](../federation-reconciler/README.en.md) belongs here too. Get it wrong and the gateway still starts, but **revoked tokens keep working**. Set `preflight.mode: enforce` to make it refuse to start instead.
- **`network.xffTrustedHops`**: the number of load balancers in front. If it is wrong, everyone shares one IP's allowance and a single tenant can cause 429s for all.
- **`networkPolicy.upstreamPort`**: set it when the backend Service's port differs from its pod's port.

## Revocation

A revocation takes effect in about 1 to 2 minutes. When the revocation list file is missing (`revokedSet.onMissing`):

| Value | A worker that has loaded a list | A freshly started worker that has not |
|---|---|---|
| `keep` (default) | Keeps the old list | Accepts every unexpired token |
| `deny` | Keeps the old list | Answers 503 to everything |
| `allow` | Clears the list | Accepts every unexpired token |

All three raise an alert.

## Supported read APIs

In `vm-cluster` and `victorialogs` mode every path not listed gets a 403.

| Mode | Allowed | Explicitly refused (403) |
|---|---|---|
| `prom-label-proxy` | `/api/v1/query`, `query_range`, `series`, `labels`, `label/<name>/values`, and `/federate` | `/api/v1/read` (remote_read) |
| `vm-cluster` | `/api/v1/…` (VictoriaMetrics itself does not support remote_read) | `/api/v1/rules`, `alerts`, `notifiers`, and `/federate` |
| `victorialogs` | The LogsQL query endpoints in `victorialogs.allowedEndpoints` | `/select/logsql/tail`, `/insert/*`, `/select/tenant_ids` |

`victorialogs` mode also caps the row count at `victorialogs.maxQueryLimit` (1000 by default): `/select/logsql/query` must carry a `limit` or gets a 400; `field_values` and `stream_field_values` have it filled in when missing.

## Rate limits are soft

All three limits are counted **by each gateway replica on its own**, so N replicas allow about N times the configured value. The hard cap belongs in the backend (for example Prometheus's `--query.max-samples`).

| Limit | Value | When its table is full |
|---|---|---|
| Per tenant | `rateLimit.perTenant` | Never fills |
| Per token | `rateLimit.perToken` | The least recently used token starts over with a full allowance; the tenant limit still holds. Table size: `maxDynamicDescriptors` (65536) |
| Per IP | `rateLimit.perIp` | Same (10000). It runs before the token is verified: do not raise it, or forged requests will eat memory |

`inflightLimit.maxPerToken` (4 by default) also limits how many queries one token may have running at once; more get a 429. The workers split it between them, so the real limit differs from the setting when `concurrency` does not divide it. A client that disconnects holds its slot for up to 35 seconds more.

## Block everything in an emergency

Set `emergencyGlobalBlock: true` and run `helm upgrade`: every request an earlier check did not refuse gets a 503, the backend receives nothing, and the pods do not crash-loop. It takes about 3 minutes. If you cannot wait, scale the Deployment to 0; that cuts running requests, and you have to scale it back afterwards.

⚠️ The switch blocks only its own release. With a metrics and a logs gateway installed, set it on both (or scale both to 0), and send a request to each to confirm the 503.

## Audit and metrics

- Every request writes one JSON line to stdout: tenant, token id, query, status, duration. The token itself is never logged. To keep the records, ship them to the log store with [`vector`](../vector/README.en.md).
- With `auditLog.enabled`, `:3903/metrics` serves `tenant_federation_requests_total{tenant,status}` and others. With the Prometheus Operator set `serviceMonitor.enabled: true`.
