---
title: "開發工具待辦"
tags: [dx, tooling, backlog, internal]
audience: [maintainers, contributors]
lang: zh
version: v2.9.0
---

# 開發工具待辦

這裡放**還沒做、也還沒有人排**的工具與測試改善，每項寫明什麼情況下才值得動手。做完或決定不做就刪掉該列：交付紀錄在 [CHANGELOG](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md)，正在做的事在 GitHub issue。產品功能方向在[未來擴展路線](../design/roadmap-future.md)。

## 候選

| 問題 | 什麼時候做 | 做法 |
|---|---|---|
| Portal 的「多指標告警預覽」滑桿上限是閾值的兩倍，位元組數、consumer lag 這類大數值每格跨距太大，調不細 | 有使用者要用它預覽大數值指標 | `AlertPreviewTab.jsx` 的 `getSliderMax` 在閾值超過 10000 時改用對數刻度 |
| 部署精靈與告警建立工具的步驟內容直接寫在主元件裡，某一步出錯會讓整個工具顯示錯誤畫面 | 有人回報「某一步壞掉、整個精靈不能用」，或下次大改這兩支 | 見〈[拆步驟元件的注意事項](#拆步驟元件的注意事項)〉 |
| `make win-commit` 的 `FILES` 沒加引號，檔名含空格會被切開 | repo 出現含空格的路徑 | `make/escape-hatch.mk` 呼叫 `win_git_escape.bat add` 前逐檔加引號 |
| 退役時先刪了監控目標、租戶設定還留在 `conf.d/`，`TenantExporterAbsent` 會一直以 critical 響 | 第一次在退役時被叫醒 | CI 檢查：PR 刪掉某租戶的 exporter 部署時，要求同一支 PR 或更早就移除它的設定 |
| Renovate 改得動工具版號，改不動下載檔的 SHA-256，所以 `Toolchain binaries` PR 一開就是紅的，要人在分支上跑 `make toolchain-fixup` | 這個手動步驟成為負擔 | self-hosted Renovate 的 `postUpgradeTasks` 自動跑同一個指令 |

### 拆步驟元件的注意事項

適用 `deployment-wizard.jsx`（6 步）與 `alert-builder.jsx`（4 步）。先把每個步驟抽成 `<工具>/components/Step*.jsx`，再用一個 `<ErrorBoundary key={currentStep.id} scope={...}>` 包住全部步驟；`key` 讓換步驟時重新掛載。寫法照 `cicd-setup-wizard.jsx`。

- **部署精靈的 `auth` 步驟有第二個條件 `config.tier === 'tier2'`，要留在主元件**。搬進步驟元件會讓導覽列顯示這一步、內容卻是空白，使用者卡住。
- 主元件會一次縮短一大半，`sed-damage-guard` 會擋。確認內容沒掉之後，用 `SED_DAMAGE_ALLOW_SHRINK=<兩個路徑> git commit ...` 只放行這一次。

## 加一項

- **只是想法**：在上表加一列，三欄都要填；寫不出「什麼時候做」就不要加。
- **已經要追蹤**：先開 issue，編號就是 `TRK-<issue 號>`，把該列移成一個 `###` 小節，標題正下方放 [ADR-501](../adr/501-one-source-for-planning-items.md) 規定的 YAML 區塊，再跑 `make planning-index`。
