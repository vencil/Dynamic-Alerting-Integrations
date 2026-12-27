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
| [`revokedSet.onMissing`](values.yaml#L226) | `keep` | What each Envoy worker does when the revoked file is ABSENT — a deleted ConfigMap key, an unmounted volume, a ConfigMap that does not resolve. |
| [`revokedSet.tokenIdPattern`](values.yaml#L255) | `^ftk_[0-9a-f]+$` | revoked.txt line contract |
| [`preflight`](values.yaml#L293) |  | Store-mount preflight |
| [`preflight.mode`](values.yaml#L314) | `warn` | off     — do not render the init-container at all. |
| [`preflight.image.repository`](values.yaml#L320) | `busybox` | A shell and `ls` are the whole requirement. |
| [`preflight.image.tag`](values.yaml#L321) | `1.38` |  |
| [`preflight.image.digest`](values.yaml#L325) | `sha256:850f8d5ddea5167d5818f023fbbf809d9dcffc9d3…` | Pinned by digest, same supply-chain convention as the Envoy and alpine/git images. |
| [`preflight.image.pullPolicy`](values.yaml#L326) | `IfNotPresent` |  |
| [`preflight.resources`](values.yaml#L327) | （見 values.yaml） |  |
| [`rateLimit`](values.yaml#L340) |  | Rate limits |
| [`rateLimit.perIp`](values.yaml#L343) |  | Coarse per-source-IP anti-flood, evaluated before JWT crypto so a garbage-JWT flood is dropped without spending an RSA verify. |
| [`rateLimit.perIp.maxTokens`](values.yaml#L344) | `200` | burst |
| [`rateLimit.perIp.tokensPerFill`](values.yaml#L345) | `100` | 100 r/s sustained |
| [`rateLimit.perIp.fillInterval`](values.yaml#L346) | `1s` |  |
| [`rateLimit.perIp.maxDynamicDescriptors`](values.yaml#L347) | `10000` |  |
| [`rateLimit.perToken`](values.yaml#L350) |  | Per-token: the per-leaked-token abuse ceiling. |
| [`rateLimit.perToken.maxTokens`](values.yaml#L351) | `10` | burst — opening a ~10-panel dashboard |
| [`rateLimit.perToken.tokensPerFill`](values.yaml#L352) | `15` | 15 r/m sustained |
| [`rateLimit.perToken.fillInterval`](values.yaml#L353) | `60s` |  |
| [`rateLimit.perToken.maxDynamicDescriptors`](values.yaml#L361) | `65536` | A MEMORY budget, not a capacity claim. |
| [`rateLimit.perTenant`](values.yaml#L365) |  | Per-tenant: caps a tenant that round-robins its \<=16 live tokens to multiply its quota (Sybil). |
| [`rateLimit.perTenant.maxTokens`](values.yaml#L366) | `20` |  |
| [`rateLimit.perTenant.tokensPerFill`](values.yaml#L367) | `60` | 60 r/m sustained |
| [`rateLimit.perTenant.fillInterval`](values.yaml#L368) | `60s` |  |
| [`inflightLimit`](values.yaml#L392) | （見 values.yaml） | Per-token in-flight limit (ADR-404 §Gateway) |
| [`listenPort`](values.yaml#L396) | `8080` |  |
| [`concurrency`](values.yaml#L403) | `2` | Envoy worker-thread count. |
| [`service`](values.yaml#L405) | （見 values.yaml） |  |
| [`network`](values.yaml#L417) | （見 values.yaml） | X-Forwarded-For handling. |
| [`networkPolicy`](values.yaml#L424) |  | NetworkPolicy — restricts who may reach the gateway. |
| [`networkPolicy.enabled`](values.yaml#L425) | `true` |  |
| [`networkPolicy.allowedNamespaces`](values.yaml#L426) | `[]` |  |
| [`networkPolicy.scrapeNamespaceLabel`](values.yaml#L434) | （見 values.yaml） | Namespace label selector for the Prometheus that scrapes the audit-metrics port (auditLog.metrics.port, rendered only with auditLog.enabled). |
| [`networkPolicy.restrictEgress`](values.yaml#L441) | `true` | Egress: DNS plus TCP upstream.port to the upstream's namespace, nothing else. |
| [`networkPolicy.upstreamNamespace`](values.yaml#L445) | `""` | The namespace the upstream runs in. |
| [`networkPolicy.upstreamPort`](values.yaml#L449) | `""` | The upstream POD port the egress rule allows. |
| [`serviceMonitor`](values.yaml#L456) |  | ServiceMonitor for a Prometheus Operator install (kube-prometheus-stack). |
| [`serviceMonitor.enabled`](values.yaml#L457) | `false` |  |
| [`serviceMonitor.interval`](values.yaml#L458) | `15s` |  |
| [`serviceMonitor.labels`](values.yaml#L463) | （見 values.yaml） | Labels Prometheus's serviceMonitorSelector matches. |
| [`autoscaling`](values.yaml#L468) | （見 values.yaml） | Horizontal autoscaling — JWT verify (RSA) + PromQL pass-through is CPU-bound; scale on CPU. |
| [`resources`](values.yaml#L474) | （見 values.yaml） |  |
| [`preStopSleepSeconds`](values.yaml#L484) | `5` | Graceful shutdown — a federation query may run up to 30s; on rollout / scale-down the gateway must drain in-flight requests, not 502 them. |
| [`terminationGracePeriodSeconds`](values.yaml#L485) | `45` |  |
| [`podDisruptionBudget`](values.yaml#L489) | （見 values.yaml） | PodDisruptionBudget — keeps the federation entrypoint up through node drains / cluster upgrades. |
| [`podSecurityContext`](values.yaml#L495) |  | Pod security context (non-root, unprivileged). |
| [`podSecurityContext.runAsNonRoot`](values.yaml#L496) | `true` |  |
| [`podSecurityContext.runAsUser`](values.yaml#L497) | `101` |  |
| [`podSecurityContext.runAsGroup`](values.yaml#L498) | `101` |  |
| [`podSecurityContext.fsGroup`](values.yaml#L503) | `101` | fsGroup so the audit-log emptyDir is group-writable by every container: Envoy (uid 101) writes it, the audit-metrics / logrotate sidecars read and rotate it. |
| [`podSecurityContext.seccompProfile`](values.yaml#L504) | （見 values.yaml） |  |
| [`podAnnotations`](values.yaml#L507) | `{}` |  |
| [`auditLog`](values.yaml#L521) |  | Audit log + anomaly metric (ADR-404 §稽核日誌與指標) |
| [`auditLog.enabled`](values.yaml#L530) | `true` | Master switch for the in-pod metrics pipeline — the audit-metrics + logrotate sidecars, the emptyDir mirror they share, and the tenant\_federation\_requests\_total scrape. |
| [`auditLog.path`](values.yaml#L532) | `/var/log/federation/audit.log` | Sink-2 file path. |
| [`auditLog.maxRequestBytes`](values.yaml#L537) | `1048576` | Request-body buffer cap (envoy.filters.http.buffer). |
| [`auditLog.volumeSizeLimit`](values.yaml#L544) | `1Gi` | emptyDir size cap. |
| [`auditLog.image`](values.yaml#L560) | （見 values.yaml） | The logrotate sidecar's image, built from audit-sidecar/Dockerfile. |
| [`auditLog.metrics`](values.yaml#L569) |  | audit-metrics — tails sink 2 and exposes tenant\_federation\_requests\_total, tenant\_log\_query\_requests\_total and tenant\_log\_query\_duration\_ms on this port; the Service carries the prometheus.io/scrape annotations for it. |
| [`auditLog.metrics.image.repository`](values.yaml#L575) | `timberio/vector` | ⛔ SAME repository/tag/digest as helm/vector's image — one Vector version on the platform, one Renovate bump, one nightly-scan row (tests/shared/test\_federation\_audit\_metrics.py binds the two). |
| [`auditLog.metrics.image.tag`](values.yaml#L576) | `0.64.0-distroless-libc` |  |
| [`auditLog.metrics.image.digest`](values.yaml#L577) | `sha256:f75f686abdee401e65ea3c09f8d7cb404ee26b067…` |  |
| [`auditLog.metrics.image.pullPolicy`](values.yaml#L578) | `IfNotPresent` |  |
| [`auditLog.metrics.port`](values.yaml#L579) | `3903` |  |
| [`auditLog.metrics.resources.requests`](values.yaml#L581) | （見 values.yaml） |  |
| [`auditLog.metrics.resources.limits.cpu`](values.yaml#L585) | `100m` |  |
| [`auditLog.metrics.resources.limits.memory`](values.yaml#L587) | `128Mi` | Measured ~42 MiB RSS on the audit pipeline (mtail was ~17 MiB). |
| [`auditLog.metrics.dataSizeLimit`](values.yaml#L590) | `16Mi` | Vector's file-checkpoint dir (emptyDir). |
| [`auditLog.logrotate`](values.yaml#L592) |  | logrotate — caps the emptyDir mirror. |
| [`auditLog.logrotate.sizeMB`](values.yaml#L594) | `50` | Rotate once the live file exceeds this size (MiB). |
| [`auditLog.logrotate.keep`](values.yaml#L596) | `2` | Rotated files kept. |
| [`auditLog.logrotate.intervalSeconds`](values.yaml#L601) | `10` | How often the loop re-checks the file size. |
| [`auditLog.logrotate.resources`](values.yaml#L602) | （見 values.yaml） |  |
