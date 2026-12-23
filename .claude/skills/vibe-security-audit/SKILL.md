---
name: vibe-security-audit
description: 全 component 週期性深度安全稽核（Recon→平行 Hunt→對抗式 Validate→Synthesize，隔離 worktree 快照）。Use before 新信任邊界 GA、incident 後 sweep、季度深稽核。SKIP for per-PR diff review（`/security-review`）、debug（`engineering:debug`）、單檔 review（`vibe-subagent-review`）。
---
<!-- 此檔為產生物，來源 .agents/skills/vibe-security-audit/SKILL.md —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->

# vibe-security-audit — 週期性深度安全稽核

多 agent + 對抗驗證的安全稽核 harness,pattern 借自 Cloudflare `security-audit-skill`(MIT),wrap 上 Vibe 自己的信任模型與攻擊面向(adopt-then-wrap)。**確定性編排走編排器腳本**(harness > model),角色特化走 SSOT `.agents/roles/` 的 `vibe-sec-{recon,hunter,validator,synthesizer}`(各家轉接檔是生成物,見〈各家對應〉)。

## 定位(與 `/security-review` 互補,不重疊)

- **內建 `/security-review`** = per-PR、**diff-scoped**、單 agent、貼 PR comment → 開發者 pre-merge 快檢。
- **本 skill** = **全 component**、多 agent、對抗式、**週期性深稽核** → 抓 static SAST + diff review 看不到的 business-logic / chained / 跨層信任邊界缺口。兩者是不同 niche。

## 何時觸發 / 跳過

- **觸發**:新信任邊界 GA 前(ADR-305 §1 identity、federation、machine identity);security incident 後的 sweep;季度深稽核。
- **跳過**:per-PR(→ `/security-review`)、單檔 debug(→ `engineering:debug`)、doc/test-only 變更。
- ⚠️ **不進 CI**、不 per-PR:單次成本高(見下),是刻意觸發的 backlog sweep(defer-with-trigger)。

## 執行流程(先 recall,再動工)

1. **起手**:查專案記憶中 security 相關的紀錄 + 確認 target component 與範圍。
2. **建隔離快照 worktree**(避免同時段並行工作污染 read;host Bash,勿在 dev container 內做 worktree remove):
   ```bash
   git worktree add --detach .claude/worktrees/sec-audit origin/main
   ```
3. **跑編排器腳本**(⚠️ `args` 必須是 **JSON 物件**,不是字串——否則 `target` 會 undefined、agents 會退回讀主樹):
   ```js
   // 腳本：audit-workflow.js（呼叫方式與路徑見〈各家對應〉）
   {
     args: { target: "<abs>/.claude/worktrees/sec-audit/components/tenant-api",
             workspaceRoot: "<abs>/.claude/worktrees/sec-audit",
             componentLabel: "tenant-api" }
   }
   ```
   `workspaceRoot` 必填、須為絕對路徑，且 `target` 必須在它底下（#1488）。攻擊類別以 `components/...`、`scripts/...` 點名的跨元件檔案一律對它解析；少了它，agent 會對自己的 cwd（主樹）解析，而稽核輸出看不出讀錯了樹。腳本對缺漏、非字串、相對路徑、檔案系統根、含 `.`／`..` 路徑段、target 不在其下都直接拒跑（比對是字串層級，腳本讀不到檔案系統，所以 `..` 一律拒收而不是幫你化簡；磁碟代號大小寫與重複分隔符視為同一路徑）。
   要換 target 或攻擊面向,傳 `attackClasses: [{key,title,scope,files}]` 覆蓋預設 4 類。
4. **收尾親驗(鐵律①)**:對每個 `CONFIRMED` finding,**自己** grep+cite 最吃重的 `file:line`,不照收 agent 自評;把跨組件 sink(如 `custom_alert_compile.go` 內插)也驗。
5. **產出**:呈現 `domain_awareness_verdict` + confirmed vs rejected + coverage(空的攻擊類=該區 hardened,非未稽核);真 finding 開 track+fix 派工單(帶對抗式 role prompt)。fix 後的對抗式重驗 verifier 遵循 [vibe-subagent-review](../vibe-subagent-review/references/discipline.md) 的〈長時任務協議〉。
6. **清理**:`git worktree remove .claude/worktrees/sec-audit`(host,不在 container 內)。

## 成本 & 模型分層

- **實測錨點**:tenant-api-sized component(~78 源檔、4 攻擊類)≈ **1.3M token / ~20 分 / 8 agent**;按 target 大小外推。
- **模型分層**(算力集中在 Hunt):每個角色只寫能力等級 `tier`——Hunt 是 `deep`,Recon / Validate / Synthesize 是 `standard`;各家對應的模型在 [`.agents/model-tiers.yaml`](../../../.agents/model-tiers.yaml)。Validate 與 Hunt 的 tier 不同即滿足 finder≠verifier(換模型),`tests/dx/test_gen_agent_adapters.py` 釘住「驗證者 tier ≠ 找洞者 tier」。`audit-workflow.js` 每次 `agent()` 傳的 `model` 是該表對 Claude 的對應值寫出來的(Workflow 沒有寫明省略 `model` 時會不會沿用角色 frontmatter),`tests/dx/test_security_audit_workflow.py` 執行腳本比對,與表不一致就紅。

## 執行驗證清單(v1 已驗 2026-07-04 identity-boundary run 三項全綠;下列留作未來改動後 re-validation guide)

- [ ] `agentType: 'vibe-sec-*'` 真的解析到 `.claude/agents/` 定義(看 agent 是否帶上 read-only tool 限制與角色 stance);若沒解析,workflow 的 inline task prompt 仍可運作但少了角色 stance。
- [ ] progress log 的 promptPreview **不含 `undefined`**(確認 `args.target` 有進去、隔離 worktree 真被讀)。
- [ ] Hunt / Validate 的 promptPreview 帶著 `PATH RESOLUTION: the audited snapshot is the worktree at <workspaceRoot>`。prompt 有這句由 `tests/dx/test_security_audit_workflow.py` 執行腳本釘住；agent 是否真的照它解析是模型行為，只能在這裡看。
- [ ] 空 Hunt 結果有被 Synthesize 當「hardened」credit(看 `coverage_note`)。

## 反模式(別做)

- 把稽核跑在主樹而非隔離 worktree(同時段並行編輯會污染 read)。
- 把「沒 finding」當「安全」證明——single run 跨研究中位只撈到約 **30%**(Wagner 2006 綜述),是 additive;深稽核要 ≥2 run 並讀前次結果。（⚠️ **errata**:本行原本寫「約一半」,那個數字被上述綜述推翻。留著它是為了記住 repo 曾經這樣宣稱過,基準以 30% 為準。）
  ⚠️ **這條與 `vibe-converge` 的輪數上限 5 不衝突,因為受審主體不同**:那邊管「同一個缺陷的修正鏈」,鏈要有預算;這裡管「對一個攻擊面的週期性稽核」,它本來就沒有終點,只有覆蓋率。
- 用一堆 LOW 灌報告厚度;或把 designed behavior(如 ADR-303 contained dev-bypass)當 bug 報。

## 各家對應

| 本文的中性詞 | Claude Code | 其他家／沒有對應時 |
|---|---|---|
| 編排器腳本 | `Workflow({ scriptPath: ".claude/skills/vibe-security-audit/audit-workflow.js", args })`（`.claude/skills/` 是生成物，內容同 SSOT） | 沒有編排器就依序手動：Recon → 每個攻擊類別各派一個 Hunt 子代理 → 每個 finding 由不同模型驗證 → 彙整；提示詞取自腳本內的字串 |
| 角色定義 | `agentType: 'vibe-sec-*'` 解析到 `.claude/agents/`（生成物，SSOT 為 `.agents/roles/`） | 直接把 `.agents/roles/vibe-sec-*.md` 的內容貼進子代理提示詞 |
| 專案記憶 | auto-memory 的 `memory/` | 該家的專案記憶機制，沒有就略過這一步 |
| 派工單 | `spawn_task` | 開 issue 或在回報中列出待辦 |
