---
section: Security
topic: da-tools
issues: [5382]
created: 2027-01-01T18:10:00+00:00
---
- **recipe-preview 的 promtool 改由本專案編譯（recipe-preview；[#5382](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5382)）**：版本仍與部署的 Prometheus 相同，但用已修補的 Go 與依賴編譯，原本豁免中的 5 個漏洞不再存在，豁免也一併移除。之後 Go 或依賴出修正版時可以直接重編，不用等 Prometheus 發版。da-tools 映像內含同一支 promtool，壓縮後約多 27 MB。
