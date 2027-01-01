---
section: Changed
topic: alertmanager-routing
issues: []
breaking: true
created: 2027-01-01T12:00:00+00:00
---
- **手寫的通用抑制規則只能管你自己的告警（`generate-routes`）**：來源是任何告警的 `inhibit_rules`（例如只寫 `severity="critical"`），目標沒有限定時會印 `WARN`，加了 `--strict` 就拒收。這種規則會讓一個租戶的 critical 壓下平台與別的租戶的 warning，也會蓋過 `_severity_dedup: "disable"`。
  - **要改什麼**：用 `--strict` 的，在訊息點名的規則的 `target_matchers` 加上 `alert_source=""`；目標只有租戶告警的，訊息會改請你刪掉那條。平台與租戶告警的嚴重度去重本來就由產生器處理，不受影響。
  - 來源寫 `alert_source="tenant"`、目標沒排除平台告警的規則，一律拒收；改法是在目標加上 `alert_source!="platform"`。
  - 來源用 `alertname` 指定告警的規則只會警告；`equal` 有 `alertname` 的不檢查。
  - 來源是任何告警的規則，目標寫 `alert_source=""` 不再被警告是過期的寫法。
