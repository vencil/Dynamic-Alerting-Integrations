---
section: Changed
topic: vector
issues: [4477]
breaking: true
created: 2026-12-09T18:00:00+00:00
---
- **⚠️ breaking：Vector 的 log-projection 經 threshold-exporter chart 的索引讀 conf.d 切片（helm/vector 0.17.0；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：`logProjection.confd.configMapName` 移除，改為 `logProjection.confd.indexName`（預設 `threshold-config-index`）；`logProjection.confd.namespace` 是 threshold-exporter release 的 namespace。vector chart 不再在 conf.d 的 namespace 建 Role。threshold-exporter chart 新增 `logProjectionReader`（預設關）：開啟後渲染索引 ConfigMap（鍵 `configmaps.json`，所掛 ConfigMap 名稱的 JSON 陣列、依掛載順序），以及只對索引與那些名稱有 `get` 的 Role，跨 namespace 綁給 `namespace` 裡的 `serviceAccount`（預設 `vector-log-projection`）；單一 ConfigMap 與切片清單皆適用。tenant-api `log-projection` 的 `--confd-configmap` 換成 `--confd-index`：讀索引、再逐一讀所列 ConfigMap（含 `binaryData`），同一個 key 出現在兩份裡拒絕。
  遷移：先在 threshold-exporter chart 開 `logProjectionReader.enabled`、設 `logProjectionReader.namespace` 為 vector release 的 namespace；再升級 vector chart，同一次把 `logProjection.generator.image` 設成帶 `--confd-index` 的 tenant-api（舊版不認得此旗標）。
