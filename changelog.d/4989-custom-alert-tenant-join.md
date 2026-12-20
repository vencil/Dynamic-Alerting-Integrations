---
section: Changed
topic: custom-alerts
issues: [4989]
created: 2026-12-20T05:10:00+00:00
---
- **custom alert 的門檻 join 化簡為 `on(tenant)`（custom alerts；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：編譯出的值類與 `slo_burn_rate` 規則不再寫「精確 version，否則退回 default」兩支，改為一次 `on(tenant) group_left` 對租戶的 default 門檻列，規則文字約減半。exporter 從不在自訂告警門檻上設 `version`（保留標籤），真實輸入下告警結果不變，以 promtool 對新舊規則驗證；`CustomAlertSemantics` 不升級，recipe_id 不變。已編譯的 pack 重跑 `da-tools compile-custom-alerts` 後規則文字會更新。
