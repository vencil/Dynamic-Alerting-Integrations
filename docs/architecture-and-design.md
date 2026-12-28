---
title: "架構與設計"
tags: [architecture, core-design]
audience: [platform-engineer, sre, decision-maker]
version: v2.9.0
lang: zh
---
# 架構與設計

> **Language / 語言：** **中文 (Current)** | [English](./architecture-and-design.en.md)

這頁用幾分鐘說明系統由哪些部分組成、設定怎麼變成告警，以及為什麼這樣設計。細節都在各自的文件，[最後一節](#想深入時看哪份)幫你找。

- 要評估是否導入：看[決策者評估指南](getting-started/for-decision-makers.md)。
- 想用一個例子走完全程：看[一個閾值的旅程](adr/threshold-journey.md)。
- 遇到不熟的詞：查[術語表](glossary.md)。

## 核心想法

**閾值是資料，不是寫死在規則裡的數字。** 每個租戶的閾值都變成一條 Prometheus 指標，告警規則拿實際用量去比對同一個租戶的閾值。所以規則只要一套，新增租戶或改閾值都不必動規則。

## 系統總覽

```mermaid
graph LR
    subgraph src["誰寫什麼"]
        T["租戶<br/>閾值與通知對象"]
        U["管理介面<br/>＋ tenant-api"]
        PT["平台團隊<br/>預設值"]
    end
    GIT[("Git<br/>conf.d/")]
    subgraph run["叢集裡"]
        TE["threshold-exporter"]
        EXP["資料庫等<br/>各種 exporter"]
        RP["規則包"]
        PROM["Prometheus"]
        AM["Alertmanager"]
    end
    N["Slack、PagerDuty 等<br/>通知管道"]

    T -->|"PR"| GIT
    T -->|"在畫面上改"| U
    U -->|"代開 PR"| GIT
    PT -->|"PR"| GIT
    GIT -->|"閾值"| TE
    GIT -->|"通知路由"| AM
    TE -->|"閾值指標"| PROM
    EXP -->|"實際用量"| PROM
    RP -->|"共用規則"| PROM
    PROM -->|"超過閾值"| AM
    AM --> N
```

| 元件 | 做什麼 | 詳見 |
|---|---|---|
| `conf.d/` | Git 裡的 YAML 目錄樹，所有租戶設定的唯一正本 | [設定的寫法與行為](design/config-driven.md) |
| threshold-exporter | 讀設定，把每個閾值送成指標 | [元件說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md) |
| 規則包 | 各種資料庫與服務的現成告警規則，沒用到的可以不裝 | [規則包設計](design/rule-packs.md) |
| 管理介面與 tenant-api | 選裝。讓租戶在畫面上改設定，依權限只看得到自己的租戶 | [ADR-301](adr/301-tenant-api-writes-tenant-config-back-to-git.md) |
| da-tools | 命令列工具：遷移、檢查、切分設定、產生通知路由 | [CLI 參考](cli-reference.md) |

Prometheus、Alertmanager 與各種 exporter 可以沿用你現有的，見[接上現有監控](integration/README.md)。

## 從導入到日常運作

```mermaid
graph LR
    subgraph d0["導入"]
        OLD["既有告警規則"] -->|"da-tools migrate"| NEW["原樣搬來的規則檔"]
    end
    subgraph d1["每次改設定"]
        PR["conf.d PR"] --> CI["CI 檢查<br/>列出影響哪些租戶"] --> MERGE["審核、合併"]
    end
    subgraph d2["部署"]
        SPLIT["切成多個<br/>不可變 ConfigMap"] --> ROLL["exporter 滾動重啟<br/>換上新設定"]
        ROUTE["產生通知路由"] --> RELOAD["Alertmanager<br/>換上新路由"]
    end
    NEW -->|"切換時"| PR
    MERGE --> SPLIT
    MERGE --> ROUTE
```

- **導入**：沒有舊規則要搬就跳過。搬來的規則由抓取原始指標的那台 Prometheus 載入，和舊規則並行比對後再切換。見[遷移指南](migration-guide.md)。
- **每次改設定**：CI 在合併前檢查設定，並列出這次會影響哪些租戶。見[用 Git 管理設定並自動部署](integration/gitops-deployment.md)。
- **部署**：用 chart 部署時，改設定會重啟 exporter，不是就地重載；新的 pod 讀得了設定並開始服務，舊的才退場。見 [ADR-207](adr/207-configuration-split-into-immutable-configmaps.md)。

## 設計重點

| 設計 | 換到什麼 | 詳見 |
|---|---|---|
| 所有租戶共用一套規則 | 規則數不隨租戶數增加 | [性能基準](benchmarks.md) |
| 預設值逐層繼承 | 平台、領域、區域各寫各的預設，租戶只寫例外 | [繼承與合併規格](design/conf-d-inheritance.md) |
| 每個閾值有三種狀態 | 自訂、用預設、關掉，都是改一行 | [值的三種寫法](design/config-driven.md#值的三種寫法) |
| 依時段換閾值 | 夜間批次等時段可以放寬 | [依時段的閾值](design/thresholds.md#依時段) |
| 靜默與維護模式 | 作業期間少收通知，可設到期自動恢復；維護模式不會停掉每一條告警 | [靜默還是維護](design/tenant-reserved-keys.md#靜默還是維護) |
| 嚴重告警壓過警告 | 同一件事只通知最嚴重的那則，紀錄仍都留著 | [ADR-103](adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) |
| 通知對象也寫在設定裡 | 租戶自己決定送到哪；平台可以強制加送一份 | [通知路由](integration/notification-routing.md) |
| 自訂告警用範本 | 租戶選範本、填參數就有告警，不必寫 PromQL | [自訂告警規格](design/custom-alerts.md) |
| 每個規則包各自一個檔 | 不同團隊改自己的規則包，互不衝突 | [規則包設計](design/rule-packs.md) |
| exporter 跑兩個副本 | 更新時一直有副本在服務 | [高可用性](design/high-availability.md) |
| 在介面上改的租戶設定也寫回 Git | 每次設定變更都能審查、追溯與還原 | [治理與安全](governance-security.md) |

每個決定的理由、沒選的做法與代價，見[設計決策紀錄（ADR）](adr/README.md)。接下來的方向見[路線圖](design/roadmap-future.md)。

## 想深入時看哪份

| 想知道 | 看這份 |
|---|---|
| **設定** | |
| 設定放哪個檔、誰的值優先、怎麼生效 | [設定怎麼運作](design/config-driven.md) |
| 閾值的各種寫法 | [閾值怎麼寫](design/thresholds.md) |
| 靜默、維護與其他租戶設定 | [租戶設定鍵](design/tenant-reserved-keys.md) |
| 預設值怎麼一層層合併 | [conf.d 繼承與合併規格](design/conf-d-inheritance.md) |
| 哪些檔案會被拒讀、寫入怎麼驗證 | [conf.d 讀寫規格](design/conf-d-reading-and-writing.md) |
| 設定怎麼切成 ConfigMap、舊的何時回收 | [conf.d 切片規格](design/conf-d-configmap-shards.md) |
| **告警** | |
| 有哪些規則包、各有幾條規則 | [規則包設計](design/rule-packs.md) |
| 哪些故障會響、哪些還不會 | [告警涵蓋範圍](design/alert-coverage.md) |
| 每種自訂告警範本的條件與參數 | [自訂告警規格](design/custom-alerts.md) |
| 填完自訂告警，怎麼當場試算會不會響 | [自訂告警規格的試算一節](design/custom-alerts.md#試算會不會觸發) |
| 怎麼確認自訂告警的編譯流程還活著（尚未常駐部署） | [ADR-106 的 runtime canary 一節](adr/106-alerting-plane-self-liveness.md#runtime-canary-怎麼做) |
| 閾值該怎麼訂 | [告警設計入門](alerting-design-fundamentals.md)、[告警門檻與錯誤預算](alerting-slo-error-budget.md) |
| 告警接上自動化動作時要注意什麼 | [告警接上自動化動作](alerting-best-practices.md) |
| **多叢集與多租戶** | |
| 同一個租戶跑在多個叢集 | [多叢集同租戶規格](design/multi-cluster-tenants.md) |
| 幾個租戶共用一個資料庫 | [共用資料庫分區移轉規格](design/shared-database-partitions.md) |
| 租戶把指標拉回自己的系統 | [租戶指標聯邦規格](design/tenant-metrics-federation.md) |
| 租戶只查得到自己的日誌 | [租戶日誌隔離規格](design/tenant-log-isolation.md) |
| **維運** | |
| 副本數、節點故障與相關告警 | [高可用性](design/high-availability.md) |
| 出問題時怎麼查 | [故障排查](troubleshooting.md) |
