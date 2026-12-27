---
section: Changed
topic: docs
issues: []
created: 2026-12-27T01:24:47+00:00
---

- **Helm chart 的參數表改由程式產生，README 改寫成中英兩份**：每個 chart 目錄新增 `VALUES.md`，列出全部參數、預設值與說明，由 `values.yaml` 的註解產生（`make chart-values`，pre-commit 檢查同步）。README 只留用途、安裝、常改的參數與限制；新增 [`helm/` 總覽](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/README.md) 與 `tenant-api`、`federation-reconciler`、`mariadb-instance` 三份原本缺少的 README。chart 套件不再包含 `*.md`，`helm show readme` 不再有內容，請改看 repo。參數與 template 都沒有改變。
