---
section: Changed
topic: portal
issues: [4425]
created: 2026-12-01T23:55:00+00:00
---
- **portal「網路請求只經 `apiFetch`」檢查的範圍改由實際打包的檔決定（[#4425](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4425)）**：`tools/portal/tests/network-calls-only-in-api-fetch.test.ts` 不再只掃 `src/`、`entries/`，改掃 `node build.mjs --inputs`（esbuild metafile）列出的每個被打包檔，所以 `src/` 以外的目錄、`.mjs`／`.cjs`／`.mts`／`.cts`、經 symlink 引入的檔也在範圍內。排除規則明列：`tools/portal/node_modules/`、JSON、已知的 `lucide-virtual:` 虛擬模組；沒有規則涵蓋的 input 一律判紅，包括磁碟上不存在的 key（import 帶 `?`／`#` 後綴，例如 `./q.js?.json`，或 `data:` URL）與內容不是 JSON 的 `.json`。取不到 inputs（build 失敗）時測試紅，不會掃空集合而綠。取得 inputs 的 helper 與色票 lint 的 parity 測試共用（`tools/portal/tests/helpers/bundle-inputs.ts`）。
