---
title: "ADR-501: 計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生"
tags: [adr, dx, planning, ai-agent, governance]
audience: [platform-engineers, contributors, ai-agents]
version: v2.9.0
lang: zh
id: ADR-501
tracking_kind: adr
status: accepted
domain: docs
created_at: 2026-05-10
updated_at: 2026-12-25
---

# ADR-501: 計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生

> **Language / 語言：** **中文 (Current)** | [English](./501-one-source-for-planning-items.en.md)

> **這份 ADR 是給誰看的：** 專案的貢獻者、maintainer 與 AI agent，主題是工作項目怎麼登記與追蹤。部署平台或設定閾值的讀者請看 [架構與設計](../architecture-and-design.md)。

## 狀態

**Accepted**（2026-05-10）

## 決策摘要

每個追蹤項目（技術債、開發工具待辦、回歸、ADR、sprint 條目）都在它所在的檔案裡帶一段固定格式的 frontmatter，索引與檢查讀到的狀態都來自這一段。`docs/internal/planning-index.md` 由程式掃描全 repo 彙整，不手改。PR 的 commit 宣告解決某項目時，CI 檢查那段 frontmatter 有沒有跟著改成完成，只警告、不擋合併。新的追蹤項目編號是 `TRK-<追蹤 issue 號>`；ADR 與 sprint 條目用各自的編號。

## 名詞

- **frontmatter**：寫在檔案開頭、或某個小節標題正下方的一段 YAML 中繼資料（`id:`、`status:` 這類欄位）。
- **TRK**：追蹤項目的編號前綴，例如 `TRK-2150`。它取代三種舊前綴：技術債（`TD-NN`，長形 `TECH-DEBT-NNN`）、開發工具項目（`HA-NN`）、產品回歸（`REG-NNN`）。
- **trailer**：commit 訊息最後一段的 `Key: value` 行，例如 `Resolves: TRK-2150`。

## 背景

未來計畫、已知問題與進行中的工作分散在多份 backlog 文件、sprint 紀錄、ADR 的未來工作段落與程式碼註解裡，編號也有好幾套。沒有單一來源時會出四種錯：

1. **不知道來源有哪些**：在一份文件裡規劃某件事，另一份 backlog 其實已有同樣的條目。
2. **讀到過期狀態**：工作做完只改了程式碼，下一個讀的人以為還沒做。
3. **交叉引用漂移**：改了一處的狀態，引用它的地方沒跟著改。
4. **答不出現在有什麼在進行**：要把所有來源讀一遍才拼得出全貌。

## 決策

| 層 | 管什麼 | 實作 |
|:--|:--|:--|
| 第一層：frontmatter 契約 | 項目的狀態登記在哪、用哪些欄位 | 本文定義欄位與可用的值 |
| 第二層：索引產生器 | 把散在各檔的項目彙整成一份可讀的檢視 | `scripts/tools/dx/generate_planning_index.py` |
| 第三層：CI 狀態同步檢查 | 宣告解決某項目時，提醒它的 frontmatter 要跟著改 | `scripts/tools/lint/check_planning_status_sync.py` |

要改某個項目的狀態，就改它的 frontmatter；索引隨時可以重新產生。

### 第一層：frontmatter 契約

```yaml {.illustrative reason="planning item 的 frontmatter 契約（各欄位列出可選值），不是任何程式讀的設定檔"}
id: TRK-2150            # 必填；ADR 寫 ADR-501，sprint 條目寫 S#<序號>
tracking_kind: tech-debt | feature | dx | regression | adr | sprint   # 必填
status: proposed | accepted | in-progress | done | abandoned | superseded   # 必填
title: 一句話標題         # 選填；沒寫就用所在小節的標題，再沒有就用 id
domain: exporter        # 索引的 Domain 欄
pr_ref: 2201            # 完成後填，一個 PR 號碼
superseded_by: TRK-3541 # 選填，給人看；supersedes、target_version、owner、created_at、updated_at 同
```

`id` 空白，或 `tracking_kind`、`status` 不在上列值之中，條目就不收錄。`tracking_kind` 是本專案自訂的欄位，用來排除剛好也有 `id:`、`status:` 的無關文件。

frontmatter 可以寫在四種位置：

1. **`docs/` 下 `.md` 的檔案開頭**：整份檔案是一個條目，例如每份 ADR。有英文版的文件只寫在中文版，兩份都寫會在索引裡出現兩列。
2. **`docs/` 下 `.md` 的 H2／H3 標題正下方、只標記 `yaml` 或 `yml` 的程式碼區塊**：一份檔案放多個條目，例如 `dx-tooling-backlog.md`。標題與區塊之間只能有空行。外面再包一層程式碼圍欄也照收，所以文件裡示範這種寫法時，範例會變成真的條目；示範請用「檔案開頭」的形式。
3. **`flaky-tests.yaml` 頂層清單裡帶 `tracking_kind:` 的項目**。
4. **程式碼註解**：`// TECH-DEBT(id=TRK-2150, status=in-progress, tracking_kind=tech-debt)`，或以 `#` 開頭的同樣寫法。註解符號必須是該行第一個非空白字元。掃描範圍是 `components/`、`tools/`、`tests/`、`scripts/` 的程式檔（副檔名清單見產生器的 `CODE_GLOBS`）。

### 編號政策：三種前綴並存

| 前綴 | 用途 | 為什麼分開 |
|:--|:--|:--|
| **TRK** | 該做還沒做的事：技術債、回歸、開發工具待辦 | 舊的 TD、HA、REG 是同一類東西，合成一種 |
| **ADR** | 架構決策紀錄 | ADR 回答「為什麼這樣做」，做完後仍要保留；TRK 回答「做完了沒」。ADR 自己的編號規則見 [ADR 索引](README.md) |
| **S#** | 屬於某一個 sprint 的工作項目 | 帶時間序。sprint 結束仍未完成才轉成 TRK |

**新條目怎麼編號**：開一張追蹤 issue，編號就是那張 issue 的號碼，一律四位數以上（issue #2150 → `TRK-2150`）。號碼小於 1000 的舊 issue 要追蹤時，另開一張新的。用 issue 號，唯一性由 GitHub 保證，也不必登記。

**舊編號**：三位數的 TRK 全部凍結，不再發出，區段裡的空號也不補。舊前綴對應到哪個 TRK，查 [`planning-id-mapping.md`](../internal/planning-id-mapping.md)。`scripts/tools/lint/check_trk_index_coverage.py` 防止有人照舊手工配號：

- issue 開立或編輯時，標題裡有對照表上沒有的三位數 TRK，`trk-index-coverage.yaml` 會紅；PR 標題同樣的情況只加警告註記。
- 對照表多出凍結時沒有的列，Python 測試會紅。

### 第二層：自動發現的索引產生器

產生器掃描上述四種位置，把合格的條目依 `status` 分組寫進 `planning-index.md`，未完成的排在前面。它不讀寫死的來源清單，所以新的 backlog 文件不必登記，第一個合格的條目就會出現在索引裡。

- `make planning-index` 重新產生索引；`--check` 只比對，索引過期時結束碼是 1。
- pre-commit 的 `planning-index-check` 執行 `--check`。索引過期時 commit 失敗，由作者重新產生後一起提交；hook 不代改，免得提交的內容和作者看過的不一樣。只有動到 `docs/` 底下的 `.md`、`flaky-tests.yaml` 或產生器本身的 commit 會觸發；只改程式碼裡的追蹤註解時不會跑，要自己執行 `make planning-index`。

#### 範例：一個條目從登記到完成

`docs/internal/example-spec.md` 的檔案開頭：

```markdown
---
title: "範例規格"
id: TRK-2150
tracking_kind: dx
status: done
domain: ci
pr_ref: 2201
---
```

`docs/internal/example-wip.md` 的檔案開頭：

```markdown
---
title: "狀態不在列舉內的規格"
id: TRK-2160
tracking_kind: dx
status: wip
---
```

索引裡只有第一個條目。第二個的 `status: wip` 不是可用的值，被略過，產生器不報錯：

```markdown
### done (1)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `TRK-2150` | dx | 範例規格 | ci | #2201 | [docs/internal/example-spec.md](../internal/example-spec.md) |
```

接著在 PR #2202 裡有兩個 commit，分別帶 `Resolves: TRK-2150` 與 `Fixes: TRK-2160`，第三層的檢查會回報（節錄）：

```text
  [pr-ref-mismatch] TRK-2150: trailer `Resolves TRK-2150` (commit e8d34ac) but entry in docs/internal/example-spec.md has pr_ref `2201` ≠ current PR `2202`. Fill the entry's `pr_ref:` field.
  [missing-entry] TRK-2160: trailer `Fixes TRK-2160` (commit b7b35f8) but no matching planning entry found in repo. Add frontmatter (`id:` + `tracking_kind:` + `status:`) to the backlog file so the entry is discoverable.
```

### 第三層：CI 狀態同步檢查

檢查讀 PR 範圍內每個 commit 的 `Resolves`、`Closes`、`Fixes`、`Fix` trailer，用第二層同一套掃描找到條目，再看三件事：

| 檢查 | 不符合時的回報 |
|:--|:--|
| 找得到這個編號的條目 | `missing-entry` |
| 條目的 `status` 是 `done` | `status-not-done` |
| 條目的 `pr_ref` 是當前 PR 號碼 | `pr-ref-missing`、`pr-ref-mismatch` |

它在 `commitlint.yaml` 裡執行，**只警告、不擋合併**：有問題時在 PR 的檢查頁加警告註記，結束碼是 0。例外是有條目把 `pr_ref` 寫成清單或物件：檢查跑不下去，結束碼是 2，那個檢查會失敗。理由是 frontmatter 落後的代價低：`TRK-<issue 號>` 條目做完沒有，從 issue 的開關就看得出來。commit 訊息何時要寫 trailer，由 [`dev-rules.md`](../internal/dev-rules.md) §P1 規範。

本機可以直接跑 `check_planning_status_sync.py`（比較基準預設 `origin/main`）；加 `--pr-number` 才檢查 `pr_ref`，加 `--strict` 則有問題時結束碼是 1。

#### 實作注意事項

trailer 由 git 自己解析，不用正規表示式掃 commit 內文。寫錯格式的 trailer 不會被抓到，也沒有提示：

| commit 訊息 | 抓到的編號 |
|:--|:--|
| `resolves: TRK-2151`（鍵不分大小寫） | `TRK-2151` |
| `Closes: TRK-1, TRK-10` | `TRK-1`、`TRK-10` |
| `Fixes: trk-2152`（編號區分大小寫） | 無 |
| 內文寫 `Resolves TRK-2153 in prose`，後面還有一段 | 無 |
| `Resolves: REG-004`（舊前綴要先換成 TRK） | 無 |

CI 的 checkout 要拿完整歷史（`fetch-depth: 0`），才算得出 PR 範圍。找不到比較基準時結束碼是 2，這時 job 會紅：沒量到不算通過。

## 後果與已知限制

讀一份索引就看得到全部追蹤項目，不必逐一翻各個來源。代價是每個項目都要寫至少三個欄位，完成時再補 `pr_ref`；`planning-id-mapping.md` 也要永久保留，歷史檔案裡的舊編號靠它查。

### 已知限制

- 「PR 解決了某項目、frontmatter 沒改成 `done`」合得進去，所以索引上的狀態可能落後於 issue。
- 三位數 TRK 不是 issue 號，無法從編號找到 issue 對照。它們的狀態過期時，只有 commit 寫了 trailer 才會被發現。
- 除了 `pr_ref` 寫成清單或物件，欄位值不合格或 YAML 解析失敗的條目會被靜默略過。commit 宣告解決它時，回報的是 `missing-entry`，不會指出欄位寫錯。
- `pr_ref` 只放一個號碼。由多支 PR 完成的項目填最後一支；寫成清單或物件會被索引產生器與同步檢查拒絕，並指出是哪個條目。
- 只認 commit trailer，PR 標題或說明裡的「Resolves …」不檢查。

## 考慮過的替代方案

- **全部合併成單一前綴，ADR 也編進 TRK**：只需要認一種前綴。不採用：ADR 是設計紀錄、TRK 是工作進度，混在一起兩者都難讀，還要改寫散在文件、commit 訊息與 issue 裡的 ADR 引用。
- **保留 TD、HA、REG，不引入 TRK**：不必改寫既有引用。不採用：同一個概念有三個名字，讀的人每次都要多學一套。
- **看登記表手工取下一號**：不需要先開 issue。不採用：兩個人同時取號會撞號，登記表也永遠落後於開票。
- **在產生器裡寫死來源檔清單**：掃描範圍小。不採用：新增的 backlog 很容易忘記加進清單，之後誰都看不到它。
- **同步檢查不通過就擋合併**：索引會更準。不採用：為了一個從 issue 就看得到的狀態擋下 PR，代價不值。
- **定期掃描找過期條目**：能抓到第三層漏掉的舊編號條目。不採用：排程要維護、報告要有人讀，換到的只是索引裡的狀態比較準。

## 相關

- [`planning-index.md`](../internal/planning-index.md)：產生出來的索引
- [`planning-id-mapping.md`](../internal/planning-id-mapping.md)：舊編號與 TRK 的對照表
- [`dev-rules.md`](../internal/dev-rules.md)：commit trailer 規範（§P1）
