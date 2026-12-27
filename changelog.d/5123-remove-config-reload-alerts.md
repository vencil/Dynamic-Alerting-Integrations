---
section: Removed
topic: rule-packs
issues: [5123]
breaking: true
created: 2026-12-24T00:00:00+00:00
---
- **⚠️ breaking：移除 `ConfigBlastRadiusHighImpact`、`ConfigDefaultsShadowedSurge`、`ConfigReloadStuck`（[#5123](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5123)）**：三條看的指標只在就地重載時累計，用 chart 部署（重啟 pod 換設定）時不會響；就地重載時也不可靠——一次影響超過 500 個租戶的變更不響、shadowed 算的是租戶數而非變更次數、第一次重載就卡住時不響。變更的影響範圍改在 PR 上看（`da-tools init` 產生的管線會貼影響範圍報告），重載失敗由 `ConfigReloadFailing` 與 `ConfigScanFailing` 告警；重載卡住而沒有回報失敗的情況沒有告警。指標都保留。Alertmanager 裡指名這三條的路由、silence 與 inhibit 規則請移除。
