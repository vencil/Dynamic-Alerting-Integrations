---
section: Security
topic: images
issues: []
breaking: false
created: 2027-01-01T16:40:00+08:00
---
- **da-tools 映像的 `amtool` 與 recipe-preview 映像的 `promtool` 改用修好漏洞的 Go 重編**：上游 Alertmanager 0.35.1 與 Prometheus 3.17.0 的官方執行檔帶有 6 個高風險 CVE，還沒有修好的正式版。這兩支以同一版原始碼重編，行為不變，`--version` 的 branch 顯示 `rebuilt`。部署的 Alertmanager 與 Prometheus 伺服器仍是官方映像，不在這次修正內。上游出修正版後會換回官方執行檔。
