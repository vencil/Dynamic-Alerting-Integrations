---
section: Added
topic: confd-family
issues: [4477]
created: 2026-12-06T13:36:42+00:00
---
- **conf.d 切成多個不可變 ConfigMap（ADR-042；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：`scripts/ops/configmap_assemble.py --split-dir <dir>` 把整棵 conf.d 寫成多個 `immutable: true`、每個不超過 512 KiB 的 ConfigMap（`configmaps.yaml`），名稱帶內容雜湊、切片邊界只由 key 決定（改一個檔只換掉它那一片的名稱），帶 label `dynamic-alerting.io/config-shard`；另寫列出這些名稱的 helm values 片段（`values.yaml`，`thresholdConfig.configMaps`）。單一檔案超過 512 KiB 結束碼 1、具名。chart 尚未讀取這份清單，單一 ConfigMap 的 `--output` 照舊可用。
