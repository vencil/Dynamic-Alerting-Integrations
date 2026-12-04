---
section: Fixed
topic: tenant-api
issues: [4164]
created: 2026-11-22T07:11:31+00:00
---
- **`tenant-api state show/restore --from <目錄>` 讀得到 ConfigMap 掛載（tenant-api；[#4164](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4164)）**：ConfigMap volume 的每個 key 都是指向 `..data` 的 symlink，先前 `--from` 把它們當成沒有紀錄的目錄略過；現在照一般檔讀入。
