# federation-gateway chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/federation-gateway/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`fullnameOverride`](values.yaml#L22) | `""` | Name of the Deployment, Service and every other object. |
| [`mode`](values.yaml#L42) | `prom-label-proxy` | prom-label-proxy \| vm-cluster \| victorialogs prom-label-proxy — inject the verified tenant id as a trusted header and forward to the federation-proxy service (IV-2a). |
| [`emergencyGlobalBlock`](values.yaml#L53) | `false` | Emergency global kill switch. |
| [`replicaCount`](values.yaml#L55) | `2` |  |
| [`image.repository`](values.yaml#L59) | `envoyproxy/envoy` |  |
| [`image.tag`](values.yaml#L61) | `distroless-v1.40.2` | distroless: nonroot, no shell, core binary only — the production tag. |
| [`image.digest`](values.yaml#L70) | `sha256:09ca6f2140a61ad8df11779a4a30d52b48433d444…` | Pinned by digest: immutable content ref; tag kept for readability. |
| [`image.pullPolicy`](values.yaml#L71) | `IfNotPresent` |  |
| [`jwt`](values.yaml#L79) |  | JWT verification (ADR-404 §Token) |
| [`jwt.issuer`](values.yaml#L80) | `tenant-api` |  |
| [`jwt.audience`](values.yaml#L81) | `tenant-federation` |  |
| [`jwt.clockSkewSeconds`](values.yaml#L85) | `60` | Clock-skew leeway — tenant-api may sign a few seconds ahead of the gateway's clock; without leeway a just-issued token's iat lands in the verifier's future and 401s. |
| [`jwt.cacheSize`](values.yaml#L88) | `1000` | Verified-JWT cache size — repeat presentations of the same token skip the RSA signature check (the expensive step). |
| [`jwt.jwks`](values.yaml#L92) | `""` | JWKS JSON (RSA public key, kty=RSA / alg=RS256). |
| [`upstream`](values.yaml#L95) |  | Upstream |
| [`upstream.host`](values.yaml#L104) | `federation-proxy.monitoring.svc` | Where the gateway forwards verified requests; what to name depends on `mode`. |
| [`upstream.port`](values.yaml#L105) | `8080` |  |
| [`victorialogs`](values.yaml#L114) |  | victorialogs mode (ADR-405 — tenant log query) |
| [`victorialogs.auth`](values.yaml#L130) | （見 values.yaml） | Credentials toward the store's vmauth (helm/victorialogs `auth`). |
| [`victorialogs.allowedEndpoints`](values.yaml#L146) | （見 values.yaml） | Endpoint allowlist — DEFAULT-DENY. |
| [`victorialogs.maxQueryLimit`](values.yaml#L179) | `1000` | Upper bound on `limit` for the three endpoints whose result size VictoriaLogs leaves unbounded without one (ADR-405 §查詢端點白名單); VictoriaLogs reads a missing / empty / 0 limit as "no limit". |
| [`revokedSet`](values.yaml#L186) |  | Revoked set (ADR-404 §Token) |
| [`revokedSet.configMapName`](values.yaml#L187) | `tenant-federation-store` |  |
| [`revokedSet.key`](values.yaml#L188) | `revoked.txt` |  |
| [`revokedSet.sentinelKey`](values.yaml#L196) | `.chart-managed` | The store ConfigMap's chart-owned mount sentinel. |
| [`revokedSet.reloadIntervalSeconds`](values.yaml#L200) | `30` | How often each Envoy worker re-reads the (tmpfs) revoked file. |
| [`revokedSet.onMissing`](values.yaml#L230) | `keep` | What each Envoy worker does when the revoked file is ABSENT — a deleted ConfigMap key, an unmounted volume, a ConfigMap that does not resolve. |
| [`revokedSet.tokenIdPattern`](values.yaml#L259) | `^ftk_[0-9a-f]+$` | revoked.txt line contract |
| [`preflight`](values.yaml#L297) |  | Store-mount preflight |
| [`preflight.mode`](values.yaml#L318) | `warn` | off     — do not render the init-container at all. |
| [`preflight.image.repository`](values.yaml#L324) | `busybox` | A shell and `ls` are the whole requirement. |
| [`preflight.image.tag`](values.yaml#L325) | `1.38` |  |
| [`preflight.image.digest`](values.yaml#L329) | `sha256:850f8d5ddea5167d5818f023fbbf809d9dcffc9d3…` | Pinned by digest, same supply-chain convention as the Envoy and alpine/git images. |
| [`preflight.image.pullPolicy`](values.yaml#L330) | `IfNotPresent` |  |
| [`preflight.resources`](values.yaml#L331) | （見 values.yaml） |  |
| [`rateLimit`](values.yaml#L344) |  | Rate limits |
| [`rateLimit.perIp`](values.yaml#L347) |  | Coarse per-source-IP anti-flood, evaluated before JWT crypto so a garbage-JWT flood is dropped without spending an RSA verify. |
| [`rateLimit.perIp.maxTokens`](values.yaml#L348) | `200` | burst |
| [`rateLimit.perIp.tokensPerFill`](values.yaml#L349) | `100` | 100 r/s sustained |
| [`rateLimit.perIp.fillInterval`](values.yaml#L350) | `1s` |  |
| [`rateLimit.perIp.maxDynamicDescriptors`](values.yaml#L351) | `10000` |  |
| [`rateLimit.perToken`](values.yaml#L354) |  | Per-token: the per-leaked-token abuse ceiling. |
| [`rateLimit.perToken.maxTokens`](values.yaml#L355) | `10` | burst — opening a ~10-panel dashboard |
| [`rateLimit.perToken.tokensPerFill`](values.yaml#L356) | `15` | 15 r/m sustained |
| [`rateLimit.perToken.fillInterval`](values.yaml#L357) | `60s` |  |
| [`rateLimit.perToken.maxDynamicDescriptors`](values.yaml#L365) | `65536` | A MEMORY budget, not a capacity claim. |
| [`rateLimit.perTenant`](values.yaml#L369) |  | Per-tenant: caps a tenant that round-robins its \<=16 live tokens to multiply its quota (Sybil). |
| [`rateLimit.perTenant.maxTokens`](values.yaml#L370) | `20` |  |
| [`rateLimit.perTenant.tokensPerFill`](values.yaml#L371) | `60` | 60 r/m sustained |
| [`rateLimit.perTenant.fillInterval`](values.yaml#L372) | `60s` |  |
| [`inflightLimit`](values.yaml#L396) | （見 values.yaml） | Per-token in-flight limit (ADR-404 §Gateway) |
| [`listenPort`](values.yaml#L400) | `8080` |  |
| [`concurrency`](values.yaml#L407) | `2` | Envoy worker-thread count. |
| [`service`](values.yaml#L409) | （見 values.yaml） |  |
| [`network`](values.yaml#L421) | （見 values.yaml） | X-Forwarded-For handling. |
| [`networkPolicy`](values.yaml#L428) |  | NetworkPolicy — restricts who may reach the gateway. |
| [`networkPolicy.enabled`](values.yaml#L429) | `true` |  |
| [`networkPolicy.allowedNamespaces`](values.yaml#L430) | `[]` |  |
| [`networkPolicy.scrapeNamespaceLabel`](values.yaml#L438) | （見 values.yaml） | Namespace label selector for the Prometheus that scrapes the audit-metrics port (auditLog.metrics.port, rendered only with auditLog.enabled). |
| [`networkPolicy.restrictEgress`](values.yaml#L445) | `true` | Egress: DNS plus TCP upstream.port to the upstream's namespace, nothing else. |
| [`networkPolicy.upstreamNamespace`](values.yaml#L449) | `""` | The namespace the upstream runs in. |
| [`networkPolicy.upstreamPort`](values.yaml#L453) | `""` | The upstream POD port the egress rule allows. |
| [`serviceMonitor`](values.yaml#L460) |  | ServiceMonitor for a Prometheus Operator install (kube-prometheus-stack). |
| [`serviceMonitor.enabled`](values.yaml#L461) | `false` |  |
| [`serviceMonitor.interval`](values.yaml#L462) | `15s` |  |
| [`serviceMonitor.labels`](values.yaml#L467) | （見 values.yaml） | Labels Prometheus's serviceMonitorSelector matches. |
| [`autoscaling`](values.yaml#L472) | （見 values.yaml） | Horizontal autoscaling — JWT verify (RSA) + PromQL pass-through is CPU-bound; scale on CPU. |
| [`resources`](values.yaml#L478) | （見 values.yaml） |  |
| [`preStopSleepSeconds`](values.yaml#L488) | `5` | Graceful shutdown — a federation query may run up to 30s; on rollout / scale-down the gateway must drain in-flight requests, not 502 them. |
| [`terminationGracePeriodSeconds`](values.yaml#L489) | `45` |  |
| [`podDisruptionBudget`](values.yaml#L493) | （見 values.yaml） | PodDisruptionBudget — keeps the federation entrypoint up through node drains / cluster upgrades. |
| [`podSecurityContext`](values.yaml#L499) |  | Pod security context (non-root, unprivileged). |
| [`podSecurityContext.runAsNonRoot`](values.yaml#L500) | `true` |  |
| [`podSecurityContext.runAsUser`](values.yaml#L501) | `101` |  |
| [`podSecurityContext.runAsGroup`](values.yaml#L502) | `101` |  |
| [`podSecurityContext.fsGroup`](values.yaml#L507) | `101` | fsGroup so the audit-log emptyDir is group-writable by every container: Envoy (uid 101) writes it, the audit-metrics / logrotate sidecars read and rotate it. |
| [`podSecurityContext.seccompProfile`](values.yaml#L508) | （見 values.yaml） |  |
| [`podAnnotations`](values.yaml#L511) | `{}` |  |
| [`auditLog`](values.yaml#L525) |  | Audit log + anomaly metric (ADR-404 §稽核日誌與指標) |
| [`auditLog.enabled`](values.yaml#L534) | `true` | Master switch for the in-pod metrics pipeline — the audit-metrics + logrotate sidecars, the emptyDir mirror they share, and the tenant\_federation\_requests\_total scrape. |
| [`auditLog.path`](values.yaml#L536) | `/var/log/federation/audit.log` | Sink-2 file path. |
| [`auditLog.maxRequestBytes`](values.yaml#L541) | `1048576` | Request-body buffer cap (envoy.filters.http.buffer). |
| [`auditLog.volumeSizeLimit`](values.yaml#L548) | `1Gi` | emptyDir size cap. |
| [`auditLog.image`](values.yaml#L564) | （見 values.yaml） | The logrotate sidecar's image, built from audit-sidecar/Dockerfile. |
| [`auditLog.metrics`](values.yaml#L573) |  | audit-metrics — tails sink 2 and exposes tenant\_federation\_requests\_total, tenant\_log\_query\_requests\_total and tenant\_log\_query\_duration\_ms on this port; the Service carries the prometheus.io/scrape annotations for it. |
| [`auditLog.metrics.image.repository`](values.yaml#L579) | `timberio/vector` | ⛔ SAME repository/tag/digest as helm/vector's image — one Vector version on the platform, one Renovate bump, one nightly-scan row (tests/shared/test\_federation\_audit\_metrics.py binds the two). |
| [`auditLog.metrics.image.tag`](values.yaml#L580) | `0.64.0-distroless-libc` |  |
| [`auditLog.metrics.image.digest`](values.yaml#L581) | `sha256:f75f686abdee401e65ea3c09f8d7cb404ee26b067…` |  |
| [`auditLog.metrics.image.pullPolicy`](values.yaml#L582) | `IfNotPresent` |  |
| [`auditLog.metrics.port`](values.yaml#L583) | `3903` |  |
| [`auditLog.metrics.resources.requests`](values.yaml#L585) | （見 values.yaml） |  |
| [`auditLog.metrics.resources.limits.cpu`](values.yaml#L589) | `100m` |  |
| [`auditLog.metrics.resources.limits.memory`](values.yaml#L591) | `128Mi` | Measured ~42 MiB RSS on the audit pipeline (mtail was ~17 MiB). |
| [`auditLog.metrics.dataSizeLimit`](values.yaml#L594) | `16Mi` | Vector's file-checkpoint dir (emptyDir). |
| [`auditLog.logrotate`](values.yaml#L596) |  | logrotate — caps the emptyDir mirror. |
| [`auditLog.logrotate.sizeMB`](values.yaml#L598) | `50` | Rotate once the live file exceeds this size (MiB). |
| [`auditLog.logrotate.keep`](values.yaml#L600) | `2` | Rotated files kept. |
| [`auditLog.logrotate.intervalSeconds`](values.yaml#L605) | `10` | How often the loop re-checks the file size. |
| [`auditLog.logrotate.resources`](values.yaml#L606) | （見 values.yaml） |  |
