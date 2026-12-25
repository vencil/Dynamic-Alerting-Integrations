---
title: "Lint Policy"
tags: [internal, lint, dx, governance]
audience: [contributors, maintainers]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---

# Lint Policy — lint 工具的治理規範

給寫 lint、被 lint 擋下、或要替 lint 開例外的人。工具在 [`scripts/tools/lint/`](../../scripts/tools/lint/)。

| 我要做什麼 | 看哪節 |
|---|---|
| lint 擋下的東西是合法的，要開例外 | [§5](#5-豁免檔-lint-exemptionstoml) |
| 新增一支 lint | [§2](#2-三類-lint-定義) 分類 → [§3](#3-三類-lint-的-scan-scope-政策) 定範圍 → [§7](#7-新增-lint-的審核-checklist) 逐項檢查 |
| lint 在 CI 報 diff base 找不到 | [GitHub Actions 淺拷貝陷阱](#️-implementation-gotchagithub-actions-淺拷貝陷阱) |
| 看不懂代號 lint 掃了什麼 | [代號 lint 的範圍](#代號-lint-的範圍) |
| 把寫死的顏色或 px 改成 token | [Design-token migration 準則](#design-token-migration-準則) |
| 每季維護 | [§8](#8-季度治理-cadence) |

## 2. 三類 lint 定義

| 類別 | 性質 | 例子 |
|---|---|---|
| **(a) 有界列舉** | 清單就是政策的鏡像，加一條等於改政策 | `check_hardcode_tenant.py` |
| **(b) 負面 pattern＋例外** | 用有限的 pattern 找壞東西，少數合法命中另開例外 | `check_codename_leak.py`、`check_repo_name.py` |
| **(c) 模糊語意** | 想列舉一個列不完的概念（「推銷語言」「過時敘述」） | 目前沒有 |

依序問：

1. 「壞東西」的集合由某個檔案、政策或 enum 明確定義？是 → **(a)**。
2. 能用 regex 或 AST 完整描述？是 → **(b)**。
3. 都不是 → **(c)**。漏抓的代價只是 reviewer 多看 30 秒，做成提示即可；代價是客戶出事，就不該用 lint，改用人工關卡。

某支 lint 屬於哪一類寫在它的 docstring（`Lint class` 段），這裡不列清單。

## 3. 三類 lint 的 scan scope 政策

| 類別 | 掃描範圍 | 行為 | 為什麼 |
|---|---|---|---|
| **(a)** | 全 repo | auto stage，擋 | 一致性要整體檢查，只看 diff 會漏掉跨檔 drift |
| **(b)** | **只看 diff 新增的行** | auto stage，擋 | 改同一個檔的人，不該為別人先前的合法用法被擋 |
| **(c)** | 只看 diff | manual stage，只提示 | 模糊判斷永遠有誤差，硬擋會養成 `--no-verify` 的習慣 |

**diff 怎麼算**：用 `_lint_helpers.py` 的 `resolve_diff_base_ref` 與 `get_diff_added_lines`，不要自己呼叫 `git diff`。base 依序取 `LINT_DIFF_BASE`、`origin/$GITHUB_BASE_REF`、`origin/main`，再取它與 HEAD 的 merge base。push 到 main 時 diff 為空，這是預期的。

### ⚠️ Implementation gotcha：GitHub Actions 淺拷貝陷阱

**症狀**：lint 在 CI 結束於 2，說 diff base 找不到或沒有 merge base。

**原因**：`actions/checkout` 預設只抓一個 commit，沒有 `origin/main` 的歷史。

**修法**：checkout 加 `fetch-depth: 0`：

```yaml
- uses: actions/checkout@<40 位 commit SHA> # vX.Y.Z
  with:
    fetch-depth: 0    # full history — required for diff-only lints
```

或先抓 base branch，再以 `LINT_DIFF_BASE` 指向它。本地的 shallow clone 用 `git fetch --depth=1000 origin main`。

⛔ helper 找不到 base 時報錯是刻意的，不要改成默默退回全檔掃描。

### 代號 lint 的範圍

`check_codename_leak.py` 與 `check_codename_gate.py` 擋內部代號出現在對外內容。範圍寫在前者的檔頭，這裡只列被擋時要知道的：

- **Markdown 預設全掃**，新檔自動納入。不掃的是 `MARKDOWN_EXCLUDES` 列的類別（`docs/internal/**`、`changelog.d/`、`CHANGELOG*`、agent 指示檔、`tests/` 等）。要排除就歸進某個類別，不為單一檔案開例外；主題本身就是代號的文件，才列入 `CODENAME_SUBJECT_FILES`。
- **`docs/internal/**` 能排除，前提是它不在公開 nav 裡**（`tests/lint/test_mkdocs_nav_no_internal.py` 把關）。要公開某份 internal 文件，先移出該目錄並清掉代號。
- **`.github/` 不掃**：issue／PR 範本雖然會顯示給外部回報者，也不受檢查，這是接受的取捨。
- **portal 掃「會出貨的檔」**：bundle 打包的原始碼與資料檔、執行時讀的 `docs/assets/` 資料檔，以及工具 registry 的公開欄位。註解不掃。
- **只改一行，也會被告知同檔別處的舊代號**：portal 出貨檔與 da-tools help 一律整檔檢查。這是設計，一併改掉。
- **結束碼 2 是「判斷不了範圍」**：沒有 node、portal 依賴沒裝（跑 `make portal-deps`）、build 失敗，或程式寫法讓 lint 看不出載入了哪個檔。後者把 `fetchPageData`、`import()`、`require()` 的參數改成單一字串字面值，並避免 `eval`。
- **抓不到**：跳脫寫法、字串拼接與變數組出來的代號。

改範圍時，兩支 hook 的 `files:`／`exclude:` 要一起改，`tests/lint/test_check_codename_leak_portal.py` 會雙向比對。

## 5. 豁免檔 `lint-exemptions.toml`

lint 擋下的東西若是合法用法，在 repo 根目錄的 `lint-exemptions.toml` 加一筆，和程式碼一起在 diff 裡審。適用 (b) 類；(a) 類的違反就是違反政策，沒有例外。

⛔ 寫在 PR 描述裡沒有用，沒有 lint 會讀。

```toml
[[exemption]]
lint = "codename-gate"            # 讀這份檔的 lint 名稱
path = "docs/adr/501-one-source-for-planning-items.md"      # 確切的一個檔，不收 glob
match = "TD-42"                   # 選填：發現的文字要含這段字；省略＝整個檔
reason = "為什麼這筆發現是合法的，一行"
tracking = 1234                   # 選填：暫時性的豁免，負責拿掉它的那張開著的票
```

- **`match` 要在該檔恰好出現一次**。不唯一就加長；加長不了就改寫那段文字，不要改成整檔豁免。
- **省略 `match`**（整檔）只給「發現就是檔案本身」的 lint 用，其他 lint 會拒收。
- **暫時性的**填 `tracking`；票關了而豁免還在，排程檢查會報。

**沒用的條目留不住**：`lint-exemptions-check` 每次 commit 檢查格式、lint 名稱、檔案在掃描範圍內、`match` 恰好一次；會整檔掃描的 lint 另把沒命中的條目當過期。只看 diff 的 lint 合併後看不到那一行：若原本那行刪掉、別處又新增同樣文字，條目會改指新行，要靠 reviewer 看。

**讓新的 lint 支援豁免**：用 `_lint_exemptions.py` 的 `LintExemptions("<lint 名稱>", scope=..., whole_file=...)`，並在模組頂層定義 `in_exemption_scope(rel)`，用法寫在該檔檔頭。檔案讀不了或格式錯誤時回 2，不當成「沒有豁免」。

### 不適用豁免檔的

- `bat-ascii-purity`：cmd.exe 會讀錯，沒有合法例外。
- `changelog-no-tbd`：在該行上方 3 行內寫 `<!-- changelog-no-tbd: ignore -->`。
- `sed-damage-guard`：放行只對當次 commit 有效，見 [dev-rules §11](dev-rules.md)。
- portal 的 ESLint 規則：見 [Design-token migration 準則](#design-token-migration-準則)。

### 留在程式碼裡的例外

有些發現指不到「檔案裡的一行字」，登記在 lint 自己的表。新增這樣的登記表要列進來，並說明怎麼抓過期。

| 登記表 | 鍵 | 過期怎麼抓 |
|---|---|---|
| `check_iac_helm.py` `EXEMPTIONS` | (chart, check[, container]) | 沒用到 → 擋 |
| `check_k8s_manifests.py` `EXEMPTIONS` | (manifest 路徑, check) | ⚠️ 沒有檢查；目前是空的，新增第一筆時要一併補上 |
| `check_image_pin_capability.py` `EXEMPTIONS` | (chart 或 manifest, 入口, 釘的版號) | 對不上工作負載、或該版已具備能力 → 擋 |
| `_iac_warn_baseline.py` `REGISTER` | (Dockerfile, hadolint 規則碼) | 沒用到 → 擋 |
| `check_portal_asset_shipping.py` `EXEMPTIONS` | `路徑::JS 表達式` | 沒用到 → 擋 |
| `check_orphan_recordings.py` `EXEMPT_ORPHANS` | recording 名稱 | ⚠️ 只查名稱還有定義，不查還是不是孤兒 |
| `check_critical_tier_twins.py` `FOR_EXCEPTIONS` | warning 告警名稱 | 值已相等、對不上或告警不存在 → 擋；只准刪不准增 |
| `check_exporter_capture.py` `COVERED_ELSEWHERE` | rule pack 名稱 | 不是登記中的 pack，或其實也驗過了 → 擋 |

另外幾份清單檔有自己的格式：

| 清單檔 | 鍵 | 過期怎麼抓 |
|---|---|---|
| `.changelog-lint-ignore` | commit SHA | `generate_changelog.py --check` |
| `.trufflehogignore` | 路徑 regex | ⚠️ 沒有檢查；目前是空的 |
| `.trivyignore.yaml` | CVE ID＋路徑 | 見 [映像 CVE 掃描與豁免](iac-lint-baseline.md#映像-cve-掃描與豁免) |

「這支 lint 不看這個檔」是**掃描範圍**，不是例外，寫在 lint 的程式碼裡，不列在上面。

## 7. 新增 lint 的審核 checklist

**該不該做、怎麼做**（寫在 PR 描述）：

- [ ] 屬於哪一類（§2）？(a) 的清單來源是哪個檔；(b) 的例外預期會長多快；(c) 為什麼不用 review checklist 就好？
- [ ] 範圍符合 §3？要不要支援豁免（§5）？
- [ ] 目標是 JS／JSX／TSX／CSS？用 ESLint 或 stylelint rule，見下一節。
- [ ] 要追狀態、巢狀或跳脫？那是 parser，不是規則：找現成引擎，並先確認它說得出你要的判斷。

**寫的時候**：

- [ ] docstring 寫明類別與已知抓不到的寫法。
- [ ] hook 用到第三方套件時，在該 hook 加 `additional_dependencies`：它跑在自己的環境，看不到系統的套件。
- [ ] `--help` 二選一：接 `_lib_i18n` 做雙語，**或**登記進 `test_bilingual_help_contract.py` 的 `ENGLISH_ONLY` 且 help 完全沒有中文。混用會紅。
- [ ] 會寫檔的工具照下面〈寫檔用哪個入口〉。
- [ ] 改既有 lint 的預設行為或印出的訊息前，先 grep 整個 `tests/`，同一個 commit 一起改。
- [ ] 本地跑 `pytest tests/`，不要只跑自己那一層：管新工具的契約測試在 `tests/shared/` 與 `tests/ops/`。

### 寫檔用哪個入口

用 `scripts/tools/_lib_output.py` 的入口，不要自己 `open(path, "w")`：

| 這個檔是 | 入口 |
|---|---|
| **artifact**：被追蹤的檔、會被 repo 內的工具讀回，或被 repo 外的程式整份載入 | `write_repo_artifact`；一次多個檔用 `write_repo_artifacts`，不要在迴圈裡逐檔呼叫 |
| **runtime**：服務自己運作用、不留給人讀的工作目錄 | `make_runtime_dir`、`write_runtime_file`、`open_runtime_file` |
| **operator**：其餘，含 append | `write_operator_output`；目錄用 `ensure_dir` |

輸出旗標的 argparse `type=` 用 `_lib_validation` 對應的函式（`artifact_file_type()`、`operator_file_type()`、`output_dir_type()`），並在 `tests/shared/test_output_path_write_failure.py` 的 `ROWS` 加一列；分類錯了它會紅。沒有旗標的寫入由 `test_raw_write_sinks_are_listed.py` 管，迴圈寫入由 `test_artifact_writes_are_batched.py` 管，登記方式寫在各檔檔頭。

### 目標是 JS 或 CSS：用 ESLint／stylelint

**規則**：lint 要判斷的對象是 JS／JSX／TSX／CSS／SCSS 時，寫成 ESLint 或 stylelint rule（portal 的在 `tools/portal/eslint-rules/`），不要用 Python regex 掃。

**為什麼**：引擎有現成的 parser、自動修正與編輯器整合；用 regex 拆 JS，會一直在註解、字串、斷行的邊角出錯。

**由誰擋**：`lint-toolchain-fit`。它只認得用 `glob`／`rglob` 掃這些副檔名的寫法。

**例外**：引擎看不到的判斷，例如跨檔一致性、雙語語意、對照 Dockerfile。看的是**在判斷什麼**，不是掃到什麼檔。在 `lint-exemptions.toml` 加一筆 `lint = "lint-toolchain-fit"`、不寫 `match`。

### Design-token migration 準則

portal 寫死的顏色與 px 由 ESLint 規則擋（機制見 [dev-rules S1](dev-rules.md)，設計理由見 [ADR-500](../adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)）。把既有的改成 `var(--da-*)` 時：

1. **先看意思，再看數值**：錯誤的紅選 `--da-color-error`，不要因為數值相同就配。同一個 hex 在不同地方可能對到不同 token。
2. **字級**用 `--da-font-size-*`，**間距**用 `--da-space-*`。
3. **飽和的 error／warning 不當文字色**，改用 `-error-text`／`-warning-text`，否則對比不足。
4. **一次性的版面尺寸**（`maxWidth` 之類）沒有對應 token 時，保留並加豁免註解。
5. **`var(--token, #fallback)`** 拿掉 fallback。⚠️ 同一個 token 配了不同 fallback，表示原作者要的是不同顏色，趁機修正。
6. **找不到對應的一次性顏色**：保留並加豁免註解，不要為單一用途新增 token。成套的分類色才新增一組，見 [design-system-guide](design-system-guide.md)。

豁免註解只有一種寫法：上一行 `// eslint-disable-next-line da/<規則> -- <理由>`（JSX 裡用 `{/* … */}` 包起來）。加完跑 `make eslint-suppressions`，把改動的 baseline 一起 commit。

**規則看不到、要人工檢查的寫法**：

- 跨檔 import、函式參數或變數傳入的樣式值；解構或 `useMemo` 得到的樣式物件；沒在同檔傳進 `style` 的樣式表
- 名稱不是 `px` 的 helper、`` `${h}px` ``、`34 + 'px'`、大寫 `PX`、`el.style.padding =`
- Tailwind 任意值 `p-[42px]`、CSS 變數任意屬性 `[--brand:#333]`
- `{ … }` 與 `style="…"` 以外的 CSS 字串、巢狀 CSS 的外層
- 單獨成值、只由數字組成的 hex，或以大寫屬性名宣告的 hex

反過來，`see [issue:#123]` 這種寫法會被誤報成顏色。

## 8. 季度治理 cadence

1. **登記表**：看 [§5](#留在程式碼裡的例外) 標 ⚠️ 的幾份，沒有機器抓過期，人工核對。
2. **候選**：累積的「該機器化但還沒做」一次決定。
3. **可改寫成 ESLint 的 lint**：`lint-exemptions.toml` 裡 `lint = "lint-toolchain-fit"` 且理由以 `Migratable=YES` 開頭的條目。不強制遷移，該檔要大改時順便做。`check_lint_toolchain_fit.py --list` 印出實際命中的。
