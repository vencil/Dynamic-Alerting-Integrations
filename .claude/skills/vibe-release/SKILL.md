---
name: vibe-release
description: Vibe 發版 SOP（main 上手動啟動 release.yaml → 核准前要人看的事 → 失敗處理 → 發布後收尾）。Use when 準備發版、「release 收尾 / 可以發版了嗎」、release.yaml 或每週演練失敗、發布後公開資安公告。SKIP for 日常 PR 與非發版變更。
---
<!-- 此檔為產生物，來源 .agents/skills/vibe-release/SKILL.md —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->

# vibe-release — 發版時 agent 該做的事

步驟、失敗處理與第一次的 repo 設定都在 [`github-release-playbook.md`](../../../docs/internal/github-release-playbook.md)；為什麼這樣設計見 [ADR-505](../../../docs/adr/505-releases-are-published-from-main-behind-one-approval.md)。本 skill 只列流程自己擋不住、要靠人或 agent 的部分。

## 誰做什麼

- **啟動與核准都是 owner 的動作。** 沒有 owner 明示，不要啟動正式發布；核准永遠由 owner 按。演練（勾 rehearsal）不發布任何東西，但也要先說一聲。
- ⛔ 不推 tag、不手動推映像或 chart、不自己建 Release。

## 啟動前

1. **發布說明**：由 `changelog.d/` 的片段組成。有大方向可講、或不相容變更多到只列得出標題時，在 `CHANGELOG.md` 加一段 `## v<版號>`（重點、升級前要做的事），開 PR 給 owner 看過；它會成為發布說明的開頭。小版本不用寫。先預覽：`python3 scripts/tools/dx/release_notes.py --version <YYYY.M.N> --out .build/notes`。逐條確認 `breaking: true` 的項目真的要使用者動手、有說清楚怎麼改；該標而沒標的補上。
2. **`image-caveat` 註記**：發版會讓「已發布的映像還是舊行為」全部變成假話，`Plan` 看到任何一個就停。先開 PR 把註記與它標的句子拿掉。
3. **門面**：新支柱才更新 `README.md`／`README.en.md`；元件、資料流或核心設計改了才更新 `architecture-and-design.md`。兩份都不寫版本歷程。
4. **方向表**：`docs/design/roadmap-future.md` 中這一版做完的方向整列刪掉；新決定延後的補一列，動手條件照 ADR 或 issue 寫。
5. 最近一次演練是綠的；不是就先修。

## 核准前

**還沒公開的資安公告**要由人看：它不出現在 issue、PR 或任何提醒裡，CI 的權杖也讀不到，唯一一定會發生的時機就是發版。用 `make draft-advisory-check` 查（⛔ 不要手打 `gh api`：沒有權限的認證會拿到 200、只是不列草稿）。⛔ 草稿的內容不寫進公開的 PR、issue 或 log。

## 發布後

1. 這一版修好的公告：填修正版號、跑 `make advisory-patched-check`、請 owner 公開。
2. 從 git 安裝的 chart 若在等這一版的映像（例如 `helm/vector` 的 `logProjection.generator.image.tag`），開 PR 換成新版號。
3. 跑 `make changelog-tidy`，開 PR：刪掉已發布的片段，更新 `CHANGELOG.md`。
4. 用手冊的〈確認發布的內容〉抽查一個檔案。
