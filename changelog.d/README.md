# changelog.d — 還沒發布的變更

`CHANGELOG.md` 的 `## [Unreleased]` 已經凍結（[#2102](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2102)）：往裡面**新增**條目會被 `changelog-format` 擋下。還沒發布的變更，一律在這個目錄各寫一個片段檔，發版時由程式組成 GitHub Release 的說明與附檔 `CHANGES.md`。變更太多的那一版，說明的開頭改用 `.github/release-summary.md` 的摘要。

為什麼：每支 PR 都把條目接在同一個檔案、同幾段的末尾，任兩支並行的 PR 就一定在 CHANGELOG 衝突，前一支合進去、其餘都得 rebase。一個變更一個檔案，就不會改到同一行。

## 格式

檔名：`<issue>-<短描述>.md`，例如 `2102-changelog-fragments.md`，kebab-case。沒有 issue 就只用短描述。

```markdown
---
section: Changed
topic: ci
issues: [2102]
breaking: true
created: 2026-09-26T15:40:00+08:00
---
- **一句話說清楚改了什麼（scope；[#2102](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2102)）**：給使用者看的重點，3–6 行。
```

- `section`：`Added` / `Changed` / `Deprecated` / `Removed` / `Fixed` / `Security` 其中之一。
- `topic`：組裝時的分組鍵（kebab-case），例如 component 或 epic 名：`exporter`、`tenant-api`、`ci`、`confd-family`。同一主題的條目會排在一起。
- `issues`：相關 issue 編號清單；沒有就寫 `[]`，但不能省略這個鍵。
- `breaking`：**升級要不要動手**。使用已發布的映像、chart、`da-tools`、rule pack，或自己的 conf.d、API 呼叫端要改東西才能升級，寫 `true`，本文以 `- **標題**` 開頭並說明怎麼改；發布說明會把它排在最前面。只影響本 repo 開發者的不算。可以省略，等於 `false`；但本文提到 breaking、不相容，或 `section` 是 `Removed` 時一定要明寫 `true` 或 `false`。
- `created`：建立時間，帶時區（`date -Iseconds`）。同一主題內依它排先後。
- 本文：**恰好一個** column-0 的 `- ` 條目（可以有縮排的續行），上限 1,000 字元。量測數字放 commit 或 issue，不放這裡。

## 規則

- ⛔ **修改還沒發布的功能，要改它原本的片段檔，不要另外新增一份。** 發版的 release note 描述的是「相對上一版的淨變化」，讀者不需要知道它在開發期間被改過幾次。組裝時同一個 issue 出現多份片段會印出提醒。
- 已經發布過的功能再修改，才新增一份片段（通常是 `Changed` 或 `Fixed`）。已發布的片段留在這裡，不用刪；之後再改它，內容也不會進新版的說明。
- 連到 `docs/` 以外的連結用絕對 GitHub URL；`docs/…` 在組裝時會改成該版 commit 的網址。
- rule pack 告警的 alertname 改名或移除：舊規則直接刪除、不留 deprecation shim，寫 `Removed` 片段並標 `breaking: true`，附外部 Alertmanager matcher 的遷移說明（[#3682](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3682)：「下一個 release 移除」沒有機制在守，shim 期間同一次停機會 page 兩次）。只限 alertname；閾值 key 改名照舊走 threshold registry 的 `deprecated_aliases`（2 個 release 過渡窗）。
- 閾值 key 退役（alias 窗口關閉，或改名、改單位後舊 key 不再讀）時，把舊 key 登記到 registry 的 `retired_keys`（[#3829](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3829)），它在每一層都會被判為 error 並點名替代 key。**單位**變了（例如絕對數改成百分比）不算改名：直接登記 `retired_keys`、不設 `deprecated_aliases`，因為 alias 會把舊值原樣當成新單位用；寫 `breaking: true` 的片段，說明新 key 與怎麼換算（[#3778](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3778)）。登記的同一顆 commit 要把文件、範例、腳本與 portal 裡的舊 key 換成現役 key：hook `retired-keys-not-taught` 以 `retired_keys` 為唯一名單，舊 key（含 `<old>_critical`）還出現在 registry、CHANGELOG、`changelog.d/`、測試與由 registry 生成的文字（重新產生後逐位元組相同才算，例如 `retired_threshold_keys_gen.go`；生成檔不要手改、也不要加標記）以外的地方就紅；真的在解釋退役的那一行，在該行或上一行標 `retired-key-mention: <key>`（Markdown 用 `<!-- … -->` 包起來）。

## 工具

```bash
python3 scripts/tools/dx/generate_changelog.py --fragments   # lint 全部片段（pre-commit 的 changelog-fragments 會自動跑）
python3 scripts/tools/dx/generate_changelog.py --assemble    # 印出全部片段組裝後的 markdown
python3 scripts/tools/dx/release_notes.py --version 2027.1.0 --out .build/notes   # 預覽下一版的說明（只讀已 commit 的）
```

這一版的變更，是上一版的 commit 裡沒有的那些片段；沒有要人組裝或清掉的東西。發版流程見 [release playbook](../docs/internal/github-release-playbook.md)。
