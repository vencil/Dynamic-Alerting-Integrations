---
section: Changed
topic: portal
issues: [4372]
created: 2026-11-29T12:00:00+00:00
---
- **jsx-loader 讓 Tailwind 的 `dark:` 完全不產生作用，Tailwind CDN 釘到 3.4.17（portal；[#4372](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4372)）**：loader 把 `darkMode` 設成永遠不成立的 variant（`['variant', '&:not(*)']`），漏過 `jsx-no-dark-variant` hook 的 `dark:` 不再在作業系統是深色、主題選 Light 時跟著作業系統變色。CDN 網址與 `make vendor-download` 下載的離線檔改用同一個釘版網址（vendor 腳本從 loader 讀，新增 `--print-urls`）。e2e 改為檢查行為：注入的 `dark:bg-black` 不得變黑，且 `theme-single-track.spec.ts` 與各工具的 smoke 檢查只要看到 Tailwind 產生帶 `:not(*)` 的規則就失敗，並列出選擇器。ADR-015 第 4 條與已知限制同步改寫。
