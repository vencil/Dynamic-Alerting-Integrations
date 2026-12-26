---
title: "規則、skill 與文件的定期檢查"
tags: [internal, dx, governance, sop]
audience: [maintainers]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---

# 規則、skill 與文件的定期檢查

給維護者：機器擋不到、要靠人定期做的三件檢查。哪些已經有機器在擋，見 [`hook-vs-skill-coverage.md`](hook-vs-skill-coverage.md)。

| 什麼時候 | 做什麼 |
|---|---|
| 刪減或改寫 `AGENTS.md`、`CLAUDE.md` 之後 | [確認關鍵規則還讀得出來](#確認關鍵規則還讀得出來) |
| 每季一次 | [淘汰沒人用的 skill](#淘汰沒人用的-skill) |
| 安裝或導入文件改動後、發版前 | [照文件實際走一遍](#照文件實際走一遍) |

## 確認關鍵規則還讀得出來

精簡指示檔時，規則可能還在，卻被埋到 agent 讀不出來。不要用行數或字數判斷，直接測：

1. 開一個乾淨的 subagent，只給它改後的 `AGENTS.md` 與 `CLAUDE.md`（兩份都要給，subagent 讀檔不會展開 `@AGENTS.md`）。禁止讀其他檔、禁止推測，要它列出所有必須遵守的規則。
2. 對照 `AGENTS.md`〈不可協商〉的每一條。**必須全部列出**，漏一條就是壓過頭：讓那條自成一點，或把它寫得更醒目。
3. subagent 標成「模糊」的若只是建議事項，可以接受。

## 淘汰沒人用的 skill

`.agents/skills/` 裡的 skill **連續兩季沒有被觸發就刪除**。

```bash
bash scripts/session-guards/run-hooks.sh skill_usage.py --stats --since-days 180
```

⚠️ 帳本只記錄這台機器上、project root 是本 repo 的 Claude Code session；雲端 session 的帳本不會留下來，其他 agent 也不記。帳本沒有涵蓋滿兩季的主要使用環境時，0 次代表「沒量到」，不能據以刪除；改查 PR 與 CHANGELOG 有沒有使用紀錄。

合併或刪除重複的規則前，先確認重複不是刻意的（例如 trailer 規則同時寫在 `dev-rules.md`、`AGENTS.md` 與 commit-msg hook 的檢查裡）。

## 照文件實際走一遍

客戶照著做的文件會慢慢過時。版號、`k8s/` 路徑與 workload 種類、`da-tools` 子命令已由 lint 檢查（`validate_docs_versions.py`、`check_doc_k8s_refs.py`、`check_doc_datools_cmds.py`）。這三類 lint 看不出來：

- 文件說「之後會支援」，其實已經出貨。
- 警告或措辭比實際情況嚴重。
- Go 程式的旗標改名。

做法：

1. 清乾淨環境，用新使用者的眼光**只照文件**走一遍：安裝 da-tools、驗證設定、`try-local`、安裝路徑。卡住就記下來。
2. 每找到一個問題，就在整個 `docs/` 找同類的。逐筆分辨是真的錯，還是範例或刻意寫的未來規劃，不要誤改範例。
3. 至少 80% 的步驟要能只靠文件完成。做不到的步驟當成文件錯誤，在同一輪修掉。

修正開 PR，剩下的開 issue。走查紀錄不 commit。

不要把 lint 擴大成「檢查所有 repo 路徑」或「檢查所有 da-tools 命令」：試過，約 88% 是誤報，因為文件裡有大量範例。
