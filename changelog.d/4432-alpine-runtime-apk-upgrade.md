---
section: Security
topic: security-supply-chain
issues: [4432]
created: 2026-12-06T15:50:11+00:00
---
- **tenant-api 與 federation audit sidecar 映像建置時先跑 `apk upgrade`（[#4432](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4432)）**：alpine 3.24.4 base 內建的 libcrypto3／libssl3（3.5.9-r0）與 busybox（1.37.0-r31）有已修復的 HIGH 漏洞，修補版已在 3.24 套件庫，但只跑 `apk add` 不會更新它們。兩個映像改為先 `apk upgrade`，與 da-tools、da-portal、recipe-preview 一致。
  ⚠️ 需自建 image 的 chart 要先 rebuild 並 push 再升級：federation-gateway 0.10.4 的 `auditLog.image.tag` 改為 `alpine3.24.4-2`；沒有新 tag 的 image，logrotate container 會 ImagePullBackOff。
