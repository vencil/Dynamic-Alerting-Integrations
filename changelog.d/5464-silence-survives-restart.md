---
section: Fixed
topic: alertmanager-routing
issues: [5464]
breaking: false
created: 2027-01-02T15:50:00+00:00
---
- **Alertmanager 重啟時，靜音中的租戶不再收到通知（k8s；[#5464](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5464)）**：重啟會清空告警，Prometheus 要一分多鐘才會全部重送，這段時間靜音與嚴重度去重都還沒恢復。參考部署加上 `--dispatch.start-delay=90s`（需要 Alertmanager 0.30 以上）。代價是每次重啟後的 90 秒內，新的告警也晚送。自備 Alertmanager 或用 Prometheus Operator 的，請照[部署步驟](docs/integration/byo-alertmanager-integration.md#3-部署並重新載入)自己加上。
