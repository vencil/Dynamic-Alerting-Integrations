---
section: Added
topic: federation
issues: [5276]
created: 2026-12-27T12:00:00+08:00
---
- **可以同時對租戶開放指標與日誌（helm、rule-packs；federation-gateway chart 0.14.0；[#5276](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5276)）**：以前 gateway 的物件名稱固定，同一個 namespace 只裝得下一份，指標與日誌要擇一。現在第二份設 `fullnameOverride: federation-gateway-logs` 就能裝在一起，共用同一份撤銷清單，撤銷一次兩邊都生效；名稱必須以 `federation-gateway-` 開頭。步驟見 [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/federation-gateway/README.md)。既有安裝升級不改名。⚠️ `FederationRejectionRateAnomaly` 與 `FederationGatewayBackendErrors` 改為每個 gateway 各自判斷，多一個 `job` 標籤（Service 名稱）；`FederationAuditPipelineSilent` 在任何一份的 pod 還在、但超過 10 分鐘抓不到時就會響，並帶 `namespace` 與 `job`。`emergencyGlobalBlock` 只擋所在的那一份，兩份都裝時要各設一次。自己寫抓取設定的，`job` 要等於 Service 名稱，否則會誤報；告警內文有列這項檢查。
