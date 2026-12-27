---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-26T16:59:51+00:00
---
- **自帶 Alertmanager 的說明拆成三頁，並補上漏掉的步驟（docs）**：`byo-alertmanager-integration` 只講怎麼接上；怎麼寫 `_routing`、收件者與憑證移到新頁 `notification-routing`；平台自己的告警併入 `alerting-plane-self-liveness`，合成探測頁也併進去，`docs/integration/synthetic-probe-interop.md` 刪除，舊網址會 404。補上舊頁沒寫的一步：靜音模式的三條抑制規則要自己放進 Alertmanager 設定，否則靜音不會擋下通知。更正：沒部署聯邦時，`FederationRevocationReconcileStale` 與 `FederationAuditPipelineSilent` 不會一直響。`generate-routes` 在 root 收件者沒有整合時印的 WARN 改指新位置。
