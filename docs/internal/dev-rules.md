---
title: "開發規範 (Development Rules)"
tags: [documentation, governance]
audience: [all]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---
# 開發規範 (Development Rules)

> 改這個 repo 的程式、設定或文件之前要遵守的規則。每條寫三件事：規則、為什麼、由誰擋。
> 有 hook 或測試擋的，細節看它的錯誤訊息與檔頭；標「靠 review」的沒有機器守，要自己記得。
>
> pre-commit 共 145 auto-run + 5 manual-stage hooks，清單見 `.pre-commit-config.yaml`；這組數字由 `make sync-counts` 寫回，不要改寫句型。哪些只在 CI 或只靠人把關，見 [hook-vs-skill-coverage.md](hook-vs-skill-coverage.md)。

| 我要做什麼 | 看哪條 |
|---|---|
| commit、push、開 PR | [#12](#12-branch--pr-流程禁止直推-main)、[§P](#p-流程紀律)、[#4](#4-doc-as-codechangelog--readme-同步更新) |
| 寫或改 Python 工具 | [#13](#13-da-tools-子命令-exit-code----json----ci-約定)、[#5](#5-sast7-條安全-review-準則)、[#9](#9-i18n-三層架構) |
| 改規則、閾值、設定欄位 | [#2](#2-tenant-agnostic產品程式碼與規則禁止-hardcode-tenant-id)、[#3](#3-三態custom--default省略-disable)、[#8](#8-sentinel-alert-模式)、[#14](#14-合法值不得同時當作無法辨識時的-fallback) |
| 改 portal 互動工具 | [互動工具變更 SOP](#互動工具變更-sop)、[S1–S6](#s-portal-程式碼規則)、[§T](#t-工具生命週期) |
| 寫文件、留言、issue | [#6](#6-推銷語言不進-repo)、[#9b](#9b-ssot-語言策略)–[#10](#10-雙語政策internal-docs-不需英文版)、[§E](#e-engagement-去識別化public-repo-前提) |
| 碰到 secret 或 secret scan 紅燈 | [安全紀律](#安全紀律secret-hygiene) |

規則編號（`#N`、`§P1`、`S1`…）被程式註解引用，不要重編。

## 開發規範

### 1. ConfigMap 禁止 heredoc 寫入

**規則**：不用 `cat <<EOF | kubectl apply -f -` 這類 heredoc 寫 ConfigMap。改用：

- `kubectl patch configmap`：小範圍修改
- `helm upgrade --set ...`：Helm chart 管理的 ConfigMap
- `scripts/tools/ops/patch_config.py --config-dir <conf.d>`：改本機 conf.d 的單一閾值

**為什麼**：heredoc 會展開 `$`、弄壞引號與換行，也沒辦法先 diff 或 dry-run。

**由誰擋**：靠 review。

### 2. Tenant-Agnostic：產品程式碼與規則禁止 Hardcode Tenant ID

**規則**：產品程式碼（Go、Python 工具、Helm chart）、PromQL、Rule Pack YAML 不得出現具體 tenant id（例如 `db-a`）。測試資料（promtool 測試輸入、`tests/`、`testdata/`）不在此列。

**為什麼**：tenant id 由設定傳入；寫死之後，新增租戶就得改程式。

**由誰擋**：`hardcode-tenant-check`。掃描範圍是 `check_hardcode_tenant.py` 的 `_DEFAULT_SCAN_ROOTS` 減去 `_is_excluded_path`。它只抓 PromQL label selector 的 `{tenant="<字面值>"}`；Go 預設值、CLI 範例字串、`=~` 與 `!=` 靠 review。

**例外**：該行或上方 3 行內寫 `<!-- hardcode-tenant: ignore -->`。

### 3. 三態：Custom / Default（省略）/ Disable

**規則**：可配置欄位都支援三態：

- **Custom**：填具體值
- **Default**：省略，取平台預設
- **Disable**：填字串 `"disable"`，明確關閉

**為什麼**：少了 Disable，就分不出「沒設」與「主動關閉」。

**例外**：平台沒有預設值的閾值 key（threshold registry 刻意不給值的，以及 `_defaults.yaml` 頂層 `optional_overrides:` 列的）只有兩態：填值，或省略＝不發射告警。

- 文件與生成器 header 不要無條件寫「省略＝用預設」。
- ⛔ 不要為了補齊三態，把這類 key 寫進出貨的根層 `defaults:`——那會替每個租戶啟用一個平台選的數字。`check_threshold_reachability.py` 會擋。

細節見 [config-driven.md](../design/config-driven.md) §2.1。

### 4. Doc-as-Code：CHANGELOG / README 同步更新

**規則**：影響 API、schema、CLI、設定格式或文件結構的變更，同一個 PR 更新：

- **changelog**：在 `changelog.d/` 新增一份片段檔（格式見 [`commit-convention.md`](commit-convention.md#changelog-fragments-changelogd)）。`CHANGELOG.md` 的 `[Unreleased]` 已凍結。
- **`README.md`／`README.en.md`**：影響使用者第一眼看到的資訊時。
- **架構圖**（`docs/architecture-and-design.md` 的 Mermaid／C4）：動到流程、資料流或元件邊界時。
- **`AGENTS.md`**：只在 agent 的工作方式改變時。產品變更不動它。

其他要連動的文件，查 [doc-map.md § Change Impact Matrix](doc-map.md)。

**由誰擋**：各 `*-check` drift hook 擋得到的部分。架構圖與「該不該寫片段」靠 review。

**文件連結有兩種語意**：pre-commit 的 `doc-links-check` 用檔案系統路徑，mkdocs 以 `docs/` 為站台根，所以 `../../CHANGELOG.md` 這種跳出 `docs/` 的連結 commit 會過、建站會失敗。push 時的 mkdocs strict 守衛會對被推的 commit 建站；想提早看，跑 `make lint-docs-mkdocs`。沒裝 mkdocs 時守衛只警告，由 CI 擋。緊急繞過：`MKDOCS_STRICT_BYPASS=1 git push`。

### 5. SAST：7 條安全 review 準則

**規則與由誰擋**：

| # | 規則 | 由誰擋 |
|---|---|---|
| 1 | 讀寫文字檔明確用 UTF-8，檔案不帶 BOM | `open-encoding-audit` hook（`open()` 與 `subprocess` 文字模式）；`tests/_encoding_gate.py`（執行期，抓 `Path.open`／`read_text`／`write_text`，只看得到測試走到的路徑）；BOM 由 `tests/shared/test_sast.py` |
| 2 | 不用 `shell=True` 搭配未驗證的輸入 | bandit、`test_sast.py` |
| 3 | 不 chmod `0o777` | bandit B103（全域可寫，或群組可執行，所以 `0o755` 也算）；輸出檔的模式由 `_lib_io` 的寫檔入口決定，`tests/shared/test_output_path_write_failure.py` 量 |
| 4 | 讀 YAML 一律經 `_lib_yaml_strict`（重複鍵即拒收），不直接呼叫 PyYAML | `tests/shared/test_yaml_strict_only.py`、bandit B506 |
| 5 | 不寫死 token、密碼 | bandit（部分）、`test_sast.py`、secret scan（見[安全紀律](#安全紀律secret-hygiene)） |
| 6 | 不對外部輸入用 `eval`、`exec`、`pickle.loads` | bandit、`test_sast.py` |
| 7 | CLI 錯誤訊息走 stderr，不走 stdout | `test_sast.py` |

**bandit**：在 CI 跑（`security-audit.yaml`），有 MEDIUM 以上的發現就紅，但目前不是必要檢查。本地重現：`bandit -c bandit.yaml -r . -ll -ii`；不掃的目錄只列在 `bandit.yaml`。

**Suppression**：寫 `# nosec B<ID>  # 理由`（兩個 `#`）。⛔ `B<ID>` 不能省：bandit 讀不到編號時，會把那一行的**所有**規則都關掉，而且輸出看不出差別。沒有機器檢查這件事。要看目前壓住了什麼，加 `--ignore-nosec` 重跑。

使用者面向的說明見 [governance-security.md](../governance-security.md)。

### 6. 推銷語言不進 repo

**規則**：README、文件、commit message 不用推銷性語言（「業界領先」「革命性」「唯一」）。

**為什麼**：文件要經得起技術 review，這些詞無法證明。

**由誰擋**：reviewer convention，沒有自動掃描。

### 7. 版號治理：各發布線的 tag

**規則**：

1. `make version-check`：檢查各版號線是否一致
2. `make bump-docs`：更新文件內的版號字串
3. 每條線各自打 tag。線的清單以 [`release.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/workflows/release.yaml) 的 `on.push.tags` 為準，另加平台 tag `v*`

⛔ **元件 tag 的版號＝該元件 `Chart.yaml` 的 `version`**，不是平台版號。exporter 與 portal 的 chart 跟平台同步升，所以剛好同版；tenant-api 的 chart 每個 PR 都升，走在平台前面，就用它自己的版號發（例如 chart 2.9.7 → `tenant-api/v2.9.7`）。不要把它壓回平台版，那是降級。

**為什麼**：元件獨立發版，小修一個元件不必升整個平台。

**由誰擋**：`release.yaml` 每個元件 job 開頭比對 chart `version` 與 tag，不同就失敗。完整步驟見 [github-release-playbook.md](github-release-playbook.md)。

### 8. Sentinel Alert 模式

**規則**：新增的 flag metric（例如 `_silent_mode`、`_state_maintenance`）用 sentinel alert 加 Alertmanager inhibit，不要在 PromQL 裡用 `unless`／`and` 去重。

**為什麼**：inhibit 只影響通知，TSDB 仍保留完整指標；在 PromQL 裡去重，歷史資料會消失，事後查不出來。

**由誰擋**：靠 review。範例見 [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)。

### 9. i18n 三層架構

**規則**：三層各用各的機制，不混用：

| 層 | 做法 | 由誰擋 |
|---|---|---|
| JSX 工具 | `window.__t(zh, en)` | `jsx-i18n-check` |
| Rule Pack annotation | `*_zh` 後綴欄位（`summary`＋`summary_zh`） | `bilingual-annotations-check` |
| Python CLI help | `detect_cli_lang()` 切換 argparse 字串 | [`tests/shared/test_bilingual_help_contract.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/shared/test_bilingual_help_contract.py)（實跑 `DA_LANG=zh/en --help`；例外要登記） |

**為什麼**：三層的載入時機與語系來源不同，共用會互相牽動。

### 9b. SSOT 語言策略

**規則**：**中文為主，英文為輔**。檔案成對命名：`foo.md`（中文）＋`foo.en.md`（英文）。不做中文轉英文的遷移。

**為什麼**：實際的客戶與 contributor 都以中文為母語。

**重新評估的條件**（符合任一條就 reopen [#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)，完整評估在裡面）：

1. 收到 3 個以上非中文母語 contributor 的 PR 或 issue
2. 客戶 RFP 明確要求英文 SSOT
3. Maintainer 決定轉為國際定位

`migrate_ssot_language.py` 為此保留，不執行也不刪除。

### 9c. 語言邊界：AI 回應與工具輸出

**規則**：

- 對人的輸出（回應、PR／issue 留言、commit 訊息、`docs/**`）用繁體中文。
- repo 內工具印給 operator 的字串，沿用該工具既有的語言（`scripts/tools/**` 目前多為英文）。
- 改既有字串時，⛔ 不要只翻被改到的那幾行；要換語言就整支工具一起換，另開一件事做。

**為什麼**：只翻一部分會讓同一支工具混用兩種語言。`--help` 的雙語切換（#9）不受本條影響。

**由誰擋**：靠 review。review bot 若要求把工具字串改成中文，以本條回覆；它的語言規則設在 CodeRabbit UI，repo 內改不到。

### 10. 雙語政策：internal docs 不需英文版

**規則**：`docs/internal/`、CHANGELOG、includes 這類檔案一律不寫英文版，不必詢問。對外文件（`docs/*.md`、`docs/scenarios/`、`docs/design/`、README）維持中英成對。

**為什麼**：internal docs 的讀者是開發者、更新又頻繁，雙語的維護成本不划算。

**由誰擋**：`bilingual-structure-check` 檢查對外文件是否成對，已豁免 `docs/internal/**`。

### 11. 檔案衛生：禁用 `sed -i` 在掛載路徑

**規則**：不對掛載路徑（`/workspaces/vibe-k8s-lab/**`、Windows 端的 repo 目錄）用 `sed -i`。改用：

| 情況 | 做法 |
|---|---|
| 單檔小改 | 讀取後編輯 |
| 整檔重寫 | 讀取後覆寫 |
| 批次跨檔 | Python＋`scripts/tools/_lib_atomic_write.py` |
| 非用 pipe 不可 | `git show HEAD:<f> \| sed '...' \| tr -d '\0' > <f>` |

**為什麼**：FUSE 掛載下，就地編輯會截斷結尾沒有換行的檔案，也可能寫進 NUL。

**由誰擋**：`preflight_bash.py`（Claude Code 執行指令前）、`sed-damage-guard`（commit 時）、`file-hygiene`（補結尾換行、移除 NUL）。合法重構讓檔案縮到一半以下時，只放行當次：`SED_DAMAGE_ALLOW_SHRINK=<path>[,<path>] git commit ...`。

**暫存檔**：檔名加 `_` 前綴，用完刪除；哪些會被 ignore 見 [§A](#a-產出物治理)。

**行尾**：`scripts/`、`components/`、`helm/` 裡寫文字檔的呼叫要傳字串字面值 `newline=`（`os.linesep` 不算），否則 Windows 上會寫出 CRLF。`open-encoding-audit` 會擋；參數透傳、沒有字面值可給時標 `# line-ending: ignore`。

**檔案模式（Windows host）**：

- **症狀**：沒改過的檔大量顯示為 `M`，`git diff` 只有 `100755`／`100644` 變化；pre-commit 可能叫你 `git add .pre-commit-config.yaml`。
- **原因**：NTFS 與 bind mount 看不到 exec bit。
- **做法**：在 repo 共用的 `.git/config` 設 `core.filemode = false`，所有 worktree 會繼承。⛔ 不要 `git add` 那些檔，也不要 `chmod -x`，否則無關的翻轉會進 PR。設在 user-global 的 `includeIf` 沒有用，repo 的設定會蓋過它。
- **確認**：`git show --format= --raw <sha>`，狀態為 `M` 的行兩側模式要相同（`--numstat` 看不到模式）。

### 12. Branch + PR 流程：禁止直推 main

**規則**：所有變更走 branch → PR → owner 同意後合併。分支命名 `feat/`、`fix/`、`chore/`、`docs/`。

**為什麼**：未經 review 直推 main，問題會在合入後才被發現。

**由誰擋**：三支 pre-push 守衛，由 `scripts/ops/prepush_dispatch.sh` 執行：

| 守衛 | 擋什麼 |
|---|---|
| `protect_main_push.sh` | 直推 main |
| `require_preflight_pass.sh` | 分支有開著的 PR，但這個 commit 沒跑過 `make pr-preflight` |
| `pre_push_mkdocs_strict.sh` | 被推的 commit 建站失敗（#4） |

**安裝守衛**：`bash scripts/ops/install_prepush_hook.sh`（可重複執行）。

- ⛔ `pre-commit install` 不會裝它們，加 `--hook-type pre-push` 也不行：經 pre-commit 執行的守衛收不到被推的 ref，會一律放行。
- 不要用 `.git/hooks/pre-push` 在不在來判斷，那可能是 git-lfs 的。看 `make pr-preflight` 的 `Local hooks` 列，沒接上會 FAIL 並印出安裝指令。

**執行入口**：

| 環境 | 指令 |
|---|---|
| 有 `make` | `make pr-preflight` |
| Windows host | `win_git_escape.bat pr-preflight [PR#]` 或 `win_git_escape.ps1 pr-preflight [PR#]`（兩者都固定帶 `--skip-hooks`） |
| 沒有 `make` | `python scripts/tools/dx/pr_preflight.py [--skip-hooks]`（Linux 用 `python3`） |

- 印出 `❌ BLOCKED` 就是沒過，結束碼非零；只有警告時是 0。
- 通過後寫 `.git/.preflight-ok.<SHA>`，push 守衛看的是這個檔。它綁 commit，再 commit 就要重跑；目錄由全部 worktree 共用。

**快速路徑**：剛 commit 完、hooks 已經全綠時，可用 `make pr-preflight-quick`（跳過 `pre-commit run --all-files`，寫出的 marker 相同；守衛有沒有接上照樣檢查）。commit 後又改過檔案，就跑完整版。commit 時的 hooks 只掃 staged 檔，其他檔的舊問題要 `--all-files` 才看得到，所以 PR 收尾前至少跑一次完整版，否則會在 CI 才紅。

查 CI 結果的指令見 [`github-release-playbook.md` §只用 REST 查 CI](github-release-playbook.md#只用-rest-查-ci)。

### 13. da-tools 子命令 exit-code / `--json` / `--ci` 約定

契約全文在 [`scripts/tools/_lib_exitcodes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/_lib_exitcodes.py) 的檔頭，這裡只寫新增或修改工具時要做的事。

**結束碼**：import 具名常數，不寫數字。

| 碼 | 常數 | 意思 |
|---|---|---|
| 0 | `EXIT_OK` | 跑完，沒有問題 |
| 1 | `EXIT_VIOLATION` | 跑完，有使用者要處理的發現（違規、drift、`--ci` 遇到發現） |
| 2 | `EXIT_CALLER_ERROR` | 沒能做完：參數錯、檔案不存在、連不上、輸入格式壞、缺前置工具、crash |

**入口**：`__main__` 只寫 `_lib_exitcodes.run(main)`，範圍是 `scripts/{tools,ops,dx,session-guards}/**` 的每一支。`run()` 不帶參數呼叫，所以 `main` 的參數都要有預設值。

**`--json`**：

- 機器可讀的子命令提供 `--json`，並在 cli-reference 寫出 `da-tools <cmd> --json | jq` 的用法。
- 有答案（含 skip、空輸入、dry-run）就 `return Report(doc, status)`，由 `run()` 寫出；⛔ 工具不要自己印。
- 沒有答案就用 `die_caller_error(msg)` 或 raise `CallerError`：原因寫 stderr，stdout 留空。
- 只答得出一部分時，用 `partial_answer(...)` 點名沒回答的部分。
- 進度、摘要、警告一律走 stderr。矛盾的旗標組合回 2，不要默默忽略其中一個。
- 消費端先看結束碼，再 parse 文件；不要用「stdout 有沒有東西」判斷成敗。

**`--ci`**：Python 工具用它決定「有發現時要不要失敗」。Go binary 不加 `--ci`，用自己原生的旗標。

**parser**：用 `_lib_exitcodes.ToolArgumentParser(...)`，不直接用或繼承 `argparse.ArgumentParser`。它不接受縮寫的長旗標，所以檢查 `sys.argv` 的程式不會被縮寫繞過。

**認可例外**：0／1／2 以外的結束碼，只能是 `_lib_exitcodes.EXTENDED_EXIT_CODES` 登記的；新增一列要 owner 同意，並附遷移說明與 breaking 片段。另外 `init_project.py` 的 `--ci` 同名異義：它選擇要產生哪種 CI 設定（`github`／`gitlab`／`both`），不是有發現就失敗。

**session-guards**：Claude Code hook 的 exit 2 代表「擋下這次動作」，所以它們在 import 之後呼叫 `use_hook_protocol()`，讓 crash 與呼叫端錯誤結束於 1；刻意阻擋時才回 2。

**由誰擋**：

| 契約 | 測試（都在 `tests/shared/`） |
|---|---|
| 結束碼、`--help`＝0、錯旗標＝2 | `test_tool_exit_codes.py` |
| 入口只走 `run()`、沒有未登記的結束碼 | `test_single_exit_path.py` |
| `--json` 的 stdout | `test_json_stdout_contract.py` |
| stdout 寫入失敗時不回 0 | `test_stdout_delivery_matrix.py` |
| `--ci` 真的會改變結束碼 | `test_ci_flag_contract.py` |
| 會影響裁決的旗標 | `test_verdict_flag_contract.py` |
| parser 不收縮寫 | `test_tool_parsers_refuse_abbrev.py` |

新增 `--json` 子命令、`--dry-run`／`--skip-*` 這類次要模式，或會影響裁決的旗標時，要在對應的測試補一筆 recipe。違規多半藏在次要模式。

**已知限制**（不再追；檔頭 Known limits 有說明）：

- argparse 自己的 `--help`／用法輸出會吞掉寫入錯誤。
- 工具自己吞掉的寫入錯誤，以及子行程直接寫它繼承的 stdout，`run()` 看不到。
- 無緩衝 stdout 的部分寫入（CPython [gh-85393](https://github.com/python/cpython/issues/85393)）：只剩工具自己的 print 與帶 BOM 編碼的 stdout 會遇到；stdout 又是 non-blocking 時，文件可能截斷仍回 0。
- 寫入失敗時，stderr 那一行可能歸錯原因；結束碼不受影響。
- Go 透傳命令（`da-tools guard` 等）回傳子行程自己的結束碼。

### 14. 合法值不得同時當作無法辨識時的 fallback

**規則**：決定「某道檢查跑不跑」的列舉型設定，先對照合法值；認不得就報錯（啟動期設定＝拒絕啟動），不得落到任何一個合法值上。只印一行警告、照舊用某個合法值，不算遵守。

**為什麼**：否則打錯的字與刻意選的值走同一段程式、印同一行日誌，少跑的那道檢查不會留下任何訊號。代價是打錯字的部署開不起來，這是要的結果。

**適用範圍**：兩個條件都要成立。

- **列舉型**：有明確、有限的合法值可對照。檔案路徑、端點位址不是。
- **決定檢查跑不跑**：選錯會讓驗證、授權、稽核或審核（含**人工**審核）整段不執行。`--log-level` 打錯退成 `info`、重試次數寫錯不是。

**套用時**：

- **空值**：預設值是較保守的那一側，才能把空字串當成沒設；預設是較開放的那一側就拒絕（模板沒渲染到值，最常留下空字串）。例：`TA_WRITE_MODE=""` 拒絕啟動，`TA_DEV_BYPASS_AUTH=""` 等於沒設（`false`）。
- **前後空白可以 trim，大小寫不折疊**：折疊大小寫是在猜意圖。布林值直接用 `strconv.ParseBool`，沿用它接受的 `TRUE`／`True`。
- **`default` 分支不當任何合法值的家**：合法值各有分支，`default` 當程式錯誤中止，新增合法值忘了接線時才會大聲失敗。

```go
// ❌ 打錯的 "pr-guthub" 與刻意選的 "direct" 無法區分：審核被關掉，沒有訊號
switch mode { case "pr-github", "pr-gitlab": openPR(); default: commitDirectly() }
// ✅ 先驗證再分派（tenant-api 的 parseWriteMode，components/tenant-api/cmd/server/wire.go）
wm, err := parseWriteMode(raw) // "pr-guthub"、"PR"、"" 都回 error，由呼叫端 log.Fatalf
```

**由誰擋**：主要靠 review。`env-bool-parser-guard` 只抓一種形狀：這次變更新增的 Go 程式碼裡，自製的「環境變數字串轉布林」。跨行寫法、Python，以及上例的 `switch` 都抓不到。

## §E Engagement 去識別化（public repo 前提）

**規則**：`{案量, 產品組合, 被退役的來源平台, air-gap 姿態, 時程}` **任兩項不得同時出現在同一公開處**。踩線的不是詞彙，是「斷言存在一個進行中的特定案子」。私有素材放在 repo 目錄之外，不進版控。

**為什麼**：repo 與 issues 都是公開的，發布後會被索引、fork、存檔，收不回來；兩項湊在一起，在小市場可能就足以指認對象。

**由誰擋**：主控制是發布前的人工檢查。`engagement-disclosure-check` 只擋很窄的一部分；行級例外 `<!-- deid-ok: 理由 -->`。完整政策見 [engagement-deid-policy.md](engagement-deid-policy.md)。

## 互動工具變更 SOP

專案有 **37 個 JSX 互動工具**（數字由 `make sync-counts` 依 registry 寫回）。各檔用途：

| 檔案 | 用途 |
|------|------|
| `docs/assets/tool-registry.yaml` | 唯一的工具清單（key、title、分類、`file:` 原始碼路徑） |
| `docs/assets/platform-data.json` | Rule Pack 數據，由 `make platform-data` 產生 |
| `docs/assets/flows.json` | Guided Flow 編排（工具之間的引導順序） |
| `docs/assets/jsx-loader.html` | 工具載入器（`?component=<key>`／`?flow=`） |
| `docs/interactive/index.html` | 互動工具 Hub 頁 |

**新增 / 修改互動工具：**

1. 更新 `tool-registry.yaml`（新工具加一條，`file:` 指向 `tools/portal/src/` 下的 JSX）
2. `make portal-build`（由 registry 產生 bundle 與 Hub 的工具清單）
3. `make lint-docs`

**新增 / 修改 Rule Pack：**

1. 改 `rule-packs/` 的 pack（告警附 `*_zh` annotation）與 `threshold-registry.yaml`。新增 pack 時，在 `rule-packs/pack-catalog.yaml` 加一筆（欄位說明在該檔檔頭）
2. `make rulepack-regen`：重生所有衍生檔，生成物不要手改
3. `pre-commit run --all-files`：還要手改的地方由各自的 hook 點名

**新增 / 修改 Guided Flow：**

1. 編輯 `flows.json`（每步寫 `tool: <registry key>`）
2. `make lint-docs`

## §S Portal 程式碼規則

適用所有 JSX 互動工具。

### S1. 顏色一律用 `--da-color-*` token，不用寫死的 Tailwind 色票 class

**規則**：不新增 Tailwind 色票 class（任何色系加色階，含 `gray-*`，以及 `white`／`black`）。改用：

- 中性色：`--da-color-fg`、`--da-color-muted`、`--da-color-surface`、`--da-color-surface-border`、`--da-color-tile-muted`
- 狀態色：`--da-color-{success,warning,error,info}`；文字疊在 `-soft` 底上時用對應的 `-text`

寫死的 hex、style 物件裡的 px、飽和的 `--da-color-error`／`-warning` 當文字色，也走同一套機制。

**為什麼**：寫死的 class 不會隨深色主題翻色，token 才會。

**由誰擋**：ESLint `da/*` 規則（`portal-eslint`、`eslint-suppressions-diff`）。既有違規逐檔記在 `eslint-suppressions.json`，只准減少。用字串拼出來的 class 掃不到。

**例外**：上一行寫 `// eslint-disable-next-line da/<規則> -- <理由>`（JSX 裡用 `{/* … */}` 包起來），理由必填；接著跑 `make eslint-suppressions`，把改動的 baseline 一起 commit。遷掉違規、刪檔或改名之後也要跑一次。

挑 token 的準則見 [lint-policy](lint-policy.md) 的〈Design-token migration 準則〉，設計理由與限制見 [ADR-500](../adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)。

### S2. Playwright spec 含 `assertNoAbsoluteRootHrefs` 守門

**規則**：新的 portal spec 呼叫 `assertNoAbsoluteRootHrefs(page)`（在 `tests/e2e/fixtures/portal-tool-smoke.ts`）。

**為什麼**：工具經 `jsx-loader.html?component=<key>` 載入，`href="/xxx"` 這種絕對根路徑全部 404。

**由誰擋**：靠 review 確認有呼叫。

### S3. Scrollable container 必附 `tabIndex={0}` + accessible name

**規則**：會捲動、**裡面沒有可聚焦元素**的容器（`overflow-auto`、`overflowY: 'auto'` 加上高度限制），要有：

1. `tabIndex={0}`，讓鍵盤使用者能進去捲動
2. `aria-label={t('中文', 'English')}` 或 `aria-labelledby`
3. 內容是獨立區塊時，建議加 `role="region"`

裡面已有按鈕、連結或輸入欄時不要加 `tabIndex={0}`，否則 Tab 會多停一次。

```jsx
// ❌ 捲動容器沒有 tabIndex
<div className="... overflow-auto" role="region" aria-label="Heatmap">...</div>

// ✅
<div className="... overflow-auto" role="region" tabIndex={0}
     aria-label={t('閾值熱力圖', 'Threshold heatmap grid')}>...</div>
```

**由誰擋**：axe-core 的 `scrollable-region-focusable`，只在有跑 axe 的 Playwright spec 裡。

### S4. Form control 必附 accessible name

**規則**：`<input>`、`<select>`、`<textarea>`（`type="hidden"` 除外）至少有一項：

1. `<label htmlFor="foo">` 加 `id="foo"`
2. `aria-label={t('zh', 'en')}`
3. `aria-labelledby="<既有的 id>"`

**為什麼**：placeholder 不算名稱，沒有 `htmlFor` 的視覺標籤也不算，螢幕閱讀器只會讀出「edit text」。

**由誰擋**：`axe-lite-static` 與 axe-core 的 `label`／`select-name`；`aria-references-check` 檢查 id 存在。

### S5. 同一個文字色 token 不能同時給深底與淺底用

**規則**：一個文字色 token 的使用處若同時有深色與淺色背景（亮度差 > 40%），就拆成兩個。

**為什麼**：WCAG 2.1 AA 要求 4.5:1；同一個色值在深底對比夠，在淺底必然不夠。

```css
/* ✅ 按背景拆開 */
--da-color-hero-muted: #94a3b8;  /* 只給 hero 深底：#0f172a 上 7.2:1 */
--da-color-tile-muted: #6b7280;  /* 只給淺底：白底上 4.83:1 */
```

- 命名用 `--da-color-<surface>-<intent>`，讓名稱說出它給哪種背景用；在 `design-tokens.css` 註明允許的背景與對比值。
- 背景本身會隨主題翻色時，拆 token 還不夠：在 `[data-theme="dark"]` 另外給值。

**由誰擋**：axe-core 的 `color-contrast`（淺色與深色都要 0 違規）；其餘靠 review。

### S6. JSX 工具一律 ESM import，禁止 module-scope `window.__X` 無 fallback 讀取

**規則**：`tools/portal/src/` 的 `.jsx`／`.js` 不在模組頂層寫 `const X = window.__X;`、`const { a } = window.__X;` 或 `const { useState } = React;`，一律 `import`。

**為什麼**：esbuild 切出的 chunk 執行順序不固定，讀取的一方可能比設定的一方先跑，拿到 `undefined` 就整頁壞掉。`build.mjs` 也不要用 `define` 把名稱改寫成全域讀取，原因相同。

```jsx
// ❌
const RULE_PACK_DATA = window.__RULE_PACK_DATA;
// ✅
import { RULE_PACK_DATA } from './_common/data/rule-packs.js';
// ✅ 有 fallback 就可以
const t = window.__t || ((zh, en) => en);
```

**由誰擋**：`window-x-no-fallback-check`。

## §T 工具生命週期

`docs/assets/tool-registry.yaml` 裡有項目的 portal 工具就是現役工具，沒有「封存」這種中間狀態。要不要退役由維護者判斷，並留在 PR 與 changelog 片段。

**先擴充，再新增**：新功能先放進現有工具或命令（加分頁、加參數）；放不進去才新增，並在 PR 說明原因。新的 da-tools 命令預設屬進階：要列進 `da-tools --help` 第一頁（`entrypoint.py` 的 `CORE_COMMANDS`），得換掉一個，數量由 `check_cli_coverage.py` 限制。

退役一支工具，同一個 PR 做完：

1. 刪掉 registry 項目與它的 `.jsx`。只刪一邊會被 `tool-registry-jsx-parity-check` 擋下。
2. 在 `tools/portal/src/pages/loader.js` 的 `TOOL_ALIASES` 登記舊 key：有替代工具就指向它，沒有就寫 `null`，頁面會說明已退役。`tests/lint/test_jsx_loader_tool_aliases.py` 檢查目標是現役 key、舊 key 不再是現役 key；**漏登記不會被擋**，要自己記得。
3. 改掉文件裡的舊連結，並加一個 `section: Removed` 的 changelog 片段。

## §P 流程紀律

### P1. 修復舊編號追蹤項目時 commit 必含 `Resolves <ID>`

**規則**：修好**舊編號**的追蹤項目（三位數 `TRK-NNN`，或 `windows-mcp-playbook.md` 的 `Trap #N`）時，commit 加 trailer：`Resolves: TRK-205`、`Fixes: Trap #12` 或 `Closes: TRK-103`。

- ⛔ 冒號不能省，否則 git 會把整段 trailer 當成散文丟掉（[`commit-convention.md` §Trailer block traps](commit-convention.md#trailer-block-traps)）。
- 新式 `TRK-<issue 號>` 有 `Refs: #<issue 號>` 就夠，不必再寫 `Resolves:`。
- 純文件、純 refactor、跨多項目的清理，可以改在 body 用文字列出 ID。
- `TD-`／`HA-`／`REG-` 這類更舊的前綴，先查 [`planning-id-mapping.md`](planning-id-mapping.md) 換成 TRK。

**為什麼**：舊編號不是 issue 號，沒有 trailer 就連不回追蹤項目，下次會被當成新問題再查一遍。

**由誰擋**：`check_planning_status_sync.py` 在 CI 只警告、不擋合併。編號與 frontmatter 規格見 [ADR-501](../adr/501-one-source-for-planning-items.md)。

**在 main 上查歷史**：用 `git log --grep`，不要用 `%(trailers:key=...)`。squash merge 會在 trailer 前插入空行，git 就讀不到它們了。

### P2. PR Scope Drift

由 `make pr-preflight` 執行 `check_pr_scope_drift.py`，擋兩件事：[`tool-map.md`](tool-map.md) 與 `scripts/tools/**/*.py` 不一致、工作目錄還有沒 commit 的修改。規則以該程式為準。

它**不查計數**；計數由 `make version-check` 與 CI 的 `Version Consistency` 檢查。

### P3. 高成本 / 高 blast-radius workflow_dispatch 需明確 user 授權

**規則**：執行成本高、影響對外可見、啟動後難以便宜中斷的 workflow，**agent 每次觸發前都要取得 user 明確同意**。目前是 `.github/workflows/*-record.yaml`（含 5000 租戶的 `bench-e2e-record.yaml`）。

- 「PR 已合併」「CI 已綠」都不是同意；同意一次不代表同意下一次。
- 不適用：便宜的 workflow（重跑 lint、單元測試），以及 user 已明說的排程。

**由誰擋**：沒有 hook，靠自覺。

### P4. 數據 claim 須附量測；新機制須附驗證法

**規則**：

- PR 裡的數字（行數、token、coverage、節省）附上**可重跑的量測指令**。
- 新機制的 PR 說明**怎麼證明它有效**（測試、CI job、實跑結果）。
- 量測放 PR 的 Evidence 區塊或 issue 留言，不放 changelog 片段（一條上限 1,000 字元）。

**為什麼**：沒量過的數字常常連方向都是錯的；行數這類替代指標也會誤導。

**由誰擋**：靠 review。

### P5. Artifact payload 的必需鍵集合變更必須同時 bump schema 字串

**規則**：程式產出的 JSON artifact，必需鍵集合一變，就同時改它的 `schema` 字串。

**為什麼**：不改的話，舊 artifact 會通過 schema 檢查，卻在讀取時失敗。

**由誰擋**：只有 `bench-paired.json` 有測試：`tests/dx/test_pair_bench_ratio.py`，釘住兩個 producer（`pair_bench_ratio.py` 與 `bench-record.yaml` 的 fallback）的鍵集合，並比對兩者的 schema 字串。它擋得住「不小心」，擋不住看到紅燈就只改常數。

- ⛔ 其他 artifact 不受它保護，要各自補一份測試，不能引用本條當作已涵蓋。
- 同一份 payload 有兩個 writer 時，先問能不能收斂成一個；不能才交叉比對。

## §A 產出物治理

**規則**：計畫、拆解表、草稿這類中繼文件不進版控；有長期價值的結論寫進正式文件。

| 類型 | 放哪 |
|---|---|
| 長期有效的內容 | `docs/`、`CHANGELOG.md` |
| 待辦、進度、決策討論 | GitHub issue（編號規則見 [ADR-501](../adr/501-one-source-for-planning-items.md)） |
| 完成的變更 | `changelog.d/` 片段 |
| 要給 reviewer 看的草案 | PR 描述或留言 |
| 跨 session 的本機計畫 | `docs/internal/v*-planning.md` 這類檔名；`.gitignore` 的 Planning 區塊已排除，新的檔名在那裡加 |
| session 內的暫存檔 | 檔名加 `_` 前綴；用完刪除 |

- 本機檔案沒有備份、會遺失，重要結論當下就寫進上面前四種之一。
- `_` 前綴的檔不是都被 ignore：`_*.txt`（`_msg.txt` 結尾的除外）與 `_*.md` 仍會被 `git add -A` 加進去。

**為什麼**：進了版控的計畫很快過時，讀者與搜尋會把它當現況；內部討論也不該出現在公開 repo。把內容送給外部模型前，先看 [engagement-deid-policy §出站方向](engagement-deid-policy.md#出站方向送給外部模型之前)。

## 安全紀律（Secret Hygiene）

1. ⛔ **不得用 `git commit --no-verify` 繞過 secret scan。** 誤判（測試資料、已知的假字串）用 `.trufflehogignore`（路徑 regex）或行尾 `# trufflehog:ignore` 放行。
2. **secret 推上 public repo，立即照 [`secret-leak-remediation-sop.md`](secret-leak-remediation-sop.md) 處理**：當作已外洩，先到 provider console 撤銷或輪替，清 git 歷史是其次。任何 contributor 都可以直接輪替，不必等核准。
3. **`--no-verify` 繞過掃描屬流程違規**，記入 incident post-mortem（SOP Step 5，不究責但留紀錄）；重複發生就檢討換成更難繞過的機制。

掃描分四層：

| 層 | 是什麼 |
|---|---|
| L0 | GitHub push protection（repo 設定） |
| L1 | pre-commit `secrets-scan-staged`（本地，可被 `--no-verify` 繞過） |
| L2 | CI `secret-scan.yml`（一定會跑） |
| L3 | 發版時驗 image digest（`scripts/ops/verify_release_digest.sh`） |

⛔ **L2 紅燈不會擋下合併**：它是 advisory，不是必要檢查（見 [`required-checks.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/required-checks.yaml)）。看到紅燈就照第 2 點處理，不要等機制替你擋。

容器與 Kubernetes 設定的 SAST（Dockerfile、Helm、values、raw manifest 四層）見 [`iac-lint-baseline.md`](iac-lint-baseline.md)。
