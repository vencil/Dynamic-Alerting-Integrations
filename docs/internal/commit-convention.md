---
title: "Commit 與 CHANGELOG 規範"
sidebar_label: Commit Convention
description: commit 訊息、trailer、CHANGELOG 片段與 PR 合併的規則
tags: [commits, conventions, internal]
audience: [contributors, maintainers]
version: v2.9.0
lang: zh
---

# Commit 與 CHANGELOG 規範

給寫 commit、開 PR、合併 PR 的人。寫之前看格式；`commitlint` 紅了看[修正方式](#commitlint-紅了怎麼修)。

```
type(scope): 描述

[內文：做了什麼、為什麼]

[trailer 段落，全部是 Key: value]
```

完整範例：

```
fix(exporter): tighten cardinality guard for nested group_left joins

Adds an upper bound on cross-product cardinality during PromQL rule
evaluation so that misbehaving rule packs cannot OOM the exporter.

Refs: #242
Self-Review-Pass-2: <第二輪自審的結論>
Co-Authored-By: Name <email>
```

| 我要做什麼 | 看哪裡 |
|---|---|
| 選 type 與 scope | [標題](#標題) |
| 寫 trailer、關 issue | [Trailer](#trailer) |
| 記錄這次變更 | [Changelog fragments](#changelog-fragments-changelogd) |
| 更正舊版的 CHANGELOG 條目 | [手改 `CHANGELOG.md`](#editing-changelogmd-by-hand) |
| 合併 PR | [合併](#合併) |

## 標題

- **type 與 scope 的允許值在 [`.commitlintrc.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.commitlintrc.yaml)**，每個 scope 旁邊有說明。
- scope 可以省略。寫了就只能一個；想寫 `dx+e2e` 時，拆 commit 或選主要的那個。
- scope 是「動到哪個產品介面或長期關注點」，不放版號、階段或專案代號。用短名：`exporter`，不是 `threshold-exporter`。
- 描述用祈使句、小寫開頭、不加句號。
- 最多 100 字元，**包含合併時 GitHub 加上的 ` (#N)`**。內文與 trailer 不限長度。
- 不相容的變更加 `!`，並在結尾寫 `BREAKING CHANGE: <影響與改法>`。

## Trailer

### Trailer block traps

trailer 必須是**最後一段、連續、每行都是 `Key: value`**。以下任一種都會讓整段失效，git 讀不到同段的其他 trailer，CI 因此紅：

- 中間夾空行。
- 有一行沒有冒號，例如 `Resolves TRK-228`、`Fixes #228`。
- 內文有一行以 `---` 開頭：有些工具會把它當成分隔線，丟掉後面全部。

常用的 trailer：

| Trailer | 何時寫 |
|---|---|
| `Self-Review-Pass-2:` | PR 至少一個 commit 要有；純文件 PR 與 `renovate/*` 分支免 |
| `Refs: #N` | 關聯 issue，不關閉它 |
| `Fixes: #N`／`Closes: #N` | 合併時關閉 issue |
| `Resolves: TRK-NNN`、`Fixes: Trap #N` | 修好**舊編號**的追蹤項目時必寫，見 [`dev-rules.md` §P1](dev-rules.md)。新式 `TRK-<issue 號>` 有 `Refs:` 就夠 |

### GitHub issue auto-close

GitHub 會在合併時關閉「關閉動詞＋`#N`」指到的 issue。

⛔ **它只看文字相鄰，不懂意思。**「這支 PR 不會 fix `#N`」、引用、舉例，都會關掉那個 issue。不想關就寫 `Refs: #N`，提到動詞時不要把號碼放在旁邊。

開 PR 或改內文後檢查：

```bash
gh pr view <N> --json closingIssuesReferences
```

PR 內文可以寫 `Fixes #N`；commit 的 trailer 段落裡一定要有冒號：`Fixes: #N`。

## CHANGELOG

### Changelog fragments (`changelog.d/`)

還沒發布的變更，寫成 `changelog.d/` 底下的**一個檔案**。`CHANGELOG.md` 的 `[Unreleased]` 已凍結，直接加會被擋。

格式與範例見 [`changelog.d/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/changelog.d/README.md)。寫完檢查：

```bash
python3 scripts/tools/dx/generate_changelog.py --fragments
```

⛔ **修改還沒發布的變更時，改它原本的片段，不要再加一份。** 發布說明寫的是「跟上一版比，淨變更是什麼」。使用者升級要動手的，寫 `breaking: true`。修改已發布的東西才寫新片段。

### Editing `CHANGELOG.md` by hand

它只收到 v2.9.1 為止；之後每一版的變更在 GitHub Release，由片段組成。只有更正既有條目才會手改。

- rebase 之後看一次 `git diff origin/main -- CHANGELOG.md`，應該只有你要改的那幾行。多出來的 `-` 是條目被吃掉，多出來的 `+` 是重複。
- 在段落交界處編輯，容易把下一個 `### 標題` 吃掉，後面的條目就歸錯類，而且沒有檢查會紅。改完列出最新一版的標題核對：

  ```bash
  awk '/^## \[/{n++} n==2 && /^### /' CHANGELOG.md
  ```

- 連到 `docs/` 以外的檔案，或 `docs/` 裡不是 `.md` 的檔案，用 GitHub 絕對網址。相對連結會讓網站建置失敗。

### After a rebase or a merge from `main`

- **計數可能無衝突地合成錯的數字**：兩支 PR 各自加過同一個計數時，git 不會報衝突。跑 `make version-check`，漂了用 `make sync-counts` 寫回。
- **產生的檔案有衝突時，重新產生，不要手動合併**：任取一邊，再跑產生它的指令。

## CI 怎麼檢查

必要檢查 `commitlint` 在 PR 開啟、改標題、推新 commit 時都會跑，與本地 commit-msg hook 是同一支程式（`scripts/tools/dx/pr_preflight.py`）。三項都要過：

1. PR 標題（加上 ` (#N)` 之後）。
2. 每個 commit 的標題。merge、revert、fixup commit 略過。
3. 至少一個 commit 有 `Self-Review-Pass-2`。

### commitlint 紅了怎麼修

| 哪裡不合規 | 做法 |
|---|---|
| 只有 PR 標題 | 在 GitHub 改標題，會自動重跑 |
| 最後一個 commit | `git commit --amend`，再 `git push --force-with-lease` |
| 更早的 commit | `python3 scripts/tools/dx/reword_chain.py`（不開編輯器，用法見 [Windows／Dev Container 手冊](windows-mcp-playbook.md#只需要改-commit-訊息時)）或 `git rebase -i origin/main`，再 `git push --force-with-lease` |

⚠️ 改 PR 標題不會修好 commit 的標題，兩邊各自檢查。

## 合併

用 `make squash-merge PR=<N>` 預覽訊息，加 `MERGE=1` 才真的合併。它從 PR 組出 squash 訊息、用同一套規則檢查，再合併。

- 分支落後 main，而且兩邊改到同一個檔時，它會拒絕。先更新分支，讓 CI 重跑。
- 從 GitHub 按鈕合併會繞過這些檢查。`Landed commit message` 會事後發現並開 issue，但已經進 main 的 commit 救不回來。
