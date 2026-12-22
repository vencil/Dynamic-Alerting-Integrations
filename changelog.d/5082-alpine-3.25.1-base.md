---
section: Security
topic: security-supply-chain
issues: [5081, 5082]
created: 2026-12-21T17:30:00+00:00
---
- **第三方映像與 alpine base 的例行更新（Renovate [#5081](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/5081)、[#5082](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/5082)）**：tenant-api 與 federation audit sidecar 的 base 從 `alpine:3.25.0` 升到 `alpine:3.25.1`；federation-gateway 的 Envoy 從 `distroless-v1.38.9` 升到 `distroless-v1.40.2`，victorialogs 的 vmauth、alpine/kubectl 升版，busybox 與 alpine/git 更新 digest。chart 版本：federation-gateway 0.12.4、federation-reconciler 0.4.3、victorialogs 0.7.7。
  ⚠️ threshold-exporter 的 `shardOwner` init container 改用 `alpine/kubectl:1.38.0`：kubectl 只支援 API server 前後一個 minor，因此支援的叢集版本變為 1.37–1.39。在 1.36 以下的叢集上，這個 init container 失敗時仍會 exit 0、不擋 pod，但 shard 的 owner 不會寫入（ADR-042），請改設 `shardOwner.image.tag` 與對應的 `digest`。
  ⚠️ 需自建 image 的 chart 要先 rebuild 並 push 再升級：federation-gateway 0.12.4 的 `auditLog.image.tag` 改為 `alpine3.25.1-1`；沒有新 tag 的 image，logrotate container 會 ImagePullBackOff。
