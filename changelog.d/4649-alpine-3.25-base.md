---
section: Security
topic: security-supply-chain
issues: [4649]
created: 2026-12-12T01:41:24+00:00
---
- **tenant-api 與 federation audit sidecar 的 base 升到 alpine 3.25.0（Renovate [#4649](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/4649)）**：兩個映像的 runtime base 從 `alpine:3.24.4` 升到 `alpine:3.25.0`，da-portal 建置階段的 node 映像同步更新 digest。`alpine:3.25.0` 以 trivy 掃描無可修復的 HIGH／CRITICAL；3.25 套件庫在 amd64 與 arm64 都有 logrotate 3.22.0-r0。
  ⚠️ 需自建 image 的 chart 要先 rebuild 並 push 再升級：federation-gateway 0.11.1 的 `auditLog.image.tag` 改為 `alpine3.25.0-1`；沒有新 tag 的 image，logrotate container 會 ImagePullBackOff。
