---
section: Changed
topic: tests
issues: [4966]
created: 2026-12-18T16:48:36+00:00
---
- **`da-read` 與 `alertmanager-inhibit` 的 Go 測試整理（測試重構 PR-4；[#4966](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4966)）**：`da-read` 的 `alertmanager`／`prometheus` 兩個子命令測試改用同一個「寫暫存檔、跑子命令」與「取唯一文件」helper，不再各寫一份。`alertmanager-inhibit` 兩處註解寫死的 Alertmanager 版號（已落後 `go.mod` 的釘版）改為指向 `go.mod`，並照目前版本的 `inhibit.go` 改寫兩側互斥的描述。只動測試，產品行為不變。
