---
title: "決策者評估指南"
tags: [getting-started, evaluation]
audience: [decision-maker]
lang: zh
---
# 決策者評估指南

> **Language / 語言：** **中文 (Current)** | [English](./for-decision-makers.en.md)

這頁給要決定是否導入的人：它解決什麼、換到什麼、要付出什麼、適不適合你、現在有多成熟。不需要技術背景。

## 解決什麼問題

很多團隊共用一套監控時，常見做法是每個團隊（以下稱「租戶」）各複製一份告警規則。租戶一多：

- **平台團隊變成瓶頸**：調一個數字也要排隊等人改規則。
- **規則各自走樣**：同一種告警有很多份，改了這份漏了那份，有的太吵、有的不響。
- **成本跟著租戶數長**：多一個租戶就多一整套規則要維護、要計算。

這個平台把「規則」和「數字」分開：規則只有一套，租戶只寫自己的數字。

```mermaid
graph LR
    subgraph before["各自複製"]
        A1["租戶 A"] --> R1["規則 A"]
        B1["租戶 B"] --> R2["規則 B"]
        C1["租戶 C"] --> R3["規則 C"]
    end
    subgraph after["本平台"]
        A2["租戶 A 的數字"] --> R["一套規則"]
        B2["租戶 B 的數字"] --> R
        C2["租戶 C 的數字"] --> R
    end
    R2 ~~~ B2
```

## 換到什麼

| 你在意的 | 得到的 | 依據 |
|---|---|---|
| 維護成本 | 新增租戶不必新增規則；改一次規則，所有租戶一起生效 | [下方實測](#一套規則差多少) |
| 上線速度 | 規則包已涵蓋的服務，新租戶加一個設定檔就有告警 | [已涵蓋的技術](../rule-packs/README.md) |
| 平台團隊的時間 | 租戶自己調數字、用範本加告警，不必會寫查詢語法；平台團隊負責審核與部署 | [租戶能做的事](for-tenants.md#常見操作) |
| 稽核 | 每次設定變更都是一筆 Git 紀錄，查得到誰改了什麼，也能還原 | [治理與安全](../governance-security.md) |
| 退路 | MIT 授權；規則是標準的 Prometheus 規則，設定是你自己 Git 裡的 YAML 檔 | [規則包原始檔](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/rule-packs) |

### 一套規則差多少

<!-- RULE_SCALE_VALUE_START -->

| 100 個租戶，同樣的告警 | 每個租戶複製一套 | 一套共用（本平台） |
|---|---:|---:|
| 要維護的規則 | 11,300 | 113 |
| 算完一輪 | 1,399 ms | 57 ms |
| Prometheus 記憶體 | 223 MiB | 181 MiB |

合成資料的實測（2026-12-29），不是客戶環境的數字。用 4 顆 CPU 最大測到 2,500 個租戶，規則每 15 秒評估一次，沒有漏掉任何一次，資料庫全部停機時也是。

<!-- RULE_SCALE_VALUE_END -->

只給 2 顆 CPU 時，2,500 個租戶的資料庫全部停機會漏掉評估。量測條件與更多規模見[性能基準](../benchmarks.md)。

## 要付出什麼

- **前提**：已經在用 Prometheus 或相容系統，而且每筆監控資料分得出屬於哪個租戶。
- **多一個服務要維運**：平台會在你的叢集裡加一個服務，負責把租戶的數字交給 Prometheus。要給租戶網頁介面時，再加裝管理介面與 API。
- **既有規則要搬**：可以先原樣搬進來、新舊並行比對，再決定要不要改用平台的規則。見[遷移指南](../migration-guide.md)。
- **部署流程要接上 Git**：改設定要經過審核、合併、部署才生效，不是按下儲存就立刻改變。

## 適合你嗎

| 適合 | 不太適合 |
|---|---|
| 要替很多租戶或團隊管理告警 | 只有一個租戶，或規則很少 |
| 希望租戶自助，又要留下審核與紀錄 | 監控不在 Prometheus 生態 |
| 設定已經或打算走 Git | 需要設定一改就立刻生效 |

## 成熟度

| 狀態 | 能力 |
|---|---|
| 可用於生產 | 規則引擎、租戶自訂告警、經 Git 的設定寫入 |
| 可部署，還沒正式發布 | 租戶聯邦：讓租戶把自己的指標拉回自己的監控系統（[說明](../integration/tenant-federation.md)） |

評估時請一併考慮：

- **還沒有公開的客戶案例**。規模與效能數字都來自合成資料的量測，導入前請用自己的資料驗證。
- **已發布的 v2.9.0 還不夠用**：目前的部署方式需要比它新的映像與 chart，下一版發布前要請工程師從原始碼建置。見 [GitOps 部署](../integration/gitops-deployment.md)與[管理介面安裝前要知道](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.md)。 <!-- image-caveat: v2.9.0 -->
- **供應鏈證明還沒涵蓋全部元件**：檢查與遷移工具 da-tools 的發布檔附簽章與軟體物料清單（SBOM），[可以自行驗證](../migration-toolkit-installation.md)；threshold-exporter、tenant-api 與 da-portal 的映像目前沒有簽章。 <!-- image-caveat: v2.9.0 -->

設計上的取捨都有[決策紀錄](../adr/README.md)，各版變更見 [CHANGELOG](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md)。

## 下一步

1. **看它動起來**：請工程師[在本機試用](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)，只需要 Docker。
2. **交給技術團隊評估**：[平台工程師上手指南](for-platform-engineers.md)、[部署方式怎麼選](decision-matrix.md)。
3. **已有告警規則**：[選一條遷移路線](../migration-guide.md#先選路線)。
