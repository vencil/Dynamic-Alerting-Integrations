---
title: "開發規範 (Development Rules)"
tags: [documentation, governance]
audience: [all]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---
# 開發規範 (Development Rules)

> 本專案的開發規範 + 互動工具變更 SOP。
> 違反任何一條都會觸發 pre-commit hook / SAST 攔截，或在 review 階段被退回。pre-commit 共 144 auto-run + 5 manual-stage hooks，清單見 `.pre-commit-config.yaml`；這組數字由 `make sync-counts` 同步，改寫句型會讓 `Version Consistency` 轉紅。pre-push 守衛不在其中，見 §12。
>
> **相關文件：** [governance-security.md](../governance-security.md)（SAST 規則細節、Schema 驗證）· [doc-map.md](doc-map.md)（Change Impact Matrix）· [testing-playbook.md](testing-playbook.md)（SAST 合規）

## 為什麼要有這份文件

本文件是開發規範的 Single Source of Truth。每次 session 都載入的檔案（`AGENTS.md`）只放不可協商項與路由，細節一律在這裡；那邊引用不可協商項用穩定 ID（`NN-lang` 等），不用編號。

## 開發規範

### 1. ConfigMap 禁止 heredoc 寫入

**規則**：禁止用 `cat <<EOF | kubectl apply -f -` 或類似 heredoc 模式寫 ConfigMap。

**為什麼**：heredoc 會在 escape 層級踩坑（`$` 變數展開、雙引號、換行處理），且無法進行 diff / dry-run。

**應該用**：
- `kubectl patch configmap` — 小範圍修改
- `helm upgrade --set ...` — Helm chart 管理的 ConfigMap
- `scripts/tools/ops/patch_config.py --config-dir <conf.d>` — 改本機 conf.d 的單一閾值

### 2. Tenant-Agnostic：產品程式碼與規則禁止 Hardcode Tenant ID

**規則**：產品程式碼（Go、Python 工具、Helm chart）、PromQL 表達式、Rule Pack YAML 一律不得出現具體 tenant id（例如 `db-a`、`db-b`）。測試資料（promtool 測試輸入、`tests/`、`testdata/` 等）不在此列。

**為什麼**：平台設計是多租戶 config-driven，tenant id 應由 config 傳入而不是 hardcode。硬編會讓新增租戶時必須改 code，違反平台定位。

**檢查方式**：✅ **code-driven（v2.8.0, S#83 PR #173）** — `scripts/tools/lint/check_hardcode_tenant.py` 偵測 PromQL label selector `{tenant="<literal>"}` / `{tenant_id="<literal>"}` 樣式於 production 路徑：掃描根目錄是腳本的 `_DEFAULT_SCAN_ROOTS`（`components/`、`scripts/`、`rule-packs/`、`helm/`），再由 `_is_excluded_path` 排除 `tests/`、`testdata/`、`fixtures/`、`examples/` 目錄與 `test_*`、`*_test.*` 檔。hook 設了 `pass_filenames: false`，`files:` 只決定何時跑；它與掃描根目錄由 `tests/lint/test_check_hardcode_tenant.py::TestScopeParity` 對齊。Per-line escape：`<!-- hardcode-tenant: ignore -->`（3-line lookback）。**範圍限縮**：只抓 PromQL label selector 的 `=` exact-match；regex `=~` / 否定 `!=` 不在 scope；docstring 例子 / Python f-string template / 註解列自動忽略。其他 hardcoded tenant id 形式（如 Go 變數預設值、CLI 範例字串）暫由 reviewer 把關。

### 3. 三態：Custom / Default（省略）/ Disable

**規則**：任何可配置欄位都必須支援三態：
- **Custom Value** — 填寫具體值
- **Default** — 省略欄位（取平台預設）
- **Disable** — 填寫字串 `"disable"` 明確關閉

**為什麼**：沒有 Disable 狀態時，使用者無法區分「沒設」和「主動關閉」，導致維護歧義。

⚠️ **適用條件（#1321）**：三態的前提是「平台真的持有一個預設值」。閾值層**沒有平台值的 key**（threshold registry 裡平台刻意不主張值的 key，讀取端內建、值為 off；以及列在 `_defaults.yaml` 頂層 `optional_overrides:` 的自訂 key）沒有預設可繼承——**省略＝沒有值＝不發射**，那一格只有「填值 / 不填（靜默）」兩態。⛔ 寫文件或生成器 header 時不得把「省略＝用預設」寫成無條件宣稱；⛔ 也不得為了「補齊三態」把這類 key 寫進出貨的根層 `defaults:`——那是對每個租戶武裝一個平台選的數字（`check_threshold_reachability.py` 擋出貨的產生器、Helm values 與範例樹，#3924）。

**關聯**：詳見 `docs/design/config-driven.md` §2.1 三態邏輯。

### 4. Doc-as-Code：CHANGELOG / README 同步更新

**規則**：任何影響 API、schema、CLI、配置格式、文件結構的變更，必須同步更新：
- changelog — 在 `changelog.d/` 新增一份片段檔（`CHANGELOG.md` 的 `[Unreleased]` 已凍結，[#2102](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2102)；格式見 [`commit-convention.md`](commit-convention.md#changelog-fragments-changelogd)）
- `AGENTS.md` — **只**在 agent 的工作方式改變時（路由、不可協商項、常用指令）。產品變更不必動它：AI 檔與產品檔單向依賴，版號與計數都不寫在 AI 檔（[#5041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5041)）
- `README.md` / `README.en.md` — 若影響使用者第一眼看到的資訊
- `docs/architecture-and-design.md` 的 **Mermaid / C4 架構圖** — 若變更動到 sequence / data-flow / component boundary（視為 schema 等級需同步項；對應 adversarial self-review 第 6 lens，TRK-303）

**檢查方式**：見 [doc-map.md § Change Impact Matrix](doc-map.md)，列出每種變更類型要連動哪些文件。

**mkdocs strict semantic gate（自動）**：mkdocs strict build 用 site-root path 語意（`docs/` 是 root），與 pre-commit `check_doc_links.py` 的 filesystem 語意有 gap — 例如 `../../CHANGELOG.md` 在 filesystem 對但 mkdocs 視為跳出 site 而 fail。**v2.8.0 自動化**（`scripts/ops/pre_push_mkdocs_strict.sh`，issue #412；⛔ 自 [#1689](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1689) 起它**不再是 pre-commit hook**、已無 `mkdocs-strict-pre-push` 這個 id，改由 `scripts/ops/prepush_dispatch.sh` 執行）：⛔ 自 [#1690](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1690) 起它**讀被推的 refspec**，對**每個被推的 branch 的 tip** 開臨時 worktree 建站，不再建工作樹（後者讓「站在 A 推 B」時建錯樹）。⚠️ 不判斷「有沒有改到文件」：建站讀的不只 `docs/`，路徑清單會漂移。純刪除分支、tag、notes 不觸發。Tier 1：native mkdocs 安裝即自動 block on fail；Tier 2：mkdocs 未安裝則 WARN + CI backstop。Bypass：`MKDOCS_STRICT_BYPASS=1 git push`（emergency only）。本地驗證仍可手動 `bash scripts/tools/lint/mkdocs_strict_check.sh`。

### 5. SAST：7 條安全 review 準則

**規則**：以下 7 條安全準則是歷史踩坑累積，全都至少炸過一次：

1. encoding 檢查（強制 UTF-8 without BOM）
2. shell 安全（禁用 `shell=True` + unvalidated input）
3. chmod 檢查（禁止 0o777）
4. 讀 YAML 一律經 `_lib_yaml_strict`（safe loader，重複鍵即拒收；禁止直接呼叫 PyYAML 的讀取入口，`tests/shared/test_yaml_strict_only.py` 守）
5. credentials 掃描（禁止 hardcode token / password）
6. dangerous functions（禁用 `eval`、`exec`、`pickle.loads` 對外部輸入）
7. stderr routing（CLI 錯誤訊息必須走 stderr 而非 stdout）

**為什麼**：這 7 條是歷史踩坑的累積，全都至少炸過一次。

**檢查方式**：✅ **code-driven (hard-fail since #1643; baseline v2.9.0 #455)**

- **Gate**: `bandit -ll -ii` (MEDIUM severity × MEDIUM confidence) over the whole tree (`-r .`) via `.github/workflows/security-audit.yaml`; config and the one exclusion list in `bandit.yaml`.
- **Soak**: ended. `continue-on-error: false` since #1643 — the 2-week soak opened 2026-05-20 and was still open 15 weeks later. Flipped on a surface reporting 0 MEDIUM+ at this floor; ⚠️ **that 0 is held up by the `# nosec` suppressions below** — re-run with `--ignore-nosec` to see what they hide. ⚠️ **Not a required check** (`advisory:` in `.github/required-checks.yaml`). The workflow has no `paths:` since #3756, so it reports on every PR and nothing structural stands between it and being required; that is the owner's call. ⛔ Do not gate the job on paths instead: a skipped job reports `skipped`, which satisfies a required check without bandit having run.
- **Suppression**: inline `# nosec B<ID>  # rationale` (dual-hash; em-dash / single-hash gets parsed as test IDs and emits warnings). ⛔ **The `B<ID>` is load-bearing, not decoration**: with no parseable id (`# nosec`, or `# nosec <prose>`) bandit blanket-suppresses **every** rule on that line, B506 included — measured, with `# nosec B310` on a B506 line as the must-fire control. The warning text is identical either way, so rc / finding count / log all look the same. Nothing mechanically checks this.
- **Coverage vs the 7 items**: bandit natively gates items 2/**3 (partly)**/4/5/6 (shell B602/B603/B605, **chmod B103: world-writable (HIGH) or group-executable (MEDIUM, so `0o755` too) modes**, yaml_load B506, hardcoded password B105/B106 partial, eval/exec/pickle B102/B301/B307); items 1/7 (encoding, stderr routing) have no native bandit rule: item 1's `open()`-encoding half is the pre-commit `open-encoding-audit` hook (builtin `open()` only — `Path.open` / `read_text` / `write_text` have no static guard, [#1992](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1992); the runtime gate `tests/_encoding_gate.py` catches them on the paths the tests reach, [#2005](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2005)); the same hook also holds `subprocess` text mode without `encoding=` to the shrink-only ledger `docs/internal/subprocess-encoding-baseline.json` ([#1374](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1374); which encoding to state is in the tool's docstring), its BOM half is `tests/shared/test_sast.py::TestOpenEncoding`; item 7 is `test_sast.py::TestStderrRouting`. ⚠️ Item 3's other half (the mode an output file gets) has no bandit rule — B103 judges a literal `chmod` mode, not the mode a write leaves. Since #3107 ④ it is not a static check: the mode is decided by the two output entries in `_lib_io` (operator output `write_operator_output`, 0600 on an own regular file; artifact `write_repo_artifact`, as the checkout has it), and `tests/shared/test_output_path_write_failure.py` measures with a runtime audit hook that every output flag's writes come from its class's entry. The old open+chmod heuristic in `test_sast.py` is gone; bare writes to fixed repo paths with no flag are outside that population ([#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)). ⛔ **Item 4 is bandit-only since #1643** — the second AST implementation was removed (one exclusive false-red; its **only** increment over B506 was being un-silenceable — a `# nosec` line mutes B506 but never muted the AST copy); items 2/5/6 still carry both, unmeasured. What neither covers is written at rule 4 in `tests/shared/test_sast.py`; the compensating behavioural test itself lives in `tests/ops/test_validate_config.py`.
- **Local run**: `bandit -c bandit.yaml -r . -ll -ii` (the whole tree; `bandit.yaml`'s `exclude_dirs` is what is left out, #3981). ⛔ Not named `.bandit`: bandit searches every target for INI files of that name and exits 2 on finding two, so a nested checkout under the tree stopped the run.

**細節**：見 [governance-security.md](../governance-security.md)。

### 6. 推銷語言不進 repo

**規則**：README、文件、commit message 禁止使用推銷性語言（「業界領先」、「革命性」、「唯一」等）。保持客觀工程語言。

**為什麼**：這是 OSS 專案，文件必須經得起技術 review。推銷語言會被 reviewer 視為不專業，且無法證明。

**檢查方式**：⚠️ **reviewer convention（v2.8.0, PR #169）** — 此規則目前**未由 pre-commit hook 自動掃描**，靠 reviewer 在 PR review 時審視 README / 文件 / commit message 是否含推銷語言。Real lint candidate（簡單 keyword scan，~50 LOC）已排入 backlog；ship 後本句改為實際 hook 引用。

### 7. 版號治理：各發布線的 tag

**規則**：版號管理流程：
1. `make version-check` — 檢查各版號線是否一致
2. `make bump-docs` — 自動更新文件內的版號字串
3. 推 tag — 每條線各自打。⛔ 線的清單以 [`release.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/workflows/release.yaml) 的 `on.push.tags` 為準（另加平台 tag `v*`），這裡不列舉；recipe-preview image 隨 `tools/v*` 建置，沒有自己的線（#1040）。

**為什麼**：各 component 獨立發版，避免「小修一個元件要 bump 整個 platform」。

**⛔ tag 版號鐵則（v2.9.0 燒過）**：component tag 的版號 = **該 component `Chart.yaml` 的 `version`**（不是 `appVersion`、不是平台線版號）。`release.yaml` 每個 component job 起手有 `Verify Chart.yaml version matches tag` 硬 gate，chart `version` ≠ tag 直接 fail。**exporter / portal** chart 與 release 線同步升（feature PR 不 bump），故 tag = 平台同版；**tenant-api** chart 是 per-change（每 PR bump，見規則內「版號不變不推」），版號走在平台線前，故**以自己的 chart 版號發版**（如 chart 2.9.7 → `tenant-api/v2.9.7`），**不跟平台版**。硬壓 chart 回平台版 = 降級，禁止。exporter／portal／tenant-api 的 chart `appVersion` 都等於 `version`（tenant-api 自 [#3228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3228) 起，由 `bump_docs.py --tenant-api` 一起改）。

**細節**：見 [github-release-playbook.md](github-release-playbook.md)（§Step 3 + §Release-gate 陷阱 R2）。

### 8. Sentinel Alert 模式

**規則**：新增的 flag metric（例如 `_silent_mode`、`_state_maintenance`）必須走 sentinel alert + Alertmanager inhibit 模式，不要在 PromQL 裡用 `unless` / `and` 做條件 dedup。

**為什麼**：Sentinel 模式讓 TSDB 永遠保留完整指標（便於 audit + replay），inhibit 只影響通知層。如果用 PromQL 做 dedup，歷史數據會「消失」，debug 困難。

**範例**：見 ADR-003 (`docs/adr/003-sentinel-alert-pattern.md`)。

### 9. i18n 三層架構

**規則**：i18n 必須三層各自獨立處理，不能混：
- **JSX 工具**（`tools/portal/src/interactive/tools/*.jsx`）— 用 `window.__t(zh, en)` helper
- **Rule Pack annotation** — 用 `*_zh` 後綴欄位（例如 `summary` + `summary_zh`）
- **Python CLI help**（`scripts/tools/**`）— 用 `detect_cli_lang()` 切換 argparse help 字串

**為什麼**：三層的載入時機、SSR / CSR 狀態、locale 來源都不同，共用會耦合炸鍋。

**檢查方式**：pre-commit hook `check_bilingual_annotations`。Python CLI help 層另有行為型 gate [`tests/shared/test_bilingual_help_contract.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/shared/test_bilingual_help_contract.py)（實跑 `DA_LANG=zh/en --help` 斷言雙語切換；English-only / 中文-only 工具走顯式 allowlist + 只准縮 ratchet）。

### 9b. SSOT 語言策略（v2.8.0 S#101 policy lock）

**規則**：**中文為主 SSOT，英文為輔**。檔案對命名為 `foo.md`（ZH）+ `foo.en.md`（EN）。**不執行 ZH→EN 遷移**。

**為什麼鎖 ZH primary**：v2.5.0 評估文 §7 原推薦切換 EN SSOT，premise 是「open-source community 慣例 EN」；但實際客戶與 contributor 社群均為中文母語，premise 未驗證 → 切換 = 解決不存在的問題。詳細 audit 見 [`testing-playbook.md`](testing-playbook.md) §LL §12a Q4（premise validation）。

**Phase 1 pilot 產出（v2.7.0，現 dormant）**：`migrate_ssot_language.py`（單向 ZH→EN 遷移）+ `check_bilingual_structure.py` / `check_bilingual_content.py`（雙模式 lint，自動偵測檔案命名）保留作 future-option，trigger 觸發後可用。**評估文件**（status: superseded by S#101）：`ssot-language-evaluation.md` + `ssot-migration-pilot-report.md` 全文已歸檔於 closed issue [#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)（依「決策報告住 issue」原則移出 repo）

**Trigger conditions for re-evaluation**（觸發後 reopen closed issue [#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)，內有完整評估報告全文）：

1. 收到 ≥3 個非中文母語 contributor PR/issue
2. 客戶 RFP 顯式要求英文 SSOT
3. Maintainer 主動 pivot 為 international-positioning project

未觸發前：新文件沿用「中主英副」；不討論未出現的英文主體客戶。

### 9c. 語言邊界：AI 回應 vs 工具渲染輸出（TRK-369）

**規則**：繁中規範管的是 **AI 對人的輸出**（agent 回應、PR / issue 留言、commit 訊息、`docs/**`）；**repo 內工具印給 operator 的字串沿用該工具既有慣例**（`scripts/tools/**` 目前為英文），改既有字串時⛔**不得只翻被改到的那幾行**。依據：owner 在 [#1244](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1244#discussion_r3652358781) 對同類 finding 連續三次駁回（「會造成單一檔案內混語⋯若要統一改語言，那是獨立的一致性工作」）。該裁決解決了「不要只翻一半」卻沒寫下**涵蓋範圍** ⇒ 同一條 finding 在每支動到 operator-visible 字串的 PR 上復發（最近 [#1580](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1580)）；本條補上那一半。

**⚠️ 機械強制不完整，本條不宣稱能單獨終結它**：觸發該 finding 的 path instruction 在 **CodeRabbit UI 側**（`.coderabbit.yaml` 的 `path_instructions` 只有文件路徑那三條、內容是「文件宣稱要對得上程式」，**沒有**語言規則；`inheritance: true` 讓 UI 值續用）⇒ repo 側改不到那個 glob；本條靠 `AGENTS.md` 不可協商 `NN-lang` 的措辭生效——**那裡才是 CodeRabbit 引用的原文**（`CLAUDE.md` 以 `@AGENTS.md` 匯入同一份）。仍復發需 owner 到 UI 調整。⚠️ 本條**不擋 i18n**（獨立決定）；CLI `--help` 的 `detect_cli_lang()`（§9）不受影響。

### 10. 雙語政策：internal docs 不需英文版

**規則**：`docs/internal/`、工具性檔案（CHANGELOG、tags、includes、plan docs）**一律不需英文版**。僅外部面向文件（`docs/*.md` 頂層、`docs/scenarios/`、`docs/design/`、README）需維持 ZH/EN 雙語對。

**為什麼**：internal docs 的讀者是開發者，且更新頻繁。雙語維護成本極高，ROI 低。

**實作**：pre-commit hook 已設 `BILINGUAL_EXEMPT_PATHS` 自動豁免 `docs/internal/**`。

**Agent 行為**：不需詢問「要不要補 internal docs 英文版」——答案一律是不用。

### 11. 檔案衛生：禁用 `sed -i` 在掛載路徑

**規則**：禁止對掛載路徑（`/sessions/*/mnt/**`、`/workspaces/vibe-k8s-lab/**`、`C:\Users\<user>\vibe-k8s-lab\**`）用 `sed -i`——FUSE 下截斷缺 EOF newline 的檔案 + 可能注入 NUL bytes。**改檔決策樹**：單檔小改→Read+Edit；整檔重寫→Read+Write；批次跨檔→Python + `scripts/tools/_lib_atomic_write.py`；真的要 pipe →`git show HEAD:<f> | sed '...' | tr -d '\0' > <f>`（非 in-place，HEAD 讀避 FUSE stale）。

✅ **四層防護**：(1) Prevent (harness) — `preflight_bash.py` PreToolUse hook 攔 `sed -i`+掛載路徑（audit-2026-04 §H1）；(2) Detect — `detect_sed_damage.py` (commit-time NUL+截斷；合法重構縮檔只放行當次：`SED_DAMAGE_ALLOW_SHRINK=<path>[,<path>] git commit ...`，`make win-commit` 的 hook gate 沿用同一個環境變數，NUL 檢查不可放行，#5021)；(3) Repair — `fix_file_hygiene.py` (auto-補 EOF + 移 NUL)；(4) Shell — `vibe-sed-guard.sh`（shell function，須自行 `source`；repo 內無自動安裝點）。**Symlink 例外**：symlink proxy md 在 `.pre-commit-config.yaml` `exclude` 排除（詳 [windows-mcp-playbook §v2.7.1 LL](windows-mcp-playbook.md#v271-llend-of-file-fixer-會把-symlink-blob-弄壞)）。**行尾同屬檔案衛生**：`scripts/`+`components/`+`helm/` 任何寫出文字的呼叫（含 `Path.open`/`os.fdopen`/`NamedTemporaryFile`/`TextIOWrapper`，不只裸 `open`/`write_text`）須明確傳**字串字面值** `newline=`（`os.linesep` 實測仍是 CRLF、不算表態），否則同一支工具在 Linux 出 LF、Windows 出 CRLF——pre-commit `open-encoding-audit` 在 commit 當下擋（#1366；`# line-ending: ignore` 只給沒有字面值可給的參數透傳），詳 [hook-vs-skill-coverage §3](hook-vs-skill-coverage.md)。**檔案模式同屬檔案衛生（Windows host）**：本 repo 有 138 個檔 committed 為 `100755`，而 **host 與 dev container 兩邊都觀察不到 exec bit**——host 是 NTFS，container 是 Windows bind mount（實測 `ls -l` 全為 `-rwxrwxrwx`）。⇒ `core.filemode = true` 在這台機器上兩邊都製造幽靈漂移：host 端 138 個純模式 `M`，**container 端 2163 個且方向相反**（`644 => 755`，實測）。後果不只是吵：`git add` 會把不相干的翻轉 staged 進 PR、`git merge` **在 commit 之前**就被擋、pre-push 的 pre-commit 報 `Your pre-commit configuration is unstaged` **並建議 `git add .pre-commit-config.yaml`**（⛔ 照做即是把無關翻轉塞進 PR）。**正解是共用值**：本機 `.git/config` 已設 `core.filemode = false`，**所有 worktree（含新建的）自動繼承**——實測只靠共用值、不設任何 per-tree 覆寫，全新 worktree 漂移為 0。不影響 CI（config 不進版控，Linux runner 自行偵測）。⛔ 兩條經實測否決、勿重試：user-global `includeIf` 贏不了 repo-local；`chmod -x` 那 138 個檔不對。⚠️ **勘誤**：本節曾寫「`git -c` 傳不進 hook 自己 fork 的 git，故須用 `GIT_CONFIG_PARAMETERS`」——**是錯的**，`git -c` 的實作就是把參數寫進 `GIT_CONFIG_PARAMETERS` 再 fork，實測穿透兩層 fork，兩者等價。**驗收**用 `git show --format= --raw <sha>` 確認每行兩側模式相同——⚠️ **只比對狀態為 `M` 的行**：`A`/`D` 的一側是 `000000`（新增/刪除，非翻轉），而歷史上也存在合法的 `100755 → 100644`，不排除就會誤報（我自己的 awk 犯過）（`--numstat` 看不到模式；`git status --porcelain` 在漂移狀態下恆非空，不可當「還原乾淨了嗎」的儀器）。

### 12. Branch + PR 流程：禁止直推 main

**規則**：任何變更走 feature branch → PR → owner 同意後 merge；命名 `feat/` / `fix/` / `chore/` / `docs/`。歷史教訓：多次未審核直推 main 後才發現問題。

✅ **Codified**：
- `scripts/ops/protect_main_push.sh` pre-push hook 攔截 main push。⛔ **`pre-commit install` 不會裝它**（只裝 pre-commit 那一層），安裝配方只有 `bash scripts/ops/install_prepush_hook.sh`（冪等）。⛔ **也不要假設「一定有人替我裝了」**：自動呼叫端有兩個（`scripts/session-guards/session-init.py`、`.claude/hooks/session-start.sh`，都 shell out 到同一支；裝不起來會出聲），而 web session 載不載入本 repo 的 hook，以 [`hook-vs-skill-coverage.md` §2](hook-vs-skill-coverage.md) 為準（[#1719](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1719)）。⚠️ **`.git/hooks/pre-push` 在不在都不是答案**（全新 clone 上 git-lfs 會佔著那個檔名）——「接上了沒」只有 `make pr-preflight` 的 `Local hooks` 那一列回答，沒接上時它 FAIL 並印出上面那條指令。⛔ **`pre-commit install --hook-type pre-push` 不是替代方案（[#1689](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1689)）**：經 pre-commit 執行的守衛看不到任何 refspec，連單推 `main` 都印 `Passed` 放行（見下方 `_prepush_refs.sh` 那條）
- `make pr-preflight`（merge 前必跑）寫 `.git/.preflight-ok.<SHA>` marker；`scripts/ops/require_preflight_pass.sh` 走 `gh pr list --head <branch> --state open` 判斷（OPEN PR 才擋，WIP 直接放行）。⛔ **不是 `gh pr view`**——該腳本在那段查詢的註解裡逐字寫明為何不能用它：`pr view` 對「這個分支沒有 PR」與「查詢本身失敗」回同一種非零，而這兩者必須落在閘門的相反側（⛔ 這裡刻意不寫行號：那個註解在 [#1664](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1664) 的改動中被往下推了 20 行，而三個載體裡的行號沒有一個跟著動）
- ✅ pre-push guard 只從 git 的 stdin 取得 refspec（`scripts/ops/_prepush_refs.sh`；⛔ 哪幾支 source 它，以該檔的呼叫端為準，本文刻意不複述），由 `scripts/ops/prepush_dispatch.sh` 把完整 stdin 各餵一份（[#1689](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1689)）。經 pre-commit 跑的守衛 stdin 是空的（pre-commit 先讀走），什麼都看不到而放行，所以它們不註冊為 pre-commit 的 pre-push stage，也不讀 pre-commit 匯出的環境變數（[#2688](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2688)）。

**執行入口**：`make pr-preflight` ｜ `win_git_escape.bat pr-preflight [PR#]` ｜ `win_git_escape.ps1 pr-preflight [PR#]`（後兩者寫死 `--skip-hooks`）｜沒有 `make` 的 shell 直接跑 `python scripts/tools/dx/pr_preflight.py [--skip-hooks]`（容器／Linux 用 `python3`，Windows host 的 `python3` 是 Store stub）。報告印 `❌ BLOCKED` ⇒ 工具本身 **rc 1**（[#1472](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1472)；只有 WARN 回 0）。`.ps1` 原值傳出；`.bat` 只保證非零（`:done_err` 把任何非零壓成 1，所以經它走分不出 rc 1 與 rc 2）；`make` 自身固定 rc 2（畫面上印的 `Error 1` 是工具的 rc）。⚠️ rc 不是 push 閘門——擋住 push 的是 marker，而 marker 綁 SHA。⛔ 何時寫、何時撤銷、撤銷幾顆，以 `pr_preflight.py` 的 `write_marker` / `clear_marker` 為準，本文不複述（#1917 有量測）；只記一條會咬人的：marker 目錄**跨全部工作樹共用**。
Status 處理 / hotfix 例外 / A vs B CI 分類細節見 [`github-release-playbook.md`](github-release-playbook.md)。

**快速路徑**：剛 commit 完、pre-commit hooks 已在 commit 時證綠 → 用 `make pr-preflight-quick`（`--skip-hooks`）。**就 marker 而言等價**——一樣寫 `.git/.preflight-ok.<SHA>` marker——省掉 hooks 的第二次全跑（commit→preflight→CI 三重執行去掉一重）。commit 後又改過 working tree、或 hooks 綠的是別的 SHA → 回頭跑完整 `make pr-preflight`。⛔ **`--skip-hooks` 只跳 `pre-commit run --all-files` 那一半**（[#1811](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1811)）：quick 也會跑「守衛還在不在 push 路徑上」那一問——**沒接上就是 FAIL，本項沒有旗標出路**，唯一出路是 `bash scripts/ops/install_prepush_hook.sh`。⚠️ 於是全新 clone 上 quick 會紅一次（真紅：守衛確實不在 push 路徑上），裝完就綠。
⚠️ **Scope 差異與適用邊界**：commit 時的 hooks 只掃 **staged 檔**，完整版 `pr-preflight` 的 Local hooks 跑 **`--all-files`**——「commit 剛證綠」≠「all-files 綠」。file-scoped hooks（staged-vs-all 是燒過的坑）對本次沒動到的檔的 pre-existing drift，只有 all-files 掃得到；quick 路徑下這類 drift 由 CI 的 all-files 兜底（push 後才知道）。連續多 commit 迭代的 branch 建議週期性（至少 PR 收尾前一次）跑完整 `make pr-preflight` 補 all-files 掃描。

### 13. da-tools 子命令 exit-code / `--json` / `--ci` 約定（#452）

**規則**：新增或修改 da-tools 子命令時，exit code 一律遵守 SSOT [`scripts/tools/_lib_exitcodes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/_lib_exitcodes.py) 的 `0/1/2`——`EXIT_OK`（乾淨）/ `EXIT_VIOLATION`（user-actionable 發現：違規、drift、`--ci` fail-on-finding）/ `EXIT_CALLER_ERROR`（bad args、檔案/路徑不存在、連線失敗、malformed 輸入、缺前置、crash）。**import 具名常數，不寫 magic number**。對齊 Go binary（da-guard / da-parser）同款 0/1/2 註解。

- **`--json`（stdout 契約，#1112 → [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) 改寫）**：machine-readable 子命令須提供 `--json`（或既有的 `--json-output` 拼法），且 `da-tools <cmd> --json | jq` idiom 須在 cli-reference 文件化。**契約**：`--json` 模式下 **stdout 非空 ⇔ 工具把一份 `Report` 交回 `run()`，且此時 stdout 恰好一份 JSON 文件**；**所有人類可讀訊息（進度、摘要、警告、狀態）一律走 stderr**。工具自己有答案的路徑——正常、skip / 空輸入 / dry-run——一律 `return Report(doc, status)`，**不得自印**。**呼叫端錯誤只有部分答案帶文件**（[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)）：這次執行回答了一部分、另一部分沒能回答時，`Report(doc, EXIT_CALLER_ERROR, unanswered=[…], of=<部分總數>)` 點名沒回答的部分；status 由執行結果決定時用 `partial_answer(doc, status, unanswered=…, of=…)`。`Report` 在建構時強制：以 `EXIT_CALLER_ERROR` 建立卻沒有 `unanswered`、`unanswered` 配上其他碼、或 `unanswered` 沒有 `of`，一律 `TypeError`；`unanswered` 涵蓋全部 `of` 個部分時（一部分都沒回答）改為 raise `CallerError`，stdout 為空。⛔ 沒有答案的早退不帶文件：用 `die_caller_error`／`CallerError`，原因寫 stderr（先前的慣例「沿用該工具既有 schema 的鍵但歸零／清空，追加 `status` 與 `reason`」已退役——那份殼要隨真實 schema 手動同步，且同一個 rc 2 會因為是 lib 還是工具結束而一個有文件、一個沒有）。由 lib 結束的呼叫端錯誤（`die_caller_error`、`CallerError`、交回 `run()` 的 `sys.exit(2)`）與 crash **只寫 stderr＋非零結束碼，stdout 是空的**——lib 不再合成任何 envelope。**消費者契約**（Terraform `-json` 式）：先看結束碼——結束碼屬於該工具會帶文件的碼（一般是 `0`／`1`，另有部分答案的 `2`），**且** stdout 可 parse，文件才是這次執行的答案；不要用「stdout 有沒有東西」或 `.status // "ok"` 推斷成敗。矛盾的 flag 組合 → `EXIT_CALLER_ERROR`，不得靜默忽略旗標。**機制**：`__main__` 只寫 `_lib_exitcodes.run(main)`——範圍是 `scripts/{tools,ops,dx,session-guards}/**` 的**每一個** `__main__`，不只 da-tools 子命令；`run()` 以無參數呼叫 entry，所以 entry 的參數必須全有預設值（需要 `sys.argv` 的寫無參數包裝函式）；守衛 body 只准 `_lib_exitcodes.run(<entry>)`（可前置 `import _lib_exitcodes`），entry 是模組層唯一的 `def`（decorator 限閘門白名單）；沒有待遷移清單：當初的例外已全數遷移，新增或搬移的入口從第一個 commit 起就要走 `run()`（[#3579](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3579)）；文件由 `run()` 經唯一編碼器 `encode_json` 寫出；rc 2 早退用 `die_caller_error(msg)` 或 raise `CallerError`（AST 守衛：`tests/shared/test_single_exit_path.py`）。**交付失敗**：寫 stdout 拋 OSError（EPIPE、ENOSPC、EBADF）→ stderr 一行 `ERROR: cannot write to stdout: <原因>`、結束碼 `2`，永不為 `0`（gnulib `close_stdout` 式：寫入當下由 `run()`／excepthook 處理，結束前再 flush 一次）。`--json` 文件連同結尾換行**一次寫完**（[#4208](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4208)）：讀端在整份文件進了 pipe 之後才離開（`| head`）偵測不到，是 `0`；寫入途中離開是 `2`——由文件放不放得進 pipe 決定，不由時序；寫入被截短（unbuffered 的 raw stdout 不報錯）時會把剩下的續寫到寫完或失敗為止；文件的換行在各平台一律是 LF（寫出前把 stdout 設成 `newline="\n"`，帶 BOM 的編碼除外）；⚠️ 帶 BOM 的編碼（utf-16、utf-32、utf-8-sig）加上無緩衝 stdout 是例外：換行仍是獨立的一次寫入，寫入途中離開是 `2`，放得進 pipe 時仍隨時序 0 或 2；stdout 又是 non-blocking 時，被截短的寫入不續寫，文件可能無聲截斷並回 `0`。關閉的標準 fd（`>&-`、`2>&-`、`<&-`）在 import 時以唯讀 `/dev/null` 補到原 fd 號（git `sanitize_stdfds`／Rust std 式；`da-tools` 的 `entrypoint.py` 內嵌同一函式），`>&-` 因此就是一般的寫入失敗（`2`）；直譯器留成 None 的 `sys.stdin` 綁到補上的 fd 0，`<&-` 因此與 `< /dev/null` 一樣讀到空輸入（[#3602](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3602)）。**stderr 寫不進去**（[#3599](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3599)，owner 裁決 W）：不中止——import 時把 `sys.stderr`（連同 `sys.__stderr__`，物件身分一致）換成同設定、寫入失敗只丟文字並記下的串流；`_finalize_and_exit` 在工具回 `0` 時改成呼叫端錯誤碼（hook 協定下是 `1`），非零碼原樣保留；只換直譯器自己的 stderr，被測試框架或呼叫端換掉的不動。**例外（hook 協定）**：`scripts/session-guards/` 是 Claude Code hook，exit 2 在那裡代表「擋下這次工具呼叫／阻止結束」，其他非零是不阻擋的錯誤；所以它們在模組層、緊接 import 之後呼叫 `_lib_exitcodes.use_hook_protocol()`，crash、寫 stdout 失敗與經 lib 結束的呼叫端錯誤（`CallerError`／`die_caller_error`）結束於 `1`，刻意阻擋時由 entry 回傳 `2`；argparse 自己的用法錯誤仍是 `2`（owner 裁決不改）；寫 stdout 失敗與 M'' 一樣蓋過 entry 回傳的碼，所以 `stop_evidence --message-stdin` 的阻擋判決遇到 stdout 失敗時是 `1`（hook 模式阻擋時不寫 stdout，不受影響）（[#3579](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3579)）；閘門檢查宣告的存在與位置，且只准 session-guards 呼叫它。**已知限制**（文件化，不再追）：argparse 自己的 `--help`／用法輸出會吞掉寫入錯誤；CPython [gh-85393](https://github.com/python/cpython/issues/85393)（無緩衝模式下的部分寫入，[#3554](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3554)；只剩工具自己的 print 與帶 BOM 編碼的 stdout，其餘 `--json` 文件已續寫，[#4208](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4208)）；工具自己吞掉的 OSError（位元組已離開緩衝區時，結束前的 flush 看不到它）；子行程直接寫它繼承的 stdout；stderr 上印的那一行可能歸錯原因（寫入撞上 ENOSPC／EBADF 時印成 `unexpected internal error (OSError)`：無緩衝模式（`PYTHONUNBUFFERED=1`／`-u`）下任何大小的寫入都可能，緩衝模式下是超過一個緩衝區（`io.DEFAULT_BUFFER_SIZE`，Python 3.13 為 8 KiB、3.14 為 128 KiB）的寫入），結束碼不受影響；Go 透傳的命令（`da-tools guard` 等）回傳的是子行程自己的結束碼。
- **`--ci`**：Python 工具用 `--ci` 控 fail-on-finding；**Go binary 不引入 `--ci`**（無跨 Python/Go 統一 wrapper 消費者，CI 對 Go 工具用其原生 flag）。
- **parser 一律 `ToolArgumentParser`（[#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)）**：`scripts/tools/**` 建 parser 用 `_lib_exitcodes.ToolArgumentParser(...)`，不直接 `argparse.ArgumentParser(...)`、不繼承它、不把它當 `parser_class=`。它不收長旗標的前綴（`allow_abbrev` 關閉且不能打開），工具讀到的旗標就是呼叫端打的那個字——以 `sys.argv` 判斷「有沒有給某旗標」的檢查不會被縮寫繞過。AST 守衛：[`tests/shared/test_tool_parsers_refuse_abbrev.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/shared/test_tool_parsers_refuse_abbrev.py)（例外列在 `LISTED`，附次數與理由，兩向精確）。
- **認可例外**：0/1/2 以外的結束碼只能出現在 [`_lib_exitcodes.EXTENDED_EXIT_CODES`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/_lib_exitcodes.py) 為該入口登記的那一列——這是唯一一份清單：`run()` 在執行時把未登記的結束碼改成 `2` 並印一行 ERROR，閘門（`tests/shared/test_single_exit_path.py`）在靜態時要求 `scripts/{tools,ops,dx,session-guards}` 底下每個 0..2 以外的結束碼字面量都在該入口的那一列裡（in-process 呼叫 `main()` 的測試繞過 `run()`，所以兩道都要）。新增一列是 owner 決策（[#3611](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3611)）。包裝器 `dx_run --run` 與 `commit_helper` 的 `git commit` 登記為 `PASSTHROUGH`：結束碼是被包裝命令自己的；包裝器自己的失敗仍是 `2`（[#3577](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3577)）。目前各列：`diag_pr_ci.py`（0/1/2/3，exit 3 = network-blocked，runbook 載明）、`guard`（da-guard 0/1/2/3/4，exit 3 = exporter 無法 decode 的設定檔，#2123；exit 4 = 樹上有路由或 domain policy、da-guard 不判定，要再跑 `da-tools generate-routes --config-dir <conf.d> --validate --strict`，#2904、ADR-036 §9；優先序 3 > 1 > 4 > 0；對照表在 [cli-reference](../cli-reference.md) §guard）、`init_project.py`（`--ci` 同名異義：`choices=['github','gitlab','both']` 選 CI config 產出對象，非 fail-on-finding）——改動須連帶遷移文件 + CHANGELOG breaking note。
- ✅ **Codified**：exit code → `tests/shared/test_tool_exit_codes.py`（驗 `--help`=0 + bad-flag=2 + SSOT 常數）；**`--json` stdout 契約 → [`tests/shared/test_json_stdout_contract.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/shared/test_json_stdout_contract.py)**（`(tool, mode)` recipe 涵蓋 `--json`/`--json-output` 工具，斷言「stdout 非空 ⇔ 工具交回 Report」且非空時 `json.loads(全 stdout)`；每個 recipe 釘住該路徑帶不帶文件；meta-test 硬斷言 scope，新工具無法靜默逃脫）；**交付失敗 → `tests/shared/test_stdout_delivery_matrix.py`**（Report／純文字／Go 透傳 × 各種 stdout × 兩種緩衝 × 大小輸出，失敗時永不為 0）；**`--ci` fail-on-finding 契約 → `tests/shared/test_ci_flag_contract.py`**（每支一份保證產 finding 的 fixture、同 argv ± `--ci` 跑兩次斷言 exit-code 翻轉——no-op 即 fail-open 直接紅；同名異義 `init_project` 走 meta-asserted allowlist）；**會影響裁決的旗標 → `tests/shared/test_verdict_flag_contract.py`**（[#2908](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2908)：AST 列舉 ops 工具名稱符合 pattern 的旗標，每個 `(tool, flag)` 同一份 fixture 跑「不帶／帶旗標／帶旗標但不該改變結果」三次；新出現的這類旗標須在同一個 PR 補 recipe，待補清單 `PENDING` 只准變短）。exit-code 章節見 [`testing-playbook.md`](testing-playbook.md)。**新增 `--json` 子命令或新增次要模式（`--dry-run` / `--skip-*` 等早退路徑）時，須在該 gate 補 recipe**——最陰險的違規都藏在次要模式。

## §E Engagement 去識別化（public repo 前提）

repo 與 issues 皆 **PUBLIC**、公開寫入**不可逆**（索引/fork/存檔，事後塗改不可靠）。**合取規則**：`{案量, 產品組合, 被退役的來源平台, air-gap 姿態, 時程}` **任兩項不得同時出現在同一公開處**（單項皆通用，合取在小市場可能 k=1）；**踩線的不是詞彙，是「斷言存在一個進行中的特定案子」**。私有素材放 repo 樹**外**、不版控（保留＝決策+30d／1Q 兜底）。完整政策＋為何刻意不做關鍵字 denylist見 [engagement-deid-policy.md](engagement-deid-policy.md)。✅ **Codified**：`check_engagement_disclosure.py`（窄 backstop；主控制是發布前人工語意檢查），行級 opt-out `<!-- deid-ok: 理由 -->`。

## 互動工具變更 SOP

專案有 **37 個 JSX 互動工具**（數字由 `make sync-counts` 依 registry 同步），Source of Truth 檔案：

| 檔案 | 用途 |
|------|------|
| `docs/assets/tool-registry.yaml` | 唯一的工具清單（key、title、分類、`file:` 原始碼路徑）；portal build 由它產生每支工具的 bundle 與 Hub 讀的 `dist/tool-registry.json` |
| `docs/assets/platform-data.json` | Rule Pack 數據（目前 16 packs，以此為準；勿手寫數字，由 `make platform-data` 產生） |
| `docs/assets/flows.json` | Guided Flow 編排（工具之間的引導順序） |
| `docs/assets/jsx-loader.html` | 工具載入器（`?component=<key>`／`?flow=`）＋退役 key 的 `TOOL_ALIASES` |
| `docs/interactive/index.html` | 互動工具 Hub 頁 |

### 變更流程

**新增 / 修改互動工具：**
```
1. 更新 tool-registry.yaml（新工具：加一條，`file:` 指向 tools/portal/src/ 下的 JSX）
2. make portal-build   # 由 registry 產生 bundle 與 Hub 的工具清單
3. make lint-docs      # 全套 lint
```

**新增 / 修改 Rule Pack：**
```
1. 改 rule-packs/ 的 pack（告警附 *_zh 雙語 annotation）與 threshold-registry.yaml
   新增 pack 時在 rule-packs/pack-catalog.yaml 加一筆（顯示名、分類、exporter 簡稱、required／
   default_on、建議搭配；platform-data、文件表格、ALERT-REFERENCE 標題、da-tools init 都只讀它），
   漏寫或多寫由 check_threshold_registry.py --ci 擋
2. make rulepack-regen  # 所有從 pack／registry／目錄生成的面一次重生，生成物不要手改
3. pre-commit run --all-files  # 還要手改的地方由各自的 gate 點名，照紅燈補
```

**新增 / 修改 Guided Flow：**
```
1. 編輯 flows.json（每步寫 `tool: <registry key>`，key 須存在於 registry）
2. make lint-docs
```

## Phase .a0 Style Rules（v2.7.0 新增）

Phase .a0 token 遷移期間確立的慣例，適用所有 JSX 互動工具。

### S1. 顏色一律用 `--da-color-*` token，不用寫死的 Tailwind 色票 class

**規則**：portal 原始碼不新增 Tailwind 色票 class——Tailwind v3 預設的全部色系（`slate` `gray` `zinc` `neutral` `stone` `red` `orange` `amber` `yellow` `lime` `green` `emerald` `teal` `cyan` `sky` `blue` `indigo` `violet` `purple` `fuchsia` `pink` `rose`）加色階，以及 `white`／`black`，接在 `bg-`／`text-`／`border-`／`ring-`／`fill-` 等色彩 utility 之後都算。`gray-*` 不再是替代品。中性色用 `--da-color-fg`／`--da-color-muted`／`--da-color-surface`／`--da-color-surface-border`／`--da-color-tile-muted`；狀態色用 `--da-color-{success,warning,error,info}`，文字疊在 `-soft` 底上時用對應的 `-text`。名單只有一份：`tools/portal/eslint-rules/palette-rule.json`。

**為什麼**：寫死的色票 class **不會隨主題翻色**——`text-gray-600` 在 `[data-theme="dark"]` 下仍是 gray-600，repo 內沒有任何 CSS 覆寫它；`--da-color-*` token 才會翻色（如 `--da-color-muted` 淺 `#475569` → 深 `#94a3b8`）。重點是「用會翻色的 token」，不是避開某個色調——`--da-color-muted` 本身就是 slate-600。

**豁免**：在該行上一行寫 `// eslint-disable-next-line da/no-tailwind-palette -- <理由>`（JSX 裡寫成 `{/* eslint-disable-next-line da/no-tailwind-palette -- 深色程式碼預覽 */}`）。沒寫理由、整檔或整段停用、指令沒有壓住任何報告，都會讓 lint 失敗。沒有依色階的豁免。

**強制**：ESLint 規則 `da/no-tailwind-palette`（`tools/portal/eslint-rules/`），範圍是 `tools/portal/` 底下所有 JS 系的檔（`.js`／`.jsx`／`.mjs`／`.cjs`／`.ts`／`.tsx`／`.mts`／`.cts`；只排除 `tools/portal/node_modules/` 與 `tests/`，以 esbuild metafile 測試對齊 build 實際打包的檔），每個色票 class 報一次。既有的量記在 ESLint 的 bulk suppressions `tools/portal/eslint-suppressions.json`（每檔計數）：某檔多出色票、或遷掉之後沒更新 suppressions，`make lint-portal-eslint`（pre-commit `portal-eslint`）都擋；`eslint-suppressions-diff` 再比對 diff base 上的 suppressions，任一檔任一規則的計數上升就擋，所以用 `--suppress-rule` 把新色票吸收進去也過不了；被豁免指令壓住的每一則報告都要與 `tools/portal/eslint-directive-baseline.json` 一致，多出或少了都逐條列出並擋下；確定要豁免就跑 `make eslint-suppressions`，把 baseline 與指令一起 commit。遷掉一些、刪檔或改名之後跑 `make eslint-suppressions` 並一起 commit。用字串拼接組出的 class 掃不到；終態與後續見 [ADR-013](../adr/013-component-health-token-density-metric.md)。

**同一套機制的其他規則**：寫死的 hex 色碼、style 物件裡的 px、飽和 `--da-color-error`／`-warning` 當文字色（改用 `-text` 版本，WCAG 1.4.3），規則在 `tools/portal/eslint-rules/design-tokens.js`。哪些規則走這套 ratchet，只記在 `tools/portal/eslint-rules/ratchet-rules.json`；各規則報什麼、不報什麼見 [ADR-013](../adr/013-component-health-token-density-metric.md)。豁免同樣是 `// eslint-disable-next-line da/<規則> -- <理由>`，並跑 `make eslint-suppressions` 把它寫進 `tools/portal/eslint-directive-baseline.json`、同一個 commit 提交。行尾的 `/* token-exempt */` 已不再有作用。

### S2. Playwright spec 含 `assertNoAbsoluteRootHrefs` 守門

**規則**：每個新 Playwright spec 須呼叫 `assertNoAbsoluteRootHrefs(page)`（`tests/e2e/fixtures/portal-tool-smoke.ts` 提供），防止 TRK-104 類型的硬編碼絕對根路徑（`href="/xxx"`）再犯。

**為什麼**：portal 透過 `jsx-loader.html?component=<key>` 載入工具，絕對根路徑全部 404（TRK-104 root cause）。長期解是 `jsx-loader.navigate(key)` helper（規畫 v2.8.0 Portal Navigation Refactor），短期靠 test-layer guard 防退化。

**實作**：`assertNoAbsoluteRootHrefs` 掃描所有 `<a href>` 是否為 portal-safe 路徑（相對 / external / fragment）。Day 3 首次落地（commit `ca48275`），`deployment-wizard.spec.ts` 和 `wizard.spec.ts` 已採用。

### S3. Scrollable container 必附 `tabIndex={0}` + accessible name（v2.8.0 Phase .a 新增）

**規則**：`tools/portal/src/interactive/tools/` 下任何產生 scrollable overflow 的容器（`overflow-auto` / `overflowY: 'auto'` / `overflow-y-auto` / `overflow-scroll` 並搭配 `max-h` / `maxHeight` 或 flex 限高）**必須**同時滿足：

1. `tabIndex={0}` — 讓鍵盤使用者能 Tab 進容器 → 方向鍵捲動
2. `aria-label={t('繁體中文標籤', 'English label')}` 或相等的 `aria-labelledby` — 讓 screen reader 宣告容器用途
3. （建議）`role="region"` — 若內容為邏輯上的獨立區塊

**為什麼**：axe-core `scrollable-region-focusable` rule 在任何 scrollable 且**無 focusable children** 的元素上觸發，不論是否有 `role="region"`。v2.8.0 Phase .a Day 1 scope check 發現 `notification-previewer.jsx` 雖 Day 5-7 期間移除了 `role="region"`，但 `styles.previewBox` 的 `overflowY: 'auto'` + `maxHeight: '400px'` 仍觸發 axe，印證這是容器本身屬性問題而非 role 問題。

**反例：容器已有 focusable children 時勿再套 `tabIndex={0}`**（v2.8.0 Phase .a 追加補充）：若捲動容器內已經放了會吃 Tab 焦點的元素（`<button>`、`<a href>`、`<input>`、`<select>`、`[tabindex="0"]` 等），**容器自己應走 `tabIndex={-1}`**（或乾脆省略），避免 Tab 序列產生容器→內部元素的雙 stop。axe 在這種情況本來就不會觸發 `scrollable-region-focusable`（容器「有 focusable descendants」）；本規則適用範圍就是「容器是捲動區但內部沒 tabbable 元素」的純資訊顯示區塊（heatmap cells / preview panels）。

**反 / 正例**（v2.7.0 實際踩過，TRK-206 / -209）：

```jsx
// ❌ overflow-auto / overflowY:'auto' 容器無 tabIndex／accessible name
<div className="... overflow-auto" role="region" aria-label="Heatmap">...</div>
<div style={{ overflowY: 'auto', maxHeight: '400px' }} aria-live="polite">...</div>

// ✅ 補 tabIndex={0} + aria-label (雙語 token)
<div className="... overflow-auto" role="region" tabIndex={0}
     aria-label={t('閾值熱力圖', 'Threshold heatmap grid')}>...</div>
<div style={{ overflowY: 'auto', maxHeight: '400px' }} aria-live="polite" tabIndex={0}
     aria-label={t('通知標題預覽', 'Notification title preview')}>...</div>
```

**收束驗收**：`tests/e2e/_axe-audit-day1to3.spec.ts` + `_axe-audit-day4.spec.ts` `scrollable-region-focusable` rule 全綠。提案同期啟用 `eslint-plugin-jsx-a11y/scrollable-region-focusable` 於 ESLint config，防止 regression。

### S4. Form control 必附 accessible name（v2.8.0 Phase .a 新增）

**規則**：所有 `<input>` / `<select>` / `<textarea>`（除了 `type="hidden"`）**必須**至少有以下其一：

1. 關聯 `<label>`：`<label htmlFor="foo">Name</label><input id="foo" />`
2. `aria-label={t('zh', 'en')}` — 雙語 token
3. `aria-labelledby="<existing-id>"`

**為什麼**：axe-core `label` / `select-name` rule 為 CRITICAL 等級。Placeholder **不是** accessible name（screen reader 只讀 "edit text"），視覺 label 但未 `htmlFor` 關聯也不成。v2.7.0 Day 5 retrospective 單次 runtime axe 掃到 TRK-208 / -211 / -212 三個 CRITICAL violation，全源自此規則被忽略。

**實作檢查**：互動工具 PR 送審前，手動 `grep -n '<\(input\|select\|textarea\)' <tool>.jsx` 配 `grep -n 'aria-label\|htmlFor' <tool>.jsx`，確認每個 form element 都有對應的 accessible name。

### S5. 單一 semantic token 不可 serve 亮度相差 > 40% 的兩種背景（v2.8.0 Phase .a PR#1c 新增）

**規則**：在 `docs/assets/design-tokens.css` 定義文字色 / foreground token 時，如果 consumer 包含**語意背景亮度差異 > 40%** 的場景（例：hero dark bg `#0f172a` vs tile 白 / 淺灰），**必須 split 為兩個 token**。**禁止**把「hero muted」與「tile muted」用同一 token 服務。

**為什麼**：WCAG 2.1 AA 要求文字對背景達 4.5:1 對比。單一色值在 dark bg 上高對比（白灰系列）→ 同一色值在 light bg 上必然低對比，反之亦然。Phase .a0 PR#1 Day 5 retrospective 踩過這坑（TRK-207：`--da-color-hero-muted` 用 `gray-400` 一口氣套在 hero dark bg + card light bg + SVG white bg 上，axe-core 在 multi-tenant-comparison 報出 40 nodes color-contrast 違規）。v2.8.0 Phase .a PR#1c 用 token-split 徹底解決——保留 `--da-color-hero-muted` 給 hero dark bg，新增 `--da-color-tile-muted` 給 tile / card / SVG 永遠亮底的 consumers。

**反 / 正例**（TRK-207：一 token 服務兩種背景 → PR#1c token-split）：

```css
/* ❌ 一個 token 服務兩種背景 */
:root { --da-color-hero-muted: #94a3b8; }  /* slate-400 */

/* ✅ 按 bg 語意 split */
:root {
  --da-color-hero-muted: #94a3b8;  /* Hero dark bg ONLY: 7.2:1 on #0f172a */
  --da-color-tile-muted: #6b7280;  /* Light bg contexts: 4.83:1 on white */
}
```

```jsx
// ❌ 同一 token 給 dark/light 兩背景（後者 3.12:1 fail）
<p style={{ color: 'var(--da-color-hero-muted)', background: '#0f172a' }}>subtitle</p>
<td style={{ color: 'var(--da-color-hero-muted)', background: '#fef3c7' }}>label</td>

// ✅ 分 token，各自符合 4.5:1
<p style={{ color: 'var(--da-color-hero-muted)', background: '#0f172a' }}>subtitle</p>
<td style={{ color: 'var(--da-color-tile-muted)', background: '#fef3c7' }}>label</td>
```

**命名慣例**：`--da-color-<surface>-<intent>`，`<surface>` 明示語意背景族群（`hero` / `tile` / `card` / `chip` / `toast` 等），`<intent>` 為 foreground 角色（`muted` / `accent` / `strong` / `danger` 等）。避免 `--da-color-muted`（無 surface scope）這類涵蓋過廣的命名。

**雙主題翻色 caveat**：如果 surface 本身會在 `[data-theme="dark"]` 翻色（例：MetricCard light `#f8fafc` → dark `#334155`），**token-split 仍不夠**，需再 split 為 light / dark mode 各自的值（在 `[data-theme="dark"]` 區塊 override）；或改走 theme-aware JSX conditional（useTheme hook）。此情境見 TRK-216（PR#1c 分析衍生，L133 MetricCard subStyle 雙背景問題，另案追蹤）。

**收束驗收**：(1) design-tokens.css 每個 foreground token 須有 JSDoc-style 註解標明「allowed bg contexts + contrast ratio」；(2) axe-core `color-contrast` rule 在 light + dark dual-mode 皆 0 violations；(3) design-system-guide.md §TL;DR 的「Token 速查」應列出 surface scope 分類。

### S6. JSX 工具一律 ESM import，禁止 module-scope `window.__X` 無 fallback 讀取（TRK-233/234 新增）

**規則**：`tools/portal/src/interactive/tools/**` 下的 `.jsx` / `.js`，**禁止** module-scope 寫 `const X = window.__X;` / `const X = globalThis.__X;`（無 fallback）。React hooks 同理——禁 `const { useState } = React;`，必須 `import { useState } from 'react';`。

**為什麼**：portal 走 ESM dist-bundle（TRK-230 Option C）後，esbuild `splitting: true` 切出的 chunk 之間 evaluation 順序非 deterministic——consumer chunk 可能在 `window.__X` 設定的 chunk 之前 evaluate → 讀到 `undefined` → render 失敗。TRK-233 的 PR-E rebuild 觸發過一次，20 個 spec 在 main 上靜默壞掉直到 audit 才發現。

**反 / 正例**：

```jsx
// ❌ Module-scope no-fallback global read
const RULE_PACK_DATA = window.__RULE_PACK_DATA;
const styles = window.__styles;
const { useState } = React;

// ✅ ESM imports
import { RULE_PACK_DATA } from './_common/data/rule-packs.js';
import { styles } from '../styles.js';
import { useState } from 'react';

// ✅ 例外：fallback 形式仍允許（undefined 時走 fallback function）
const t = window.__t || ((zh, en) => en);
```

**實作檢查**：pre-commit hook（TRK-236 Plan C）grep `^const \w+\s*=\s*window\.__\w+\s*;` 阻擋此 pattern。配套：`tools/portal/build.mjs` 禁用 `define: { React: ... }` 之類把 bare identifier rewrite 成 global 讀取的技巧——任何 esbuild splitting 都會打破假設。

## §T 工具生命週期（v2.8.0 Phase .a A-5b 新增）

互動工具（`docs/assets/tool-registry.yaml` 註冊的 JSX）在生命週期中會經歷以下四種狀態。
狀態轉換由 **Tier 評分自動推進**（降階）+ **Registry 手動 opt-in**（下架），避免誤判引發資料毀損。

| 狀態 | 判定來源 | scan_component_health 行為 | 典型動作 |
|------|----------|----------------------------|----------|
| **active** | `scan_component_health` Tier 1/2/3 | 完整計分 + 納入所有 aggregates（tier / token / i18n / playwright） | 日常開發、tier 升降視分數 |
| **deprecation_candidate** | `Tier 3 (deprecation_candidate)` override（LOC<100 + stale，或 writer=0 + audience=narrow） | 仍納入 aggregates，但標記為候選 | 重構 / 合併到其他工具 / opt-in archived |
| **archive_candidate** | `archive_candidates` 自動建議（Tier3 deprecation_candidate + LOC<50 + 未動 >180d + writer=0 + no-spec + first_commit>365d） | 未變更（active），僅在 summary 額外列出建議 | 維護者評估後決定是否 opt-in `status: archived` |
| **archived** | Registry 手動 `status: archived`（opt-in） | `tier="Archived"`, `status="ARCHIVED"`；**從所有 aggregates 排除**（tier / token / playwright / i18n / hex / px）；保留 LOC/i18n 作為 visibility | 觀察期 + 後續歸檔或刪除 |

### 為何 archived 是 opt-in（而非自動下架）

**Q2 warning-only 政策延伸**：scan_component_health 不能片面決定一個工具「該下架」，因為判定訊號（LOC / 活躍度 / spec 覆蓋）都是 proxy，不是真實用戶行為。自動化建議會被 `archive_candidates` 標示，但實際下架需維護者寫入 registry，留下明確 audit trail。

### Registry schema（tool-registry.yaml）

```yaml
tools:
  - key: legacy-thing
    file: tools/portal/src/interactive/tools/LegacyThing.jsx
    # ...原有欄位...
    status: archived              # 新增：opt-in 下架
    archived_reason: "superseded by new-thing (v2.7.0)"   # 強烈建議填寫
```

### 排除後仍保留 LOC/i18n 的原因

避免 archived 工具在 registry 中「完全消失」──維護者仍可透過 `component-health-snapshot.json` 的 `archived_tools` 清單一眼掌握下架範圍，需要時再決定徹底刪除還是保留為歷史參考。

### 相關自動化

- `scan_component_health.py`：實作於 `scripts/tools/dx/scan_component_health.py`，含 `_is_archive_candidate()` helper
- `tests/dx/test_scan_component_health.py`：覆蓋 tier / archived / candidate 三條路徑
- 與 Q2 policy 對齊：警告型（不 fail），可在 CI 印出 `archived_tools` + `archive_candidates` 供 PR review

## §P 流程紀律

§S 管程式碼風格、§T 管工具生命週期，§P 管**寫進 commit 的人類流程紀律**。規則的「why」敘述放這裡，攔截則由 hook 做。

### P1. 修復舊編號追蹤項目時 commit 必含 `Resolves <ID>`

修復**舊編號**的追蹤項目（三位數 `TRK-NNN`，含從 TD／HA／REG 換過來的；或 `windows-mcp-playbook.md` 的 `Trap #N`）時，commit message 必須含 trailer：`Resolves: TRK-205` / `Fixes: Trap #12` / `Closes: TRK-103`（動詞大小寫不敏感；⛔ 冒號不可省——無冒號的裸行會讓 git 把整個 trailer 段落當散文丟掉，見 [`commit-convention.md` §Trailer block traps](commit-convention.md#trailer-block-traps)）。

**原因**：舊編號不是 issue 號，沒有 trailer 時 backlog frontmatter 的 `status:` 與 git log 失聯，下次 session 會把已修項目當新項目再 audit 一次；而且舊編號條目沒有定期掃描，trailer 觸發的同步檢查是它唯一的偵測（[ADR-019](../adr/019-planning-ssot.md) 已知限制）。

**新式 `TRK-<issue 號>` 條目可省略 `Resolves:`**：編號就是追蹤 issue，`Refs: #<issue 號>` 已經把 commit 連到同一張票，再寫 `Resolves: TRK-<同一號>` 是重複；工作做完與否以 issue 的開關為準（ADR-019 第三層）。寫了也照樣觸發同步檢查，並不禁止。⛔ **但在 merge 後的 main 上考古要用 `git log --grep`，不要用 `%(trailers:key=...)`**——squash merge 會在空行後附加 `Co-authored-by:`，把整段 trailer 推出 block（[#1741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1741)）；字面文字完好，兩道 gate 都跑在 merge 前的 `<base>..HEAD` 上、不受影響。

**Namespace + frontmatter（v2.8.1）**：原 `TECH-DEBT-NNN` / `TD-NN` / `HA-NN` / `REG-NNN` 統一為 `TRK-NNN`（[ADR-019](../adr/019-planning-ssot.md)；對映見 [`planning-id-mapping.md`](planning-id-mapping.md)）；舊前綴的 ID 不再被同步檢查辨識，要先查對照表換成 TRK。新 planning entry 必填 frontmatter `id: TRK-<追蹤 issue 號>` / `tracking_kind` / `status`，done 後補 `pr_ref:`（完整 schema 見 [ADR-019 §第一層](../adr/019-planning-ssot.md#第一層frontmatter-契約)，三種前綴並存的政策見 [ADR-019 §編號政策](../adr/019-planning-ssot.md#編號政策三種前綴並存)）；`generate_planning_index.py` 掃 frontmatter 產生 `planning-index.md`。追蹤項目 status sync 由 `check_planning_status_sync.py`（ADR-019 §第三層）檢查，只警告、不擋 merge。純文件 / 純 refactor / 跨多項目批次清理可不寫 trailer，改在 body 用 prose 列 IDs。

### P2. PR Scope Drift（由 `check_pr_scope_drift` hook 強制，v2.8.0 Phase .a 新增）

**規則**：本條無文字敘述——由 `scripts/tools/lint/check_pr_scope_drift.py` 於 `make pr-preflight` 強制執行。偵測項：

1. **Tool map drift**：`generate_tool_map.py --check --lang all` 不通過（[`tool-map.md`](tool-map.md) 與實際 `scripts/tools/**/*.py` 不一致）。⚠️ 這個 hook **不會**跑 `bump_docs`——本節原本寫的是「`bump_docs.py --sync-counts --check` 不通過」，還加了一句括號在爭論該用哪一種 `bump_docs` 呼叫，而 `check_pr_scope_drift.py` 從頭到尾對 `bump_docs` 零次呼叫（唯一的子行程就是上面那條）。**計數漂移的實際閘門是 `make version-check`（打 tag 前）與 CI 的 `validate` job**，不是 `make pr-preflight`
2. **Working-tree clean**：準備 merge 的 PR branch 存在未 commit 的修改（`git diff --quiet` + `git diff --cached --quiet` 都必須通過）

設計原則：規則本體即為 hook 程式碼，避免「文字規範 → 記性 → 執行」三段 rot。新增 drift 項目時改 code，不改本節。

### P3. 高成本 / 高 blast-radius workflow_dispatch 需明確 user 授權（v2.8.0 Phase .b Track A A10 新增）

**規則**：對「執行成本高 + 影響可被外部觀察 + 一旦啟動無法廉價中斷」的 production GitHub Actions workflows，**agent 必須在每次觸發前取得 user 明確授權**，不得僅憑「PR 已 merged」「CI 已綠」推斷可以自跑。

**目前的 perimeter（隨情境演化，更新時直接改 code-driven 偵測，不改本條）**：
- `bench-e2e-record.yaml`（5000-tenant run = 60 分鐘 budget × 多個 GHA runner = 客觀貴）
- `bench-record.yaml`（nightly trend；非 production-blocking 但同 cost class）
- 任何未來進入 `.github/workflows/*-record.yaml` 命名 pattern 的 workflow

**Why**：v2.8.0 Phase 2 e2e harness saga（cycle-1 ~ cycle-6）累積燒掉 ~5 hours wall-clock + 對應 GHA minutes。S#45 archive permission lesson — agent 在 PR #105 merge 後直接 trigger 1000-tenant + 5000-tenant 兩支 workflow，runtime 擋住 5000 等候明確 user "go"。CI passing ≠ user consent；user 同意一個 trigger ≠ 同意後續 trigger。

**How to apply**：SOP — PR merge → 等 user "merged" 確認（不主動執行下一步）→ 等 user 對下一動作的明確指令（"go trigger 5000" 等）→ 才 `gh workflow run`。

不適用於：cheap workflows（lint / commitlint / unit-test re-run）、user-explicit `/loop` 或 schedule 已 codified 的 cron。本條只擋成本高且需要 ad-hoc 評估的人為觸發。

**自動化攔截**：runtime 已示範（cycle-6 阻擋 5000-tenant trigger）；本條為文字版 codification — 未來若加 hook 可走 `pre-bash-tool` 攔 `gh workflow run` + 檢查 workflow basename。

### P4. 數據 claim 須附量測；新機制須附驗證法（epic #570 retrospective）

**規則**：PR 宣稱的數字（token / 行數 / coverage / 節省）須附**可重現量測指令**（`wc` / `git diff --stat` / recall subagent）；新機制的 PR body 須含「**怎麼證明它有效**」（harness run / CI job / recall test）。量測的載體是 PR body 的 Evidence 區塊或 issue 留言，不是 CHANGELOG：`changelog-format` 對 `[Unreleased]` 設上限——整段對 base 長出的字元，每個新增 bullet 可帶 1,000，沒有新 bullet 時整段最多長 1,000（`generate_changelog.py --lint --cap`）；現行條目中位數高於這個上限，新條目要比現行文風短，超限的處置是把量測搬走、條目只留結論。無量測佐證的數字 claim = 杜撰（#570 燒過：110 行 / 138 peak / ~1000 token 省全是估值，實測 CLAUDE.md token 反而 +19%；line count 等 proxy 會誤導）。

### P5. Artifact payload 的必需鍵集合變更必須同時 bump schema 字串（TRK-367 / #1571）

**規則**：本條無文字敘述——由 `tests/dx/test_pair_bench_ratio.py`（`bench-paired.json`）強制（比照 P2「規則本體即為 hook 程式碼」）。⛔ **每個 artifact 各自需要一份**：本條落地時只有 `bench-paired.json` 有，而 `grep -c baseline` 對它實測為 **0** ⇒ #1635 替 baseline 側新增必需欄位時，機械層面**沒有任何東西會紅**（那份 baseline 標記後來隨舊的 ns/op 趨勢監測一起退役）。所以「本 PR 受 §P5 覆蓋」這句話，只有在該 artifact 自己有一份 gate 時才為真；沒有就補一份，不要引用本條當作已被涵蓋。該 payload 兩個 producer 的**鍵集合**各自釘在它們宣告的 schema 字串旁，OK 路徑的 payload 由**跑 producer 讀真實輸出**取得（原始碼的**模型**騙得過、輸出騙不過），並交叉斷言兩者 schema 字串相同。⛔ **本條擋的是「不小心」，不是「刻意」**：`60f4523` 不是有人在消音，是加欄位時沒問這個問題；看到紅燈改 `_OK_KEYS` 而不思考的人，這條擋不住——**任何住在自己所守護的樹裡的 gate 都擋不住**。它保證的是**不可能不小心犯**，且**刻意消音會留下一段自我指證的 diff**。⚠️ 兩個 producer 的強度不對等：Actions step 無法在測試裡跑，workflow 那半只能比對**文字**，代價由「抽不到或抽到兩塊一律 fail closed」承擔。⛔ **並且記一次撤回**：本條原本把鍵集合錨定在 git 歷史（`git log --follow -S` 找出引入當前 schema 字串那顆 commit），正是為了讓「改常數」救不了。五輪盲審把它拆了：`--follow` 的改名偵測是**相似度啟發式**，一次普通的 rename + 重排版就讓 pickaxe 回答**攻擊 commit 自己**（自我錨定、空洞地綠，兩個 producer 皆然）；而 rename 來回會讓同一字串在歷史裡進出三次、對一個**一個鍵都沒動**的變更觸發歧義守衛並**黏住**。⚠️ **會亂叫的 gate 會被刪掉，那是繞過的長路版**——錨點被移除，是因為它多出來的強度部分是幻覺，而它的偽陽性不是。⛔ 由來：`60f4523` 替 `bench-paired/v1` 加了含**必需** `status` 在內的三個頂層欄位卻沒 bump，於是每一份合法舊 artifact 都通過 schema 檢查後在下一關被判死；而 `c7d0586` 為一個**選填**欄位 bump 了 v1→v2 ⇒ 破壞相容的沒 bump、不破壞的 bump 了，**規範不存在**而非被疏忽。⚠️ 該 payload 有**兩個** producer（`pair_bench_ratio.py` 與 `bench-record.yaml` 的 `printf` fallback），**兩者皆釘、且交叉斷言 schema 字串相同**——「兩處在寫、一處沒跟上」正是原缺陷的形狀。⇒ 面對「同一份 payload 有兩個 writer」時，**先問能不能收斂成一個**（只剩一個 writer，這個形狀就不可能發生，gate 改為釘住這個前提本身），再考慮交叉斷言。

## §A 產出物治理（Planning Artifact Policy，v2.8.0 Phase .a 新增）

§S 管程式碼風格、§T 管工具生命週期、§P 管 commit 紀律；§A 管**產出物（plan / decomposition / scope-discovery 等中繼文件）的歸屬與生命週期**。原始脈絡：v2.8.0 Session #06c maintainer FYI「中繼文件不應該長期在 repo」。

### A1. 三層文件分類

| Layer | 類型 | 範例 | 歸屬 | .gitignore 處置 |
|---|---|---|---|---|
| **L1 Persistent** | 定版後長期 SSOT | `CHANGELOG.md` / `dev-rules.md` / `architecture-and-design.md` / `docs/design/` | `docs/` / repo root | tracked |
| **L2 Pattern-gated ephemeral** | 遵循命名慣例的中繼文件 | `v*-planning.md` / `v*-tech-debt-decomposition.md` / `v*-day*-*.md` / `known-regressions.md` | `docs/internal/` | `.gitignore` pattern catch（見 A3） |
| **L3 Free-form scratch** | Session 內臨時檔（log / script / message draft） | `_pr33v.txt` / `_merge_msg.txt` / `_ci_*.log` | working dir 根目錄 | `_*.{txt,md,json,out,err}` prefix catch-all |

**L1 ← L2 抄寫義務**：L2 內定版的結論（DEC / 風險登錄 / 分解表欄位）**必須抄寫進 L1**（CHANGELOG / dev-rules / playbook / `docs/design/`），並由本版 planning §12.1 Session Ledger 紀錄抄寫路徑。L2 文件**單機 gitignored，會丟**——只有抄寫進 L1 的內容才有 git 層備份。

### A2. 為什麼 L2 不落 repo

1. **Git 歷史污染**：planning doc 在一個版本週期內被改 10-30 次，commit 汙染 `git log --oneline` / bisect / blame / release-notes 自動抽取。
2. **Stale 污染下游**：被 doc-map / MkDocs / search index 收錄後讀者踩到「v2.6.x 時代的 plan」誤導。
3. **決策雙軌化**：CHANGELOG 的 user-facing 敘述 vs planning 的 internal rationale 同步崩壞，SSOT 破壞。
4. **隱私／戰略外洩**：決策矩陣、Claude × Gemini cross-review 對話脈絡不宜暴露 public repo。反方向（把內容送給外部模型）另有前置條件，見 [engagement-deid-policy §出站方向](engagement-deid-policy.md#出站方向送給外部模型之前)。

### A3. 現行 pattern 清冊（`.gitignore:63-71`）

| 行 | Pattern | 新增時機 | Class | Retention 觸發 |
|---|---|---|---|---|
| 64 | `docs/internal/v*-planning.md` | v2.7.0 | recurring（每 minor 一次） | 跨 2 minor 未匹配 → 檢討 |
| 65 | `docs/internal/v*-planning-archive.md` | v2.8.0 Phase .a Session #18 | recurring（planning-archive 搭配 planning.md） | 跨 2 minor 未匹配 → 檢討 |
| 66 | `docs/internal/v*-tech-debt-decomposition.md` | v2.8.0 Session #06c | recurring（技術債密集版） | v3.0.0 前若僅 v2.8.0 唯一匹配 → 考慮轉 single-file |
| 67 | `docs/internal/v*-day*-*.md` | v2.6.x Cowork day notes | recurring（密集開發版） | 跨 2 minor 未匹配 → 檢討 |
| 68 | `docs/internal/*-plan-draft.md` | v2.5.x | recurring（草案期暫存） | 跨 2 minor 未匹配 → 檢討 |
| 69 | `docs/internal/known-regressions.md` | v2.7.0 | single-instance | 該檔永久消失 → 移除 pattern |
| 70 | `docs/internal/component-health-snapshot.json` | v2.7.0 | single-instance | 同上 |
| 71 | `docs/internal/design-reviews/` | v2.7.0 | directory-level | dir 永久空 → 移除 pattern |

新增 pattern 時優先用 **recurring-class**（`v*-<class>.md`）而非 single-instance（具體檔名）：未來同類再生時零新增動作；即使日後 dead，pattern 行成本 1 行。

### A4. 新 artifact 決策樹

```
新 intermediate doc 要進 docs/internal/
├── 只活一個 session？
│   └── → L3，放 working dir 根目錄並用 `_` 前綴
│
├── 活整個版本週期？
│   ├── 命名可歸入既有 pattern（v*-planning / v*-day*-*）→ 直接沿用
│   ├── 新 class 但預期未來版也會出現 → 加 recurring-class pattern `v*-<class>.md`
│   └── 新 class 確定 one-shot → 加 single-instance pattern + §A3 註記「one-shot」
│
└── 需要被 reviewer 看到（PR comment / 外部顧問）？
    └── → 不屬 L2/L3，重新設計：定版結論進 L1；草案期用 PR description / GitHub comment
```

### A5. Retention Rule（dead pattern 清除）

**觸發**：某 `.gitignore` pattern 跨 **2 個 minor 版**從未匹配實體檔案。
**判定**：每次 `v*-final` tag 後在 §A3 加「pattern 使用審計」row，記錄本版各 pattern 是否被使用。
**三選一處置**：

1. **移除 pattern**（class 確認死亡 → 刪 `.gitignore` 行 + §A3 對應 row strike-through 保留歷史）
2. **轉 single-instance**（僅唯一一次匹配 → pattern 改寫為具體檔名避免 glob 擴張）
3. **升 recurring**（反覆跨版出現 → 保留 pattern + 標 stable）

### A6. Session Ledger 退場（v2.9.0+）

v2.8.0 期間發現 planning.md `§12.1 Session Ledger（Working Log）`型 append-only 表會持續膨脹（單一 session row 動輒 2-4 KB），在重複 read 時造成 context 壓力。**v2.9.0+ planning doc 不再保留 Session ledger 表**，改採：

- **完成 PR / commit**：寫一份 `changelog.d/` 片段即足夠（git log 為事實 SSOT；發版時組裝進 `CHANGELOG.md`）
- **跨 session 進度追蹤**：用 §12.2 型 Live Tracker（mutate-only，不 append）
- **環境 trap / Lesson Learned**：直接落對應 playbook（不在 planning 中轉手）
- **session 內臨時筆記**：L3 `_*.md` working scratch

v2.9.0 起的 planning doc 都不帶 §12.1 表，原本掃這張表的膨脹檢查已無對象，#5021 移除。

### A7. Dissent / 反向觀點

L2 不落 repo 與 retention 門檻有可辯駁餘地（社群化專案 transparent governance 收益 / 單機 gitignored 風險 / 「跨 2 minor」門檻主觀性等）。完整反向論點與 v2.9.0 重新評估觸發條件見 `v2.8.0-planning-archive.md §12.6 Dissent`（archive 為 maintainer-local、gitignored；anchor slug `126-planning-artifact-policy-dissent-archived-2026-04-19`）。

## 安全紀律（Secret Hygiene，v2.8.1 #445 新增）

Secret leak 防線是 L0/L1/L2/L3 四層：L0 GitHub native push-protection（repo 設定，#470）／ L1 pre-commit hook `secrets-scan-staged`（本地，可被 `--no-verify` 繞）／ L2 server-side `secret-scan.yml`（GitHub 基礎設施上跑，**一定會跑、但目前不是 required check**——見下方安全紀律第 1 條）／ L3 release-time image digest verification（`scripts/ops/verify_release_digest.sh`）。完整守備邊界表、provider rotate cheat-sheet、incident 5-step response 全在 [`secret-leak-remediation-sop.md`](secret-leak-remediation-sop.md)。另起 container/k8s IaC SAST 四層（epic #448）：Layer 1（TRK-311）已上線——hadolint 引擎 + Vibe wrapper（`scripts/tools/lint/check_iac_vibe_rules.py`，hook `iac-sast-check`）掃全部 Dockerfile（HEALTHCHECK-or-rationale／禁過寬 COPY／`.dockerignore` baseline，error=BLOCK／warning=baseline），非阻擋 High findings 列管於 [`iac-lint-baseline.md`](iac-lint-baseline.md)。Layer 2（TRK-312）已上線——kube-linter 引擎 + wrapper `check_iac_helm.py`（hook `iac-helm-sast-check` manual stage；CI 獨立 job「Container SAST L2 (Helm)」）掃全部 Helm chart（Mode A 源碼掃 ALLOW_EMPTY/INSECURE + Mode B render-then-lint + `capabilities.add`），Critical 真擋無 escape、High 例外採**中央 EXEMPTIONS 註冊表**（非 in-chart 註解——`helm template` 剝註解，且集中式給 SecOps 單一稽核面）；trivy-config 因與 kube-linter 重疊而不採用。Layer 3（TRK-313）已上線——純 Vibe wrapper `check_helm_values_secrets.py`（hook `helm-values-secrets-check`，class (b) diff-only）抓 Helm values/secret templates 的硬編字面 secret（key 名像 secret 但值非空），白名單放行 `${VAR}`/`{{ .Values }}`/placeholder/ref，與 #445 trufflehog（高熵）互補不雙重 fire（scope 於 TRK-314 擴含 raw `k8s/`）。Layer 4（TRK-314）已上線——kube-linter 引擎 + wrapper `check_k8s_manifests.py`（hook `k8s-manifests-sast-check` manual stage；CI 併入「Container SAST (Helm L2 + raw k8s L4)」job）直掃 `k8s/` 42 個 raw manifest（不需 render，重用 L2 severity + 自有 `(path, check)` 中央 EXEMPTIONS），全 4 層共用的 Severity→Action SSOT 表 + branch-protection required-check checklist 同於 TRK-314 收斂於 [`iac-lint-baseline.md`](iac-lint-baseline.md)。4 層採 **hybrid policy（lint adoption，TRK-315 收斂）**：既有 open-source engine（hadolint／kube-linter）優先 + Vibe wrapper 疊上專案政策（severity／中央 exemption／scope），取代過去 DIY-only `check_*.py` 的 reactive whack-a-mole；**僅 greenfield 套用，不回頭遷移既有 ~50 支** DIY lint。統一 **Severity→Action**：Critical → BLOCK（required status check 擋 merge，無 escape）／ High → WARN + 中央 EXEMPTIONS 註冊表或 baseline 列管 ／ 其餘 INFO；全 4 層 consolidated baseline + SSOT 表 + branch-protection checklist 見 [`iac-lint-baseline.md`](iac-lint-baseline.md)。

1. **不得 `git commit --no-verify` 繞過 secret scan** — L1 可繞，但 L2 server-side **一定會跑**、會在 push 後對同一個 finding 亮紅燈。⚠️ **「一定會跑」不等於「會擋下 merge」**：`Scan for secrets (trufflehog → SARIF)` 目前**不在** main 的 required status checks 裡（2026-08-09 實查 19 個 context；[#1363](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1363) 與 [#1365](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1365) 都是帶著它紅燈被 merge 的），所以真正阻止 merge 的是人的判斷、不是機制。本條規則不因此放寬——**紅燈仍是 rotate-first 時鐘已經在走的訊號**——但別把「有這道 gate」當成安全保證（[#1364](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1364)）。`--no-verify` 只是把 leak 帶進本地 clone 多撐幾分鐘，SOP 的 rotate-first 時鐘已經在走。誤判（test fixture／known-fake string）的合法 escape 是 `.trufflehogignore`（repo root，path regex，L1 hook script 自行讀取）或 inline `# trufflehog:ignore`（行尾，trufflehog-native），**不是** `--no-verify`。
2. **Secret 推上 public repo → 立即進 SOP** — `secret-leak-remediation-sop.md` 鐵律 ASSUME COMPROMISE / ROTATE FIRST：先去 provider console revoke/rotate，洗 git history 是次要善後。任何 contributor 都有 unilateral 授權執行 rotate，不必等 approve。
3. **罰則** — `--no-verify` 繞過 secret scan 屬 process violation，須記入 incident post-mortem（SOP Step 5，blameless 但留痕）。重複發生 → 檢討是否將 L1 升格為更難繞過的機制（如 server-side `pull_request` 必跑 + 必過）。

## 歷史上最常被違反的四條

根據歷史 LL 與 pre-commit 攔截記錄，以下四條最容易被違反：

1. **#12 直推 main** — AI agent session 最容易犯的錯誤：改完直接 commit + push main，沒開 branch/PR。已有 pre-push hook 攔截
2. **#11 `sed -i` 在掛載路徑** — 尤其是跨 Windows → VM → Docker 層時，自動補 EOF 的行為不一致
3. **#4 CHANGELOG / CLAUDE.md 同步** — 小修改很容易忘記連動，被 pre-commit `md-yaml-drift-check` 擋下來
4. **#2 Hardcode Tenant ID** — 寫單元測試時最容易偷懶把 `db-a` 寫死在 fixture

## 版本歷史

| 版本 | 變更 |
|------|------|
| v2.6.0 | 從 `CLAUDE.md` 搬出，作為 11 條規範的 SSOT |
| v2.8.0 | 新增 §T 工具生命週期（A-5b scan_component_health archived opt-in）|
| v2.8.0 Phase .a | 新增 §P1 Commit trailer 紀律 + 對應 pre-push 攔截 hook（Trap #12 三層防禦的「規範層 + 攔截層」；該 hook 後因 `known-regressions.md` 撤除而移除）|
| v2.8.0 Phase .a | 新增 §A 產出物治理（L1/L2/L3 taxonomy + retention rule + §A6 v2.9.0+ Session Ledger 退場）：由 `v2.8.0-planning.md §12.6` 搬入 SSOT；compact-pressure 分析催生 §A6 退場政策 |
| v2.8.1 | 新增 §安全紀律（Secret Hygiene，#445 AC iv）：`--no-verify` 嚴禁政策 + L0/L1/L2/L3 四層防線指引。size cap 500→520（§安全紀律 為實質新內容，`--no-verify` ban 是無法 code-enforce 的純文字規則） |
