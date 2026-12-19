---
section: Fixed
topic: tenant-api
issues: [5000]
created: 2026-12-19T10:04:14+00:00
---
- **tenant-api 權限拒絕回應的 `help` 連結與映像的來源 label 改指向現行 repo（tenant-api；[#5000](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5000)）**：403 回應裡的 `help` 欄位原本指向已改名的舊 repo 路徑，映像的 `org.opencontainers.image.source` 也是舊名（GHCR 靠它把 package 連回 repo）。兩者都改成 `vencil/Dynamic-Alerting-Integrations`；repo 名稱守衛同時改為也掃 Go 原始碼與 Dockerfile。
