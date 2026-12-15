---
section: Changed
topic: da-tools
issues: [4764]
created: 2026-12-12T19:10:00+00:00
---
- **`batch-diagnose`、`threshold-recommend`、`threshold-govern` 改為批次讀取（da-tools）**：`batch-diagnose` 整棵 conf.d 只交給 da-guard 解析一次，四個 Prometheus 查詢各送一次、依列上的 `tenant` 標籤分給各租戶；MariaDB Pod 改用一次 `kubectl get pods -A -l app=mariadb` 列出，沒有跨 namespace 權限時自動退回逐 namespace 讀取。`threshold-recommend`／`threshold-govern` 每個 observed series 先以 `count_over_time` 取得各租戶樣本數，再把租戶合成 `tenant=~"…"` 範圍查詢，每批不超過 100 萬個樣本、查詢字串編碼後不超過 6000 bytes；百分位仍在 client 端計算。預檢或批次查詢回了錯誤時退回逐租戶查詢，報告、`--json` 與退出碼與逐租戶查詢相同。⚠️ 例外：任何一次查詢收不到回應或回 5xx 後，其餘 key 不再送查詢，報為未量測（`query error: not asked: Prometheus stopped answering earlier in this run (…)`），run 以 rc 2 結束，不再讓每個 key 各等一次逾時。只指定一個租戶時一樣適用這個例外。
