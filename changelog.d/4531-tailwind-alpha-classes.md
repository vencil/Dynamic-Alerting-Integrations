---
section: Fixed
topic: portal
issues: [4531]
created: 2026-12-05T11:43:29+00:00
---
- **portal 的半透明邊框、底色與外環終於有顏色（portal；[#4531](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4531)）**：CI/CD 與 RBAC 設定精靈、Config Lint 裡寫成 `border-[color:var(--da-color-info)]/30` 這種在 `var()` 顏色上加透明度的 class，Tailwind v3 從來不產生 CSS，畫面上等於沒寫（提示框沒有色邊、嚴重度徽章沒有底色、RBAC 精靈目前步驟的外環沒有顏色）。改用 `color-mix(in srgb, <token> N%, transparent)` 把透明度寫進顏色，呈現原本想要的淡色。建置檢查對這種寫法不再給豁免理由，之後再寫會讓 `make portal-build` 失敗。
