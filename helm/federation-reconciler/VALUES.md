# federation-reconciler chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/federation-reconciler/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`image`](values.yaml#L29) |  | The da-tools image bakes the reconciler script ( scripts/tools/ops/\_federation\_revocation\_reconciler.py) via build.sh. |
| [`image.repository`](values.yaml#L30) | `ghcr.io/vencil/da-tools` |  |
| [`image.tag`](values.yaml#L31) | `v2.9.0` |  |
| [`image.digest`](values.yaml#L34) | `""` | Optional digest pin (supply-chain). |
| [`image.pullPolicy`](values.yaml#L35) | `IfNotPresent` |  |
| [`store`](values.yaml#L55) |  | The tenant-federation-store ConfigMap (ADR-404) whose revoked.txt key is the live revoked set. |
| [`store.configMapName`](values.yaml#L56) | `tenant-federation-store` |  |
| [`store.revokedKey`](values.yaml#L57) | `revoked.txt` |  |
| [`store.sentinelKey`](values.yaml#L67) | `.chart-managed` | The store ConfigMap's chart-owned mount sentinel. |
| [`preflight`](values.yaml#L83) |  | Store-mount preflight |
| [`preflight.mode`](values.yaml#L85) | `warn` | off \| warn \| enforce — see the gateway chart. |
| [`preflight.image`](values.yaml#L86) | （見 values.yaml） |  |
| [`preflight.resources`](values.yaml#L92) | （見 values.yaml） |  |
| [`victorialogs`](values.yaml#L100) |  | VictoriaLogs endpoint the reconciler queries (matches helm/victorialogs). |
| [`victorialogs.url`](values.yaml#L101) | `http://victorialogs.monitoring.svc.cluster.local…` |  |
| [`victorialogs.auth`](values.yaml#L113) | （見 values.yaml） | Credentials toward the store's vmauth (helm/victorialogs `auth`). |
| [`reconcile.intervalSeconds`](values.yaml#L120) | `300` | Must be above 0 (fractions allowed): 0 or a negative value makes the reconciler exit 2 at startup. |
| [`reconcile.lookbackSeconds`](values.yaml#L121) | `86400` | revocation-event window \[now-24h, now-settle\] |
| [`reconcile.settleSeconds`](values.yaml#L122) | `60` | skip logs younger than this (ingestion lag) |
| [`reconcile.projectionGraceSeconds`](values.yaml#L135) | `180` | ⛔ A SECOND, independent age guard, applied to the revocation-event query ONLY (effective near edge = max(settleSeconds, this)). |
| [`reconcile.skewMarginSeconds`](values.yaml#L136) | `120` | ~2 min clock-skew tolerance at the TTL boundary |
| [`reconcile.failopenLookbackSeconds`](values.yaml#L137) | `600` | RECENT window for the gateway fail-open gauge |
| [`reconcile.heartbeatLookbackSeconds`](values.yaml#L144) | `1800` | Evidence-channel canary window (ADR-406 §證據通道). |
| [`metricsPort`](values.yaml#L146) | `9099` |  |
| [`service`](values.yaml#L149) | （見 values.yaml） | Ship the platform's default scrape-annotation contract (federation-gateway parity). |
| [`serviceMonitor`](values.yaml#L159) |  | ServiceMonitor for a Prometheus Operator install (kube-prometheus-stack). |
| [`serviceMonitor.enabled`](values.yaml#L160) | `false` |  |
| [`serviceMonitor.interval`](values.yaml#L161) | `15s` |  |
| [`serviceMonitor.labels`](values.yaml#L166) | （見 values.yaml） | Labels Prometheus's serviceMonitorSelector matches. |
| [`resources`](values.yaml#L169) | （見 values.yaml） |  |
| [`networkPolicy`](values.yaml#L179) |  | NetworkPolicy: default-deny + only the egress the reconciler needs (DNS + VictoriaLogs) and ingress from the monitoring namespace (Prometheus scrape). |
| [`networkPolicy.enabled`](values.yaml#L180) | `true` |  |
| [`networkPolicy.scrapeNamespaceLabel`](values.yaml#L186) | （見 values.yaml） | Namespace label selector for the Prometheus that scrapes /metrics — where PROMETHEUS runs (any pod there, so a kube-prometheus-stack Prometheus in that namespace is admitted), not this chart. |
| [`networkPolicy.victorialogsNamespaceLabel`](values.yaml#L193) | （見 values.yaml） | Namespace label selector for the VictoriaLogs the reconciler queries (victorialogs.url, TCP 9428) — the egress side, separate from the scrape ingress above on purpose: `scrapeNamespaceLabel: null` (any scraper namespace) must not widen this egress to every namespace. |
| [`nodeSelector`](values.yaml#L196) | `{}` |  |
| [`tolerations`](values.yaml#L197) | `[]` |  |
| [`affinity`](values.yaml#L198) | `{}` |  |
