---
section: Security
topic: da-tools
issues: []
created: 2026-12-12T11:22:01+00:00
---
- **`test-notification --json` 不再印出 receiver URL 憑證（da-tools）**：`url`／`api_url`／`webhook_url` 是憑證欄位（Slack、Teams webhook 的路徑本身就是 token，與 tenant-api 遮罩、config-diff 報告同一份 `_lib_redact` 規則），先前 `--json` 的 `url_tested` 原樣印出整串。現在只留 scheme、主機與 port，其餘印成 `<redacted>`（例如 `https://hooks.slack.com/<redacted>`）；`detail` 引用到的 receiver 憑證值（例如 port 檢查的訊息會帶整串 URL）在 JSON 與文字輸出都遮掉。讀 `url_tested` 全文的腳本改看主機即可；曾把 `--json` 輸出存進 CI log 的，請視為已外洩並輪替那些 webhook。
