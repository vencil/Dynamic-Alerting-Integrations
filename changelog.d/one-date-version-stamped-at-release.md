---
section: Changed
topic: release
issues: []
breaking: true
created: 2026-12-27T12:00:00+00:00
---
- **⚠️ 版號改成日期 `YYYY.M.N`，5 個映像與 4 個 chart 每次一起發布、共用同一個版號（[ADR-504](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/adr/504-releases-share-one-date-version-that-is-stamped-at-build-time.md)）**：版號只表示先後，不表示相容性；不相容的變更看發布說明。`threshold-exporter`、`da-portal`、`tenant-api`、`rule-packs` 四個 chart 只支援從 `oci://ghcr.io/vencil/charts/` 安裝，不再支援從 git checkout 安裝：原始碼裡的版號是佔位的 `0.0.0-dev`，對應的映像不存在。從原始碼建的入口網站（例如 try-local）產生的指令也帶這個佔位版號，畫面會提示換成已發布的版號。
