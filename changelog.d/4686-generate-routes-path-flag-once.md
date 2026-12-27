---
section: Changed
topic: alertmanager-routing
issues: [4686]
breaking: true
created: 2026-12-12T09:47:00+08:00
---
- **⚠️ Breaking：`generate-routes` 的路徑旗標各只能給一次（[#4686](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4686)）**：`-o`／`--output`、`--base-config`、`--policy`、`--secret-mounts-out`、`--config-dir`、`--findings-json` 重複出現時，結束碼 `2`，stderr 點名該旗標。之前 argparse 只保留最後一個，第一個指名的檔案可能被 `--findings-json` 的文件蓋掉。另外：命令列解析失敗（usage error）時，`--findings-json` 不會寫到命令列上任何參數指名的檔案，不論旗標怎麼拼，拼錯的旗標名稱也算；輸出旗標的 `-`（`-o -`、`-o-`、`--output=-`）仍視為 stdout。`--config-dir` 誤指一般檔案時也不會被蓋掉。
