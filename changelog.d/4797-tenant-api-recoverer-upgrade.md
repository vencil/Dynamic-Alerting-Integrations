---
section: Fixed
topic: tenant-api
issues: [4797]
created: 2026-12-13T14:25:00+00:00
---
- **tenant-api：帶 `Connection: Upgrade` 的請求 panic 時也回 500 錯誤信封（[#4797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4797)）**：Recoverer 原本對 `Connection` 恰為 `Upgrade` 的請求在 panic 後什麼都不寫，客戶端拿到 200 空 body（`upgrade`、`keep-alive, Upgrade` 卻拿到 500 信封）。tenant-api 沒有任何 Upgrade 路由，這個分支已刪除，所有寫出前的 panic 一律回 500 `INTERNAL_ERROR` 信封。`http_exits.go` 的 forbidigo 整檔豁免一併收窄為唯一一處讀回應標頭的行，之後該檔再讀請求標頭會被 lint 擋下。
