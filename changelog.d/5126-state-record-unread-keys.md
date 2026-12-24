---
section: Fixed
topic: tenant-api
issues: [5126]
created: 2026-12-24T18:40:00+00:00
---
- **狀態紀錄裡沒有欄位對應的鍵會記 WARN，不再靜默忽略（tenant-api；[#5126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5126)）**：群組、saved view、聯邦白名單、租戶聯邦子集與帳號帳本裡拼錯的鍵（例如 `grops:`）以前讀成空的集合，沒有任何提示。現在解析時記一行 WARN，寫明是哪份紀錄、哪些鍵；紀錄仍照常讀取，不拒收。群組、saved view 與白名單只在內容變動時解析；聯邦子集與帳號帳本每次讀取都解析，修好之前會重複出現。另外，JSON 巢狀超過 10000 層的錯誤，路徑與訊息不再隨編譯用的 Go 版本而不同。
