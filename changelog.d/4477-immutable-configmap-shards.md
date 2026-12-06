---
section: Added
topic: confd-family
issues: [4477]
created: 2026-12-06T13:36:42+00:00
---
- **conf.d 切成多個不可變 ConfigMap（ADR-042；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：`scripts/ops/configmap_assemble.py --split-dir <dir>` 把整棵 conf.d 寫成多個 `immutable: true`、每個不超過 512 KiB 的 ConfigMap（`configmaps.yaml`），名稱帶內容雜湊、分組邊界由 key 決定、一組超過 512 KiB 才從中間的 key 對半切（改一個檔通常只換掉它那一片的名稱），帶 label `dynamic-alerting.io/config-shard`；另寫列出這些名稱的 helm values 片段（`values.yaml`，`thresholdConfig.configMaps`）。單一檔案超過 512 KiB 結束碼 1、具名。threshold-exporter chart 讀這份清單：exporter 與 config-validation CronJob 以一個 projected volume 掛載每個名稱（皆必要），chart 不再渲染自己的 ConfigMap 與 `checksum/config`，解碼 emptyDir 的 `sizeLimit` 為清單長度 + 1 Mi、下限 16 Mi；清單與 `existingConfigMap` 並設、含空字串或重複名稱時渲染失敗。清單為空時行為不變，`--output` 照舊可用，超過 1 MiB 時的錯誤改為指向 `--split-dir`。helm 部署：先 `kubectl apply --server-side --force-conflicts -f configmaps.yaml`，再 `helm upgrade` 套上 `values.yaml`，帶上 `helm get values` 取出的現有值並清掉 `existingConfigMap`（指令見 gitops-deployment 指南）；`da-tools init` 的管線、portal 精靈與舊切片回收尚未支援。
