---
section: Fixed
topic: exporter
issues: [4436]
created: 2026-12-02T00:05:08+00:00
---
- **exporter 測試不再以真實時鐘載入設定、卻在固定時點比對（exporter；[#4436](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4436)）**：延續 [#4411](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4411)，da-guard 與 `internal/guard` 共十處「`config.LoadDir` 載入、再以固定時點解析或比對」的測試與 helper，改用 `LoadDirAt` 等 `...At` 載入器在被比對的時點載入；`config_loaddir_differential_test.go` 的 scrape 一側也把 manager 時鐘固定在同一時點（原本 fixture 的 2999 到期日一過就永遠對不上）。同類寫法（固定時點卻以真實時鐘載入，或 scrape 沒設時鐘的 manager）改由每週時鐘位移測試事後把關（[#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)）；⚠️ 兩個到期之間的窗口它不一定抓得到（只有某次週跑的位移時點落在窗口內才會紅），2083-12-31 之後才到期的 fixture 則一定抓不到；這兩種在 PR 上沒有任何機械檢查。只動測試，產品行為不變。
