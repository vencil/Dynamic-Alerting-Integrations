---
section: Security
topic: portal
issues: [4881]
created: 2026-12-16T18:00:00+00:00
---
- **portal 的 CSP 補上 `base-uri 'none'` 與 `form-action 'self'`（[#4881](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4881)）**：這兩個指令與 `frame-ancestors` 一樣不會落回 `default-src`，先前沒寫等於不設限：一次 HTML 注入就能插入 `<base href>`，把頁面上相對路徑的連結與表單目標改指到別的來源（腳本與 fetch 另有 `script-src`／`connect-src 'self'` 擋著），表單也可以直接送往任何來源。portal 沒有用到 `<base>`，表單都是 `onSubmit` 處理，所以不影響現有功能。三份部署（da-portal 映像、da-portal chart、tenant-api chart 的 portal 容器）共用同一段設定，一起生效。`tests/shared/test_portal_third_party_origins.py` 現在要求每頁的 CSP 都寫出這三個指令（少一個就失敗），且 `base-uri` 只接受 `'none'`（或規格上與它等價的空值）。
