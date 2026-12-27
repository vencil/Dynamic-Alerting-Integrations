---
title: "未來擴展路線"
tags: [architecture, roadmap, design]
audience: [platform-engineer, devops, decision-maker]
version: v2.9.0
parent: architecture-and-design.md
lang: zh
---
# 未來擴展路線

> **Language / 語言：** **中文 (Current)** | [English](./roadmap-future.en.md)

這頁只列**還沒做**的方向，以及什麼情況下會動手。每一列都不是承諾，也沒有排時間。

- 已經發布了什麼：看 [CHANGELOG](../CHANGELOG.md)。
- 下一版的進度：看 [GitHub milestones](https://github.com/vencil/Dynamic-Alerting-Integrations/milestones)。
- 已合併、還沒發布的變更：看 repo 的 [`changelog.d/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/changelog.d)。

## 方向

| 方向 | 做了會有什麼 | 什麼時候動手 |
|---|---|---|
| **設計已有，等條件成立** | | |
| 管理介面更新時，寫入也不中斷 | 更新 tenant-api 時不再有短暫不能存檔的空檔 | 寫入需要不中斷更新，或同時有兩個副本在寫成了真實風險（[ADR-304](../adr/304-tenant-api-has-exactly-one-writer.md)） |
| 用 kubectl 管理租戶設定 | 習慣 Kubernetes 物件的團隊不必改成在 Git 裡寫 YAML 檔 | 有客戶明確需要；會做在 tenant-api 裡，不另立 operator（[ADR-403](../adr/403-operator-native-integration-path.md)） |
| 更多指標能依版本設閾值 | 目前只有容器的 CPU 與記憶體可以，之後資料庫等指標也行 | 有客戶要在其他指標上這樣設（[#716](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/716)） |
| 同一租戶內依欄位授權 | 例如某個角色能改閾值，但不能改通知對象 | 兩個以上使用者提出這個需求（[#441](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/441)） |
| **還在構想，沒有設計** | | |
| 只對某一個叢集開維護模式 | 一個叢集維護時，同一租戶在其他叢集的告警照常。目前維護模式對整個租戶生效，只靜音一個叢集要自己在 Alertmanager 挑告警下 silence（[有些告警的叢集標籤不代表出事的叢集](multi-cluster-tenants.md#5-告警上的叢集去重與通知)） | 有租戶跨叢集部署，而且需要逐叢集維護（[ADR-107](../adr/107-alerts-during-planned-maintenance-and-operations.md)） |
| 閾值自動調整 | 依歷史用量與週期調整閾值，手動設的值當安全下限 | 先有時序分析與季節性偵測的能力 |
| 匯出到其他監控平台 | 同一份設定也能產生 Datadog 或 Terraform 的告警 | 先決定告警規則的運算式怎麼翻成對方的語法 |
| 在 Slack、Teams 裡操作 | 直接在聊天室查租戶狀態、開靜默 | 先決定機器人的身分怎麼對應到租戶權限 |
| 在管理介面看到 PR 的檢查結果 | 不必切到 Git 平台就知道設定有沒有通過檢查 | 先讓 tenant-api 能讀 Git 平台的檢查狀態 |
| 追蹤告警的處理過程 | 從觸發、認領、調查到事後檢討都留下紀錄 | 先設計告警的生命週期模型 |

想推進某個方向，或有這裡沒列的需求，請[開 issue](https://github.com/vencil/Dynamic-Alerting-Integrations/issues) 說明你的情況。開發工具的待辦另外放在[開發工具待辦](../internal/dx-tooling-backlog.md)。
