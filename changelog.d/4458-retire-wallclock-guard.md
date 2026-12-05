---
section: Removed
topic: exporter
issues: [4458]
created: 2026-12-05T23:12:51+00:00
---
- **退役 go/ast 守衛 `TestWallClockLoadIsNotComparedAtAFixedInstant`（exporter 測試；[#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)）**：它以語法形狀猜「固定時點＋真實時鐘載入」的時間炸彈，有多種漏報。`pkg/config` 已不讀真實時鐘（時點必填、forbidigo 禁 `time.Now`），每週的時鐘位移測試（往後 398 天與 2080-06-01）也已在 main 首次通過，依 ADR-041 刪除守衛。⚠️ 位移測試抓不到兩個到期之間的窗口，也抓不到 2083-12-31 之後才到期的 fixture；這兩種形狀刪除後沒有機械把關。只動測試，產品行為不變。
