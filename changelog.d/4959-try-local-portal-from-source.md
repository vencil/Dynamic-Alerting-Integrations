---
section: Changed
topic: try-local
issues: [4959]
breaking: false
created: 2026-12-26T07:00:00+00:00
---
- **try-local 的 portal 改從原始碼建，入口合併到 `:8080`（⚠️ breaking；[#4959](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4959)）**：畫面與這份 checkout 的文件一致，照 README 改閾值就會多一個 git commit（原本產生器容器讀不到租戶 schema、tenant-api 也沒有設定檔的寫入權限，每次儲存都失敗；smoke 現在會真的存一次，也會開始並結束一次維護）。portal 與 API 都由 oauth2-proxy 提供，和正式部署的 chart 相同；`:8081`、`EXPOSE_PORTAL_PORT`、`PORTAL_TAG`、`TENANT_API_TAG` 已移除。只跑 Tenant Manager 用 `docker compose up oauth2-proxy`。
