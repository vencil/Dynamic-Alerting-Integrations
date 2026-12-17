---
section: Changed
topic: federation
issues: [996]
created: 2026-12-15T23:48:33+00:00
---
- **federation-gateway 撤銷清單檔案消失時不再清空執行面（chart 0.12.0；[#996](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/996)）**：⚠️ 行為變更：`revoked.txt` 被刪或卸載時，曾載入過撤銷集的 Envoy worker 改為沿用最後一份撤銷集繼續擋（新 value `revokedSet.onMissing`，預設 `keep`），已撤銷的 token 不再因檔案消失而重新有效；從沒載入過的 worker 仍放行。`deny`（opt-in）讓這種 worker 在首次載入成功前對所有請求回 503；`allow` 保留舊的清空行為。三種模式都照樣發 `federation: revoked-set missing`，`FederationGatewayRevokedSetMissing` 照樣觸發，告警摘要與 runbook 改為依 log 後半句判讀狀態。非法值在 render 時失敗。
