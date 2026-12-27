# da-portal chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/da-portal/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`replicaCount`](values.yaml#L12) | `1` |  |
| [`image.repository`](values.yaml#L15) | `ghcr.io/vencil/da-portal` |  |
| [`image.tag`](values.yaml#L17) | `""` | Empty = v\<Chart.appVersion>, the image published with this chart. |
| [`image.pullPolicy`](values.yaml#L18) | `IfNotPresent` |  |
| [`portal`](values.yaml#L21) |  | Portal application settings |
| [`portal.listenPort`](values.yaml#L23) | `80` | Port nginx listens on inside the container |
| [`customData`](values.yaml#L28) |  | Custom data (optional): the volume's .json / .yaml files are served in place of the image's /assets/\<same name> (platform-data.json, flows.json, ...); names the volume does not carry still come from the image. |
| [`customData.enabled`](values.yaml#L30) | `false` | Enable custom data volume |
| [`customData.type`](values.yaml#L32) | `configMap` | Use ConfigMap or emptyDir |
| [`customData.configMapName`](values.yaml#L33) | `da-portal-custom` |  |
| [`service`](values.yaml#L38) | （見 values.yaml） | Service configuration. |
| [`resources`](values.yaml#L43) | （見 values.yaml） | Resource requests and limits (the single nginx container) |
| [`podSecurityContext`](values.yaml#L52) | （見 values.yaml） | Pod security context (non-root) |
| [`networkPolicy`](values.yaml#L63) |  | NetworkPolicy: ingress only from the listed namespaces; this policy allows no egress (another NetworkPolicy selecting the pod can still allow some) (a static file server opens no outbound connection, not even DNS). |
| [`networkPolicy.enabled`](values.yaml#L64) | `true` |  |
| [`networkPolicy.allowedNamespaces`](values.yaml#L69) | （見 values.yaml） | Namespaces allowed to reach the portal. |
| [`podAnnotations`](values.yaml#L74) | `{}` | Pod annotations |
