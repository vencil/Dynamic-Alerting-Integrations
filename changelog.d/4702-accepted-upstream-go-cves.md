---
section: Security
topic: supply-chain
issues: [4702]
created: 2026-12-29T13:15:00+00:00
---
- **已知風險：內建的 amtool 與 promtool 帶有 5 個上游還沒修的漏洞（da-tools、recipe-preview、release；[#4702](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4702)）**：CVE-2026-97044、CVE-2026-97048、CVE-2026-97049、CVE-2026-97050、CVE-2026-97053 在 Go 標準函式庫（前一個也在 `golang.org/x/net`），Alertmanager v0.35.1 與 Prometheus v3.17.0 都用 go1.27.4 建置，修正在 go1.27.5，上游還沒有新版。平台只用這兩支程式讀本機檔案，不連網；**自己拿映像裡的 amtool 或 promtool 去連 Alertmanager、Prometheus 或代理伺服器的人會受影響**，請改用自己控管的版本，或只連信任的對象。發布閘門對這兩支程式的這 5 筆設了到 2027-02-12 的豁免，同一個 CVE 出現在映像內其他程式仍會擋下發布；上游出新版就升級並移除豁免。
