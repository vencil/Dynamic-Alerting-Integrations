---
section: Added
topic: tenant-api
issues: [1322]
breaking: false
created: 2027-01-02T01:36:25+00:00
---
- **已撤銷的聯邦 token 之後還被放行，現在會告警（federation-reconciler、平台規則包；[#1322](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1322)）**：對帳程式每輪多查一次 gateway 的存取日誌，撤銷該生效之後仍有請求被轉送，就觸發新的 critical 告警 `FederationRevokedTokenAccepted`。撤銷被移除、用完、再放回去這種兩輪之間看不到的情形，現在留得下痕跡。
  - 只發現，不阻擋。寬限是 `projectionGraceSeconds` 加 `skewMarginSeconds`，預設共 5 分鐘。
  - 要同時更新規則包與 reconciler 映像才會作用；gateway 不用升級，也沒有新的 values。
