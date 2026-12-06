---
section: Changed
topic: exporter
issues: [4535, 3544]
created: 2026-12-06T02:47:51+00:00
---
- **conf.d 檔的 decode 改用 parse-tree 判定時解析出的那份 document，不再從 bytes 重新解析（exporter／tenant-api／da-guard；[#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)）**：`ParseConfigFile`、`ParseTenantFile`、`DecodeTenantBody` 先問 parse-tree 能不能讀、再自己 `yaml.Unmarshal` 一次，同一個檔被 yaml.v3 解析兩次；現在判定時解析出的 node（`parsetree.JudgeDocument`）直接交給 decode。那份 node 與 `yaml.Unmarshal` 的逐欄位相同，由測試對 parse-tree 的語料鎖住，所以讀出的值不變；判定來自快取時照舊自己解析。產生器容器每筆租戶寫入的 da-guard 判定時間下降，輸出逐位元組不變。[#3544](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3544) 其餘的部分（各讀取端各自解碼、語意是否統一）不在這次範圍。
