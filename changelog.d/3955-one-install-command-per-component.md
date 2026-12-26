---
section: Changed
topic: docs
issues: [3955]
created: 2026-12-26T09:30:00+00:00
---
- **threshold-exporter 與 tenant-api 的安裝指令各只留一份（[#3955](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3955)）**：兩份 README 的 `helm` 範例沒有釘 `--version`，照抄會裝到 registry 當下最新的 chart。threshold-exporter 看 `components/threshold-exporter/README.md` §6（版號在發版時更新），tenant-api 看平台工程師指南；`helm/threshold-exporter/README.md` 與 `components/tenant-api/README.md` 改成連結。
