---
section: Fixed
topic: helm
issues: [5276]
created: 2026-12-27T13:40:00+00:00
---
- **tenant-api chart 裝在真的節點上起不來，已修正（helm；[#5276](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5276)）**：`/conf.d` 的根目錄屬於 root，git 以 dubious ownership 拒絕操作。會用到 git 的容器現在把 `/conf.d` 標為 `safe.directory`，不用改 values。平台日誌與計費 runbook 的 LogsQL 指令也補上時間範圍；沒帶的話日誌庫回 400。
