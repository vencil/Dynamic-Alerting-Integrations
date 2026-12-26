---
title: "架構與設計 — 動態多租戶警報平台技術白皮書"
tags: [architecture, core-design]
audience: [platform-engineer, sre, decision-maker]
version: v2.9.0
lang: zh
---
# 架構與設計 — 動態多租戶警報平台技術白皮書

> **Language / 語言：** **中文 (Current)** | [English](./architecture-and-design.en.md)

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

## 簡介

這是「多租戶動態警報平台」的**架構 Hub**——一頁看懂系統怎麼組成、各設計概念是什麼，再路由到深入的 spoke 文件。技術深度為 Platform Engineer / SRE 寫；決策者的商業價值評估請直接看 [決策者評估指南](getting-started/for-decision-makers.md)，本頁業務影響欄僅為各技術概念的用途註解。

> 📖 **遇到不熟的術語**（`group_left`、Projected Volume、三態、Cardinality Guard、Sentinel Alert 等）？隨時查 [術語表](glossary.md)。

**如何讀**（讀者隨時可切換，且常多人同看一份）：

| 你是… | 先看 | 想深入再看 |
|---|---|---|
| 企業決策者 | [決策者評估指南](getting-started/for-decision-makers.md)（商業價值 + 證據） | [設計概念總覽](#設計概念總覽)、[性能基準](benchmarks.md) |
| 新讀者 / 初次了解 | 簡介、[§1 系統架構圖](#1-系統架構圖-system-architecture-diagram) | 設計概念總覽 |
| Platform / SRE | 全文 + 各 spoke | — |
| Domain Expert（DBA/Infra） | 設計概念總覽、Tenant API | [Config-Driven 設計](design/config-driven.md) |

> **多人同看**：先共享 **簡介 + §1 系統架構圖**（人人都懂的全貌），再各自下鑽到關心的 spoke。

**相關文件**：

| 文件 | 涵蓋主題 | 主要讀者 |
|------|---------|---------|
| *設計深入（spoke）* | | |
| [Config-Driven 設計](design/config-driven.md) | 三態配置、Directory Scanner、多層嚴重度、排程閾值、路由、Tenant API、繼承引擎 | Platform / SRE / Domain Expert |
| [conf.d 讀寫規格](design/conf-d-reading-and-writing.md) | 解析結果 JSON、讀不了的寫法、寫入驗證流程、錯誤碼與上限（決定與理由在 ADR-203） | Platform / SRE |
| [conf.d 切片規格](design/conf-d-configmap-shards.md) | 切片的切法、路徑編碼、權限、舊切片回收與告警處理（決定與理由在 ADR-207） | Platform / SRE |
| [共用資料庫分區移轉規格](design/shared-database-partitions.md) | `_partition_owners` 的欄位與錯誤條件、`db_name` 取值、join 運算式、四條告警何時響（決定與理由在 ADR-110） | Platform / SRE |
| [自訂告警規格](design/custom-alerts.md) | 租戶的 `_custom_alerts` 怎麼宣告、寫入與驗證，各 recipe 的條件、門檻與可用的值，相關告警何時觸發（決定與理由在 ADR-105） | Platform / SRE |
| [租戶日誌隔離與投影規格](design/tenant-log-isolation.md) | 稽核列怎麼進租戶分區、gateway 擋下哪些日誌查詢、AccountID 怎麼配發與還原：判準、欄位、預設值與範例（決定與理由在 ADR-405） | Platform / SRE |
| [租戶指標聯邦規格](design/tenant-metrics-federation.md) | 租戶把自己的指標拉回自家系統時，token、白名單收錄、gateway、proxy 與稽核的欄位、數值、判定表與告警門檻（決定與理由在 ADR-404） | Platform / SRE |
| [多叢集同租戶規格](design/multi-cluster-tenants.md) | 同一個租戶跑在多個叢集時，叢集身分、規則寫法、存在判定、各告警與 recipe 的逐叢集語意，以及已知的誤報與漏報（決定與理由在 ADR-401） | Platform / SRE |
| [conf.d 繼承與合併規格](design/conf-d-inheritance.md) | `null` 與 `"disable"` 在各層的結果、主要頂層鍵由誰讀、雙雜湊怎麼算、路由設定的限制、內建層的寫法與版本落差（決定與理由在 ADR-201） | Platform / SRE |
| [Rule Packs 與 Projected Volume](design/rule-packs.md) | 規則包、三部分結構、雙語 Annotation | Platform / Domain Expert |
| [高可用性 (HA)](design/high-availability.md) | 2 副本策略、PDB、滾動更新、SLA 99.9%+ | Platform / SRE |
| [Runtime Canary 設計](design/runtime-canary.md) | 自訂告警編譯管線端到端活性、dead-man's-switch、壞租戶隔離兩層說明（ADR-106 設計就緒） | Platform / SRE |
| [Recipe would-fire 預覽設計](design/recipe-would-fire-preview.md) | 在同一 modal 看 recipe 會不會 fire；compiler+promtool inverted-assert、facade host、合成輸入（#657 P1 設計就緒） | Platform / Domain Expert / SRE |
| [未來擴展路線](design/roadmap-future.md) | v2.9.0 已交付 + v2.10.0+ 長期探索 | Platform / 決策者 |
| *專題* | | |
| [性能基準](benchmarks.md) | 規模 / 速度 / 容量 / 穩定的實測數字 | Platform / SRE / 決策者 |
| [告警設計入門](alerting-design-fundamentals.md) · [SLO 與錯誤預算](alerting-slo-error-budget.md) · [告警動作與冪等](alerting-best-practices.md) | 告警最佳實務系列：症狀導向設計、SLO/burn-rate 門檻、冪等光譜、動作層護欄、「準則 × 平台 enforce」對照 | SRE / Domain Expert / 租戶 |
| [治理與安全](governance-security.md) | 稽核、安全紀律 | Platform / Security |
| [故障排查](troubleshooting.md) | 邊界案例、疑難排解 | Platform / SRE / 租戶 |
| [驗證場景與平台行為](scenarios/verified-scenarios.md) | 場景矩陣 | Platform / SRE |
| *導入與遷移* | | |
| [遷移引擎](migration-engine.md) | 既有 PromRule corpus 的 AST 遷移 | Platform / DevOps |
| [Migration Toolkit 安裝](migration-toolkit-installation.md) | 三條交付路徑、supply-chain 驗證 | Platform / DevOps |
| [VCS 整合](vcs-integration-guide.md) | GitOps / forge 整合 | Platform / DevOps |

---

## 1. 系統架構圖 (System Architecture Diagram)

### 1.1 C4 Context — 系統邊界與角色互動

```mermaid
graph TB
    PT["👤 Platform Team<br/>管理 _defaults.yaml<br/>維護 Rule Packs"]
    TT["👤 Tenant Team<br/>管理 tenant YAML<br/>設定閾值"]
    Git["📂 Git Repository<br/>conf.d/ + rule-packs/"]

    subgraph DAP["Dynamic Alerting Platform"]
        TE["threshold-exporter<br/>×2 HA"]
        PM["Prometheus<br/>+ Rule Packs"]
        CM["ConfigMap<br/>threshold-config"]
    end

    AM["📟 Alertmanager<br/>→ Slack / PagerDuty"]

    PT -->|"PR: _defaults.yaml<br/>+ Rule Pack YAML"| Git
    TT -->|"PR: tenant YAML<br/>(閾值設定)"| Git
    Git -->|"GitOps sync<br/>(ArgoCD/Flux)"| CM
    CM -->|"SHA-256<br/>hot-reload"| TE
    TE -->|"Prometheus<br/>metrics :8080"| PM
    PM -->|"Alert rules<br/>evaluation"| AM

    style DAP fill:#e8f4fd,stroke:#1a73e8
    style Git fill:#f0f0f0,stroke:#666
    style AM fill:#fff3e0,stroke:#e65100
```

### 1.2 系統內部架構 (Internal Architecture)

```mermaid
graph TB
    subgraph Cluster["Kind Cluster: dynamic-alerting-cluster"]
        subgraph TenantA["Namespace: db-a (Tenant A)"]
            ExpA["Tenant A Exporter<br/>(MariaDB, Redis, etc.)"]
        end

        subgraph TenantB["Namespace: db-b (Tenant B)"]
            ExpB["Tenant B Exporter<br/>(MongoDB, Elasticsearch, etc.)"]
        end

        subgraph Monitoring["Namespace: monitoring"]
            subgraph Config["ConfigMap Volume Mounts"]
                CfgDefault["_defaults.yaml<br/>(Platform Defaults)"]
                CfgTenantA["db-a.yaml<br/>(Tenant A Overrides)"]
                CfgTenantB["db-b.yaml<br/>(Tenant B Overrides)"]
            end

            subgraph Export["threshold-exporter<br/>(×2 HA Replicas)"]
                TE1["Replica 1<br/>port 8080"]
                TE2["Replica 2<br/>port 8080"]
            end

            subgraph Rules["Projected Volume<br/>Rule Packs"]
                RP1["prometheus-rules-mariadb"]
                RP2["prometheus-rules-postgresql"]
                RP3["prometheus-rules-kubernetes"]
                RP4["prometheus-rules-redis"]
                RP5["prometheus-rules-mongodb"]
                RP6["prometheus-rules-elasticsearch"]
                RP7["prometheus-rules-oracle"]
                RP8["prometheus-rules-db2"]
                RP9["prometheus-rules-clickhouse"]
                RP10["prometheus-rules-kafka"]
                RP11["prometheus-rules-rabbitmq"]
                RP12["prometheus-rules-jvm"]
                RP13["prometheus-rules-nginx"]
                RP14["prometheus-rules-operational"]
                RP15["prometheus-rules-platform"]
                RP16["prometheus-rules-liveness"]
            end

            Prom["Prometheus<br/>(Scrape: TE, Rule Evaluation)"]
            AM["Alertmanager<br/>(Routing, Dedup, Grouping)"]
            Slack["Slack / Email<br/>(Notifications)"]
        end
    end

    Git["Git Repository<br/>(Source of Truth)"]
    Scanner["Directory Scanner<br/>(conf.d/)"]

    Git -->|Pull| Scanner
    Scanner -->|Hot-reload<br/>SHA-256 hash| Config
    Config -->|Mount| Export
    ExpA -->|Scrape| Prom
    ExpB -->|Scrape| Prom
    Config -->|Load YAML| TE1
    Config -->|Load YAML| TE2
    TE1 -->|Expose metrics| Prom
    TE2 -->|Expose metrics| Prom
    Rules -->|Mount| Prom
    Prom -->|Evaluate rules<br/>group_left matching| Prom
    Prom -->|Fire alerts| AM
    AM -->|Route & Deduplicate| Slack
```

**架構要點：**
1. **Directory Scanner** 掃描 `conf.d/` 目錄，自動發現 `_defaults.yaml` 和租戶配置文件
2. **threshold-exporter × 2 HA Replicas** 讀取 ConfigMap，輸出三態 Prometheus 指標
3. **Projected Volume** 掛載 16 個獨立規則包，零 PR 衝突，各團隊獨立擁有
4. **Prometheus** 使用 `group_left` 向量匹配與用戶閾值進行聯接，實現 O(M) 複雜度（相比傳統 O(M×N)：固定 M 條規則 vs N×M 線性增長）

### 1.3 客戶導入與 GitOps 治理管線 (Day-0 / Day-1 / Day-2)

客戶導入管線把「Day-0 把既有 PromRule corpus 轉進來」「Day-1 用 GitOps PR 治理」「Day-2 運行期熱重載」三階段串成一條可離線、可在 air-gapped 跑、可獨立驗 supply-chain 的端到端流程。逐租戶的 `migrate` 把規則原樣遷移成 migrated 規則檔、交給抓取原始指標的那台 Prometheus（或 federation 的 edge）載入，conf.d 這一側只管切換（`_routing_migrated`，[#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)）：

```mermaid
graph LR
    subgraph Day0["Day-0: Customer Migration"]
        PR["PromRule corpus<br/>(CRD / YAML)"] -->|da-parser| JSON["Canonical JSON<br/>+ prom_portable flag"]
        PR -->|逐租戶 migrate| MIG["migrated 規則檔<br/>(.migration/migrated/&lt;id&gt;/rules.yml)"]
    end

    subgraph Day1["Day-1: GitOps 治理"]
        MIG -->|客戶自己的 PR| PR2["conf.d PR<br/>(_defaults.yaml + &lt;id&gt;.yaml)"]
        PR2 -->|da-guard CI gate| LINT["sticky PR comment<br/>(Schema / Cardinality / Redundant-override<br/>+ route generator: Routing)"]
    end

    subgraph Day2["Day-2: Runtime"]
        LINT -->|Merge| GIT["Git repo (conf.d/)"]
        GIT -->|ArgoCD / Flux| CM["ConfigMap"]
        CM -->|dual-hash hot-reload| TE["threshold-exporter"]
    end

    style Day0 fill:#fff3e0,stroke:#d6b656
    style Day1 fill:#e8f4fd,stroke:#1a73e8
    style Day2 fill:#e8f5e9,stroke:#43a047
```

**全週期治理特色：**
- **零 vendor lock-in**：遷移工具為每條規則保留「可回 Prom」可移植標記，遷入 VictoriaMetrics 後仍能識別可回 Prometheus 的子集。
- **CI 自動把關**：da-guard 的 Schema / Cardinality / 冗餘 override 檢查，加上同一個 workflow 跑的 route generator 判 Routing（[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) 起 da-guard 不判路由），以 sticky PR comment 回報（同一則留言原地更新、不洗版）+ artifact 保留。
- **三條交付路徑**：Docker image / 多架構 static binary / air-gapped tar，每條路徑 cosign keyless 簽章 + SBOM（SPDX / CycloneDX）；客戶 `make verify-release` 一鍵驗 supply-chain。

---

## 設計概念總覽

> 商業價值、ROI 與適配評估見 [決策者評估指南](getting-started/for-decision-makers.md)；本頁專注技術機制。

下表是**核心設計概念**的索引（timeless 能力，非逐版交付清單；版本歷史見 [§5](#5-未來路線-roadmap)）。每項都有獨立 spoke 文件深入：

| 設計概念 | 業務影響 | 技術機制 | 詳見 |
|--------|---------|---------|------|
| **Config-Driven 架構** | 新增租戶零額外規則成本；rule-pack 涵蓋的指標只需一個 YAML 檔（複雜/拓樸指標的遷移時間見[遷移指南](migration-guide.md)） | 三態配置、Directory Scanner、階層式 `conf.d/`（ADR-200）、`_defaults.yaml` L0→L3 繼承（ADR-201）、dual-hash 熱重載 | [config-driven.md](design/config-driven.md) |
| **繼承引擎** | 配置乾淨化、減少重複、多層次預設管理 | `_defaults.yaml` L0→L3 深合併（ADR-201）+ 雙雜湊（source + merged）精確熱重載 + debounce 防 ConfigMap symlink rotation；扁平與階層式 `conf.d/` 共存（ADR-200） | [config-driven.md](design/config-driven.md) |
| **多層嚴重度** | 消除告警重複通知，團隊只收到最高優先級 | `_critical` 後綴、Severity Dedup、Alertmanager inhibit | [config-driven.md](design/config-driven.md) |
| **Regex 與排程式閾值** | 非工作時段自動調寬閾值，減少夜間假告警 | Regex 維度匹配、時間窗口排程 (UTC)、ResolveAt | [config-driven.md](design/config-driven.md) |
| **三態運營模式** | 維護窗口期間零告警干擾，自動恢復不遺忘 | Normal / Silent / Maintenance + expires 自動失效 | [config-driven.md](design/config-driven.md) |
| **Alert Routing** | 多通道通知確保關鍵告警必達正確人員 | 6 種 receiver、Timing Guardrails、Enforced Routing | [config-driven.md](design/config-driven.md) |
| **Tenant API** | Domain expert 可自助操作，無需 YAML 知識 | Commit-on-write + RBAC 熱更新 + PR Write-back + 套完繼承的 effective config endpoint | [config-driven.md](design/config-driven.md) |
| **Rule Packs** | 跨團隊並行開發零 PR 衝突 | 每個規則包各自掛載（Projected Volume）+ 三部分結構 + 雙語 Annotation | [rule-packs.md](design/rule-packs.md) |
| **客戶導入管線** | 既有 PromRule corpus → `conf.d/`；anti-vendor-lock-in；零 orphan tenant 風險 | 遷移鏈（解析 → `migrate` 逐租戶轉換 → conf.d PR → Dangling Defaults Guard）。圖示見 [§1.3](#13-客戶導入與-gitops-治理管線-day-0--day-1--day-2) | [migration-toolkit-installation.md](migration-toolkit-installation.md) |
| **效能架構** | 規則數不隨租戶數增長，評估成本低於逐租戶複製規則 | Pre-computed Recording Rule、O(M) 複雜度、Cardinality Guard | [benchmarks.md](benchmarks.md) |
| **高可用性 (HA)** | SLA 99.9%+ 警報可靠度，滾動更新零中斷 | 2 副本、PDB、`max by(tenant)` 防雙倍計算 | [high-availability.md](design/high-availability.md) |
| **未來路線** | 權限 × 可觀測性閉環 × 智慧化 | Field-level RBAC、Auto-Discovery、DaC、Anomaly-Aware Threshold | [roadmap-future.md](design/roadmap-future.md) |

---

## 2. 核心設計：Config-Driven 架構

Config-Driven 是平台核心：租戶與平台只改 YAML、不寫 PromQL，由三態配置 + Directory Scanner + 階層繼承 + 向量匹配規則組成。涵蓋主題分四組（完整詳解見 [config-driven.md](design/config-driven.md)）：

- **配置與繼承**：三態邏輯（自訂值 / 省略採預設 / 停用；⚠️ 僅適用有平台預設的 key——`optional_overrides:` 宣告的 key 平台不主張值，省略即無值）、`conf.d/` Directory Scanner + SHA-256 熱重載 + Incremental Reload、`_defaults.yaml` L0→L3 繼承、租戶↔namespace 映射（1:1 / N:1）。
- **告警語意**：多層嚴重度（`_critical` 後綴、`"value:severity"` 語法）、Regex 維度閾值（`=~`）、排程式閾值（UTC 時間窗、跨午夜）、三態運營模式（Normal / Silent / Maintenance + Sentinel Alert）。
- **路由**：6 種 receiver（Webhook / Email / Slack / Teams / RocketChat / PagerDuty）+ Timing Guardrails、Severity Dedup（Alertmanager inhibit）、per-rule 路由覆寫、平台強制路由（NOC 必收）、Routing Profiles 與域策略（ADR-104）。
- **效能與自助**：Pre-computed Recording Rule、O(M) 複雜度、Cardinality Guard、Tenant API（commit-on-write + RBAC 熱更新 + Portal 降級安全）。

---

## 3. Projected Volume 架構 (Rule Packs) — 簡介

平台管理 **16 個獨立規則包**。每個 Rule Pack 為自包含的三部分結構：

1. **Part 1：標準化記錄規則** — 正規化不同匯出器的原始指標
2. **Part 2：閾值標準化** — 產出 `tenant:alert_threshold:*` 指標，供 Alert Rule 匹配
3. **Part 3：警報規則** — 實際告警條件（含雙語 Annotation）

**優點：** 零 PR 衝突、團隊自主、可複用、獨立測試。**完整詳解見** [rule-packs.md](design/rule-packs.md)。

### 各規則包規則數

下表由 `generate_rule_pack_stats.py` 從 Rule Pack 來源 YAML 產生（`rule-pack-stats-check` hook 把關），**請勿手改**。此處先前是一行手寫的「139 個 Recording + 99 個 Alert」，實際早已是 166 / 161——本節改為自動產生，就不會再各自漂移。

<!-- RULE_PACK_STATS_START -->
| 規則包 | Exporter | Recording | Alert |
|--------|----------|-----------|-------|
| mariadb | mysqld_exporter | 19 | 24 |
| postgresql | postgres_exporter | 15 | 18 |
| redis | redis_exporter | 17 | 20 |
| mongodb | mongodb_exporter | 11 | 13 |
| elasticsearch | elasticsearch_exporter | 16 | 17 |
| oracle | query-exporter | 15 | 13 |
| db2 | query-exporter | 18 | 13 |
| clickhouse | built-in /metrics | 20 | 15 |
| kafka | kafka_exporter | 12 | 8 |
| rabbitmq | built-in rabbitmq_prometheus | 16 | 13 |
| jvm | Micrometer / client_java / jmx_exporter | 12 | 10 |
| nginx | nginx-prometheus-exporter | 9 | 9 |
| blackbox | blackbox_exporter | 8 | 6 |
| kubernetes | cAdvisor + kube-state-metrics | 58 | 28 |
| liveness | threshold-exporter | 1 | 7 |
| operational | threshold-exporter | 0 | 3 |
| platform | threshold-exporter | 1 | 68 |
| **合計** | | **248** | **285** |
<!-- RULE_PACK_STATS_END -->


---

> 💡 **互動工具**
>
> **容量規劃、依賴分析與驗證**：
>
> - [Capacity Planner](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/capacity-planner.jsx) — 估算叢集資源需求（基數、副本、記憶體）
> - [Dependency Graph](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/dependency-graph.jsx) — 視覺化 Rule Pack 與記錄規則的依賴關係
> - [PromQL Tester](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/promql-tester.jsx) — 測試與驗證 PromQL 查詢
>
> 更多工具見 [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/)

---

## 4. 高可用性設計 (High Availability)

threshold-exporter 採用 2 副本 + PodAntiAffinity + PodDisruptionBudget 策略，確保滾動更新零停機、維護期間始終有 1 個副本服務 Prometheus 抓取。Recording rule 使用 `max by(tenant)` 防止 HA 翻倍計算。

### 4.1 部署策略 (Deployment Strategy)

```yaml
replicas: 2
strategy:
  type: RollingUpdate
  rollingUpdate:
    maxUnavailable: 0    # 滾動更新零停機
    maxSurge: 1

affinity:
  podAntiAffinity:
    preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 100
        podAffinityTerm:
          topologyKey: kubernetes.io/hostname
```

**特性**：
- 2 副本分散於不同節點
- 滾動更新期間始終保持 1 個副本可用
- Kind 單節點叢集：軟 affinity 允許 bin-packing

### 4.2 Pod Disruption Budget

```yaml
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: threshold-exporter-pdb
spec:
  minAvailable: 1
  selector:
    matchLabels:
      app: threshold-exporter
```

**保證**：即使在主動維護期間，始終有 1 個副本服務 Prometheus 抓取

**完整部署 YAML 與 SLA 分析見** [high-availability.md](design/high-availability.md)

---

## 5. 未來路線 (Roadmap)

> 版本歷史（v2.7.0 → v2.9.0 各版交付了什麼）見 [CHANGELOG](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md)；本節只談現況與前瞻。

**現況（v2.9.0 已交付的能力骨幹）**：租戶自助告警（Custom Alerts、不寫 PromQL；平台 authored recipe，含宣告式 SLO burn-rate，[ADR-105](adr/105-custom-alert-engine.md) §11）+ 租戶聯邦（讀路徑 proxy + 2-tier policy + 金鑰輪替 + offboarding）+ 寫入平面單寫者韌性 + 平台日誌彙整。

**v2.10.0 規劃中**：租戶聯邦深化 × 反應式硬化延續。方向見 live milestone [v2.10.0](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/3)。

**長期探索**：

- **智慧化**：Anomaly-Aware Threshold、Log-to-Metric Bridge。
- **去耦合與整合**：Multi-Format Export、CRD、ChatOps。
- **細粒度權限**：Field-level RBAC、Tenant Auto-Discovery。
- **深水區（defer-with-trigger）**：寫入路徑 QoS 分流、調諧的觀察者效應、PromQL 沙箱——僅在達到觸發條件時才動，避免過早投資。

**完整路線圖見** [roadmap-future.md](design/roadmap-future.md)。

---

## 6. ADR 索引 (Architecture Decision Records)

> 自動產生 — `scripts/tools/dx/generate_adr_index.py` 從 `docs/adr/` frontmatter + `## 狀態` 區塊重新渲染。**新增或修改 ADR 後跑 `make adr-index`**；pre-commit drift gate 會擋 stale 表。

<!-- ADR_INDEX_START -->
**告警規則與通知（100–199）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-100 | [gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定](adr/100-gauge-ratio-recipe.md) | ✅ Accepted |
| ADR-101 | [change recipe — gauge 在一段時間內的變化量，以差值或比例判定](adr/101-change-recipe.md) | ✅ Accepted |
| ADR-102 | [版本感知閾值——同一個閾值以 version 標籤依版本分開，沒宣告的版本退回 default](adr/102-version-aware-thresholds-via-a-version-label.md) | ✅ Accepted |
| ADR-103 | [通知層抑制——嚴重度去重與租戶靜默](adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) | ✅ Accepted |
| ADR-104 | [跨域路由設定檔與域策略](adr/104-cross-domain-routing-profiles-and-domain-policies.md) | ✅ Accepted |
| ADR-105 | [自訂告警引擎——租戶選 recipe、填參數，平台編成告警規則](adr/105-custom-alert-engine.md) | ✅ Accepted |
| ADR-106 | [告警平面自我存活性 — 讓告警系統能偵測自己的死亡](adr/106-alerting-plane-self-liveness.md) | ✅ Accepted |
| ADR-107 | [計畫性維護與運維作業期間的告警 — 不建抑制子系統，也不建機器呼叫的靜音入口](adr/107-alerts-during-planned-maintenance-and-operations.md) | ✅ Accepted |
| ADR-108 | [租戶自訂告警跨租戶查詢隔離 — 編譯期邊界中和為主、評估期 ruler 隔離延後](adr/108-cross-tenant-query-isolation-for-tenant-custom-alerts.md) | ✅ Accepted |
| ADR-109 | [告警規則的故障注入驗證：遷移驗證，也是出貨 rule pack 的回歸量測](adr/109-fault-injection-validation-of-alert-rules.md) | ✅ Accepted |
| ADR-110 | [共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶](adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) | ✅ Accepted |
| ADR-111 | [端點探測——由 blackbox_exporter 探測租戶端點，出貨的規則包判定](adr/111-endpoint-probes.md) | ✅ Accepted |

**設定樹與交付（200–299）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-200 | [conf.d/ 目錄分層 + 混合模式 + 遷移策略](adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) | ✅ Accepted |
| ADR-201 | [conf.d 預設值逐層繼承、租戶檔只寫差異，並以雙雜湊判斷變更影響了誰](adr/201-conf-d-defaults-are-inherited-level-by-level.md) | ✅ Accepted |
| ADR-202 | [tenant id 合法字元集的單一來源](adr/202-single-source-for-the-legal-tenant-id-character-set.md) | ✅ Accepted |
| ADR-203 | [conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判](adr/203-conf-d-is-parsed-once.md) | ✅ Accepted |
| ADR-204 | [config-diff 改為比較渲染結果](adr/204-config-diff-compares-rendered-output.md) | ✅ Accepted |
| ADR-205 | [沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) | ✅ Accepted |
| ADR-206 | [依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘](adr/206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md) | ✅ Accepted |
| ADR-207 | [設定拆成多個不可變 ConfigMap，以滾動重啟換設定](adr/207-configuration-split-into-immutable-configmaps.md) | ✅ Accepted |

**tenant-api（300–399）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-300 | [執行期狀態放在 ConfigMap state store，不寫回 Git](adr/300-runtime-state-lives-in-a-configmap-state-store.md) | ✅ Accepted |
| ADR-301 | [tenant-api 把租戶設定寫回 Git，可選直接 commit 或開 PR](adr/301-tenant-api-writes-tenant-config-back-to-git.md) | ✅ Accepted |
| ADR-302 | [Multi-Tenant Grouping Architecture](adr/302-multi-tenant-grouping-architecture.md) | ✅ Accepted |
| ADR-303 | [開發用驗證旁路的五層防線](adr/303-dev-auth-bypass.md) | ✅ Accepted |
| ADR-304 | [tenant-api 的寫入只能有一個寫者，讀取可以水平擴展](adr/304-tenant-api-has-exactly-one-writer.md) | ✅ Accepted |
| ADR-305 | [tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) | ✅ Accepted |

**部署、多叢集與租戶聯邦（400–499）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-400 | [OCI Registry 替代 ChartMuseum](adr/400-oci-registry-over-chartmuseum.md) | ✅ Accepted |
| ADR-401 | [多叢集部署](adr/401-multi-cluster-deployment.md) | ✅ Accepted |
| ADR-402 | [租戶映射拓撲 (1:1, N:1)](adr/402-tenant-mapping-topologies.md) | ✅ Accepted |
| ADR-403 | [Operator-Native 整合路徑](adr/403-operator-native-integration-path.md) | ✅ Accepted |
| ADR-404 | [租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點](adr/404-tenants-pull-their-own-metrics-back.md) | ✅ Accepted |
| ADR-405 | [租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束](adr/405-tenants-query-their-own-logs-on-the-platform.md) | ✅ Accepted |
| ADR-406 | [偵測聯邦 token 撤銷被偷偷撤回 — 以叢集外的日誌對帳為主](adr/406-detecting-a-silently-undone-federation-token-revocation.md) | ✅ Accepted |

**Portal 與工程流程（500–599）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-500 | [Portal 樣式只用 design token、主題只認 `[data-theme]`，既有違規以 ESLint 只減不增](adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md) | ✅ Accepted |
| ADR-501 | [計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生](adr/501-one-source-for-planning-items.md) | ✅ Accepted |
| ADR-502 | [夜跑效能監測改用成對交錯量測，取代跨夜滑動錨點](adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) | ✅ Accepted |
| ADR-503 | [刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測](adr/503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md) | ✅ Accepted |

<!-- ADR_INDEX_END -->

ADR 完整檔案見 [`docs/adr/`](adr/)；ZH 為 SSOT primary，部分 ADR 另附 `.en.md` sibling（ADR-501 起多為 ZH-only，依語言政策）。

---

## 附錄：角色與工具速查

> 詳細工具用法見 [CLI Reference](cli-reference.md)。
