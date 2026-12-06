---
section: Changed
topic: portal
issues: [4476]
created: 2026-12-05T12:08:04+00:00
---
- **設計 token ratchet 改為逐則比對，hex 不再把票號當色碼，px 規則涵蓋樣式表與 CSS 字串（[#4476](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4476)）**：`check_eslint_suppressions.py` 對改動過的檔逐則比對報告內容，同檔同規則換成另一個值即使計數不變也擋；規則放寬造成的上升，base 內容已有時只列說明。`da/no-hardcoded-hex` 只在樣式語境才把純數字的 `#123` 當色碼（Tailwind 方括號、CSS 函式引數、顏色屬性的值），JSX 文字與 JSX 連結屬性、markup `href` 的值不算；`da/no-hardcoded-px` 新增 `styles` 樣式表、同檔經名稱傳入 `style` 的物件、`px(12)` 與字串裡的 CSS 區塊。`scan_component_health.py` 的 `hex_colors_hardcoded` 改讀 suppressions，移除 `hex_colors_total` 欄位。
