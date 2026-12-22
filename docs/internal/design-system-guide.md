---
title: "Design System Guide"
tags: [documentation, internal, design]
audience: [maintainers]
version: v2.9.0
lang: zh
---

# 設計系統指南 v2.6.0

## TL;DR / Quick Start

**SSOT**: `docs/assets/design-tokens.css` — 所有色彩、間距、字型、陰影統一在此定義。

**新增 JSX 工具必做 3 件事**:
1. 色彩用 `var(--da-color-*)` token，**禁止 hardcoded hex**（如 `#64748b`），也**禁止寫死的 Tailwind 色票 class**（任何預設色系含 `gray-*`，以及 `white`／`black`；見 [dev-rules S1](dev-rules.md)）
2. 間距用 `var(--da-space-*)` 或 8px grid 倍數，**禁止任意 px**（沒有對應 token 的布局常數，在上一行寫 `// eslint-disable-next-line da/no-hardcoded-px -- <理由>`；新增這種豁免後跑 `make eslint-suppressions`，把重生的 `tools/portal/eslint-directive-baseline.json` 一起提交）
3. 跑 `make lint-portal-eslint` 確認 0 violation（`tools/portal/eslint-rules/ratchet-rules.json` 列的每條 ESLint 規則；新檔不在 `eslint-suppressions.json`，每條規則的計數都必須為 0）

**主題切換**: 用 `[data-theme="dark"]` selector，**禁止 Tailwind `dark:` prefix**（DEC-F 決策）

**常用 Token 速查**:
| 用途 | Token | Light 值 |
|------|-------|---------|
| 主文字 | `--da-color-fg` | `#1a1a2e` |
| 次要文字 | `--da-color-muted` | `#475569` |
| Tag 背景文字 | `--da-color-tag-fg` | `#475569` |
| 強調色 | `--da-color-accent` | `#2563eb` |
| 卡片背景 | `--da-color-card-bg` | `#ffffff` |
| 基礎間距 | `--da-space-1` ~ `--da-space-8` | 4px ~ 64px |

**⚠️ 對比度陷阱**: `--da-color-muted` 放在 `--da-color-tag-bg` 上不過 AA（4.2:1），改用 `--da-color-tag-fg`（5.9:1）。

> 完整規範見以下各章節。新工具開發 Checklist → §9，舊工具遷移 → §10。

---

## 1. 設計系統概覽

### 問題背景
v2.5.0 存在三套平行的 CSS 系統，導致色彩、間距、字型等 design token 分散在多個檔案中：
- index.html（Tools Hub）的內嵌 CSS
- jsx-loader.html（JSX 工具載入器）的內嵌 CSS
- 各個 JSX 工具的 inline 樣式

此架構造成維護困難、一致性低、重複定義等問題。

### v2.6.0 解決方案
建立統一的 SSOT（Single Source of Truth）：**`docs/assets/design-tokens.css`**

兩個消費端均透過 `<link rel="stylesheet">` 載入此檔案：
- **index.html** (Tools Hub)：`<link href="../assets/design-tokens.css" rel="stylesheet" />`
- **jsx-loader.html** (JSX 工具載入器)：`<link href="../assets/design-tokens.css" rel="stylesheet" />`

所有 JSX 工具直接使用 CSS Custom Properties（var()），無需感知載入機制。

---

## 2. Token 命名規範

### 命名模式
```
--da-{category}-{element}-{modifier}
```

### 命名要素說明

| 位置 | 說明 | 範例 |
|------|------|------|
| `da` | Prefix，代表 Dynamic Alerting | 所有 token 必備 |
| `{category}` | token 類別（見下表） | color, space, font, shadow 等 |
| `{element}` | 應用對象或邏輯分組 | primary, secondary, muted, 或 text, border, bg 等 |
| `{modifier}` | 可選，進一步細化（如深淺變化或狀態） | hover, disabled, light, dark 等 |

### 支援的 Categories

| Category | 用途 | 命名示例 |
|----------|------|---------|
| `color` | 色彩（語義色、icon 類別色、operational mode 色等） | `--da-color-accent`, `--da-color-success-light` |
| `space` | 間距（基於 8px grid） | `--da-space-xs`, `--da-space-md-lg` |
| `font` | 字型（family、size、weight、line-height） | `--da-font-family-sans`, `--da-font-size-lg` |
| `shadow` | 陰影 | `--da-shadow-subtle`, `--da-shadow-modal` |
| `radius` | 圓角半徑 | `--da-radius-md`, `--da-radius-full` |
| `transition` | 過渡動畫時間 | `--da-transition-fast`, `--da-transition-slow` |

### 命名原則
1. **簡潔清晰**：避免過長的名稱，但要能自解釋
2. **分層結構**：从全局 → 分類 → 具體對象，逐層細化
3. **狀態修飾**：hover、disabled、focus 等狀態放在名稱末尾
4. **無內容涵義**：不使用 "blue", "red" 等顏色名稱；改用 "primary", "success", "error" 等語義名稱
5. **深淺變化**：統一用 "light" / "dark" 後綴表示深淺，不用 "10", "100" 等數字

---

## 3. 色彩系統

### 3.1 Light / Dark 主題色彩

整個設計系統支援淺色（Light）及深色（Dark）主題，每個色彩 token 在兩套主題中均有定義。

#### 主要色彩家族

**Accent（強調色）**
- `--da-color-accent`：主按鈕、強調文字、active tab（canonical 替代原 `--da-color-primary`）
- `--da-color-accent-hover`：hover 狀態強調色
- `--da-color-accent-soft`：淺底背景（例：selected row tint、alert info block）
- `--da-color-accent-fg`：放在 accent 底色上的前景文字

**Hero（深色 hero 區塊專屬）**
- `--da-color-hero-bg` / `--da-color-hero-fg`：深色 hero card 的底/文字
- `--da-color-hero-muted`：deep navy (#0f172a) 上 7.2:1 AA pass；**不得**用於 light bg（TRK-207）
- `--da-color-hero-accent`：hero 內部的 accent highlight

**Tile（淺色 tile / SVG 白底專屬）**
- `--da-color-tile-muted`：white / hsl(x, 60%, 90%) 上 4.83:1 AA pass；用於 heatmap cell、SVG 文字（PR#1c token-split）

**Muted（中性次要文字）**
- `--da-color-muted`：次要文字、placeholder；WCAG AA compliant on `#fafbfc`/white

**Background 與 Foreground**
- `--da-color-bg`：頁面背景色
- `--da-color-bg-elevated`：卡片、dropdown 背景色
- `--da-color-fg`：正文前景色（文字）
- `--da-color-fg-muted`：次級文字（如 label、hint）
- `--da-color-border`：邊框色
- `--da-color-border-subtle`：細線邊框色

> **Token 歷史**：v2.8.0 Phase .a PR #34（Token Audit）將 `primary/secondary/*-light/*-dark` 家族收斂為 `accent/hero-*/tile-*` 語義命名空間；PR#1c（`ec21f13`）完成 `hero-muted` ↔ `tile-muted` token-split（詳見 dev-rules.md §S5 + TRK-207）。若看到舊 `--da-color-primary` 引用，為遷移殘留，請 refactor 為 `--da-color-accent`。#444 Phase 1 token 遷移的工作文件已歸檔於 [`token-migration-cheatsheet.md`](token-migration-cheatsheet.md)。

### 3.2 語義色（Semantic Colors）

用於傳達消息、狀態、反饋：

| Token | Light 模式 | Dark 模式 | 使用場景 |
|-------|-----------|---------|---------|
| `--da-color-success` | #10b981 | #34d399 | 成功、通過、綠燈 |
| `--da-color-success-light` | #d1fae5 | #065f46 | Success 背景色 |
| `--da-color-warning` | #f59e0b | #fbbf24 | 警告、注意、黃燈 |
| `--da-color-warning-light` | #fef3c7 | #78350f | Warning 背景色 |
| `--da-color-error` | #ef4444 | #f87171 | 錯誤、危險、紅燈 |
| `--da-color-error-light` | #fee2e2 | #7f1d1d | Error 背景色 |
| `--da-color-info` | #3b82f6 | #60a5fa | 資訊提示、藍燈 |
| `--da-color-info-light` | #dbeafe | #1e3a8a | Info 背景色 |

### 3.3 Icon 類別色

為不同功能類別的 Icon 預定義色彩：

| Token | Light 模式 | Dark 模式 | 類別 |
|-------|-----------|---------|------|
| `--da-color-icon-validation` | #10b981 | #34d399 | 驗證、validation |
| `--da-color-icon-cli` | #f59e0b | #fbbf24 | CLI 工具、terminal |
| `--da-color-icon-rules` | #8b5cf6 | #a78bfa | Rule Pack、告警規則 |
| `--da-color-icon-wizard` | #ec4899 | #f472b6 | Wizard、引導工具 |
| `--da-color-icon-dashboard` | #6366f1 | #818cf8 | Dashboard、儀表板 |
| `--da-color-icon-chart` | #db2777 | #f472b6 | Chart、圖表分析 |

> Each icon token 配套有 `*-bg` variant（light-tinted 背景），命名 `--da-color-icon-<category>-bg`。使用時前景 token + 背景 token 一組搭配，避免自行湊色破壞對比度契約。

### 3.4 Journey 色（告警解決旅程）

標記告警解決旅程中的不同階段。**命名注意**：v2.8.0 前稱 `phase-*`，已統一改為 `journey-*`（舊名 deprecated）。

| Token | Light 模式 | Dark 模式 | 對應階段 |
|-------|-----------|---------|---------|
| `--da-color-journey-deploy` | #9d174d | #f472b6 | Deploy、部署階段 |
| `--da-color-journey-configure` | #1d4ed8 | #93c5fd | Configure、配置階段 |
| `--da-color-journey-monitor` | #065f46 | #6ee7b7 | Monitor、監控階段 |
| `--da-color-journey-troubleshoot` | #92400e | #fcd34d | Troubleshoot、排故階段 |
| `--da-color-journey-reference` | #6d28d9 | #c4b5fd | Reference、參考文件 |

> 每個 journey token 皆有 `*-bg` variant（rgba tinted），用於 card border + badge 底。詳值以 `docs/assets/design-tokens.css` 為 SSOT。

### 3.5 Operational Mode 色

表示告警的三態運營模式：

| Token | Light 模式 | Dark 模式 | 對應模式 |
|-------|-----------|---------|---------|
| `--da-color-mode-normal` | #10b981 | #34d399 | Normal（正常運營） |
| `--da-color-mode-silent` | #f59e0b | #fbbf24 | Silent（靜默模式） |
| `--da-color-mode-maintenance` | #ef4444 | #f87171 | Maintenance（維護模式） |

### 3.6 Dependency-graph 節點分類色（#444）

`dependency-graph` 工具以節點類型（infra / database / middleware / runtime /
custom）區分 Rule Pack。此為**獨立語意軸**，與上方 icon / journey / mode 不重疊。
每類 **3 個 role**：`bg`＝飽和主色（選中節點填色 + 節點外框）、`light`＝軟底（未選中
節點填色）、`text`＝節點 label 文字色。

| Token 前綴 | bg（L／D） | light（L／D） | text（L／D） | 類別 |
|-----------|-----------|--------------|-------------|------|
| `--da-color-dep-infra-*` | #3b82f6／#60a5fa | #dbeafe／#1e3a5f | #1e40af／#bfdbfe | 基礎設施（K8s/node/etcd…） |
| `--da-color-dep-database-*` | #10b981／#34d399 | #d1fae5／#064e3b | #065f46／#a7f3d0 | 資料庫 |
| `--da-color-dep-middleware-*` | #f59e0b／#fbbf24 | #fef3c7／#451a03 | #92400e／#fde68a | 中介層（Kafka/Nginx…） |
| `--da-color-dep-runtime-*` | #8b5cf6／#a78bfa | #ede9fe／#2e1065 | #5b21b6／#ddd6fe | 執行期（JVM…） |
| `--da-color-dep-custom-*` | #6b7280／#9ca3af | #f3f4f6／#374151 | #374151／#e5e7eb | 自訂 |

> Dark 值依本檔 light→dark 慣例推導：`bg`→brand-400、`light`→該色相既有 soft-dark
> 值、`text`→bright-200（在深 `light` 底上 WCAG-AA ≥7:1）。`text` 套在 `light` 底為
> 設計契約配對，勿自行湊色。SSOT 以 `docs/assets/design-tokens.css` 為準。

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

### 4.1 Attribute vs Class

本設計系統使用 **`[data-theme]` attribute**（而非 class），理由：
- 避免與 Tailwind、Bootstrap 等框架的 `class="dark"` 衝突
- 更清晰地表達「這是一個聲明式的系統狀態」，而非「樣式修飾符」
- CSS selector 的特異性更明確

### 4.2 三態主題切換

用戶可選擇三種主題偏好：

```javascript
// Light 模式
document.documentElement.dataset.theme = 'light';

// Dark 模式
document.documentElement.dataset.theme = 'dark';

// System（跟隨系統設定）
document.documentElement.dataset.theme = 'system';
```

當設為 `system` 時，JavaScript 應監聽 `prefers-color-scheme` 媒體查詢，並動態切換 CSS 變數：

```javascript
const systemTheme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
// 應用對應的 CSS 變數集合
```

### 4.3 狀態持久化

用戶選擇的主題偏好應存儲在 localStorage，鍵名為 `__da_theme_pref`：

```javascript
// 保存用戶選擇
localStorage.setItem('__da_theme_pref', 'dark');

// 初始化時讀取
const savedTheme = localStorage.getItem('__da_theme_pref') || 'system';
document.documentElement.dataset.theme = savedTheme;
```

### 4.4 Fallback 機制

若 localStorage 不可用（如隱私瀏覽模式），應 fallback 至內存變數：

```javascript
let themePreference = 'system'; // 內存變數
try {
  themePreference = localStorage.getItem('__da_theme_pref') || 'system';
} catch (e) {
  // localStorage 不可用，保持內存變數
}
document.documentElement.dataset.theme = themePreference;
```

### 4.5 初始化時序

為避免頁面載入時出現色彩閃爍（Flash of Unstyled Content），主題切換的初始化代碼**必須放在 `<head>` 中**，並在 CSS 和其他 JavaScript 載入前執行：

```html
<!DOCTYPE html>
<html>
<head>
  <script>
    // 提前初始化主題，避免 FOUC
    (function() {
      const saved = localStorage.getItem('__da_theme_pref') || 'system';
      document.documentElement.dataset.theme = saved;
      if (saved === 'system') {
        const dark = window.matchMedia('(prefers-color-scheme: dark)').matches;
        document.documentElement.dataset.theme = dark ? 'dark' : 'light';
      }
    })();
  </script>
  <link rel="stylesheet" href="../assets/design-tokens.css" />
  <!-- 其他 CSS -->
</head>
<body>
  <!-- 頁面內容 -->
</body>
</html>
```

---

## 5. 間距系統 (8px Baseline Grid)

整個設計系統基於 **8px baseline grid**，確保所有間距都能對齐至 8 的倍數。

### 間距 Token 列表

| Token | 像素值 | 使用場景 |
|-------|--------|---------|
| `--da-space-xs` | 4px | Icon 內間距、極小元素間隙 |
| `--da-space-sm` | 8px | 按鈕內間距（水平）、緊密間隔 |
| `--da-space-md` | 16px | 卡片內間距、標準間隔 |
| `--da-space-lg` | 24px | section 間隔、寬鬆間隔 |
| `--da-space-xl` | 32px | 頁面邊距、大間隔 |
| `--da-space-2xl` | 48px | hero section、大幅度間隔 |
| `--da-space-3xl` | 64px | 頁面頂層間隔、超大間隔 |

### 複合間距

某些場景需要 vertical + horizontal 組合：

```css
/* 範例：卡片標準內間距 */
padding: var(--da-space-md) var(--da-space-lg);
/* 相當於 16px (上下) + 24px (左右) */
```

---

## 6. Typography（文字系統）

### 6.1 字型家族

| Token | 設定值 | 用途 |
|-------|--------|------|
| `--da-font-family-sans` | `-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif` | 正文、標題、UI 文字 |
| `--da-font-family-mono` | `"SF Mono", Monaco, "Cascadia Code", "Roboto Mono", Menlo, Courier, monospace` | 代碼、CLI 命令、metric 顯示 |

### 6.2 字型大小（7 階）

| Token | 像素值 | 用途 |
|-------|--------|------|
| `--da-font-size-xs` | 12px | 輔助文字、badge、細小標籤 |
| `--da-font-size-sm` | 14px | label、hint、次級文字 |
| `--da-font-size-md` | 16px | 正文、多數 UI 文字（**默認值**） |
| `--da-font-size-lg` | 18px | 卡片標題、強調文字 |
| `--da-font-size-xl` | 20px | section 標題（`<h3>` 級） |
| `--da-font-size-2xl` | 24px | 頁面標題（`<h2>` 級） |
| `--da-font-size-3xl` | 32px | Hero 標題（`<h1>` 級） |

### 6.3 字型權重

| Token | 值 | 使用場景 |
|-------|-----|---------|
| `--da-font-weight-regular` | 400 | 正文、預設文字 |
| `--da-font-weight-medium` | 500 | label、較強調的文字 |
| `--da-font-weight-semibold` | 600 | 小標題、強調 |
| `--da-font-weight-bold` | 700 | 主標題、重點突出 |

### 6.4 行高

| Token | 值 | 備註 |
|-------|-----|------|
| `--da-line-height-tight` | 1.2 | 標題、緊密排版 |
| `--da-line-height-normal` | 1.5 | 正文、多數情況 |
| `--da-line-height-relaxed` | 1.75 | 長文本、易讀性優先 |

### 6.5 預設字型樣式

所有 JSX 工具應在根元素套用：
```css
font-family: var(--da-font-family-sans);
font-size: var(--da-font-size-md);
font-weight: var(--da-font-weight-regular);
line-height: var(--da-line-height-normal);
color: var(--da-color-fg);
```

---

## 7. Shadow（陰影）/ Radius（圓角）/ Transition（過渡）

### 7.1 陰影系統（3 層）

| Token | CSS 值 | 使用場景 |
|-------|--------|---------|
| `--da-shadow-subtle` | `0 1px 2px rgba(0, 0, 0, 0.05)` | 細微陰影、hover 狀態 |
| `--da-shadow-hover` | `0 4px 6px rgba(0, 0, 0, 0.1), 0 1px 3px rgba(0, 0, 0, 0.08)` | 按鈕 hover、卡片浮起 |
| `--da-shadow-modal` | `0 20px 25px rgba(0, 0, 0, 0.15), 0 10px 10px rgba(0, 0, 0, 0.12)` | Modal、dropdown、overlay |

### 7.2 圓角系統（5 等）

| Token | 像素值 | 使用場景 |
|-------|--------|---------|
| `--da-radius-sm` | 2px | 細微邊框、icon 邊角 |
| `--da-radius-md` | 6px | 按鈕、輸入框、卡片（**常用**） |
| `--da-radius-icon` | 8px | Icon 容器、badge |
| `--da-radius-lg` | 12px | 大卡片、modal |
| `--da-radius-pill` | 9999px | 膠囊形、全圓形按鈕 |
| `--da-radius-full` | 50% | 完全圓形（如 avatar） |

### 7.3 過渡時間（3 速度）

| Token | 毫秒 | 使用場景 |
|-------|------|---------|
| `--da-transition-fast` | 150ms | 快速回應、icon 變化 |
| `--da-transition-base` | 300ms | 標準過渡（**常用**）、顏色變化 |
| `--da-transition-slow` | 500ms | Modal 出入、大幅動畫 |

---

## 8. 全局 Utilities

### 8.1 Focus-visible（統一焦點指示）

所有互動元素（`button`, `a`, `input`, `select` 等）的 `:focus-visible` 樣式已在 `design-tokens.css` 中全局定義，無需各檔案重複實作：

```css
/* design-tokens.css 中的全局定義 */
*:focus-visible {
  outline: 2px solid var(--da-color-accent);
  outline-offset: 2px;
}
```

新工具**不需要**在自己的 CSS 中重複定義焦點樣式。

### 8.2 Skip Link（`.da-skip-link`）

為輔助技術提供快速導航鏈接，應在每個 HTML 頁面的 `<body>` 最開始放置：

```html
<a href="#main-content" class="da-skip-link">Skip to main content</a>
<main id="main-content">
  <!-- 主要內容 -->
</main>
```

`.da-skip-link` 預設隱藏，但在焦點時出現（`:focus-visible` 狀態下可見）。

### 8.3 主題切換按鈕（`.da-theme-toggle`）

推薦在 Hub 或工具頁面放置主題切換控件：

```html
<button class="da-theme-toggle" aria-label="Toggle dark mode">
  <!-- 日/月 icon，根據當前主題顯示 -->
</button>
```

此按鈕應綁定以下邏輯：
```javascript
const button = document.querySelector('.da-theme-toggle');
button.addEventListener('click', () => {
  const current = document.documentElement.dataset.theme;
  const next = current === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  localStorage.setItem('__da_theme_pref', next);
});
```

### 8.4 Toast 通知（`.da-toast`）

用於短暫通知消息，支援多種變體（success, warning, error, info）：

```html
<div class="da-toast da-toast-success">
  操作成功！
</div>
```

CSS 中應包含：
- 自動淡出動畫（3-4 秒後消失）
- 固定位置（右下角或頂部中心）
- 適當的內間距和圓角
- 語義色背景（根據 `da-toast-*` 變體）

---

## 9. 新工具開發 Checklist

開發新的互動工具時，務必遵循以下清單：

### ✅ 必做項目

- [ ] **使用 `var(--da-*)`**：所有色彩、間距、字型、陰影均使用 CSS Custom Property，禁止 hardcoded hex colors（如 `#3b82f6`）、pixel 值（如 `margin: 16px`）等

- [ ] **JSX 檔案中無 CSS import、無 `<style>`**：`jsx-loader.html` 已自動載入 `design-tokens.css`。`className`／inline `style` 表達不了的樣式（`:hover`、`@media`、`@keyframes`）寫在元件旁同名的 `.css`（`Foo.jsx` → `Foo.css`），build 會接進 `tailwind.css`，內容只參考全局 token、勿重複定義。執行期建立 `<style>`（JSX `<style>`、`createElement('style')`）會讓 build 失敗：portal image 的 CSP 沒有 `style-src 'unsafe-inline'`（#4984），這種樣式會被瀏覽器擋下

- [ ] **焦點樣式自動支援**：無需在各工具中實作 `:focus-visible`，全局已定義

- [ ] **Dark mode 自動支援**：所有 token 已在 Light/Dark 兩套主題中定義，只要使用 `var(--da-*)` 即自動適配主題。無需編寫 `@media (prefers-color-scheme: dark)` 媒體查詢

- [ ] **狀態不只靠顏色**：等級、成功或失敗同時有符號或文字，並能被朗讀（見 [§3.7](#37-無障礙狀態不能只靠顏色)）

- [ ] **更新 tool-registry.yaml**：在 `docs/assets/tool-registry.yaml` 中註冊新工具（`file:`、metadata、icon 等）；build entry、Hub 卡片與自訂流程都由它產生，沒有第二份清單要同步

### ⚠️ 常見陷阱

1. **Inline color 而非 var()**：`<div style="color: #333;">` ❌ 應改為 `<div style="color: var(--da-color-fg);">` ✅

2. **忘記 rgba 適配**：在 Dark 模式中，opacity 可能需調整。使用 token 時應信任 token 已為兩套主題優化

3. **`class="dark"` 衝突**：若工具引用了 Tailwind 或其他框架的 `dark:` prefix，應改為 `[data-theme="dark"]` 選擇符，並確保選擇符優先級正確

4. **localStorage 未妥善 fallback**：某些隱私瀏覽模式禁用 localStorage，應實作 try-catch

---

## 10. 舊工具遷移指引

對於 v2.9.0 遺留的 hardcoded CSS 工具，遷移步驟如下：

### 10.1 色彩遷移

將 inline hex colors 或 CSS 中的硬編碼色彩替換為 token：

**Before:**
```jsx
<div style={{ color: '#1f2937', backgroundColor: '#f3f4f6' }}>
  Alert severity
</div>
```

**After:**
```jsx
<div style={{
  color: 'var(--da-color-fg)',
  backgroundColor: 'var(--da-color-bg-elevated)'
}}>
  Alert severity
</div>
```

### 10.2 間距遷移

將 hardcoded spacing 值改為 token：

**Before:**
```jsx
<div style={{ padding: '16px 24px', marginBottom: '12px' }}>
  Content
</div>
```

**After:**
```jsx
<div style={{
  padding: 'var(--da-space-md) var(--da-space-lg)',
  marginBottom: 'var(--da-space-sm)'
}}>
  Content
</div>
```

### 10.3 焦點樣式遷移

移除各工具中自行定義的 `:focus-visible`（已在全局提供）：

**Before:**
```css
.my-button:focus-visible {
  outline: 2px solid #3b82f6;
  outline-offset: 2px;
}
```

**After:**
```css
/* 刪除此規則，依賴全局 *:focus-visible */
```

### 10.4 向下相容性

**index.html（Tools Hub）** 應保留 legacy 色彩別名，以支援尚未遷移的工具：

```css
/* index.html 中的 legacy aliases */
:root {
  --bg: var(--da-color-bg);
  --fg: var(--da-color-fg);
  --primary: var(--da-color-accent);
  --success: var(--da-color-success);
  --warning: var(--da-color-warning);
  --error: var(--da-color-error);
  /* 等等... */
}
```

新工具應直接使用 `--da-*`；舊工具在遷移期間可繼續使用 legacy aliases。

---

## 11. 檔案結構

```
docs/
├── assets/
│   ├── design-tokens.css          ← 唯一 SSOT
│   ├── tool-registry.yaml         ← 工具 metadata
│   └── ...
├── interactive/
│   └── index.html                 ← Tools Hub（消費方）
└── jsx-loader.html                ← JSX 工具載入器（消費方）
```

---

## 12. 版號與維護

此設計系統隨平台整體版本升級。當 v2.6.0 升級至 v2.7.0 時：

1. 更新 `design-tokens.css` 內的 token 值（若有調整）
2. 更新此文件（`design-system-guide.md`）的 `version` frontmatter
3. 在 `CHANGELOG.md` 記錄設計系統變更
4. 若新增 token category，更新本文 § 3-7 的對照表
5. 運行 `make lint-docs` 確保文件品質

---

## 相關文件

- [`docs/assets/design-tokens.css`](../assets/design-tokens.css) — Token 定義（SSOT）
- [`docs/assets/tool-registry.yaml`](../assets/tool-registry.yaml) — 互動工具註冊表
- [`docs/interactive/index.html`](../interactive/index.html) — Tools Hub
- [`docs/assets/jsx-loader.html`](../assets/jsx-loader.html) — JSX 工具載入器
- [`docs/internal/tool-map.md`](tool-map.md) — 所有工具清單
- [`CHANGELOG.md`](../CHANGELOG.md) — 版本歷程

---

**最後更新**：v2.9.0
**作者群**：Dynamic Alerting 核心團隊
