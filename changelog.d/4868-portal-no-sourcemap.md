---
section: Changed
topic: portal
issues: [4868]
created: 2026-12-16T09:20:00+08:00
---
- **portal 出貨的 build 不再附 source map（portal；[#4868](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4868)）**：`npm run build`（`make portal-build`；da-portal 映像與 Pages 部署用的那次 build）不再寫 `*.js.map`，bundle 也不再帶 `sourceMappingURL`；之前 map 會隨映像與 Pages 一起公開，等於把 portal 原始碼與註解原樣送出。開發時的 `make portal-build-watch` 照舊產生 map；要除錯已出貨的版本，從該版 tag 跑 `node build.mjs --sourcemap` 另產 map。CI 的 Portal Tests 在 build 後檢查產物裡沒有任何 map。
