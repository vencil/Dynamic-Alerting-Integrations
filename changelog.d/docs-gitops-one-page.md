---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-26T16:10:00+00:00
---
- **GitOps 的兩份指南合成一頁**：`scenarios/gitops-ci-integration` 併入 `integration/gitops-deployment`，改成照順序做的四步（產生檔案、檢查 PR、部署、確認生效）；舊網址留一頁轉址，因為已發出的 `da-tools init` 會印它，新版的 `da-tools init`、`scaffold` 與產生的 pipeline 改印新網址。修正照做會失敗的內容：Argo CD 與 Flux 範例原本只同步切片、沒有把切片清單交給 chart，新設定不會生效，現在兩種都有完整範例；既有 `conf.d/` 上執行 init 的說明改成實際行為（同名檔存在就拒絕，`--force` 會覆蓋）；移除會就地熱重載的舊說法與映像裡沒有的 `assemble_config_dir` 用法；另註明產生的 pipeline 不部署 Alertmanager 路由。
