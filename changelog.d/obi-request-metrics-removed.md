---
section: Removed
topic: custom-alerts
issues: []
breaking: true
created: 2027-01-02T03:10:00+00:00
---
- **移除以 OBI（eBPF）量請求指標的試用功能**：拿掉「用 eBPF 看請求錯誤與延遲」指南，自訂告警也不再把 `obi_*` 當成平台抓的指標。沒有照那份指南部署的，不用動手。已經部署的，升級前先移除 `_custom_alerts` 裡用到 `obi_*` 的告警，再從 Prometheus 移除照指南加的規則群組（`obi-http-errors`，有 `obi-health` 也一起）與抓取 job 並重新載入 Prometheus，最後移除 OBI；只移除抓取 job 而留著 `obi-health`，`ObiNotMeasuring` 會一直響。沒移除的自訂告警升級後**不會報錯，但結果不能再信**，因為平台不再從 namespace 認出這些指標的租戶。要對 HTTP 錯誤率與延遲告警，改用應用自己的指標或 ingress 的指標。自備 Prometheus 的平台，抓取設定裡擋 `obi_` 的那一段留著無妨。
