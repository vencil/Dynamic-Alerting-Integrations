---
title: "GitHub Release — 操作手冊 (Playbook)"
tags: [documentation]
audience: [all]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---
# GitHub Release — 操作手冊 (Playbook)

> AI Agent 透過 Cowork VM + Windows MCP 執行 git push、建立 GitHub Release 的流程與限制。
> **相關文件：** [Testing Playbook](testing-playbook.md) | [Windows-MCP Playbook](windows-mcp-playbook.md)

### Quick Action Index

| 我要做什麼 | 跳到 |
|-----------|------|
| Release 標準流程 | [§Release 標準流程](#release-標準流程) |
| 起草 release body / readiness statement | [§Step 3.5](#step-35-起草-release-bodyreadiness-statement-template) |
| da-tools 獨立 Release | [§da-tools 獨立 Release](#da-tools-獨立-release) |
| tenant-api 獨立 Release | [§tenant-api 獨立 Release](#tenant-api-獨立-release) |
| 認證設定 (git/gh) | [§認證設定](#認證設定) |
| PR CI 診斷（gh 不可用時 REST fallback） | [§PR CI 診斷流程](#pr-ci-診斷流程) |
| Pre-release Checklist | [§上版前品質驗證清單](#上版前品質驗證清單pre-release-checklist) |
| 已知陷阱 | [§已知陷阱](#已知陷阱) |

## ⚠️ 安全規則

**絕對禁止將 GitHub token 寫入任何 repo 檔案。** 包含但不限於：
- 本 playbook、CLAUDE.md、任何 `.md` / `.yaml` / `.sh` / `.py` 檔案
- Git commit message、PR body、Release body
- 腳本內 hardcoded 字串

Token 只能存在 VM 的 `~/.git-credentials` 和 `~/.bashrc`（session 結束即消失）。

## 環境限制

| 操作 | Cowork VM | Windows MCP |
|------|-----------|-------------|
| `git push` / `git tag` | ✅ HTTPS 直連 github.com | ✅ 但不必要 |
| GitHub API (create release) | ❌ sandbox proxy 擋 `api.github.com` | ✅ PowerShell `Invoke-RestMethod` |
| `gh` CLI 安裝 | ❌ `github.com` 下載被 403 | ✅ 但非必要 |
| `ghapi` Python library | ✅ 可安裝，但 API 呼叫被擋 | N/A |

**結論：** git 操作在 Cowork VM 做，GitHub API 操作透過 Windows MCP 做。

## Distribution Artifacts

每次 Release 會產出以下 artifacts（OCI registry + Docker images）：

| Artifact | 來源 | 對應 tag line |
|----------|------|---------------|
| `ghcr.io/vencil/threshold-exporter` | `cmd/threshold-exporter/` | `exporter/v*` |
| `ghcr.io/vencil/da-tools` | `scripts/tools/` | `tools/v*` |
| `ghcr.io/vencil/da-portal` (+ OCI chart) | `portal/` | `portal/v*` |
| `ghcr.io/vencil/recipe-preview`（無 chart；tenant-api chart 的容器）⛔ **尚未發布**：#1040 起隨 `tools/v*` 建置，`tools/v2.9.0` 以前只由從未切過的 `recipe-preview/v*` 線建置，所以下一個 `tools/v*` 才是它的第一個 image | `components/recipe-preview/` + `scripts/tools/dx/`（bundled eval core）| `tools/v*` |
| ~~`ghcr.io/vencil/dynamic-alerting` (platform OCI)~~ ⛔ **不存在**：`release.yaml` 的 trigger 不含 `v*`，也沒有任何 job 推這個 package；`v*` 只是平台版號的錨點 | — | `v*` |
| `ghcr.io/vencil/tenant-api` | `cmd/tenant-api/` | `tenant-api/v*` |

chart 的發佈狀態記在 `scripts/tools/lint/check_chart_pull_surface.py`（#1269）：真的推到 `oci://ghcr.io/vencil/charts/` 過的只有 threshold-exporter 與 tenant-api。da-portal 有 push 步驟但這條線還沒帶著它發過版，列在 `UNRELEASED`——該線第一次發版後，release 收尾時把它從表裡拿掉。其餘 7 個（federation-*、vector、victorialogs、chargeback-aggregator、mariadb-instance）不發佈、只從 git checkout 安裝，列在 `GIT_ONLY` 並附理由；新 chart 沒有推也沒列表就會被擋。`GIT_ONLY` 與 `UNRELEASED` 的 chart，security advisory 不寫 chart 版號，而是寫修法 commit 與第一個含它的平台 tag。

推完 tag 後用 `gh api /users/vencil/packages?package_type=container` 驗證 package 是否更新，或直接在瀏覽器 <https://github.com/vencil?tab=packages> 確認。

## 認證設定

使用者需提供 GitHub Fine-grained PAT，需要的 permissions：

| Permission | Level | 用途 |
|-----------|-------|------|
| Contents | Read and write | git push, tag |
| Metadata | Read | 基礎 API 存取 |
| Workflows | Read and write | push `.github/workflows/` 檔案 |

> **注意：** 沒有 `workflows` scope 的 PAT 可以 push 一般程式碼，但 push 含 `.github/workflows/` 變更的 commit 會被 reject：`refusing to allow a Personal Access Token to create or update workflow ... without workflow scope`。
>
> GitHub Release 由 CI workflow（`release.yaml`）的 `GITHUB_TOKEN` 建立，或由 Agent 透過 Windows MCP + 使用者 PAT 建立。若 PAT 未包含 Contents write，CI 的 `packages: write` 也足以推送 image/chart。

設定流程（在 Cowork VM 內）：

```bash
# 使用者提供 token 後，Agent 執行：
git config --global credential.helper store
echo "https://<USERNAME>:<TOKEN>@github.com" > ~/.git-credentials
export GITHUB_TOKEN=<TOKEN>
```

驗證：
```bash
git push --dry-run origin main   # 應回 "Everything up-to-date"
git ls-remote --heads origin     # 應列出 remote branches
```

## Release 標準流程

### Step 1: 版號驗證

```bash
make version-check        # 確認全 repo 版號一致
```

> **Release-time L3 digest verification（#445 AC iii）**：tag push 後 `release.yaml` 的 5 個 release job 各會自動跑一個 `Verify image digest` step（共用 `scripts/ops/verify_release_digest.sh`）— `skopeo inspect` 確認剛 promote 的正式 tag（Trivy 通過後才存在，見 [§Release-gate 陷阱](#release-gate-陷阱component-releaseyaml-實戰v290-首次五線-ga)）在 GHCR 真的存在，並比對 Chart.yaml `appVersion`。silent push 失敗 / Chart.yaml appVersion claim 無對應 image → release job fail。此步驟在 CI 自動執行，**不需手動跑**；本地 `make version-check` 仍是打 tag 前的必要前置。

### Step 2: Commit → PR → merge

```bash
git switch -c chore/vX.Y.Z-release-wrapup
git add <files>
git commit -m "..."
git push -u origin chore/vX.Y.Z-release-wrapup
# 開 PR → owner 明示後 merge；Step 3 的 tag 打在 merge 後的 main HEAD 上
```

⛔ **不能直接 `git push origin main`**：pre-push 的 `protect_main_push.sh` 會擋下任何推往 main 的 push，而且沒有繞過旗標。

⛔ **收尾 PR 合併後立刻推 tag（Step 3），中間不要停。** `da-tools init` 產生的設定固定在 `ghcr.io/vencil/da-tools:v<VERSION>`（[#2900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2900)，ADR-036 §6），而收尾 PR 會把 `components/da-tools/app/VERSION` 與 `nightly-image-scan.yaml` 的 delivered 矩陣一起調到新版。從合併到 `tools/v*` tag 的映像發布之前，那個 tag 還不存在：
- 這段期間 nightly 的 delivered 映像掃描（`delivered-da-tools`）**每晚都會**在 `nightly-cve-delivered` 追蹤 issue 留一則「DO NOT RESOLVE／STILL UNRESOLVABLE」留言，標題帶「N unresolvable」，直到 tag 發布為止（[#1400](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1400)：存在性檢查確認拉不到的 ref 刻意不壓制——空窗期間 `da-tools init` 產生的專案真的會拿到拉不到的 tag）。修法就是推 `tools/v<VERSION>` tag，不是改 pin；
- 這段期間碰到 `scripts/tools/ops/_init_pins.py`（init 寫進客戶 repo 的映像釘版）的 PR，`image-ref-resolve` 的 delivered scope 也會紅（非必要 check）。
- init 產生的 helm 部署也固定 threshold-exporter chart 的版本（[#2932](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2932)），值是收尾 PR 調好的 `Chart.yaml` `version`。同一輪 `exporter/v*` 與 `tools/v*` 都要發時，兩條 job 並行；新的 da-tools 映像若比 chart 先發布，在 `exporter/v*` 的 `helm push` 完成之前，用它產生的 `--version` 拉不到 chart。所以兩個 tag 一起推，`exporter/v*` 的 job 沒跑完不要對外宣布新版 da-tools。⛔ 反過來，**只發 `tools/v*`、不發 `exporter/v*` 的前提是 `helm/threshold-exporter/` 會被 `helm package` 打包的檔案自上次 `exporter/v<pin>` 起沒有改動**（`.helmignore` 掉的 chart README 等不算）：否則 init 會對已發布的舊 chart 印出它沒有的設定（#1425：舊 chart 沒有 values schema，`existingConfigMap` 被靜默忽略，`threshold-config` 變成兩個寫入者）。`make pre-tag` 的 `init-chart-pin-published` 擋這件事，release.yaml 的 `tools/v*` job 以 `--require-tag` 再擋一次。
- portal 部署精靈的 `helm upgrade --install` 也固定 chart 版本（[#2947](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2947)），值在 `docs/assets/platform-data.json` 的 `charts`。它平常**不跟** `Chart.yaml` 走（兩次發版之間 `Chart.yaml` 的版號在 registry 上還不存在，釘它指令會直接失敗）。收尾 PR 升完版號後跑 `make platform-data RELEASE_CHARTS=1`，再把同一組版號抄進 `tools/portal/src/interactive/tools/_common/data/charts.js` 的 `CHART_MIRROR`（`charts-fallback-drift.test.ts` 會比對）。第一方映像的版號同理要抄進同目錄 `images.js` 的 `IMAGE_MIRROR`（`tests/dx/test_bump_docs.py::TestReleaseLineTableRows::test_image_runtime_pins_have_no_rule` 會比對它與各 chart 的 `appVersion`）。`make pre-tag` 的 `wizard-chart-pins-released` 擋「釘的版本既不是樹裡的 chart、也沒有對應 tag」；釘的版本落後於樹時只印 `NOTE`，這一版有發那條線就要重跑上面那步。

間隔拉得越長，這兩個訊號越像真問題。推完 tag、`release.yaml` 發布映像後即恢復。

### Step 2.5: ⛔ Pre-tag 品質閘門（硬性要求）

**所有檢查必須通過才能打 tag。** 跳過此步驟是 v2.4.0 re-tag 三輪的根本原因。

```bash
make version-check              # 版號一致性 — 必須 ✅
make lint-docs                  # 文件 lint — 必須 0 failed
pre-commit run --all-files      # auto hooks — 必須全過（⚠️ pre-tag 不含這一項，要另外跑）
make pre-tag                    # 一鍵整合；實際包含哪些檢查，以 `make/pre-tag.mk` 的 `pre-tag:` 依賴清單為準
```

任何一項失敗 → 修正 → 重新驗證 → 才能進入 Step 3。

**#474 Layer 2 — artifact build 也要 pre-tag 驗**：`make pre-tag` 現含 `docker-build-all`（建全部 self-built image，清單見 `make/pre-tag.mk` 的 `docker-build-all`；**hard gate**）+ `trivy-scan-all`（CVE scan，**informational**，#448）。⚠️ 其中 `federation-audit-sidecar` **隨 chart 出貨、從不發布**（#1337）——`release.yaml` 完全不會 build 它，只有 pre-tag、夜掃與 PR 期 `component-docker-build.yaml` 三處會 build。（#1278 D1 之前 `federation-audit-sidecar` 還會編譯 mtail，並由 `federation-e2e` 的 compose 另外建一次；metrics sidecar 改用上游 Vector 後，這個映像只剩 Alpine + logrotate，e2e 也不再建它。）理由：`release.yaml` 在 tag push 才 build image，build break（#472/#473-class — moved-file COPY / 缺 pkg COPY）會在最糟的時機才爆。**需 docker (buildx) + trivy + `gh` 在 PATH** — 在 maintainer 機器 / dev container 跑，非 bare host。PR 階段的對應防線是 `.github/workflows/component-docker-build.yaml`（#474 Layer 1）。

**#1269 / #1295 — 未發布的 draft advisory 也是 hard gate**：`make pre-tag` 另含 `draft-advisory-check`（它要呼叫 `gh`，所以 PATH 上必須有 `gh`）。draft advisory 不出現在任何維護者會例行掃的清單，GitHub 也無到期提醒，所以「等發版再一起發」這個決定沒有東西會叫醒你——唯一必然發生的事件是發版本身。有 draft 就中止並印出 GHSA id；`gh` 缺席或查詢失敗**也**中止（「查不到」不得被讀成「沒有」）。決定「這次不發」用 `ADVISORY_ACK=1 make pre-tag` 明示。⚠️ **它只涵蓋這條本地路徑**：`release.yaml` 由 tag push 觸發且沒有任何機制強制 pre-tag 先跑，所以直接 push tag 仍會繞過——這一點與 Layer 3 的 discipline 要求是同一個理由。

**[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477) — chart 預設傳給 exporter 的旗標，它釘的映像要認得**：`make pre-tag` 另含 `chart-image-flags`（`scripts/tools/lint/check_chart_image_flags.py`，需 helm，以及讀渲染結果的 da-crdecode：沒設 `DA_CRDECODE_BINARY` 時 make 會先建，需要 go）。它以預設值渲染 `helm/threshold-exporter`，取 exporter 容器 `args` 裡的每個旗標，對照所釘映像（`image.tag`，空的時候是 `v<appVersion>`）的原始碼：`exporter/v<tag>` 已存在就讀那個 tag，還沒打而且就是本版 `Chart.yaml` `version` 就讀 HEAD，兩者皆非即失敗（tag 只在 origin、本機沒有時是呼叫端錯誤，先 `git fetch --tags origin`）。旗標只認 flag 套件的註冊函式（allowlist），註解與字串裡的不算。`thresholdConfig.pathEncoded` 預設開啟，所以 `appVersion` 若還停在 #4266 之前發布的版本，這一步會點名 `-config-decode-dir`——那個映像不認得它、預設安裝的 pod 一啟動就退出。修法是收尾 PR 把 `appVersion` 與 `version` 一起升（`release.yaml` 只核對 `version` 與 tag）。

**#1269 — advisory 的 patched 版號要真的存在**：`make pre-tag` 另含 `advisory-patched-check`（`scripts/tools/dx/check_advisory_patched_versions.py`），draft 與已發布的 advisory 都檢查，**不受 `ADVISORY_ACK` 影響**。每一列 package 名稱的括號標明它屬於哪個版號空間（`container image: ghcr.io/…`、`Helm chart: oci://…`、`Helm chart, git-only: helm/<dir>`、`platform release: git tag v*`）。patched 有填就必須在該空間存在；沒填而空間裡已有比受影響版本都新的版本，就是忘了回填。需要 `gh`、能連 ghcr.io，git-only 列還需要非 shallow 的 clone；任一做不到就中止。⚠️ 它擋不住「帶修正的那次發版」本身：pre-tag 時新版本還不存在。順序是 tag → 發布 → 回填 patched → 發布 advisory；漏了回填，下一次 pre-tag 會擋。

> **Release wrap-up agent discipline（#474 Layer 3）**：tag push 前，wrap-up agent **必須**跑 `make pre-tag`（含 draft-advisory-check + docker-build-all + trivy-scan-all），或手動等價指令。⛔ **這條 discipline 沒有因為 #1295 把 advisory 檢查機械化而變得可省**——那道 gate 掛在 `make pre-tag` 上，而沒有任何東西強制 tag push 前一定要跑過它；**跳過 pre-tag 直接 push tag，等於同時跳過那道 gate**。Makefile 是 authoritative-but-incomplete contract — agent 負責 audit「Makefile 涵蓋什麼 vs `release.yaml` 實際做什麼」。這是 #468 author-time checklist 的 release 類比：機械 gate 漏的，discipline gate 補。系統化版本見 TRK-306 `vibe-release` skill（規劃中）。

#### Trigger-asymmetry workflow audit（#474 generalization）

只在罕見事件觸發的 workflow（`push.tags` / `schedule` / `release.published` / `workflow_dispatch`）會在兩次觸發間累積 breakage，且在最糟時機才爆。每條這類 workflow 都該問：**有沒有 PR-time 的 dry-run 等價物？**

| Workflow | Trigger | PR-time dry-run? |
|---|---|---|
| `release.yaml` | `push.tags` | ✅ #474 `component-docker-build.yaml`（本 PR 新增） |
| `release-attach-bench-baseline.yaml` | `release.published` | ❌ 低風險（fail-soft attach） |
| `bench-record.yaml` | `schedule` + `workflow_dispatch` | ✅ 已有手動 dispatch |
| `nightly-race.yaml` | `schedule` + `workflow_dispatch`（含 `file_issue` 輸入） | ✅ #1275 新增 `report` fan-in job（`if: always()`），開 issue 另由 `file_issue`（預設 false）閘住。`file_issue=false` 走完 fragment 載入→判定→body 組裝→step summary 而**不寫任何 issue**；label 建立、issue 查詢與 create/edit 分支則被跳過，要驗那半段得用 `file_issue=true`（在無失敗可報時它不會建立任何東西）。這條路徑無法在自己的 PR CI 裡跑（schedule/dispatch-only），dispatch 是唯一的上線前驗證手段。#3541 起拓撲為 `plan` → `race`（module × 分片）→ `merge`（每 module 一條）→ `report`；dispatch 也會走完整條，`plan` 讀的是 main 上前幾次已完成 run 的 `race-timings-*`，讀不到就 round-robin 並留 `::warning::` |
| `nightly-mutation-pilot.yaml` | `schedule` + `workflow_dispatch` | ✅ 已有手動 dispatch（#350） |
| `weekly-fuzz.yaml` | `schedule` + `workflow_dispatch` | ✅ 已有手動 dispatch |
| `weekly-clock-shift.yaml` | `schedule` + `workflow_dispatch` | ✅ 手動 dispatch（#4458）；它本身就是時間維度的補位：把 Go 工具鏈的 `time.Now()` 往後推（`+398d`、`2080-06-01`）以 `-race` 跑全部 Go module 的測試，複本建好並驗過之後，不論測試成敗，最後一步都以 `cleanup` 刪掉它（`patch` 中途失敗留下的半份由 runner 清 `RUNNER_TEMP`）。patch 腳本 `scripts/ops/go_clock_shift.py` 的錨點、probe 判定、`verify-env`（跑測試那一步的 `go` 是複本、`GOTOOLCHAIN=local`），以及 workflow 有沒有在 `go test` 前呼叫 `verify-env`，都由 `tests/ops/test_go_clock_shift.py` 在 PR CI 涵蓋。⚠️ 它的範圍比 PR CI 寬（例如 vendored 的 `third_party/yaml.v3` 只在這裡跑），所以紅了不一定跟時間有關：先在一般時鐘下重跑同一個測試，那裡也紅就是一般失敗，那裡綠才是位移造成的。只有 Go 的 `time.Now()` 會位移；git commit 時間、helm、Python 子行程產生的時間戳仍是真實時間，檔案 mtime 也是 |
| `nightly-image-scan.yaml` | `schedule` + `workflow_dispatch` | ✅ build/scan 邏輯鏡 `component-docker-build.yaml`；它本身就是 release.yaml CVE gate 的**時間維度補位**（見下） |
| `main-red-detector.yml` | `workflow_run`（回報必要檢查的 workflow 在 main 的 push run 結束時）+ `workflow_dispatch` | ❌ 結構上不可能：`workflow_run` 的 workflow 只從預設分支上的那份檔案執行，改它的 PR 跑不到自己。判斷邏輯由 `tests/ops/test_main_red_report.py` 以假 API 涵蓋；workflow 本身用 `workflow_dispatch` 手動驗（`write` 預設 false：讀真 API、只印出會做什麼；解讀方式見該 workflow 檔頭） |

> **時間維度補位（release-night CVE ambush）**：release.yaml 的 Trivy 是 tag-time **hard gate**，但 base-image（Alpine/distroless/nginx）CVE 會在「上次 PR」與「真正打 tag」之間落地（[security-audit-runbook §Release-day CVE drift](security-audit-runbook.md)），於是發版夜才被擋。`nightly-image-scan.yaml`（schedule）每晚對 `main` build 出的 **7** 個 self-built image 跑 Trivy（同 release 契約：`CRITICAL,HIGH` + `ignore-unfixed`），有 fixable 就開／更新一個 deduped tracking issue（label `nightly-cve`、全清自動關），讓 CVE 提早幾天浮現而非發版當下才撞。**non-blocking**——夜掃本身不 gate 任何東西；真正擋發布的是 release.yaml 的 tag-time 掃描，自 [#1278](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1278) 起它在**發布前**跑（候選 tag → 掃 digest → 通過才 promote），所以夜掃 issue 上還開著的 fixable CVE，到打 tag 當下就是一次被擋下、要 patch＋重打 tag 的 release。（scope：da-tools 走 stub build，只掃 OS/base-image 層、不掃 Go binary module CVE——後者由 release 真 build + Go CI 覆蓋。）

### Step 3: 建立 Tag

每條版號線各有對應 tag。⛔ 線的清單以 `release.yaml` 的 `on.push.tags` 為準（另加平台 tag `v*`）；下表是操作說明，增刪線時兩邊一起改：

| 版號線 | Tag 格式 | 建立方式 | CI 觸發（release.yaml） |
|--------|---------|---------|---------|
| Platform (docs) | `v1.9.0` | `git tag v1.9.0` | **不觸發 build**（僅作 GitHub Release 錨點） |
| Exporter (Go) | `exporter/v1.8.0` | `make release-tag-exporter`（從 Chart.yaml 推導） | `release-exporter` job → Docker image + Helm chart |
| da-tools (Python) | `tools/v1.9.0` | `git tag tools/v1.9.0` | `release-da-tools` job → Docker image；`release-recipe-preview` job → recipe-preview image（#1040，無 chart） |
| da-portal (Static) | `portal/v2.0.0` | `make release-tag-portal` | `release-portal` job → Docker image + Helm chart（#1352 案例 A 起） |
| tenant-api (Go) | `tenant-api/v2.4.0` | `git tag tenant-api/v2.4.0` | `release-tenant-api` job → Docker image + Helm chart |

**Workflow 整併：** `release.yaml` 是唯一的 release workflow（`release-exporter.yaml` 和 `release-tools.yaml` 已刪除）。`v*` tag 不在 trigger 列表中，不會觸發任何 CI job。

**版號線策略：** 各條版號線各有各的生命週期。不是所有 component 每次都升版；僅推有 code change 的版號線。⚠️ recipe-preview 改了就要切 `tools/v*`：它的 image 只隨那條線建置。

> **⛔ Component tag 版號 = 該 component 的 `Chart.yaml` `version`**（**不是** `appVersion`，**不是**平台線版號）。`release.yaml` 每個 component job 起手有 `Verify Chart.yaml version matches tag` 硬 gate：`grep '^version:' <chart>` ≠ tag → `ERROR: Chart.yaml version (X) != tag (Y)` → fail。
> - **exporter / portal** chart 與 release 線同步升（feature PR 不 bump），故其 tag = 平台同版（如 `exporter/v2.9.0`）。
> - ⛔ **tenant-api 要排在 tools 之後**（#1040）：`release-tenant-api` 在 `helm push` 前跑 `check_image_refs_resolve.py --scope rendered --chart helm/tenant-api`，chart 預設值引用的每個 image（含 generator 與 recipe-preview，tag 跟隨 da-tools pin）都要能匿名拉到，否則 chart 不發布。所以 da-tools pin 指向的 `tools/v*` 必須先發布完成。
>   - 第二道（[#3228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3228)）：同一個 job 在建置 image **之前**跑 `check_image_pin_capability.py --chart helm/tenant-api --refuse-exemptions`——拉得到還不夠，pin 住的 image 要真的含 chart 讓它跑的程式（`generator-service`、recipe-preview image），且**不接受** `EXEMPTIONS` 登記的豁免（PR gate 接受、release 不接受）。被擋時不要刪或改登記豁免來過關：先發帶那些程式的 `tools/v*`、`bump_docs.py --tools` 移動 `generator.image.tag`、刪掉屆時不再對應任何 workload 的豁免（gate 會以 `ORPHANED EXEMPTION` 要求刪除），再重發 tenant-api。
> - **recipe-preview** 沒有自己的線（#1040）：image 由 `tools/v*` 建置，版號 = da-tools `VERSION`。它打包平台 compiler 的快照，與同一個 tag 建出的 da-tools（generator 容器）是同一份 compiler；tenant-api chart 的 recipe-preview 容器 tag 預設跟隨 `generator.image.tag`，所以兩者一起移動。
> - **tenant-api** chart 是 **per-change**（每次 PR bump，dev-rule #7），版號會走在平台線前面，故 tenant-api **以自己的 chart 版號發版**（如 chart 2.9.7 → `tenant-api/v2.9.7`），**不跟平台 2.9.0**。硬壓 chart 回平台版 = 降級，禁止。
>   - **只從 repo 安裝的 chart（`check_chart_pull_surface.GIT_ONLY`）不預先釘還沒發布的第一方映像**（[#4483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4483)）：`check_git_only_first_party_pins.py`（pre-commit）要求它們部署的每個 `ghcr.io/vencil/*` tag 都有對應的已發布 tag（`tenant-api/v*`、`tools/v*`…）。唯一的例外是該線**樹內自己的版號**（`components/da-tools/app/VERSION`、各 chart 的 `version`）：收尾 PR 把釘版升到它、tag 在收尾合併後立刻推，所以 `bump_docs.py` 升的 git-only 釘版（例如 `helm/federation-reconciler` 的 da-tools）不會和本檢查互相矛盾；樹內版號以外的未發布版本照樣擋。所以 `helm/vector` 的 `logProjection.generator.image.tag` 留空，**發布第一個含 `log-projection` 的 `tenant-api/v*` 之後**，在收尾 PR 把它設成那個版本（之後只在產生器或紀錄格式改變時再動）。
>   - **tenant-api 的 `appVersion` 一律等於 `version`**（[#3228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3228)）：image 由同一個 commit 建、標 `:v<version>`，chart 預設跑 `:v<appVersion>`，兩者不同就是讓 chart 跑別版 binary。`bump_docs.py --tenant-api <ver>` 兩個一起改；`release-tenant-api` job 的 `Verify Chart.yaml appVersion matches version and tag` 與 `tests/helm/test_image_tag_derivation.py` 在不相等時 fail。

```bash
# 情況 A：全部的線都升（所有 component 有變更）
git tag v<PLATFORM>
make release-tag-exporter                       # 從 exporter Chart.yaml version 推導 exporter/v<EXP_CHART_VER>
git tag tools/v<TOOLS>
git tag portal/v<PORTAL>
git tag tenant-api/v<TENANT_API_CHART_VER>      # = helm/tenant-api/Chart.yaml 的 version（非平台版）

# ⛔ 逐個 push，不要把 >3 個 tag 塞進同一次 git push：
#    GitHub Actions 對「單次 push 含多個 tag」有觸發上限，>3 個 → release.yaml
#    完全不觸發（靜默，0 個 run）。燒過 v2.9.0：4 tag 一次 push → 0 觸發 →
#    刪 remote tag + 逐個重推才生效。線多時更要逐個推。
for t in exporter/v<EXP_CHART_VER> tools/v<TOOLS> portal/v<PORTAL> tenant-api/v<TENANT_API_CHART_VER>; do
  git push origin "$t"; sleep 8      # 推一個、確認 release.yaml 觸發、再推下一個
done
git push origin v<PLATFORM>          # 平台 anchor 不觸發 build，最後推；它是 GitHub Release umbrella

# 情況 B：僅 platform + da-tools（其他 component 未變）
git tag v<PLATFORM>
git tag tools/v<TOOLS>
git push origin tools/v<TOOLS>       # ≤3 個可同推，但分推更穩
git push origin v<PLATFORM>
# ⚠️ 不推未變更 component 的 tag — 版號不變時不推（dev-rule #7）
```

> **段落日期以 tag 為準（[#4396](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4396)）**：`changelog-tag-parity` 要求 `CHANGELOG.md` 與 `CHANGELOG-archive.md` 的每個 `## [vX.Y.Z] … (YYYY-MM-DD)` 都有同名平台 tag，且日期等於該 tag 指向的 commit 的 **UTC** 日期（不是 tag 物件的日期，也不是 GitHub Release 的建立日）。收尾 PR 寫下的日期是預估：merge 晚了一天、或在 UTC 換日後才打 tag，就會不符。`make pre-tag` 的 `changelog-release-date` 會先比對新段落與 HEAD（即將被打 tag 的 commit）的 UTC 日期，不符時印 ⚠️，不擋。tag 推上去後若它出現 `::warning`（沒改到 CHANGELOG 的 PR）或轉紅（改到 CHANGELOG 的 PR），開一支 PR 把段落日期改成訊息裡給的日期即可，不需要動 tag。

### Step 3.5: 起草 release body（Readiness statement template）

GitHub Release page 是客戶下載 binary 必經的入口；release body 兼任「**v\<MAJOR\>.\<MINOR\>.0** readiness statement」— 不在 repo 內另開 `release-readiness/*.md` 避免文件碎片化。**本 template 為版號中性（version-agnostic）**，套用於 v2.x、v3.x、v4.x 以及未來所有 major / minor release（patch / hotfix release 用簡化版只列「what changed」）。每次 release 從以下 skeleton 拼出 `$bodyText`，貼進 Step 4 的 PowerShell payload。

**為什麼是 release body 不是 repo 檔案：**
- Repo 已有 `CHANGELOG.md`、`docs/internal/v*-planning-archive.md`、各 feature 的 `docs/api/*` 與 `docs/design/*`；新開 `release-readiness/*.md` 會把「掌握全貌」的入口又切碎一次
- Release body 與 tag 自動綁定（PostgreSQL / Kubernetes 同 pattern）
- 客戶下載時自然看到，不用主動找

**版號 placeholder convention**（填 skeleton 時的 substitution rules）：
- `<MAJOR>` = 大版號（v2 / v3 / v4 …）
- `<MINOR>` = 中版號（v2.7 / v2.8 / v3.0 …）
- `<PATCH>` = 小版號（v2.8.0 / v2.8.1 …）
- `<NEXT-MINOR>` = 下一個中版號（v2.7 → v2.8；v2.X 末班 → v(X+1).0）
- `<NEXT-MAJOR>` = 下一個大版號（v2.X → v3.0）

**Readiness statement skeleton：**

```markdown
# v<MAJOR>.<MINOR>.<PATCH> — <one-line theme>

<2-3 sentence narrative: 這個 release 主題、最大價值、誰應該升級>

## What's verified
<我們實際測過、簽過字的範圍。對照 CHANGELOG `### Added` / `### Changed` 的主要項目>

- ✅ <feature/component> — `<test surface>`（例：`tenant-api`：unit + race + 1000-tenant benchmark baseline）
- ✅ <feature/component> — `<test surface>`
- ✅ Trivy <version> CVE audit — <X HIGH + Y CRITICAL → 0/0 clean OR 殘留說明>
- ✅ `make pr-preflight` 全綠
- ✅ `make pre-tag` 全綠（version-check + lint-docs + changelog-fragments-consumed + draft-advisory-check + advisory-patched-check + docker-build-all；若用 `ADVISORY_ACK=1` 放行請一併記錄理由）

## Known limits
<已知但未在本 release 解的問題。每條一行，連到 issue / docs/api 的 §「Known gaps」>

- 🟡 <constraint> — tracked in [#NNN](url)（rationale 一句話 + 預計版本）
- 🟡 <constraint> — see [docs/api/foo.md §5.X](path)（rationale）

## Upgrade notes
<從上一個 minor 升上來會踩到的事。breaking changes 一律寫在這。Major bump (v(X+1).0.0) 必須點名所有 breaking change，沒有 happy-path>

- **No breaking changes** — happy-path API 客戶零調整  OR  **Breaking change**：<具體一句>
- 新行為：<例：`429` rate-limited 回應、`X-Request-ID` header echo> — 客戶端應 <action>
- 配置新增（可選）：<例：`TA_RATE_LIMIT_PER_MIN`，預設 100>
- 配置遷移（必要）：<例：dev 環境需新增 `_rbac.yaml`>

## Deferred to next release (v<NEXT-MINOR>.0 OR v<NEXT-MAJOR>.0.0)
<本 release 期間 cut 的工作。一律連 GitHub issue（不連 maintainer-local gitignored planning archive）。沒 issue 的項目先開 issue 再寫 release notes>

- <Track / area> — tracked in [#NNN](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/NNN)
- <Track / area> — tracked in [#NNN](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/NNN)

## Artifacts
<Distribution Artifacts 對照表 §Distribution Artifacts 列出本 release 推送的 image / chart / binary>

- `ghcr.io/vencil/<component>:<tag>` — <一句說明>
- ...

## Detailed changelog
See [CHANGELOG.md `### v<MAJOR>.<MINOR>.<PATCH>`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md) for entry-by-entry breakdown.
```

**填寫紀律：**
- **「What's verified」只寫真的測過的** — 沒測過 / 只跑過部分的，誠實放「Known limits」。`make pr-preflight` 通過 ≠ 端到端 customer 場景驗過
- **「Known limits」每條都要有 issue 或 docs/api anchor** — 沒有 anchor 的 known limit 等於「我們知道但沒人接手」，先開 issue 再寫 release notes
- **「Deferred to next release」一律連 GitHub issue** — 不連 maintainer-local gitignored planning archive (`v*-planning-archive.md`)；沒 issue 的就先開 issue
- **Major bump 額外要求**：v(X+1).0.0 必須在 «Upgrade notes» 列出所有 breaking change（不允許「No breaking changes」）；建議 §What's verified 加一條 migration-test 證據（例：`v(X).Y.Z → v(X+1).0.0` 升級腳本端到端測過）
- **CJK / `&` 字元**：透過 PowerShell `ConvertTo-Json` + UTF8 Bytes（Step 4 方法 B）送 — 別用方法 A 拼字串

**範例填法：** v2.8.0 readiness draft（在 v2.8.0 tag 前準備）— 主題「Customer-ready baseline + Phase B hardening」、verified 包含 RBAC tenant-scoped authz / rate limit / X-Request-ID echo、known limits 連到 issue #134（C4 body validation）+ tenant-api-hardening §5.2-5.3、deferred 連到 issue #127 / #128 / #134 / #67 + 為 Track D/E/F + onboarding 補開 meta-issue 後連過去。對 v3.0.0 / v4.0.0 等 major bump 用同 skeleton，只是 «Upgrade notes» 欄位會比較肥（每條 breaking change 一行）+ «Deferred» 標題改 «v\<NEXT-MAJOR\>.0.0»。

### Step 4: 建立 GitHub Release（透過 Windows MCP）

因 Cowork VM 無法存取 `api.github.com`，透過 Windows MCP PowerShell 建立。

**⚠️ Repo 名稱：** GitHub 已從 `vibe-k8s-lab` 重導至 `Dynamic-Alerting-Integrations`。git push 有自動重導，但 **API URL 必須用新名稱**，否則回空結果。

**PowerShell JSON 兩種可靠做法：**

```powershell
$token = "<TOKEN>"
$headers = @{ "Authorization" = "token $token"; "Accept" = "application/vnd.github+json" }

# 方法 A：單行字串 — 適合短 body、純 ASCII
$b = '{"tag_name":"v1.8.0","name":"Release Title","body":"short notes","draft":false,"prerelease":false}'
Invoke-RestMethod -Uri $url -Method Post -Headers $headers -Body $b

# 方法 B：ConvertTo-Json + UTF8 Bytes — 適合長 body、CJK 字元
$payload = @{
    tag_name = "v1.9.0"
    name = "v1.9.0 — 遷移全鏈自動化"
    body = $bodyText   # 可用 @"..."@ heredoc 賦值
    draft = $false
    prerelease = $false
} | ConvertTo-Json -Depth 3
Invoke-RestMethod -Uri $url -Method Post -Headers $headers `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($payload)) `
    -ContentType "application/json; charset=utf-8"
```

> **方法 B 關鍵：** 必須用 `[System.Text.Encoding]::UTF8.GetBytes()` 轉換 body，並顯式指定 `charset=utf-8`，否則 CJK 字元會被 PowerShell 以系統 codepage 編碼導致亂碼。`&` 字元在 `ConvertTo-Json` 中會被正確 escape。

### Step 4.5: Bench baseline 自動 attach（issue #60 Phase 1 acceptance #6, 2026-04-26）

Release 建立後（`release: published` event），workflow `release-attach-bench-baseline.yaml` 自動：

1. 找最近一次成功的 nightly `bench-record.yaml` run
2. Download 該 run 的 artifact（`bench-baseline-<run_id>`）
3. Rename + upload 為 release asset：`bench-baseline-<tag>.txt`（tag 中的 `/` 換成 `-`）

完全 non-blocking：若無近期 nightly artifact 或 download 失敗，logs warning 但不擋 release。Release 一定可正常 publish；bench-baseline 是 nice-to-have。

**手動補 attach**（若 workflow 跑失敗）：
```bash
# 從本機跑或從某次 bench-record artifact 抓
make benchmark-report  # 寫到 .build/bench-baseline.txt
gh release upload v2.8.0 .build/bench-baseline.txt --clobber
```

**為何用 nightly artifact 不現跑**：fresh bench 在 release-time runner 上 ~12-18 min（17 benches × count=6，包含 4 mixed-mode 自 issue #128 加入後）；nightly cron 在 03:00 UTC 跑（runner contention 最低），數字更具代表性 + 30 秒就 attach 完。

### Step 5: 驗證

```powershell
# CI workflow 狀態（Windows MCP）
Invoke-RestMethod -Uri "https://api.github.com/repos/vencil/Dynamic-Alerting-Integrations/actions/runs?per_page=3" -Headers $headers

# Release 確認（含 bench-baseline asset）
Invoke-RestMethod -Uri "https://api.github.com/repos/vencil/Dynamic-Alerting-Integrations/releases/latest" -Headers $headers
# 預期 .assets[] 應該包含 bench-baseline-<tag>.txt（自 issue #60 closure 起）

# ⚠️ Packages 查詢需要 PAT 有 packages:read scope
# 若 403 "Resource not accessible"，package 仍可能已成功推送（CI 用 GITHUB_TOKEN 有 packages:write）
# → 直接在瀏覽器 https://github.com/vencil?tab=packages 驗證
```

## da-tools 獨立 Release

da-tools 有獨立版號線（`tools/v*`），與 platform 脫鉤。

**⚠️ `bump_docs.py` 陷阱：** `bump_docs.py` 會把所有文件中的 `da-tools:<OLD>` 替換為新版號，但**不會自動建立 `tools/v*` tag**。若 da-tools 有 code change（`entrypoint.py`、新命令映射等），必須手動推 tag，否則文件引用指向不存在的 image。

**檢查清單（每次 platform release 後）：**

```bash
# 1. 檢查 da-tools 自上次 tools/v* tag 以來是否有 code change
#
# ⛔ 兩個路徑都要看。映像的**工具本體**是 build.sh 從 `scripts/tools/` 組進去的
#    （`components/da-tools/app/build.sh` 的 `TOOLS_SRC`），`components/da-tools/app/`
#    只有 Dockerfile / entrypoint / build.sh 本身。只 diff 後者的話，一個 1010 行
#    改在 `scripts/tools/ops/init_project.py` 的 release 會被判定為「沒有 code
#    change → 不用打 tag」，而那次修復就永遠不會出貨（#1357 實際踩到）。
#    本文件開頭的「映像 → 來源路徑 → tag 線」對照表寫的一直都是
#    `scripts/tools/`（搜 `ghcr.io/vencil/da-tools`）。⚠️ 這裡刻意不寫行號：
#    行號錨點每次上游編輯都會漂，而沒有任何 lint 在對帳它。
git diff $(git tag -l 'tools/v*' --sort=-v:refname | head -1)..HEAD --stat \
    -- components/da-tools/app/ scripts/tools/

# 2. 若有變更 → 推 tag
git tag "tools/v<VERSION>"
git push origin "tools/v<VERSION>"

# 3. 驗證 CI（tools/v* 觸發 release.yaml 的 release-da-tools job）
```

## tenant-api 獨立 Release

tenant-api 有獨立版號線（`tenant-api/v*`），與 platform 脫鉤。

**檢查清單（每次 platform release 後）：**

```bash
# 1. 檢查 tenant-api 自上次 tag 以來是否有 code change
git diff $(git tag -l 'tenant-api/v*' --sort=-v:refname | head -1)..HEAD -- components/tenant-api/ helm/tenant-api/

# 2. 若有變更 → 推 tag
git tag "tenant-api/v<VERSION>"
git push origin "tenant-api/v<VERSION>"

# 3. 驗證 CI（tenant-api/v* 觸發 release.yaml 的 release-tenant-api job）
```

## try-local stack 升版 SOP

每個 minor release（component image 版號跳動）後，[`try-local/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) showcase stack 須對齊新版 image（#449 / #467）。

### 1. 對齊 `.env.example` image tag

`try-local/.env.example` 用 **per-component tag**（非單一 `IMAGE_TAG`）：`PORTAL_TAG` / `TOOLS_TAG`，預設指向最新 release。發版後把這兩個預設改成新版號（如 `v2.8.0`→`v2.9.0`）。

> ⚠️ **threshold-exporter 不在此列**：try-local 的 exporter **從原始碼 build**（#4260），因為它讀的 `try-local/seed/conf.d` 跟著 main 的設定格式走；用已發布的版本讀它，格式一變就讀不出租戶（#4260：#4203 之後的 seed 交給先前釘住的 exporter release，兩個租戶檔都被當成無法解析而跳過）。`tests/ops/test_trylocal_compose_pins.py` 守住「掛 seed conf.d 的服務一律從本 checkout build」。

> ⚠️ **tenant-api 例外**：try-local 的 tenant-api **從原始碼 build**（`docker-compose.yaml` 的 `build:`），**不吃 `TENANT_API_TAG`**。⛔ 這裡原本寫的理由是「它依賴的 `--dev-bypass-auth`（#619 / [ADR-022](../adr/022-dev-auth-bypass-four-layer-containment.md)）尚未進任何 published image」，並要你「**一旦某個 release 的 tenant-api image 內含 dev-bypass**」再切換 —— **那個條件早就滿足了**：該 flag 自 `tenant-api/v2.9.7` 起就在 published image 裡，[#1337](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1337) 已更正 `docker-compose.yaml` 裡的同一句，漏掉本處。⇒ 切換**現在就做得到**，但**刻意不做**：它會改變 try-local 實際跑的東西（auth 路徑、架構、首啟時間），不與 pin 一起動。真要切，是把 tenant-api 從 `build:` 換成 `image: ghcr.io/vencil/tenant-api:${TENANT_API_TAG:-v2.9.8}`，並把 `.env.example` 的 `TENANT_API_TAG` 從 `v2.8.0` 改成含該 flag 的版本 —— **`v2.8.0` 早於該 flag，照現值切會起出一個沒有 `--dev-bypass-auth` 的 stack**。

### 2. 驗證 multi-arch image（#463）

`release.yaml` 4 個 build step 已加 `platforms: linux/amd64,linux/arm64` + `scripts/ops/verify_multiarch.sh`（缺任一 arch → release exit 1）。手動複驗：

```bash
for img in threshold-exporter da-portal da-tools tenant-api; do
  echo "== $img =="
  docker manifest inspect ghcr.io/vencil/$img:v<VERSION> \
    | jq -r '.manifests[] | select(.platform.os=="linux") | .platform.architecture' | sort -u
done
# 期望每個都列出 amd64 與 arm64
```

Apple Silicon 上 `docker pull` + `docker run` 不應出現 `WARNING: image is for linux/amd64` 或 Rosetta 2 fallback。

### 3. Nightly smoke 失敗排查清單

`.github/workflows/try-local-smoke.yaml` 每日 02:00 UTC 跑；**只有排程 run 失敗會觸發回報，且同分支前 2 個已完成的 run（不論觸發方式）也都失敗才開一張追蹤 issue**，中間任一次成功（含手動 run）就重新計數（標題開頭 `try-local nightly smoke failing for 3+ runs`、標籤 `bug`＋`ci`＋`P1`；已有開著的就留言），由共用的 `.github/actions/report-scheduled-failure` 開。本機重現 + 排查：

```bash
cd try-local && cp .env.example .env && docker compose up -d
bash smoke.sh   # 需 curl + jq
```

- **critical 沒 fire** → 給 ~1–2 分鐘（recording rule `interval:15s` + 規則 `for:30s`）；查 `docker compose logs seed-metrics prometheus`；確認 seed 推的 `mysql_global_status_threads_connected{tenant="db-demo"}=190` ÷ `mysql_global_variables_max_connections=200` = 95% > db-demo 的 critical 閾值 90%（閾值是佔 max_connections 的 %，#3778）。
- **browser path（portal proxy 免 header）`/me` 401** → tenant-api image 缺 `--dev-bypass-auth`（見 §1 例外）；確認 tenant-api 啟動 log 有「DEV AUTH BYPASS ACTIVE」WARN。
- **image 拉不到 / arm64 emulation** → 新版可能尚未 publish multi-arch（見 §2）或 ghcr 權限問題。
- **紅燈本來有後來消失** → pushgateway 記憶體型；單獨重啟它會掉指標 → `docker compose up -d seed-metrics` 重推。
- **清乾淨重跑** → `make clean-local`（`down -v`）；bind-mount 的 `seed/conf.d/.git`（root-owned）若殘留，用 container `rm -rf`。

## 已知陷阱

> **環境層陷阱**（Docker exec、PowerShell 編碼、MCP timeout 等）集中在 [Windows-MCP Playbook § 已知陷阱速查](windows-mcp-playbook.md#已知陷阱速查)。本表僅列 Release 流程專屬的陷阱。

### PAT 權限矩陣

| Permission | Level | 用途 | 缺少時的症狀 |
|-----------|-------|------|------------|
| Contents | Read and write | git push, tag, **建立 Release** | push 被 reject / Release API 回 403 |
| Metadata | Read | 基礎 API 存取 | API 呼叫全部失敗 |
| Workflows | Read and write | push `.github/workflows/` | push 含 workflow 的 commit 被 reject |
| Packages | Read | 查詢 GHCR packages | GET packages 回 403（但 CI push 不受影響） |

### Release 流程陷阱

| # | 陷阱 | 解法 |
|---|------|------|
| 1 | Cowork VM 無法存取 `api.github.com` | GitHub API 操作改走 Windows MCP。詳見 [Windows-MCP Playbook #31](windows-mcp-playbook.md) |
| 2 | `gh` CLI 無法安裝（github.com 403） | 用 Windows MCP PowerShell 直接呼叫 REST API |
| 3 | CI 未觸發 | 確認 tag 格式：`exporter/v*`（exporter）、`tools/v*`（da-tools）。`v*` 不觸發 build |
| 4 | Chart.yaml 版號不匹配 exporter tag | CI 有 version gate；先 `make version-check` |
| 5 | Token 洩漏到 repo | **嚴格禁止** — 只存 `~/.git-credentials`，session 結束消失 |
| 6 | API URL 用舊 repo 名 `vibe-k8s-lab` | git push 有重導，但 **REST API 必須用 `Dynamic-Alerting-Integrations`**。詳見 [Windows-MCP Playbook #24](windows-mcp-playbook.md) |
| 7 | PAT 無 `packages:read` → 查不到 packages | 不代表 push 失敗（CI 用 `GITHUB_TOKEN`）；瀏覽器驗證 |
| 8 | `bump_docs.py` 更新 da-tools 版號但沒推 tag | 每次 release 後用 `git diff` 檢查 da-tools code change（見上方檢查清單） |
| 9 | ~~`v*` tag 觸發 exporter build~~ | 🗄️ 已歸檔（v* 不再觸發 CI）。詳見 [archive/lessons-learned.md](archive/lessons-learned.md) |
| 10 | `replace_all` 批次改版號誤改跨元件版號 | 改完後 `bump_docs.py --check` 驗證；手動確認 exporter 版號未被誤改 |
| 11 | Release `already_exists`（tag 已被 CI 或先前操作建立） | 先 GET `/releases/tags/<tag>` 取 `id`，再 PATCH `/releases/<id>` 更新 name + body |
| 12 | 合併版號時遺漏語義更新 | 全局 sed 改版號後，需手動校正：CHANGELOG（合併 section）、da-tools 版號表（Git Tag + 說明）、architecture 底部版本戳（日期 + 功能摘要 + CLI 命令數） |
| 13 | 刪除遠端 tag 會連帶刪除關聯 Release | `git push origin :refs/tags/v*` 刪除 tag 後，GitHub 自動刪除該 tag 的 Release；重推 tag 後須重新 `POST /releases` 建立 |
| 14 | ⛔ 已發布的版號不能重打（[#3848](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3848)） | `release.yaml` 寫 registry 與 GitHub Release 只經 `scripts/tools/dx/release_publish.py`，它先檢查再發布：映像正式 tag 已存在而 `org.opencontainers.image.revision` 不是這次的 commit（或沒有這個 label）、chart 逐檔比對不同，job 失敗，什麼都不寫。修正 → 經 PR merge 進 main → **升版號、打新 tag**。同一個 commit 的 run 失敗（例如網路斷掉）直接 re-run：已發布的映像與 chart 會被認出來而跳過；Release 資產**不覆蓋**——全在就不傳、全不在就全傳，只有一部分（上傳中途斷掉）時 job 失敗，先用 `gh release delete-asset <tag> <name>` 刪掉已上傳的那幾個再 re-run（重 build 的封存檔 bytes 不同，不能混用）。只有該 tag 的每條 job 都**還沒發布任何東西**（例如全被 Trivy 擋在 promote 之前）才可刪 tag、在新 commit 上重打同名 tag（下一節）；刪 tag 會連帶刪 Release（#13），要重建 |
| 15 | ~~`mkdocs gh-deploy` 連續失敗~~ | 🗄️ 已歸檔（workaround 已轉移至 Windows-MCP #29-30）。詳見 [archive/lessons-learned.md](archive/lessons-learned.md) |
| 16 | `bump_docs.py` 漏網規則 | 每次 release 前先跑 `bump_docs.py --what-if` 審計所有規則。新增 component 時須同步加入版號線（`--tenant-api` 等） |
| 17 | Rule Pack 計數混淆 | `rule-packs/` yaml 檔案數 ≠ pack 總數（後者另含 platform / liveness 等 ConfigMap-only pack）。**一律以 `platform-data.json` 的 `totals.packs` 為準，勿在文件寫死數字**（曾寫死 15，liveness 加入後即過期） |
| 18 | Cowork VM mount 製造 phantom lock | 詳見 [Windows-MCP Playbook #27](windows-mcp-playbook.md)。Release 場景的 workaround：fresh `git clone --depth 1` 到暫存目錄做 tag 操作 |
| 19 | 新 component 上線遺漏版號工具 | 新增 component 時，除了 `release.yaml` 加 job，還須：① `bump_docs.py` 加版號線 ② `validate_docs_versions.py` 加規則 ③ Dockerfile base image 驗證 |
| 20 | `latest` 可能倒退 | `latest` 指向「最後一個成功發布的 run」，不是最高版號：舊版號的延遲 re-run 或 backport 發布會把 `latest` 移回舊版（[#3848](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3848)）。發 backport 後若要 `latest` 回到最高版號，就再發一次最高版號線的新版 |

### Release-gate 陷阱（component `release.yaml` 實戰，v2.9.0 首次五線 GA）

每個 component job 在 tag push 後依序跑（**先掃再發布**，[#1278](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1278)）：`Verify Chart.yaml version matches tag` → build + push **候選 tag** `:candidate-<run_id>-<run_attempt>`（`id: build`）→ multi-arch verify（對 digest）→（有 chart 的）`helm package` + 封包內容檢查（只產本地 `.tgz`）→ `Install Trivy`（`scripts/ops/install_tool.sh trivy`，`toolchain/trivy.env` 的 sha256 釘版）→ `Publish image (#3848)`（`release_publish.py image`：先確認版號未發布〔陷阱表 #14〕，再展開候選 index、對**每個平台**各自的 digest 跑 Trivy〔**HIGH/CRITICAL hard gate**，`ignore-unfixed`；[#3898](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3898)：Trivy 拿到 index 只掃一個平台，arm64 以前未經掃描就發布〕，全過才〔da-tools / recipe-preview〕cosign 簽 digest、`docker buildx imagetools create` 把 `:latest`、`:v<version>` 依序指到同一 digest 並逐一回讀比對）→ `Verify image digest`（#445 L3，查正式 tag）→ `Publish Helm chart (#3848)`（`release_publish.py chart`，內含 `helm push`）／（da-tools）SBOM、archive、`release_publish.py assets`（GitHub Release，不覆蓋既有資產）。**任一步 fail abort 後續**；任一平台掃描紅燈時正式 tag、chart、簽章、Release 一件都不會出現。掃描本身（逐平台、版本、不可從外部調整）由 `tests/dx/test_release_publish.py` 守住，步驟順序由 `tests/ops/test_release_scan_before_publish.py` 解析 YAML 守住。

> **候選 tag 不清理（刻意）**：GHCR 的「版本」就是 digest，tag 只是掛在版本上的標籤；成功的 release 裡候選 tag 與正式 tag 掛在**同一個版本**上，刪「候選那個版本」等於刪掉剛發布的映像，而 GHCR API 沒有「只拿掉一個 tag」的操作。所以成功路徑上候選 tag 只是同一 digest 的無害別名。失敗路徑留下一個只有候選 tag 的孤兒版本：不是 `latest`、不被任何 chart 或文件引用、tag 名不是 semver（Renovate／semver 排序工具不會挑到它）。要清就另開 job 用 `actions/delete-package-versions`（需要 repo 對該 package 有 Admin 角色），只刪**沒有 `v*` tag** 的 `candidate-*` 版本——這是後續選項，目前不做。
>
> **何時重新評估（owner 拍板，2026-09-29）**：出現下列任一情況就開票做清理（建議形狀是獨立的排程 workflow，把刪除權限與發版 job 隔開）：① 第一次有 release 被 Trivy gate 擋下而留下孤兒版本；② 任一 package 的孤兒 `candidate-*` 版本累積到 3 個。量法（公開 package 可匿名）：對 `https://ghcr.io/v2/vencil/<image>/tags/list` 數 `candidate-` 開頭的 tag，扣掉與某個 `v*` tag 同 digest 的那些。⚠️ 過濾條件必須是「該版本**沒有任何** `v*` tag」，不能只看「帶 candidate tag」：GHCR 的版本就是 digest，可重現 build 會讓後來成功的 release 落在同一個 digest，只看 candidate tag 會把已發布的映像一起刪掉。孤兒映像在公開 package 裡任何人都拉得到，而它正是因為含可修 HIGH/CRITICAL 才被擋——這是選擇先不做時接受的殘留。
>
> **重打 tag 只限「還沒發布任何東西」**：掃描在 promote 之前擋下時沒有任何正式產物，patch 後刪掉 git tag、在新 commit 上重打同名 tag 即可——發布前的檢查問到 registry 回 404，當作第一次發布；舊 run 的候選 tag 不會被新 run 覆寫（`run_id` 不同）。⛔ 只要該版號的正式 tag 或 chart 已經出現過（`tools/v*` 一個 tag 有兩條 job，任一條 promote 了就算），就不能重打：檢查會讀到不同的 revision 而讓 job 失敗，只能升版號發新版（[#3848](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3848)）。
>
> **`latest` 與中途失敗**：要發布時 `latest` 先寫、版號 tag 最後寫。所以中途失敗留下的是「`latest` 已移動、版號 tag 不存在」，同一個 commit re-run 時版號仍視為未發布，會重新寫兩個 tag（re-run 是重 build，digest 會換成新的那個）。反過來，版號已發布時 re-run 什麼都不寫、`latest` 也不動。
>
> **第一次發布一個 repository**（下一次是 `charts/da-portal` 與 `recipe-preview`）：匿名查詢時 ghcr 對不存在的 repository 與私有的一樣回 401/403，所以發布步驟帶 `GITHUB_TOKEN` 再問一次。2026-11-13 實測（Actions run 43448765258，`packages: write`）：token 200、manifest `404 MANIFEST_UNKNOWN`，判為第一次發布。
>
> **發布步驟意外 rc 2（寫著 `refused with the given credentials`）時的手動處理**：owner 在本機用有 `read:packages`／`write:packages` 的 PAT 登入（`docker login ghcr.io`、`helm registry login ghcr.io`），先確認版號真的不存在，再照 wrapper 的順序發布，最後 re-run 失敗的 job，它會認出已發布而跳過。映像要用**失敗那次 run 掃過的候選 digest**，不要重 build：
>
> ```bash
> export REGISTRY_USERNAME=<user> REGISTRY_PASSWORD=<PAT>
> IMG=ghcr.io/vencil/<image>; VERSION=<x.y.z>; REVISION=<該 tag 的 commit sha>
> DIGEST=$(docker buildx imagetools inspect "$IMG:candidate-<run_id>-<run_attempt>" --format '{{.Manifest.Digest}}')
> python3 scripts/tools/dx/check_release_immutable.py image --ref "$IMG:v$VERSION" --revision "$REVISION"  # 必須印 ✅ publish
> cosign sign --yes "$IMG@$DIGEST"                                   # 只有 da-tools、recipe-preview（release.yaml 帶 --sign 的）
> docker buildx imagetools create --tag "$IMG:latest" "$IMG@$DIGEST"   # latest 先
> docker buildx imagetools create --tag "$IMG:v$VERSION" "$IMG@$DIGEST" # 版號最後
> docker buildx imagetools inspect "$IMG:v$VERSION" --format '{{.Manifest.Digest}}'  # 必須等於 $DIGEST
>
> # chart：用失敗那次 run 同一個 commit 重新 helm package 出來的 .tgz
> python3 scripts/tools/dx/check_release_immutable.py chart --tgz .build/<chart>-<x.y.z>.tgz --registry oci://ghcr.io/vencil/charts  # 必須印 ✅ publish
> helm push .build/<chart>-<x.y.z>.tgz oci://ghcr.io/vencil/charts
> ```
>
> `<run_id>`、`<run_attempt>` 是失敗那次 run 的編號（Actions 頁面網址與 attempt 數）；cosign keyless 在本機會開瀏覽器走 OIDC，簽章身分因此是 owner 而不是 workflow——客戶若以 workflow 身分驗章，這一版要在 Release 說明裡註明。

v2.9.0 首次真實五線 release 連續觸發下列三類：

| # | 陷阱 | 解法 |
|---|------|------|
| R1 | **罕跑 gate 的 latent bug 首發** — #445 digest-verify 的 `skopeo login --authfile` 吃空 `mktemp` authfile → `unexpected end of JSON input`。此 step 過去只在 platform-only（v2.8.1）/ pre-#445（v2.8.0）release 沒真跑過 | login 前 seed `{"auths":{}}`（已修於 `verify_release_digest.sh`）。**教訓**：只在稀有路徑跑的 gate，加版號前用合成 input 演練一次 |
| R2 | **tenant-api chart `version` ≠ tag** → `Verify Chart.yaml version matches tag` fail（`Chart.yaml version (2.9.7) != tag (2.9.0)`） | tenant-api 以自己的 chart 版號發版（見 Step 3 ⛔ 框）。打 tag 前 `grep '^version:' helm/<comp>/Chart.yaml` 對齊 |
| R3 | **新揭露 CVE 卡 Trivy gate** — 上次乾淨掃描後才落地的可 fix HIGH/CRITICAL 會在 release 當下擋下。v2.9.0 連撞 3 組：Go stdlib（CVE-2026-42504）、nginx RCE+DoS（CVE-2026-9256 / 49975）、golang-jwt（CVE-2025-30204） | fixable HIGH/CRITICAL **一律 patch 不 exempt**（base image / toolchain / dep bump）。用下方本地預驗避免每修一個就燒一輪 CI |
| R4 | **>3 個 tag 一次 push → release.yaml 0 觸發** | 逐個 push（見 Step 3） |

**本地 Trivy 預驗 recipe** — 重打 tag 前在本機證明 image 乾淨（與 release gate 同設定），避免每修一個 CVE 燒一輪 CI：

```bash
# Total: 0 / grep -c 為 0 = 會過 release gate
docker build -q -t <comp>-verify -f components/<comp>/Dockerfile .   # 或 components/<comp>/app
docker run --rm -v //var/run/docker.sock:/var/run/docker.sock aquasec/trivy:latest image \
  --severity HIGH,CRITICAL --ignore-unfixed --quiet <comp>-verify | grep -c "CVE-"
# 含 base+hardening 的（如 da-portal：apk upgrade + nginx-module 移除）用其 Dockerfile 實 build 再掃，
# 殘留 transitive CVE（如 libxml2）會被 module 移除清掉，比裸 base scan 準。
```

### Follow-up PR / Stacked PR 陷阱

當需要連續開多個小 PR 修 CI（例如從一個大 PR 的 triage 結果拆出 N 個 root-cause 修復），很容易踩到 GitHub 本身的「stacked PR」邊角案例。以下陷阱在 v2.6.0 CI 穩定化期間實測確認。

| # | 陷阱 | 根因 | 解法 |
|---|------|------|------|
| 20 | `gh pr merge --squash --delete-branch` 會**自動關閉** stacked 在其上的 child PR | GitHub 在 base branch 被刪時把依賴它的 PR 置為 `CLOSED`（不是 retarget），且該狀態的 PR **無法用 `gh pr reopen`** 重開（GraphQL 回 `Could not open the pull request`） | ① merge parent 時**不要**用 `--delete-branch`，先手動 `gh pr edit <child> --base main` 把 child 改 target 到 main，再 delete parent branch；或 ② 預期 child 會被關，直接用相同 head branch `gh pr create` 開新 PR（branch 還在 origin，commits 不會丟） |
| 21 | Stacked PR 的 `docs-ci.yaml`（以及任何 `pull_request.branches: [main]` filter 的 workflow）**完全不觸發** | PR base 不是 main → `branches:` filter 把事件全部濾掉。只有無 filter 的 workflow（如 `commitlint.yaml`）會跑 | 驗證 stacked PR 的 docs-ci 唯一路徑 = 先 merge parent。規避：stacked PR 不要期待在 merge 前跑到完整 docs-ci；用 parent PR 上的相同 commit tree 當 proof（amend 只改 message、不改 tree 時，先前的 CI 結果仍然有效） |
| 22 | ⚰️ **此陷阱已不存在**（原文：`scope-enum` allowlist 不含 `lint`） | 本列上一版把 enum 抄成散文（「只允許 `exporter, tools, docs, rule-packs, ci, k8s, helm`」七個值），而 SSOT 實際遠不止那七個（`lint` / `dx` 都在內），照它寫 `fix(tools)` 反而是錯的建議。⛔ **這裡不再複製那份清單，也不寫「共幾個」**——複製出來的第二份必然先腐爛，而「共幾個」是同一個錯換個形式：本列改寫時就順手寫了一個數字，當場就是錯的，被 review 抓出來。本列是活例 | scope 的 SSOT 是 [`.commitlintrc.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.commitlintrc.yaml) 的 `scope-enum`，改 scope 前直接讀它。⚠️ 編號保留（不刪列、不重編）是因為第 33 列以「陷阱 #26 / #30」形式交叉引用本表 |
| 23 | ⚰️ **此陷阱已不存在**（原文：改 PR title 後 commitlint 不重跑） | `commitlint.yaml` 的 `pull_request.types` 已含 `edited`，改標題就會重跑 | 只改標題：改完等 `commitlint` 自己重跑即可。只有底下某個 commit 的 header 也不合規時，才需要 amend 那個 commit 再 push |
| 24 | Rebase stacked branch 到 main 時 parent 的 commit「消失」 | Parent 已 squash-merge 進 main，squash commit 和原 branch 的 commit SHA 不同。Git rebase 偵測 tree 相同 → skip (`skipped previously applied commit`) | 這是**預期行為**，不是錯誤。`git log --oneline` 應該只剩 child 自己的 commit + main HEAD（squash commit）。`--reapply-cherry-picks` 反而會造成 duplicate |
| 25 | ⚰️ **此陷阱已不存在**（原文：commit body 每行超過 100 字元會被擋） | #4224 A6 起只有 header 有長度上限（100，含 squash 加上的 ` (#N)`），內文與 trailer 行不限長；規則只在 `pr_preflight.py` 一處，見 [`commit-convention.md`](commit-convention.md) | 用 Windows 寫訊息檔時仍**必須 UTF-8 無 BOM**（`UTF8Encoding(false)`），否則 git 會把 BOM 當成訊息第一個字元 |
| 26 | `pre-commit run changelog-lint` 在 PR 上恆失敗 | `generate_changelog.py --check` 呼叫 `git describe --tags --abbrev=0` 取最新 tag 再走 `<tag>..HEAD`。`actions/checkout` 預設 `fetch-depth: 1` 沒有 tags 也沒有歷史 → `get_latest_tag()` 回 `None` → 降級成只驗 HEAD（PR 上是 GitHub 合成的 merge commit，不是 conventional commit） | 在 `Lint` job 的 checkout step 加 `with: fetch-depth: 0`。這個陷阱也套用到任何需要 walk tag 或比 base SHA 的 workflow（例如 `changelog-lint`、`version-diff`、any `git log --since-tag` 類腳本） |
| 27 | `npm ci` 在 `Smoke Tests (Chromium)` 立即失敗 `Missing: <pkg> from lock file` | `package.json` 加了新 dep 但忘記 regen lockfile。`npm ci` 嚴格要求兩者一致，`npm install` 不會（會悄悄 update lockfile 並成功） | 本地跑 `npm install --package-lock-only` 或 `npm install` 重新 resolve 後 commit 更新後的 `package-lock.json`。CI 用 `npm ci`（非 `npm install`）的 workflow 必須配對 drift detection，否則修 `package.json` 的 PR 會長期失敗而沒人察覺 |
| 28 | `doc-map-check` 在 Lint job 第二個 step 擋住後續所有 hook（包括 `changelog-lint`） | （已解，#5021 PR-4）當時 ci.yml 的 `Lint` job 用 `bash -e` 逐行跑 `pre-commit run <hook> --all-files`，早期失敗的 hook 會 mask 後面的 hook。現在由 `scripts/ops/ci_lint_hooks.py` 逐一跑完全部 hook、最後列出所有紅的 | triage「Lint job 為什麼失敗」時看 log 最後的 `red:` 清單，每個 hook 的輸出在各自的 log group 裡。對 drift 類 hook（doc-map / tool-map / platform-data / rule-pack-stats）的修法統一是跑對應 `--generate` 後 commit；對 changelog-lint 類則要改 workflow（見 #26） |
| 29 | Rule-pack alert rules 缺 `tenant` label（v2.6.0 前 CI 不擋，累積成 governance debt） | `.github/custom-rule-policy.yaml` 的 `required_labels: [tenant]` 由 `lint_custom_rules.py` 檢查。v2.6.0 前它只在 path-filtered 的 `validate.yaml` 跑，累積到 14 個 rule-pack、95 條 alert 缺 `tenant`。**現況**：`ci.yml` 的 `Lint Rule Packs` job 不帶 path filter、每個 PR 都跑，缺 `tenant` 是 ERROR，`--ci` 下 rc 1。它是否在 required checks 裡，查 `GET /branches/main/protection` | 加 `tenant: "{{ $labels.tenant }}"` 到每條 alert rule 的 `labels:` block。此 template 在 alert 觸發時從底層 PromQL vector 的 `tenant` label 解析（每條 alert 都 `group_left` 去 `tenant_metadata_info`）。批次修法避免 `sed -i`（dev-rule #11 禁用於 FUSE mount），用 Python 逐 file 走 YAML AST + 行基礎插入保留格式 |
| 30 | `Lint Documentation` job 也受 #26 的 fetch-depth 陷阱影響 | PR #9 只修了 `Lint` job 的 `fetch-depth: 0`，但 `lint-docs` job 也跑 `make lint-docs` → `validate_all.py --only ...,changelog,...`，同樣會 call `generate_changelog.py --check` 走 `<tag>..HEAD`。shallow clone 沒 tags 導致每個 PR 都 fail（PR #10/#11 的 checks 都看得到），但沒人發現因為其他 `Lint Documentation` 的 drift 類子檢查早就在 fail，大家以為是同一個問題 | 跟 #26 同一 fix：在 `ci.yml` 的 `lint-docs` job checkout step 加 `with: fetch-depth: 0`。通用法則：**所有跑 `git describe` / `git log <ref>..HEAD` 的 CI step 都需要 `fetch-depth: 0`**，包括 lint、docs lint、version diff、changelog generator、release note 生成器 |
| 31 | Governance lint 只存在於 path-filtered workflow → 不算 branch protection required check → debt 持續累積 | `lint_custom_rules.py` 本來只在 `.github/workflows/validate.yaml` 的 `validate-config` job 裡執行，而 `validate.yaml` 有 `on.pull_request.paths: [rule-packs/**, ...]` filter。GitHub branch protection 對 path-filtered job 有雙重坑：① job 不一定每次 PR 都跑 → 沒跑時標記為 "skipped" 不是 "success"，不能當 required check；② 就算加進 required 清單，skipped 也不算通過，反而擋住無關 PR → 運維上大家就乾脆不加進 required 清單，governance lint 變成純 advisory。v2.6.0 PR #11 處理的 95 條缺 `tenant` label 就是這樣累積 14 個 rule-pack 的 | **通用法則：governance lint 必須落在無 path filter 的 workflow 裡**。具體做法：在 `ci.yml`（或其他 every-PR-every-push workflow）新增獨立 job 跑同一份 lint script（見 PR #14 的 `lint-rule-packs` job），job 名字加進 branch protection required status checks。`validate.yaml` 可保留原 step 作為額外保險（path filter 下的 duplicate 代價 ~20 秒，可接受）。不要把 governance lint 藏在 `needs:` 鏈後面，否則前置 job 失敗時 lint 不會跑 → 看起來「通過」其實只是 skipped |
| 32 | Squash-merge 保留原 PR title → 非 conventional commit → 所有後續 PR 的 `changelog-lint` 永久紅燈 | `gh pr merge --squash` 以 PR title 為 squash commit subject。PR 開時 title 如果不符合 `type(scope)?: desc` 格式（例：PR #2 的 `Docs/harness hardening`），merge 後 main 上就多一個非 conventional commit。後續任何 PR 跑 `generate_changelog.py --check` 走 `<latest-tag>..HEAD` 都會踩到這顆 → 不是 regression 是每條新 PR 都炸。要修得「改 main 歷史」這種破壞性動作才能根治 | **預防**：PR title 在開 PR 時就強制通過 commitlint（`commitlint.yaml` 的 `Validate PR title` step 已做，但如果 PR 是改過 title 沒推新 commit，`pull_request.types` 要包含 `edited` 否則不重跑——見 lesson #23）。**補救**：本 repo 走「ignore list」路線——`.changelog-lint-ignore` 列出已 land 的壞 SHA（一行一個，`#` 註解），`generate_changelog.py --check` 讀取並以 informational 方式略過。適用於「改 main 歷史代價 > 走例外清單代價」的情境（已 merged 且下游有人 fork/tag 的 commit）。條目只在它的 commit 還落在 `<最新 tag>..HEAD` 視窗內時有效（tag 取自 `git describe --tags --abbrev=0`，任何一條發布線的 tag 都算）；cut tag 越過它之後 `--check` 會紅，直到刪掉那行，解析不到或不在 HEAD 歷史上的條目同樣紅（#5021） |
| 33 | `docs-ci.yaml` 的 `drift-checks` job 是 `fetch-depth: 0` 通用法則的最後漏網 job | 陷阱 #26 / #30 已經修了 `ci.yml` 的 `Lint` / `lint-docs` 兩個 job，但 `docs-ci.yaml` 有獨立的 `drift-checks` job（run `validate_all.py --only versions,tool_map,doc_map,rule_pack_stats,changelog,...`），它同樣 call 到 `generate_changelog.py --check`。這個 job 在 PR #17 / #18 兩次連續紅燈 `✗ changelog ... (Exit code: 1)` 都沒人發現原因——因為錯誤訊息只有 exit code，而 hosted runner 走 `refs/pull/N/merge` 合成 commit + `fetch-depth: 1` 的組合讓 `git describe --tags --abbrev=0` 找不到 `v2.6.0`。兩個 PR 都「穿紅燈 merge」，直到 PR #19（本 repo 的 drift-detection fix PR）才根治 | **修法**：在 `docs-ci.yaml` 的 `drift-checks` step 加 `with: fetch-depth: 0`。**通用法則再強調**：每次新增 workflow job 都要問「這個 job 會不會 call 到 `git describe` / `git log <ref>..HEAD` / `git merge-base`？」——若會，checkout step 必須 `fetch-depth: 0`。**Grep 自我檢查**：`grep -rn 'actions/checkout@' .github/workflows/ | grep -v 'fetch-depth'` 找所有沒指定 depth 的 job，對每個 job 逐一 audit 是否安全 |
| 34 | Branch protection required check list 不包含 `drift-checks` → 連續兩個 PR 穿紅燈沒觸發人介入 | v2.6.0 前 `main` 沒設 branch protection，任何紅燈都可以 admin merge。PR #18 merge 後才第一次設 protection（17 個 required checks），但當時 drift-checks 還在 fail（陷阱 #33 的 pre-existing bug），如果把它列進 required 會導致 PR #19 本身無法 merge（雞生蛋問題）。**解法**：protection v1 刻意**先不包含** drift-checks，等 PR #19 把 drift-checks 修綠後，protection v2 再加入它。**通用法則**：新建 branch protection 時，required check 列表只放「當下確定綠且無 pre-existing issue」的 check；修復中的 check 等下一次 protection bump 再加入。避免首次設 protection 即 self-block 的循環依賴 |

**操作範例**（來自 v2.6.0 期間的 PR #3 → PR #4 → PR #5 事件）：

```bash
# 錯誤路徑（實際發生）：
gh pr merge 3 --squash --delete-branch --admin      # ← --delete-branch 砍了 stacked PR #4 的 base
gh pr reopen 4                                       # ← GraphQL: Could not open the pull request
# 不得不開替代 PR #5

# 正確路徑（未來照做）：
gh pr edit 4 --base main                             # 先把 child retarget 到 main
gh pr merge 3 --squash --admin                       # 不帶 --delete-branch
git push origin --delete ci/fix-docs-workflow-cli-drift  # 事後手動刪 parent branch
# PR #4 會進入 synchronize 事件並跑完整 docs-ci（base=main 通過 branches filter）
```

> **PowerShell 環境陷阱**（JSON body 編碼、CJK 亂碼、PSObject 序列化、長 body timeout、`Invoke-RestMethod` timeout、BOM 問題）統一見 [Windows-MCP Playbook § PowerShell REST API](windows-mcp-playbook.md#powershell-rest-apigithub-等) 及 [§ 長 Body 的建議做法](windows-mcp-playbook.md#長-body-的建議做法)。

## PR CI 診斷流程

> **觸發情境**：Cowork VM proxy 封鎖 `api.github.com`（見 [Windows-MCP Playbook Pitfall #31](windows-mcp-playbook.md#已知陷阱速查)）**且** `gh` CLI 不在當下 shell PATH（#49）時，要從 Windows 側走 `curl.exe` + REST API 排查 PR 上的 check 失敗。`gh pr checks` 可用時仍優先走 `gh`。
>
> **設計原則**：本節只列「`gh` 擋在外面時該打哪幾個 endpoint」；環境層陷阱（BOM / timeout / PATH / quoting）一律轉指到 windows-mcp-playbook 對應 pitfall row，避免 drift。

### 四段 REST API 排查鏈路

所有 endpoint 都以 `https://api.github.com/repos/{owner}/{repo}` 為 base。用 Windows 側 `curl.exe -H "Authorization: Bearer $PAT" -H "Accept: application/vnd.github+json"` 呼叫。

1. `GET /pulls/{pr_number}` — 讀回 `head.sha`（後續呼叫的 `{sha}`）+ `mergeable` + `mergeStateStatus`（值為 `DIRTY` 常見於 stacked PR base 被 squash-merge 後，見 [Windows-MCP Pitfall #56](windows-mcp-playbook.md#已知陷阱速查)）。
2. `GET /commits/{sha}/check-runs` — 列出該 commit 上所有 check run。每個 run 有 `id` / `name` / `status` / `conclusion`。找 `conclusion == "failure"` 的 run。
3. `GET /actions/runs/{run_id}/jobs` — 若 check 是 GH Actions 跑出來的，用 run_id（從 check run 的 `details_url` 反查或直接 `gh run list` 對齊）拿到 job list 與失敗 step index。
4. `GET /check-runs/{check_run_id}/annotations` — 拿行級註記（`path` / `start_line` / `message`）。**這是拿實際 error message 的正路**——`/actions/jobs/{job_id}/logs` 經常回 **403 Forbidden**（見本節下方 Trap #24），annotations endpoint 不受此限制。

### 已知陷阱

| # | 情境 | 處置 |
|---|------|------|
| 24 | `GET /actions/jobs/{job_id}/logs` 回 403（即使 PAT 帶 `actions:read`） | 改呼 `/check-runs/{check_run_id}/annotations`；annotations 已收斂 human-readable 行級 error，多數情境夠用。要完整 raw log 只能透過 GitHub UI 下載 |
| 25 | PowerShell 寫 commit message file 帶 BOM → commitlint 三層 fail | **✅ Codified（v2.8.0 PR #56）**：`scripts/tools/dx/pr_preflight.py::detect_commit_msg_bom()` BOM-first precedence 偵測 + 寫檔正解提示，commit-msg hook 直接 exit 1 擋下不流到 commitlint。寫檔正解：`[IO.File]::WriteAllText($p, $m, [Text.UTF8Encoding]::new($false))` 或 Git Bash `printf '%s\n' "$msg" > file`。原 RCA / recovery SOP → [`archive/automation-origins/trap-61-bom.md`](archive/automation-origins/trap-61-bom.md)（同 [Windows-MCP Pitfall #61](windows-mcp-playbook.md#已知陷阱速查)）|
| 26 | `Invoke-RestMethod` timeout 60s → PR list 抓不完 | Desktop Commander MCP 對 PowerShell 有 60s 硬 timeout。改 `curl.exe --data-binary @file`（見 [Windows-MCP Pitfall #28](windows-mcp-playbook.md#已知陷阱速查)）；讀取 API 同樣用 `curl.exe` 吐到暫存檔再 `Get-Content \| ConvertFrom-Json` |
| 27 | `gh pr checks` 的 JSON 沒有 `conclusion` 欄位 | 用 `bucket`（值：`pass` / `fail` / `pending` / `skipping`），見 [Windows-MCP Pitfall #50](windows-mcp-playbook.md#已知陷阱速查) |
| 28 | `mergeStateStatus: DIRTY` 下 `on: pull_request` workflow 靜默不跑 | 不是 workflow 壞掉，是 GH 無法合成 merge-ref。Windows 側 `git rebase origin/main && git push --force-with-lease` 清掉重複 commits；詳見 [Windows-MCP Pitfall #56](windows-mcp-playbook.md#已知陷阱速查) |

### 最小可用診斷範本（Windows 側 PowerShell）

```powershell
$env:GH_TOKEN = (gh auth token)   # or 從 credential manager 取
$base = "https://api.github.com/repos/OWNER/REPO"
$pr   = 48
$head = (curl.exe -s -H "Authorization: Bearer $env:GH_TOKEN" `
          -H "Accept: application/vnd.github+json" `
          "$base/pulls/$pr" | ConvertFrom-Json).head.sha
$runs = curl.exe -s -H "Authorization: Bearer $env:GH_TOKEN" `
          "$base/commits/$head/check-runs" | ConvertFrom-Json
$fails = $runs.check_runs | Where-Object { $_.conclusion -eq 'failure' }
foreach ($r in $fails) {
  curl.exe -s -H "Authorization: Bearer $env:GH_TOKEN" `
    "$base/check-runs/$($r.id)/annotations" | ConvertFrom-Json |
    Select-Object path, start_line, message
}
```

> `gh` 可用時仍優先 `gh pr checks <pr> --json name,bucket,state,link` 走官方路徑；這節只在 REST fallback 時派用場。

## 上版前品質驗證清單（Pre-release Checklist）

每次大版號 release 前，依序執行以下檢查。此清單同時作為 AI Agent 的標準操作程序。

### Phase 1: 資產完整性

1. 🛡️ **doc-map / tool-map / test-map 同步** `[已自動化於 hook: doc-map-check, tool-map-check]`
   ```bash
   python3 scripts/tools/dx/generate_doc_map.py --check --include-adr
   python3 scripts/tools/dx/generate_tool_map.py --check
   # test-map: 確認 tests/ 下每個 test_*.py 都有對應的 source module
   ```
   目標：無孤兒文件（doc-map 有但實際不存在）、無遺漏文件（存在但 map 未收錄）

2. **test-coverage-matrix.md 現況更新**（手動）
   確認「進階場景與測試覆蓋」中的場景列表、工具引用是否反映最新版本。

3. **Backlog + Roadmap 衛生**（手動）
   - `dx-tooling-backlog.md`：只保留未完成項目。已交付功能從 backlog 徹底刪除（CHANGELOG 是唯一的交付紀錄）
   - `roadmap-future.md`：只保留「計畫中」和「探索方向」。已完成項目不留存——版本演進表和 CHANGELOG 負責展示歷史
   - `architecture-and-design.md` §5 摘要表：同步更新，確保與 roadmap 一致
   - 可新增本版開發過程發現的未來方向

### Phase 2: 文件品質維護

> **設計原則**：每份文件有明確職責，不重複。README 做「為什麼 + 怎麼開始」，Roadmap 做「接下來」，CHANGELOG 做「做過什麼」，Playbook 做「怎麼不踩坑」。文件膨脹的根因是職責模糊——同一件事在多處描述。

4. **文件簡潔性檢查**
   - README（root）：維持 ~190 行以內，「5s→30s→5min」漸進式揭露結構完整
   - `docs/index.md`：維持 ~140 行以內，專注 MkDocs 導航入口角色
   - `architecture-and-design.md`：Hub 文件 ≤ 250 行，細節在 spoke 文件
   - 新增內容時先問：「這屬於哪份文件的職責？」而非「放哪裡最方便？」

5. 🛡️ **敘述風格一致性** `[部分自動化於 hook: repo-name-check, bilingual-structure-check]`
   - 禁止代號/暗語進入文件（如「場景 A/B」）——用描述性名稱（如「中央評估/邊緣評估」）
   - 禁止推銷語言進入 repo（[`dev-rules.md` §6](dev-rules.md)）
   - 數字引用（場景數、工具數、Rule Pack 數）與 `platform-data.json` / `tool-registry.yaml` 對齊

6. **Playbook 經驗回寫**
   回顧踩坑經驗，只記錄**跨版本可復用**的教訓。判斷標準：「下次開發時如果沒看到這條會再踩一次嗎？」是才寫。不為寫而寫。

### Phase 3: 架構文件一致性

7. **architecture-and-design.md + ADR 審核**
   - 確認 arch doc 與 ADR 不過度重疊（arch doc 放設計概覽，ADR 放決策紀錄與取捨）
   - 確認 arch doc 所有 §N 編號連續且 Mermaid 圖同步
   - 若 arch doc 超過 1,200 行，評估拆分或精煉

8. 🛡️ **README 連結 + 導航完整性** `[已自動化於 hook: doc-links-check]`
   - `check_doc_links.py` 零 broken links
   - README 的「為什麼要用」和「怎麼開始」路徑清晰
   - 場景數、工具數、Rule Pack 數等數字與實際一致

9. 🛡️ **計數準確性** `[已自動化於 hook: version-consistency]`
   - 工具數、Rule Pack 數、hook 數等由 `make version-check` 對帳（規則清單是 `bump_docs.py` 的計數規則），落在 README 與 `dev-rules.md`
   - 場景數、CLI 命令數**不在**自動對帳範圍，仍需人工與 CHANGELOG 核對
   - 發版不動 AI 檔：`AGENTS.md`／`CLAUDE.md` 不寫版號與計數，平台版號正本是 `mkdocs.yml` 的 `extra.platform_version`（[#5041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5041)）

### Phase 4: 版號 + 品質閘門

10. 🛡️ **版號治理**（⛔ 硬性要求）`[已自動化於 hook: version-consistency]`（frontmatter 版號不在 hook 裡，由 `make lint-docs` 檢查，pre-tag 會跑）
    ```bash
    make version-check              # 全 repo 版號一致性 — 必須 ✅
    make bump-docs                  # 若需更新 — 必須完全覆蓋
    python3 scripts/tools/lint/check_frontmatter_versions.py --fix   # frontmatter 批次更新 — 必須 0 failed
    ```
    **任何版號不一致進入下一步都是致命風險。必須全數修正才能推送。**

11. **品質閘門**
    ```bash
    pre-commit run --all-files                           # auto stage
    pre-commit run --hook-stage manual --all-files        # manual stage
    python -m pytest tests/ -m "not slow" --ignore=tests/federation-e2e -q   # 同 CI；slow 由 nightly-slow-tests.yaml 跑
    ```

### Phase 5: 收尾

12. **收尾改動走一支 release PR**
    本版的收尾改動（CHANGELOG distill、版號）放在同一支 PR，以 squash merge 進 main，讓 main 上是一個語義完整的 release commit。CHANGELOG 以全局角度更新，不囉嗦不遺漏。

13. **CHANGELOG 真實性檢查**
    逐條確認 CHANGELOG 提到的功能確實存在、數字準確、檔案路徑可訪問。

14. **等待 Owner 確認**
    停下來等主人 review + 提供臨時 GitHub token。Token 不記錄到任何 repo 檔案。

15. **推送前：驗證 base image + Chart.yaml**
    ```bash
    # Dockerfile base image 必須在 Docker Hub 存在（CI build 階段才會 fail，太遲了）
    docker manifest inspect <每個 Dockerfile 的 FROM tag> > /dev/null
    # Chart.yaml version 必須與即將推的 exporter/v* tag 一致
    grep "^version:" helm/threshold-exporter/Chart.yaml
    ```

16. **推送 + 等 CI 全綠 + Release**
    - release PR merge 進 main 後，對 main HEAD 推對應 tag
    - **等所有 Release workflow 完成並 success 後**才建 GitHub Release
    - 若 CI 失敗：同一個 commit 的暫時性失敗直接 re-run；要改 code 的，修正走新的 PR merge 進 main，再依本檔「Release 流程陷阱」表的 #14——該版號已有東西發布就升版號，什麼都還沒發布才可重打同名 tag
    - GitHub Pages 部署確認
    - 建立 GitHub Release（英文敘述）

## 版號合併流程

多版本未對外釋出時可合併為單一版號。步驟：

1. **CHANGELOG**: 合併 section 為一個條目（feature 按邏輯分組、da-tools CLI 命令數累加、測試數取最終值）
2. **全局替換**: `sed -i 's/OLD/NEW/g'` 所有 `.md`、VERSION 檔案（排除 CHANGELOG，需手動合併）
3. **語義校正**（sed 無法自動處理）：
   - da-tools README 版號策略表：Platform Git Tag、da-tools 說明（累加新命令）
   - architecture-and-design 底部版本戳：日期、功能摘要、CLI 命令數區間
   - CHANGELOG 測試表：基線版對齊前一版（如 → v1.10.0，非 → v1.10.0）
4. **驗證**: `grep -rn "OLD_VERSION"` → 0 命中；`bump_docs.py --check` → ✅

## 相關資源

| 資源 | 相關性 |
|------|--------|
| ["GitHub Release — 操作手冊 (Playbook)"](github-release-playbook.md) | ⭐⭐ |
| ["測試注意事項 — 排錯手冊 (Testing Playbook)"](testing-playbook.md) | ⭐⭐ |
| ["Windows-MCP — Dev Container 操作手冊 (Playbook)"](windows-mcp-playbook.md) | ⭐⭐ |
