---
section: Fixed
topic: da-tools
issues: [5418]
breaking: false
created: 2027-01-02T02:00:00+00:00
---
- **`generate-routes` 不再放行 Alertmanager 載入不了的 `"null"`（da-tools；[#5418](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5418)）**：Alertmanager 設定的網址、正規表示式這類非文字欄位寫成帶引號的 `"null"` 或 `"~"` 時（例如 `match_re: {tenant: "null"}`），部署版 Alertmanager 會啟動失敗，工具卻判定可用並寫出檔案。現在會拒收，指出行號與欄位，不寫檔，`validate-config` 也不再要人另跑一次才看得到原因；被 YAML 合併鍵（`<<`）或後面的鍵覆蓋掉的值也算。收件者名稱、密碼這類文字欄位照常接受；要表示「沒有值」就不加引號，或拿掉該鍵。
