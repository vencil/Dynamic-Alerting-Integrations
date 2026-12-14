---
section: Added
topic: ci
issues: [4828]
created: 2026-12-14T00:08:59+00:00
---
- **da-portal 的 nginx 設定由映像自己的 nginx 載入（ci；[#4828](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4828)）**：PR 的 Component Docker Build 在建好 da-portal 映像後，用同一個映像跑 `nginx -t`，載入映像內的設定，以及 `helm template` 渲染出的 `helm/da-portal` ConfigMap（預設值與 `customData.enabled` 兩種，掛在 chart 掛的 `/etc/nginx/conf.d`）。先前只有測試裡的 nginx 模型讀這些設定；未知指令、寫錯位置的指令現在在 PR 就會被 nginx 本身擋下。本機可跑 `scripts/ops/portal_nginx_load_check.sh <image>`。
