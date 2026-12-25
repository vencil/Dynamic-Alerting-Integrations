---
section: Changed
topic: repo-layout
issues: [5021]
created: 2026-12-25T18:40:00+08:00
---
- **效能量測工具與本機部署設定換位置（repo 佈局；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：Go benchmark 的量測腳本、過濾器與對照測試從 `scripts/tools/ops/` 移到 `scripts/bench/`；`environments/local/threshold-exporter.yaml` 改為 `helm/threshold-exporter/values-local.yaml`，`environments/` 目錄移除。`make go-bench-clean`、`make bench-interleave`、`make component-deploy COMP=threshold-exporter ENV=local` 的用法不變；直接引用舊路徑的腳本要改路徑。exporter chart 的出貨內容不變。
