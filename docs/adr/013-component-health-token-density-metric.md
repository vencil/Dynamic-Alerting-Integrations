---
title: "ADR-013: 元件健康 Tier 評分，與 Tailwind 色票的每檔計數 baseline"
tags: [adr, metrics, component-health, design-tokens, tier-scoring, v2.7.0]
audience: [frontend-developers, platform-engineers, maintainers]
version: v2.9.0
lang: zh
id: ADR-013
tracking_kind: adr
status: accepted
domain: dx
created_at: 2026-04-18
updated_at: 2026-12-04
---
# ADR-013: 元件健康 Tier 評分，與 Tailwind 色票的每檔計數 baseline

> **Language / 語言：** **中文 (Current)** | [English](./013-component-health-token-density-metric.en.md)

## 狀態

✅ **Accepted**（v2.7.0, 2026-04-16）

2026-11-24 修訂：改寫為現行行為。決策不變。

2026-12-01 修訂：決策 2 改為「新增色票一律擋、舊的不強制改；進度以每檔計數呈現」，由 ESLint 規則與 ESLint 內建的 bulk suppressions 執行，並寫入終態與它的觸發條件。比例指標 `token_density` 不再是進度指標。

2026-12-01 修訂：某檔被豁免指令壓住的色票數上升、或出現 base 沒有的理由時，diff 檢查由只列出改為失敗；作者認定合法時在 PR 描述寫 `bypass-lint: palette-exemption` 放行。

2026-12-02 修訂：新增決策 4，寫死的 hex 色碼、inline style 裡的 px、飽和的 error／warning token 當文字色，改用同一套 ESLint 規則加 bulk suppressions；每條規則各自計數、各有一個 bypass 名稱。原本的 Python 逐行 lint 與它的 `/* token-exempt */` 標記不再使用。diff 檢查與 make 目標改成不限色票的名稱。把規則移出 ratchet（或改名）也擋，要以 base 給該規則的 bypass 名稱放行。

2026-12-04 修訂：Tailwind 改在 portal 建置時產生 CSS（見 [ADR-015](./015-data-theme-single-track-dark-mode.md)），終態的 `theme.colors` 改寫在 `tools/portal/tailwind.config.mjs`，不再寫在 jsx-loader。決策不變。

## 決策

1. **Tier 分級改用五項訊號相加，不再只看「被幾份文件引用」**（registry 的 `appears_in`）。`appears_in` 仍照抄進輸出，但不計分。這部分由 `scripts/tools/dx/scan_component_health.py` 掃描 `docs/assets/tool-registry.yaml` 註冊的每個 portal 互動工具產出。
2. **寫死的 Tailwind 色票 class 只准減少：任何檔的色票數高於記錄就擋，舊的不強制改；遷移進度以每檔計數呈現。** 計數由 ESLint 規則 `da/no-tailwind-palette` 做，每檔容許的上限記在 ESLint 的 bulk suppressions 檔，掃描器直接讀那份檔，不另外計數。 色票 class 指 `text-gray-600`、`bg-red-50`、`text-white` 這類直接寫死顏色的 Tailwind class，深色主題下不會翻色；design token 指 `var(--da-color-…)` 這類會隨 `[data-theme="dark"]` 翻色的 CSS 變數。
3. **終態**：色票的 suppressions 加總歸零、且所有豁免的行都已改成 token 或有對應的 theme color 時，`tools/portal/tailwind.config.mjs` 設 `theme.colors` 只留 token，連字串拼接出來的 class 也在機制上封死。這一步尚未執行，觸發條件見下文。
4. **寫死的 hex 色碼、inline style 裡的 px、飽和的 error／warning token 當文字色，用同一套機制。** 三條 ESLint 規則 `da/no-hardcoded-hex`、`da/no-hardcoded-px`、`da/no-saturated-text-token` 與色票規則共用設定、檢查範圍、bulk suppressions 與 diff 檢查：既有的記在 suppressions 裡，任何檔任何規則的計數上升就擋，每條規則各自計數。計數不記位置，同檔同規則一減一增擋不到（見「後果與已知限制」）。哪些規則走這套機制只記在 `tools/portal/eslint-rules/ratchet-rules.json` 一處，它同時給每條規則一個 bypass 名稱。

### Tier 分級

分數是五項訊號直接相加（等於每項權重都是 1，程式裡沒有權重參數）：

| 訊號 | 分數 | 判斷方式 |
|---|---|---|
| LOC（行數） | 0–3 | ≥800 → 3、≥400 → 2、≥200 → 1、其餘 0 |
| Audience（受眾） | 0–2 | registry 的 `audience` 同時有 `tenant` 與其他受眾 → 2；有兩種以上受眾但沒有 `tenant` → 1；其餘 0 |
| Phase（使用旅程階段） | 0–2 | registry 的 `journey_phase` 是 `deploy`／`configure` → 2；`monitor`／`troubleshoot` → 1；其餘 0 |
| Writer（會不會寫入） | 0 或 2 | 工具 key 含 wizard、manager、editor、setup、generator、heatmap、playground 其中一個字，或原始碼有送出寫入的痕跡（`onSubmit=`、帶 POST／PUT／PATCH／DELETE 的 `fetch(`、`apiCall`、`window.confirm(`）→ 2；否則 0 |
| Recency（最近修改） | -1～+1 | 檔案最後一次 commit 距今 ≤90 天 → +1；≤180 天 → 0；更久 → -1；查不到日期 → 0 |

分數 ≥7 為 Tier 1、4–6 為 Tier 2、≤3 為 Tier 3。兩種情況會標成 `Tier 3 (deprecation_candidate)`（建議淘汰的候選）：

- LOC < 100 且 Recency 為 -1：**先於**分數判斷，分數再高也一樣。
- 分數 ≤3，且 Writer 與 Audience 都是 0：只在已落到 Tier 3 時才套用。

```python {.quote src="scripts/tools/dx/scan_component_health.py"}
    is_stub_stale = loc < 100 and breakdown["recency"] < 0
    if is_stub_stale:
        return "Tier 3 (deprecation_candidate)", score, breakdown
    if score >= 7:
        return "Tier 1", score, breakdown
    if score >= 4:
        return "Tier 2", score, breakdown
    if breakdown["writer"] == 0 and breakdown["audience"] == 0:
        return "Tier 3 (deprecation_candidate)", score, breakdown
    return "Tier 3", score, breakdown
```

registry 標了 `status: archived` 的工具不評分：輸出 `tier: "Archived"`，除了 `total_registered_tools` 以外的所有彙總都排除它。下架流程與 `archive_candidates` 自動建議見 [`dev-rules.md`](../internal/dev-rules.md) 的 §T 工具生命週期。

### 範例：沒有任何文件引用，照樣是 Tier 1

registry 中 `threshold-heatmap` 的 `appears_in` 是空的；用舊的單一訊號，它會落在最低一級：

```yaml {.quote src="docs/assets/tool-registry.yaml"}
- key: threshold-heatmap
# ...
  file: interactive/tools/threshold-heatmap.jsx
  audience:
  - platform
  - domain
  - sre
# ...
  journey_phase: monitor
  hub_section: advanced
  appears_in: []
```

執行 `python3 scripts/tools/dx/scan_component_health.py --stdout --today 2026-12-01`，這個工具的輸出（節錄）：

```json
"tier": "Tier 1",
"tier_score": 7,
"tier_breakdown": {"loc": 2, "audience": 1, "phase": 1, "writer": 2, "recency": 1, "_total": 7},
"design_tokens": 99,
"tailwind_palette": 1,
"token_density_per_100_loc": 19.6,
"token_group": "A"
```

504 行 → LOC 2；三種受眾但沒有 `tenant` → Audience 1；`monitor` → Phase 1；key 含 heatmap → Writer 2；檔案在 `--today` 前 90 天內改過 → Recency 1。合計 7，Tier 1。Recency 隨 git 歷史與 `--today` 變動，別的 clone 上跑出來的這一項可能不同。

### 色票：新增一律擋，進度看每檔計數

**什麼算色票。** 名單只有一份，在 `tools/portal/eslint-rules/palette-rule.json`：色彩 utility（`bg-`、`text-`、`border-`，含邏輯方向的 `border-s-`／`border-e-`，`ring-`、`ring-offset-`、`from-`／`to-`／`via-`、`divide-`、`placeholder-`、`outline-`、`fill-`、`stroke-`、`shadow-` 等）後面接 Tailwind v3 預設的全部 22 個色系加色階（`slate` `gray` `zinc` `neutral` `stone` `red` `orange` `amber` `yellow` `lime` `green` `emerald` `teal` `cyan` `sky` `blue` `indigo` `violet` `purple` `fuchsia` `pink` `rose`，色階 50–950），或接 `white`／`black`。`md:`、`hover:` 這類前綴與 `/50` 這類透明度後綴照樣算；接在更長的字後面的不算（`border-ss-red-500`、`text-red-5000`）。`gray-*` 與其他色系一視同仁，沒有准用的中性色票。

**誰來數。** ESLint 規則 `da/no-tailwind-palette`（`tools/portal/eslint-rules/no-tailwind-palette.js`，設定在 `tools/portal/eslint.config.mjs`）走訪語法樹裡會進到畫面的字串：字串常值（含 JSX 屬性值）、template literal 的每一段固定文字、JSX 文字，每個色票報一次。哪裡是註解由 ESLint 的 parser 決定，所以註解裡的字不算，字串裡的 `/*` 也不會開出註解；`\r`、U+2028 這類換行後面的程式碼照樣算。字串用的是解碼後的值，`\u0074ext-red-500` 這種跳脫寫法也算。範圍是 `tools/portal/` 底下所有 JavaScript 系的檔（`.js`、`.jsx`、`.mjs`、`.cjs`、`.ts`、`.tsx`、`.mts`、`.cts`，TypeScript 那四種用 `@typescript-eslint/parser`），因為 esbuild 會打包 entry 匯入的任何檔，不限 `src/`。只排除兩處：`tools/portal/node_modules/`（npm 相依，不是我們的程式碼；`src/` 底下若有 `node_modules/` 照樣檢查）與 `tools/portal/tests/`（Vitest 測試，不會被打包）。build 的輸出在 `docs/assets/dist/`，不在這棵樹裡。範圍有沒有漏，由測試實際以 esbuild 的 metafile（build 讀過的每個檔的清單）打包全部 entry 來比對：任何 repo 內、非 `tools/portal/node_modules` 的輸入不在 lint 範圍內，測試就失敗；被打包的 JSON 檔 ESLint 不檢查，測試以 `JSON.parse` 解碼後檢查每個 key 與字串值，要求不含任何色票。檔頭的 YAML frontmatter 由一個 processor（ESLint 在 parse 前改寫原始碼的外掛點）換成等量的空行，與 build 的作法相同。parse 不過的檔是 ESLint 的錯誤，不會被當成 0。

**上限記在哪。** 既有的色票記在 ESLint 的 bulk suppressions 檔 `tools/portal/eslint-suppressions.json`（ESLint 9.24 起內建：`{檔案: {規則: {count: N}}}`，鍵是相對 `tools/portal` 的路徑）。ESLint 自己就會在兩種情況下失敗：某檔的報告數超過記錄的 count（結束碼 1，列出該檔全部的報告），以及某檔的報告少於記錄（結束碼 2，提示 prune）。所以遷掉色票、刪檔或改名之後要跑 `make eslint-suppressions`（先 `--prune-suppressions`，再對 `ratchet-rules.json` 的每條規則 `--suppress-rule`），與程式碼一起 commit。日常的檢查是 `make lint-portal-eslint`，pre-commit 與 CI 對應 `portal-eslint` 與 `eslint-suppressions-diff` 兩個 hook。

**為什麼還要比對 diff base。** `--suppress-rule` 會把當下所有報告寫進檔案，新加的色票也一起吸收。`scripts/tools/lint/check_eslint_suppressions.py` 補上這一塊：它只讀 JSON，把目前的 suppressions 與 diff base 上的那份逐檔、逐規則比較，任何檔的任何規則 count 上升就結束碼 1；一條規則減少抵不了另一條增加。改名的檔用 `git diff --name-status -M -z` 對回舊的鍵；diff base 上沒有的檔，base 的 count 算 0。suppressions 裡出現 `ratchet-rules.json` 以外的規則也擋。git、JSON 或 `ratchet-rules.json` 讀取失敗，結束碼 2。diff base 上還沒有這份檔時（引入它的那次變更），沒有東西可比，結束碼 0 並印出說明；某條規則在 diff base 的 `ratchet-rules.json` 裡還沒有時（引入那條規則的變更），它的 count 與豁免就是基準，列出但不比較。反過來，diff base 有、目前沒有的規則（從 ratchet 移出，或改名：改名等於移出加引入）結束碼 1，否則刪掉 json 那一行、suppressions 與豁免指令就能把整條規則拆掉；唯一的放行是 PR 描述寫 diff base 那份 `ratchet-rules.json` 給該規則的 bypass 名稱（改名後的新名稱不算）。diff base 沒有 `ratchet-rules.json` 時（它出現之前），只有色票規則受 ratchet 管，放行名稱是 `palette-exemption`。

**豁免。** 四條規則都一樣，在該行上一行寫（以色票為例）：

```js
// eslint-disable-next-line da/no-tailwind-palette -- 深色程式碼預覽
```

JSX 裡寫成 `{/* eslint-disable-next-line da/no-tailwind-palette -- 深色程式碼預覽 */}`。這是唯一接受的形式，由 `@eslint-community/eslint-plugin-eslint-comments` 與 ESLint 的 `reportUnusedDisableDirectives` 執行：沒寫 `--` 後的理由、整檔或整段停用（`/* eslint-disable */`）、其他指令形式或行內設定、指令沒有壓住任何報告，都是錯誤。diff 檢查另外用 ESLint 的 Node API 讀取改動過的檔在 base 與 head 上被指令壓住的報告（`suppressedMessages`），以檔與規則為單位比較被壓住的報告數：數量上升、或出現 base 沒有的理由時，列出該檔每個指令的行號、理由與壓住的數量（`檔案:行 -- 理由 (N 個)`），結束碼 1。比的是報告數而不是指令數，所以在已豁免的行多加色票、把指令搬到色票更多的行、一個指令壓住多行 template literal，只要讓該檔的總數上升，都會被擋（同檔內此消彼長的限制見下文）。哪些檔要比，由 ESLint 自己回答（`isPathIgnored` 與該檔的設定），Python 端不另抄一份範圍。

新增的豁免確實合法時，在 PR 描述（不是 commit 訊息）寫上 [`lint-policy.md`](../internal/lint-policy.md) §4 的 bypass 區塊，`reason:` 獨立一行。名稱依規則而定（`ratchet-rules.json`）：色票 `palette-exemption`、hex `hex-exemption`、px `px-exemption`、飽和 token 當文字色 `text-token-exemption`；一個名稱只放行它那條規則的豁免，兩條規則都增加就要寫兩個區塊。

```text
bypass-lint: palette-exemption
reason: 程式碼預覽在兩種主題下都刻意用深色底
```

檢查從環境變數 `PR_BODY` 讀 PR 描述：CI 的 Lint job 會設它；本地跑 pre-commit、`make lint-portal-eslint`、`make eslint-suppressions` 或 `make pr-preflight` 時，同樣以 `PR_BODY='…'` 帶入（直接執行腳本時也可用 `--pr-body-file`）。有這個區塊時仍列出上述清單，另印出理由，結束碼 0，由 reviewer 逐條確認。bypass 只放行豁免的增加：suppressions 的計數上升照樣結束碼 1。寫在同一行（`bypass-lint: palette-exemption — 理由`）、沒有 `reason:` 行、`reason:` 後面沒有看得到的字或只有 `<理由>` 這類佔位字、區塊所在段落有 `$`（GitHub 可能把它排成數學式），或寫成別支 lint、別條規則的名字，都不算；區塊只認 PR 描述最外層段落裡的，以 GitHub 自己的 Markdown 函式庫（cmark-gfm）轉出的畫面為準：寫在 HTML 註解、隱藏元素、註腳、code block、清單或引用裡的不算，因為 reviewer 在 PR 頁面上看不到它、或它只是引用的範例或摘要；轉出的 HTML 有沒收尾的註解、屬性或元素時，整份描述都不放行（完整規則見 lint-policy §4）。

bypass 對整支 PR 有效，不綁特定檔案或數量：寫上之後，這支 PR 後續再增加的豁免也一併放行，reviewer 要對照每次的清單。CI 的主 workflow 不因編輯 PR 描述而重跑，且讀的是觸發事件裡的 PR 描述：補上 bypass 後要再 push 一個 commit，重跑 job 讀不到新的描述。

**進度怎麼看。** suppressions 的加總就是剩下要遷的量；在 2026-12-01 的 head 上是 32 個檔、1513 處，與前一版 Python 計數器在同一棵樹上的結果逐檔相同。掃描器輸出的 `tailwind_palette` 就是該檔在 suppressions 裡的 count（不在檔裡為 0），`summary.palette_suppressions` 回報檔數與加總，所以掃描器與 lint 的數字一定相同。`token_group`（A／B／C 分組）保留為參考訊號，不擋任何東西，規則以程式為準：

```python {.quote src="scripts/tools/dx/scan_component_health.py"}
    if tokens >= 80 and tailwind_palette <= 5 and hex_hardcoded <= 5:
        return "A"  # mature
    if tokens >= 20:
        return "B"  # in-progress
    if tailwind_palette == 0 and hex_hardcoded == 0 and tokens == 0:
        return "N/A"  # stylistically trivial
    return "C"  # unmigrated
```

### 範例：在已有 4 處色票的檔案多加一個 gray

`tools/portal/src/interactive/tools/_common/format/severity.js` 在 suppressions 中記為 4：

```js {.quote src="tools/portal/src/interactive/tools/_common/format/severity.js"}
function severityBadgeClass(severity) {
  return severity === 'critical' ? 'bg-red-100 text-red-700' : 'bg-amber-100 text-amber-700';
}
```

在檔尾加一行 `export const DEMO = 'text-gray-500';` 後，在 `tools/portal` 執行 `npx eslint src/interactive/tools/_common/format/severity.js`，結束碼 1，輸出（節錄；超過上限時 ESLint 列出該檔的全部報告）：

```text
  19:36  error  raw Tailwind palette class 'bg-red-100' does not re-theme in dark mode — use a --da-color-* token (ADR-013)      da/no-tailwind-palette
  19:64  error  raw Tailwind palette class 'text-amber-700' does not re-theme in dark mode — use a --da-color-* token (ADR-013)  da/no-tailwind-palette
  23:21  error  raw Tailwind palette class 'text-gray-500' does not re-theme in dark mode — use a --da-color-* token (ADR-013)   da/no-tailwind-palette

✖ 5 problems (5 errors, 0 warnings)
```

改跑 `npx eslint . --suppress-rule da/no-tailwind-palette` 會把 count 寫成 5、ESLint 本身就過了；這時 `python3 scripts/tools/lint/check_eslint_suppressions.py` 結束碼 1：

```text
  src/interactive/tools/_common/format/severity.js: da/no-tailwind-palette count rose 4 -> 5 against the diff base
```

反過來，把第 19 行改成 token 而不更新 suppressions，ESLint 結束碼 2，印出 `There are suppressions left that do not occur anymore.`，並提示改跑 `--prune-suppressions`。

### 其他三條規則：hex、px、飽和 token 當文字色

三條規則和色票規則一樣只讀 parser 給的字串與物件屬性，註解一律不看，字串裡的 `/*`、`//` 不會讓後面的程式碼被略過。

px 規則的「style 物件」是：JSX `style={…}` 裡的物件字面值，經三元運算式、邏輯運算子 `&&` 與 `||`、函式呼叫的引數（`merge({ … })`）與物件內的展開（`...(open && { padding: 12 })`）取得的都算；以及名為 `style` 或以 `Style` 結尾的變數（`const badgeStyle = { … }`）。飽和 token 規則看前景鍵的整個值：三元運算式與 `&&`、`||` 的每個分支、template 的 `${…}`、函式呼叫的引數都算。

| 規則 | 報什麼 | 不報 |
|---|---|---|
| `da/no-hardcoded-hex` | 字串、template literal 固定段、JSX 文字裡的 3／4／6／8 位 hex 色碼 | `#fff`、`#000`、`#ffffff`、`#000000`；`&#8987;` 這類 HTML 實體；後面還接著字母、數字或 `-` 的（`#dba-alerts`） |
| `da/no-hardcoded-px` | style 物件裡，屬性值字串中的每個 px 長度，以及 React 會補上 px 的裸數字（`padding: 12`）。style 物件的範圍見表格前的說明。另外，字串或 template 裡 HTML 的 `style="…"` 屬性 | 0、1、2 px 以下（框線與細線）；`%`、`vh`、`em`、`rem`、`fr`、`ms` 等非 px 單位；React 不補 px 的屬性（`opacity`、`zIndex`、`flex`、`fontWeight`、`lineHeight` 等）；`--` 開頭的 CSS 變數；其他名稱的物件 |
| `da/no-saturated-text-token` | Tailwind class `text-[color:var(--da-color-error)]`（或 `-warning`）；`color`／`text`／`textColor` 屬性的值裡任何位置出現裸的 `var(--da-color-error)`／`-warning`（見表格前的說明）；字串裡的 CSS 宣告 `color: var(--da-color-error)` | `-error-text`、`-warning-text`（這就是修法）與 `-soft`；`background`、`border`、`stroke`、`fill` 等鍵；`info`、`success`（當文字已過 AA） |

飽和的 `--da-color-error` 與 `--da-color-warning` 在淺色頁面上當文字的對比是 3.76:1 與 2.15:1，低於 WCAG 1.4.3 的 AA 門檻 4.5:1；`-text` 版本是為文字驗過 AA 的顏色。

規則看得到的範圍有界線，下列寫法看不到，靠 review（理由見「後果與已知限制」）：

- 名稱不是 `style`／`…Style` 的物件，例如 `const styles = { td: { padding: '12px' } }` 這種樣式表，或 `const s = { … }` 再 `style={s}`。
- 經過變數的值：`color: c`、`padding: gap`。
- px 值本身是函式呼叫的結果或引數，例如 `padding: px(12)`。
- 字串裡 `<style>` 區塊或 CSS 規則（`.x { padding: 12px }`）裡的 px；HTML `style` 屬性只認 `style="…"` 這個形狀。

#### 範例：字串裡的 `/*` 之後照樣檢查

```jsx
const cmd = 'du -sh /* | sort -rh';
const accent = '#3b82f6';
export const Badge = () => (
  <span style={{ padding: '4px 12px', color: 'var(--da-color-error)' }}>{cmd}</span>
);
export { accent };
```

把這段放在 `tools/portal/src/` 底下，在 `tools/portal` 執行 `npx eslint <檔案>`，結束碼 1：

```text
  2:16  error  hardcoded hex color '#3b82f6' — use a --da-color-* token (ADR-013)                                                          da/no-hardcoded-hex
  4:27  error  hardcoded px '4px' in padding — use a --da-space-* or --da-font-size-* token (ADR-013)                                      da/no-hardcoded-px
  4:27  error  hardcoded px '12px' in padding — use a --da-space-* or --da-font-size-* token (ADR-013)                                     da/no-hardcoded-px
  4:46  error  saturated var(--da-color-error) used as text color — fails WCAG AA contrast in light theme; use var(--da-color-error-text)  da/no-saturated-text-token

✖ 4 problems (4 errors, 0 warnings)
```

前一版以正規式剝註解的 Python lint 把第 1 行字串裡的 `/*` 當成註解開頭，第 2 行以後全部略過，對這段報 0 個。

### 終態與觸發條件

字串拼接或 template literal 組出來的 class（例如 `'bg-' + color + '-500'`）在原始碼裡不是完整的 class，規則看不到。封死它的方法是讓 Tailwind 根本不產生色票：在 portal 建置時讀的 `tools/portal/tailwind.config.mjs` 設 `theme.colors`，只留對應到 `--da-color-*` 的項目，預設色系一律不給。

觸發條件：`eslint-suppressions.json` 裡 `da/no-tailwind-palette` 的加總為 0，且所有帶色票豁免指令的行都已改成 token 或有對應的 theme color（被指令壓住的報告不計入 suppressions，加總為 0 時它們仍在）。條件成立前不做：現在設定會讓 1513 處同時失去顏色。

## 背景

**Tier 只看引用數會系統性低估獨立工具。** 早期掃描器只用 `appears_in`（工具在幾份文件被引用）判 Tier：被多份文件引用的工具排進 Tier 1，同樣複雜、只在 1 份文件出現的 portal 工具落到 Tier 3。Tier 決定 token 遷移的先後與 regression 測試預算的分配，排錯了，投入就跟著錯。

**色票不翻色，而且量法要一致。** 寫死的 Tailwind 色票 class 在 `[data-theme="dark"]` 下維持原色，repo 內沒有任何 CSS 覆寫它們；`gray` 與 `slate` 的用途相同（中性前景、邊框、底色），只擋其中一個等於沒擋。要追蹤遷移，lint 擋的範圍與掃描器算的範圍必須是同一個數字，否則兩邊對不起來，進度也無從判斷。

**計數要交給懂 JavaScript 的工具。** 「哪些字是程式碼、哪些是註解」只有 JavaScript parser 答得準；自己拆解原始碼，會在註解、字串裡的 `/*`、非 `\n` 的換行這類邊角一再出錯。ESLint 已經有 parser、走訪語法樹的規則介面，以及只准減少的 bulk suppressions。hex、px、飽和 token 這三條原本由 Python 逐行檢查、只看本次 diff 新增的行，同樣以正規式剝註解：字串裡出現 `/*`（例如 shell 指令 `du -sh /*`）時，後面幾十行到整個檔都不檢查；px 只認行內同時出現 `style=` 的那一行，也只看冒號後的第一個數字。

## 後果與已知限制

- **權重是經驗值，沒有校準。** 五項直接相加、各級門檻都是估出來的，沒有拿實際遷移結果驗證過；分組門檻（80／20、palette 與 hex 各 ≤5）也一樣寫死在程式裡。
- **Recency 依賴完整的 git 歷史。** 日期取自 `git log`；在 shallow clone（只抓最近幾個 commit 的 clone）上，很多檔案的最後修改日會落在 clone 的邊界 commit 上，Recency 與 `first_commit` 因此失真，也會影響 `archive_candidates`。
- **Writer 只有 0 與 2。** 判斷靠 key 名稱與原始碼字串比對，沒有中間值；名稱碰巧含 heatmap、setup 之類的字也會拿到 2。
- **掃描器只給建議。** 掃描器純讀取、沒有接進 pre-commit 或 CI；輸出檔 `docs/internal/component-health-snapshot.json` 列在 `.gitignore`。讀不到或格式不對的 suppressions 檔是結束碼 2，不會當成全部遷完。會擋東西的只有 ESLint 規則與 diff 檢查。
- **suppressions 要跟著程式碼維護。** 遷掉違規、刪檔或改名都要跑 `make eslint-suppressions`；兩支 PR 改到同一個檔的計數時，suppressions 的同一段會衝突，rebase 後重跑即可。
- **改名要靠 diff 檢查對回。** ESLint 的 suppressions 以路徑為鍵，改名後新路徑沒有記錄，舊路徑的記錄變成多餘，重跑 `make eslint-suppressions` 會把鍵換掉；diff 檢查以 git 的改名配對把新鍵對回舊鍵。配對用 git 預設的相似度門檻，改動太多的搬檔會被當成刪除加新檔，新檔的 base count 為 0，檔內的色票全部算新增。
- **抽到新的共用樣式檔會被擋。** 把既有的 class 搬到一支新檔（例如 `glossary-styles.js`），新檔在 diff base 上沒有記錄，count 從 0 起算，會擋。出路有兩個：先把這些 class 遷成 token 再搬，或在新檔逐行加豁免指令。
- **計數只擋上升，不擋同檔同規則的替換。** bulk suppressions 每檔每規則只記一個數字，不記位置或內容：同一檔裡刪掉一個舊違規、同時加一個新的（同一條規則），計數不變，ESLint 與 diff 檢查都過，要靠 review 看 diff。要擋得比對 base 與 head 每個報告的內容（例如 hex 的值、px 所在的屬性），而相同的值換了位置仍然擋不到，目前不做。
- **超過上限時 ESLint 列出整檔的報告。** bulk suppressions 只記數量不記位置，所以多出一個時無法指出是哪一個；要從 diff 自己找。
- **需要 node 與 portal 的 npm 相依。** `make portal-deps` 裝 `tools/portal/node_modules`；沒有就失敗，不會當成通過。ESLint 與 `@typescript-eslint/parser` 與 `tests/e2e` 鎖同一版，由 `tests/shared/test_toolchain_pin_parity.py` 比對兩份 lockfile。
- **拼接出來的 class 看不到。** 見上文終態；在那之前靠 review。以 `theme()` 取色（例如 `bg-[theme(colors.red.500)]`）的寫法同樣不算。
- **新增豁免要作者在 PR 描述具名放行，再由人審。** 在舊的色票行上加豁免指令，就空出一個計數，可以同時在別行新增一個不帶豁免的色票，suppressions 的總數不變而過關；在已豁免的行多加色票、或一個指令壓住整段多行 template literal，diff 裡也看不到新的指令行。所以被壓住的報告數上升就擋，合法的豁免以該規則的 bypass 名稱（例如 `bypass-lint: palette-exemption`）放行：放行留在 PR 描述裡，reviewer 對照檢查列出的每個豁免（檔案、行號、理由、數量）確認。代價是每次合法地新增豁免，作者都要多寫這個區塊。比的是每檔每條規則被壓住的報告**總數**，同一檔同一條規則內此消彼長擋不到：某個豁免行少一個色票、別的豁免行多一個，或同一行把一個色票換成另一個，總數不變就不會失敗也沒有清單，要靠 review 看 diff。
- **既有的 hex、px 與飽和 token 違規一次記進 suppressions。** 前一版只看 diff 新增的行，既有的從未被要求修；引入三條規則時全部記為基準：hex 4 處、px 123 處、飽和 token 39 處。px 的 123 處裡有 91 處在 `…Style` 變數裡（`multi-tenant-comparison.jsx` 佔大半），前一版完全看不到。其中 hex 的 4 處是字串裡的 issue 編號（`(#3778)` 這類全由 hex 字元組成的號碼），規則與前一版一樣分不出它不是顏色。
- **px 規則以名稱判斷樣式物件。** 物件在 JSX 之外定義時，規則只能靠變數名（`style`、`…Style`）判斷它是樣式；`styles` 這類樣式表的巢狀物件，名稱同樣是約定，但多一層之後與一般設定資料的形狀相同，要擴到它得先決定命名規則再一起收進基準，留作後續。經過變數傳進 `style={s}` 的物件要追資料流，規則不做。值是函式呼叫（`px(12)`）時，引數不一定是 px（可能是 rem 或倍數），報出來多半是誤報。`<style>` 區塊與 CSS 字串裡的規則屬於 CSS 檔的範圍，前一版也不看。
- **layout 用的 px 也要逐行豁免。** 版面寬度這類沒有對應 token 的 px，前一版在行尾寫 `/* token-exempt: 理由 */` 就過；現在改寫成豁免指令，新增時要在 PR 描述以 `px-exemption` 放行。`/* token-exempt */` 不再有作用。
- **`white`／`black` 也算。** `text-white` 疊在飽和底色上很常見，改的時候要選對應的 token，不能只換成另一個寫死的顏色。
- **portal 的 component-health 頁面不是即時資料。** `tools/portal/src/interactive/tools/component-health.jsx` 內嵌的是一份寫死的快照（頁面標示快照日期 2026-04-17），不會隨掃描器更新；頁面已拿掉分組欄位，色票的現況以 suppressions 為準。
- **測試只守住一部分。** `tools/portal/tests/eslint-design-token-rules.test.ts` 守住 hex、px、飽和 token 三條規則的判定（含字串裡的 `/*`、`//` 之後照樣檢查，並在 `runbook-viewer.jsx` 與 `cicd-setup-wizard/utils/generators.js` 的實際內容上量）、`ratchet-rules.json` 與外掛的規則清單一致且每條都在所有設定區塊開啟；`tools/portal/tests/eslint-palette-rule.test.ts`（`make test-portal`）守住色票的判定、註解由 parser 判斷（刪掉 `/* */` 要算、JSDoc 改成模板字串要算、字串裡的 `/*` 不影響後面）、`\r` 與 U+2028 換行、template literal 與 JSX、frontmatter、`.tsx`、豁免的四種失敗形式、以 esbuild metafile 比對 lint 範圍（每條規則都要開啟，含從 `src/` 以外匯入的 `.mjs`／`.cjs`／`.mts`／`.cts` 與巢狀 `node_modules`），以及 `tools/portal` 底下沒有巢狀的 `eslint.config.*`；`tests/lint/test_check_eslint_suppressions.py` 守住 diff 檢查（每條規則各自上升、一條減少抵不了另一條增加、新檔、改名、改名同時新增、其他規則、git 與 JSON 失敗、`diff.mnemonicPrefix`、被壓住報告數上升時列出並失敗，含已豁免的行多加色票、新增指令、指令搬行、多行 template literal；從 tests/ 或非 JS 副檔名改名進範圍時豁免從 0 起算；PR 描述的 bypass 放行並印出理由、可從 `--pr-body-file` 讀，沒有 bypass、寫成一行、沒有 `reason:`、別支 lint 或別條規則的 bypass 都不放行，兩條規則都增加時兩個 bypass 都要有，bypass 不放行 suppressions 計數上升；diff base 還沒有的規則只列出基準，沒有 `ratchet-rules.json` 的 base 仍比較色票規則）；`tests/dx/test_scan_component_health.py` 守住掃描器讀 suppressions、不自帶名單，以及 archived 工具的排除與 `archive_candidates` 的判準。Tier 的分數門檻、各訊號的計分規則與 `token_group` 的分組規則沒有直接的單元測試。

## 考慮過的替代方案

| 方案 | 沒選的原因 |
|---|---|
| 保留 `appears_in` 單一訊號 | 系統性低估獨立運作的 portal 工具 |
| 10 個以上的訊號 | 維護成本高；要校準需要 regression 資料 |
| 機器學習分類器 | 工具數只有數十個，也沒有標註好的訓練資料 |
| 只擋本次 diff 新增的行 | 存量永遠不會往下走，也看不出進度；改一行就可能把整行既有的色票算成新增 |
| 只擋 `slate-*`、准用 `gray-*` | 兩者用途相同，換個色系就繞過 |
| 新增的豁免只列出、不改結束碼 | 在已豁免的行多加色票、一個指令壓住多行 template literal，diff 裡沒有新的指令行，只剩 CI log 裡的一段提示，容易略過 |
| 只記全 repo 總數的 baseline | 一個檔降、另一個檔升時總數不變，新增的色票擋不到 |
| 只在本次 diff 新增的行含色票時才擋上升 | 把既有註解解開（只刪 `/*`、`*/`）時，改動的行上沒有色票，新的色票照樣放行 |
| Python 逐行計數（前一版，借 TypeScript parser 找註解） | 由 Python 重新拆解 JavaScript，邊角（註解、字串裡的 `/*`、換行字元、編碼、掃描範圍）一再出錯；ESLint 的 parser 與 bulk suppressions 已經提供同樣的功能 |
| hex、px、飽和 token 留在 Python 逐行 lint，只修剝註解的方式 | 同樣是 Python 重新拆解 JavaScript，色票規則已經在這類邊角連續出錯；搬到 ESLint 之後設定、範圍、suppressions 與 diff 檢查都共用 |
| 保留行尾 `/* token-exempt */` 標記 | 標記不需理由、新增不留任何紀錄；與色票規則的豁免指令並存就有兩套語法，diff 檢查也數不到它 |
| 四條規則共用一個 bypass 名稱 | 為一個 px 豁免寫的理由會連帶放行同一支 PR 新增的色票或 hex 豁免；分開命名，PR 描述就寫明它擔保的是哪一種 |
| 以 `token_density = tokens / (tokens + palette)` 比例當進度 | 從未實作；小工具（3 個 token、0 個色票）比例是 1.0 卻不成熟；每檔計數直接說明還剩多少 |
| 立刻在 `tailwind.config.mjs` 設 `theme.colors` 只留 token | 存量 1513 處會同時失去顏色；留作終態 |

## 相關

- `tools/portal/eslint-rules/`（`ratchet-rules.json` 規則與 bypass 名稱、`palette-rule.json` 色票名單、`no-tailwind-palette.js` 與 `design-tokens.js` 規則）、`tools/portal/eslint.config.mjs`
- `tools/portal/eslint-suppressions.json`（每檔每規則的上限）、`scripts/tools/lint/check_eslint_suppressions.py`（對 diff base 的比對）
- `scripts/tools/dx/scan_component_health.py`（掃描器）
- [`dev-rules.md`](../internal/dev-rules.md) S1（色票與設計 token 規則、豁免語法）、§T 工具生命週期
- [`component-health-snapshot.md`](../internal/component-health-snapshot.md)
