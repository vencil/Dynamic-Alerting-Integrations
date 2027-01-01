# vector chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/vector/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`image.repository`](values.yaml#L15) | `timberio/vector` |  |
| [`image.tag`](values.yaml#L17) | `0.64.0-distroless-libc` | distroless-libc: no shell, no package manager — production tag. |
| [`image.digest`](values.yaml#L22) | `sha256:f75f686abdee401e65ea3c09f8d7cb404ee26b067…` | Pinned by digest, bumped by Renovate. |
| [`image.pullPolicy`](values.yaml#L23) | `IfNotPresent` |  |
| [`victorialogs`](values.yaml#L29) |  | Where to ship logs. |
| [`victorialogs.host`](values.yaml#L32) | `victorialogs.monitoring.svc` | FQDN of the VictoriaLogs Service. |
| [`victorialogs.port`](values.yaml#L33) | `9428` |  |
| [`victorialogs.accountId`](values.yaml#L36) | `""` | Optional VictoriaLogs multi-tenancy. |
| [`victorialogs.projectId`](values.yaml#L37) | `""` |  |
| [`victorialogs.auth`](values.yaml#L46) | （見 values.yaml） | Credentials toward the store's vmauth (helm/victorialogs `auth`). |
| [`source`](values.yaml#L84) |  | Scope of the kubernetes\_logs source — which pods to tail. |
| [`source.extraLabelSelector`](values.yaml#L85) | `app.kubernetes.io/name in (federation-gateway,te…` |  |
| [`source.extraNamespaceLabelSelector`](values.yaml#L86) | `""` |  |
| [`source.extraFieldSelector`](values.yaml#L89) | `""` | Glob for log file paths. |
| [`additionalSources`](values.yaml#L123) | `[]` | Additional kubernetes\_logs sources. |
| [`additionalSinks`](values.yaml#L176) | `[]` | Fan-out sinks — Phase 3 compliance branch. |
| [`audit`](values.yaml#L242) | （見 values.yaml） | Defense-in-depth filter for audit-row spoofing. |
| [`evidenceChannel`](values.yaml#L265) |  | Federation revocation evidence channel (ADR-406 §證據通道) |
| [`evidenceChannel.podLabelKey`](values.yaml#L268) | `app.kubernetes.io/name` | Pod label the split keys on. |
| [`evidenceChannel.podLabelValue`](values.yaml#L269) | `tenant-api` |  |
| [`evidenceChannel.gatewayLabelValue`](values.yaml#L281) | `federation-gateway` | The OTHER side of the split: rows carrying this label value go to `demux` (the pre-existing audit pipeline). |
| [`evidenceChannel.podNamespace`](values.yaml#L321) | `tenant-api` | Producer namespace binding |
| [`evidenceChannel.gatewayNamespace`](values.yaml#L322) | `monitoring` |  |
| [`evidenceChannel.logType`](values.yaml#L326) | `federation_evidence` | Stream class for the evidence rows. |
| [`evidenceChannel.events`](values.yaml#L331) | （見 values.yaml） | The two ADR-406 evidence events. |
| [`evidenceChannel.keepFields`](values.yaml#L359) | （見 values.yaml） | ⛔ The OTHER half of the PII gate, and just as security-relevant as `events`. |
| [`logProjection`](values.yaml#L417) |  | Tenant-sanitized log projection — ADR-405 §平台副本與租戶副本 |
| [`logProjection.enabled`](values.yaml#L418) | `false` |  |
| [`logProjection.state`](values.yaml#L420) |  | tenant-api's state ConfigMap (the ledger and the visibility records). |
| [`logProjection.state.configMapName`](values.yaml#L421) | `tenant-api-state` |  |
| [`logProjection.state.namespace`](values.yaml#L424) | `""` | REQUIRED when enabled: the namespace tenant-api runs in. |
| [`logProjection.confd`](values.yaml#L433) |  | conf.d, read from the threshold-exporter release: its index ConfigMap lists the ConfigMaps the exporter mounts (ADR-207's shards, named by their content), and that chart's Role grants this generator `get` on the index and on exactly those names. |
| [`logProjection.confd.indexName`](values.yaml#L435) | `threshold-config-index` | Must equal the exporter chart's logProjectionReader.indexName. |
| [`logProjection.confd.namespace`](values.yaml#L437) | `""` | REQUIRED when enabled: the threshold-exporter release's namespace. |
| [`logProjection.watchPollIntervalSeconds`](values.yaml#L440) | `15` | How often each Vector pod checks the mounted config for a change. |
| [`logProjection.generator.image.repository`](values.yaml#L449) | `ghcr.io/vencil/tenant-api` | tenant-api's image: `log-projection` is a tenant-api subcommand, so the ledger and the visibility records are read by tenant-api's own parsers. |
| [`logProjection.generator.image.tag`](values.yaml#L454) | `v2027.1.0` | REQUIRED when logProjection.enabled (tag or digest): a tenant-api release that has `log-projection`, which is v2027.1.0 or later. |
| [`logProjection.generator.image.digest`](values.yaml#L456) | `""` | With a digest set, the digest is what runs. |
| [`logProjection.generator.image.pullPolicy`](values.yaml#L457) | `IfNotPresent` |  |
| [`logProjection.generator.interval`](values.yaml#L459) | `30s` | How often the inputs are read. |
| [`logProjection.generator.metricsPort`](values.yaml#L461) | `9599` | The generator's own /metrics port. |
| [`logProjection.generator.nodeSelector`](values.yaml#L462) | `{}` |  |
| [`logProjection.generator.tolerations`](values.yaml#L463) | `[]` |  |
| [`logProjection.generator.securityContext`](values.yaml#L467) | （見 values.yaml） | Least-privilege: the generator reads and writes through the API and writes only /tmp (an emptyDir, for its conf.d copy). |
| [`logProjection.generator.resources`](values.yaml#L478) | （見 values.yaml） | It holds conf.d in memory each read; raise memory for a large conf.d. |
| [`tenantProjectionKeepFields`](values.yaml#L504) | （見 values.yaml） | ⛔ ALLOWLIST of the ONLY fields projected into a tenant partition (ADR-405 §寫入時只留白名單欄位; fail-CLOSED sanitization). |
| [`tenantProjectionAlwaysVisibleFields`](values.yaml#L530) | （見 values.yaml） | Fields of tenantProjectionKeepFields a tenant's visibility selection (tenant-api's `_log_visibility.<id>.yaml`, read by the logProjection generator) cannot drop (ADR-405 §租戶自選的可見度子集): the partition's identity (tenant\_id, log\_type — also stream fields), the event time, and the log\_event\_id join key the platform needs to find the full row in 0:0. |
| [`tenantProjectionStreamFields`](values.yaml#L545) | （見 values.yaml） | Stream fields for the TENANT projection sink — a tenant-safe subset (must be a subset of tenantProjectionKeepFields, else the field won't exist on the projected event). |
| [`tenantProjectionRatePerTenant`](values.yaml#L577) | `640` | Per-tenant rate cap on the tenant projection (the `tenant_fair` throttle). |
| [`tenantProjectionBufferTotalEvents`](values.yaml#L595) | `10000` | The tenant sink's memory buffer, in events, for ALL tenants together (one sink serves every tenant). |
| [`tenantProjectionMaxQueryBytes`](values.yaml#L600) | `8192` | Cap (bytes) on the tenant's own `query` field projected into its partition — the only unbounded audit field. |
| [`tenantProjectionProjectId`](values.yaml#L607) | `0` | ProjectID for the (b) platform-operational tenant projection. |
| [`streamFields`](values.yaml#L613) | （見 values.yaml） | Stream fields VictoriaLogs splits on. |
| [`podSecurityContext`](values.yaml#L625) | （見 values.yaml） | Pod-level: kubernetes\_logs needs to read hostPath /var/log/pods + /var/log/containers, which are typically root-owned. |
| [`containerSecurityContext`](values.yaml#L630) | （見 values.yaml） |  |
| [`resources`](values.yaml#L639) | （見 values.yaml） |  |
| [`extraEnv`](values.yaml#L673) | `[]` | Extra environment variables for the Vector container — primarily for wiring SIEM credentials into `additionalSinks` entries that reference them as `${VAR}`. |
| [`extraEnvFrom`](values.yaml#L674) | `[]` |  |
| [`tolerations`](values.yaml#L679) | `[]` | Tolerations — DaemonSet pattern is to schedule everywhere, including tainted nodes (e.g. control-plane). |
| [`nodeSelector`](values.yaml#L680) | `{}` |  |
| [`affinity`](values.yaml#L681) | `{}` |  |
| [`metrics`](values.yaml#L698) | （見 values.yaml） | Vector exposes a Prometheus exporter on this port (internal\_metrics source + prometheus\_exporter sink) to track shipper health (events\_in / events\_out / dropped). |
| [`networkPolicy`](values.yaml#L711) |  | Ingress NetworkPolicy for the Vector pods. |
| [`networkPolicy.enabled`](values.yaml#L712) | `true` |  |
| [`networkPolicy.scrapeNamespaceLabel`](values.yaml#L718) | （見 values.yaml） | Namespace label selector for the Prometheus that scrapes these ports — where PROMETHEUS runs (any pod there, so a kube-prometheus-stack Prometheus in that namespace is admitted). |
| [`serviceMonitor`](values.yaml#L727) |  | ServiceMonitor for a Prometheus Operator install (kube-prometheus-stack). |
| [`serviceMonitor.enabled`](values.yaml#L728) | `false` |  |
| [`serviceMonitor.interval`](values.yaml#L729) | `15s` |  |
| [`serviceMonitor.labels`](values.yaml#L734) | （見 values.yaml） | Labels Prometheus's serviceMonitorSelector matches. |
| [`podAnnotations`](values.yaml#L737) | `{}` |  |
