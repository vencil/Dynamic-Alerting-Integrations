---
name: vibe-subagent-review
description: IaC-aware 兩階段 review（code 走 spec→quality；IaC 走 blast-radius，例如改 label/selector 會牽動哪些物件）＋對抗式紀律（找問題與驗證問題分開、finding 分類與 reject）。Use after a multi-file PR or agent run before commit（Helm values/.gotmpl/Prometheus rules/VRL），或派長時 reviewer 前。SKIP for 單檔 doc-only／test-only。
---
<!-- 此檔為產生物，來源 .agents/skills/vibe-subagent-review/SKILL.md —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->

# vibe-subagent-review

機械層的單檔 SAST 由 [#448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) 的 hadolint／kube-linter／trivy 與 pre-commit 顧；本 skill 顧**跨檔語義 cascade**（owner 分類見 [`hook-vs-skill-coverage.md`](../../../docs/internal/hook-vs-skill-coverage.md)）。輪與輪之間怎麼傳、何時停，由 [`vibe-converge`](../vibe-converge/SKILL.md) 管；commit／branch／trailer 紀律以 [`dev-rules.md`](../../../docs/internal/dev-rules.md) 與 CLAUDE.md／AGENTS.md 不可協商項為準，本 skill 不重做；與環境層 skill 衝突時依 [CLAUDE.md §Skill 優先級宣告](../../../CLAUDE.md)，`vibe-*` supersede `engineering:code-review` 的 git/commit/branch/trailer 部分。

⛔ `.claude/skills/**` 與 `.claude/agents/**` 是 `.agents/**` 的生成鏡像，不進 review 範圍（`.claude/hooks/` 與 `settings.json` 是手寫來源，照審）（實測一輪 7 條 finding 有 3 條打在鏡像上、同一條審兩次）。

## 要不要獨立審查：問程式，不自己判斷

```bash
python3 scripts/tools/dx/independent_review.py            # 這個分支要不要；要的話列出檔案與留言用的那一行
python3 scripts/tools/dx/independent_review.py --since <已審的 sha>   # 補審要讀的部分
```

哪些路徑、改多少才要審，只寫在那支腳本的 `AREAS`。回答 `needed` 時：

1. **派一位不帶本輪對話的審查者**，只給受審的 commit、唯讀的 checkout 與根目錄 [`REVIEW.md`](../../../REVIEW.md)。不給設計理由、修法敘事或你懷疑的地方。
2. 依下方〈收 review〉處理每一則，修完再跑一次 `--since`；回答 `needed` 才補審，而且只審那些新增的部分。
3. **在 PR 留一則留言**：finding 與處置（沒有就寫沒有）、沒審到的部分，獨立一行放腳本印的 `<!-- independent-review: <sha> -->`。`<sha>` 是**真的被審的那個 commit**，不是修完後的 head。
4. 真的不需要審（例如只是搬移）就留 `<!-- independent-review-waived: <理由> -->`，理由會顯示在 PR 上，由 owner 判斷。⛔ 不要用它跳過沒時間做的審查。

PR 上的 `Independent review` 狀態讀的就是這則留言。它目前只顯示、不擋合併；留言是自陳的，能防忘記，不能防造假。

查什麼見 `REVIEW.md` 的〈依改動的檔案查〉：程式碼先看有沒有做對事、再看品質；Helm、VRL、規則看牽動了哪些物件。

## 收 review：三種處置各有收尾，缺一則 merge 被擋

⛔ **分流之前先確認抓齊**：CodeRabbit 的意見分在 inline、review body（nitpick／outside-diff 折疊在後段）、摘要留言三處，只有摘要留言時 `Review limit reached` 與「審過且乾淨」計數同形；「審過了」只認 `commit_id` 等於 head 的新 review。對帳法在 [`references/discipline.md`](references/discipline.md) 收 review 第 0 步。

| 處置 | 收尾 |
|---|---|
| take（驗過屬實） | 修 → 回覆處置 → resolve thread |
| reframe（症狀對、診斷錯） | 修真正那個 → 回覆說明差在哪 → resolve |
| reject（驗過不成立） | 回覆**附證據** → resolve |

新增或修改的回歸測試要做一次 intentional-break：還原修法 → 跑測試轉紅 → 恢復 → 轉綠（[testing-playbook §迴歸測試與守衛](../../../docs/internal/testing-playbook.md#迴歸測試與守衛)）；沒做過這一輪的測試是 article-of-faith。

⛔ **GitHub 的 `is_outdated` 不等於 `is_resolved`；分支保護只看後者，reject 沒有 code fix 所以最容易漏 resolve。** 一次一條、各自驗收，不要多條一起修（fix-masking）。收到的「這是 bug」是 claim，先驗再回，不寫表演性同意。

## 長時 reviewer / verifier（預估 >15 分鐘）

規則只有一份，在 [`references/discipline.md`](references/discipline.md)〈長時任務協議〉：預設用編排器腳本、單 agent 上限約 15 分鐘、不得已用單一背景子代理時的卡住止損規則。

⛔ **同一缺陷第 2 輪起（修法、re-fix），自審降為 pre-check，預設改派不帶本輪對話的盲審**（[`references/discipline.md`](references/discipline.md)〈預設檔位〉；prompt 骨架在 [`references/scoped-re-review.md`](references/scoped-re-review.md)）。

## 紀律（不確定怎麼審、怎麼派、怎麼判鷹架時讀）

[`references/discipline.md`](references/discipline.md)：Review 紀律（報什麼、過濾放哪一端、verify-before-asserting、finder≠verifier 自審）、收 review 全文、鷹架准入兩道門、第 1 輪與第 2 輪起的預設檔位、升級多 agent 的條件、Spec → Quality 與 Go `Close()` 讀寫不對稱、長時任務協議。第 2 輪起派盲審的 prompt 骨架在 [`references/scoped-re-review.md`](references/scoped-re-review.md)。

## 各家對應

| 本文的中性詞 | Claude Code | 其他家／沒有對應時 |
|---|---|---|
| 編排器腳本 | `Workflow` 工具 | 沒有就依序手動各派一個短子代理，階段間以文字交接 |
| 背景子代理 | `Agent` 工具（背景模式） | 沒有就在目前 session 內依序執行 |
