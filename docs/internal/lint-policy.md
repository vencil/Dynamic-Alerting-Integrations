---
title: "Lint Policy"
tags: [internal, lint, dx, governance]
audience: [contributors, maintainers]
version: v2.9.0
lang: zh
---

# Lint Policy — lint 工具的治理規範

> 對 [`scripts/tools/lint/`](../../scripts/tools/lint/) 下 lint 工具的分類、scope、豁免機制、allowlist 治理。
> 觸發來自 PR #375 retrospective 對 (b)/(c) class lint anti-pattern 的識別。
>
> **EN mirror**：本文件仍在 outline 階段；待 [ADR-019](../adr/019-planning-ssot.md) Accepted 後與 lint-policy 一併 ship `lint-policy.en.md`。

## 1. 為什麼需要 lint policy

PR #375 cleanup 過程中暴露：

- 既有 lint 沒有統一分類，contributor 不清楚某 lint 是 hard-block 還是 soft-warn
- 部分 lint 有 ALLOWLIST 但缺乏「permanent vs transitional」區分，allowlist 隨時間膨脹成垃圾場
- 部分 lint 試圖匡列模糊語義（例如：「使用者可見字串」），結構性永遠假陽 + 假陰
- bypass 機制不存在；偶發合理違規只能 `--no-verify` 整個 pre-commit 跳過，無 audit trail

## 2. 三類 lint 定義

| Class | 性質 | 何時用列舉 | 例子 |
|---|---|---|---|
| **(a) Bounded enumeration** | 列舉是政策 SOT 的鏡像；新增條目就是政策變動 | commit scope（`.commitlintrc.yaml`）/ Rule Pack 數 / valid frontmatter 欄位 / Go test build tag enum | `check_commit_scope_doc.py` / `check_hardcode_tenant.py` |
| **(b) Negative pattern + false-positive escape** | 規則本身是 negative（找壞東西的 regex / AST），allowlist 列舉「這個 pattern 命中但其實合法」的少數例外 | 偵測代號 / 路徑 / 命名違反 + 已知合法例外 | `check_codename_leak.py` / `check_codename_gate.py` / `check_repo_name.py` / `check_ad_hoc_git_scripts.py` |
| **(c) Fuzzy semantic enumeration** | 試圖列舉一個本質模糊的概念（語義空間不可窮舉） | 「使用者可見字串」/「推銷語言」/「過時敘述」 | — |

### 判定邊界（Decision Tree）

```
Q1: 規則的「壞東西」集合，是被某個 SOT（檔案、政策、enum）明確定義的嗎？
    YES → (a)
    NO  → 繼續

Q2: 規則的「壞東西」集合是有限 grammar 的（例如 regex 能完整描述）？
    YES → (b)，allowlist 是 false-positive escape
    NO  → (c)，本質是 heuristic

Q3 (only for (c)): 漏抓 / 誤擋的成本是「reviewer 多看 30 秒」還是「客戶生產出事」？
    前者 → (c)，soft-warn 即可
    後者 → 不該用 lint，改 RFC 流程或 manual gate
```

## 3. 三類 lint 的 scan scope 政策

| Class | scan scope | pre-commit stage | CI behavior | 為什麼 |
|---|---|---|---|---|
| **(a)** | full repo | `[pre-commit]` auto-stage | hard-block（紅燈擋 merge） | 政策一致性必須 holistic 檢查；diff-only 會漏掉 cross-file SOT drift |
| **(b)** | **diff-only**（`git diff --unified=0 origin/<base>` 取 added 行）| `[pre-commit]` auto-stage | hard-block | 避免 collateral damage：engineer A 的合法用法不會在 B 改同檔時被擋（PR #375 Gemini 對抗 reviewer 點出） |
| **(c)** | diff-only | `[manual]` 不入 auto-stage | soft-warn（PR comment 提示，不擋 merge） | 模糊語義永遠有誤差；當 hard-block 會養成 `--no-verify` 習慣，當 soft-warn 反而被認真讀 |

### diff-only 實作標準

```python
def get_added_lines(file_path, base="origin/main"):
    """Return list of (line_no, content) for lines added in current diff vs base."""
    out = subprocess.run(
        ["git", "diff", "--unified=0", base, "--", file_path],
        capture_output=True, text=True, check=True,
    ).stdout
    # parse @@ -X,Y +A,B @@ hunks; return added (`+`) lines with line numbers
    ...
```

統一在 `scripts/tools/lint/_lint_helpers.py` 提供 `get_diff_added_lines(filepath, base=None)` helper，所有 (b)/(c) class lint 共用。base 依序讀 `LINT_DIFF_BASE`、`origin/$GITHUB_BASE_REF`，最後回退 `origin/main`，再取它與 HEAD 的 merge base（`resolve_diff_base_ref`）。這類 lint 是 PR 範圍的檢查（豁免寫在 PR body）：push 到 main 時 workflow 不設 `LINT_DIFF_BASE`，merge base 就是 HEAD，diff 為空；就算 job 晚開始、`origin/main` 已經往前走，也不會把較舊的 commit 判成紅（`tests/lint/test_diff_scan_failure.py`、`tests/ops/test_main_ci_concurrency.py`）。

### ⚠️ Implementation gotcha：GitHub Actions 淺拷貝陷阱

`actions/checkout` 預設 `fetch-depth: 1`（淺 clone，只拉當前 commit）。在 CI 上跑 `git diff origin/main` 會直接 fatal error，因為 `.git` 內根本沒有 `origin/main` ref 的歷史。

**所有 (b)/(c) class lint 對應的 GitHub Actions workflow 必須**：

```yaml
- uses: actions/checkout@<40 位 commit SHA> # vX.Y.Z（本 repo 每個 action 都釘 SHA，見 toolchain-versions.md）
  with:
    fetch-depth: 0    # full history — required for diff-only lints
```

或顯式 fetch base branch：

```yaml
- run: |
    git fetch origin ${{ github.base_ref }}:base-ref
    # then lint can use `base-ref` instead of `origin/main`
```

`_lint_helpers.get_diff_added_lines()` 應該偵測 base ref 不存在時 fail-loud（給清楚錯訊指向本節），不要 silent-fall-through 到「全檔掃描」假裝 diff-aware。

### Diff-aware drift 預期行為

Lint 以 PR 目標分支當下 head 為 base；rebase 後 base 變動可能需 re-run CI。**這是預期行為**，不是 bug——它正是「合併後的最終狀態必須合法」的保證。

### 代號 lint 的 Markdown 範圍：預設全掃、只列例外類別（#4457）

兩支代號 lint 對 Markdown 的範圍**不是**手寫的檔案清單：repo 內所有受追蹤的 Markdown 檔（`git ls-files`，含 `.en.md`）預設都掃，只有 `check_codename_leak.py` 的 `MARKDOWN_EXCLUDES` 列的類別不掃，每條都附理由：`docs/internal/**`、`changelog.d/`、檔名 `CHANGELOG*`（含 `docs/CHANGELOG.md`）、`.github/`、`.agents/`、`.claude/`、`.cursor/`、任何目錄下的 `CLAUDE` 與 `AGENTS`、`tests/`、`third_party` 目錄。另外 `CODENAME_SUBJECT_FILES` 列的檔不掃（ADR-019 與 glossary 兩版，它們本來就在講代號），每筆附理由、須是 tracked 檔，由測試守；這是範圍規則，不是豁免，第二層 gate 也只讀 `iter_files` 給的檔，不另列一份（#4941）。

- **什麼算 Markdown**：mkdocs 自己的副檔名清單（`mkdocs.utils.markdown_extensions`：`.md`、`.markdown`、`.mdown`、`.mkdn`、`.mkd`），而且**不分大小寫**——`README.MD` 在 GitHub 上一樣會被渲染。程式裡的 `MARKDOWN_SUFFIXES` 由測試釘住與已安裝的 mkdocs 相同；`git ls-files` 用 `:(icase)` pathspec，目錄走訪跳過 Markdown 的條件與它同一套。
- **`docs/internal/**` 排除的前提**：internal 頁面照樣會被 mkdocs 建置（連到它的連結仍可用），但**不在公開 nav 裡**，不會被當成網站內容提供給讀者。這個前提由 `tests/lint/test_mkdocs_nav_no_internal.py` 把關：`mkdocs.yml` 的 nav 只要有任何項目指向 `internal/` 就紅（`not_in_nav` 不會把頁面移出 nav，mkdocs 也不會警告兩者重疊）。要讓某份 internal 文件進公開 nav，先把它移出 `docs/internal/` 並清掉代號。
- **`.github/` 的代價**：例外的理由是貢獻者文件，但其中的 issue／PR 範本文字會顯示給外部回報者；排除它等於這幾份範本不受代號檢查，這是接受的取捨，不是遺漏。

- **新增的 md 自動進範圍**（fail-closed）：不用改任何清單。要把一份 md 排除，只能歸進某個既有類別，或新增一個有理由的類別；不接受為單一檔案開例外（那是 `CODENAME_SUBJECT_FILES`，而且要求的是「這份文件的主題就是代號」）。
- **取不到清單就是結束碼 2**：不在 git 工作樹、`git ls-files` 失敗，或一份 md 都沒列出。
- **為什麼不用 frontmatter `audience` 或 mkdocs 發布集合推範圍**：`audience` 回答「誰會讀」，不是「能不能含代號」，且只有少數 md 有標、詞彙不一；`docs/internal/` 只在 mkdocs 的 `not_in_nav`，照樣發布，發布集合分不出內外。
- **hook 的 `files:` 與 `exclude:`**：`codename-leak-check` 與 `codename-gate-check` 用同一組，`exclude:` 就是 `MARKDOWN_EXCLUDES` 的 regex 版本；由 `tests/lint/test_check_codename_leak_portal.py` 對全部受追蹤檔雙向比對，並另在一個放滿怪檔名（大小寫、各種副檔名、例外類別）的暫存 repo 上直接比對 `iter_files` 的實際輸出，不是比對測試自己寫的模型。改例外類別時兩邊一起改。
- Layer 2 在 `--ci` 是整檔掃，所以範圍擴大的那一刻，範圍內每份 md 的舊代號都要先清掉。

### 代號 lint 讀 portal 的方式（#4369、#4402、#4465）

`check_codename_leak.py`（Layer 1）與 `check_codename_gate.py`（Layer 2）讀 portal 的方式相同，且共用同一組函式：

- **範圍是會出貨的檔**：由 esbuild metafile 的 inputs 決定（`node tools/portal/build.mjs --inputs`，經 `scripts/tools/_lib_portal_bundle.py`）。被 import 進 bundle 的 JSON 資料檔要掃；portal 從 repo 其他地方 import 的檔、`tools/portal` 底下 symlink 指向的檔（metafile 記的是實體路徑）也要掃，因為它們一樣出貨。沒有被任何 entry import 的原始碼不掃。「是不是 portal 檔」看的是**有沒有出貨**，不是「在不在 `tools/portal/` 底下」（#4457）：`tools/portal/README.md` 這類 md 不出貨，照一般 Markdown 範圍逐行掃；`CLAUDE.md` 則屬例外類別。
- **執行時讀的資料檔也算出貨**（#4465）：portal 用 `fetchPageData('<檔名>')` 在執行時讀 `docs/assets/<檔名>`（bundle 跑在 `/assets/jsx-loader.html`，裸檔名相對於那個頁面解析），內容一樣顯示給使用者。清單由出貨原始碼的語法樹推出：每個 `fetchPageData(...)` 呼叫的字串字面值，不手寫路徑。讀到的檔依副檔名讀其中的字串：`.json` 讀所有字串 token、`.yaml`／`.yml`（`fetchPageData` 同樣接受）讀所有字串 scalar，鍵也算；讀不成 JSON／YAML 是結束碼 2。經由屬性呼叫（`x.fetchPageData`，或以字串字面值當屬性名的 `x['fetchPageData']`）也算呼叫點。參數不是單一字串字面值（變數、拼接、帶插值的 template）、函式被改名 import 或當值傳遞、`_common/api/api-fetch.js` 以外另有一個 `function fetchPageData`、能 import 到該模組的檔裡出現以非字面值當屬性名的呼叫（`x[k]` 後接引數）這種靜態看不出呼叫誰的寫法、檔名是 `fetchPageData` 本身會拒絕的、或 `docs/assets/` 底下沒有那個檔，都是結束碼 2：lint 說不出那個呼叫會顯示什麼。
- **模組命名空間是允許清單，不是逃逸清單**：凡是指向持有 `fetchPageData` 的模組命名空間的 binding——`import * as ns`、轉手匯出的命名空間（`import * as a` 再 `export { a }`、`export default a`、`export * as x from`，以及經 `export *` 一路轉出的）——**只允許** `ns.名稱` 與 `ns['字面值']` 兩種用法，前者照樣解析並檢查是否為 `fetchPageData`。其餘任何用法一律結束碼 2：當引數傳出（`Reflect.get(ns, …)`、`Object.values(ns)`）、指派、解構、展開、以非字面值當屬性名（`ns[k]`，不論後面有沒有接呼叫）、回傳。經命名空間再取到另一個命名空間（`ns.a` 本身又是命名空間），以及以字面值 `import()`／`require()` 載入這類模組，也是結束碼 2。這和 `fetchPageData` 這個名字本身的規則一致：能讀懂的用法是列舉出來的，其他都算讀不懂。模組的 default import 只有在該模組的 default export 本身就是這類命名空間（`export default a`）時才算命名空間；一個模組 `export * from` api-fetch、又 `export default` 一個元件，import 那個元件不受此限。比對是按名字、且只認 binding 本身緊接的 `.名稱`／`['字面值']`：TS 的 `ns!`／`ns as X`、加了括號的 `(ns).x` 都會 fail-closed 判結束碼 2，不會往下解析。同名區域變數遮蔽了命名空間時，比對不分辨兩者：不帶 `.名稱`／`['字面值']` 的用法（如 `String(api)`）一樣判結束碼 2；寫成 `api.x` 則仍當命名空間成員解析——`x` 若是 `fetchPageData` 就照樣檢查那次呼叫，結果只會多掃檔案，不會漏掃，也不會因此結束碼 2。
- **執行時才決定的程式碼一律結束碼 2**：出貨原始碼裡任何 `import()`／`require()` 的模組名不是字串字面值（變數、帶插值的 template——esbuild 會把 template import 展開成所有能比對到的檔一起打包），以及以 `eval`／`Function` 這兩個名字直接呼叫（`eval(...)`、`Function(...)`、`new Function(...)`），不論該檔能不能 import 到 `fetchPageData`，都是結束碼 2：那裡呼叫了哪個模組的哪個函式不在程式碼裡。間接呼叫（`(0, eval)(...)`、`globalThis.eval(...)`、`window.Function(...)`）不判：它們在全域 scope 執行，看不到模組內的 binding，而正式 build 經 minify 後 import 進來的名字也已改名，從字串裡寫 `fetchPageData` 拿不到它（實測 ReferenceError）。
- **`require` 是允許清單**：出貨原始碼裡識別字 `require`（未被區域宣告遮蔽者；TS 的 `declare` 與沒有函式本體的 overload 簽章不算遮蔽，esbuild 會把它們拿掉）**只允許**直接寫成 `require('<字面值>')` 的呼叫——這種呼叫照前兩條檢查載入的是不是持有 `fetchPageData` 的模組。其他任何引用一律結束碼 2：加括號 `(require)(…)`、TS 的 `require as X`／`require!`、指派給變數（`const r = require`）、`require.call(…)`、`require?.(…)`、`new require(…)`、當引數傳遞、物件簡寫 `{ require }`。這些寫法 esbuild 仍會把載入的模組打包進去，lint 卻讀不到載入的是誰。遮蔽判斷只認函式參數、函式運算式自己的名字、區塊／檔案頂層直接宣告的 `let`／`const`／`var`／`function`／`class`／import、`catch` 變數與 for 迴圈的宣告；沒建模的情形（例如從區塊內 hoist 出去的 `var`）只會多判結束碼 2，不會漏判。
- **頁面直接 `fetch` 的 JSON 也算**（#4465）：`jsx-loader.html` 與 Hub（`docs/interactive/index.html`）用 `fetch(...)` 讀的 `flows.json` 不經過 bundle。頁面的 script 外移在 `tools/portal/src/pages/`（頁面以 `<script src="../assets/dist/page-<名稱>.js">` 載入），頁面與它載入的 script 一起讀（#4984）。這部分重用 `check_portal_asset_shipping.py` 的載入點辨識（`fetch`、`fetchPageData`、`XHR.open`、`.src =`、HTML 標籤；頁面另外經 Python 標準函式庫的 HTML tokenizer 讀，解碼後的標籤、`<script>` 內文，以及下列瀏覽器會執行或當文件渲染的屬性值（`on…` 事件、`srcdoc`、`href`／`src`／`action`／`formaction`／`xlink:href` 裡的 `javascript:` 網址、SVG `<animate>`／`<set>` 的 `to`／`from`／`by`／`values`；`title`、`alt`、`data-*` 等屬性裡以實體寫的標記只是文字，解碼後不再讀，直接寫出的標記仍由逐字讀取計入。頁面腳本自己把屬性值寫回 DOM 的載入不追）讀到的載入點一併計入，全文照樣以文字比對讀一次，兩邊取聯集（#4867）。註解裡的也照算：以文字比對分不出註解與 regex literal（`/\//g`），遮掉註解會連帶遮掉其後真正的載入點；照算只會多出載入點或結束碼 2。識別字只在全檔只被給值一次時追到那個值——宣告、`=` 與複合賦值、解構目標、for-in/of 都算一次；JSX 屬性 `name={…}` 與字串裡的 `name =` 也會被算進去，結果只會多判讀不出），取所有落在 `/assets/` 底下、存在於 `docs/assets/` 的 `.json`。讀的來源是 **bundle 實際的 inputs**（沒被任何 entry import 的原始碼不會出貨，它的載入點不會執行，不讀）加上那支 lint 的 HTML 頁面（`docs/assets/**/*.html`、`docs/interactive/**/*.html`）。頁面照磁碟上的樣子讀、包含未追蹤的檔：Dockerfile 是整個目錄複製，多讀一頁只會多出要解析（或結束碼 2）的載入點，失敗方向仍是 fail-closed。URL 讀不出來、而那支 lint 的 `EXEMPTIONS` 也沒登記為「不是資產」的載入點，是結束碼 2；只證明了目錄的執行時拼接路徑，除了 bundle 自己的 `/assets/dist/` 也是結束碼 2。已知邊界：這條路徑只收 `.json`；頁面讀的 `/assets/dist/` 底下的檔是 build 產物，不從這裡掃（`dist/tool-registry.json` 改在來源掃，見下一條）。
- **工具 registry 只掃發布出去的欄位**（#4850）：`docs/assets/tool-registry.yaml` 經 build 變成 `dist/tool-registry.json`（Hub 與 loader 讀）、`roles:` 另以 define 注入 bundle（入門精靈讀），所以在來源掃，而且只掃 build 真的發布的部分：每個工具的公開欄位與 Hub 的區段，也就是 `tools/portal/registry-entries.mjs` 的 `publicRegistry(loadRegistry(), loadHubSections())` 回傳的內容。這份內容在 lint 執行時向 node 要（`PUBLIC_FIELDS`／`HUB_SECTIONS` 改了，掃描範圍跟著改，Python 端沒有第二份欄位清單），再對 YAML 的節點樹逐一比對位置，命中回報在原始行號。`file:`、`shell:`、`appears_in:` 這類只給 build 用的欄位與註解不掃。哪些 scalar 算文字以 build（js-yaml）為準：PyYAML 讀成布林的 `yes`，build 讀成字串就照掃。build 載不進的 registry、或 YAML 走訪找到的字串數與發布內容對不上（merge key、非字串的 key）都是結束碼 2。工具 tags 的內部代號原本由 `check_hub_registry.py` 另外一套規則檢查，現已移除，改由這兩支代號 lint 判斷；兩者涵蓋的形狀不同，舊規則擋的 `c-3`、`s6b`、`#123`、小寫 `pr-12` 這兩支都不抓，tags 寫這些從此不再被擋（`TRK-N`、`ADR-N` 依 [`glossary.md`](../glossary.md) 內部代號段的註解屬對外核可，本就不該擋）。
- **取不到範圍就是結束碼 2**，不會當成「沒有東西要掃」：沒有 node、esbuild 沒裝、build 失敗、inputs 裡沒有 portal 自己的檔；inputs 裡有 repo 以外的檔（不在 portal 的 `node_modules` 裡）、不是實際一般檔的 input（import 帶 `?`／`#` 後綴、`data:` URL），或 build 沒定義過的虛擬模組；出貨的檔不能以 UTF-8 讀取（esbuild 照樣打包）。
- **只看使用者看得到的文字**：原始碼用 TypeScript parser 取字串字面值、template 文字、JSX 文字與 JSX 屬性字串，註解與 front matter 不看；JSON 看每個字串 token，物件的 key 也算，因為 portal 會用 `Object.keys`／`Object.entries` 把 key 顯示出來，lint 分不出哪些 key 會上畫面。
- **diff 模式下出貨的檔整檔檢查，是設計**：Layer 1 對其他檔只看新增行，對 portal 出貨的檔則和 `--full-scan` 一樣整檔看。一個 PR 第一次把舊檔 import 進 bundle 時，那個檔一行都沒新增，舊內容卻整份出貨；多行 template 或 JSX 文字也是一段 UI 文字。所以只改出貨檔的一行，也會被告知同檔別處的舊代號，這不是誤報，處理方式是一併改掉。portal 目前是乾淨的，代價只有 parse 的時間。
- **已知邊界：跳脫寫法不在範圍**。比對的是字面值的原始碼片段，不是解碼後的值，所以 `"PR-\u0031"`、JSX entity `PR-&#49;2` 這類寫法不會命中；字串拼接、由變數組字也一樣。這些屬於刻意規避，靜態掃描本來就擋不了，目前不處理。日後要處理，做法是改掃解碼後的值，並另外維護解碼後文字與原始行號的對應。
- **parity 的副作用**：兩支 hook 的 `files:`／`exclude:` 由 `tests/lint/test_check_codename_leak_portal.py` 對全部受追蹤檔雙向比對，portal 部分以實際 inputs 加上 `fetchPageData` 讀的資料檔計（hook 裡那幾個 `docs/assets/*.json` 檔名因此會被比對，新增一個 `fetchPageData` 呼叫要同步補上）。決定範圍、但本身不掃的頁面（`is_scope_page`：`docs/assets/**/*.html`、`docs/interactive/**/*.html` 與它們載入的頁面 script `tools/portal/src/pages/*.js`，與 `scan_files` 讀的 HTML 對帳）也列在 `files:` 裡——改頁面的載入點會改變範圍，hook 必須觸發。`tools/portal/entries/` 或 `src/` 底下出現沒有被任何 entry import 的受追蹤 js／jsx／ts／tsx／json 時，Python Tests 會轉紅：要嘛縮窄 `files:`，要嘛刪掉那個死檔。

## 4. PR 描述 bypass（已移除）

lint 曾經接受 PR 描述裡的 `bypass-lint: <lint-name>` 加下一行 `reason: <理由>` 放行。#4887 拿掉了這條路：例外寫進 repo（§5；portal ESLint ratchet 的豁免指令見 §7 的〈Design-token migration 準則〉），跟著程式碼走、在 diff 裡審，main 上的 push 也看得到。PR 描述從來不進 git 歷史，要靠 Markdown 解析器猜頁面上看得到什麼，重跑 CI 讀到的又是觸發事件當時的描述。

現在設定 `PR_BODY` 或在描述裡寫這種區塊，不會讓任何 lint 通過；`tests/lint/test_no_pr_body_exemption.py` 在 `scripts/`、workflow、pre-commit 設定、Makefile 與 da-tools 裡搜尋已知的讀法（`PR_BODY`、`pull_request.body`、`--pr-body-file`、`bypass-lint` 等字串），出現就紅；它比對的是字串，換個名字或改用 `gh pr view --json body` 讀進來就攔不到，這類改動靠 review。

### 豁免不適用 (a) / (c)

- (a) class：違反就是違反政策，沒有「合法例外」一說
- (c) class：本來就 soft-warn，不擋 merge，無需豁免

## 5. 豁免檔 `lint-exemptions.toml`（針對 (b) class；#4887）

lint 擋下的發現若是合法用法、且能以「一個檔＋該檔中唯一的一段文字」（或整個檔）指出來，例外寫進 repo 根目錄的 `lint-exemptions.toml`，在 diff 裡審。指不出檔與文字的發現，例外留在 lint 自己的登記表，清單見下方〈留在程式碼裡的例外〉。這取代原本的 PR 描述放行（§4）：例外跟著程式碼走，main 上的 push 也看得到。portal ESLint ratchet 的豁免指令另記在它自己的 baseline，見 §7 的〈Design-token migration 準則〉。

不讀豁免檔的 lint：`bat-ascii-purity`（cmd.exe 讀錯的位元組不管誰核准都會讓腳本壞掉，沒有合法例外）、`changelog-no-tbd`（例外寫在檔案本身，該行上方 3 行內加 `<!-- changelog-no-tbd: ignore -->`，同樣在 diff 裡審）。

### 一筆豁免

```toml
[[exemption]]
lint = "codename-gate"            # 讀這份檔的 lint 名稱
path = "docs/adr/013-....md"      # 確切的一個檔，repo 相對路徑，不收 glob
match = "TD-42"                   # 選填：發現的文字要含這段字面字串；省略＝整個檔
reason = "為什麼這筆發現是合法的，一行"
tracking = 1234                   # 選填：暫時性的豁免，負責拿掉它的那張開著的票
```

- **比對**：同一支 lint、發現所在檔案的路徑與 `path` 完全相同、`match` 是該 lint 回報文字（行、片段或 token，各 lint 的 docstring 寫明是哪一個）的子字串。不收 glob：pattern 會一直放行沒人審過的新檔。省略 `match` 的整檔豁免給「發現就是那個檔本身」的 lint 用（比照 ruff 的 `per-file-ignores`）。
- **讀取器**：`scripts/tools/lint/_lint_exemptions.py`。每支 lint 以 `LintExemptions("<lint 名稱>", scope="full"|"diff", whole_file=False)` 宣告自己，三個參數都寫字面值，並在同一個模組頂層定義 `in_exemption_scope(rel) -> bool`：回答這支 lint 會不會掃到這個路徑，內容只能轉交給該 lint 自己挑檔用的那段邏輯（範圍常數、glob、述詞），不另抄一份名單：`scope="full"` 是每種模式都完整讀某些檔的 lint，必須呼叫 `.unmatched(...)` 並只傳入那些檔（codename-leak 的 diff 模式仍整檔讀 portal 與 help，就宣告 `full`、diff 模式只傳那部分）；`scope="diff"` 是預設模式下一個檔都不整檔讀、只看新增行的 lint；只有發現就是檔案本身的 lint 宣告 `whole_file=True`，其他 lint 的整檔條目一律拒收（那等於永久關掉該檔的這支 lint）。檔案讀不了或違反 schema 時 lint 回 rc 2，不會讀成「沒有豁免」或「全部豁免」。

### 怎麼守住不飄

清單會飄是因為沒有東西在比對它和現實。這份檔由四層機制對帳，任一層對不上就紅：

| 層 | 檢查 | 何時 |
|---|---|---|
| schema | 鍵只能是上面五個；`reason` 要有看得到的字、不能是 `<...>` 佔位；`path` 是單一檔案路徑；`match` 單行；不重複；同一檔不能同時有整檔與帶 `match` 的條目；依 (lint, path, match) 排序 | 每支讀它的 lint、`lint-exemptions-check` |
| 對樹 | `lint` 是某支 lint 真的在讀的名稱，`scope`／`whole_file` 照它的宣告（從 `LintExemptions(...)` 呼叫點以 AST 收集，不另建名單；呼叫點讀不懂、或模組沒有頂層的 `in_exemption_scope` 就 rc 2）；`path` 是 tracked 檔，且是該 lint 的 `in_exemption_scope` 回答會掃的檔（只對有條目的 lint import 它的模組來問；問不出答案就 rc 2）；`match` 在檔案裡**恰好出現一次**——只出現一次才指得是一個位置，否則日後新增一行同樣文字的發現會被舊條目放過。不分 `scope`：同時有 diff 與 `--full-scan` 模式的 lint 在 pre-commit 跑 diff，`.unmatched` 那層看不到檔案 | `lint-exemptions-check`（pre-commit 每次 commit、CI Lint） |
| 對發現 | 該次執行完整讀過的檔上，沒比對到任何發現的條目算過期（比照 PHPStan baseline 的 `reportUnmatchedIgnoredErrors`） | 宣告 `scope="full"` 的 lint（`lint-exemptions-check` 只確認它的檔案有呼叫 `.unmatched(`，傳什麼進去由 reviewer 看）；宣告 `scope="diff"` 的 lint 合併後就看不到那一行，這層量不到，靠「對樹」那層的「恰好一次」與「在掃描範圍內」 |
| 票的狀態 | `tracking` 指的票必須開著；關了而豁免還在 ⇒ 暫時變永久，沒人審過 | `check_blocker_tracking_open.py` 排程（票的開關發生在 repo 外，PR 閘門看不到） |

**寫不出唯一的 `match` 時**（同一檔有兩行完全相同的發現，或被擋的那行是另一行的子字串）：一處一筆、各自把 `match` 加長到唯一；加長不了就改寫那段文字讓它可以區分，而不是改成整檔豁免。殘留的縫：原本那行刪掉、別處新增一行同樣文字，次數仍是 1，條目會改指新行——這要靠 reviewer 看豁免檔所在檔案的 diff。

不設理由最低長度與過期日：字數擋不住湊數，日期到了沒人處理只會變成定期紅燈；把關的是 reviewer 在 diff 裡讀理由，以及上面這幾層讓沒用的條目留不住。

### 留在程式碼裡的例外（#4941）

以下登記表的發現不是「檔案裡的一行字」，寫不成上面的條目，所以留在各自的 lint 裡。新增一支這樣的登記表要列進這張表，並說明它怎麼判過期；判不了過期的要寫明。

| 登記表 | 鍵 | 為何不進豁免檔 | 過期怎麼抓 |
|---|---|---|---|
| `check_iac_helm.py` `EXEMPTIONS` | (chart, check[, container]) | 發現指的是 render 後的 chart 與容器，不是原始檔的一行 | 該 chart 每個 render 都跑完 lint 卻沒被用到、或 chart 已不存在 → BLOCK |
| `check_k8s_manifests.py` `EXEMPTIONS` | (manifest 路徑, check) | kube-linter 回報的是物件，check 名稱不在檔裡 | ⚠️ 沒有過期檢查；目前 0 筆，新增第一筆時要一併補上 |
| `check_image_pin_capability.py` `EXEMPTIONS` | (chart 目錄或 raw manifest 路徑, 入口, 釘的版號) | 發現是「這個釘版缺某能力」，不在任何一行 | 沒有工作負載對得上的登記（釘版改了、工作負載移除、入口改變）算孤兒；釘的版號已具備能力時算過期——兩者都回 1 |
| `_iac_warn_baseline.py` `REGISTER` | (Dockerfile, hadolint 規則碼) | 欄位比豁免檔多（摘要、退場條件），並產生 `iac-lint-baseline.md` 的表 | 沒有 WARN 用到 → `--ci` 紅（#3863） |
| `check_portal_asset_shipping.py` `EXEMPTIONS` | `路徑::JS 表達式` | 發現以 JS 表達式為鍵，寫不出在檔中唯一的字面字串 | 沒比對到任何載入點 → FAIL |
| `check_orphan_recordings.py` `EXEMPT_ORPHANS` | recording 名稱 | 發現只帶 record 名，而同名定義在規則檔裡不只一處 | ⚠️ 只查名稱還有定義，不查還是不是孤兒 |
| `check_critical_tier_twins.py` `FOR_EXCEPTIONS` | warning 告警名稱 → (W 的 `for`, C 的 `for`) | 值帶資料，且告警名稱在規則檔裡不只一處 | 兩個 `for` 已相等、值對不上、或那組告警已不存在 → 錯誤；只准刪不准增 |
| `check_exporter_capture.py` `COVERED_ELSEWHERE` | rule pack 名稱 | 發現是「這個 pack 沒對真的 exporter 驗過」，以 pack 為鍵 | 不是登記中的 pack、沒有理由、或其實也驗過了 → 錯誤 |
| `check_orphan_lint.py` `ALLOWLIST` | lint 檔名 | — | ⚠️ 沒有過期檢查；目前 0 筆。發現就是那支檔本身，新增第一筆時改寫成豁免檔的整檔條目 |

**範圍規則不是例外**：指名檔案的範圍排除（例如 datools-version-literals 的 `GENERATED_FILES`、codename-leak 的 `CODENAME_SUBJECT_FILES`）說的是「這支 lint 不看這個檔」，屬於該 lint 的掃描範圍，寫在程式碼裡；`in_exemption_scope` 對這些檔答否，所以豁免檔裡寫不進指向它們的條目。它們不列在上表。

**lint 檔外的清單檔**：根目錄的 `.doclinkignore`、`.docorphan-ignore` 已併進豁免檔（doc-links、orphan-docs；後者原本的類別排除改成碼內範圍規則），`.sed-damage-allowlist` 刪除、改成只放行當次 commit 的環境變數（#5021，見下）。cross-ns-url 的例外原本放在 `cross_ns_url_lint.config.yaml`、changelog-tag-parity 的原本是 `UNTAGGED_HEADINGS`，兩者也都併進豁免檔（#4941）；cross-ns-url 原本逐筆必填的退場條件改成 `tracking` 指向的票，不另設「這支 lint 的條目必填 tracking」的特例。仍留在豁免檔外的清單檔是這幾份，各有自己的鍵：

| 清單檔 | 鍵 | 為何不進豁免檔 | 過期怎麼抓 |
|---|---|---|---|
| `.changelog-lint-ignore` | commit SHA | 發現是 commit 的主旨，不在任何檔裡 | `generate_changelog.py --check`：條目不在 `<最新 tag>..HEAD`（tag 取自 `get_latest_tag()`，任何發布線都算）、解析不到或不在 HEAD 歷史上 → 1 |
| `.trufflehogignore` | 路徑 ERE | secret-scan L1 的路徑排除，一筆關掉該路徑上所有偵測器；格式由 `check_secrets_staged.sh` 解讀 | ⚠️ 沒有過期檢查；目前 0 筆 |
| `.trivyignore.yaml`（`components/da-tools/`、`.github/trivy-waivers/<image>/`） | CVE ID（＋路徑） | Trivy 原生格式，發現在映像裡 | 每筆要有同目錄 OpenVEX 證據、第三方映像的釘版要與 nightly 矩陣一致（`tests/ops/test_trivy_waiver_evidence.py`） |
| 各種 `*_baseline.*` | 依 baseline 而定 | 逐步收斂用的量測快照，不是「這筆合法」 | 各自的守衛，不在本節範圍 |

**`sed-damage-guard` 的放行不是清單**：截斷檢查（檔案縮到 HEAD 的一半以下）在合法重構時也會響，放行寫在那次 commit 的環境裡：`SED_DAMAGE_ALLOW_SHRINK=<path>[,<path>] git commit ...`，只放行這一次、這幾個檔，NUL bytes 檢查照跑。原本的 `.sed-damage-allowlist` 在重構落地後沒人刪，累積 78 筆，那些檔日後真的被 `sed` 截斷時永遠抓不到。

### 業界對照

- 行內註解（`noqa`、`eslint-disable -- 理由`、`nosemgrep`、`hadolint ignore=`）隨行存亡、不會飄，但散在各檔、要逐種註解語法支援，Markdown 與 JSON 這類檔案寫不進去。本 repo 的 lint 掃 Markdown、portal 出貨文字、Helm values、Dockerfile、`.bat`，所以集中成一份檔。
- 集中檔（PHPStan baseline、ESLint 9 bulk suppressions、`.trivyignore.yaml`）的通病是殘留條目；PHPStan 預設把對不到的條目報錯，本檔照這個做，另加「`match` 還在檔案裡」補上只看 diff 的 lint 量不到的部分。

## 6. 某支 lint 屬於哪一類

本文件不維護逐項分類清單：清單沒有機制對帳，工具一增減就會漂。要知道某支 lint 屬於哪一類，看它自己的 docstring（有寫的會在 `Lint class` 段）；沒寫的依 §2 的判定邊界判斷。新工具在 docstring 寫明所屬類別。

## 7. 新增 lint 的審核 checklist

PR 新增 lint 須在 PR description 答：

- [ ] 屬於哪一 class？（依 §2 decision tree）
- [ ] ⛔ 目標是 JS / JSX / TSX / CSS 內容嗎？→ 預設用 ESLint / stylelint rule，不要手寫 Python regex scanner（見下方「JS-toolchain-first gate」，已 codified 自動強制）
- [ ] (a)：列舉的 SOT 是什麼？SOT 變動如何同步到 lint？
- [ ] (b)：grammar 邊界明確嗎？allowlist 預期成長速度？
- [ ] (c)：為什麼不用 (a)/(b)？是否真需要 lint，還是 PR review checklist 即可？
- [ ] scan scope 對應 §3？
- [ ] 是否需要豁免？（寫進 `lint-exemptions.toml`，§5）
- [ ] 對 reviewer / contributor 的 friction 評估
- [ ] 這件事的本質是不是 parser？要追狀態機／巢狀／跳脫層級 ⇒ 那不是一條規則，停手找現成 engine（並先讀它的規則清單，確認它真的說得出你要的那個述詞）
- [ ] `language: python` 的 hook 用到第三方套件（如 pyyaml）嗎？→ 在該 hook 加 `additional_dependencies`；hook 跑在自己的 isolated venv，吃不到系統直譯器的套件
- [ ] 改既有 lint 的**預設行為**、或改任何被測試以字串鍵住的識別字（rule 描述、dict key、函式名、印出來的訊息）之前，先 grep 整個 `tests/`，同一顆 commit 一起改——只跑同名測試檔會漏掉別處釘著舊字串的斷言
- [ ] 新工具有 argparse `--help` 嗎？→ `tests/shared/test_bilingual_help_contract.py` 把每支工具分進恰好一格，**沒登記就預設要求雙語**。二選一，不要停在中間：真的接 `_lib_i18n`（`i18n_text`，或文字表加 `lookup`）讓 help 隨 `DA_LANG` 切換，**或**登記進 `ENGLISH_ONLY`（附一行理由，並在同一顆 commit 調 `test_allowlists_shrink_only_count_pin`）且 help 完全不含 CJK。英文 description 夾一個中文 `help=` 的中間態，兩格都會紅
- [ ] 本地驗證跑 `pytest tests/`，不是只跑 `tests/<自己那層>/`——管「新增 CLI 工具」的契約測試住在 `tests/shared/`（雙語 help、`test_every_cli_entrypoint_imports_a_hardening_carrier` 要求 entrypoint **直接** import stdout hardening carrier、寫入閘門 `test_output_path_write_failure.py`）與 `tests/ops/`，只跑自己那支一定漏
- [ ] 工具會寫檔嗎？→ 先分類，再用 `_lib_output` 的對應入口（`_lib_io` 轉出同名，但 `_lib_output` 不載入 PyYAML 與 `_lib_constants`），不要自己 `open(path, "w")`＋chmod：輸出會被讀回（工具自己，或 repo 內另一支工具——後者在該列的 `readers` 以 `Reader(工具, argv)` 指名，由寫入稽核量到讀取）、預設是被追蹤的檔、或被 repo 外的程式整份載入（`EXTERNAL_READERS`，只有 owner 能加）⇒ artifact，用 `write_repo_artifact`（旗標宣告 `_lib_validation.artifact_file_type()`）；服務為了自己運作而建、跑完不留給人讀的工作目錄（`caller_path_manifest.yaml` 宣告 `kind: runtime` 的旗標，例如 `generator-service --work-dir`）⇒ runtime，目錄用 `make_runtime_dir`、檔用 `write_runtime_file`／`open_runtime_file`：目錄不得是 symlink，已存在的必須屬於 euid 且 `mode & 0o077 == 0`，新建的是 0700；檔先 unlink 再以 `O_CREAT|O_EXCL|O_NOFOLLOW` 0600 建立（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）。誰可以呼叫由 manifest 雙向推出（`tests/shared/test_runtime_entry_callers.py`），寫入落點由 generator-service 在寫入稽核下的控制組量（`tests/ops/test_gsvc_runtime_writes.py`）；其餘（含 append）⇒ operator，用 `write_operator_output`（旗標宣告 `operator_file_type()`）；目錄用 `ensure_dir`（`output_dir_type()`）。分類錯了 `test_output_path_write_failure.py::test_the_class_follows_the_read_back` 紅，新增輸出旗標要在同檔的 `ROWS` 加一列。沒有旗標的寫入（產生器重寫被追蹤的檔、`--fix`、暫存檔、marker）由 [`test_raw_write_sinks_are_listed.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/shared/test_raw_write_sinks_are_listed.py) 管（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）：`scripts/` 底下每個裸寫入 sink 都要在兩張清單之一——`DEBT`（該走入口而還沒走的，只減不增）或 `REGISTERED`（暫存檔與 marker 這類三類契約不涵蓋的，新增要標 `scratch`／`state`）；新的裸寫入會讓它轉紅。一次改寫多個 artifact 的工具把 `(path, content)` 收齊後交給 `write_repo_artifacts` 一次寫（每個目標先判斷寫得進去才寫第一個）；在迴圈裡逐檔呼叫 `write_repo_artifact`——直接、或經同模組會呼叫它的函式——由 [`test_artifact_writes_are_batched.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/shared/test_artifact_writes_are_batched.py) 擋，它的 `ALLOWED` 是既有的例外，以 `(模組, 函式)` 記站點數並配一行理由，鍵與數量以 digest 凍結、只減不增：例外函式裡淨多一個迴圈站點也紅（計的是站點、不是寫入次數：外面多套一層迴圈、交給 `map` 的 lambda 裡多一個寫入都不變；數量凍結、位置不凍結，同一函式一進一出看不見），站點移除記進 `REMOVED`、不改 `ALLOWED`（[#4250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4250)、[#4629](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4629)）

### JS-toolchain-first gate（codified，#444 follow-up）

**規則**：lint 的**目標檔案**若為 JS / JSX / TSX / CSS / SCSS，**預設應實作為
ESLint / stylelint rule**，而非手寫 Python regex scanner。理由：這些 engine
已內建 AST parser（非脆弱 regex）、autofix、editor 整合、rule 生態系；手寫
Python 掃描是重造輪子。repo 已有 ESLint toolchain（`tests/e2e/eslint.config.mjs`
與 `tools/portal/eslint.config.mjs`，後者帶本地 plugin `tools/portal/eslint-rules/`），
新 JS lint 的 marginal cost 低。實例：Tailwind 色票 ratchet（#4292）原本以 Python
逐行計數，一再在「Python 重新拆解 JS」的邊角出錯（註解、字串裡的 `/*`、非 `\n`
斷行），改成 ESLint rule `da/no-tailwind-palette` 加 ESLint 內建的 bulk suppressions，
自寫的部分只剩比對 suppressions JSON 的 diff 檢查。

**自動強制**（不靠人腦記 checklist）：`scripts/tools/lint/check_lint_toolchain_fit.py`
（pre-commit `lint-toolchain-fit`，於任何 `scripts/tools/lint/*.py` 或 `lint-exemptions.toml`
變更觸發）偵測「以 `glob`/`rglob` 掃 `*.jsx`/`*.tsx`/`*.css`/`*.scss` 內容」的 lint；
沒有豁免條目者 → **BLOCK**。逃生門（同 (b) class 豁免精神）：ESLint/stylelint
確實無法覆蓋者（cross-file registry parity、雙語語意、diff-only
plumbing），在 `lint-exemptions.toml` 加一筆 `lint = "lint-toolchain-fit"`、該 lint 的路徑、
不寫 `match` 的條目，reason 寫一行 justification 即放行；偵測不再命中的條目會被報成過期。既有的
JS-targeting DIY lint 已 grandfather（**不做 retroactive migration**，符合 §2 +
lint-adoption hybrid policy）。判準的例子：`check_portal_asset_shipping.py` 的斷言對象是 **da-portal Dockerfile 的 COPY
集合**，JSX 只是「URL 被讀出來的地方」——ESLint 看不見 container build，屬上述
cross-file parity 類別。判準是**斷言對象**而非**掃描對象**：掃到 JSX 不等於它是
JS lint。偵測刻意**窄**（只認目錄 content-scanning、排除
`.ts`/`.js` 與裸字串提及）以避開「用 regex 重造 AST 來抓重造輪子」的自我打臉；
`--list` 印出命中集，false-negative 可接受、危險的 false-positive 為零。

### Design-token migration 準則（#444 收尾上抬）

ESLint 規則 `da/no-hardcoded-hex`、`da/no-hardcoded-px`、`da/no-saturated-text-token`
（`tools/portal/eslint-rules/design-tokens.js`，與色票規則 `da/no-tailwind-palette` 同一套
每檔每規則計數 ratchet，見 [dev-rules S1](dev-rules.md) 與 [ADR-013](../adr/013-component-health-token-density-metric.md)）
擋 portal 原始碼新增的硬編碼 hex／px，以及**飽和 error/warning token 當文字色**
（`text-[…--da-color-error)]` → 改 AA 版 `-error-text`/`-warning-text`，WCAG 1.4.3）。
既有違規記在 `tools/portal/eslint-suppressions.json`，只准減少。px 規則認得 `style`／`…Style` 變數、`styles`／`…Styles` 樣式表、同檔宣告後經名稱傳進 `style` 的物件、`px(12)` 與字串裡 `{ … }` 區塊的 CSS；hex 規則把不在樣式語境、只由數字組成的 `#123` 當票號（Tailwind 方括號 `bg-[#333]`、`[background:#333]`、CSS 函式引數、顏色屬性與 `x.style.y =` 的值算樣式語境；JSX 文字不算；連結豁免只給 JSX 屬性 `href`／`to`／`id`／`src` 等與 markup 字串裡的 `href`／`xlink:href`，物件屬性、`data:` URI 與 SVG 動畫元素的 `to` 不吃豁免）。規則看不到的寫法（跨檔 import 或函式參數傳入的樣式物件、經變數傳入的值、名稱不是 `px` 的 helper、`{ … }` 與 `style="…"` 以外的 CSS 字串、巢狀 CSS 的外層、Tailwind 任意值 `p-[42px]`、`el.style.padding =`、`` `${h}px` `` 與 `34 + 'px'`、大寫 `PX`、解構或 `useMemo` 取得的樣式物件、沒在同檔傳進 `style` 的屬性 key 樣式表；hex 的單獨值字串與大寫屬性名宣告、CSS 變數任意屬性 `[--brand:#333]`；反向誤報 `see [issue:#123]`）及理由見 ADR-013「後果與已知限制」，遷移時一併人工檢查。
**遇到既有違規要遷移成 `var(--da-*)` token 時，依下列耐久準則**
（原 `token-migration-cheatsheet.md` 的決策核心，Phase 1 遷移完成後上抬至此；該
cheatsheet 的逐值對照表屬一次性易腐內容，已隨 Phase 1 收尾移除）：

1. **語意優先於數值**。先問「這個值**代表什麼**」再選 token —— 錯誤紅選
   `--da-color-error`，不是看到 `#ef4444` 就硬配同值 token。同一個 hex 在不同語境
   可能對到不同 token（例：`#1e293b` 當主文字 → `--da-color-fg`，當深底 → `toast-bg`）。
2. **fontSize px → `--da-font-size-*`**；**spacing px → `--da-space-*`**（若 scale 有對應）。
3. **layout 尺寸 px**（`maxWidth`/`minWidth`/一次性版面值）通常無語意 token →
   上一行加 `// eslint-disable-next-line da/no-hardcoded-px -- <why>`（JSX 裡用
   `{/* … */}` 包起來；認可的豁免，非技術債；新增時跑 `make eslint-suppressions`，把 `tools/portal/eslint-directive-baseline.json` 多出的那幾行一起 commit）。
4. **`var(--token, #fallback)` 的 CSS fallback**：design-tokens.css 是 SSOT 且有
   `check_undefined_tokens` 護著，fallback 是冗餘 → 移除只留 `var(--token)`。**注意**
   fallback 常暴露語意 bug（同 token 配不同 fallback ⇒ 原作者其實要不同色），趁機修正。
5. **完全無語意對應的一次性色**：保留原值，上一行加
   `// eslint-disable-next-line da/no-hardcoded-hex -- no token match`（新增時同樣更新 directive baseline），
   **不要**為單一用途硬塞語意不明的新 token；若是成套的領域分類色（如 dependency-graph
   的節點類型），才在 design-tokens.css 新設一組 token（見 §3.6 of design-system-guide，#726）。
6. **豁免精確語法**：只有 `// eslint-disable-next-line da/<規則> -- <理由>`（理由必填）；
   行尾 `/* token-exempt */` 已不再有作用。`#fff`/`#000`、`0/1/2px`(border)、`%`/`vh`/`em` 等
   非 px 單位、React 不補 px 的屬性（`opacity`/`zIndex`/`flex`/`fontWeight` 等）不報。

> **gate scan mode**：不是 diff-only，而是全掃加每檔每規則的計數上限（ESLint bulk
> suppressions）。diff-only 只看新增的行，改到一行就把該行既有的違規算成新增；計數上限
> 讓既有違規留在原地、任一檔任一規則的計數上升就擋，進度也看得到（#4404）。改動過的檔另外
> 逐則比對報告訊息：同檔同規則刪一個舊的、加一個不同值的，計數不變也擋；同一個值換位置擋不到，
> 靠 review。規則本身放寬造成的上升，base 內容在新規則下已有那麼多報告時只列說明（#4476，ADR-013）。
> 豁免指令壓住的每一則報告，依檔案、規則與訊息記在 `tools/portal/eslint-directive-baseline.json`
> （`make eslint-suppressions` 重寫）；整棵樹要與它完全一致，多一則、少一則、換了值都擋（#4887）。

## 8. 季度治理 cadence

每季度（與 release 對齊）：

1. **Allowlist 過期 sweep**：`check_allowlist_expiry.py --ci` 執行，過期條目處理
2. **(c) class 重評**：是否仍有價值？是否該升級成 (b) 或 (a)？是否該 retire？
3. **新 lint 提案 review**：累積的「該機器化但還沒做」候選統一拍板
4. **JS-toolchain-migratable sweep**（§7 gate 的 grandfather 集）：檢查標了
   `Migratable=YES` 的 DIY lint 是否有可隨手改寫為 ESLint/stylelint rule 者
   （不強制遷移，僅作為該檔需大改 / 前端 toolchain 演進時的路標）。清單的 SoT 是
   `lint-exemptions.toml` 裡 `lint = "lint-toolchain-fit"` 的條目：可遷移的那幾條，reason 以
   `Migratable=YES` 開頭；`check_lint_toolchain_fit.py --list` 印出實際命中集。本文件不另列一份。
   ⚠️ 只列偵測命中的 lint：不以 `glob`/`rglob` 掃 JS 內容的 DIY lint 不在清單上，也就不在這個 sweep 裡。

## Future Work

- 自動化 SOT-driven allowlist 同步：例如 `check_commit_scope_doc.py` 從 `.commitlintrc.yaml` 自動 sync，無需手動更新 lint
- (c) class 替代方案 RFC：LLM-augmented review（用 Claude/Gemini 跑 PR review 補位 lint 無法處理的模糊語義）

## 關聯

- 本文件與 [ADR-019](../adr/019-planning-ssot.md) 同 PR ship；ADR-019 的 `check_planning_status_sync.py` 是新 (b) class lint
- 與 [dev-rules.md #4 Doc-as-Code](dev-rules.md) 配合：dev-rules 規範作者該做什麼，本文件規範自動化該擋什麼
- 豁免機制的起點是 PR #375 對 lint hard-block + full-file scan 的 collateral damage 識別
