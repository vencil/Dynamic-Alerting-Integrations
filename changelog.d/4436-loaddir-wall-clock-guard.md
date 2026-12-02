---
section: Fixed
topic: exporter
issues: [4436]
created: 2026-12-02T00:05:08+00:00
---
- **exporter 測試不再以真實時鐘載入設定、卻在固定時點比對（exporter；[#4436](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4436)）**：延續 [#4411](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4411)，九個以 `config.LoadDir` 載入、再以固定時點解析或比對的 helper，改用 `LoadDirAt` 等 `...At` 載入器，以被比對的時點載入；`config_loaddir_differential_test.go` 的 scrape 一側也把 manager 時鐘固定在同一時點（原本會在 fixture 的 2999 到期日之後永遠對不上）。新增 go/ast 守衛 `TestWallClockLoadIsNotComparedAtAFixedInstant`：同一函式裡出現真實時鐘載入器與固定時點（`time.Date`、RFC 3339 字面值、`--at`、`...At` 呼叫、以這些初始化的套件層常數）就紅，註解與 YAML fixture 內容不算；例外須在 allowlist 附理由。`pkg/config` 自身的測試不在守衛範圍內。只動測試，產品行為不變。
