---
title: "Rule Pack 怎麼組成"
tags: [architecture, rule-packs, design]
audience: [platform-engineer, devops]
lang: zh
parent: architecture-and-design.md
---
# Rule Pack 怎麼組成

> **Language / 語言：** **中文 (Current)** | [English](./rule-packs.en.md)

一個 Rule Pack 是一種服務的整套告警規則。這頁說明它的結構，給要讀懂、修改或新增 pack 的人。

| 你想要 | 看這裡 |
|---|---|
| 部署、停用，或自己寫一個 pack | [Rule Packs](../rule-packs/README.md) |
| 知道哪些故障會告警 | [告警涵蓋範圍](alert-coverage.md) |
| 設定閾值 | [租戶入門](../getting-started/for-tenants.md) |

## 三段規則

以下節錄自 MariaDB 的 pack。

### 1. 整理指標

把 exporter 的原始指標算成每個租戶一個值，命名是 `tenant:<指標>:<函式>`。下面是作者寫的樣子；規則包裡的指標名稱已由工具換成會認租戶的讀法。

```yaml
- record: tenant:mysql_connection_usage:percent
  expr: |
    max by(tenant, da_cluster) (
      100 * mysql_global_status_threads_connected
      / (mysql_global_variables_max_connections > 0)
    )
```

怎麼合併看你要知道什麼：想知道最差的那一台取 `max`（例如使用率），想知道整體的量取 `sum`（例如每秒查詢數）。`da_cluster` 是叢集：同一個租戶跑在多個叢集時，逐叢集計算，見[多叢集部署](../adr/401-multi-cluster-deployment.md)。

### 2. 取出閾值

閾值來自 threshold-exporter 送出的 `user_threshold`。

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
- record: tenant:alert_threshold:mysql_connection_usage_percent
  expr: max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"})
```

這裡一定用 `max`，不能用 `sum`：exporter 有兩個副本，加總會讓閾值變成兩倍，見[寫規則時閾值用 max](high-availability.md#寫規則時閾值用-max)。

### 3. 比較，決定要不要告警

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
  labels:
    severity: warning
    maintenance: mute
    alert_source: tenant
    metric_group: "mysql_connection_usage_percent"
    tenant: "{{ $labels.tenant }}"
```

- **租戶把閾值設成 `disable`**：閾值不存在，這條告警就不會響。
- **`maintenance`**：必填，`mute` 或 `page`，決定租戶在維護模式時要不要告警。`expr` 最後兩行由 `generate_rulepack_derived.py` 依它寫入。
- **讀 exporter 的指標**：只寫指標名稱，例如 `max by(tenant) (redis_up)`。同一支工具會換成會認租戶的讀法，見 [ADR-402](../adr/402-tenant-mapping-topologies.md#資料庫指標的租戶歸屬)。
- **`tenant`、`metric_group`**：Alertmanager 靠它們去重。少了的話，嚴重告警響的時候壓不掉同一件事的警告。
- **`alert_source`**：`tenant` 是租戶的告警，`platform` 是平台自己的，路由時用來分開。
- **`runbook_url`、owner、tier**：不是 label，寫在 annotation 裡查詢，見[通知裡要顯示租戶資料](high-availability.md#通知裡要顯示租戶資料)。

## 為什麼每個 pack 各自一個 ConfigMap

各團隊可以只改自己的 pack，不會互相衝突，也能單獨停用一個。Prometheus 用 projected volume 把它們掛在同一個目錄。

## 有哪些 pack

數量由來源規則檔算出。租戶自訂的告警（`custom-alerts`）由你的 conf.d 編出，不計入。

<!-- RULE_PACK_INVENTORY_START -->
| Rule Pack | ConfigMap 名稱 | Recording Rules | Alert Rules |
|-----------|-----------------|-----------------|-------------|
| MariaDB / MySQL | `prometheus-rules-mariadb` | 19 | 25 |
| PostgreSQL | `prometheus-rules-postgresql` | 16 | 18 |
| Redis | `prometheus-rules-redis` | 18 | 21 |
| MongoDB | `prometheus-rules-mongodb` | 11 | 15 |
| Elasticsearch | `prometheus-rules-elasticsearch` | 18 | 18 |
| Oracle Database | `prometheus-rules-oracle` | 15 | 13 |
| IBM DB2 | `prometheus-rules-db2` | 18 | 13 |
| ClickHouse | `prometheus-rules-clickhouse` | 20 | 15 |
| Apache Kafka | `prometheus-rules-kafka` | 12 | 8 |
| RabbitMQ | `prometheus-rules-rabbitmq` | 16 | 14 |
| JVM | `prometheus-rules-jvm` | 12 | 10 |
| Nginx | `prometheus-rules-nginx` | 9 | 9 |
| Blackbox | `prometheus-rules-blackbox` | 8 | 6 |
| Kubernetes | `prometheus-rules-kubernetes` | 58 | 31 |
| Exporter Liveness | `prometheus-rules-liveness` | 4 | 7 |
| Operational | `prometheus-rules-operational` | 0 | 3 |
| Platform Self-Monitoring | `prometheus-rules-platform` | 2 | 76 |
| **總計** | | **256** | **302** (= **558** rules) |
<!-- RULE_PACK_INVENTORY_END -->

## 中英文通知

每個 annotation 可以多一份加 `_zh` 的中文版：

| Annotation | 給誰看 |
|---|---|
| `summary`、`summary_zh` | 租戶，一行摘要 |
| `description`、`description_zh` | 租戶，詳細說明 |
| `platform_summary`、`platform_summary_zh` | 平台值班，用在平台強制路由送出的通知 |

Alertmanager 的模板用 `or` 先取中文，沒有就用英文：

```go
{{ range .Alerts -}}
{{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }}: {{ or .Annotations.summary_zh .Annotations.summary }}
{{ or .Annotations.description_zh .Annotations.description }}
{{ or .Annotations.platform_summary_zh .Annotations.platform_summary }}
{{ end }}
```

請用 `range .Alerts` 逐條讀，不要用 `.CommonAnnotations`：一則通知裡有好幾條告警時，內容不同的 annotation 會變成空白。

各種 receiver 的寫法見 [`configmap-alertmanager.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-alertmanager.yaml)。`rule-packs/` 裡的告警寫了英文就要有中文，缺了會被 `bilingual-annotations-check` 擋下。

## JVM pack：GC 時間怎麼算

`jvm_gc_time_percent` 比的是租戶裡**最忙的那個 JVM** 花在 GC 暫停的時間百分比（5 分鐘平均），不是加總。

| Exporter | 讀的指標 |
|---|---|
| Micrometer（Spring Boot Actuator） | `jvm_gc_pause_seconds_sum`，加上 `jvm_gc_concurrent_phase_time_seconds_sum{gc="G1 Concurrent GC"}` |
| client_java、jmx_exporter（1.0 起） | `jvm_gc_collection_seconds_sum`，不含 `gc` 以 `Cycles` 結尾的（那段時間應用仍在執行） |

同一個 JVM 兩種都有時，只取 Micrometer。讀數不對時檢查：

- **偏高**：Micrometer 太舊，把並行階段算成暫停。Shenandoah 要 1.7.0 以上，ZGC 要 1.8.0 以上，分代 ZGC 要 1.12.4 以上（1.12.x）或 1.13.0 以上（1.11.x 不支援）。這些版本是讀 Micrometer 原始碼得到的，沒有逐版實測。
- **G1 偏低**：Micrometer 比 1.11 舊，少了 `gc` label，算不到 Remark 與 Cleanup 的暫停。
- **其他情況偏低**：exporter 在這些指標上多加了 label，同一個 JVM 被拆成好幾份。
