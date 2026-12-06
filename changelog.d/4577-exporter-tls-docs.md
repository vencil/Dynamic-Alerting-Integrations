---
section: Fixed
topic: docs
issues: [4577]
created: 2026-12-06T08:30:00+00:00
---
- **平台工程師指南不再教 threshold-exporter 不存在的 TLS 旗標（docs；[#4577](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4577)）**：`for-platform-engineers`（中英）原本教 `--tls-cert-file`／`--tls-key-file` 與用 `scheme: https` 抓 exporter；照做的結果是 exporter 因未知旗標起不來，或 `up` 為 0。改寫為如實的指引：exporter 只講 HTTP、端點不需認證；叢集內以 chart 的 NetworkPolicy（`allowExternal: false`）限制來源，需要傳輸加密則用 service mesh 的 mTLS。Alertmanager 對 webhook 的 client TLS 說明保留。
