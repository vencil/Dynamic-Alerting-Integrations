# chargeback-aggregator chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/chargeback-aggregator/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`image.repository`](values.yaml#L20) | `gcr.io/distroless/python3-debian13` | Pure stdlib — `requests` not needed since urllib handles the HTTP. |
| [`image.tag`](values.yaml#L21) | `nonroot` |  |
| [`image.digest`](values.yaml#L26) | `sha256:ea9e345788506e3b546f48ac256f461ab4c98bd08…` | Pinned by digest, bumped by Renovate. |
| [`image.pullPolicy`](values.yaml#L27) | `IfNotPresent` |  |
| [`output`](values.yaml#L35) |  | Where the report lands. |
| [`output.pvcSize`](values.yaml#L36) | `5Gi` |  |
| [`output.storageClass`](values.yaml#L37) | `""` |  |
| [`output.retentionDays`](values.yaml#L41) | `90` | Number of daily reports to keep. |
| [`victorialogs`](values.yaml#L45) |  | VictoriaLogs endpoint to query. |
| [`victorialogs.url`](values.yaml#L46) | `http://victorialogs.monitoring.svc.cluster.local…` |  |
| [`victorialogs.accountId`](values.yaml#L49) | `""` | Multi-tenancy headers if the store is shared. |
| [`victorialogs.projectId`](values.yaml#L50) | `""` |  |
| [`victorialogs.auth`](values.yaml#L59) | （見 values.yaml） | Credentials toward the store's vmauth (helm/victorialogs `auth`). |
| [`windowHours`](values.yaml#L65) | `24` | Aggregation window. |
| [`schedule`](values.yaml#L72) | `0 2 * * *` | CronJob schedule. |
| [`concurrencyPolicy`](values.yaml#L78) | `Forbid` | Per CronJob spec — keeps the controller from spawning a parallel run if a previous one is still running (e.g. VictoriaLogs is slow). |
| [`successfulJobsHistoryLimit`](values.yaml#L82) | `7` | Job history retention — keep enough completed runs to debug a missing day's report. |
| [`failedJobsHistoryLimit`](values.yaml#L83) | `7` |  |
| [`podSecurityContext`](values.yaml#L86) | （見 values.yaml） | Pod security: stdlib-only Python, no shell, drop everything. |
| [`containerSecurityContext`](values.yaml#L93) | （見 values.yaml） |  |
| [`resources`](values.yaml#L99) | （見 values.yaml） |  |
| [`extraEnv`](values.yaml#L109) | `[]` | Extra environment variables for the aggregator container. |
| [`extraEnvFrom`](values.yaml#L110) | `[]` |  |
| [`manualJob`](values.yaml#L117) | （見 values.yaml） | Surface a manual-run Job in addition to the CronJob. |
| [`networkPolicy`](values.yaml#L122) |  | NetworkPolicy: egress to DNS and to VictoriaLogs only. |
| [`networkPolicy.enabled`](values.yaml#L123) | `true` |  |
| [`networkPolicy.victorialogsNamespaceLabel`](values.yaml#L126) | （見 values.yaml） | Namespace label selector for the VictoriaLogs in victorialogs.url. |
