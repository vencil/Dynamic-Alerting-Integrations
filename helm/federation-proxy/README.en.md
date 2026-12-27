# federation-proxy chart

> 中文：[README.md](README.md)

Forces `tenant="<own id>"` into every PromQL query a tenant sends, so a tenant only sees its own metrics. It sits between [`federation-gateway`](../federation-gateway/README.en.md) and Prometheus, and is [prom-label-proxy](https://github.com/prometheus-community/prom-label-proxy) underneath.

- **You need it** when the backend is Prometheus, Thanos Query or single-node VictoriaMetrics and tenants pull their own metrics back.
- **You do not need it** with a VictoriaMetrics cluster: the gateway rewrites the path to the tenant's account.
- **Every value**: [VALUES.md](VALUES.md). **Why it is built this way**: [ADR-404](../../docs/adr/404-tenants-pull-their-own-metrics-back.en.md)

## Install

Needs Kubernetes 1.29 or newer. Install it in the gateway's namespace:

```sh
helm install federation-proxy ./helm/federation-proxy -n monitoring \
  --set upstream.url=http://prometheus.monitoring.svc:9090
```

## Security requirements

It trusts the tenant header the gateway sets (`tenant.headerName`), so only the gateway may reach it:

- **Keep `networkPolicy.enabled` on.** Without it any pod in the cluster can write that header and pose as any tenant.
- The cluster's CNI has to enforce NetworkPolicy.

## Values you are most likely to change

| Key | When |
|---|---|
| `upstream.url` | Point it at your Prometheus, Thanos or VictoriaMetrics |
| `tenant.label` | Your metrics carry the tenant under another label name |
| `networkPolicy.gatewayNamespace` | The gateway runs in another namespace |
| `networkPolicy.upstreamPort` | The backend Service's port differs from its pod's port |
| `networkPolicy.restrictEgress` | `false` when the backend is outside the cluster; add your own egress rule |
| `resources.limits.memory`, `goMemLimit` | Change them together; keep `goMemLimit` about 10% below the limit |

## Behaviour and limits

- A query that already names another `tenant` is rewritten to the caller's own, without an error. A query copied from a platform dashboard works as it is.
- The APIs that list labels, such as `/api/v1/labels`, are filtered too; this cannot be turned off.
- This layer writes no audit log; the gateway does.
- `/federate` gets the tenant condition; `remote_read` is not supported and the gateway refuses it.
