---
name: vibe-brainstorm
description: 設計階段的 Socratic ideation：用提問逼出 MVP 範圍、explicit trade-off、defer-with-trigger，再經內部對抗與外部 adversarial review。Use when designing a new ADR / component / epic decomposition / RFC 討論 / 技術選型。SKIP for code debugging（`engineering:debug`）、PR review（`vibe-subagent-review`）。
---
<!-- 此檔為產生物，來源 .agents/skills/vibe-brainstorm/SKILL.md —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->

# vibe-brainstorm

先發散提問、再收斂 locked decision、最後外審；不是一次給答案。錨例來自 [ADR-404](../../../docs/adr/404-tenants-pull-their-own-metrics-back.md)（四輪設計討論、兩輪外審）。

## 回到根源（發散之前）

先寫下三件事，寫不出來就先去量，不要開始發散：要解決的問題是什麼（誰在哪個情境下痛、怎麼觀察到）；限制從哪來（物理、外部服務、既有契約，還是只是現在的做法）；拆到不能再拆的事實是什麼。之後的方案從這些事實推，不從「別的專案怎麼做」或「現在怎麼做」類比起步——類比只拿來在第 1 題找現成解。

## 五個提問（發散階段逐項問）

1. **Reuse-over-build**：有沒有現成的開源／proven 方案？（ADR-404 用 prom-label-proxy 不自寫 endpoint；對齊 lint-adoption 的 adopt-then-wrap）
2. **MVP 範圍 vs Future Work**：最小可行版是什麼？哪些明確 drop 到 Future Work？（ADR-404：2-tier policy 上、3-tier permission model 下放）
3. **每個決策的 explicit trade-off**：換到什麼、犧牲什麼，寫出來。（ADR-404：「TTL 4h + 無 server-side revocation list，明寫換實作簡單」）
4. **Defer-with-trigger，不是 defer-vaguely**：延後的項目給具體觸發條件。（ADR-404：「3-tier permission → 等 compliance 客戶觸發」；#442 `wontfix-without-signal`）
5. **Blast-radius / failure mode**：新能力炸掉時影響多大、有沒有護欄？（ADR-404 三件組：concurrency cap / request timeout / series-count cap）

## 收斂：locked decision 清單

每條一句加 trade-off；未定的標 open question。必列**考慮過但 reject 的替代方案與理由**（防 first-idea anchoring，讓後人能重評）。深挖 HOW 之前先用 field-data 確認 WHAT 對（方向沒驗過，HOW 再漂亮都可能白做；別把 core-correctness 當 gold-plating 延後）；locked 之後換帽子當 critic 試著打穿自己的設計（最脆的假設、不可接受的 trade-off、護欄真擋得住嗎），打不穿才算收斂。

## 外審

locked decision 後、實作前走一輪外部 adversarial review（Gemini / o3）。⛔ 送出前先過 [出站把關](../../../docs/internal/engagement-deid-policy.md#出站方向送給外部模型之前)，條件以該節為準（provider 核准、要移除的內容）；做不到就改用內部 reviewer，不送。外審意見走 take / reframe / reject，外審也會杜撰路徑與前提，先驗再收。設計空間真的很寬、選錯代價高時，才升級成多 agent 提案 panel（reuse [`vibe-security-audit`](../vibe-security-audit/SKILL.md) 的編排器 harness：多個 agent 各從不同角度（MVP-first / risk-first / cost-first / user-first）平行獨立提案、彼此盲、不 anchor 同一起點 → judge 打分收斂、把 runner-up 的好點子 graft 進來；每個候選另由不同模型 critic 打穿才進 locked decision）；它不取代外審——內部 panel 抓內部矛盾，外審抓內部共有的盲點；小題不要起它。已 locked 的執行直接做，不再回到本 skill。

## 各家對應

| 本文的中性詞 | Claude Code | 其他家／沒有對應時 |
|---|---|---|
| 編排器 harness | `Workflow` 工具 | 沒有就依序手動：每個角度各派一個子代理提案，再由 judge 收斂 |
