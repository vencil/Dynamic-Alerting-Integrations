---
section: Added
topic: ci
issues: [4458]
created: 2026-12-05T13:27:38+00:00
---
- **每週以「未來時鐘」跑全部 Go 測試（ci；[#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)）**：新 workflow `weekly-clock-shift.yaml` 以 `scripts/ops/go_clock_shift.py` 複製 Go 工具鏈、把 `time.Now()` 往後推（矩陣 `+398d` 與 `2080-06-01`），對 repo 追蹤的每個 `go.mod`（執行時推出，不手寫清單）跑 `go test -count=1 -timeout 60m ./...`，任一 module 紅即紅。fixture 寫死的日期被真實時間走過的「時間炸彈」因此提前浮現。patch 錨點找不到時腳本 fail-closed，跑測試前另有 probe 確認時鐘真的位移了。已知限制：檔案 mtime 仍是真實時間；上限約 2083 年（httptest 內建憑證）；tenant-api 的 Python 端不在範圍。
