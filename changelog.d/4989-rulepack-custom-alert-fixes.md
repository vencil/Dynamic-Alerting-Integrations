---
section: Fixed
topic: rule-packs
issues: [4989]
created: 2026-12-19T02:54:33+00:00
---
- **rule pack 與自訂告警的一組正確性修正（rule-packs、custom-alerts；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：ALERT-REFERENCE 的建議動作改取最長的名稱比對，`*HighConnectionsCritical` 與 `PostgreSQLHighReplicationLagCritical` 拿到的是 Critical 的建議；`byo-check` 第 3 步只看 rule pack 實際出貨的 group 名稱，不再漏掉 `tenant-liveness`、`jvm-alerts` 等 group 的評估錯誤，也不再把客戶自己的 group 算進來；portal 規則包矩陣的「涵蓋指標」改由 threshold registry 推導，不再列出已退役的 key；absence 告警的描述改寫成「最近 <window> 內沒有樣本」，不再把閾值印成越過的數值；tenant-api 寫入時，與先前條目同形狀、同嚴重度的重複 `_custom_alerts` 條目只回報重複，不再被算進每租戶上限而多出一則超限訊息（與 da-guard 的計數一致）；沒有來源 pack 的 rule ConfigMap 由 `make rulepack-configmaps-check` 擋下，不再被計成一個 pack；`make rulepack-promtool-test` 任一測試檔失敗即失敗。
