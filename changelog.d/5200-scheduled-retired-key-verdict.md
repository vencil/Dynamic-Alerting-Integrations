---
section: Fixed
topic: da-guard
issues: [5200]
created: 2026-12-25T23:53:24+00:00
---
- **退役鍵名寫有時段的 `disable` 時，鍵判決不再以內部錯誤結束（da-guard；[#5200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5200)）**：租戶用退役鍵名（例如 `mysql_cpu`）寫 `default`＋`overrides`、其中有 `disable` 時，`da-guard key-verdict` 會回 `internal: … has no keys entry`，`generate-routes --validate` 因此結束碼 1，訊息也看不出要改哪一行。現在判決與用現役鍵名寫時相同，那一列用檔案裡的寫法、帶來源檔，改名提示照舊。時段裡沒有 `disable` 的退役鍵名原本會多出一列沒有來源檔的現役鍵名，也一併修正。**可能新擋下的設定**：同一租戶兩個鍵名都寫、且現役鍵名那行有時段時，原本漏報沒被採用的退役鍵名，現在與純值一樣報 `unread`（`shadowed`，error），`--validate` 結束碼 1；刪掉退役鍵名那行即可。exporter 的 `/metrics` 不變。
