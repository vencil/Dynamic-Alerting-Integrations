---
section: Fixed
topic: da-tools
issues: [4618]
created: 2026-12-06T23:22:03+00:00
---
- **threshold-recommend 與 baseline-discovery 把「樣本全是 NaN／±Inf」與「沒有序列」分開說（tools；[#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)）**：先前兩者報告相同（`no data points found`／「無有效資料」），讀者分不出是 observed-map 指錯，還是序列在、值卻不是數字（是 NaN 時，告警在那段時間不會響）。threshold-recommend：全是非有限值的 key 改報 `only non-finite samples (NaN / ±Inf) in the lookback window …; manual review`，標 `force_manual`，`threshold-govern` 列進人工審查段；逐叢集的 `clusters[].reason` 同樣改名，這種叢集仍不擋 key，但每個叢集都沒有有限樣本時 key 進人工審查。baseline-discovery：stdout 與摘要 CSV 的 `note` 寫出幾個點是 NaN／±Inf，bounded 指標不再把原因推給「沒設 limit」。結束碼不變。
