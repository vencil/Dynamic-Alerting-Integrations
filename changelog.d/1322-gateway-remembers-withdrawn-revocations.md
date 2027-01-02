---
section: Security
topic: federation
issues: [1322]
breaking: false
created: 2027-01-02T01:36:25+00:00
---
- **撤銷被偷偷移除後，gateway 繼續拒絕那個 token（federation；[#1322](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1322)）**：有人直接改 ConfigMap 移除一筆還沒到期的撤銷時，載入過它的 gateway worker 仍回 403，token 被使用時觸發新的 critical 告警 `FederationGatewayRevocationWithdrawn`。原本短於一輪對帳（5 分鐘）的撤回完全看不到。
  - 沒載入過那筆撤銷的 worker 仍會放行；gateway 重啟後這份記憶消失。
  - 直接改 ConfigMap 誤加的撤銷，移除後那個 token 仍被拒到到期，或到 gateway 全部重啟為止。
  - `helm/federation-gateway`（0.15.0）、`helm/federation-reconciler` 的映像與規則包要一起升級，告警才會響。
