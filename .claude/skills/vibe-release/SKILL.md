---
name: vibe-release
description: Vibe 多線版號 release 收尾 SOP — CHANGELOG distill + project-face refresh → 未發布 draft advisory 檢查 → make pre-tag → 各線 tag push → 每條線一個 gh release。Use when wrapping a Vibe release：user 說「release 收尾 / 進入 phase e / 準備 release」、問「release 準備好了嗎」、branch 名 `chore/v*-release-wrapup`、或動到 `make pre-tag` / 各線 tag push / `gh release create`。延伸 #474 Layer 3 的 inline checklist 為系統化流程。
---
<!-- 此檔為產生物，來源 .agents/skills/vibe-release/SKILL.md —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->

# vibe-release — 多線版號 release 收尾

完整步驟、distribution artifacts、benchmark gate、踩坑見 [`github-release-playbook.md`](../../../docs/internal/github-release-playbook.md)。本 skill 是**收尾 agent 紀律**的濃縮：四條規則（Rule 1–3 源自 v2.8.0 收尾踩的 2 個 release blocker；Rule 4 源自 #1269 — draft advisory 不在任何會被例行掃到的清單裡），加 release-type 分流。

## 何時觸發

release-wrap-up 情境（**非**一般 dev）：「release 收尾 / 進入 phase e / 準備 release」、「release 準備好了嗎」、`chore/v*-release-wrapup` branch、`make pre-tag` / 各線 tag push / `gh release create`。

## Release-type 分流

| 類型 | 範例 | 推哪些 tag |
|---|---|---|
| **GA**（component 有變更） | v2.8.0 | 有 code change 的線＋平台 `v*`。⛔ 線的清單以 `.github/workflows/release.yaml` 的 `on.push.tags` 為準，這裡不列舉（recipe-preview 隨 `tools/v*`，#1040） |
| **Interim DX**（僅平台 / 內部工具） | v2.8.1 | 通常只 `v*`（platform tag）；component binary 不變則不推其 tag |
| **Hotfix** | 假想 v2.8.2 | 受影響 component tag（觸發 build/image）**＋ 平台 `v*` tag**（見下「錨點鐵則」） |

**錨點鐵則**：平台 `v*` tag **不觸發 build，但它是 GitHub Release 的錨點**——release body（含 hotfix 的「what changed」）與**客戶下載 binary 的入口**都掛在平台版號上（playbook Step 3 / line 171）。所以**任何**有 release notes 的發布（含只動單一 component 的 hotfix）都要推平台 `v*` tag；CHANGELOG 是平台版號文件，hotfix 改了它＝平台版號 bump，與「版號不變不推」一致。

**hotfix 的段落要回到 main**：從 release 分支推的 hotfix 平台 tag（例如 v2.9.1）不在 main 的歷史上，main 的 `CHANGELOG.md` 不會自己有那一段。推 tag 後開一支到 main 的 PR，把段落原樣帶過來（`git show vX.Y.Z:CHANGELOG.md`）。`changelog-tag-parity` 在 main 上沒有改到 CHANGELOG 的 PR 只發 warning，任何改到 CHANGELOG 的 PR（最晚是下一次 release 收尾）會被它擋下，直到段落補上（#4294）。

**段落日期 = tag 所指 commit 的 UTC 日期**（#4396）：收尾 PR 寫的 `(YYYY-MM-DD)` 是預估，`make pre-tag` 的 `changelog-release-date` 在它與 HEAD 的 UTC 日期不符時印 ⚠️（不擋）。tag 推上去後 `changelog-tag-parity` 若為日期發 warning 或轉紅，開 PR 把段落日期改成訊息給的日期，不動 tag。主檔與 `CHANGELOG-archive.md` 一起對帳；沒有 tag 的段落只能以 `lint-exemptions.toml` 裡附理由的 `changelog-tag-parity` 條目存在（`match` 是該段標題的 `## [vX.Y.Z]`）。

**鐵則**：版號*內容*不變的 component **不推**其 component tag（dev-rule #7）。但平台 `v*` 因 release-notes 變動幾乎總是 bump（除非該 component 自帶獨立 release）。

## 收尾流程

### 1. CHANGELOG distill + **project-face refresh**（Rule 2）

⛔ **先組裝片段**（#2102）：還沒發布的變更都在 `changelog.d/`，`[Unreleased]` 已凍結且是空的（凍結前的條目已在 #2109 改寫成片段）。跑 `python3 scripts/tools/dx/generate_changelog.py --assemble`（依 section → topic → created 排好的原料；同一個 issue 有多份片段會印提醒），濃縮成 `## [vX.Y.0]`（插在 `[Unreleased]` 之下），然後 `git rm` 已組裝的片段檔（`changelog.d/README.md` 留著）。還留著的片段會讓 `make pre-tag` 的 `changelog-fragments-consumed` 擋下：它要不是漏進這一版的 release note，就是會在下一版被再組裝一次。

`[Unreleased]` → `## [vX.Y.0]` 時，**同步刷新門面**（CHANGELOG 是版本切片，README / architecture-and-design 是 release 之間客戶/架構師看的門面）：

- **README.md / README.en.md**（廣度，SRE/DevOps evaluator）：version badge + 雙語/tool/doc count badge（`make version-check` 對照、漂了用 `make sync-counts` 寫回）+ 新支柱在既有結構提及（不為單次 release 重構）
- **architecture-and-design.md / .en.md**（深度，架構師/貢獻者）：§Roadmap 當前版翻「In Development → Shipped (YYYY-MM-DD)」+ 加 next-version 方向列（**link milestone 不列 issue**）+ 重大新類別加架構圖
- **區分受眾**：README =「前 30 秒 value prop」；arch-and-design =「30 分鐘理解架構」，別兩處鏡像同內容

### 2. Roadmap v.next = **link milestone 不複製 issue list**（Rule 3）

issue triage 每天動、docs 月級更新——靜態 issue list 幾天就說謊。roadmap 拆三段：(1) vX.Y.0 delivered 靜態成就；(2) v.next 方向 + **單一 live milestone link** + 3-5 focus bullet；(3) 長期願景。docs = SSOT for「打算做什麼」，milestone = SSOT for「正在做什麼」，不同抽象層故不漂移。

### 3. 未發布的 draft security advisory 檢查（Rule 4）

✅ **這一條自 #1295 起已機械化**：`make pre-tag` 會跑 `draft-advisory-check`，有 draft 就中止並印出清單。`gh` 缺席或查詢失敗**也**中止（「查不到」不得被讀成「沒有」）。所以人工跑 `make pre-tag` 也蓋得到，不再只靠這個 skill 被叫起來。

⚠️ **但它涵蓋的只有這條本地路徑**：`release.yaml` 由 tag push 觸發，而**沒有任何機制**強制 `make pre-tag` 先跑過——`git push origin <tag>` 仍然完全繞過這道檢查。所以本 skill 的 Rule 4 沒有因為機械化而退場，它守的正是「有人沒跑 pre-tag 就推 tag」這一格。

手動要單獨查時：`gh api repos/{owner}/{repo}/security-advisories --jq '.[] | select(.state=="draft") | .ghsa_id + " | " + .summary'`。

⛔ **被擋住時不要直接 `ADVISORY_ACK=1` 繞過**——那個變數的用途是記錄「我看過了，這次刻意不發」這個**決定**，不是消除提示。

有 draft 就對照它的觸發條件決定是否**隨這次 release 一併發布**——通常還要回填 `patched_versions`（advisory 常在「fix 已合入、尚未發版」狀態下建立，那個欄位當時只能留空）。

`make pre-tag` 的 `advisory-patched-check`（#1269）不受 `ADVISORY_ACK` 影響：patched 填了不存在的版本、或修正版已發布卻沒回填，都會中止。它在帶修正的那次發版**擋不住**（新版本 pre-tag 時還不存在）——發布後回填 patched 是本 SOP 的一步，漏了會在下一次 pre-tag 被擋。

**為什麼放在這裡**：draft advisory **不出現在任何維護者會例行掃的清單**——它不在 issue 列表、不在 PR 列表，GitHub 也沒有到期提醒或陳舊警示（查遍官方文件無此機制）。因此「等發版再發」這個決定沒有任何東西會叫醒你，除非把檢查掛在**發版本身**這個必然會發生的事件上。若該 advisory 的 affected package 是 dependency-graph 不支援的 ecosystem（如 `other`），它更不會進全域 Advisory Database、不觸發任何人的 Dependabot——**發布是唯一的觸達管道，漏掉就等於沒發生**。首例：[#1269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1269)（TRK-354）。

### 4. `make pre-tag`（硬性閘門，Rule 1）

⛔ **打 tag 前的最後一道關卡**：步驟 1–3 的變更都 commit、合併之後，在要打 tag 的那個 commit 上跑。`changelog-fragments-consumed` 檢查的就是那個 commit（`HEAD`）與工作目錄；步驟 1 還沒完成就跑，它必然擋下。收尾途中想先看其他項目，可以單獨跑 `make version-check`、`make lint-docs`，不要因此跳過整個 pre-tag。

含 version-check + lint-docs + **`lint-image-caveats`（hard gate：`<!-- image-caveat: vX.Y.Z -->` 標記舊於新的 da-tools VERSION 就擋，發版時要把那些「已發布映像還是舊行為」的註記拿掉或改寫）** + playbook-freshness + **`changelog-fragments-consumed`（hard gate，#2102）** + **`draft-advisory-check`（hard gate，#1295 fold-in）** + benchmark-report-warn + **`docker-build-all`（hard gate）+ `trivy-scan-all`（informational）**（#474 Layer 2 已把 **7** 個 self-built image build + CVE scan 收進 pre-tag——#1337 由 5 擴到 7，多的兩顆隨 chart 出貨、從不發布）。⇒ 需要 PATH 上有 **docker（含 Buildx plugin——`docker-build-all` 跑的是 `docker buildx build`）** + trivy + **gh**。

> **仍是 authoritative-but-incomplete**：pre-tag 是**最低標**，`release.yaml` 才是真 contract。release-only 的步驟（cosign 簽章、helm chart OCI push、digest verification #445 L3）不在 pre-tag——agent 須 audit「pre-tag 涵蓋了什麼 vs release.yaml 實際做什麼」，缺的手動補驗。#474 已把 docker build + Trivy 那段機械化（過去是純 discipline）。
>
> ⛔ **release.yaml 的 Trivy 是「發布前」閘門（#1278）**：各 job 先推 `:candidate-<run_id>-<run_attempt>`，`release_publish.py image` 對那個 index 的**每個平台** digest 各掃一次（#3898），全過才 promote 成 `:v<ver>`／`:latest` 並簽章／`helm push`／建 Release。所以 `trivy-scan-all` 雖只是 informational，**它報的 fixable HIGH/CRITICAL 到 tag push 時就是一條被擋下、什麼都沒發布的 release 線**——打 tag 前清掉，別指望「先發再補」。被擋時的復原是 patch → 刪 git tag → 重打同名 tag；registry 上的候選 tag 不必清（理由見 playbook §Release-gate 陷阱）。⛔ 這只在該版號**還沒發布任何東西**時成立：正式 tag 或 chart 一旦出現，release.yaml 唯一的發布入口 `release_publish.py` 會先檢查，讓換了 commit 的同名 tag 失敗，只能升版號（#3848，playbook 陷阱表 #14）。

### 5. 各線 tag push + `gh release create`

依分流推 tag；步驟、artifact、benchmark gate 見 [`github-release-playbook.md`](../../../docs/internal/github-release-playbook.md)。

⛔ **收尾 PR 合併後立刻推 tag。** `da-tools init` 的預設映像是 `:v<VERSION>`（#2900），收尾 PR 一合併，VERSION 就指向還沒發布的 tag：期間 nightly 的 delivered 映像掃描**每晚**都會在追蹤 issue 留「unresolvable」留言（#1400 刻意不壓制：空窗期產生的專案真的拉不到），修法是推 `tools/v<VERSION>` tag；動到 `_init_pins.py`（init 的映像釘版）的 PR 其 `image-ref-resolve` delivered scope 也會紅。空窗越長，越難和真問題區分（playbook Step 2）。

## 使用法

1. 收尾前對照四條規則跑完才宣告「ready to ship」（Rule 1–3 都在 v2.8.0 炸過：Rule 1 → 30 分 recovery、Rule 2 user 中途加、Rule 3 Gemini 抓；Rule 4 是預防性的——它防的東西**沒有任何其他機制會提醒你**）
2. pre-tag 過 ≠ 完成；audit pre-tag vs release.yaml 的 gap
3. 細節一律 deferred 到 [`github-release-playbook.md`](../../../docs/internal/github-release-playbook.md)，本 skill 只管「別漏哪四件事」
