---
title: "IaC Lint Baseline — Container/k8s SAST residual findings"
tags: [internal, lint, security, iac, ci]
audience: [contributors, maintainers]
version: v2.9.0
lang: zh
---

# IaC Lint Baseline — Container/k8s SAST 殘留 findings

> 本文件登記 [epic #448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) Container/k8s IaC SAST 各層的**非阻擋（WARN / High）findings** + rationale + 預計修補時程。
>
> **為什麼需要 baseline 表**：SAST 嚴格度分兩級——**Critical → BLOCK PR**（必須 0）；**High / WARN → 不擋 merge，但須列管**（AC 7「任何 High 都需在 iac-lint-baseline.md 列入 + rationale」）。沒有 baseline 表，warning 會無限累積成無人看的雜訊；列管後每筆都有 owner 與退場條件。
>
> consolidated 全 4 層總帳見下節「Consolidated baseline（全 4 層總帳）」（[TRK-315](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/596) 收斂，epic [#448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) closure）。各層細節隨各層 PR 增補於下方分節。

## Severity → action 對照（Layer 1 採 BLOCK/WARN reduction）

| Wrapper action | 來源 | 行為 |
|---|---|---|
| **BLOCK** | hadolint `error` level、Vibe 規則 V0/V1/V2/V3/V4 違反 | 擋 commit / PR（須 0；epic AC 7 Critical=0 必須）|
| **WARN** | hadolint `warning` level | 須在登記表寫 rationale（High）；已登記不擋 merge，未登記擋（#3863） |
| **INFO** | hadolint `info` / `style` level | 僅 log，不列管 |

> 全 4 層共用的 Critical/High/Medium/Low → BLOCK/WARN/INFO 統一表已於 [TRK-314](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/595) 收斂 —— 見下節「統一 Severity → Action（全 4 層 SSOT）」；Layer 1 的 hadolint level → BLOCK/WARN reduction 是上表的特化。

## 統一 Severity → Action（全 4 層 SSOT，TRK-314 收斂）

本表是 epic #448 四層 SAST 共用的 severity → action 對照（AC 5）。各層 detector 把 finding 映到一個 severity tier，wrapper 依本表決定 action；escape 機制依層別不同（見最右欄）。

| Severity | Action | 來源（依層）| Escape 機制 |
|---|---|---|---|
| **Critical** | **BLOCK PR**（required check 擋 merge；epic AC 7 要求 Critical=0）| L1 Vibe V0–V4 / hadolint `error`；**L2 / L4** `privileged-container`·`privilege-escalation-container`·`host-network`·`host-pid`·`host-ipc`·`docker-sock`；L2 Mode A `ALLOW_EMPTY_*`/`INSECURE_*=true` | **無 escape**（必修） |
| **Secret 字面（L3）** | **BLOCK**（lint ship 在 0）| L3 key 名像 secret 但值為非空硬編字面 | `lint-exemptions.toml` 加一筆 `lint = "helm-values-secrets"`、`path`、`match`（該行裡在檔內唯一的一段字）、`reason`（格式見 `lint-policy.md` §5） |
| **High** | **WARN**（不擋 merge，但**須列管**於本文件 + rationale）| **L2 / L4** `run-as-non-root`·`no-read-only-root-fs`·`unset-cpu·memory-requirements`·`capabilities-add`（wrapper rule）；L1 hadolint `warning` | **L2 / L4**：中央 `EXEMPTIONS` registry（`check_iac_helm.py` / `check_k8s_manifests.py`）+ 本表 rationale，否則未登記 High → BLOCK；L1 hadolint warning：`_iac_warn_baseline.py` 的 `REGISTER` 登記 rationale，未登記或過期登記 → `--ci` 紅（#3863） |
| **Medium / Low** | **INFO**（僅 log，不列管）| 其餘所有 kube-linter check；hadolint `info`/`style` | n/a |

> **CVE image scan 不由本表管**（AC 5）：#448 的 IaC 四層**不動** release.yaml 既有的 trivy image-CVE scan（與本表的「IaC misconfig」是不同關注點）。⛔ **勘誤（#1337）**：這裡原本寫「維持 informational／不升為 BLOCK」，但那個掃描**本來就是阻擋的**——五個 release job 全設 `exit-code: 1` 且無 `continue-on-error`，可修的 HIGH/CRITICAL 會讓 release job 紅。#1337 當時的但書是它跑在 **post-push**（image 已進 registry、擋的只是 release job 變綠）；⛔ 自 [#1278](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1278) 起不再成立：各 job 先推候選 tag、掃該 digest，通過後才把正式 tag 指到同一個 digest，並在那之後才簽章／SBOM／`helm push`／GitHub Release——掃描紅燈現在真的攔下發布。
>
> **CVE 豁免的單一來源**（[#3870](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3870)）：映像 CVE 的豁免**不進本表**，自建映像一律寫在該映像自己的 `components/<image>/.trivyignore.yaml`（目前只有 da-tools 內含的 amtool；recipe-preview 的 promtool 登記簿在 [#4702](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4702) 唯一一筆清掉後移除）；第三方映像沒有 `components/` 目錄，寫在 `.github/trivy-waivers/<nightly matrix name>/.trivyignore.yaml`（目前只有 mariadb 內含的 gosu，[#1243](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1243)）。兩種位置都以上一層目錄名當擁有者，必須等於 nightly matrix 的 name；第三方那份由 nightly 的逐平台掃描工具（`scan_image_platforms.py`，[#4657](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4657)）依 name 取用，workflow 不另外指定。被豁免的項目不會從報告消失：nightly 的摘要會逐映像列出豁免筆數與最早到期日。交付映像桶（scan-delivered）不收任何豁免。每筆必填 `id`／`statement`／`justification`／真實的 `expired_at`，`paths:` 必須恰好是那個上游 binary 的路徑（缺少、寫成 glob 或多列一條，同一個 id 出現在自家 binary 也會被放行），到期日最遠半年、不准純文字 `.trivyignore`，由 `tests/ops/test_nightly_scan_matrix_drift.py::test_every_waiver_entry_has_expiry_and_justification` 對所有 workflow 一起檢查；release 掃描只准讀它所掃那個映像的豁免檔，且掃描「擋得住」的形狀（exit-code、severity、`if:`／`continue-on-error`、`TRIVY_*` env）由 `tests/ops/test_release_scan_before_publish.py` 守。什麼算 finding（`severity`、`ignore-unfixed`）三個掃描共用 `tests/_trivy_contract.py`。

### Branch protection required checks（AC 5，**owner action**）

Critical → BLOCK 的最後一哩是 GitHub branch protection 的 required status checks：CI job 紅 → PR 無法 merge。改 branch protection 是 owner 的人工操作。

⛔ **必要檢查的清單只寫在 [`.github/required-checks.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/required-checks.yaml)**，本節不再列舉。與 IaC SAST 相關的兩項是 `Lint`（含 L1 `iac-sast-check`、L3 `helm-values-secrets-check`）與 `Container SAST (Helm L2 + raw k8s L4)`（L2＋L4 kube-linter）。該檔與 workflow 的一致性由 `tests/ops/test_required_checks_ssot.py` 守，與 GitHub 實際設定的一致性由 `.github/workflows/required-checks-drift.yml` 守；新增或改名的順序寫在該檔檔頭。

必要檢查擋的是 PR；**合併後的 main 壞了**由 `.github/workflows/main-red-detector.yml` 通報（[#3922](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3922)）：回報必要檢查的 workflow 在 main 上失敗時開票、全部恢復時關票。什麼算失敗、何時留言、何時關票、哪張票才算、結束碼，都只寫在 `scripts/ops/main_red_report.py` 的 docstring；被監看的清單由 `tests/ops/test_main_red_report.py` 釘在「回報 `required-checks.yaml` 任一項的 workflow」這個集合上。⚠️ `workflow_run` 的 workflow 只從**預設分支上的那份檔案**執行，所以新增或修改它的 PR 驗不到它自己（觸發它的 run 可以來自任何分支；把範圍限在 main 的是這支 workflow 的 `branches: [main]` 與腳本對 event／head_branch 的檢查）。合入後用 `workflow_dispatch` 手動驗，輸出怎麼解讀寫在該 workflow 的檔頭。

## Consolidated baseline（全 4 層總帳，TRK-315 — epic #448 closure）

epic #448 的 hybrid policy：**既有 open-source engine 優先 + Vibe wrapper 疊專案政策**（severity / 中央 exemption / scope），取代 DIY-only `check_*.py` 的 reactive whack-a-mole（**僅 greenfield 套用**，不回頭遷移既有 ~50 支）。規範同步於 [`dev-rules.md` §安全紀律](dev-rules.md) + `CLAUDE.md`。

**總帳（against `main` HEAD，2026-06-28）—— AC 7：0 Critical（必須）達成 ✅**：

| Layer | 工具 | engine | scope | Critical | baseline-High | INFO |
|---|---|---|---|---:|---:|---:|
| L1 Dockerfile（TRK-311）| `check_iac_vibe_rules.py` | hadolint | 全部 Dockerfile（`--list`）| **0** | 見 Layer 1 產生表 | 不列管 |
| L2 Helm template（TRK-312）| `check_iac_helm.py` | kube-linter | 9 chart | **0** | 4 | 3 |
| L3 values/manifest secret-shape（TRK-313）| `check_helm_values_secrets.py` | —（純 Vibe，無對應 engine）| 111 檔 | **0** | 0 | 0 |
| L4 raw k8s manifest（TRK-314）| `check_k8s_manifests.py` | kube-linter | 42 manifest | **0** | 0 | 0 |
| **總計** | | | | **0** ✅ | L2 4（見 Layer 2 分節）＋ L1 產生表 | — |

baseline-High **全數**有 rationale + 退場/修補欄（見各層分節表），其中 L2 `tenant-api` 為架構事實（git workdir 需可寫；原本 L4 也有同一筆，#1594 刪除 raw manifest 後退場）；L2 mariadb×1（`no-read-only-root-fs`；`run-as-non-root` 已於 #1018 解除）+ vector×2（root log-collector）為架構必需。L1 的筆數與內容不在這裡手抄：見 Layer 1 的產生表，每筆都必須有登記的 rationale（#3863）。**0 Critical** 由 branch-protection required checks（`Lint` + `Container SAST (Helm L2 + raw k8s L4)`）真擋 merge。

> **Critical → BLOCK 已真正上鎖**（非裝飾）：`Lint` 與 `Container SAST (Helm L2 + raw k8s L4)` 是必要檢查，以 [`.github/required-checks.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/required-checks.yaml) 為準；與 GitHub 實際設定是否一致由 `required-checks-drift.yml` 每日比對。

## Layer 1 — Dockerfile（TRK-311，hadolint + Vibe wrapper）

跑法：`python3 scripts/tools/lint/check_iac_vibe_rules.py`（CI hook `iac-sast-check`）；重寫下方產生表：加 `--write-baseline`。

hadolint `warning` 不擋 merge，但每一筆都要有登記的 rationale（[#3863](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3863)）：

- **登記在哪**：`scripts/tools/lint/_iac_warn_baseline.py` 的 `REGISTER`，以（Dockerfile 路徑, 規則碼）為鍵，**不含行號**——行號移動不影響登記。每筆寫說明、rationale、退場條件。
- **表格怎麼來**：下方產生區塊由 `check_iac_vibe_rules.py --write-baseline` 依本次 hadolint 輸出 join `REGISTER` 寫入，不要手改。行號以工具輸出為準（`python3 scripts/tools/lint/check_iac_vibe_rules.py`），表上只記每個（檔案, 規則碼）的筆數。
- **什麼會紅**：`--ci`（hook `iac-sast-check`，CI `Lint` job）在三種情況回 1——有 WARN 沒有登記（未登記）、登記的（檔案, 規則碼）已不再出現（過期登記）、產生區塊與工具輸出不一致（漂移）。這三種不能用 `lint-exemptions.toml` 豁免：修法就是寫理由、刪登記或重新產生。已登記的 WARN 照舊不擋。
- **INFO**（hadolint `info`／`style`）不列管，跑工具即可看到。

**DL3018 政策（apk 不 pin 版本）**：平台刻意採 `apk add --no-cache` + 月度 rebuild + Trivy CRITICAL/HIGH gate，而非脆弱的 Alpine 版本 pin（Alpine repo 很快丟棄舊版本，pin 會把 build 變硬中斷）。下表 DL3018 各列的 rationale 只補該映像為什麼需要那些套件。

<!-- BEGIN GENERATED: iac-l1-warn-baseline -->
| # | Dockerfile | Code | 筆數 | 說明 | Rationale | 退場 / 修補 |
|---:|---|---|---:|---|---|---|
| 1 | `components/da-tools/app/Dockerfile` | DL3018 | 1 | runtime `apk add --no-cache git` 未 pin | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。issue 1444：`da-tools init` 產出的 GitLab pipeline 在這個映像**裡面**跑 blast-radius job，要用 git 讀 MR 的 base commit；映像以 nonroot 執行，job 裡沒辦法 `apk add`，只能裝進映像。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
| 2 | `components/tenant-api/Dockerfile` | DL3018 | 1 | `apk add --no-cache git ca-certificates tzdata` 未 pin | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。git：tenant-api 的 gitops writer 要 shell out 到 git（同 Layer 2 `EXEMPTIONS` 的 tenant-api 列）。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
| 3 | `helm/federation-gateway/audit-sidecar/Dockerfile` | DL3018 | 1 | runtime `apk add --no-cache logrotate` 未 pin | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
| 4 | `try-local/generator/Dockerfile` | DL3018 | 1 | runtime `apk add --no-cache git` 未 pin（try-local demo stack 專用映像，#2903） | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。該行上方的註解即援引此政策。generator-service 用 git 讀 `--repo` 與請求的 base commit（`scripts/tools/ops/generator_service.py` 的 `--git` 旗標，#4035）；映像以 nonroot（uid 10001）執行，不能在執行期 `apk add`。nightly image scan 有掃這個映像。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
<!-- END GENERATED: iac-l1-warn-baseline -->

**已退場（#1278 D1）**：`audit-sidecar/Dockerfile` build stage 的 **DL3018**（`apk add --no-cache git`，只為 clone mtail 的 pinned commit）——metrics sidecar 改用上游 Vector 後這個映像不再編譯任何東西，build stage 整段拿掉，所以是**消失**而非豁免。

**已退場（#2338）**：`components/da-tools/app/Dockerfile` 與 `components/recipe-preview/Dockerfile` 的 **DL3013**（`pip install --upgrade pip` 未 pin）——兩個映像改為裝完相依後移除 pip，不再有 `--upgrade pip` 那一段。本表直到 #1278 D1 重新對帳前仍列著這兩筆，行號也已漂移（tenant-api `:53`→`:56`、da-tools `:32`→`:38`、projection-gate `:24`→`:25`）。

**已退場（#1337）**：`audit-sidecar/Dockerfile:22` 的 **DL4006**（`echo "<sha>  file" | sha256sum -c -` 的 pipe 未設 `-o pipefail`）。原列管寫的退場條件是「留待 sidecar Dockerfile 下次動到時順手」——本次改建置方式（預編 binary → 自 pinned commit 編譯）把整個 pipe 拿掉了，供應鏈把關由 tarball SHA-256 換成更強的 commit pin，所以這一筆是**消失**而非豁免。

**已改由工具產生（#3863）**：本表原為手寫，#3863 時與 hadolint v2.12.0 輸出對帳已漂移——工具報 5 筆 DL3018，手寫表只有 4 筆、其中 3 筆行號過期，且漏了 `try-local/generator/Dockerfile`。改成產生區塊＋登記表後，這類漂移由 `--ci` 擋下。

## 引擎缺席或沒跑成：一律 rc 2（#3611）

L1／L2／L4 與 pint 都經 `scripts/tools/_lib_engine.py` 定位並執行引擎。只有引擎的輸出**證明**它真的檢查了輸入，才算有結論：hadolint 印出 JSON 陣列且金絲雀以登記的等級出現（見下方 #3643 一節）、helm 算繪出非空內容、kube-linter 印出含 `Reports`／`Summary` 的報告、pint 的日誌有 `entries=N`。

引擎不在、起不來、逾時，或輸出不符上述證明（例如 docker daemon 沒開、kube-linter 找不到任何 object），結束碼一律是 **2**（沒得到結論），**帶不帶 `--ci` 都一樣**。`--ci` 只決定有發現時要不要回 1。

要跳過某個 hook，用 pre-commit 自己的 `SKIP=<hook id>`。畫面上會顯示 Skipped，不會顯示 Passed。

哪些呼叫點還沒經過 `_lib_engine`，由 `tests/shared/test_engine_call_sites.py` 從 AST 算出來，清單只准縮小。它只讀得懂直接呼叫 `subprocess.<run|Popen|…>(...)` 這一種啟動行程的寫法，所以受管範圍內以常見寫法參照其他「能啟動行程的函式」都會擋下（#4638）：別的 `subprocess` 函式、`os`／`posix` 的 `system`／`popen`／`exec*`／`spawn*`、`asyncio.create_subprocess_*` 與 `asyncio.subprocess`、`pty.spawn`，呼叫、按名稱匯入、當成值傳遞都算，模組改名或星號匯入也算。刻意保留的注入點列在該檔的 `LAUNCH_SEAMS`，寫明次數與理由；所在模組裡傳給任何呼叫的 argv 字面串列，開頭的 binary 都要分類。仍看不到的寫法（`__import__`、`os.__dict__`、函式的 `__call__` 等）列在該檔的 Known blind spots。

### hadolint 的等級設定：登記表＋同次金絲雀（#3643）

hadolint 遇到解析不了的設定檔會丟掉整份設定、照預設等級跑完並回 0；鍵拼錯、規則碼不存在時連訊息都沒有。`HADOLINT_*` 環境變數會壓過命令列旗標，Dockerfile 裡一行 `# hadolint ignore=` 就能讓發現消失。這些情況的輸出都是格式正確的 JSON 陣列，所以「有跑」不代表「照 repo 的等級跑」。

- **唯一來源**：等級與受信任 registry 登記在 `check_iac_vibe_rules.py` 的 `HADOLINT_RULES`／`HADOLINT_TRUSTED_REGISTRIES`，wrapper 由它產生 `--error`／`--warning`／`--trusted-registry` 旗標。repo 沒有 `.hadolint.yaml`，放回一個也不會被讀。
- **隔離**：wrapper 給 hadolint 一個內容為 `{}` 的設定檔（擋掉自動探索）、清掉所有 `HADOLINT_*` 環境變數，並一律加 `--disable-ignore-pragma`。⚠️ 因此 `# hadolint ignore=` 不是豁免管道；指向 Dockerfile 某一行的合法例外寫進 `lint-exemptions.toml`（`lint = "iac-vibe-rules"`，`match` 是該行原始碼的片段，見 `lint-policy.md` §5；#4887）。
- **旗標關不掉的指令由 wrapper 擋（V4）**：`--disable-ignore-pragma` 只管 `ignore=`。`# hadolint shell=<x>` 仍會讓 hadolint 對後面的 RUN 跳過 ShellCheck（error 級的 SC 發現消失），heredoc RUN 裡以 `shellcheck` 開頭的註解（含 `disable=`）會被 ShellCheck 當成自己的指令，hadolint v2.12.0 都沒有旗標可關。wrapper 把這兩類註解判成 BLOCK（`[V4 lint-directive]`），比對的拼法比 hadolint 實際接受的寬。映像的 shell 真的不同時用 `SHELL [...]` 指令；它與 heredoc 的 `#!` 行改變的是映像實際執行的內容，不擋。
- **同次證明**：每次執行都從 stdin 多送一份金絲雀 Dockerfile。登記表每一列都附一行會觸發該規則的指令，回來的 JSON 必須在 `-` 上以登記的等級各出現恰好一次。金絲雀裡有一個不受信任的 `FROM`，每個受信任 registry 也各有一個 `FROM`，所以 DL3026 恰好一次就代表 registry 有被套用；比對只讀規則碼與等級，不讀行號。不符就是沒有結論，rc 2。金絲雀的發現不計入結果。
- **哪一列證明什麼**：等級與 hadolint 預設不同的列（DL3007）才是「等級旗標有被套用」的證據；等級等於預設的列（DL3018）只證明規則還會觸發。DL3026 證明的是受信任 registry 有被套用。登記表在 import 時就要求至少有一列非預設等級。

- **真引擎的測試在哪裡跑**：上述性質（金絲雀、環境變數、pragma、設定檔、V4 的拼法）由 `tests/lint/test_check_iac_vibe_rules.py` 對釘版 hadolint 實測，沒有 hadolint 時會 skip。CI 的 `Python Tests` 沒有 hadolint，所以 `Lint` job 在裝完釘版 hadolint 後另跑這個檔，並設 `VIBE_REQUIRE_HADOLINT=1`：找不到 hadolint 就失敗，不是 skip。remote session（`CLAUDE_CODE_REMOTE=true`）走同一個判定。hadolint 升版後多接受一種 pragma 拼法，會在這一步轉紅。

⚠️ 直接下 `hadolint <Dockerfile>` 套用的是 hadolint 的預設等級，不是 repo 的設定。手動檢查請執行 `python3 scripts/tools/lint/check_iac_vibe_rules.py`。

## Layer 2 — Helm template（TRK-312，kube-linter + Vibe wrapper）

跑法：`python3 scripts/tools/lint/check_iac_helm.py`（CI job「Container SAST L2 (Helm)」；本地 on-demand：`pre-commit run iac-helm-sast-check --hook-stage manual --all-files`）。引擎：**單一 kube-linter**（render-then-lint；render 集合由 `render_variants()` 決定＝chart 預設值＋各 `values-*.yaml`＋`RENDER_EXTRA_SHAPES` 列出的其他部署形狀，例如 tenant-api 的 PR 模式，#4734；`ci/` 不在內；每次 render 都以 `RENDER_BASE_VALUES` 的 render 基準檔當第一個 `-f`，其餘 lint 與 `tests/helm` 共用同一份，#4735）+ Mode A 源碼掃描 + wrapper `capabilities.add` 規則。**trivy-config 不採用**（與 kube-linter 對 K8s misconfig 高度重疊、雙引擎會 desync；trivy 仍是既有的 image-CVE scan，不同關注點——**且它在 release 是阻擋的**，見上方 AC 5 勘誤）。

**例外採中央註冊表**（`check_iac_helm.py` 的 `EXEMPTIONS` dict，非 in-chart 註解——`helm template` 會剝掉註解，且集中式給 SecOps 單一稽核面）鍵是 `(chart, check)`（整個 chart）或 `(chart, check, container)`（只豁免 kube-linter 訊息點名的那個容器；#4734 起 tenant-api 用這種）。同一次 render 裡，不同容器犯同一項檢查各算一筆 finding。**沒用到的登記也擋**（[#4941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4941)）：某 chart 的每個 render 都跑完 lint、卻沒有任何 finding 用到某筆登記，或登記指名的 chart 已不存在，該筆即為過期登記、BLOCK——修法是刪掉它，否則下一次回歸會被它悄悄放行。有 render 或 lint 失敗的 chart 不判過期（沒跑完不等於沒命中）。

**Baseline 截至 2026-05-23**：9 個 chart × values variants，**0 Critical** ✅ / 5 baseline-High（中央豁免）/ 3 INFO。

> **變更（#1018 PSS）**：`mariadb-instance:run-as-non-root`（原 #1）已由 chart 0.1.2 加固解除——pod-level `runAsNonRoot: true` + `runAsUser/Group: 999`（官方 image 的 `mysql` uid，對齊既有 `fsGroup: 999`；顯式 uid 是必要的——mariadb image 預設 root 起 entrypoint、mysqld-exporter image 是非數字 `USER nobody`，兩者 kubelet 都驗不了）。EXEMPTIONS key 已移除——回歸重現該 finding 即 BLOCK。餘 baseline-High 4 筆。

| # | Chart:check | severity | Rationale（= EXEMPTIONS 登記） | 退場 / 修補 |
|---|---|---|---|---|
| ~~1~~ | ~~`mariadb-instance:run-as-non-root`~~ | ~~High~~ | **已解除（#1018）**：pod runAsNonRoot + runAsUser/Group 999 | 已除籍；回歸即 BLOCK |
| 2 | `mariadb-instance:no-read-only-root-fs` | High | mariadb-server 需可寫 `/var/lib/mysql` data dir | 需先盤點 `/run/mysqld`／`/tmp` 的 emptyDir 掛載才可解；保留 |
| 3 | `tenant-api:no-read-only-root-fs:tenant-api`（只豁免 `tenant-api` 容器，#4734） | High | tenant-api gitops writer shells out to git，需可寫工作區 | **修補候選**：把 git workdir 移到 writable volume + readOnlyRootFilesystem:true。同 chart 的 `git-clone`、`git-gc-off` 不在豁免內，掉了唯讀 root fs 即 BLOCK |
| 4 | `vector:run-as-non-root` | High | log-collector DaemonSet 需 root 讀 `/var/log/pods` host log | 架構事實；保留（#1018 起以專屬 `vector` ns PSS privileged carve-out 圍堵爆炸半徑） |
| 5 | `vector:capabilities-add` | High | `DAC_READ_SEARCH` — 讀其他 UID 擁有的 host log（配 root 需求） | 架構事實；保留（同 #4 carve-out） |

INFO（不列管）：`federation-gateway` / `federation-proxy` / `threshold-exporter` 的 `pdb-unhealthy-pod-eviction-policy`（PDB best-practice，非急；可於 PDB 補 `unhealthyPodEvictionPolicy: AlwaysAllow`）。

**附帶修復（L2 catch）**：`helm/da-portal/.helmignore` 用了 Helm 不支援的 `**/` glob（`**/README.md`），導致 `helm template` / `helm install` 直接中止（helm 3 + 4 皆然）——da-portal chart 原本無法 render，CI 也沒任何地方 render 它故長期未爆。已改為 bare `README.md`（任意深度仍 match）。

> **嚴重度門檻**：Critical（`privileged-container` / `privilege-escalation-container` / `host-network` / `host-pid` / `host-ipc` / `docker-sock`）→ BLOCK 無 escape；High（`run-as-non-root` / `no-read-only-root-fs` / `unset-cpu·memory-requirements` / wrapper `capabilities-add`）→ 須登記 EXEMPTIONS 才豁免，否則 BLOCK；其餘 kube-linter check → INFO。

## Layer 3 — Helm values secret-shape（TRK-313，純 Vibe wrapper）

跑法：`python3 scripts/tools/lint/check_helm_values_secrets.py`（hook `helm-values-secrets-check`，default stage，diff-only；`--full-scan` 做週期 audit）。**無 open-source engine**——YAML-shape 檢查 kube-linter/trivy 無對應。

抓「key 名像 secret（`password`/`token`/`apiKey`/`secret`/`clientSecret`…）但值是非空字面字串」。class (b)（negative pattern + false-positive escape），diff-only；合法例外寫進 `lint-exemptions.toml`（`lint-policy.md` §5）。

**與 [#445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/445) trufflehog 互補不衝突**：trufflehog 抓**高熵值**；本 lint 抓 **YAML shape**（連低熵 `password: hunter2` 都抓，那是 entropy detector 漏的）。兩者不雙重 fire——本 lint **ship 在 0**（所有現存 match 皆白名單），只對**新**硬編字面才響。

**白名單（合法、非硬編 secret）**：空值 `""` / `${VAR}` 環境插值 / `{{ .Values.* }}` template ref / placeholder（`<changeme>`/`REPLACE_WITH_*`/`PLACEHOLDER`/`YOUR_*`）/ bool / numeric / Go-duration（`4h`/`30s`，給 `tokenTTL` 類）/ `valueFrom`·`secretKeyRef`。**Key-allowlist**（名含 secret 但為 ref/flag）：`createSecret`/`secretName`/`existingSecret`/`secretRef`/`secretKeyRef`/`secretKey`/`tokenTTL`。

**Scope（self + Gemini 對抗式 review 後擴大;TRK-314 再納 raw k8s/）**：`helm/*/values*.yaml` + `helm/values*.yaml`（top-level overlay）+ `helm/*/templates/*.yaml`（**所有 template,含 ConfigMap** —— secret 誤置於 ConfigMap 是最常見外洩;key-name 語意掃描適用所有 manifest）+ `k8s/**/*.yaml`（**raw manifest**;secret-shape 檢查 manifest-agnostic,raw Secret 否則無任何一層掃低熵硬編 —— L4 kube-linter 無對應 check、#445 trufflehog 漏低熵）。key match 採 **endswith**（holder 結尾是 secret 字;`passwordPolicy`/`tokenTTL` 等 config 不誤報）；白名單另含 **YAML alias/anchor**（`*x`/`&x`）。**已知限制（accepted residual risk）**：line-based KEY:VALUE 掃描不解析 YAML AST,故 block scalar（`key: |`/`>`）與 list item（`- "literal"`）內的硬編值**不掃**,交 #445 trufflehog 高熵捕捉。

**Baseline 截至 2026-05-24（TRK-314 更新）**：scope **111 檔**（69 helm + 42 raw k8s）,**0 findings** ✅。現存全為白名單命中（mariadb `rootPassword: ""`、oauth2proxy `REPLACE_WITH_*`、`{{ .Values.* | quote }}`、`${SPLUNK_TOKEN}` 註解、`secretKey: *.pem` ref、`tokenTTL: 4h` duration 等）。**附帶修復**：擴 scope 到 k8s/ 時，唯一命中是 `k8s/03-monitoring/secret-grafana.yaml` 的 `admin-password: admin`（committed 弱憑證、可 `kubectl apply` 直接上線;trufflehog 因低熵漏抓）—— 已改為 `REPLACE_WITH_STRONG_PASSWORD` placeholder，對齊同 repo 的 `secret-oauth2proxy.yaml`（修真陽性而非消音;ship 在 0 且零白名單）。

## Layer 4 — k8s raw manifest（TRK-314，kube-linter + Vibe wrapper）

跑法：`python3 scripts/tools/lint/check_k8s_manifests.py [--ci]`（hook `k8s-manifests-sast-check`，**manual stage**，需 engine——帶不帶 `--ci` 都一樣，見下方「引擎缺席」;CI 在「Container SAST (Helm L2 + raw k8s L4)」job hard-gate）。引擎：**與 L2 同一個 kube-linter**，但直接掃 raw manifest tree —— 不需 helm render（檔案已是 concrete k8s objects）。重用 L2 的 severity 分類（`classify_check`/`CRITICAL_CHECKS`/`HIGH_CHECKS`）與 `.kube-linter.yaml` config。

> **ticket premise 已過時（pre-flight grep 修正）**：原 ticket 假設「repo 無 raw manifest → stub」，實際 `k8s/` 有 **42 個**真 manifest（prometheus / grafana / alertmanager Deployment、tenant-api Deployment、CronJob、ConfigMap、RBAC、NetworkPolicy、raw Secret）。故 Layer 4 是**真層**，非 stub。

**例外採中央註冊表**（`check_k8s_manifests.py` 的 `EXEMPTIONS` dict，key 為 `(repo-relative path, check)` —— raw manifest 以**檔案**為稽核單位，不像 L2 以 chart 為單位）。CRITICAL 永不可豁免（同 L2）。**無 Mode A**：L2 的 `ALLOW_EMPTY`/`INSECURE_*` regex 會誤報 raw manifest 的合法 key（如 Prometheus scrape `insecure_skip_verify: true`，已實測命中），且 raw manifest 無 `{{ if }}` 分支需 pre-render 掃描，故 kube-linter pass 即 L4 全部;raw Secret 的硬編字面值由 **L3**（scope 已含 k8s/）負責。

**Baseline 截至 2026-05-24**：scope **42 manifest**，**0 Critical** ✅ / 1 baseline-High（中央豁免;原始 2 findings，tenant-api 的 2 個 container 同 `(path, check)` 去重為 1）/ 0 INFO。

> **變更（TRK-314 follow-up，PR #600 後續）**：maintenance-scheduler CronJob 原列 2 筆 FIX CANDIDATE（`run-as-non-root` / `no-read-only-root-fs`），已加固 securityContext 解除（pod `runAsNonRoot:true`/`runAsUser:65534`/`seccompProfile:RuntimeDefault` + container `readOnlyRootFilesystem:true`/`allowPrivilegeEscalation:false`/`capabilities.drop:[ALL]` + `/tmp` emptyDir + `PYTHONDONTWRITEBYTECODE=1`）。已 runtime-test：用發行 image 在 `--read-only --tmpfs /tmp --user 65534` 下跑 maintenance-scheduler，report-only 模式 exit 0、HTTP 路徑僅見連線錯誤（無 EROFS）。EXEMPTIONS 兩筆 key 已移除。（該 CronJob 之後隨 [#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639) 整個移除：週期維護窗改由 exporter 判斷。）

> **變更（#1594）**：唯一一筆 baseline-High（tenant-api raw Deployment 的 `no-read-only-root-fs`）隨 raw tenant-api manifest 目錄一起刪除而退場——`helm/tenant-api` 成為 tenant-api 唯一部署來源，同一架構事實改由 L2 #3 列管。`EXEMPTIONS` 現為空：raw manifest 再出現任何 High 一律 BLOCK，要豁免須重新登記。scope 計數（42）是 2026-05-24 的量測，未隨本次重量。

| # | Path:check | severity | Rationale（= EXEMPTIONS 登記） | 退場 / 修補 |
|---|---|---|---|---|
| — | （無） | | | |

> **與其他層的關係**：L4 抓 raw manifest 的 **container misconfig**（kube-linter）;raw Secret 的**硬編字面**由 L3 抓（scope 含 k8s/）;**高熵值**由 #445 trufflehog 抓 —— 三者互補不雙重 fire（kube-linter 無 hardcoded-secret-value check）。

### L4 native 規則：PSS namespace labels（#1018，informational）

`check_k8s_manifests.py` 內建一條**非 kube-linter** 規則（PyYAML parse、非 grep）：`k8s/` 下所有 `kind: Namespace` 必帶 `pod-security.kubernetes.io/warn` + `pod-security.kubernetes.io/audit` 兩個 label，值 ∈ {privileged, baseline, restricted}；`enforce` **選配**（phased rollout —— flip 是 soak 後的 follow-up PR），但出現就驗值。

- **Severity → action：WARN（informational），永不 BLOCK** —— soak 階段紀律，不回溯攔在飛 PR；enforce flip 回合再議是否升級（見 [`pss-enforcement-runbook.md`](pss-enforcement-runbook.md) §3）。
- **Fail-visible**：PyYAML 缺席或單檔 parse 失敗 → 顯式 WARN 註記、絕不靜默跳過（CI SAST job 已加 pyyaml install step；hook venv 帶 `additional_dependencies: pyyaml`）；規則 engine-independent，kube-linter 不在也照跑。
- 陽性 canary 釘在 `tests/lint/test_check_k8s_manifests.py`（`TestPssLabelRule`：doc-level + file-level 兩層 canary + 全 repo live baseline = 0 findings + WARN-never-BLOCK 契約測試）。
- 定位：`AdmissionConfiguration` cluster-default 的 repo 端替代防線（managed cluster 碰不到 apiserver flags）—— 新 ns manifest 忘掛 label 進不了 review 而不自知。

## Cross-namespace service-URL consistency（#1004，純 Vibe wrapper — 4 層 SAST 的相鄰一致性檢查，非其中一層）

跑法：`python3 scripts/tools/lint/check_cross_ns_url_consistency.py [--ci]`（hook `cross-ns-url-check`，default stage — 靜態掃描 <2s；CI 在 Lint job unfiltered 跑 `--all-files`）。**無 open-source engine** —— 「服務 X 的 URL 必須 pin canonical namespace Y」是跨檔案的語意規則，kube-linter 無法表達（`.kube-linter.yaml` 僅內建 checks，已驗證），依 hybrid policy 走 Vibe wrapper（同 L3 類）。

**Policy ／ Data 分離（#1004 Option D）**：governed service→namespace 映射、`chart_context_ns` deploy-contract 皆為 **DATA**，外置於 `scripts/tools/lint/cross_ns_url_lint.config.yaml`（與 lint 同目錄，故落在所有 scan glob 之外 —— lint 不會掃到自己的資料）。**非 Python contributor 改 YAML、不動 `.py`**（`.py` 只留 logic：regex／scan／verdict）。**Fail-closed（安全控制）**：config 缺檔、YAML 壞、或 schema 不合（缺頂層 key、多了不認得的頂層 key、型別錯等；#4941 起仍留著 `exemptions` 也算）→ 印錯到 stderr + **exit 2（caller-error）**，**絕不 silent pass**。config 於 import 時載入，`--config <path>` 可覆寫（測試用）。

**Canonical namespaces（#1004 裁定）**：`tenant-api` → 專屬 `tenant-api` ns（raw v2.4.0 原始意圖 + GHSA 隔離）；`recipe-preview` → `monitoring` ns。（#1018 補：`helm/vector` 的 `chart_context_ns` deploy-contract 改為專屬 `vector` ns —— PSS privileged carve-out；vector 非 governed service，僅 deploy contract 更新。）

兩條規則（PARSE YAML string scalars，非 grep —— 註解永不誤報）：

- **R1 wrong-namespace FQDN**：scalar 含 `<svc>.<ns>.svc[.cluster.local]` 而 ns ≠ canonical → violation（context-free，錯的 FQDN 到處都錯）。
- **R2 bare-name cross-ns**：URL 形 bare host（`http(s)://<svc>[:port]` / `<svc>:<port>`）出現在非 canonical ns context（chart deploy contract / doc `metadata.namespace`；context 未知 → 保守 violation）。bare name 在 canonical ns 內是合法同-ns DNS。

**Scope**：`helm/*/values*.yaml`（context = `CHART_CONTEXT_NS` deploy contract）+ `k8s/**/*.yaml`（context = 各 doc `metadata.namespace`）+ `components/da-portal/nginx.conf`（context = monitoring）+ `try-local/docker-compose.yaml`（**僅 R1** —— compose 單一 network 內 bare name 本來就可解析）。**不掃**（deliberate）：純 bare name 無 scheme/port（`name:`/label/chart 名非 host）、host+port 拆兩個 YAML key、helm templates 與 docs prose（values 是 URL SSOT）。

**Severity → action**：violation → **BLOCK**（經 required check `Lint`；同 L1/L3 路徑）。例外寫進 `lint-exemptions.toml`（`lint = "cross-ns-url"`，`match` 是違規字串在該檔中唯一的一段；暫時性的例外以 `tracking` 指向負責拿掉它的開著的票，格式見 `lint-policy.md` §5；#4941），命中降為 INFO 不擋；沒用到的條目算違規。

**Baseline 截至 2026-07-05**：**0 violations** ✅ / 1 registered exemption（INFO）：

| # | Path : hit | Rationale（= `lint-exemptions.toml` 條目） | 退場 / 修補 |
|---|---|---|---|
| 1 | `try-local/docker-compose.yaml` : alias `tenant-api.monitoring.svc.cluster.local` | legacy compose network alias —— da-portal service pin 的已發行 v2.8.0 portal image 內建 nginx.conf 仍指向 pre-#1004 FQDN；拿掉 alias 會讓 try-local 在 nginx 啟動時掛掉（`host not found in upstream`） | PORTAL_TAG 預設升到 #1004 之後 build 的 portal image 時移除（[#4959](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4959)） |

## GHA workflow lint（actionlint，#1021 follow-up — 4 層 SAST 的相鄰檢查，非其中一層）

跑法：`pre-commit run actionlint --all-files`（hook 來自 upstream remote repo [rhysd/actionlint](https://github.com/rhysd/actionlint) pin `v1.7.12`，`language: golang` —— host/CI 用 Go toolchain 現地 build，非 vendored binary；CI 在 `ci.yml` Lint job 點名呼叫）。**hybrid policy：純 OSS engine、無 Vibe wrapper** —— 首掃全 34 workflow 0 findings（zero-baseline），無 severity mapping／exemption registry 需求；若未來 findings 出現且不能即修，才照 class-(b) diff-only ratchet 慣例補 wrapper。

**守備範圍**：workflow 語法／type／deprecated-syntax／action input 檢查 + **untrusted-input rule**（raw `${{ github.event.pull_request.title/body/head_ref/... }}` 拼進 `run:` → BLOCK；canary 實證 exit 1，即 [#1021](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1021) commitlint PR-title injection class 從此機械攔截）。

**已知不涵蓋（負空間）**：privileged-only context（`github.event.pull_request.base.ref`／`github.base_ref`／PR number／commit SHA／run id／tag 名）不在 actionlint untrusted 清單——raw 拼進 `run:` 不會被擋（實證：base-ref splice 檔在修復前掃過全綠）。此 class 已於 2026-07-05 以一次性 sweep 收零：**YAML parse 全 34 檔 `run:` blocks（非 grep），raw `${{ github.event.* }}`／`github.base_ref`／`github.head_ref` = 0**（#1021 + 9 檔 14 step 18 處 env-route，明細見 CHANGELOG Unreleased）。**新增／修改 workflow 無機械 gate 防此 class 回歸**——靠 house rule（`env:` 綁定，各已修 workflow 的註解為範本）+ review 把關；復發時以同款 parse 掃描重驗。另一 context class（不在 house rule 字面範圍、記載於此不改）：`run:` 內 raw `${{ steps.*.outputs.* }}`／`${{ needs.*.outputs.* }}` 衍生值（如 `planning-status-sync.yaml` 的 `steps.base.outputs.ref`，衍生自 base ref、同信任級）與 `github.repository`／`github.server_url`／`github.run_id`／`github.event_name` 類 infra context。

**Engine 整合顯式關閉**：`args: [-shellcheck=, -pyflakes=]` —— shellcheck/pyflakes 為 actionlint 的「裝了才跑」optional 整合，ubuntu CI runner 有、Windows dev host 無，隱式預設會造成 host-green/CI-red finding 漂移。開啟 shellcheck-on-workflows 為獨立決策（需自己的首掃 baseline pass）。

**Baseline 截至 2026-07-05**：**0 findings** ✅ / 0 exemptions（`-shellcheck=` `-pyflakes=` 設定下）。

## GHA 安全稽核（zizmor，[#3756](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3756) ③c）

跑法：`pre-commit run zizmor --all-files`。hook 來自上游 [zizmorcore/zizmor-pre-commit](https://github.com/zizmorcore/zizmor-pre-commit)，釘版見 [`toolchain-versions.md`](toolchain-versions.md)；CI 由 `ci.yml` 的 Lint job 點名呼叫。採純 OSS engine，不加 Vibe wrapper。參數是 `--offline --persona=regular --no-ignores`：offline 表示不打 GitHub API，所以本機與 CI 的結果一致；`--no-ignores` 讓 inline 的 `# zizmor: ignore[...]` 註解不生效，finding 只能修掉，或在設定檔裡公開停用整項稽核。

**開哪些稽核**：由 [`.github/zizmor.yml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/zizmor.yml) 決定，只開 `excessive-permissions`、`secrets-inherit`、`overprovisioned-secrets` 三項，其餘全部停用。zizmor 遇到不認得的規則名不會報錯，所以停用清單打錯字時，那項稽核會照跑並讓 hook 轉紅——失敗方向是大聲的。

**Severity → action**：有 finding → **BLOCK**（經 required check `Lint`）。

**Baseline**：接入時三項全 repo 歸零，0 findings、0 exemptions，所以沒有 baseline 檔。vendored 的 `third_party/yaml.v3` 自帶上游 workflow，GitHub 不會執行它，由 hook 的 `exclude:` 排除。

**已知不涵蓋（負空間）**：
- `uses:` 釘 commit SHA（`unpinned-uses`），另案處理（[#4327](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4327)）。
- 「secrets 寫在哪一層」：沒有現成稽核涵蓋，依裁決不訂規則。
- 需要 GitHub API 的 online 稽核。

## 關聯

- [epic #448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) — Container/k8s SAST 4-layer
- [`lint-policy.md`](lint-policy.md) — lint class / bypass / allowlist 治理
- [`dev-rules.md` §安全紀律](dev-rules.md) — IaC SAST 起手 pointer
- `scripts/tools/lint/check_iac_vibe_rules.py` 的 `HADOLINT_RULES`／`HADOLINT_TRUSTED_REGISTRIES` — Layer 1 引擎等級與受信任 registry 的唯一來源（repo 沒有 `.hadolint.yaml`，[#3643](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3643)）
