---
section: Fixed
topic: portal
issues: [4531]
created: 2026-12-05T11:43:29+00:00
---
- **portal 的半透明邊框、底色與外環終於有顏色（portal；[#4531](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4531)）**：CI/CD 與 RBAC 設定精靈、Config Lint 裡寫成 `border-[color:var(--da-color-info)]/30` 這種在 `var()` 顏色上加透明度的 class，Tailwind v3 從來不產生 CSS，畫面上等於沒寫（提示框沒有色邊、嚴重度徽章沒有底色、RBAC 精靈目前步驟的外環沒有顏色）。改用 `color-mix(in srgb, <token> N%, transparent)` 把透明度寫進顏色，呈現原本想要的淡色。建置檢查對這種寫法不再給豁免理由：寫在 `className`（與 `class`、`*ClassName` prop）的字面值，或寫在檢查追得到的同檔變數（含之後對它的重新賦值）裡，之後再寫會讓 `make portal-build` 失敗。檢查讀不到的寫法照樣不會被擋，例如 `createElement` 的 props、展開的 props 物件、直接寫 DOM 的 `className`／`classList`、交給子元件拼成 class 的其他 prop，清單見 ADR-015「已知限制」。另外，宣告時沒有初始值的變數與檢查不認得的運算子，現在會記進 baseline 的「追不到」計數，不再靜默略過。
