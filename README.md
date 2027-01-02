---
title: "Dynamic Alerting Integrations"
tags: [overview, introduction]
audience: [all]
lang: zh
---
# Dynamic Alerting Integrations

> **Language / 語言：** [English](README.en.md) | **中文（當前）**

**建在 Prometheus 上的多租戶告警平台：一套告警規則服務所有租戶，每個租戶只用一個 YAML 檔寫自己的閾值。**

![CI](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/workflows/ci.yml/badge.svg) ![Version](https://img.shields.io/github/v/release/vencil/Dynamic-Alerting-Integrations?filter=v*&label=version) ![Coverage](https://img.shields.io/badge/coverage-%E2%89%A592%25-green) ![Rule Packs](https://img.shields.io/badge/rule%20packs-17-orange) ![Alerts](https://img.shields.io/badge/alerts-292-red) ![Bilingual](https://img.shields.io/badge/bilingual-109%20pairs-blue)

- **新增租戶**：加一個 YAML 檔，不必複製規則。
- **改規則**：改一次，所有租戶一起生效。
- **租戶自助**：調閾值、加告警都不用寫 PromQL。
- **每次變更都進 Git**：可以審查、追溯與還原。

## 從這裡開始

先找你的角色，再看你在哪個階段。

| 你是 | 評估 | 導入 | 日常使用 |
|---|---|---|---|
| **決策者** | [一頁評估指南](docs/getting-started/for-decision-makers.md) | [選遷移路線](docs/migration-guide.md) | [治理與安全](docs/governance-security.md) |
| **平台工程師** | [部署方式怎麼選](docs/getting-started/decision-matrix.md)、[容量與效能實測](docs/benchmarks.md) | [上手指南](docs/getting-started/for-platform-engineers.md)、[接上現有監控](docs/integration/README.md) | [故障排查](docs/troubleshooting.md)、[租戶上線到下架](docs/integration/tenant-lifecycle.md) |
| **領域專家**（DBA、SRE） | [已涵蓋的技術](rule-packs/README.md)、[全部告警](rule-packs/ALERT-REFERENCE.md) | [上手指南](docs/getting-started/for-domain-experts.md) | [客製規則的治理](docs/custom-rule-governance.md) |
| **租戶** | [一個閾值如何變成通知](docs/adr/threshold-journey.md) | [上手指南](docs/getting-started/for-tenants.md) | [調閾值、設通知、開維護模式](docs/getting-started/for-tenants.md#常見操作) |

不確定自己是哪個角色？用[入門精靈](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx)。

## 在本機試用

需要 Git 和 Docker，不需要 Kubernetes。Windows 請先裝 WSL2。

```bash
git clone https://github.com/vencil/Dynamic-Alerting-Integrations.git
cd Dynamic-Alerting-Integrations/try-local
cp .env.example .env
docker compose up -d
```

第一次會從原始碼建置映像，要等比較久。建好後約 1 分鐘：

- [Tenant Manager](http://localhost:8080/assets/jsx-loader.html?component=tenant-manager&lang=zh)：管理介面，改一個閾值並儲存，就會產生一筆 Git commit。
- <http://localhost:9090/alerts>：一個正在觸發的告警。

看點、清除方式與排錯見 [try-local](try-local/README.md)。[![try-local nightly smoke](https://img.shields.io/github/actions/workflow/status/vencil/Dynamic-Alerting-Integrations/try-local-smoke.yaml?branch=main&label=try-local%20nightly&cacheSeconds=3600)](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/workflows/try-local-smoke.yaml)

## 它怎麼運作

```mermaid
graph LR
    Y["租戶的 YAML<br/>閾值與通知對象"] -->|閾值| E[threshold-exporter]
    Y -->|通知對象| G["da-tools<br/>generate-routes"]
    E -->|閾值變成指標| P[Prometheus]
    R["規則包<br/>所有租戶共用"] --> P
    P -->|超過閾值| A[Alertmanager]
    G -->|路由設定| A
    A -->|依租戶分流| N["各租戶的通知管道"]
```

傳統做法是每個租戶各寫一條規則：

```yaml
- alert: MySQLHighConnections_db-a
  expr: mysql_global_status_threads_connected{namespace="db-a"} > 100
# db-b、db-c……各複製一份
```

這裡閾值本身也是指標，所以規則只要一條，每個租戶各自跟自己的閾值比：

```yaml
# 規則（節錄），所有租戶共用
- alert: MariaDBHighConnections
  expr: tenant:mysql_connection_usage:percent > on(tenant) group_left tenant:alert_threshold:mysql_connection_usage_percent
```

```yaml
# 租戶 db-a 只需要寫這個
tenants:
  db-a:
    mysql_connection_usage_percent: "85"
```

想知道每一步發生什麼事，看[一個閾值的旅程](docs/adr/threshold-journey.md)；完整設計見[架構與設計](docs/architecture-and-design.md)。

## 適合你嗎

**適合**：已經在用 Prometheus 或相容系統、要替很多租戶或團隊管理告警、希望設定走 Git。

**不太適合**：只有一個租戶、規則很少，或監控不在 Prometheus 生態。

針對租戶的既有規則不必重寫：可以先原樣搬進來、與舊規則並行比對，再決定要不要改用平台的規則。不分租戶的規則（例如看節點或 `up`）留在原處。見[遷移指南](docs/migration-guide.md)。

## 平台能力

| 你想要 | 平台提供 | 細節 |
|---|---|---|
| 不從零寫規則 | 資料庫、快取、訊息佇列、Kubernetes 等現成規則包，沒用到的可以卸載 | [規則包](rule-packs/README.md) |
| 讓租戶自己加告警 | 選一個範本、填參數就產生告警，不寫 PromQL | [自訂告警](docs/getting-started/for-tenants.md#加自訂告警不寫-promql) |
| 只設定不同的地方 | 平台、領域、區域的預設值逐層繼承，租戶只寫例外 | [繼承規則](docs/design/conf-d-inheritance.md) |
| 告警送到對的人 | 平台設預設通知對象，租戶可以改自己的；平台也能強制加送一份 | [Alertmanager 整合](docs/integration/byo-alertmanager-integration.md) |
| 少一點噪音 | 靜默、維護模式可設到期時間；嚴重告警響起時，同一指標的警告不重複通知 | [租戶操作](docs/getting-started/for-tenants.md#常見操作) |
| 不改 YAML 也能操作 | 管理介面與 API，依權限只看得到自己的租戶，寫入仍是 Git commit 或 PR | [tenant-api](components/tenant-api/README.md) |
| 上線前擋下錯誤 | CLI 與 CI 檢查設定、列出這次變更影響哪些租戶 | [da-tools](components/da-tools/README.md) |
| 在封閉網路使用 CLI | da-tools 的離線映像檔，附簽章與軟體物料清單（SBOM） | [da-tools 離線安裝](docs/migration-toolkit-installation.md) |

## 部署到叢集

| 你的環境 | 看這份 |
|---|---|
| 自己管理的 Prometheus | [接上自管 Prometheus](docs/integration/byo-prometheus-integration.md) |
| Prometheus Operator | [Operator 整合](docs/integration/prometheus-operator-integration.md) |
| Argo CD 或 Flux | [GitOps 部署](docs/integration/gitops-deployment.md) |
| VictoriaMetrics | [VictoriaMetrics 整合](docs/integration/victoriametrics-integration.md) |
| 還沒決定 | [部署方式怎麼選](docs/getting-started/decision-matrix.md) |

可以先只用 Git 管理設定，需要給租戶操作介面時，再加裝管理介面與 API。兩種用的是同一份 YAML。

## 成熟度

- **可用於生產**：規則引擎、租戶自訂告警、經 Git 的設定寫入；eBPF 請求指標，應用不必埋點就能對錯誤率與延遲告警，元件 OBI 由你自己部署（[說明](docs/integration/ebpf-request-metrics.md)）。
- **可部署，還沒正式發布**：租戶聯邦，讓租戶把自己的指標拉回自己的監控系統（[說明](docs/integration/tenant-federation.md)）。

版本變更見 [CHANGELOG](CHANGELOG.md)，設計取捨見 [ADR 索引](docs/adr/README.md)，之後的方向見[路線圖](docs/design/roadmap-future.md)。

## 參與開發

用 VS Code 選「Reopen in Container」開啟，就有完整的開發環境。

- 改程式：每個元件的說明在 [`components/`](components/) 各目錄的 README，Helm chart 在 [`helm/`](helm/)。
- 跑測試：[`tests/README.md`](tests/README.md)。
- 送出變更：[開發規範](docs/internal/dev-rules.md)、[變更紀錄怎麼寫](changelog.d/README.md)。
- 找文件或工具：[文件對照表](docs/internal/doc-map.md)、[工具對照表](docs/internal/tool-map.md)。
