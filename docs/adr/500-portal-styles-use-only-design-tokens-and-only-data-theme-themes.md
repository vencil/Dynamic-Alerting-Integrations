---
title: "ADR-500: Portal 樣式只用 design token、主題只認 `[data-theme]`，既有違規以 ESLint 只減不增"
tags: [adr, design-tokens, dark-mode, eslint]
audience: [frontend-developers, designers, maintainers]
version: v2.9.0
lang: zh
id: ADR-500
tracking_kind: adr
status: accepted
domain: portal
created_at: 2026-04-18
updated_at: 2026-12-25
---
# ADR-500: Portal 樣式只用 design token、主題只認 `[data-theme]`，既有違規以 ESLint 只減不增

> **Language / 語言：** **中文 (Current)** | [English](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.en.md)

## 狀態

**Accepted**（2026-04-16）

## 決策摘要

portal 的樣式有三項規則。

1. **只用 design token**：顏色、間距、字級都引用 `docs/assets/design-tokens.css` 的 `--da-*` CSS 變數，不直接寫 Tailwind 內建色票、hex 色碼或 px。
2. **主題只有一軌**：深淺色只由 `<html>` 上的 `data-theme` 屬性決定，不用 Tailwind 的 `dark:` 變體。
3. **既有違規只減不增**：ESLint 擋新的違規；還沒遷完的舊違規逐檔、逐規則記下數量，只准減少。

## 名詞

- **design token**：替顏色、間距這類樣式值取的語意名稱。這裡是 CSS 變數，例如 `--da-color-surface`（卡片底色）。
- **Tailwind 色票 class**：Tailwind 內建調色盤的 class，例如 `bg-red-100`、`text-gray-600`、`bg-white`。顏色寫死，不隨主題變。
- **arbitrary value**：Tailwind 在方括號裡直接寫 CSS 值的寫法，例如 `bg-[color:var(--da-color-surface)]`。
- **bulk suppressions**：ESLint 內建的功能，把既有的報告數記在一個檔裡，數量沒超過就不報錯。

## 背景

- **寫死的顏色不換色。** 色票 class 與 hex 在深色主題下維持原色，repo 裡沒有 CSS 覆寫它們。
- **兩套主題機制會打架。** `dark:` 看 class 或作業系統，token 看 `data-theme`，兩者沒有橋接。同一個畫面混用時會出現白底配淺色字這類錯配，每個顏色也得寫兩次。
- **存量太大，一次改不完。** 只擋新增的行，看不出還剩多少；全部擋下，任何改動都過不了。需要的是能記住存量、又不讓它變多的檢查。

## 決策

### 只用 design token

- 顏色寫成引用 token 的 arbitrary value：`bg-[color:var(--da-color-*)]`、`text-[color:var(--da-color-*)]`、`border-[color:var(--da-color-*)]`，其他色彩 utility 同理。
- `style` 物件裡的顏色用 `var(--da-color-*)`，間距用 `var(--da-space-*)`，字級用 `var(--da-font-size-*)`。
- 錯誤與警告的文字用 `--da-color-error-text`、`--da-color-warning-text`。飽和的 `--da-color-error`、`--da-color-warning` 在淺色主題的白底上，對比只有 3.76:1 與 2.15:1，低於 WCAG AA 對一般文字要求的 4.5:1。
- 遷移一支工具時整支改完，不只改關鍵元素。一時找不到對應語意 token 的狀態色可以先留著，在註解寫明原因；留下超過 20 處視為沒改完，由 review 把關。

選哪個 token、以及「狀態不能只靠顏色表達」等無障礙原則，見 [design-system-guide §3.7](../internal/design-system-guide.md#37-無障礙狀態不能只靠顏色)。

### 主題只認 `[data-theme]`

元件只寫一次顏色：

```jsx {.quote src="tools/portal/src/interactive/tools/alert-builder.jsx"}
          <div className="p-5 border border-[color:var(--da-color-surface-border)] rounded-lg bg-[color:var(--da-color-surface)]">
```

token 在淺色與深色各有一個值：

```css {.quote src="docs/assets/design-tokens.css"}
:root {
// ...
  --da-color-surface:         #ffffff;
// ...
[data-theme="dark"] {
// ...
  --da-color-surface:         #1e293b;
```

所以 `<html data-theme="light">` 時卡片底色是 `#ffffff`，`<html data-theme="dark">` 時是 `#1e293b`，JSX 不用改。元件本身不判斷目前是哪個主題。

使用者在 Light／Dark／System 之間切換，選擇存在 `localStorage` 的 `__da_theme_pref`；沒存過就跟著作業系統。切換時頁面只設這一個屬性，不加 class `dark`：

```js {.quote src="tools/portal/src/pages/loader.js"}
    document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
```

`dark:` 由兩道檢查擋下：

- **原始碼**：pre-commit hook `jsx-no-dark-variant` 擋 `tools/portal/src/` 的 `.jsx`、`.js` 裡 `dark:` 後面直接接 class 的寫法。它只比對字元，註解裡寫出完整的 `dark:bg-black` 也會被擋。
- **建置**：Tailwind 的 `darkMode` 設成永遠不成立的 variant。`:not(*)` 是「不是任何元素」，所以 `dark:` 產生的規則配不到東西；`make portal-build` 看到帶 `:not(*)` 的規則就失敗。

```js {.quote src="tools/portal/tailwind.config.mjs"}
  darkMode: ['variant', '&:not(*)'],
```

### CSS 在建置時產生，並檢查 class 真的有樣式

`make portal-build` 以打包實際讀到的原始檔產生 `docs/assets/dist/tailwind.css`。這個檔不進 repo，由下列檢查取代看 diff，任何一項不符建置就失敗：

- 交給 `className`、`class` 與 `*ClassName` 屬性的每個 class，在產生的 CSS 或頁面載入的樣式表裡都有定義。
- 屬性裡沒有執行時才拼出來的 class，例如 `` `bg-${tone}-100` ``。Tailwind 只認得完整的字，看不到它。
- 沒有在執行期建立的 `<style>`。元件自己的 CSS 寫在旁邊同名的檔（`Loading.jsx` → `Loading.css`），建置接到 `tailwind.css` 後面。這讓 portal 的 CSP（瀏覽器限制頁面能載入什麼的規則）不必放行 inline style 標籤。
- 檢查追不到的值（prop、import、函式回傳值）與沒有 CSS 的 class，數量與 `tools/portal/tailwind-baseline.json` 完全相同。變多要改程式，變少要調低 baseline。沒有 CSS 的 class 還要在 `tailwind-build.mjs` 的 `noCssReason()` 寫明理由，只改 baseline 不會放行。

在 `var()` 顏色後面加 `/30` 這類透明度，Tailwind 產生不出規則，這項檢查會擋。透明度要寫進顏色本身：`border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]`。

### ESLint 規則：既有違規只減不增

四條規則列在 `tools/portal/eslint-rules/ratchet-rules.json`：

| 規則 | 報什麼 | 不報 |
|---|---|---|
| `da/no-tailwind-palette` | 色彩 utility 接 Tailwind 內建色系加色階，或接 `white`／`black`；`gray-*` 也算。名單在 `palette-rule.json` | 註解裡的字 |
| `da/no-hardcoded-hex` | 字串、template literal 與 JSX 文字裡的 hex 色碼 | `#fff`、`#000`（含六位寫法）；不在樣式語境、夾在文字裡而且只由數字組成的號碼（例如 `'見 #3778'`，當成票號；整個字串只有 `'#3778'` 時仍報） |
| `da/no-hardcoded-px` | 樣式物件裡的 px，含 React 會補 px 的裸數字與 `px(12)`；字串裡 `style="…"` 與 `{ … }` 區塊的 CSS | 2px 以下（框線）；`%`、`rem` 等其他單位；`opacity`、`zIndex` 等不帶單位的屬性 |
| `da/no-saturated-text-token` | 飽和的 `--da-color-error`／`-warning` 當文字色 | `-text` 版本；用在底色、框線、圖示填色 |

範圍是 `tools/portal/` 底下所有 JavaScript／TypeScript 檔，只排除 `node_modules/` 與 `tests/`。各規則的精確判準寫在 `eslint-rules/design-tokens.js` 與 `no-tailwind-palette.js` 的註解裡。

#### 範例

在 `tools/portal/src/interactive/tools/` 新增 `demo-badge.jsx`：

```jsx
const ErrorBadge = ({ n }) => (
  <span className="bg-red-100" style={{ padding: '12px', borderColor: '#f87171' }}>
    <b className="text-[color:var(--da-color-error)]">{n}</b>
  </span>
);

export { ErrorBadge };
```

在 `tools/portal` 執行 `npx --no-install eslint src/interactive/tools/demo-badge.jsx`，結束碼 1：

```text
  2:19  error  raw Tailwind palette class 'bg-red-100' does not re-theme in dark mode — use a --da-color-* token (ADR-500)                 da/no-tailwind-palette
  2:50  error  hardcoded px '12px' in padding — use a --da-space-* or --da-font-size-* token (ADR-500)                                     da/no-hardcoded-px
  2:71  error  hardcoded hex color '#f87171' — use a --da-color-* token (ADR-500)                                                          da/no-hardcoded-hex
  3:18  error  saturated var(--da-color-error) used as text color — fails WCAG AA contrast in light theme; use var(--da-color-error-text)  da/no-saturated-text-token

✖ 4 problems (4 errors, 0 warnings)
```

改成下面這樣，同一個指令結束碼 0：

```jsx
const ErrorBadge = ({ n }) => (
  <span className="bg-[color:var(--da-color-error-soft)]" style={{ padding: 'var(--da-space-3)', borderColor: 'var(--da-color-error)' }}>
    <b className="text-[color:var(--da-color-error-text)]">{n}</b>
  </span>
);

export { ErrorBadge };
```

#### 上限記在哪、怎麼守

`make lint-portal-eslint` 做兩步；pre-commit 的 `portal-eslint` 與 `eslint-suppressions-diff` 是同樣的兩步，CI 的 Lint job 在每支 PR 上都跑。

1. **ESLint 比對目前的數量。** 既有違規以「檔案 → 規則 → 數量」記在 `tools/portal/eslint-suppressions.json`。某檔報告比記錄多，或遷掉之後沒更新記錄，都失敗。新檔沒有記錄，任何違規都算新增。
2. **`check_eslint_suppressions.py` 比對 diff base（分支與 main 的分岔點）。** 任何檔案、任何規則的數量上升就失敗，所以不能用 ESLint 的 `--suppress-rule` 把新違規吸收進記錄。改動過的檔另外逐則比對報告訊息：刪一個舊違規、換上另一個值，數量不變也擋。

遷掉違規、刪檔或改名後，跑 `make eslint-suppressions` 重寫記錄，與程式碼一起 commit。改名的檔由 git 的改名配對對回舊路徑。

#### 刻意的例外

沒有對應 token 的值（例如版面最大寬度），在上一行寫豁免與理由：

```jsx {.quote src="tools/portal/src/interactive/tools/operator-setup-wizard.jsx"}
{/* eslint-disable-next-line da/no-hardcoded-px -- page content max width */}
<div style={{ maxWidth: '900px', margin: '0 auto' }}>
```

這是唯一接受的形式：沒寫理由、整檔停用、沒有壓住任何報告的指令都是錯誤。被壓住的每一則報告還要記在 `tools/portal/eslint-directive-baseline.json`，多一則或少一則都擋；由 `make eslint-suppressions` 產生，reviewer 在同一個 diff 裡看到指令、理由與這份記錄。

#### 終態

內建色票清零之後，在 `tools/portal/tailwind.config.mjs` 設 `theme.colors`，只留對應到 `--da-color-*` 的顏色，Tailwind 就不再產生任何內建色票。條件是 suppressions 裡 `da/no-tailwind-palette` 的總數為 0，而且沒有任何該規則的豁免指令。在那之前設定，存量會同時失去顏色。

## 後果與已知限制

- **className 變長**，可讀性比 `bg-blue-600` 差。
- **token 有缺陷時影響所有工具**，修好時也一次全部修好。`undefined-tokens-check` 會擋引用不存在的 token。
- **還沒遷的色票在深色主題下仍不換色。** 剩多少看 `eslint-suppressions.json`。
- **對比只驗一部分。** `design-token-text-contrast.test.ts` 在兩種主題下計算錯誤／警告的 `-text` 與次要文字（`--da-color-muted`）在常用底色上的對比；`info`、`success` 等其他配對沒有這種計算。畫面上的對比由 axe（自動無障礙檢查）量，只涵蓋測試開到的工具與狀態。
- **規則看不到的寫法靠 review。** 主要有：
  - 不在 class 屬性裡的字串拼接 class；
  - 從別的檔 import、由函式參數傳入或函式回傳的樣式物件，因為規則不做跨檔的資料流分析；
  - 執行時組出的 px（`` `${h}px` ``）、經變數傳入的 px；
  - Tailwind 的 `bg-[theme(colors.red.500)]`、`p-[42px]` 與 `el.style.padding = '12px'`。
- **數字色碼靠語境判斷，兩個方向都可能錯。** `'1px solid #333'` 單獨成一個字串時會被當成票號；翻譯鍵放在顏色屬性裡時，其中的票號會被當成色碼。
- **同一個值在同一檔換位置擋不到。** 比對的是訊息，訊息寫值不寫位置；改比行號的話，檔案上方加一行就會全部誤報。
- **規則放寬造成的數量上升只列說明。** 檢查用新規則跑 base 的內容，本來就有那麼多報告就不算新增，由 reviewer 確認。
- **把舊 class 搬到新檔會被擋**，因為新檔的上限是 0。先遷成 token 再搬。
- **超過上限時 ESLint 列出該檔全部報告**，指不出哪一則是新的；第 2 步的檢查會列出。
- **class 檢查只讀 JSX 屬性。** `React.createElement` 的 props、展開的 props、直接寫 DOM 的 class 不檢查也不計數。
- **移除或改名一條規則不會被擋。** 檢查只印說明，由 reviewer 看 `ratchet-rules.json` 的 diff。
- **`docs/` 底下的 HTML 不在 `dark:` 檢查範圍。** Tailwind 不掃那裡，寫了沒有效果，也沒有錯誤。

## 考慮過的替代方案

| 方案 | 沒選的原因 |
|---|---|
| 只遷關鍵元素，其他留著色票 | 看起來遷完了，深色主題仍是壞的，欠債更隱蔽 |
| 讓 `dark:` 也認 `[data-theme]` | `dark:` 真的生效，等於第二條主題軌道 |
| 切換時同時設 class `dark` 與 `data-theme` | 只是補丁，仍是兩個來源 |
| 不設 `darkMode`，用 Tailwind 預設 | 漏網的 `dark:` 跟著作業系統，不跟主題按鈕 |
| `darkMode: 'class'`，靠沒有人加 class `dark` | 只要有元件加上，`dark:` 就悄悄生效 |
| 由瀏覽器端的 Tailwind 腳本當場產生 CSS | 漏網的 `dark:` 要等畫面渲染才看得到；離線部署要另外準備腳本 |
| commit 產生的 CSS，看 diff 審 | 要靠人看；建置檢查是機械的 |
| 只擋 diff 新增的行 | 看不出進度；改到一行就把該行的舊違規算成新增 |
| 只記全 repo 總數 | 一檔減少可以抵另一檔增加 |
| 用正規式逐行檢查 | 分不清註解、字串與程式碼；ESLint 已經有 parser 與 bulk suppressions |
| 由 PR 描述放行豁免 | main 上的 push 沒有 PR 描述，放行也不留在 repo 裡 |
| 現在就設 `theme.colors` | 存量會同時失去顏色；留作終態 |

## 相關

- [`dev-rules.md` S1](../internal/dev-rules.md) — 日常寫 JSX 時的規則與豁免語法
- [`design-system-guide.md`](../internal/design-system-guide.md) — token 命名、用途與無障礙原則
- 實作位置：`docs/assets/design-tokens.css`、`tools/portal/tailwind.config.mjs`、`tools/portal/tailwind-build.mjs`、`tools/portal/eslint.config.mjs`、`tools/portal/eslint-rules/`、`scripts/tools/lint/check_eslint_suppressions.py`
- 測試：`tools/portal/tests/` 的 `tailwind-build.test.ts`、`eslint-palette-rule.test.ts`、`eslint-design-token-rules.test.ts`；`tests/lint/test_check_eslint_suppressions.py`；`tests/e2e/theme-single-track.spec.ts`
