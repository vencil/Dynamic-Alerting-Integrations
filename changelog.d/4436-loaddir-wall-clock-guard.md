---
section: Fixed
topic: exporter
issues: [4436]
created: 2026-12-02T00:05:08+00:00
---
- **exporter 測試不再以真實時鐘載入設定、卻在固定時點比對（exporter；[#4436](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4436)）**：延續 [#4411](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4411)，da-guard 與 `internal/guard` 共十處「`config.LoadDir` 載入、再以固定時點解析或比對」的測試與 helper，改用 `LoadDirAt` 等 `...At` 載入器在被比對的時點載入；`config_loaddir_differential_test.go` 的 scrape 一側也把 manager 時鐘固定在同一時點（原本 fixture 的 2999 到期日一過就永遠對不上）。新增 go/ast 守衛 `TestWallClockLoadIsNotComparedAtAFixedInstant`（同一版內已依 ADR-041 退役，見 [#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458) 的 Removed 條目）：函式命名了固定時點（`time.Date`／`Unix`／`Parse`、`clockwork.NewFakeClock*`、`time.Time` 參數、RFC 3339 或 `--at` 字面值、`...At` 呼叫、這些初始化的套件常數；`time` 依 import 名解析）卻以真實時鐘載入、經一層 helper 拿到真實時鐘的設定、或 scrape 一個沒設時鐘的 manager，就紅；註解與 YAML fixture 內容不算。`pkg/config` 約 27 個同形狀 helper，以及 package main 約 24 處以 `GetConfig()` 在固定時點讀真實時鐘 manager 的函式，是同一類，目前只靠時鐘撥到 2030 年的實測把關。只動測試，產品行為不變。
