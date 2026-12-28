---
title: "設定怎麼運作：conf.d"
tags: [architecture, config-driven, design]
audience: [platform-engineer, devops, tenant]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# 設定怎麼運作：conf.d

> **Language / 語言：** **中文 (Current)** | [English](./config-driven.en.md)

租戶的設定都是 `conf.d/` 目錄裡的 YAML。threshold-exporter 讀這個目錄，把每個租戶的閾值送成 Prometheus 指標；規則包再拿這些指標和實際的值比。所以新增租戶、調整閾值只要改 YAML，不用寫 PromQL。

| 我想知道 | 看這頁 |
|---|---|
| 閾值怎麼寫：兩級、依時段、依 label、有期限 | [閾值怎麼寫](thresholds.md) |
| 靜默、維護、負責人、宣告 exporter | [租戶設定鍵](tenant-reserved-keys.md) |
| 通知送給誰 | [通知路由與收件者](../integration/notification-routing.md) |
| 自己加告警 | [自訂告警規格](custom-alerts.md) |
| 很多層目錄時，最後用哪個值 | [繼承與合併規格](conf-d-inheritance.md) |

## 最小的例子

```text
conf.d/
├── _defaults.yaml    # 平台團隊寫：所有租戶的預設值
├── shop.yaml         # 租戶 shop
└── blog.yaml         # 租戶 blog
```

```yaml
# conf.d/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 75
```

```yaml
# conf.d/shop.yaml
tenants:
  shop:
    mysql_connection_usage_percent: "70"
    container_memory: "disable"
```

```yaml
# conf.d/blog.yaml
tenants:
  blog: {}
```

結果：

| 租戶 | MySQL 連線使用率 | 容器記憶體 |
|---|---|---|
| `shop` | 70，自己寫的 | 關掉，不告警 |
| `blog` | 75，來自 `_defaults.yaml` | 85，平台內建 |

threshold-exporter 送出的指標長這樣：

```text
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="shop"} 70
user_threshold{component="mysql",metric="connection_usage_percent",severity="warning",tenant="blog"} 75
```

## 值的三種寫法

| 寫法 | 結果 |
|---|---|
| 一個數字 | 用這個值 |
| 不寫 | 用上層的值；上層也沒有時用平台內建值 |
| `"disable"` | 關掉 |

⚠️ 有些閾值平台沒有內建值，因為合理的數字要看你的環境。這種閾值不寫就**沒有閾值，告警不會響**。`da-tools validate-config --config-dir conf.d` 的 `platform_defaults` 一列會列出每個鍵目前的狀態。

## 誰的值優先

由高到低：

1. 租戶檔
2. 平台檔（根目錄 `_` 開頭的檔）的 `tenants:`，平台替某個租戶給的值
3. 租戶用 `_profile` 選用的 profile
4. 離租戶最近的 `_defaults.yaml`，一路往上到根目錄
5. 平台內建值

## 哪個檔可以放什麼

| 檔案 | 誰寫 | 可以放 |
|---|---|---|
| `<租戶 ID>.yaml` | 租戶 | `tenants:` |
| 根目錄 `_defaults.yaml` | 平台 | `defaults:`、`dimensions:`、`namespace_tenants:`、`state_filters:`、`optional_overrides:`、`max_metrics_per_tenant:`、`profiles:`、`tenants:`、`_routing_defaults`、`_routing_enforced` |
| 根目錄其他 `_*.yaml`（例如 `_profiles.yaml`） | 平台 | `profiles:`、`tenants:`、`_routing_defaults`、`_routing_enforced` |
| 子目錄的 `_defaults.yaml` | 平台 | `defaults:`、`_routing_defaults` |
| `_routing_profiles.yaml`、`_domain_policy.yaml` | 平台 | 共用的通知設定、通知的限制，見 [ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.md) |

- 放錯地方的區塊不會生效。多數情況 exporter 會印 WARN，但它照常啟動，所以請在 CI 檢查。
- 同一個租戶只能寫在一個租戶檔裡。寫在兩個檔時，整個目錄都不會載入。
- 每個租戶最多送出 500 條閾值，用 `max_metrics_per_tenant` 調整。

完整的欄位見 [`platform-defaults.schema.json`](../schemas/platform-defaults.schema.json) 與 [`tenant-config.schema.json`](../schemas/tenant-config.schema.json)。

## 改了設定怎麼生效

**用 Helm chart 部署**：設定存成一組不可變的 ConfigMap，內容一變，名稱就變，Deployment 會滾動重啟，新的 Pod 用新設定。做法見[用 Git 管理設定並自動部署](../integration/gitops-deployment.md)。

**自己掛載會變動的目錄**：exporter 就地重新載入，不用重啟。

- 每 30 秒掃描一次（`--reload-interval`），發現內容變了，再等 300 毫秒（`--scan-debounce`）才載入。⚠️ `--scan-debounce` 要比 `--reload-interval` 短，否則永遠等不到載入。
- 新設定一次整份換上，不會有一半新一半舊。
- 目錄讀不到、或同一個租戶寫在兩個檔時，什麼都不換，繼續用上一份設定。

⚠️ **單一租戶檔壞掉時不會沿用舊值**：那個檔裡的租戶會從 `/metrics` 消失，它的閾值告警全部停止，其他租戶照常。`ConfigParseFailure` 與 `ConfigFilesUnreadable` 會指出是哪一類問題，處理方式見[故障排查](../troubleshooting.md)。

## 確認實際生效的值

```bash
da-tools guard effective --config-dir conf.d/
```

它列出每個租戶最後的設定、每個值來自哪個檔，以及寫了卻沒有送出的值與原因。合併前的檢查用：

```bash
da-tools validate-config --config-dir conf.d/
```

監看 exporter 本身用的指標，見 [threshold-exporter README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#監看-exporter)。

## 為什麼這樣設計

- 預設值逐層繼承：[ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.md)
- 目錄怎麼分層：[ADR-200](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)
- 用不可變的 ConfigMap 換設定：[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)
