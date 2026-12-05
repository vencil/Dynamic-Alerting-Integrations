---
section: Changed
topic: rule-packs
issues: [4533]
created: 2026-12-05T11:49:21+00:00
---
- **threshold-exporter 的 metric 名單改從 Go 原始碼推出（tools、tests；[#4533](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4533)）**：`generate_rule_pack_split` 判斷「中央規則可讀的平台設定序列」時，不再用手抄的四個名字加 `user_` 前綴，而是讀 `metric_labels.json`（由 `da-guard metric-labels` 從 Go 產生、pre-commit 守 drift）中 threshold-exporter 宣告且帶 `tenant` label 的 family：新增 family 不必再改清單，打錯字的 `user_*` 也不再被前綴放行。scrape 可達性測試的 threshold-exporter 名單同樣改為推導，並加上雙向檢查：原始碼宣告的 family 都要路由到該 chart，路由到 threshold-exporter 的序列都要在原始碼裡；`threshold_exporter_config_info` 因此補上路由。⚠️ 名單既然被當成「exporter 送出的完整序列」，`da-guard metric-labels --reader client-golang` 改為讀不到名字就報錯（exit 2）：metric 名稱必須是 `prometheus.NewDesc` / `New<Kind>[Vec]` 呼叫裡的字串常值，其他寫法（const、`fmt.Sprintf`、字串相接、helper 參數、Opts 變數、設了 `Namespace`/`Subsystem`、加名稱前綴的 wrapper、`promauto`）會讓產生器以錯誤結束，不再默默漏列。
