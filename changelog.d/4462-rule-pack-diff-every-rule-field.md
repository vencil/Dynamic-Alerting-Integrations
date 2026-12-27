---
section: Fixed
topic: da-tools
issues: [4462]
breaking: true
created: 2026-12-03T16:03:34+00:00
---
- **`rule-pack-diff` 比對 rule 的每個欄位，含 `keep_firing_for`（da-tools；[#4462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4462)）**：kubernetes pack 的 `ContainerCrashLoop`、`NodeNotReady` 已帶 `keep_firing_for: 10m`，它決定告警何時解除，但工具只比 `for:`，加上、拿掉或改值都報「No differences detected」。現在 `alert`／`record`／`expr`／`labels`／`annotations` 以外的欄位全數比對，文字報告列出新舊值（如 `keep_firing_for: (unset) → 10m`）；Prometheus 的 rule loader 拒收它不認得的欄位，所以這就是完整集合，日後新增的欄位也不需改工具。被列為 breaking 的規則，同時發生的 `expr`／`for:` 等變動也印出（先前只印 label 變動）。⚠️ breaking：`--json` 的 `change.for_changed`（bool）移除，改為 `change.fields_changed`：`{欄位: [舊值, 新值]}`，沒設的一邊是 `null`。
