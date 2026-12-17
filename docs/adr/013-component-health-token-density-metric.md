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
updated_at: 2026-12-17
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

2026-12-05 修訂：diff 檢查除了比每檔每規則的計數，也逐一比對改動過的檔裡每個報告的內容，同檔同規則換成另一個值會擋；規則本身放寬、讓舊程式碼多出報告時，計數上升列為說明，不算新增。hex 規則把只由數字組成、又不在樣式語境的 `#123` 當成票號；掃描器的 hex 計數改讀這條規則的 suppressions。px 規則擴到 `styles` 樣式表、同檔宣告後經名稱傳入的物件、`px(12)` 與字串裡的 CSS 區塊。決策不變。

2026-12-17 修訂：豁免指令不再由 PR 描述放行。每個豁免指令壓住的報告依檔案、規則與訊息記在 `tools/portal/eslint-directive-baseline.json`（`make eslint-suppressions` 產生），整棵樹要與它完全一致，新增的豁免與 baseline 的那幾行在同一個 diff 裡審；把規則移出 ratchet 改為只印說明，審的是 `ratchet-rules.json` 的 diff。`ratchet-rules.json` 只列規則名稱。

2026-12-09 修訂：飽和 token 規則也追同檔宣告的名稱（`const c = 'var(--da-color-error)'; … { color: c }`）；既有的飽和 token 違規已全數改用 `-text` 變體，suppressions 裡該規則為 0。決策不變。

2026-12-13 修訂：portal 的 component-health 頁面已退役。決策不變。

2026-12-15 修訂：掃描器的 px 計數改讀 `da/no-hardcoded-px` 的 suppressions，不再自己比對文字。決策不變。

## 決策

1. **Tier 分級改用五項訊號相加，不再只看「被幾份文件引用」**（registry 的 `appears_in`）。`appears_in` 仍照抄進輸出，但不計分。這部分由 `scripts/tools/dx/scan_component_health.py` 掃描 `docs/assets/tool-registry.yaml` 註冊的每個 portal 互動工具產出。
2. **寫死的 Tailwind 色票 class 只准減少：任何檔的色票數高於記錄就擋，舊的不強制改；遷移進度以每檔計數呈現。** 計數由 ESLint 規則 `da/no-tailwind-palette` 做，每檔容許的上限記在 ESLint 的 bulk suppressions 檔，掃描器直接讀那份檔，不另外計數。 色票 class 指 `text-gray-600`、`bg-red-50`、`text-white` 這類直接寫死顏色的 Tailwind class，深色主題下不會翻色；design token 指 `var(--da-color-…)` 這類會隨 `[data-theme="dark"]` 翻色的 CSS 變數。
3. **終態**：色票的 suppressions 加總歸零、且所有豁免的行都已改成 token 或有對應的 theme color 時，`tools/portal/tailwind.config.mjs` 設 `theme.colors` 只留 token，連字串拼接出來的 class 也在機制上封死。這一步尚未執行，觸發條件見下文。
4. **寫死的 hex 色碼、inline style 裡的 px、飽和的 error／warning token 當文字色，用同一套機制。** 三條 ESLint 規則 `da/no-hardcoded-hex`、`da/no-hardcoded-px`、`da/no-saturated-text-token` 與色票規則共用設定、檢查範圍、bulk suppressions 與 diff 檢查：既有的記在 suppressions 裡，任何檔任何規則的計數上升就擋，每條規則各自計數；改動過的檔另外逐一比對報告的內容，同檔同規則刪掉一個、加上另一個值也擋。同一個值在檔內換位置擋不到（見「後果與已知限制」）。哪些規則走這套機制只記在 `tools/portal/eslint-rules/ratchet-rules.json` 一處。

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
  file: tools/portal/src/interactive/tools/threshold-heatmap.jsx
  audience:
  - platform
  - domain
  - sre
# ...
  journey_phase: monitor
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

**為什麼還要比對 diff base。** `--suppress-rule` 會把當下所有報告寫進檔案，新加的色票也一起吸收。`scripts/tools/lint/check_eslint_suppressions.py` 補上這一塊：它只讀 JSON，把目前的 suppressions 與 diff base 上的那份逐檔、逐規則比較，任何檔的任何規則 count 上升就結束碼 1；一條規則減少抵不了另一條增加。改名的檔用 `git diff --name-status -M -z` 對回舊的鍵；diff base 上沒有的檔，base 的 count 算 0。

計數每檔每規則只有一個數字，同一檔刪掉一個舊違規、同時加一個新的，數字不變。所以檢查另外用 ESLint 的 Node API，把每個改動過的檔在 base 與 head 的內容都以目前的規則跑一次，逐檔逐規則比對報告的訊息（multiset，即可重複的集合）：head 多出 base 沒有的訊息，就列出那一則、結束碼 1，沒有放行的方式。訊息寫的是值而不是位置（色票的 class、hex 的值、px 的數值與屬性），所以把 `bg-white` 換成 `bg-black`、把 `padding: '12px'` 改成 `'14px'` 都會擋；同一個值搬到別行，訊息相同，擋不到。

規則本身放寬時（例如 px 規則擴大認得的樣式物件），既有的程式碼會多出報告，`make eslint-suppressions` 寫進去的計數跟著上升。這種上升不是新程式碼：檢查以目前的規則跑該檔 base 的內容，若 base 已有至少那麼多個報告，就把它列為說明（`the base text already has N under this change's rules`）而不是失敗，由 reviewer 確認；這時檔案若有改動，上一段的逐則比對照樣生效。base 的內容在目前規則下的報告比 head 的計數少，照樣結束碼 1。suppressions 裡出現 `ratchet-rules.json` 以外的規則也擋。git、JSON 或 `ratchet-rules.json` 讀取失敗，結束碼 2。diff base 上還沒有這份檔時（引入它的那次變更），計數沒有東西可比，印出說明，結束碼只看豁免是否與 baseline 一致；某條規則在 diff base 的 `ratchet-rules.json` 裡還沒有時（引入那條規則的變更），它的 count 就是基準，列出但不比較，豁免照樣要記進 baseline。反過來，diff base 有、目前沒有的規則（從 ratchet 移出，或改名：改名等於移出加引入）只印說明、不影響結束碼：拿掉的是 `ratchet-rules.json` 裡的那一行，reviewer 審的就是這個 diff。diff base 沒有 `ratchet-rules.json` 時（它出現之前），只有色票規則受 ratchet 管。

**豁免。** 四條規則都一樣，在該行上一行寫（以色票為例）：

```js
// eslint-disable-next-line da/no-tailwind-palette -- 深色程式碼預覽
```

JSX 裡寫成 `{/* eslint-disable-next-line da/no-tailwind-palette -- 深色程式碼預覽 */}`。這是唯一接受的形式，由 `@eslint-community/eslint-plugin-eslint-comments` 與 ESLint 的 `reportUnusedDisableDirectives` 執行：沒寫 `--` 後的理由、整檔或整段停用（`/* eslint-disable */`）、其他指令形式或行內設定、指令沒有壓住任何報告，都是錯誤。每個指令壓住的報告，依檔案、規則與訊息記在 `tools/portal/eslint-directive-baseline.json`。這份檔由 `make eslint-suppressions` 產生，形狀與 ESLint 的 suppressions 檔相同（以 portal 相對路徑為鍵），只是每條規則下記的是訊息而不是數量，做法與 PHPStan 的 baseline 相同。diff 檢查以 ESLint 的 Node API 讀出整棵 `tools/portal`（已追蹤的檔，加上未追蹤也沒被 ignore 的檔）被指令壓住的每一則報告（`suppressedMessages`），以 multiset 與 baseline 比對：baseline 沒有的報告、以及 baseline 有但已沒有指令壓住的條目，逐則列出、結束碼 1。所以新增指令、在已豁免的行多加色票、把指令搬到色票更多的行、一個指令壓住多行 template literal、豁免的行把一個色票換成另一個、從不在 lint 範圍的路徑改名進來，都要同時改 baseline；baseline 缺檔或格式不對，結束碼 2。哪些檔要算，由 ESLint 自己回答（`isPathIgnored` 與該檔的設定），Python 端不另抄一份範圍。

新增的豁免確實合法時，跑 `make eslint-suppressions` 重寫 baseline，與指令一起 commit；reviewer 在同一個 diff 裡看到指令的理由與 baseline 多出的那一行。以 `operator-setup-wizard.jsx` 的版面寬度為例，指令是：

```jsx {.quote src="tools/portal/src/interactive/tools/operator-setup-wizard.jsx"}
{/* eslint-disable-next-line da/no-hardcoded-px -- page content max width */}
<div style={{ maxWidth: '900px', margin: '0 auto' }}>
```

baseline 裡對應的條目是：

```json {.quote src="tools/portal/eslint-directive-baseline.json"}
"src/interactive/tools/operator-setup-wizard.jsx": {
  "da/no-hardcoded-px": [
    "hardcoded px '900px' in maxWidth — use a --da-space-* or --da-font-size-* token (ADR-013)"
  ]
},
```

只加指令、沒更新 baseline 時，檢查印出（節錄）：

```text
  src/interactive/tools/operator-setup-wizard.jsx: da/no-hardcoded-px exempted by a directive, not in the baseline: hardcoded px '900px' in maxWidth — use a --da-space-* or --da-font-size-* token (ADR-013)

✗ 1 directive exemption(s) out of step with tools/portal/eslint-directive-baseline.json.
```

這支檢查不讀 PR 描述，PR 描述放行不了任何東西；main 上的 push 比對的是同一份 baseline，結果與 PR 上相同。

**進度怎麼看。** suppressions 的加總就是剩下要遷的量；在 2026-12-01 的 head 上是 32 個檔、1513 處，與前一版 Python 計數器在同一棵樹上的結果逐檔相同。掃描器輸出的 `tailwind_palette` 就是該檔在 suppressions 裡的 count（不在檔裡為 0），`summary.palette_suppressions` 回報檔數與加總，所以掃描器與 lint 的數字一定相同。`hex_colors_hardcoded` 同樣是該檔 `da/no-hardcoded-hex` 的 count：什麼算 hex 色碼只由 ESLint 規則定義，掃描器不另寫一份 hex 的正規式。`px_hardcoded` 也一樣，是該檔 `da/no-hardcoded-px` 的 count：`1px solid` 這類規則放過的邊框不算，`fontSize: 12` 與 `px(12)` 算。被豁免指令壓住的 hex 不在 suppressions 裡，所以不計入（色票同樣如此）。`token_group`（A／B／C 分組）保留為參考訊號，不擋任何東西，規則以程式為準：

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

px 規則的「style 物件」是：JSX `style={…}` 裡的物件字面值，經三元運算式、邏輯運算子 `&&` 與 `||`、函式呼叫的引數（`merge({ … })`）與物件內的展開（`...(open && { padding: 12 })`）取得的都算；名為 `style` 或以 `Style` 結尾的變數（`const badgeStyle = { … }`）；名為 `styles` 或以 `Styles` 結尾的樣式表（`const styles = { td: { … } }`），它每個屬性的值都是 style 物件，箭頭函式回傳的物件（`badge: (c) => ({ … })`）也算；以及經過名稱取得、而名稱在同一檔以 `const`／`let`／`var` 宣告且之後沒有再賦值的物件（`style={s}`、`style={t.td}`、`{ ...base }`）。同一個物件從幾條路徑到達都只算一次。值是 `px(12)` 這種呼叫（函式名就是 `px`、引數是數字）時，引數當成 px。字串與 template 裡，除了 HTML 的 `style="…"`，`{ … }` 區塊裡小寫屬性名的 CSS 宣告也算（`<style>` 元素的內容、`style.textContent = \`…\``）。飽和 token 規則看前景鍵的整個值：三元運算式與 `&&`、`||` 的每個分支、template 的 `${…}`、函式呼叫的引數都算；值是名稱時，照 px 規則同樣的方式追到同一檔的宣告（`color: c`、`color: SEV.crit.fg`、名稱接名稱），看它的值裡有沒有裸的飽和 token。

hex 規則的色碼只要含 `a`–`f` 任一字母就算。只由數字組成的（`#333`、`#1302`）可能是票號，只在樣式語境才算：在 Tailwind 任意值或任意屬性的方括號裡（`bg-[#333]`、`text-[color:#444]`、`[background:#333]`）；字串就是那個色碼本身（JSX 文字除外，`<p>#304</p>` 是給讀者看的編號）；在 CSS 宣告的值裡（`border: 1px solid #333`、`.x{color:#444}`，屬性名小寫），但色碼前是一個不接函式名的左括號時不算（`tiers: busy 10–30 (#944)` 不算）；是 CSS 函式的引數（`linear-gradient(#111, #222)`）；是 markup 屬性的值（`fill="#333"`）；或字串是名稱與顏色有關的屬性、JSX 屬性、`x.style.y =` 賦值的值（經三元、`&&`／`||`、函式呼叫的引數、陣列元素都算）。名稱與顏色有關，指以 `color`／`colour`、`shadow`、`gradient` 結尾（`borderColor`、`stopColor`、`boxShadow`），或就是 `background`、`backgroundImage`、`border` 與各邊的 `border…`、`outline`、`fill`、`stroke`（大小寫、駝峰或連字號都可）；`backgroundJob`、`fillRate` 不算。連結目標不算，即使字串就是色碼的樣子，但只限兩處：JSX 屬性 `href`、`xlinkHref`、`xlink:href`、`to`、`id`、`action`、`src` 的值（`<a href="#303">`、`<Link to="#303">`），以及 markup 字串裡 `href`、`xlink:href` 的值。物件屬性不算連結，`{ from: '#111', to: '#222' }`、`{ id: '#333' }` 照報；markup 字串裡的其他屬性也不算，SVG 的 `<animate to="#333">` 照報；JSX 的 SVG 動畫元素（`animate`、`set`、`animateColor`、`animateTransform`、`animateMotion`）的 `to` 是動畫值，也照報。以 `data:` 開頭（不分大小寫，template literal 看第一段）的字串是資源本身，不吃 JSX 屬性的連結豁免：`<img src={`data:image/svg+xml,<svg><rect fill="#333"/></svg>`} />` 照報。

| 規則 | 報什麼 | 不報 |
|---|---|---|
| `da/no-hardcoded-hex` | 字串、template literal 固定段、JSX 文字裡的 3／4／6／8 位 hex 色碼；只由數字組成的要在樣式語境裡（見表格前的說明） | `#fff`、`#000`、`#ffffff`、`#000000`；`&#8987;` 這類 HTML 實體；後面還接著字母、數字或 `-` 的（`#dba-alerts`）；不在樣式語境、只由數字組成的票號（`desc: '… (#3778)'`、說明文字裡的 `PR #944`、JSX 文字 `<p>#304</p>`、連結 `href="#303"`） |
| `da/no-hardcoded-px` | style 物件裡，屬性值字串中的每個 px 長度、React 會補上 px 的裸數字（`padding: 12`）與 `px(12)`。style 物件的範圍見表格前的說明。另外，字串或 template 裡 HTML 的 `style="…"` 屬性與 `{ … }` 區塊裡的 CSS 宣告 | 0、1、2 px 以下（框線與細線）；`%`、`vh`、`em`、`rem`、`fr`、`ms` 等非 px 單位；React 不補 px 的屬性（`opacity`、`zIndex`、`flex`、`fontWeight`、`lineHeight` 等）；`--` 開頭的 CSS 變數；其他名稱、又沒有傳進 `style` 的物件 |
| `da/no-saturated-text-token` | Tailwind class `text-[color:var(--da-color-error)]`（或 `-warning`）；`color`／`text`／`textColor` 屬性的值裡任何位置出現裸的 `var(--da-color-error)`／`-warning`（見表格前的說明）；字串裡的 CSS 宣告 `color: var(--da-color-error)` | `-error-text`、`-warning-text`（這就是修法）與 `-soft`；`background`、`border`、`stroke`、`fill` 等鍵；`info`、`success`（當文字已過 AA） |

飽和的 `--da-color-error` 與 `--da-color-warning` 在淺色頁面上當文字的對比是 3.76:1 與 2.15:1，低於 WCAG 1.4.3 的 AA 門檻 4.5:1；`-text` 版本是為文字驗過 AA 的顏色。

規則看得到的範圍有界線，下列寫法看不到，靠 review（理由見「後果與已知限制」）：

- 同一檔追不到的物件：函式參數（`({ s }) => <div style={s} />`）、從別的檔 import 的物件（宣告它的那一檔若名為 `styles`／`…Style` 會在那裡檢查）、宣告後又被賦值的變數、計算出來的成員（`t[k]`）、函式回傳的物件（`style={getStyle(x)}`）。
- 名稱不是 `style`／`…Style`／`styles`／`…Styles`、也沒有在同一檔傳進 `style` 的物件。
- 經過變數的 px 值：`padding: gap`。飽和 token 規則會追同一檔的名稱，但同樣追不到函式參數（例如別的元件傳下來的 JSX prop：`accent="var(--da-color-error)"` 傳進子元件、子元件寫 `color: accent`）與 import。這種經 prop 傳到文字色的情形，另由畫面上的 axe 掃描（`tests/e2e/a11y-dark-zoom.spec.ts`，深色主題與 200% 縮放）在執行期把關：對比不足就失敗，連只有一個字元的文字（例如數字「5」，axe 把它歸為「無法判定」而不是違規）也算。它只量那支測試列出的工具與它們被掃描時的狀態，沒有掃到的工具、分頁或狀態仍只靠 review；深色主題下飽和 token 與 `-text` 是同一個顏色，這類錯誤只會在淺色的 200% 縮放那一組出現。
- 名稱不是 `px` 的 helper（`spacing(3)`、`rem(12)`），以及 `px(n)` 這種引數不是數字字面值的呼叫。
- 不在 `{ … }` 裡、也不在 `style="…"` 裡的 CSS 片段，例如單獨的 `'padding: 12px'` 字串，以及屬性名有大寫的宣告。巢狀 CSS（`.a { margin: 9px; .b { padding: 12px } }`）只看最內層的區塊：`padding` 會報，外層在巢狀區塊之前的 `margin` 不會。
- 不在 style 物件裡的 px：Tailwind 任意值 `p-[42px]`、DOM 賦值 `el.style.padding = '12px'`。
- 執行時才組出來的 px：template 插值 `` `${h}px` ``、字串串接 `34 + 'px'`；以及大寫單位 `'34PX'`。
- 解構取得（`const { s } = …`）或 `useMemo(() => ({ … }))` 回傳的樣式物件，以及以屬性 key 命名、沒有在同檔傳進 `style` 的樣式表（`const ui = { headerStyles: { … } }`）。
- 不在樣式語境、只由數字組成的 hex：單獨的值字串 `'1px solid #333'`（沒有屬性名可看）、屬性名有大寫的宣告（`Border: 1px solid #333`）、名稱不在上述清單的屬性值。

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
- **同一個值在檔內換位置擋不到。** bulk suppressions 每檔每規則只記一個數字；diff 檢查補上的逐則比對以報告的訊息為準，訊息寫值不寫位置。所以同一檔刪掉一個舊違規、在別處加一個值相同的（例如兩處都是 `'12px' in padding`，或兩處都是飽和的 `error` token），ESLint 與 diff 檢查都過，要靠 review 看 diff。改用行號比對的話，在檔案上方加一行就讓下面每個報告都變成「新的」，所以不做。飽和 token 規則的訊息只分 `error` 與 `warning`，這個限制對它最寬。
- **規則放寬造成的上升由 reviewer 確認。** 擴大規則的同一支變更裡，計數上升只要 base 的內容在新規則下已經有那麼多報告，就列為說明而不失敗。這條判斷信任「base 的內容」與「目前的規則」兩者。同一支變更若在別的檔加了違規，逐則比對會擋下，除非同一個值在該檔的 base 已經存在：例如規則放寬的同時，把 base 已有的 `'10px' in fontSize` 從一個元素搬到另一個，計數與訊息都和 base 相同，分不出來。有改動的檔，說明會寫明這一點，要 reviewer 看該檔的 diff；沒改動的檔才寫成「規則放寬、不是新程式碼」。
- **超過上限時 ESLint 列出整檔的報告。** bulk suppressions 只記數量不記位置，所以多出一個時無法指出是哪一個；要從 diff 自己找。
- **需要 node 與 portal 的 npm 相依。** `make portal-deps` 裝 `tools/portal/node_modules`；沒有就失敗，不會當成通過。ESLint 與 `@typescript-eslint/parser` 與 `tests/e2e` 鎖同一版，由 `tests/shared/test_toolchain_pin_parity.py` 比對兩份 lockfile。
- **拼接出來的 class 看不到。** 見上文終態；在那之前靠 review。以 `theme()` 取色（例如 `bg-[theme(colors.red.500)]`）的寫法同樣不算。
- **新增豁免要同時改 baseline，再由人審。** 在舊的色票行上加豁免指令，就空出一個計數，可以同時在別行新增一個不帶豁免的色票，suppressions 的總數不變而過關；在已豁免的行多加色票、或一個指令壓住整段多行 template literal，diff 裡也看不到新的指令行。所以被指令壓住的每一則報告都要在 baseline 裡，diff 裡就一定有 baseline 多出的那幾行，reviewer 對照指令的理由確認。代價是每次合法地新增、搬動或改名豁免的檔，都要重跑 `make eslint-suppressions`；兩支 PR 改到同一個檔的豁免時，baseline 的同一段通常會衝突，rebase 後重跑即可；但兩支 PR 在同一檔同一規則各加一個相同的值時，兩邊對 baseline 的改動一模一樣，git 會乾淨地合併成一筆，而 main 的分支保護不要求合併前先與 main 同步，這種組合要到 main 上的 Lint 才擋下，從合併後的樹重跑 `make eslint-suppressions` 補上（`eslint-suppressions.json` 的計數本來就有同樣的性質）。只改指令的理由、報告不變時 baseline 也不變，理由寫在指令那一行，由 reviewer 在 diff 裡看。比的是訊息，同一個值在同一檔同一規則的豁免行之間搬動擋不到：某個豁免行少一個 `bg-white`、別的豁免行多一個 `bg-white`，baseline 不變，要靠 review 看 diff。
- **既有的 hex、px 與飽和 token 違規一次記進 suppressions。** 前一版只看 diff 新增的行，既有的從未被要求修；引入三條規則時全部記為基準：hex 4 處、px 123 處、飽和 token 39 處。px 的 123 處裡有 91 處在 `…Style` 變數裡（`multi-tenant-comparison.jsx` 佔大半），前一版完全看不到。hex 的 4 處都是字串裡的票號（`(#3778)`、`#1302` 這類全由數字組成的號碼），規則改成只在樣式語境認數字色碼之後歸零。px 規則擴到樣式表、經名稱傳入的物件與字串裡的 CSS 區塊後，既有程式碼多出 76 處（9 個檔：`tenant-manager/styles.js`、`_common/components/` 的 `ErrorBoundary.jsx`、`EmptyState.jsx`、`Loading.jsx`，以及 `component-health.jsx`、`cost-estimator.jsx`、`migration-roi-calculator.jsx`、`notification-previewer.jsx`、`roi-calculator.jsx`），同樣記為基準，px 共 199 處。飽和 token 的基準後來已全數改用 `-text` 變體修掉，suppressions 裡該規則為 0；規則改為追同檔名稱時多找到的 1 處（`ApiNotificationToast.jsx` 的錯誤／警告提示文字）一併修掉，沒有記進基準。
- **px 規則以名稱與同檔的宣告判斷樣式物件。** 物件在 JSX 之外定義、又沒有在同一檔傳進 `style` 時，規則只能靠變數名（`style`、`…Style`、`styles`、`…Styles`）判斷它是樣式；別的名稱的設定物件與樣式物件形狀相同，分不出來。追名稱只在同一檔、只追宣告後沒有再賦值的變數，不追跨檔的 import、函式參數與函式的回傳值：那要做跨檔的資料流分析。`px()` 只認名稱就是 `px` 的呼叫：別的 helper（`spacing(3)`、`rem(12)`）的引數不一定是 px，報出來多半是誤報；目前 portal 裡沒有任何 `px()` helper，這條是預先擋住。字串裡的 CSS 只認 `{ … }` 區塊與 `style="…"`，不在兩者裡的單獨宣告字串，與一般文案無法區分。
- **只由數字組成的 hex 靠語境判斷。** 票號只由數字組成，所以含 `a`–`f` 的一律是色碼；`#333` 這類只由數字組成的，只在上文「其他三條規則」列的樣式語境才算。判斷靠字串的形狀，兩個方向都會錯：文案裡寫成 CSS 宣告或函式呼叫的樣子（`note: see #123`，小寫字後接冒號；`foo(#12)`）會被當成色碼；顏色屬性的值經函式呼叫傳入時，引數一律當樣式，所以 `{ color: t('see #304') }` 的翻譯鍵也會被當成色碼；文案裡方括號接小寫字與冒號（`see [issue:#123]`）會被當成 Tailwind 任意屬性；以 `-` 開頭的 CSS 變數任意屬性 `[--brand:#333]` 則不報；data URI 裡 markup 的 `href="#333"` 在沒有 `;utf8` 這類參數時，`data:` 會被當成 CSS 宣告而報，有參數時當錨點不報；非連結屬性的值若就是一個票號（`title="#305"`、`aria-label="#304"`）會被當成色碼，這是刻意的，形狀與色碼分不出來，而誤報的代價只是一筆豁免；名稱不在清單裡的屬性值（`{ primary: '1px solid #333' }`）、單獨的值字串、屬性名有大寫的宣告、JSX 文字裡的色碼（`<code>#333</code>`）會被當成票號。改成以 Python 舊版的方式「凡是 hex 都報」，前一版的 4 處票號誤報就會回來；要分得更準得知道字串最後被拿去做什麼，那要追資料流。
- **layout 用的 px 也要逐行豁免。** 版面寬度這類沒有對應 token 的 px，前一版在行尾寫 `/* token-exempt: 理由 */` 就過；現在改寫成豁免指令，新增時連同 baseline 一起 commit。`/* token-exempt */` 不再有作用。
- **`white`／`black` 也算。** `text-white` 疊在飽和底色上很常見，改的時候要選對應的 token，不能只換成另一個寫死的顏色。
- **portal 沒有呈現掃描結果的頁面。** 原本的 component-health 頁面內嵌一份寫死的快照、不隨掃描器更新，已退役；掃描結果只在本機產生的 JSON 檔，色票的現況以 suppressions 為準。
- **測試只守住一部分。** `tools/portal/tests/eslint-design-token-rules.test.ts` 守住 hex、px、飽和 token 三條規則的判定（含字串裡的 `/*`、`//` 之後照樣檢查，並在 `runbook-viewer.jsx` 與 `cicd-setup-wizard/utils/generators.js` 的實際內容上量；數字 hex 的樣式語境與票號、在實際檔案的票號上量；樣式表、經名稱傳入的物件只算一次、追不到的名稱、`px()`、字串裡的 CSS 區塊）、`ratchet-rules.json` 與外掛的規則清單一致且每條都在所有設定區塊開啟；`tools/portal/tests/eslint-palette-rule.test.ts`（`make test-portal`）守住色票的判定、註解由 parser 判斷（刪掉 `/* */` 要算、JSDoc 改成模板字串要算、字串裡的 `/*` 不影響後面）、`\r` 與 U+2028 換行、template literal 與 JSX、frontmatter、`.tsx`、豁免的四種失敗形式、以 esbuild metafile 比對 lint 範圍（每條規則都要開啟，含從 `src/` 以外匯入的 `.mjs`／`.cjs`／`.mts`／`.cts` 與巢狀 `node_modules`），以及 `tools/portal` 底下沒有巢狀的 `eslint.config.*`；`tests/lint/test_check_eslint_suppressions.py` 守住 diff 檢查（每條規則各自上升、一條減少抵不了另一條增加、新檔、改名、改名同時新增、其他規則、git 與 JSON 失敗、`diff.mnemonicPrefix`、被指令壓住的報告與 baseline 不一致時列出並失敗，含新增指令、同一個值多豁免一次、已豁免的行多加色票、指令搬行、多行 template literal、豁免行換值、未追蹤的新檔、baseline 有而指令已不在、在範圍內改名，`--write-baseline` 寫出後通過；從 tests/ 或非 JS 副檔名改名進範圍時算新增；tests/ 與二進位檔不算；baseline 缺檔或格式不對是結束碼 2；PR 描述的 bypass 不再放行、`--pr-body-file` 已拿掉；diff base 還沒有的規則只列出基準，沒有 `ratchet-rules.json` 的 base 與舊格式的 base 仍比較；移出或改名規則只印說明；每條規則同檔換成另一個值在計數不變時失敗、同一個值搬行通過；規則放寬時 base 內容已有的上升列為說明，超過 base 內容的上升與同檔的新程式碼照樣失敗）；`tests/dx/test_scan_component_health.py` 守住掃描器讀 suppressions、不自帶色票名單與 hex 正規式，以及 archived 工具的排除與 `archive_candidates` 的判準。Tier 的分數門檻、各訊號的計分規則與 `token_group` 的分組規則沒有直接的單元測試。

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
| 逐則比對時以行號或欄位定位報告 | 在檔案上方加減一行，下面每個既有報告的位置都變，全部會被當成新增；訊息只寫值，搬行不誤報，代價是同一個值換位置擋不到 |
| 規則放寬造成的上升一律擋 | 擴大規則的變更本身就要改基準，擋下來也只能照改；以 base 的內容在新規則下的報告數判斷，能分出改基準與新程式碼 |
| 數字 hex 一律算色碼，或一律不算 | 一律算時，說明文字裡的票號都要豁免；一律不算時，`#333` 這類常見的灰色全部漏掉。以樣式語境區分，兩種錯都只剩形狀相近的少數 |
| 新增的豁免以 PR 描述放行（前一版） | 要判斷區塊在 PR 頁面上看不看得到，得模擬 GitHub 的 Markdown 與 HTML 處理，每多查一輪就找到一類新的差異；main 上的 push 沒有 PR 描述；放行只在 CI log 裡，不在 repo 裡 |
| 豁免指令不另記錄，只看指令本身與它的理由 | 在已豁免的行多加色票、一個指令壓住多行 template literal，diff 裡沒有新的指令行；空出的計數也能讓別行的新色票過關 |
| 豁免記進 repo 根目錄的 `lint-exemptions.toml` | 那份檔的條目以文字比對 lint 的發現，要人手寫理由；ESLint 的豁免已有指令與理由，baseline 由工具照 ESLint 的報告逐則產生，不必再寫一份理由 |
| 以 `token_density = tokens / (tokens + palette)` 比例當進度 | 從未實作；小工具（3 個 token、0 個色票）比例是 1.0 卻不成熟；每檔計數直接說明還剩多少 |
| 立刻在 `tailwind.config.mjs` 設 `theme.colors` 只留 token | 存量 1513 處會同時失去顏色；留作終態 |

## 相關

- `tools/portal/eslint-rules/`（`ratchet-rules.json` 規則清單、`palette-rule.json` 色票名單、`no-tailwind-palette.js` 與 `design-tokens.js` 規則）、`tools/portal/eslint.config.mjs`
- `tools/portal/eslint-suppressions.json`（每檔每規則的上限）、`tools/portal/eslint-directive-baseline.json`（豁免指令壓住的每一則報告）、`scripts/tools/lint/check_eslint_suppressions.py`（對 diff base 的比對）
- `scripts/tools/dx/scan_component_health.py`（掃描器）
- [`dev-rules.md`](../internal/dev-rules.md) S1（色票與設計 token 規則、豁免語法）、§T 工具生命週期
- [`component-health-snapshot.md`](../internal/component-health-snapshot.md)
