---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T04:52:27+00:00
---
- **租戶拉指標與查日誌的兩頁併成一頁，並補上英文版（[#5234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5234)）**：新頁是[租戶取回自己的指標與日誌](docs/integration/tenant-federation.md)，`tenant-log-query.md` 已移除，請更新書籤。token 改存成檔案、以 `credentials_file` 讀取，換 token 時不必重新載入 Prometheus。寫明 `container_*` 與 `kube_*` 指標讀不到，以及平台目前只能開放指標或日誌其中一種。平台端開通日誌的步驟移到日誌平台 runbook。
