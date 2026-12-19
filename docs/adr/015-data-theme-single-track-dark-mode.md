---
title: "ADR-015: 全面改用 `[data-theme]` 單軌 dark mode，移除 Tailwind `dark:` 變體"
tags: [adr, design-tokens, dark-mode, v2.7.0]
audience: [frontend-developers, designers, maintainers]
version: v2.9.0
lang: zh
id: ADR-015
tracking_kind: adr
status: accepted
domain: portal
created_at: 2026-04-18
updated_at: 2026-12-19
---
# ADR-015: 全面改用 `[data-theme]` 單軌 dark mode，移除 Tailwind `dark:` 變體

> **Language / 語言：** **中文 (Current)** | [English](./015-data-theme-single-track-dark-mode.en.md)

## 狀態

✅ **Accepted**（v2.7.0，2026-04-16）

2026-05-13 修訂：JSX 原始碼搬到 `tools/portal/src/`。

2026-11-24 修訂：改寫為現行行為。決策不變。

2026-11-28 修訂：loader 改為只設 `data-theme`，第 1 條改由 pre-commit hook 強制（[#4290](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4290)）。

2026-11-29 修訂：第 4 條改為把 `darkMode` 設成永不成立的 variant，`dark:` 不產生作用；Tailwind CDN 釘到確切版號（[#4372](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4372)）。

2026-12-01 修訂：已知限制裡的 lint 描述改為現行的色票 ESLint 規則與每檔計數 ratchet。決策不變。

2026-12-02 修訂：已知限制裡的 hex、px 與錯誤／警告 token 檢查改為 ESLint 規則與每檔計數 ratchet。決策不變。

2026-12-04 修訂：Tailwind CSS 改在 portal 建置時產生，瀏覽器不再載入 Play CDN；第 4 條的設定移到 `tools/portal/tailwind.config.mjs`，產生的 CSS 出現 `dark:` 的規則時建置失敗（[#4398](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4398)）。決策不變。

2026-12-19 修訂：建置檢查認的樣式表改為 loader 連結的 `loader.css` 與元件旁同名的 `.css`，執行期建立的 `<style>` 改為讓建置失敗（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）。決策不變。

## 決策

Portal 的 JSX 工具只有一套 dark mode 機制：`<html>` 上的 `data-theme` 屬性。深淺色的換色全部交給 `docs/assets/design-tokens.css` 裡的 token（CSS 變數）。**JSX 不寫 Tailwind 的 `dark:` 變體**（例如 `dark:bg-slate-900`）。

具體規則：

1. JSX 不使用 `dark:` 前綴。pre-commit hook `jsx-no-dark-variant` 擋 `tools/portal/src/` 底下 `.jsx` 與 `.js` 裡 `dark:` 後面直接接 class 的寫法（包括 `dark:[…]`、`dark:!…` 這類形式），CI 的 Lint job 也跑它。它比對的是字元，不分程式碼或註解：註解裡寫出完整的 `dark:` class（例如 `// 移除了 dark:bg-black`）一樣會被擋，只有 `dark:` 後面沒有直接接 class 的寫法（例如「移除了 `dark:` class」）不會命中。
2. 顏色寫成引用 token 的 Tailwind arbitrary value（方括號裡直接寫 CSS 值的 class，例如 `bg-[color:var(--da-color-surface)]`）；遷移舊元件時，原本的 `dark:xxx` 直接刪掉，不改寫成別的東西。
3. 切換主題就是改 `<html data-theme="…">`，元件本身不判斷目前是深色還是淺色。
4. Tailwind 的 `darkMode` 設成永遠不成立的 variant，`dark:` 不產生作用：不跟主題按鈕，也不跟作業系統；產生的 CSS 裡只要有這種規則，portal 建置就失敗。詳見下方「`dark:` 為什麼不產生作用」。
5. loader 切換主題時只設 `data-theme`，不加 class `dark`。

### 範例：同一個 class，跟著 `data-theme` 換色

元件只寫一次背景色，引用 `--da-color-surface`：

```jsx {.quote src="tools/portal/src/interactive/tools/alert-builder.jsx"}
          <div className="p-5 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)]">
```

這個 token 在 `design-tokens.css` 裡有淺色與深色兩個值，深色值掛在 `[data-theme="dark"]` 底下：

```css {.quote src="docs/assets/design-tokens.css"}
:root {
// ...
  --da-color-surface:         #ffffff;
// ...
[data-theme="dark"] {
// ...
  --da-color-surface:         #1e293b;
```

結果：`<html data-theme="light">` 時這張卡片的背景是 `#ffffff`，`<html data-theme="dark">` 時是 `#1e293b`。JSX 一個字都不用改，也不需要第二個 class。

主題由 `docs/assets/jsx-loader.html` 載入的 script 決定（原始檔在 `tools/portal/src/pages/`）：使用者可在 Light／Dark／System 三者間切換，選擇存在 `localStorage` 的 `__da_theme_pref`，沒有存過就跟著作業系統的 `prefers-color-scheme`。loader 切換時只設這一個屬性：

```js {.quote src="tools/portal/src/pages/loader.js"}
    document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
```

loader 自己的外框（返回連結、主題按鈕、載入動畫）也用 `html[data-theme="dark"]` 選擇器換色，不用 class `dark`。

### `dark:` 為什麼不產生作用

portal 的 Tailwind CSS 在建置時產生：`make portal-build`（`tools/portal/build.mjs`）打包完各工具之後，以打包實際讀到的原始檔為掃描範圍，用 `tools/portal/package.json` 釘住的 Tailwind 產生 `docs/assets/dist/tailwind.css`，loader 以 `<link>` 載入它。`darkMode` 唯一的設定來源是 `tools/portal/tailwind.config.mjs` 這一行：

```js {.quote src="tools/portal/tailwind.config.mjs"}
  darkMode: ['variant', '&:not(*)'],
```

`['variant', '&:not(*)']` 的意思是：`dark:` 產生的規則，選擇器改寫成第二項的樣子，`&` 代表原本的選擇器。`:not(*)` 是「不是任何元素」，所以規則永遠配不到東西。原始碼裡出現一個 `dark:bg-black` 時，Tailwind 產生的是：

```css
.dark\:bg-black:not(*) {
  --tw-bg-opacity: 1;
  background-color: rgb(0 0 0 / var(--tw-bg-opacity, 1));
}
```

這樣的規則不會出貨：建置在寫出 CSS 前檢查，只要有選擇器帶 `:not(*)` 就失敗並列出它，例如：

```text
[portal-build] FAILED: Error: Tailwind CSS check failed (1):
  the CSS has 1 :not(*) rule(s): a dark: class reached the source (ADR-015): .dark\:bg-black:not(*)
```

不設 `darkMode` 的話，Tailwind 的預設是 `media`，規則會包在 `@media (prefers-color-scheme: dark)` 裡，同一個元素在作業系統是深色時就變成黑色，跟著作業系統而不是主題按鈕。`tools/portal/tests/tailwind-build.test.ts` 在釘住的版本上確認 `dark:bg-black` 只產生帶 `:not(*)` 的規則、沒有 `prefers-color-scheme`；升 Tailwind 版本時，這個測試與 `make portal-build` 都要在新版上通過。

## 背景

在這個決策之前，portal JSX 同時有兩套 dark mode 機制：

1. **Tailwind `dark:` 變體**：靠 `<html>` 上有沒有 class `dark` 決定，例如 `<div class="bg-white dark:bg-slate-900">`。
2. **`design-tokens.css` 的 `[data-theme="dark"]`**：靠 `<html>` 上的屬性決定，token 自動換值。

兩套之間沒有橋接：切了 class 不會切屬性，反之亦然。實際造成的問題：

- 遷移到一半的元件，用 token 的節點與用 `dark:` 的節點配不上，例如白底 tooltip 配上深色文字。
- 每加一個顏色都要在 Tailwind class 與 token 兩邊各寫一次。
- dark mode 切換出錯時，很難判斷是哪一套造成的。

選單軌的理由：

1. `design-tokens.css` 是所有顏色的唯一定義處（Single Source of Truth）；若還有第二套並行的換色機制，token 就失去意義。
2. [ADR-014](014-wizard-arbitrary-value-token-migration.md) 決定把顏色都改寫成引用 token 的 arbitrary value；顏色進了 token 之後，`dark:` 只剩殘留。
3. 保留雙軌唯一的好處是「大家熟悉 Tailwind 的寫法」，比不上整體一致。

## 後果與已知限制

### 正面

- 有 token 的畫面，dark mode 行為只取決於 `data-theme` 一處，全畫面一致。
- 新元件的顏色只寫一次，不必為深色再寫一份。

### 已知限制

- **沒有 token 的顏色不會換色。** Tailwind 內建調色盤的 class（例如 `bg-red-500 text-white`）不經過 token，深色主題下仍是同一個顏色。這類 class 目前在 `tools/portal/src/` 的 JSX 裡仍大量存在，例如狀態色、步驟完成色。本決策只解決「有 token 的畫面上兩套機制並存」，不解決「顏色根本沒進 token」；後者另案追蹤。hex 色碼、style 裡的 px 數值與錯誤／警告 token 當前景色，由 ESLint 規則 `da/no-hardcoded-hex`、`da/no-hardcoded-px`、`da/no-saturated-text-token` 檢查（取代已刪除的 `design-token-usage` lint）；調色盤 class（全部預設色系，以及 `white`／`black`）由 `da/no-tailwind-palette` 檢查。四條都以每檔計數記在 bulk suppressions，只准下降（見 [ADR-013](./013-component-health-token-density-metric.md)）。
- **打包範圍外的 `dark:` 無聲失效。** hook 只看 `tools/portal/src/` 的 `.jsx` 與 `.js`，建置的 `:not(*)` 檢查涵蓋所有被打包的原始檔。兩者都看不到的地方（例如 `docs/` 底下的 HTML）寫進 `dark:`，Tailwind 根本不掃，不會產生任何規則：畫面不會跟著作業系統變色，但也完全沒有效果，寫的人在畫面上看不出錯。目前這些地方沒有 `dark:` class。`tests/e2e/theme-single-track.spec.ts` 與各工具的 smoke 檢查另外檢查瀏覽器實際載入的 CSS：沒有任何 Tailwind 規則（CSS 沒載入）或有選擇器帶 `:not(*)` 都失敗。
- **產生的 CSS 不進 repo，由建置檢查取代 diff。** `tailwind.css` 與工具的打包檔一樣是建置產物、不 commit。為了不讓 class 悄悄沒有 CSS，建置用 TypeScript 的解析器另外讀出每個打包原始檔交給 `className`（以及 `class`、名稱以 `ClassName` 結尾的 prop）的 class，逐一要求它在產生的 CSS 裡、或在 loader 連結的樣式表（`design-tokens.css`、`tools/portal/src/pages/loader.css`）裡有定義。元件自己的 CSS 放在旁邊同名的檔（`Loading.jsx` → `Loading.css`），建置把它接在 `tailwind.css` 所有 Tailwind 規則之後，同權重時仍由它勝出，與原本的 `<style>` 相同。在執行期建立的 `<style>`（JSX 的 `<style>`、`createElement('style')`）會讓建置失敗，portal 的原始碼與建置寫出的檔都檢查（依賴套件自己注入 CSS 也抓得到）：樣式一律來自檔案，portal 的 CSP 因此不需要在 `style-src` 放 `'unsafe-inline'`；`tools/portal/src/` 底下旁邊沒有被打包原始檔的 `.css` 不會出貨，同樣讓建置失敗（頁面自己的 `src/pages/*.css` 由建置原樣複製到 `dist/`，不在此列）。值是變數時，會在同一個檔裡追到它的 `const`／`let` 初始值與之後對它的賦值（`x = …`、`x += …`；宣告時沒有初始值的變數算追不到），包括物件與陣列裡的值，以及對它們的屬性與索引存取（例如 `SEVERITY_COLORS[sev].badge`）；在執行期才拼出來的 class（例如 `` `bg-${tone}-100` ``，不論寫在屬性裡或寫在被追到的常數裡）Tailwind 看不到，直接失敗。這個檢查與 Tailwind 自己的掃描無關，所以掃描範圍漏了檔案、設定或升版讓某個 class 不再產生，都會轉紅。追不到的值（從 prop 傳進來、從別的模組 import、函式的回傳值、檢查不認得的運算子）不檢查，但逐檔計數；沒有 CSS 的 class 也逐檔、逐 class 計數。兩者都記在 `tools/portal/tailwind-baseline.json`：某檔的計數比 baseline 高就失敗（有新的 class 逃出檢查，或同一個沒有 CSS 的 class 被多用了一次），比 baseline 低也失敗，直到 baseline 調低為止，所以只能縮小。沒有 CSS 的 class 還要在 `tailwind-build.mjs` 有理由：目前只有一種，給 e2e 定位用、沒有樣式的 class。在 `var()` 顏色上加透明度（例如 `border-[color:var(--da-color-info)]/30`）Tailwind v3 產生不出規則、畫面上等於沒寫，刻意不給理由，所以只要寫在檢查讀得到的位置（上述屬性的字面值或追得到的變數），就算重產 baseline 也會失敗；透明度要寫進顏色本身：`border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]`。檢查只讀上述 JSX 屬性，下列寫法裡的 class 根本不會被讀到，既不檢查也不計數，這種 class 寫錯照樣過：`React.createElement` 的 props 物件、展開進元件的 props 物件（`<b {...p} />`）、直接寫 DOM 的 `el.className =` 與 `classList.add(…)`、名稱不是 `className`／`class`／`*ClassName` 而由子元件拼成 class 的 prop（例如 `tone="…"`）。

## 考慮過的替代方案

| 方案 | 內容 | 結論 |
|---|---|---|
| 兩套同時生效 | Tailwind 設定 `darkMode: ['selector', '[data-theme="dark"]']`，讓 `dark:` 也吃屬性 | 不採用：`dark:` 真的會生效，等於開第二條主題軌道，每個顏色又能在 token 與 `dark:` 兩邊各寫一次 |
| loader 同步兩者 | loader 切主題時同時改 `<html class="dark">` 與 `data-theme="dark"` | 不採用：只是補丁，token 與 class 仍是兩個來源 |
| 不設 `darkMode` | 沿用 Tailwind 預設的 `media` | 不採用：漏網的 `dark:` 跟著作業系統，不跟主題按鈕 |
| `darkMode: 'class'` | 沒有人加 class `dark`，所以 `dark:` 不生效 | 不採用：靠的是「沒有任何元件替祖先元素加上 class `dark`」這個不變式，除了 `<html>` 由 e2e 檢查之外沒有機制守；一旦有元件加上，`dark:` 就悄悄生效 |
| 瀏覽器端產生 CSS（Tailwind Play CDN） | loader 載入 Play CDN，在瀏覽器裡讀畫面上的 class、當場產生 CSS | 不採用：版本只能靠 CDN 網址釘住，設定寫在 loader 裡，離線部署要另外下載一份腳本；產生的 CSS 只有在畫面渲染之後才看得到，漏網的 `dark:` 只能靠 e2e 在走到的畫面上抓 |
| commit 產生的 CSS | 把 `tailwind.css` 放進 repo，用 diff 看每次變了什麼 | 不採用：打包產物都不進 repo，各消費端自己建置；diff 要靠人看，建置檢查是機械的 |
| **只留 `[data-theme]`，`dark:` 設成永不成立，CSS 在建置時產生** | JSX 移除所有 `dark:`，換色交給 token；`darkMode` 設成 `['variant', '&:not(*)']`；Tailwind 在 portal 建置時產生 CSS 並檢查 | **採用**：只有一個來源；漏網的 `dark:` 沒有作用，建置時就失敗 |

## 相關

- [ADR-014: Wizard Token Arbitrary-Value 遷移策略](014-wizard-arbitrary-value-token-migration.md) — 顏色如何改寫成 token；與本 ADR 搭配使用
- 實作位置：`docs/assets/design-tokens.css`（token 的淺色與深色值）、`docs/assets/jsx-loader.html`（主題切換、載入 `dist/tailwind.css`）、`tools/portal/tailwind.config.mjs`（`darkMode`）、`tools/portal/tailwind-build.mjs`（產生與檢查 CSS）、`tools/portal/src/`（JSX 原始碼）
