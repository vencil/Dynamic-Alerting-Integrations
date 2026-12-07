---
section: Changed
topic: tenant-api
issues: [4609]
created: 2026-12-06T23:24:54+00:00
---
- **⚠️ breaking：tenant-api 的租戶集合改用 threshold-exporter 讀到的那一份（tenant-api；[#4609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4609)）**：啟動時的帳本守衛、AccountID backfill、`state restore` 的預設 margin 與 orphan detector，原本把 conf.d 根目錄的每個檔名當成一個租戶，現在改成看租戶檔宣告了誰：子目錄裡的租戶、一檔多租戶都會算到，`team-a-pair.yaml` 這種名字不再拿到 AccountID。讀不出租戶的檔不會靜默消失：backfill 的回應列在新欄位 `unread`（宣告了、但不可能簽發 token 的 id——含長度超過 token 請求上限 128 的——列在 `skipped`）；orphan detector 那一輪不判孤兒，改記 `tenant_api_federation_orphan_unread_files`（空的租戶檔不宣告任何租戶，見 [#4633](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4633)）；預設 margin 會拒絕並點名這些檔（可改傳 `--account-id-margin`）；帳本守衛把它們與空的租戶檔都算成非空的 fleet，且只在帳本空白或不存在時才走 conf.d。
