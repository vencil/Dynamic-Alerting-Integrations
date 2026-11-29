---
section: Changed
topic: portal
issues: [4372]
created: 2026-11-29T12:00:00+00:00
---
- **Tailwind CDN 釘到 3.4.17，e2e 改為檢查 `dark:` 的實際行為（portal；[#4372](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4372)）**：jsx-loader 的 CDN 網址與 `make vendor-download` 下載的離線檔改用同一個釘版網址，版號只寫在 loader 一處（vendor 腳本從 loader 讀，新增 `--print-urls`；`test_toolchain_pin_parity.py` 守其他檔不得出現別的版號）。e2e 改為檢查行為：作業系統深色、主題選 Light 時注入的 `dark:bg-black` 不得變黑；`theme-single-track.spec.ts` 與各工具的 smoke 檢查只要看到 Tailwind 產生帶 `:not(*)` 的規則（代表有 `dark:` class 到了頁面）就失敗並列出選擇器，Tailwind 沒產生任何 CSS 時也失敗。ADR-015 第 4 條、已知限制與替代方案同步改寫。
