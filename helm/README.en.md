# Helm charts

> 中文：[README.md](README.md)

Install `threshold-exporter` first; add `tenant-api` when tenants should change alerts from a UI. Every other chart is optional.

| I want to… | Install | It also needs |
|---|---|---|
| Serve each tenant's thresholds | [`threshold-exporter`](threshold-exporter/README.en.md) | a conf.d directory |
| Load the alert rules into your Prometheus | [`rule-packs`](rule-packs/README.en.md) | your own Prometheus |
| Let tenants change settings by UI or API | [`tenant-api`](tenant-api/README.en.md) | an OAuth app for login, a Git repo holding conf.d |
| Offer the offline tools only, no login | [`da-portal`](da-portal/README.en.md) | — |
| Let tenants pull their own metrics back | [`federation-gateway`](federation-gateway/README.en.md) + [`federation-proxy`](federation-proxy/README.en.md) | `tenant-api` |
| Detect a token revocation that was silently undone | [`federation-reconciler`](federation-reconciler/README.en.md) | the gateway, `victorialogs`, `vector` |
| Store platform logs in one place | [`victorialogs`](victorialogs/README.en.md) + [`vector`](vector/README.en.md) | — |
| Measure how much data each tenant queries | [`chargeback-aggregator`](chargeback-aggregator/README.en.md) | `victorialogs`, `vector`, the Prometheus query log |

[`mariadb-instance`](mariadb-instance/README.md) is a demo database for local use; do not install it in production.

## Common to every chart

- **Values**: `VALUES.md` in each chart directory lists every value and its default, generated from `values.yaml`.
- **Where to get it**: `threshold-exporter`, `rule-packs`, `tenant-api` and `da-portal` are released to `oci://ghcr.io/vencil/charts`; each one's install instructions say what can be pulled. The others install from this repository.
- **Namespaces**: the documented install puts `tenant-api` in `tenant-api`, `vector` in `vector` and the rest in `monitoring`. Elsewhere, the charts' NetworkPolicies have to follow.
- **Pod Security**: every chart's pods meet `restricted`, except `vector`, which reads node logs as root.
- **Pinned images**: third-party images are pinned by digest. Changing `image.tag` alone does not upgrade; change `image.digest` too.
