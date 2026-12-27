# federation-proxy chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/federation-proxy/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`replicaCount`](values.yaml#L16) | `2` |  |
| [`image.repository`](values.yaml#L26) | `prometheuscommunity/prom-label-proxy` | docker.io, NOT quay.io: prometheus-community released v0.14.0 on 2026-06-23 to Docker Hub but never pushed it to quay — quay's v0.13.0, `latest` and `v0` all still resolve to the 2026-04-21 build, which freezes x/net and the vendored prometheus lib at April versions (13 fixable HIGHs on v0.13.0 vs 1 on v0.14.0). |
| [`image.tag`](values.yaml#L27) | `v0.16.2` |  |
| [`image.digest`](values.yaml#L35) | `sha256:5709cd2e1add82a57bc613fe34f0f6864fdba84d7…` | Pinned by digest. |
| [`image.pullPolicy`](values.yaml#L36) | `IfNotPresent` |  |
| [`upstream`](values.yaml#L40) | （見 values.yaml） | Upstream backend — any Prometheus-HTTP-API-compatible endpoint (Prometheus, Thanos Query, VictoriaMetrics single-node / vmselect). |
| [`tenant`](values.yaml#L48) |  | Tenant isolation. |
| [`tenant.label`](values.yaml#L55) | `tenant` | MUST match the per-tenant label the platform's data layer actually carries — the Prometheus relabel `target_label: tenant`, the threshold-exporter, and every rule pack use `tenant` (NOT `tenant_id`). |
| [`tenant.headerName`](values.yaml#L56) | `X-Tenant-Id` |  |
| [`listenPort`](values.yaml#L60) | `8080` | Port prom-label-proxy listens on (plain HTTP — TLS terminates at the gateway; this proxy is cluster-internal behind a NetworkPolicy). |
| [`service`](values.yaml#L62) | （見 values.yaml） |  |
| [`networkPolicy`](values.yaml#L71) |  | NetworkPolicy — SECURITY-CRITICAL, not optional. |
| [`networkPolicy.enabled`](values.yaml#L72) | `true` |  |
| [`networkPolicy.gatewaySelector`](values.yaml#L75) | （見 values.yaml） | Pod-selector labels of the federation API gateway — the ONLY permitted ingress source for the proxy port. |
| [`networkPolicy.gatewayNamespace`](values.yaml#L78) | `""` | Namespace the gateway runs in. |
| [`networkPolicy.restrictEgress`](values.yaml#L84) | `true` | Egress: DNS plus TCP to the upstream's port in the upstream's namespace, nothing else. |
| [`networkPolicy.upstreamNamespace`](values.yaml#L88) | `""` | The upstream's namespace. |
| [`networkPolicy.upstreamPort`](values.yaml#L93) | `""` | The upstream POD port the egress rule allows. |
| [`autoscaling`](values.yaml#L99) | （見 values.yaml） | Horizontal autoscaling. |
| [`resources`](values.yaml#L107) | （見 values.yaml） | Resource requests/limits. |
| [`goMemLimit`](values.yaml#L120) | `230MiB` | GOMEMLIMIT — Go soft memory ceiling. |
| [`preStopSleepSeconds`](values.yaml#L131) | `5` | Graceful shutdown. |
| [`terminationGracePeriodSeconds`](values.yaml#L132) | `45` |  |
| [`podDisruptionBudget`](values.yaml#L138) | （見 values.yaml） | PodDisruptionBudget — keeps the federation read path up during VOLUNTARY disruptions (node drain, cluster upgrade). |
| [`podSecurityContext`](values.yaml#L143) | （見 values.yaml） | Pod security context (non-root, unprivileged). |
| [`podAnnotations`](values.yaml#L151) | `{}` | Extra pod annotations. |
