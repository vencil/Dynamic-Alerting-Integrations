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
updated_at: 2026-11-29
---
# ADR-013: 元件健康 Tier 評分，與 Tailwind 色票的每檔計數 baseline

> **Language / 語言：** **中文 (Current)** | [English](./013-component-health-token-density-metric.en.md)

## 狀態

✅ **Accepted**（v2.7.0, 2026-04-16）

2026-11-24 修訂：改寫為現行行為。決策不變。

2026-11-29 修訂：決策 2 改為「新增色票一律擋、舊的不強制改；進度以每檔計數 baseline 呈現，由同一個常數算出」，並寫入終態與它的觸發條件。比例指標 `token_density` 不再是進度指標。

## 決策

1. **Tier 分級改用五項訊號相加，不再只看「被幾份文件引用」**（registry 的 `appears_in`）。`appears_in` 仍照抄進輸出，但不計分。這部分由 `scripts/tools/dx/scan_component_health.py` 掃描 `docs/assets/tool-registry.yaml` 註冊的每個 portal 互動工具產出。
2. **寫死的 Tailwind 色票 class 新增一律擋、舊的不強制改；遷移進度以每檔計數 baseline 呈現，lint 與掃描器用同一個常數算出。** 色票 class 指 `text-gray-600`、`bg-red-50`、`text-white` 這類直接寫死顏色的 Tailwind class，深色主題下不會翻色；design token 指 `var(--da-color-…)` 這類會隨 `[data-theme="dark"]` 翻色的 CSS 變數。
3. **終態**：baseline 加總歸零、且所有逐行豁免的行都已改成 token 或有對應的 theme color 時，jsx-loader 設 `tailwind.config.theme.colors` 只留 token，連字串拼接出來的 class 也在機制上封死。這一步尚未執行，觸發條件見下文。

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

執行 `python3 scripts/tools/dx/scan_component_health.py --stdout --today 2026-11-29`，這個工具的輸出（節錄）：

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

**什麼算色票。** 名單只有一份，在 `scripts/tools/_lib_palette.py`：色彩 utility（`bg-`、`text-`、`border-`、`ring-`、`from-`／`to-`／`via-`、`divide-`、`placeholder-`、`outline-`、`fill-`、`stroke-`、`shadow-` 等）後面接 Tailwind v3 預設的全部 22 個色系加色階（`slate` `gray` `zinc` `neutral` `stone` `red` `orange` `amber` `yellow` `lime` `green` `emerald` `teal` `cyan` `sky` `blue` `indigo` `violet` `purple` `fuchsia` `pink` `rose`，色階 50–950），或接 `white`／`black`。`md:`、`hover:` 這類前綴與 `/50` 這類透明度後綴照樣算。`//` 與 `/* */` 註解裡的字、檔頭的 YAML frontmatter 不算；哪裡是註解由 portal 自己的 TypeScript parser 判斷（node 執行 `scripts/tools/lint/_ts_comment_free.mjs`），所以字串、template literal、regex 或 JSX 文字裡的 `/*`、`//` 照樣是程式碼。沒有 node、或 `tools/portal` 底下沒有 lockfile 指定版本的 typescript（`make portal-deps`）時，lint 結束碼 2，不給結論。`gray-*` 與其他色系一視同仁，沒有准用的中性色票。

**怎麼擋。** pre-commit 與 CI 的 `design-token-usage`（`scripts/tools/lint/check_design_token_usage.py`）每次全量掃描 portal build 會打包的所有原始碼——`tools/portal/src/` 與 `tools/portal/entries/` 下的 `.jsx`、`.js`、`.ts`、`.tsx`（範圍與副檔名定義在 `_lib_palette.py`，由測試對齊 `build.mjs` 與 hook 的 `files:`）——逐檔計數。不是 UTF-8 或讀不到的檔結束碼 2 並點名，不會被略過，與 `tools/portal/palette-baseline.json` 比對。這份檔案是 `{repo 相對路徑: 計數}`，只列計數大於 0 的檔、鍵依字母排序，由 `--update-baseline` 產生。下列四種情況都擋：

| 情況 | 為什麼擋 |
|---|---|
| 某檔計數高於 baseline | 新增了色票 |
| 某檔計數低於 baseline，baseline 沒更新 | 降下來的數字要成為新的上限，否則之後可以再加回去 |
| baseline 列的檔案已不存在 | 過期的條目要清掉 |
| 不在 baseline 的檔案有色票 | 新檔從零開始 |

另外，在 diff 模式（CI 與 pre-commit 的預設）下，每個 head 計數大於 0 的檔，都用同一個計數器重新數一次它在 diff base 上的內容（`git show <base>:<路徑>`），稱為 `base_recount`；改名的檔用舊路徑的內容（改名配對取自 `git diff --name-status -M -z`），base 上不存在的新檔 `base_recount` 為 0。head 的計數高於 `base_recount` 就擋，並把 head 比 base 多出來的色票排在最前面。這個判定不看 baseline 檔的數字，所以加了色票再跑 `--update-baseline` 也過不了；兩邊用同一個計數器，計數定義改變時兩邊一起變，不會被當成新增；改名或搬檔對到舊內容，也不算新增；把既有的註解解開，base 那份數成 0、head 數成實際的數目，照擋。git 失敗或 base 上的檔讀不到，結束碼 2。PR 描述裡的 `bypass-lint: design-token-usage` 只放行 hex、px 與飽和 token 當文字色三條規則，不放行色票：色票是每次都全量比對的上限，放行的增加一合併，之後 main 上每一次執行都會擋。

舊的色票不要求改；要改時改完跑 `--update-baseline`，與程式碼一起 commit。

**逐行豁免。** 同一行的註解寫 `palette-ok: <理由>`，該行不計數。只有寫在註解裡才算（`title="palette-ok: x"` 這種字串不算），理由至少要有一個字母或數字。JSX 裡寫成 `{/* palette-ok: 深色程式碼預覽 */}`，JS 裡寫成 `// palette-ok: …`。沒有依色系或色階的豁免。

**進度怎麼看。** baseline 的加總就是剩下要遷的量；在 2026-11-29 的 head 上是 32 個檔、1513 處。掃描器輸出的 `tailwind_palette` 用同一個計數函式，`summary.palette_baseline` 直接回報 baseline 的檔數與加總，所以掃描器與 lint 對同一個檔的數字一定相同。`token_group`（A／B／C 分組）保留為參考訊號，不擋任何東西，規則以程式為準：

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

`tools/portal/src/interactive/tools/_common/format/severity.js` 在 baseline 中記為 4：

```js {.quote src="tools/portal/src/interactive/tools/_common/format/severity.js"}
function severityBadgeClass(severity) {
  return severity === 'critical' ? 'bg-red-100 text-red-700' : 'bg-amber-100 text-amber-700';
}
```

在檔尾加一行 `export const DEMO = 'text-gray-500';` 後執行 `python3 scripts/tools/lint/check_design_token_usage.py --ci`，結束碼 1，輸出（節錄；diff base 上沒有的色票排在最前面。同一檔另有一則 `base_recount 4 -> head 5` 的判定，格式相同）：

```text
[tools/portal/src/interactive/tools/_common/format/severity.js]
  (d) palette count rose 4 -> 5 (+1); new raw Tailwind palette classes are blocked — use a --da-color-* token
    L23: text-gray-500  (not in the diff base)
    L19: bg-red-100
    L19: text-red-700
    L19: bg-amber-100
    L19: text-amber-700
```

反過來，把第 19 行改成 token 而不更新 baseline，會得到 `palette count dropped 4 -> 0 but the baseline was not updated`，同樣結束碼 1。

### 終態與觸發條件

字串拼接或 template literal 組出來的 class（例如 `'bg-' + color + '-500'`）逐行掃描看不到，計數 baseline 擋不住它。封死它的方法是讓 Tailwind 根本不產生色票：jsx-loader 載入 Tailwind 時設 `tailwind.config.theme.colors`，只留對應到 `--da-color-*` 的項目，預設色系一律不給。

觸發條件：`palette-baseline.json` 的加總為 0，且所有標了 `palette-ok` 的行都已改成 token 或有對應的 theme color（逐行豁免的行本來就不計數，加總為 0 時它們仍在）。條件成立前不做：現在設定會讓 baseline 裡的 1513 處同時失去顏色。

## 背景

**Tier 只看引用數會系統性低估獨立工具。** 早期掃描器只用 `appears_in`（工具在幾份文件被引用）判 Tier：被多份文件引用的工具排進 Tier 1，同樣複雜、只在 1 份文件出現的 portal 工具落到 Tier 3。Tier 決定 token 遷移的先後與 regression 測試預算的分配，排錯了，投入就跟著錯。

**色票不翻色，而且量法要一致。** 寫死的 Tailwind 色票 class 在 `[data-theme="dark"]` 下維持原色，repo 內沒有任何 CSS 覆寫它們；`gray` 與 `slate` 的用途相同（中性前景、邊框、底色），只擋其中一個等於沒擋。要追蹤遷移，lint 擋的範圍與掃描器算的範圍必須是同一份名單，否則兩邊的數字對不起來，進度也無從判斷。

## 後果與已知限制

- **權重是經驗值，沒有校準。** 五項直接相加、各級門檻都是估出來的，沒有拿實際遷移結果驗證過；分組門檻（80／20、palette 與 hex 各 ≤5）也一樣寫死在程式裡。
- **Recency 依賴完整的 git 歷史。** 日期取自 `git log`；在 shallow clone（只抓最近幾個 commit 的 clone）上，很多檔案的最後修改日會落在 clone 的邊界 commit 上，Recency 與 `first_commit` 因此失真，也會影響 `archive_candidates`。
- **Writer 只有 0 與 2。** 判斷靠 key 名稱與原始碼字串比對，沒有中間值；名稱碰巧含 heatmap、setup 之類的字也會拿到 2。
- **掃描器只給建議。** 掃描器純讀取、正常結束碼是 0，沒有接進 pre-commit 或 CI；輸出檔 `docs/internal/component-health-snapshot.json` 列在 `.gitignore`。會擋東西的只有 lint 的色票 baseline。
- **baseline 要跟著程式碼維護。** 遷掉色票或刪檔都要重跑 `--update-baseline`；兩支 PR 改到同一個檔的計數時，baseline 的同一行會衝突，rebase 後重跑即可。
- **改名偵測有門檻。** 改名配對用 git 預設的相似度門檻；改動太多的搬檔會被當成刪除加新檔，新檔的 `base_recount` 為 0，檔內的色票全部算新增。
- **parse error 不給結論。** TypeScript parser 對任何一份檔（head 或 base 那份）回報 parse error 時，結束碼 2 並點名檔案：那份檔的註解可能沒被看到。
- **需要 node 與 portal 的 typescript。** 沒有就不給結論（結束碼 2），不會當成通過。
- **拼接出來的 class 看不到。** 見上文終態；在那之前靠 review。以 `theme()` 取色（例如 `bg-[theme(colors.red.500)]`）或在 class 名裡加跳脫字元的寫法同樣不算。
- **新增豁免要人審，lint 只負責讓它看得見。** 在舊的色票行補上 `palette-ok`，就空出一個計數，可以同時在別行新增一個不帶豁免的色票，總數不變而過關。兩者在計數上分不出來，擋新豁免又會讓豁免失去作用，所以 diff 模式下某檔的豁免比 diff base 多時，lint 列出每個新的豁免（檔案、行號、理由），以及該檔 head 比 base 多出來的未豁免色票，結束碼不變。
- **抽到新的共用樣式檔會被擋。** 把既有的 class 搬到一支新檔（例如 `glossary-styles.js`），新檔在 diff base 上不存在，`base_recount` 為 0，即使 baseline 已更新也會擋。出路有兩個：先把這些 class 遷成 token 再搬，或在新檔逐行加 `palette-ok`。
- **`white`／`black` 也算。** `text-white` 疊在飽和底色上很常見，改的時候要選對應的 token，不能只換成另一個寫死的顏色。
- **portal 的 component-health 頁面不是即時資料。** `tools/portal/src/interactive/tools/component-health.jsx` 內嵌的是一份寫死的快照（頁面標示快照日期 2026-04-17），不會隨掃描器更新；頁面已拿掉分組欄位，色票的現況以 baseline 為準。
- **測試只守住一部分。** `tests/lint/test_check_design_token_usage.py` 守住色票的判定、註解由 parser 判斷（字串裡的 `/*` 不是註解）、逐行豁免、四種擋下的情況、head 不得高於 `base_recount`（解開註解、JSDoc 改成模板字串會擋；改名與計數定義改變放行；`diff.mnemonicPrefix` 不影響結果）、parse error 結束碼 2、字串裡的 `palette-ok` 不算豁免、bypass 不適用於色票、`.js` 有被計數，以及 repo 的 baseline 與 head 一致；`tests/dx/test_scan_component_health.py` 守住掃描器與 lint 匯入同一個函式、對每個註冊工具算出與 baseline 相同的數字，以及 archived 工具的排除與 `archive_candidates` 的判準。Tier 的分數門檻、各訊號的計分規則與 `token_group` 的分組規則沒有直接的單元測試。

## 考慮過的替代方案

| 方案 | 沒選的原因 |
|---|---|
| 保留 `appears_in` 單一訊號 | 系統性低估獨立運作的 portal 工具 |
| 10 個以上的訊號 | 維護成本高；要校準需要 regression 資料 |
| 機器學習分類器 | 工具數只有數十個，也沒有標註好的訓練資料 |
| 只擋本次 diff 新增的行 | 存量永遠不會往下走，也看不出進度；改一行就可能把整行既有的色票算成新增 |
| 只擋 `slate-*`、准用 `gray-*` | 兩者用途相同，換個色系就繞過；與掃描器的名單也對不起來 |
| 只記全 repo 總數的 baseline | 一個檔降、另一個檔升時總數不變，新增的色票擋不到 |
| 比對 diff base 上的 baseline 檔數字 | 計數定義一改，數字就跟著變，分不出是新寫的色票還是量法不同；搬檔也會變成新條目 |
| 只在本次 diff 新增的行含色票時才擋上升 | 把既有註解解開（只刪 `/*`、`*/`）時，改動的行上沒有色票，新的色票照樣放行 |
| 以 `token_density = tokens / (tokens + palette)` 比例當進度 | 從未實作；小工具（3 個 token、0 個色票）比例是 1.0 卻不成熟；每檔計數直接說明還剩多少 |
| 立刻設 `tailwind.config.theme.colors` 只留 token | 存量 1513 處會同時失去顏色；留作終態 |

## 相關

- `scripts/tools/_lib_palette.py`（色票名單與計數函式）
- `scripts/tools/lint/check_design_token_usage.py`、`tools/portal/palette-baseline.json`（lint 與 baseline）
- `scripts/tools/dx/scan_component_health.py`（掃描器）
- [`dev-rules.md`](../internal/dev-rules.md) S1（色票規則與豁免語法）、§T 工具生命週期
- [`component-health-snapshot.md`](../internal/component-health-snapshot.md)
