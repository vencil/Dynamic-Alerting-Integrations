---
section: Added
topic: dx
issues: [4827]
created: 2026-12-13T11:13:45+00:00
---
- **Gemini Code Assist 作為手動叫的備援審查（`.gemini/`）**：新增 `.gemini/config.yaml` 與 `.gemini/styleguide.md`。開 PR 時 Gemini 不自動動作；CodeRabbit 被限額跳過、或 push 後要再審最終版時，在 PR 留言 `/gemini review`。審查準則沿用 `.coderabbit.yaml` 的文件宣稱查核，要求繁體中文回覆，並寫明 Gemini 只看得到 diff 時不可假設的本 repo 前提（單一釘版工具鏈、防禦性檢查要有走得到的路徑）；Gemini 的 persistent memory 關閉，審查準則只以 styleguide 為準。叫了沒回應要當成「沒審」：額度用完時的行為官方未記載，見 `CLAUDE.md`「Agent 開的 PR」一節。
