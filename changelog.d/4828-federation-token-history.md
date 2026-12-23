---
section: Added
topic: tenant-api
issues: [4828]
created: 2026-12-14T00:30:00+00:00
---
- **已結束 federation token 的歷史（tenant-api；[#4828](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4828)）**：撤銷與過期的 token 另記在 `tenant-federation-history` ConfigMap（chart 預先建立、`helm.sh/resource-policy: keep`、與 token store 同 namespace，沿用同一個 Role），新端點 `GET /api/v1/federation/tokens/history?tenant_id=<id>` 以結束時間新到舊列出，權限同列出 token（該租戶 admin），回應一律帶 `best_effort: true`。預設保留 7 天、已撤銷與已過期各最多 500 筆（`federation.history.*` 可調），不存說明文字。記錄在撤銷／清理寫入成功之後、有逾時（不超過 `--write-timeout` 的四分之一），不影響撤銷與簽發：失敗或逾時記警告與 `tenant_api_federation_token_history_write_errors_total`；ConfigMap 不存在或沒有權限時改計 `tenant_api_federation_token_history_writes_skipped_total`、端點回 503，tenant-api 照常啟動。整份歷史會裁到 ConfigMap 容得下的大小，先裁最舊的過期紀錄。這份歷史與撤銷集同一個寫入者，不是撤銷的證據，見 [ADR-406](docs/adr/406-detecting-a-silently-undone-federation-token-revocation.md)。
