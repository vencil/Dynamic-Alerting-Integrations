# rule-packs chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/rule-packs/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`mode`](values.yaml#L6) | `configmap` | How your Prometheus gets its rules: `configmap` for one you configure with a prometheus.yml, `operator` for Prometheus Operator (kube-prometheus-stack). |
| [`disabledPacks`](values.yaml#L11) | `[]` | Packs to leave out, for example \[oracle, db2\]. |
| [`labels`](values.yaml#L14) | `{}` | Extra labels on every object, for example the one a rules sidecar looks for. |
| [`scrape.tenantNamespaces`](values.yaml#L20) | `[]` | The namespaces your tenants' exporters run in, for example \[db-a, db-b\]. |
| [`scrape.serviceMonitor`](values.yaml#L22) |  | How the ServiceMonitor finds an exporter's Service (mode operator only). |
| [`scrape.serviceMonitor.port`](values.yaml#L24) | `metrics` | Name of the Service port that serves the metrics. |
| [`scrape.serviceMonitor.matchLabels`](values.yaml#L26) | （見 values.yaml） | Labels (not annotations) the exporter's Service carries. |
| [`operator.labels`](values.yaml#L32) | （見 values.yaml） | Labels your Prometheus selects rules and ServiceMonitors by (mode operator only). |
