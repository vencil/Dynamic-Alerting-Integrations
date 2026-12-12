---
section: Changed
topic: threshold-exporter
issues: [4723]
created: 2026-12-12T10:23:44+00:00
---
- **⚠️ breaking：da-guard 的 JSON 輸入改由 `pkg/strictjson` 判讀，與 tenant-api 的請求本文同一份（threshold-exporter；[#4723](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4723)）**：`write --input`、`parse-tree --inputs`／`--names`、`threshold-values`、`key-spellings`、`confd-encode`、`confd-decode --keys` 原本各有一份手寫的判讀，其中一份是欄位清單的手抄副本；現在一律走 strictjson，刪掉五份重複。同名鍵出現兩次、不是欄位的鍵（含只差大小寫）、值之後還有資料、不是 UTF-8 的位元組、沒有成對的代理跳脫，一律結束碼 2。以前有幾個入口收下其中幾種，結束碼 0：`parse-tree --inputs` 對重複的 `path` 取最後一個值、把 `PATH` 對上 `path`，它與 `threshold-values` 把不是 UTF-8 的位元組和孤立代理讀成 U+FFFD；`parse-tree --names` 把頂層 `null` 當成沒有名稱；`confd-encode`、`confd-decode --keys` 只讀第一個值、把 `null` 當成空陣列。現在都拒收。Python 工具送出的輸入不受影響。strictjson 對未知鍵的說明從 `not a field of this request` 改成 `not a field here`，並列出可用欄位，tenant-api 的 400 訊息也一樣。golangci forbidigo 擋下 `cmd/da-guard` 直接用 `json.Unmarshal`／`json.NewDecoder`。
