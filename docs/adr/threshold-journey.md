---
title: "一個閾值的旅程"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: zh
---
# 一個閾值的旅程

> **Language / 語言：** **中文 (Current)** | [English](./threshold-journey.en.md)

這一頁跟著一個數字走完整個平台：租戶 `shop` 寫下「MariaDB 連線用超過 70% 就提醒我」，到值班的人收到通知。每一步只說發生什麼事，為什麼這樣設計，連到對應的 ADR。讀完再回到[閱讀主線](README.md#閱讀主線)，會知道每一篇講的是路上的哪一段。

```mermaid
flowchart LR
    A["1. 寫下設定<br/>conf.d 裡的 YAML"] --> B["2. 疊上預設值"]
    B --> C["3. 送進叢集"]
    C --> D["4. 變成指標<br/>threshold-exporter"]
    D --> E["5. 與實際用量比較<br/>Prometheus"]
    E --> F["6. 送出通知<br/>Alertmanager"]
    C -- "_routing 變成路由" --> F
```

## 1. 寫下設定

`shop` 是一個**租戶**：一組共用同一份告警設定的服務。預設一個 Kubernetes namespace 就是一個租戶，抓指標時把 namespace 的名字寫進 `tenant` 標籤，後面每一步都靠這個標籤認人（[ADR-402](402-tenant-mapping-topologies.md)；名字能用哪些字元見 [ADR-202](202-single-source-for-the-legal-tenant-id-character-set.md)）。

租戶的設定是一個 YAML 檔，放在 `conf.d/` 目錄樹裡。`shop` 屬於 finance，檔案是 `conf.d/finance/shop.yaml`（[ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)）：

```yaml {.quote src="tests/fixtures/threshold-journey/conf.d/finance/shop.yaml"}
tenants:
  shop:
    mysql_connection_usage_percent: "70"
    mysql_connection_usage_percent_critical: "90"
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/shop"
```

三件事：連線數超過上限的 70% 發 warning（提醒），超過 90% 發 critical（嚴重），通知送到這個 webhook。

檔案可以自己改，也可以在 Portal（平台的網頁介面）上改。從 Portal 改時，它的後端 tenant-api 檢查權限後替你開一個 PR，合併後還要經過第 3 步的部署才生效；本機試用可以設成直接 commit（[ADR-301](301-tenant-api-writes-tenant-config-back-to-git.md)、[ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）。

## 2. 疊上預設值

`shop` 只寫了自己在意的值，其餘由上層補齊。同一個閾值可能在好幾層都有，越靠近租戶的越優先（[ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md)）：

| 哪一層 | 連線用量的 warning 閾值 |
|---|---|
| 平台內建 | 80 |
| `conf.d/finance/_defaults.yaml` | 75 |
| `conf.d/finance/shop.yaml` | **70** ← 採用這個 |

finance 的其他租戶如果什麼都沒寫，用的是 75。`conf.d/` 根目錄也可以放一份 `_defaults.yaml` 給所有租戶，這個例子沒有。讀檔與疊值都由同一個 Go 解析器做，其他程式只問它結果，所以不會出現兩種解讀（[ADR-203](203-conf-d-is-parsed-once.md)）。

## 3. 送進叢集

合併進 Git 的檔案還沒有作用，要先部署。同一棵 `conf.d/` 分兩路走：

- **閾值**給 threshold-exporter，也就是把閾值變成指標的那個服務。一個命令把整棵樹切成幾個內容不可變的 ConfigMap；部署流程先套用它們，再升級 chart。threshold-exporter 接著滾動重啟：新的 pod 讀得了設定、開始服務之後，舊的才退場（[ADR-207](207-configuration-split-into-immutable-configmaps.md)）。
- **`_routing`** 給 Alertmanager。路由產生器（`da-tools generate-routes`）把所有租戶的 `_routing` 轉成一份 Alertmanager 設定，另外部署（[ADR-403](403-operator-native-integration-path.md)）。

告警規則不在這裡：它們隨平台安裝，不隨租戶設定變動。

## 4. 變成指標

threshold-exporter 讀完設定，把每個閾值當成一條 Prometheus 指標送出。`shop` 的兩個數字變成：

```text {.quote src="tests/fixtures/threshold-journey/metrics.txt"}
user_threshold{component="mysql",metric="connection_usage_percent",severity="critical",tenant="shop"} 90
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="shop"} 70
```

這是整個設計的關鍵：**閾值是資料，不是寫死在規則裡的數字。** 所以新增租戶或改閾值不必動告警規則，所有租戶共用同一組。

## 5. 與實際用量比較

另一邊，MariaDB 的 exporter 持續回報目前的連線數與上限。Prometheus 先用平台出貨的規則，把兩邊各整理成「每個租戶一個數字」：

- `tenant:mysql_connection_usage:percent`：連線數 ÷ 上限，有好幾台資料庫時取最忙的那台。
- `tenant:alert_threshold:mysql_connection_usage_percent`：第 4 步的 warning 閾值，也就是 70。

然後比較，以 `tenant` 標籤配對：

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- alert: MariaDBHighConnections
  expr: |
    (
      tenant:mysql_connection_usage:percent
      > on(tenant) group_left
      tenant:alert_threshold:mysql_connection_usage_percent
    )
    unless on(tenant)
    (user_state_filter{filter="maintenance"} == 1)
  for: 2m
```

讀法：這個租戶的連線用量高於它自己的閾值，而且不在維護中，持續 2 分鐘就觸發。`user_state_filter` 是租戶在設定裡開啟維護時，threshold-exporter 送出的旗標（[ADR-107](107-alerts-during-planned-maintenance-and-operations.md)）。critical 有一條同樣形狀的規則，比的是 90。

假設 `shop` 的用量一路上升：

| 連線用量 | 觸發的告警 |
|---|---|
| 60% | 沒有 |
| 78% | warning。平台內建的 80 還不會觸發，是 `shop` 自己寫的 70 起了作用 |
| 93% | warning 與 critical |

## 6. 送出通知

告警觸發之後交給 Alertmanager。送到哪裡，來自第 1 步的 `_routing`。路由產生器把它變成一條路由（`tenant` 是 `shop` 就交給 `tenant-shop`），加上 `tenant-shop` 這個接收端：

```yaml {.quote src="tests/fixtures/threshold-journey/alertmanager.golden.yml"}
- matchers:
  - tenant="shop"
  receiver: tenant-shop
```

```yaml {.quote src="tests/fixtures/threshold-journey/alertmanager.golden.yml"}
- name: tenant-shop
  webhook_configs:
  - url: https://hooks.example.com/shop
```

用量到 78% 時，值班的人收到 warning。到 93% 時兩則告警同時存在，但從這時起只通知 critical：同一個租戶、同一個指標（兩條規則帶著相同的 `metric_group` 標籤）已經有嚴重的那一則，提醒的那一則就不再送（[ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)）。被擋下的只是通知，兩則告警都留在 Prometheus 的紀錄裡，事後查得到。

## 路上的岔路

主幹就是這六步。其他 ADR 多半是某一步遇到特殊情況時的做法：

| 如果…… | 在哪一步 | 讀這篇 |
|---|---|---|
| 新舊版本的容器要用不同的 CPU、記憶體閾值 | 1、5 | [ADR-102](102-version-aware-thresholds-via-a-version-label.md) |
| 幾個租戶共用一個 Oracle 或 DB2，各自要收到自己 tablespace 的告警 | 1、5 | [ADR-110](110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) |
| 平台沒有出貨我要的告警 | 1、5 | [ADR-105](105-custom-alert-engine.md) |
| 一群租戶要共用路由，或有合規限制 | 1、6 | [ADR-104](104-cross-domain-routing-profiles-and-domain-policies.md) |
| 要做計畫性維護，不想被吵 | 1、5、6 | [ADR-107](107-alerts-during-planned-maintenance-and-operations.md) |
| Prometheus 或 Alertmanager 自己掛了 | 5、6 | [ADR-106](106-alerting-plane-self-liveness.md) |
| 有好幾個叢集 | 3、5、6 | [ADR-401](401-multi-cluster-deployment.md) |
| 用 Prometheus Operator 管理規則與 Alertmanager 設定 | 3、6 | [ADR-403](403-operator-native-integration-path.md) |

接著從閱讀主線的第一段開始：[ADR-402 租戶映射拓撲](402-tenant-mapping-topologies.md)。
