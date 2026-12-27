# threshold-exporter chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/threshold-exporter/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`replicaCount`](values.yaml#L2) | `2` | Default values for threshold-exporter |
| [`image.repository`](values.yaml#L5) | `ghcr.io/vencil/threshold-exporter` |  |
| [`image.tag`](values.yaml#L9) | `""` | Empty = v\<Chart.appVersion>, the image published with this chart. |
| [`image.pullPolicy`](values.yaml#L10) | `IfNotPresent` |  |
| [`service.type`](values.yaml#L13) | `ClusterIP` |  |
| [`service.port`](values.yaml#L14) | `8080` |  |
| [`service.annotations`](values.yaml#L17) | （見 values.yaml） | prometheus.io/port is not set here: the Service template derives it from service.port (the container port). |
| [`networkPolicy`](values.yaml#L28) |  | NetworkPolicy for the exporter pods, rendered into the release namespace. |
| [`networkPolicy.enabled`](values.yaml#L29) | `true` |  |
| [`networkPolicy.allowExternal`](values.yaml#L37) | `true` | true (default): any pod may reach the metrics port; the policy restricts the port, not the source. |
| [`networkPolicy.prometheusNamespace`](values.yaml#L39) | `""` | Namespace your scraper runs in. |
| [`networkPolicy.prometheusPodLabels`](values.yaml#L43) | `{}` | Labels of your scraper's pods. |
| [`exporter`](values.yaml#L46) |  | Exporter runtime config |
| [`exporter.listenAddr`](values.yaml#L47) | `:8080` |  |
| [`exporter.reloadInterval`](values.yaml#L48) | `30s` | How often to check config file for changes |
| [`exporter.goMemLimit`](values.yaml#L59) | `""` | Go soft heap ceiling (GOMEMLIMIT env, Go 1.19+). |
| [`exporter.freeOsMemAfterReload`](values.yaml#L64) | `false` | Call runtime/debug.FreeOSMemory() after each reload (one extra STW GC per reload). |
| [`extraEnv`](values.yaml#L76) | `[]` | Generic env injection —, mirroring helm/vector + helm/victorialogs + helm/chargeback-aggregator so operators have one consistent shape across platform charts. |
| [`extraEnvFrom`](values.yaml#L77) | `[]` |  |
| [`thresholdConfig`](values.yaml#L86) |  | The conf.d tree the exporter reads (ADR-207). |
| [`thresholdConfig.configMaps`](values.yaml#L96) | `[]` | Required: the ConfigMaps the assembler made from the whole conf.d — `da-guard confd-split --config-dir <conf.d> --out-dir DIR` (what `make configmap-assemble` runs) writes DIR/configmaps.yaml (apply it first, server-side) and DIR/values.yaml holding this list (then `helm upgrade -f DIR/values.yaml`). |
| [`thresholdConfig.pathEncoded`](values.yaml#L111) | `true` | Decode a PATH-ENCODED ConfigMap — one assembled from a conf.d with subdirectories by `make configmap-assemble` or `da-tools init --deploy kustomize`, whose keys carry the paths (`team/db-x.yaml` → `team..db-x.yaml`) beside the `.da-confd-encoding` marker. |
| [`shardOwner`](values.yaml#L133) |  | Lets Kubernetes' garbage collector remove conf.d shards no exporter mounts any more (ADR-207 §Decision item 7); nobody deletes them by hand. |
| [`shardOwner.enabled`](values.yaml#L134) | `true` |  |
| [`shardOwner.apiServerEgress`](values.yaml#L144) | （見 values.yaml） | Egress the init container needs, added to threshold-exporter-egress when networkPolicy.enabled (otherwise that policy allows DNS only and every owner write would time out). |
| [`shardOwner.resources`](values.yaml#L147) | （見 values.yaml） |  |
| [`logProjectionReader`](values.yaml#L168) |  | ADR-405 / ADR-207: lets the Vector chart's log-projection generator read this release's conf.d. |
| [`logProjectionReader.enabled`](values.yaml#L169) | `false` |  |
| [`logProjectionReader.serviceAccount`](values.yaml#L172) | `vector-log-projection` | The generator's ServiceAccount: helm/vector names it `<chart name>-log-projection`. |
| [`logProjectionReader.namespace`](values.yaml#L174) | `""` | REQUIRED when enabled: the namespace the Vector chart is installed in. |
| [`logProjectionReader.indexName`](values.yaml#L176) | `threshold-config-index` | Must equal helm/vector's logProjection.confd.indexName. |
| [`rules`](values.yaml#L189) |  | Rules deployment mode: configmap (default) or operator (CRD-based). |
| [`rules.mode`](values.yaml#L190) | `configmap` | configmap \| operator |
| [`rules.operator`](values.yaml#L192) |  | Operator-mode settings (only used when mode: operator) |
| [`rules.operator.serviceMonitor`](values.yaml#L194) |  | ServiceMonitor for threshold-exporter scraping |
| [`rules.operator.serviceMonitor.enabled`](values.yaml#L195) | `true` |  |
| [`rules.operator.serviceMonitor.interval`](values.yaml#L196) | `15s` |  |
| [`rules.operator.serviceMonitor.labels`](values.yaml#L203) | （見 values.yaml） | Extra labels so Prometheus's serviceMonitorSelector picks it up. |
| [`resources`](values.yaml#L207) | （見 values.yaml） | Raise for many threshold series or a second Prometheus: README.en.md, "How much memory and CPU". |
| [`configValidation`](values.yaml#L236) |  | Config validation: a CronJob that runs `da-tools validate-config` — the rows CI runs, with the same severities (the shared key verdict, ADR-205; the yaml\_quoting row) — on the ConfigMap the exporter reads. |
| [`configValidation.enabled`](values.yaml#L237) | `false` |  |
| [`configValidation.schedule`](values.yaml#L238) | `*/15 * * * *` |  |
| [`configValidation.memoryFactor`](values.yaml#L241) | `4` | Measured validate-config peak / exporter load RSS: 2.5× at 500 tenants, 3.2× at 5000 (synthetic-v2). |
| [`configValidation.activeDeadlineSeconds`](values.yaml#L244) | `1800` | A run past this is killed and counts as failed (5000 tenants took ~3.5 minutes in the measurement above). |
| [`configValidation.cpuRequest`](values.yaml#L245) | `100m` |  |
| [`configValidation.image.repository`](values.yaml#L247) | `ghcr.io/vencil/da-tools` |  |
| [`configValidation.image.tag`](values.yaml#L248) | `v2.9.0` |  |
| [`configValidation.image.digest`](values.yaml#L250) | `""` | Optional digest pin (supply-chain). |
| [`configValidation.image.pullPolicy`](values.yaml#L251) | `IfNotPresent` |  |
| [`startupProbe`](values.yaml#L266) | （見 values.yaml） | startupProbe covers the startup config load. |
| [`livenessProbe`](values.yaml#L273) | （見 values.yaml） |  |
| [`readinessProbe`](values.yaml#L280) | （見 values.yaml） |  |
