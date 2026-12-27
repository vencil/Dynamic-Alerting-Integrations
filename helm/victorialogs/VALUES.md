# victorialogs chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/victorialogs/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`replicaCount`](values.yaml#L16) | `1` |  |
| [`image.repository`](values.yaml#L20) | `victoriametrics/victoria-logs` |  |
| [`image.tag`](values.yaml#L21) | `v1.57.0` |  |
| [`image.digest`](values.yaml#L31) | `sha256:371f181146fcf9c3797f9f0a5dbbde2acf202def8…` | Pinned by digest: the rendered image is `repo:tag@sha256:...`, so kubelet pulls by digest (immutable; an upstream tag swap cannot substitute). |
| [`image.pullPolicy`](values.yaml#L32) | `IfNotPresent` |  |
| [`listenPort`](values.yaml#L37) | `9428` | HTTP listen port for ingestion + query. |
| [`retentionPeriod`](values.yaml#L43) | `30d` | Retention window. |
| [`search`](values.yaml#L51) |  | Query limits of the store (ADR-405 §儲存後端的查詢上限) |
| [`search.maxQueryTimeRange`](values.yaml#L55) | `7d` | Reject queries with no/too-wide time filter — the main blast-radius control in the log world. |
| [`search.maxQueryDuration`](values.yaml#L62) | `25s` | ⛔ Single-query execution-time cap. |
| [`search.maxConcurrentRequests`](values.yaml#L68) | `6` | Concurrent query cap — the real RAM/CPU backstop. |
| [`search.maxQueueDuration`](values.yaml#L72) | `10s` | How long an over-the-concurrency-limit query waits in queue before being rejected (vs failing instantly). |
| [`extraArgs`](values.yaml#L79) | `[]` | Extra command-line flags. |
| [`auth`](values.yaml#L126) |  | Consumer authorization: who may use which path |
| [`auth.mode`](values.yaml#L127) | `enforce` |  |
| [`auth.checkSecretsOnUpgrade`](values.yaml#L138) | `true` | On `helm upgrade` (this release's Deployment exists), look up every Secret auth.consumers names and refuse when one is missing or has no non-empty `password`: the strategy is Recreate, so the running pod would be deleted and the new one would never start. |
| [`auth.backendPort`](values.yaml#L140) | `9429` | VictoriaLogs' own listener, on loopback only. |
| [`auth.internalPort`](values.yaml#L144) | `8426` | vmauth's own /health and /metrics (its per-user request counters). |
| [`auth.maxConcurrentRequests`](values.yaml#L147) | `1000` | Concurrent requests vmauth forwards, globally and per user (the same value: in observe, every request without credentials is one user). |
| [`auth.image`](values.yaml#L148) | （見 values.yaml） |  |
| [`auth.resources`](values.yaml#L154) | （見 values.yaml） |  |
| [`auth.existingSecrets`](values.yaml#L187) | `{}` | Which Secret holds each consumer's password: \<consumer name>: \<Secret>. |
| [`auth.consumers`](values.yaml#L188) | （見 values.yaml） |  |
| [`persistence`](values.yaml#L229) |  | Persistent storage. |
| [`persistence.enabled`](values.yaml#L230) | `true` |  |
| [`persistence.size`](values.yaml#L231) | `30Gi` |  |
| [`persistence.storageClass`](values.yaml#L234) | `""` | storageClass: "" leaves the cluster default storage class to provision; set explicitly to pin a class. |
| [`persistence.accessModes`](values.yaml#L235) | （見 values.yaml） |  |
| [`extraEnv`](values.yaml#L241) | `[]` | Extra environment variables for the VictoriaLogs container. |
| [`extraEnvFrom`](values.yaml#L242) | `[]` |  |
| [`podSecurityContext`](values.yaml#L246) | （見 values.yaml） | Pod-level security: non-root, drop all capabilities. |
| [`containerSecurityContext`](values.yaml#L253) | （見 values.yaml） |  |
| [`resources`](values.yaml#L259) | （見 values.yaml） |  |
| [`service.type`](values.yaml#L268) | `ClusterIP` |  |
| [`service.port`](values.yaml#L271) | `9428` | Same port for ingestion + Grafana queries. |
| [`prometheusScrapeAnnotations`](values.yaml#L275) | （見 values.yaml） | Optional Prometheus scrape annotations on the Service. |
| [`networkPolicy`](values.yaml#L286) |  | NetworkPolicy on the store's port. |
| [`networkPolicy.enabled`](values.yaml#L287) | `true` |  |
| [`networkPolicy.scrapers`](values.yaml#L292) | （見 values.yaml） | Who scrapes /metrics on the same port. |
| [`nodeSelector`](values.yaml#L299) | `{}` | Pod placement. |
| [`tolerations`](values.yaml#L300) | `[]` |  |
| [`affinity`](values.yaml#L301) | `{}` |  |
| [`podAnnotations`](values.yaml#L303) | `{}` |  |
