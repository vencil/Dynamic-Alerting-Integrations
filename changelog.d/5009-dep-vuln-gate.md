---
section: Added
topic: ci
issues: [5009]
created: 2026-12-19T12:40:00+00:00
---
- **PR 改到依賴清單時，擋下可修的 HIGH／CRITICAL 已知漏洞（[#5009](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5009)）**：`ci.yml` 新增 `Dependency Vulnerability Gate`，只掃這次改到的 `go.mod`／`go.sum`、`package-lock.json`／`package.json` 與 pip 釘版（哪些檔算清單以 `scan_dep_manifests.py` 的 `MANIFESTS` 為準），篩選條件與發版閘門共用 `SCAN_FILTER`（CRITICAL、HIGH，只算有修正版本的）。沒動到清單的 PR 不安裝 Trivy、直接通過。它已登記為必要檢查（`pending`），合進 main 回報過一次後由 owner 在 branch protection 加上。每晚的依賴掃描仍列出所有嚴重度。
