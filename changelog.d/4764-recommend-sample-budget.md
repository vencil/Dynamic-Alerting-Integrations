---
section: Changed
topic: tools
issues: [4764]
created: 2026-12-15T00:20:00+00:00
---
- **`threshold-recommend`／`threshold-govern` 的批次改以樣本數為上限，Prometheus 不回應時整個 run 停止查詢**：每個 observed series 先送一次 `sum by (tenant) (count_over_time(…))` 取得各租戶的樣本數，再依序把租戶打包成批，每批不超過 100 萬個樣本（client 端解析實測約 340 MB 峰值、1.6 秒；原本固定 25 個租戶一批，在 15s 錄製間隔下一批可達 4M 樣本、約 1.3 GB），查詢字串編碼後也不超過 6000 bytes（常見前置 proxy 的請求列上限是 8 KiB）。樣本數查詢失敗時，該 series 改成逐租戶查詢。⚠️ 任何一次查詢收不到回應（逾時、連線失敗）或回 5xx 後，其餘 key 不再送查詢，直接報為未量測（`query error: not asked: Prometheus stopped answering earlier in this run (…)`），run 以 rc 2 結束，不再讓每個 key 各等一次 30 秒逾時；4xx 等「有回應的錯誤」照舊只影響該次查詢。
