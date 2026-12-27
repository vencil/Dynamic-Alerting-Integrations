# mariadb-instance chart 參數

<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/mariadb-instance/values.yaml 產生，請勿手改；改完 values.yaml 跑 `make chart-values`。 -->

> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。
>
> Descriptions are the first sentence of each comment in [`values.yaml`](values.yaml); a key links to the full comment.

| 參數 | 預設 | 說明 |
|---|---|---|
| [`instance`](values.yaml#L4) | `db-a` |  |
| [`mariadb.image`](values.yaml#L7) | `mariadb:11.8.10@sha256:2b25eed044d8a905fc485627c…` |  |
| [`mariadb.rootPassword`](values.yaml#L10) | `""` | SECURITY: Override these via --set or external secret manager in production. |
| [`mariadb.database`](values.yaml#L11) | `vibe_db` |  |
| [`mariadb.exporterUser`](values.yaml#L12) | `exporter` |  |
| [`mariadb.exporterPassword`](values.yaml#L13) | `""` | REQUIRED — must be provided at install time |
| [`mariadb.resources`](values.yaml#L15) | （見 values.yaml） |  |
| [`mariadb.config`](values.yaml#L23) | （見 values.yaml） |  |
| [`exporter`](values.yaml#L34) | （見 values.yaml） |  |
| [`storage`](values.yaml#L50) | （見 values.yaml） |  |
| [`initSQL`](values.yaml#L55) | （見 values.yaml） | Init SQL — schema + seed data + exporter user |
