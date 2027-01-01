---
section: Fixed
topic: portal
issues: [806]
breaking: false
created: 2027-01-01T04:50:00+00:00
---
- **部署精靈給的 threshold-exporter 安裝指令裝不起來（portal）**：chart 要先有 conf.d 切片才裝得起來，精靈原本只給 `helm upgrade --install`。現在依序給切片、套用、安裝四行。Rule Pack 改成教你用 `rule-packs` chart 安裝；調整每租戶指標上限的說明改成現在有效的寫法（conf.d 根目錄 `_defaults.yaml` 的 `max_metrics_per_tenant`），舊說明裡的 `thresholdConfig.max_metrics_per_tenant` 會被 chart 拒絕。
