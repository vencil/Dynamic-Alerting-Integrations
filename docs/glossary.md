---
title: "術語表"
tags: [reference, glossary]
audience: [all]
lang: zh
---
# 術語表

> **Language / 語言：** **中文 (Current)** | [English](./glossary.en.md)

文件裡常見的名詞，依英文字母排序。想搜尋或依分類看，用[平台術語表工具](assets/jsx-loader.html?component=glossary&lang=zh)。

<!-- 每條定義寫成一行；下一行的 portal 註解給 Portal 術語表用，格式見 scripts/tools/dx/generate_portal_reference.py。改完跑 `make portal-reference`。 -->

---

## A

**ADR（Architecture Decision Record）**
:   架構決策紀錄：寫下一個設計決定當時的問題、選項與理由。見 [ADR 索引](adr/README.md)。
    <!-- portal: platform -->

**Alert Rule（告警規則）**
:   條件成立就觸發告警的 Prometheus 規則。Rule Pack 已經寫好，你只在租戶 YAML 填要比對的閾值；平台沒有的告警寫在 `_custom_alerts`。
    <!-- portal: rules | related: Rule Pack, Recording Rule, Threshold -->

**Alertmanager**
:   Prometheus 生態系裡負責分送、合併與抑制告警通知的元件。本平台依租戶設定產生它的路由與抑制規則。
    <!-- portal: routing | related: Routing, Inhibit Rule -->

**AST Migration Engine（AST 遷移引擎）**
:   `da-tools migrate` 的核心：把既有告警規則原樣搬過來，只在每個查詢加上租戶條件，並標上負責人與到期日。它讀的是 Prometheus 自己的語法樹（AST），不是字串取代。見 [遷移引擎](migration-engine.md)。
    <!-- portal: onboarding | related: Migration Toolkit, Shadow Monitoring | tool: migration-simulator -->

## B

**Blackbox Exporter**
:   從外部探測 HTTP／TCP／ICMP 端點的 Prometheus 工具。本平台用它確認 threshold-exporter 的端點有回應。
    <!-- portal: platform | related: threshold-exporter -->

**Blast Radius（影響範圍）**
:   一個變更會波及多大範圍。改平台預設值之前，用 [`da-tools guard defaults-impact`](cli-reference.md#guard) 看會影響哪些租戶。
    <!-- portal: onboarding | related: Config Drift -->

**BYO（Bring Your Own）**
:   沿用你現有的監控元件，不必換掉。見 [接上你自己的 Prometheus](integration/byo-prometheus-integration.md)、[接上你自己的 Alertmanager](integration/byo-alertmanager-integration.md)。
    <!-- portal: onboarding | related: Prometheus Operator -->

## C

**Cardinality Guard（數量上限）**
:   每個租戶最多能送出幾條閾值序列：預設 500，由根目錄 `_defaults.yaml` 的 `max_metrics_per_tenant` 調整。超過的部分丟棄、記 ERROR，並觸發 `TenantMetricsOverLimit` 告警，避免一個租戶寫錯設定拖垮整個 Prometheus。
    <!-- portal: config | related: Threshold, threshold-exporter -->

**Config Drift（設定漂移）**
:   實際執行的設定和 Git 裡的不一致。[`da-tools drift-detect`](cli-reference.md#drift-detect) 比對多個叢集的設定目錄；[`da-tools config-diff`](cli-reference.md#config-diff) 列出兩份設定的差異。
    <!-- portal: onboarding | related: Hot-Reload | tool: config-diff -->

**ConfigMap**
:   Kubernetes 存放非機密設定的物件。每個 Rule Pack 是一個 ConfigMap；用 Helm chart 部署時，租戶設定切成一個或多個名稱帶內容雜湊的 ConfigMap（`threshold-config-<雜湊>`），一個檔案一個 key。
    <!-- portal: k8s | related: Projected Volume, Tenant -->

**Custom Rule（自訂規則）**
:   平台沒有、由租戶自己定義的告警。先用 `_custom_alerts` 填表式的寫法；真的需要自己寫 PromQL 時，照 [自訂規則治理](custom-rule-governance.md) 的流程。
    <!-- portal: rules | related: Alert Rule, Rule Pack | tool: recipe-builder -->

## D

**da-tools**
:   平台的命令列工具，涵蓋接入、驗證、遷移、診斷與閾值調整。以容器映像 `ghcr.io/vencil/da-tools` 發佈，不必 clone repo。見 [CLI 參考](cli-reference.md)。
    <!-- portal: platform | related: Scaffold | tool: cli-playground -->

**Directory Scanner**
:   threshold-exporter 讀設定的方式：掃描 `conf.d/` 目錄下的 YAML，所以每個租戶可以有自己的檔案。
    <!-- portal: config | related: threshold-exporter, Hot-Reload -->

**Domain Expert（領域專家）**
:   熟悉某個資料庫或服務、決定該告警什麼的人。見 [領域專家指南](getting-started/for-domain-experts.md)。
    <!-- portal: core | related: Platform Engineer, Tenant -->

**Domain Policies（領域政策）**
:   平台對某一類租戶的路由限制，例如禁用某種收件者。寫在 `_domain_policy.yaml`，由 `da-tools generate-routes` 檢查。
    <!-- portal: routing | related: Routing, Webhook Domain Allowlist -->

**Dual-Perspective Annotation（雙視角說明）**
:   同一條告警帶兩份說明：`platform_summary` 給平台值班看基礎設施脈絡，`summary` 給租戶看對自己服務的影響。
    <!-- portal: routing | related: Enforced Routing -->

**Dynamic Alerting**
:   本平台的名稱：規則共用、閾值由各租戶用 YAML 設定的多租戶告警平台。
    <!-- portal: core | related: Multi-Tenant | tool: platform-demo -->

**Dynamic Runbook Injection（處置手冊自動帶入）**
:   租戶在 `_metadata` 填 `runbook_url`、負責人與等級，告警說明就會帶上，不必改規則。這些值以 `tenant_metadata_info` 指標提供、不進告警標籤，所以改它不會讓告警變成另一條。
    <!-- portal: routing | related: Runbook -->

## E

**Enforced Routing（平台強制通知）**
:   由平台設定（`_routing_enforced`）、租戶關不掉的額外通知，讓平台團隊也收到租戶的告警。見 [平台強制通知](integration/notification-routing.md#平台強制通知)。
    <!-- portal: routing | related: Routing, Dual-Perspective Annotation -->

## F

**Federation（聯邦抓取）**
:   多個叢集各有 Prometheus，由中央的 Prometheus 把指標拉過去統一評估。見 [多個叢集：集中管理告警](integration/federation-integration.md)。
    <!-- portal: onboarding | related: Multi-Tenant -->

## G

**Grafana Dashboard（Grafana 儀表板）**
:   平台附的 Grafana 儀表板，用來看閾值與告警狀態。見 [Grafana Dashboard 導覽](grafana-dashboards.md)。
    <!-- portal: platform -->

**`group_left`**
:   PromQL 的比對運算子。平台用它把每個租戶的指標對上自己的閾值，所以一條規則就能服務所有租戶。
    <!-- portal: rules | related: Recording Rule, Threshold -->

## H

**Hot-Reload（熱重載）**
:   設定檔就地變更時不必重啟：threshold-exporter 定時檢查掛載的目錄，內容的 SHA-256 變了就重新載入。用 Helm chart 部署時不走這條路，改設定會滾動重啟 Pod。見[改了設定怎麼生效](design/config-driven.md#改了設定怎麼生效)。
    <!-- portal: config | related: threshold-exporter, Config Drift -->

## I

**Inhibit Rule（抑制規則）**
:   Alertmanager 的規則：某條告警正在觸發時，不發另一條的通知。用於嚴重度去重與靜默模式。
    <!-- portal: routing | related: Severity Dedup, Sentinel Alert -->

## M

**Maintenance Mode（維護模式）**
:   計畫性維護時用（`_state_maintenance`）：大多數告警不觸發，也不留紀錄；整座叢集停擺這類少數告警照常觸發並通知。可用 `expires` 設定自動結束。要保留紀錄、只擋通知，用靜默模式。
    <!-- portal: ops | related: Silent Mode, Recurring Maintenance, Three-State Operational Model -->

**Migration Toolkit（遷移工具組）**
:   把既有 Prometheus 告警搬進平台的一組命令：`migrate`、`validate`、`cutover` 等。見 [遷移工具安裝](migration-toolkit-installation.md)。
    <!-- portal: onboarding | related: AST Migration Engine, Shadow Monitoring -->

**Multi-Tenant（多租戶）**
:   一套平台同時服務多個團隊，每個團隊有自己的閾值、通知對象與維護時段。
    <!-- portal: core | related: Tenant, Dynamic Alerting | tool: multi-tenant-comparison -->

## N

**N:1 Tenant Mapping（多對一租戶對應）**
:   把多個 Kubernetes namespace 算成同一個租戶，要設定兩處：資料庫指標用 `da-tools scaffold --namespaces` 產生 Prometheus relabel 設定；Kubernetes 告警由平台在 conf.d 根目錄 `_defaults.yaml` 的 `namespace_tenants:` 宣告。見 [ADR-402](adr/402-tenant-mapping-topologies.md)。
    <!-- portal: config | related: Tenant -->

## O

**OCI Registry**
:   存放容器映像與 Helm chart 的標準倉庫。本平台的映像與 chart 都發佈在 `ghcr.io/vencil/`。
    <!-- portal: k8s -->

**Operator CRD**
:   Prometheus Operator 用來描述監控設定的 Kubernetes 資源。`da-tools operator-generate` 產生 `PrometheusRule` 與 `ServiceMonitor`；告警路由則由 `da-tools generate-routes` 產生，經 Alertmanager 資源的 `spec.configSecret` 載入。
    <!-- portal: k8s | related: Prometheus Operator | tool: operator-setup-wizard -->

## P

**Platform Engineer（平台工程師）**
:   為所有租戶部署並維運平台的人。見 [平台工程師指南](getting-started/for-platform-engineers.md)。
    <!-- portal: core | related: Domain Expert, Tenant -->

**Projected Volume**
:   把多個 ConfigMap 掛到同一個目錄的 Kubernetes 儲存卷。用 manifest 部署時，Rule Pack 就是這樣掛進 Prometheus；用 Prometheus Operator 時改以 `PrometheusRule` 提供。
    <!-- portal: k8s | related: ConfigMap, Rule Pack -->

**Prometheus Operator**
:   用 Kubernetes 資源管理 Prometheus 與 Alertmanager 的元件。已經在用的環境可以直接整合，見 [Prometheus Operator 整合](integration/prometheus-operator-integration.md)。
    <!-- portal: k8s | related: Operator CRD, BYO | tool: operator-setup-wizard -->

## R

**Receiver（收件者）**
:   告警通知送到哪裡。支援 webhook、email、slack、teams、rocketchat、pagerduty，由租戶在 `_routing.receiver` 設定。
    <!-- portal: routing | related: Routing | tool: notification-previewer -->

**Recording Rule（錄製規則）**
:   Prometheus 先算好並存起來的查詢結果，讓告警比對更快。Rule Pack 已經包含，你不用自己寫。
    <!-- portal: rules | related: Rule Pack, Alert Rule -->

**Recurring Maintenance（週期性維護）**
:   每週固定時段自動進入維護模式，寫在 `_state_maintenance.recurring[]`：星期幾加上 UTC 的 `HH:MM-HH:MM`。跨午夜的時段算在開始的那一天。
    <!-- portal: ops | related: Maintenance Mode -->

**Routing（通知路由）**
:   決定哪條告警送給誰。每個租戶在 `_routing` 設定自己的收件者與合併方式。見 [通知路由與收件者](integration/notification-routing.md)。
    <!-- portal: routing | related: Receiver, Enforced Routing, Routing Profile | tool: routing-trace -->

**Routing Profile（路由設定檔）**
:   多個租戶共用的一份路由設定，租戶用名稱引用，不必各寫一次。
    <!-- portal: routing | related: Routing, Domain Policies -->

**Rule Pack（規則包）**
:   針對某種技術（例如 MariaDB、Redis）預先寫好的一組監控與告警規則。挑你需要的啟用，不必會寫 PromQL。完整清單見 [Rule Packs](rule-packs/README.md)。
    <!-- portal: core | related: Recording Rule, Alert Rule, Projected Volume | tool: rule-pack-selector -->

**Runbook（處置手冊）**
:   收到告警後該怎麼查、怎麼處理的步驟。每條告警的意義與建議操作見 [告警參考](rule-packs/ALERT-REFERENCE.md)；自己的手冊用 `_metadata.runbook_url` 帶進通知。
    <!-- portal: ops | related: Dynamic Runbook Injection | tool: rule-pack-detail -->

## S

**Scaffold（產生新租戶設定）**
:   [`da-tools scaffold`](cli-reference.md#scaffold)：問幾個問題，產生一個新租戶的設定檔。
    <!-- portal: onboarding | related: da-tools, Tenant -->

**Sentinel Alert（哨兵告警）**
:   平台內部用的開關告警：租戶開著靜默模式時持續觸發，讓 Alertmanager 的抑制規則據此擋下該租戶的通知。它不代表服務出問題，也不會通知任何人。
    <!-- portal: ops | related: Silent Mode, Inhibit Rule -->

**Severity Dedup（嚴重度去重）**
:   同一個問題的 critical 觸發時，不再發 warning 的通知，紀錄仍完整保留。預設開啟；把 `_severity_dedup` 設成 `"disable"` 可關閉。
    <!-- portal: ops | related: Inhibit Rule, Alert Rule | tool: self-service-portal -->

**Shadow Monitoring（影子比對）**
:   遷移期間新舊規則同時跑，比對兩邊觸發的告警是否一致，一致了才切換。見 [影子比對與切換](shadow-monitoring-sop.md)。
    <!-- portal: onboarding | related: Migration Toolkit -->

**Silent Mode（靜默模式）**
:   已知問題處理期間用（`_silent_mode`）：告警照常觸發並留下紀錄，只是不發通知。可用 `expires` 設定自動結束。
    <!-- portal: ops | related: Maintenance Mode, Sentinel Alert, Three-State Operational Model -->

## T

**Tenant（租戶）**
:   平台上彼此獨立的一個監控對象，通常是一個團隊或一個 namespace，有自己的閾值、通知對象與維護時段。見 [租戶指南](getting-started/for-tenants.md)。
    <!-- portal: core | related: Threshold, Routing, Multi-Tenant | tool: tenant-manager -->

**Tenant API**
:   寫入租戶設定的服務（`tenant-api`）。經它做的修改會寫回 Git，或開成 PR 等人審核。見 [tenant-api 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md)。
    <!-- portal: platform | related: Tenant Manager -->

**Tenant Manager（租戶管理器）**
:   在瀏覽器裡查看與修改租戶設定的畫面，存檔時由 Tenant API 寫回 Git。
    <!-- portal: platform | related: Tenant API | tool: tenant-manager -->

**Three-State Config Logic（三態配置語意）**
:   一個閾值的三種寫法：**填數值**用你的值；**不寫**用平台預設；**寫 `"disable"`** 不要這條告警。平台沒有預設值的項目，不寫就等於沒有告警。和「三態運營模式」是兩回事。見 [設定怎麼運作](design/config-driven.md#值的三種寫法)。
    <!-- portal: config | related: Threshold | tool: schema-explorer -->

**Three-State Operational Model（三態運營模式）**
:   一個租戶的三種運作狀態：正常、靜默（照常觸發、不通知）、維護（大多不觸發）。見 [靜默還是維護](design/tenant-reserved-keys.md#靜默還是維護)。
    <!-- portal: ops | related: Silent Mode, Maintenance Mode -->

**Threshold（閾值）**
:   觸發告警的數值界線，例如連線數 80。每個租戶在 YAML 裡用「鍵: 值」設定自己的。
    <!-- portal: core | related: Tenant, Three-State Config Logic | tool: threshold-calculator -->

**threshold-exporter**
:   平台的核心元件：讀租戶的 YAML，轉成 Prometheus 能查的閾值指標（`user_threshold`）。
    <!-- portal: platform | related: Threshold, Hot-Reload -->

**TSDB（Time Series Database）**
:   Prometheus 存放指標與告警紀錄的時間序列資料庫。
    <!-- portal: platform | related: Recording Rule -->

## W

**Webhook Domain Allowlist（Webhook 網域白名單）**
:   限制租戶的 webhook 只能送到核准的網域。以 `da-tools generate-routes --config-dir conf.d --policy <檔案>` 指定，清單空白表示不限制。
    <!-- portal: routing | related: Receiver, Domain Policies -->

---

## 內部代號 — 禁止用於對外文件

> ⚠️ **這一段是 Layer 2 codename gate 的 SSOT（[#469](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/469)）。** 下表列出的是**規劃／追蹤用內部代號**——對 AI agent 與 maintainer 有意義，但對沒有規劃上下文的外部讀者只會造成困惑。`check_codename_gate.py` 會掃描對外文件，命中下列模式即 **fail loud**；對外文件請改用「對外應改用」欄的說法。
>
> **模板語法**（給 lint 用，讀者可忽略）：`{N}`=一段數字、`{X}`=單一字母、`{x}`=單一小寫字母、`{AE}`=單一大寫字母 A–E。其餘字元視為字面值。新代號家族在這裡登錄一列即生效，毋須改 lint 程式碼。

| 代號模式 | 說明 | 對外應改用 |
|---|---|---|
| `TD-{N}` | 舊技術債 ticket（已併入 TRK 命名空間） | 功能名稱或 issue 連結 |
| `HA-{N}` | 舊 HA 規劃 id（已併入 TRK） | 功能名稱 |
| `S#{N}` | Sprint／closure 議題編號 | 版本標籤或功能名稱 |
| `DEC-{X}` | 跨切面 maintainer 決策標籤 | 決策結果本身的描述 |
| `{AE}-{N}` | 單字母字首規劃 id（B-1 / C-12 等，A–E） | 功能名稱 |
| `PR-{N}` | 內部 PR 序號代號（PR-2d 等） | GitHub PR 連結 |
| `Phase .{x}` | 內部 sprint 階段代號（Phase .a/.b/.c） | 「第一階段」等敘述，或具體里程碑 |
| `Track {X}` | 內部工作分軌（Track A/B/C，A–E） | 工作項目名稱 |
| `Wave {N}` | 內部分批代號（Wave 3 等） | 批次說明或時程 |
| `v{N}.{N}.{N}-final` | release 暫存後綴代表式（`-rc` / `-alpha` / `-beta` / `-preview` 等含數字尾綴由 Layer 1 `check_codename_leak.py` 精準 hard-gate；本 gate 收 `-final` 代表式、其餘走 shape 發現） | 純 semver（如 `v2.8.0`） |

<!-- 註：TRK-{N}（ADR-501 統一 tracking namespace，ADR 中公開引用）/ ADR-{N} / CVE-* / SHA-* /
     UTF-* / 兩字大寫產品詞（Rule Pack / Tenant API 等）屬「對外核可」，由上方字母表 **Term** 條目與
     lint 內建 allowlist 涵蓋，不列為內部代號（與 Layer 1 check_codename_leak.py 的 PATTERNS 對齊）。 -->

---

## 相關資源

| 資源 | 用途 |
|------|------|
| [架構與設計](./architecture-and-design.md) | 核心架構與設計詳解 |
| [CLI 參考](./cli-reference.md) | da-tools 完整指令參考 |
| [API 參考](./api/README.md) | threshold-exporter 的 API 端點 |
| [告警參考](rule-packs/ALERT-REFERENCE.md) | 每條告警的意義與建議操作 |
