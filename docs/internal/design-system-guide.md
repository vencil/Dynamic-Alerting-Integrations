---
title: "Design System Guide"
tags: [documentation, internal, design]
audience: [maintainers]
lang: zh
---

# 設計系統指南

## TL;DR / Quick Start

**正本**：[`docs/assets/design-tokens.css`](../assets/design-tokens.css)。顏色、間距、字型、陰影、圓角、過渡的值都只寫在那裡；本文只說明用途與選法，不抄數值。

**新增 JSX 工具必做 3 件事**：

1. 顏色用 `var(--da-color-*)`。不寫 hex（如 `#64748b`），也不寫 Tailwind 色票 class（任何預設色系含 `gray-*`，以及 `white`／`black`；見 [dev-rules S1](dev-rules.md)）。
2. 間距用 `var(--da-space-*)`，字級用 `var(--da-font-size-*)`，樣式物件裡不寫 px（2px 以下的框線除外），8 的倍數也一樣會被擋。沒有對應 token 的版面常數，在上一行寫 `// eslint-disable-next-line da/no-hardcoded-px -- <理由>`；新增這種豁免後跑 `make eslint-suppressions`，把重生的 `tools/portal/eslint-directive-baseline.json` 一起提交。
3. 跑 `make lint-portal-eslint` 確認沒有違規。檢查的規則列在 `tools/portal/eslint-rules/ratchet-rules.json`；新檔不在 `eslint-suppressions.json`，每條規則的計數都必須為 0。

**主題切換**：深淺色只看 `<html>` 的 `data-theme`，token 會自己換值。不用 Tailwind 的 `dark:`（[ADR-500](../adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)）。

**常用 token 速查**（依所在的底色選）：

| 所在底色 | 用途 | Token |
|---|---|---|
| 頁面、卡片、面板 | 主文字 | `--da-color-fg` |
| 頁面、卡片、面板 | 次要文字 | `--da-color-muted` |
| 標籤 `--da-color-tag-bg` | 標籤文字 | `--da-color-tag-fg` |
| 強調色 `--da-color-accent` | 按鈕文字 | `--da-color-accent-fg` |
| 狀態淺底 `--da-color-*-soft` | 狀態文字 | 對應的 `--da-color-*-text` |
| 深色 hero 區塊 `--da-color-hero-bg` | 主文字／次要文字 | `--da-color-hero-fg`／`--da-color-hero-muted` |
| 不隨主題變的淺色底 | 次要文字 | `--da-color-tile-muted` |

底色本身：頁面 `--da-color-bg`、卡片 `--da-color-card-bg`、面板 `--da-color-surface`。間距 `--da-space-1` 到 `--da-space-16`，見 [§5](#5-間距)。

**對比度陷阱**：

- `--da-color-error`、`--da-color-warning` 是飽和色，淺色主題下當文字色對比不足，改用 `--da-color-error-text`、`--da-color-warning-text`。ESLint 規則 `da/no-saturated-text-token` 會擋。
- `--da-color-hero-muted` 只能放在深色 hero 底上，`--da-color-tile-muted` 只能放在淺色底上；兩個 token 在兩種主題下的值相同，放錯底色就看不清楚。

新工具的檢查清單見 [§9](#9-新工具開發-checklist)，舊程式碼的遷移見 [§10](#10-舊程式碼遷移)。

---

## 1. 設計系統概覽

兩個頁面都以 `<link rel="stylesheet">` 載入 `design-tokens.css`：

- `docs/interactive/index.html`：Tools Hub 首頁，自己的樣式在 `tools/portal/src/pages/hub.css`。
- `docs/assets/jsx-loader.html`：載入每個 JSX 工具的頁面，自己的樣式在 `tools/portal/src/pages/loader.css`。

JSX 工具直接寫 `var(--da-*)`，不必自己載入這個檔。

---

## 2. Token 命名規範

```
--da-{category}-{element}-{modifier}
```

`da` 代表 Dynamic Alerting，所有 token 都有；`{modifier}` 可省略。

| Category | 用途 | 命名示例 |
|----------|------|---------|
| `color` | 色彩 | `--da-color-accent`、`--da-color-success-soft` |
| `space` | 間距 | `--da-space-2`、`--da-space-4` |
| `font` | 字型家族、字級、字重 | `--da-font-mono`、`--da-font-size-lg`、`--da-font-weight-bold` |
| `line-height` | 行高 | `--da-line-height-base` |
| `shadow` | 陰影 | `--da-shadow-subtle` |
| `radius` | 圓角 | `--da-radius-md` |
| `transition` | 過渡時間與曲線 | `--da-transition-fast` |

命名原則：

1. **用語意，不用顏色名**：寫 `success`、`error`，不寫 `green`、`red`。
2. **從大到小**：分類 → 對象 → 修飾，例如 `--da-color-card-hover-border`。
3. **色彩的修飾詞固定**：`-soft` 是淡色底、`-text` 是放在淡色底上的文字、`-fg`／`-bg` 是前景與底色、`-hover` 是滑鼠移上的狀態。
4. **文字色按底色分開**：同一個文字色不能同時給深底與淺底用，規則見 [dev-rules S5](dev-rules.md)。

---

## 3. 色彩系統

### 3.1 基本色

每個色彩 token 在淺色（`:root`）與深色（`[data-theme="dark"]`）都有定義。

| 對象 | Token | 用途 |
|---|---|---|
| 頁面 | `--da-color-bg`、`--da-color-fg`、`--da-color-muted` | 頁面底色、主文字、次要文字 |
| 面板 | `--da-color-surface`、`-surface-hover`、`-surface-border`、`-surface-shadow` | 面板、輸入框的底色、hover、框線與陰影 |
| 卡片 | `--da-color-card-bg`、`-card-border`、`-card-shadow`、`-card-hover-border`、`-card-hover-shadow` | 卡片與其 hover 狀態 |
| 強調色 | `--da-color-accent`、`-accent-hover`、`-accent-soft`、`-accent-fg` | 紫色。只給可以按的與已選取的東西，不表示狀態；`-soft` 是選取項目的淡色底，`-fg` 是強調色底上的文字 |
| Hero | `--da-color-hero-bg`、`-hero-fg`、`-hero-muted`、`-hero-accent` | 深色 hero 區塊，兩種主題都是深色 |
| 固定淺底 | `--da-color-tile-muted` | 不隨主題變色的淺底上的次要文字，例如依賴關係圖的白底 SVG |
| 標籤 | `--da-color-tag-bg`、`-tag-fg` | 標籤與 badge |
| 其他 | `--da-color-section-border`、`-focus-ring`、`-modal-backdrop`、`-toast-bg`、`-toast-fg`、`-link-on-dark` | 分隔線、焦點環、遮罩、toast、深底上的連結 |

強調色用紫色，因為紅、琥珀、綠、藍各自已經是一種狀態。提示框用 `info` 的三個 token，不要借 `-accent-soft`；跟狀態無關、也不能按的分類（例如 Rule Pack 名稱）用中性的 `--da-color-semantic-other`。強調色與四個狀態色的距離由 `tools/portal/tests/accent-not-a-status.test.ts` 檢查。

表中只寫後半段的名稱，前面都是 `--da-color`。完整清單看 `design-tokens.css`。

### 3.2 語義色（Semantic Colors）

`success`、`warning`、`error`、`info` 各有三個 token：

| Token | 用途 |
|---|---|
| `--da-color-<狀態>` | 飽和色：框線、圖示、實心底色 |
| `--da-color-<狀態>-soft` | 訊息框與 badge 的淡色底 |
| `--da-color-<狀態>-text` | 放在 `-soft` 底、頁面或面板上的文字 |

狀態不能只用顏色表達，見 [§3.7](#37-無障礙狀態不能只靠顏色)。

### 3.3 Icon 類別色

Hub 工具卡片的圖示配色，對應 `docs/assets/tool-registry.yaml` 裡每個工具的 `icon:`：`validation`、`cli`、`rules`、`wizard`、`dashboard`、`chart`。

每類一組兩個 token：前景 `--da-color-icon-<類別>`、底色 `--da-color-icon-<類別>-bg`，兩個一起用。

### 3.4 Journey 色

Hub 把工具按使用階段分區，各區 badge 的配色，對應 registry 的 `journey_phase:`：`deploy`（部署）、`configure`（配置）、`monitor`（監控）、`troubleshoot`（排錯）、`reference`（參考）。

每個階段一組兩個 token：文字與框線 `--da-color-journey-<階段>`、底色 `--da-color-journey-<階段>-bg`。

### 3.5 Operational Mode 色

租戶的運作模式：`--da-color-mode-normal`（正常）、`--da-color-mode-silent`（靜默）、`--da-color-mode-maintenance`（維護），各有一個 `-bg` 底色。

### 3.6 Dependency-graph 節點分類色

依賴關係圖工具（`dependency-graph`）按節點類型上色，與上面的 icon、journey、mode 無關，不要互相借用。

- 類別：`infra`（基礎設施）、`database`（資料庫）、`middleware`（中介層）、`runtime`（執行期）、`custom`（自訂）。
- 每類三個 token：`--da-color-dep-<類別>-bg` 是飽和色，用在節點外框；`-light` 是節點的填色，`-text` 是放在上面的文字。選中的節點把 `-light` 與 `-text` 對調，對比不變。

### 3.7 無障礙：狀態不能只靠顏色

依 [WCAG 1.4.1「Use of Color」](https://www.w3.org/WAI/WCAG21/Understanding/use-of-color.html)，等級、成功或失敗這類狀態要同時用三種管道表達，顏色只是輔助：

| 管道 | 給誰 | 寫法 |
|---|---|---|
| 顏色 | 一般視覺 | 語義色 token；文字用 `-text` 版本 |
| 符號或文字 | 色盲使用者 | 畫面上看得到的符號（✓／⚠／❌）或字 |
| 朗讀文字 | 螢幕閱讀器 | 可見文字或 `aria-label` 說出等級名稱 |

規則：

- **符號放在 `aria-hidden="true"` 的元素裡**，等級名稱寫在會被朗讀的地方。少了前者，螢幕閱讀器會唸出符號本身；少了後者，它拿不到等級。符號寫在 JSX 裡，不用 CSS `::before`：CSS 內容不在 React 的狀態裡，也不能標 `aria-hidden`。
- **三種管道由同一個判斷決定**，不在 render 端各寫一套 if-else，避免日後改了一處、另外兩處對不上。

範例是 `threshold-heatmap` 的儲存格：`getCellSeverity` 一次回傳顏色 class、符號與等級，`aria-label` 帶等級名稱，符號藏起來不朗讀。

```jsx {.quote src="tools/portal/src/interactive/tools/threshold-heatmap.jsx"}
                        const ariaLabel = hasValue
                          ? `${tenant} ${metric}: ${value.toFixed(2)}${tierText ? ', ' + tierText : ''}`
                          : `${tenant} ${metric}: ${t('無資料', 'no data')}`;
// ...
                            {symbol && (
                              <span aria-hidden="true" className="mr-1 opacity-90">{symbol}</span>
                            )}
                            {valueText}
```

「高」等級、數值 70 的格子，畫面上是 `⚠⚠70`，`aria-label` 是「`<租戶> <指標>: 70.00, 高`」。

同樣的原則適用於 Grafana dashboard：stat panel 的每個顏色階都要有帶符號的 value mapping。

檢查與它們的界線：

- pre-commit hook `axe-lite-static` 對改動的 `.jsx` 做靜態檢查：擋沒有 `aria-hidden`／`aria-label` 的狀態符號，以及只套嚴重度顏色、附近沒有其他線索的元素。它只認飽和的 `--da-color-error`／`-warning`／`-success`，用 `-text` 版本的元素不檢查。框線或粗體也算線索，所以它放行不代表符合上面三種管道的規則。
- `tests/dx/test_fleet_threshold_dashboard.py` 與 `test_federation_revocation_dashboard.py` 檢查兩份 dashboard 的顏色階都有符號。
- `tests/e2e/threshold-heatmap.spec.ts` 只確認畫面上有符號，不檢查數值與等級的對應。

已知限制：`threshold-heatmap` 的異常值格子在淺色主題下是白字配 `--da-color-error` 底，對比 3.76:1，低於 AA 的 4.5:1；它的「中」與「高」底色相同，只靠符號與文字區分。

---

## 4. [data-theme] 切換機制

### 4.1 只認 `data-theme`

深淺色只由 `<html>` 的 `data-theme` 屬性決定，值只有 `light` 與 `dark`。頁面不加 class `dark`，Tailwind 的 `dark:` 由 pre-commit 與 portal build 擋下，理由見 [ADR-500](../adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)。

### 4.2 三種偏好

使用者的偏好有三種：`light`、`dark`、`system`（跟隨作業系統），按主題鈕依這個順序輪換。偏好與 `data-theme` 是兩回事：`system` 會先依作業系統的設定換算成 `light` 或 `dark`，再寫進屬性，所以 `data-theme` 不會是 `system`。

```js {.quote src="tools/portal/src/pages/loader.js"}
  function applyTheme(mode, store) {
    var isDark = (mode === 'dark') || (mode === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
    if (store) { try { localStorage.setItem('__da_theme_pref', mode); } catch(e) {} }
    window.__DA_THEME_PREF = mode;
```

例：作業系統是深色、偏好是 `system`，`data-theme` 就是 `dark`；作業系統改成淺色時，頁面監聽到變化，跟著改成 `light`。偏好是 `light` 或 `dark` 時，作業系統的變化不影響頁面。

### 4.3 狀態持久化

偏好存在 `localStorage` 的 `__da_theme_pref`，Hub 與工具頁共用。只有使用者切換時才寫入；頁面載入時不寫，以免用預設值蓋掉使用者選過的。沒有存過就當作 `system`。

### 4.4 `localStorage` 不可用時

讀寫都包在 `try`／`catch` 裡。讀不到就當作 `system`；寫不進去時，選擇只記在 `window.__DA_THEME_PREF`，離開頁面就消失。

### 4.5 初始化時序

第一次設定 `data-theme` 的 script 放在 `<head>`、不加 `defer` 或 `async`，在內容畫出來之前執行完，頁面才不會先閃一下另一個主題：

| 頁面 | 初始化 | 切換 |
|---|---|---|
| Tools Hub | `tools/portal/src/pages/hub-head.js` | `hub-theme-toggle.js` |
| 工具頁 | `tools/portal/src/pages/loader-theme.js` | `loader.js` 的 `window.__daChrome.cycleTheme` |
| 文件站 | `docs/assets/theme-sync.js` | 同一個檔，接在 Material 的主題鈕上 |

三處讀寫同一個 `__da_theme_pref`，所以在文件站切成深色，打開工具也是深色，反過來也一樣。

前兩處的檔由 build 複製到 `docs/assets/dist/`。頁面不寫 inline script，因為 portal 的 CSP 不放行。

元件通常不需要知道目前的主題，寫 token 就好。

---

## 5. 間距

Token 名稱裡的數字乘以 4 就是像素值：`--da-space-2` 是 8px，`--da-space-4` 是 16px。不是每個數字都有，現有的是 1、2、3、4、5、6、8、10、12、16。

| Token | 適合的地方 |
|-------|---------|
| `--da-space-1`、`--da-space-2` | 圖示與文字之間、緊密排列的元素 |
| `--da-space-3`、`--da-space-4` | 按鈕、輸入框、卡片的內距 |
| `--da-space-5`、`--da-space-6`、`--da-space-8` | 卡片之間、區塊之間 |
| `--da-space-10`、`--da-space-12`、`--da-space-16` | 頁面層級的大間隔 |

上下與左右不同時寫兩個值：

```css
padding: var(--da-space-4) var(--da-space-6);
```

---

## 6. Typography（文字系統）

### 6.1 字型家族

- `--da-font-family`：一般文字。
- `--da-font-mono`：程式碼、指令、指標名稱。

### 6.2 字級

由小到大：

| Token | 用途 |
|-------|------|
| `--da-font-size-xs` | 標籤、badge |
| `--da-font-size-xs-sm` | 小按鈕的文字 |
| `--da-font-size-sm` | 區塊小標、欄位名稱 |
| `--da-font-size-sm-md` | 表格儲存格、較密的標籤 |
| `--da-font-size-base` | 內文 |
| `--da-font-size-md` | 卡片標題 |
| `--da-font-size-lg` | Hero 說明文字 |
| `--da-font-size-xl` | 統計數字、`<h2>` |
| `--da-font-size-2xl` | Hero 的 `<h1>` |
| `--da-font-size-3xl` | 大型首頁標題 |

### 6.3 字重與行高

- 字重：`--da-font-weight-normal`、`-medium`、`-semibold`、`-bold`。
- 行高：`--da-line-height-tight`（標題）、`--da-line-height-base`（內文）、`--da-line-height-relaxed`（長段文字）。

---

## 7. 陰影、圓角、過渡

| Token | 用途 |
|---|---|
| `--da-shadow-subtle` | 卡片平常的陰影 |
| `--da-shadow-hover` | 卡片 hover 時浮起 |
| `--da-shadow-modal` | 對話框、toast |
| `--da-radius-sm` | 標籤 |
| `--da-radius-md` | 按鈕、輸入框 |
| `--da-radius-icon` | 圖示容器 |
| `--da-radius-lg` | 卡片 |
| `--da-radius-pill` | 膠囊形 badge |
| `--da-radius-full` | 圓形 |
| `--da-transition-fast`、`-base`、`-slow` | 過渡，由快到慢 |

- 陰影在深色主題有另一組值。
- 過渡 token 已經包含曲線，寫成 `transition: color var(--da-transition-fast)`，後面不要再加 `ease`。

---

## 8. 共用元件與樣式

### 8.1 焦點框

`design-tokens.css` 對所有元素設了 `:focus-visible` 的外框，一般不需要自己寫。

例外是能用鍵盤操作、又寫了 Tailwind `focus:outline-none` 的元素：它會蓋掉這個外框，必須同時補上看得到的焦點樣式，例如 `focus-visible:ring-2` 配 `--da-color-focus-ring`。

### 8.2 Skip link

Hub 與每個工具頁的 `<body>` 開頭都有一個跳到主要內容的連結，樣式是 `design-tokens.css` 的 `.da-skip-link`。平常移到畫面外，取得焦點時才出現。工具頁的連結由 `tools/portal/src/pages/loader.js` 加上，跳到 ToolShell 的 `#tool-content`（載入失敗時跳到錯誤訊息），工具不必自己做。

### 8.3 網站頁首

三處共用近黑色的頁首，都有「文件」與「工具」兩個連結，目前所在的那個加底線。樣式在 `design-tokens.css` 的 `.da-site-header`、`.da-area-nav` 與 `.da-site-tools`。

- Hub：`docs/interactive/index.html`。
- 工具頁：共用外框 `_common/shell/ToolShell.jsx`，每個工具都有；下面一列是回 Hub 的連結與工具名稱。
- 文件站：Material 自己的頁首，由 `docs/overrides/partials/header.html` 加上兩個連結，顏色在 `docs/assets/extra.css`。

語言鈕與主題鈕在頁首裡。工具不要自己加主題鈕，也不要自己改 `data-theme` 或 `__da_theme_pref`。

### 8.4 Toast

- 破壞性操作成功後要提供復原：用 `_common/shell/shell-context.js` 的 `useUndoToast()`。
- 呼叫 API 的結果：參考 tenant-manager 的 `ApiNotificationToast.jsx`。

---

## 9. 新工具開發 Checklist

- [ ] **樣式只用 `var(--da-*)`**：不寫 hex、px 或 Tailwind 色票 class，見本文開頭的 TL;DR。
- [ ] **JSX 裡沒有 `<style>`**：`className` 與 `style` 表達不了的樣式（`@media`、`@keyframes`）寫在元件旁同名的 `.css`（`Foo.jsx` → `Foo.css`），不必 import，build 會接進 `tailwind.css`。執行期建立 `<style>`（JSX `<style>`、`createElement('style')`）會讓 build 失敗，因為 portal 的 CSP 沒有 `style-src 'unsafe-inline'`，瀏覽器會擋下。
- [ ] **兩種主題都看過**：不寫 `dark:`，也不寫 `@media (prefers-color-scheme: dark)`，後者跟著作業系統，不跟主題鈕。
- [ ] **鍵盤焦點看得到**：見 [§8.1](#81-焦點框)。
- [ ] **狀態不只靠顏色**：等級、成功或失敗同時有符號或文字，並能被朗讀，見 [§3.7](#37-無障礙狀態不能只靠顏色)。
- [ ] **`localStorage` 讀寫包 `try`／`catch`**：瀏覽器可能禁用它。
- [ ] **登記到 `docs/assets/tool-registry.yaml`**：填 `key`、`file:`、`icon:`、`journey_phase:` 等欄位。build entry 與 Hub 卡片都由它產生，沒有第二份清單要同步。

---

## 10. 舊程式碼遷移

還沒遷完的違規逐檔記在 `tools/portal/eslint-suppressions.json`，只准減少。挑 token 的準則見 [`lint-policy.md`](lint-policy.md) 的〈Design-token migration 準則〉；遷完跑 `make eslint-suppressions`，把更新後的記錄一起提交。

先看這個值代表什麼，再選 token，不要只找數值相同的。

**遷移前：**

```jsx
<div style={{ color: '#1f2937', backgroundColor: '#f3f4f6', padding: '16px 24px', marginBottom: '12px' }}>
  Alert severity
</div>
```

**遷移後：**

```jsx
<div style={{
  color: 'var(--da-color-fg)',
  backgroundColor: 'var(--da-color-surface-hover)',
  padding: 'var(--da-space-4) var(--da-space-6)',
  marginBottom: 'var(--da-space-3)'
}}>
  Alert severity
</div>
```

---

## 11. 修改 token

1. 在 `design-tokens.css` 改值或新增。新的色彩 token 要在 `:root` 與 `[data-theme="dark"]` 各寫一個值；文字色在註解寫明可以放在哪些底色上，以及對比值。
2. 錯誤、警告與次要文字的對比由 `tools/portal/tests/design-token-text-contrast.test.ts` 計算，跑 `make test-portal` 確認。其他配對沒有這項測試，要自己算。
3. 刪除或改名時，pre-commit 的 `undefined-tokens-check` 會列出 `docs/` 與 `tools/portal/src/` 裡還在引用舊名的地方。
4. 新增 token 類別或用途改變時，更新本文 §2 到 §7。
5. 變更記錄寫成 `changelog.d/` 片段檔，格式見 [`changelog.d/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/changelog.d/README.md)。

---

## 相關文件

- [ADR-500](../adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md) — 為什麼只用 token、為什麼只認 `[data-theme]`，以及 ESLint 規則的細節
- [`dev-rules.md`](dev-rules.md) — S1 到 S6 是前端相關的規則
- [`docs/assets/design-tokens.css`](../assets/design-tokens.css) — token 定義
- [`docs/assets/tool-registry.yaml`](../assets/tool-registry.yaml) — 互動工具註冊表
- [`docs/interactive/index.html`](../interactive/index.html) — Tools Hub
- [`docs/assets/jsx-loader.html`](../assets/jsx-loader.html) — 工具頁
