---
section: Added
topic: confd-family
issues: [4477]
created: 2026-12-06T13:36:42+00:00
---
- **conf.d 切成多個不可變 ConfigMap（ADR-042；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：新增 `da-guard confd-split --config-dir <conf.d> --out-dir <dir>`，把整棵 conf.d 寫成多個 `immutable: true`、每個不超過 512 KiB 的 ConfigMap（`configmaps.yaml`），名稱帶內容雜湊、分組邊界由 key 決定、一組超過 512 KiB 才從中間的 key 對半切，帶 label `dynamic-alerting.io/config-shard`；另寫列出這些名稱的 helm values 片段（`values.yaml`，`thresholdConfig.configMaps`）。列檔、重複租戶判定與 key 編碼與 exporter 共用，不呼叫 kubectl；重複租戶或單檔超過 512 KiB 結束碼 1、具名。`scripts/ops/configmap_assemble.py --split-dir <dir>` 產出相同，將退場。threshold-exporter chart 讀這份清單：exporter 與 config-validation CronJob 以一個 projected volume 掛載每個名稱（皆必要），chart 不再渲染自己的 ConfigMap 與 `checksum/config`。清單為空時行為不變，`--output` 照舊可用，超過 1 MiB 時的錯誤改為指向 `--split-dir`。helm 部署：先 `kubectl apply --server-side --force-conflicts -f configmaps.yaml`，再 `helm upgrade` 套上 `values.yaml`，帶上 `helm get values` 取出的現有值並清掉 `existingConfigMap`（指令見 gitops-deployment 指南）；`da-tools init` 的管線、portal 精靈與舊切片回收尚未支援。
