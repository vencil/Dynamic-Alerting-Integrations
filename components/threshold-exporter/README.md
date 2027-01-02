# Threshold Exporter (v0.0.0-dev)

> 讀 `conf.d/` 裡的 YAML 閾值，變成 Prometheus 指標。告警規則拿租戶的指標跟這些閾值比，所以改閾值不用改規則。

| 你想要 | 看這裡 |
|---|---|
| 5 分鐘內看到它跑起來 | [QUICKSTART](QUICKSTART.md) |
| 裝到叢集 | [部署](#部署) |
| 知道某個設定怎麼寫 | [寫設定](#寫設定) |
| 監看它是否正常 | [監看 exporter](#監看-exporter) |
| 查某個端點、旗標、指標 | [參考](REFERENCE.md)（由程式產生） |
| 合併前檢查設定 | [配套 CLI](#配套-cli) |

這份給操作 exporter、維護平台預設值的人。你是租戶、只想調自己的閾值 → [租戶上手指南](../../docs/getting-started/for-tenants.md)。

## 它做什麼

| | |
|---|---|
| **輸入** | `conf.d/` 底下的 `.yaml`／`.yml`，可以分子目錄；叢集裡由 ConfigMap 掛進來，映像本身不含設定 |
| **輸出** | `user_threshold{tenant, component, metric, severity, …}`，以及 exporter 自身狀態的指標 |
| **不做** | 不執行 PromQL、不管通知路由（那是 Alertmanager）、不存任何狀態 |

設計背景見[架構與設計](../../docs/architecture-and-design.md)。

## 部署

用 [`helm/threshold-exporter`](../../helm/threshold-exporter/README.md) 這個 chart。它建立 Deployment 與 Service，但**不建立設定的 ConfigMap**：要先用 `confd-split` 把 `conf.d/` 切成一組內容不可變的 ConfigMap（切片）並套用，再把切片清單交給 chart。

```bash
# 1. 切片。--out-dir 不能放在 conf.d 裡面
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config --namespace monitoring --custom-alert-rules configmap

# 2. 套用切片。custom-alert-rules.yaml 是租戶自訂告警的規則，你的 Prometheus 要掛載它
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
kubectl apply --server-side -n monitoring -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml

# 3. 安裝或升級。values-override.yaml 放你要改的 chart 參數
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 0.0.0-dev \
  -n monitoring -f values-override.yaml -f .build/threshold-config/values.yaml
```

`--version` 請填 [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 上的版號；原始碼裡 `-dev` 結尾的是佔位值，裝不起來。

從舊版 chart 搬過來，或要接 GitOps，見 [GitOps 部署指南](../../docs/integration/gitops-deployment.md)。

### 確認它在跑

```bash
kubectl port-forward svc/threshold-exporter 8080:8080 -n monitoring &
curl -s http://localhost:8080/metrics | grep user_threshold
curl -s http://localhost:8080/api/v1/config      # exporter 目前解析出來的設定
```

記憶體與 CPU 要給多少，見 [chart README](../../helm/threshold-exporter/README.md#要給多少記憶體與-cpu)。

### 改了設定何時生效

- **用 chart 部署**：切片的名稱跟著內容變，所以改設定後重跑上面三步，Deployment 會滾動重啟、新的 pod 載入新設定。舊切片在沒有 ReplicaSet 用到之後自動刪除。
- **掛載的內容就地變更**（例如你自己管理的 ConfigMap，或在本機跑）：exporter 每 30 秒（`-reload-interval`）檢查一次，內容有變就重新載入，不必重啟。
- **某個檔的 YAML 壞了**：只略過那個檔，其他照常載入；那個檔裡的租戶會沒有閾值，所以合併前要跑 [`da-guard`](#配套-cli)。
- **整份設定載不起來**（例如同一個租戶寫在兩個檔）：繼續用上一份正常的設定。兩種情況都有告警，見[監看 exporter](#監看-exporter)。

## 寫設定

### 檔案放哪裡

```
conf.d/
├── _defaults.yaml             平台預設
└── mysql/
    ├── _defaults.yaml         領域預設
    └── us-east/
        ├── _defaults.yaml     區域預設
        └── db-a.yaml          租戶自己的設定
```

| 檔案 | 誰維護 | 放什麼 |
|---|---|---|
| `_` 開頭的檔 | 平台或領域團隊 | 預設值、profile、平台層設定 |
| 其他檔 | 租戶（通常由管理介面代寫） | 只有 `tenants:`；其他區塊會被忽略並記一筆 WARN |

- 越靠近租戶的層優先，租戶只寫不同的地方。目錄可以少幾層，也可以全部放在根目錄。
- 同一個租戶不能出現在兩個租戶檔，否則整次載入會被拒絕。
- 逐層合併的完整規則（清單、`null`、哪些鍵不往下傳）見[繼承與合併規格](../../docs/design/conf-d-inheritance.md)。

### 閾值的寫法

| 租戶寫 | 結果 |
|---|---|
| `"70"` | 閾值 70，嚴重度 warning |
| `"40:critical"` | 閾值 40，嚴重度 critical |
| 不寫 | 用繼承來的預設值；平台沒有給預設值的鍵就沒有閾值，告警不會響 |
| `"disable"` | 關掉這個閾值 |

也可以依時段或依 label 給不同的值：

```yaml
tenants:
  db-a:
    mysql_connection_usage_percent:          # 依時段（UTC）：第一個符合的時段生效
      default: "70"
      overrides:
        - window: "22:00-06:00"
          value: "90"
    "redis_connected_clients{instance='redis-orders:6379'}": "500:critical"   # 依 label，鍵要加引號
    "oracle_tablespace_used_percent{tablespace=~'SYS.*'}": "95"               # 依 label，用 regex
```

依 label 給值時注意：

- label 要先在根目錄 `_defaults.yaml` 的 `dimensions:` 為該鍵宣告，否則不產生閾值。用 regex 時，宣告的名稱要加 `_re`，上例是 `tablespace_re`。
- ⚠️ 平台附的規則包以整個租戶的最大值來比，所以這種鍵改到的是整個租戶的門檻；要針對單一實例告警，請用[自訂告警](#自訂告警-_custom_alerts)。

### 租戶的其他設定

| 鍵 | 用途 | 值 |
|---|---|---|
| `_silent_mode` | 靜默通知，告警照常記錄 | `"warning"`、`"critical"`、`"all"`，或 `{target, expires, reason}`（到期自動解除） |
| `_state_maintenance` | 維護期間大多數告警不觸發，少數照響；見[靜默還是維護](../../docs/design/tenant-reserved-keys.md#靜默還是維護) | `"enable"`，或 `{target, expires, reason, recurring[]}` |
| `_severity_dedup` | critical 響起時，不再通知同一指標的 warning | `"enable"`（預設）、`"disable"` |
| `_metadata` | 帶進告警說明的 runbook、負責人、等級 | `{runbook_url, owner, tier}` |
| `_custom_alerts` | 租戶自己的告警 | 見下一節 |
| `_routing` | 通知對象；exporter 不讀，由路由產生器處理 | [Alertmanager 整合](../../docs/integration/byo-alertmanager-integration.md) |

每個鍵的完整說明見[租戶設定鍵](../../docs/design/tenant-reserved-keys.md)，閾值的各種寫法見[閾值怎麼寫](../../docs/design/thresholds.md)。可以直接參考的範例：[單一資料庫](config/conf.d/db-a.yaml)、[多種資料庫與路由](config/conf.d/examples/)。

### 自訂告警 `_custom_alerts`

租戶選一個範本（recipe）、填參數，就多一條自己的告警，不寫 PromQL：

```yaml
tenants:
  db-b:
    _custom_alerts:
      - recipe: threshold              # 用哪個範本
        name: high_connections         # 同一租戶內不能重複
        metric: mysql_global_status_threads_connected
        op: ">"
        window: 5m
        threshold: "150:warning"
        for: 1m                        # 持續多久才觸發
```

有哪些範本、各自的參數與限制，見 [recipe 說明](../../rule-packs/recipes/README.md)。寫錯的項目會被丟掉並計入 `da_custom_alert_parse_errors`，不影響同一租戶的其他告警。也可以用管理介面的表單產生這段 YAML。

## 監看 exporter

平台規則包已附告警，多數情況不必自己盯。要查原因時先看這幾個，完整清單與說明在[參考：指標](REFERENCE.md#指標)：

| 問題 | 看這個 | 告警 |
|---|---|---|
| exporter 還活著嗎 | `up` | `ThresholdExporterDown` |
| 改了設定卻沒生效 | `da_config_last_reload_successful`（0 表示最近一次載入失敗） | `ConfigReloadFailing`、`ConfigScanFailing` |
| 某個檔壞了 | `da_config_parse_failure_total{file_basename}`、`da_config_defaults_unusable` | `ConfigParseFailure`、`ConfigDefaultsUnusable` |
| 某個檔讀不到 | `da_config_unreadable_files{reason}` | `ConfigFilesUnreadable` |
| 租戶的閾值被截斷 | `da_tenant_metrics_over_limit`（每租戶預設上限 500，由 `max_metrics_per_tenant` 調整） | `TenantMetricsOverLimit` |
| 某個值沒有照寫的送出 | `da_config_values_not_served{reason}`；`da-guard effective` 指出是哪個檔 | `ConfigValuesNotServed` |
| 還有沒有人寫已退役的閾值鍵 | `da_config_retired_key{key}`（1 表示還有檔案在寫）；exporter 的 log 說該改寫什麼，最多列出 20 處；全部的用 `grep -rn` 找 | `ConfigRetiredThresholdKey` |
| pod 載入的是不是這一版設定 | `da_config_info{config_hash}` 與 `da-guard parse-tree` 的 `config_hash` 相同 | — |

`config_hash` 只在讀到相同位元組時才相同。設定檔用 CRLF 換行時，pod 掛的是已轉成 LF 的切片，兩邊的值會不同；請用 LF 的版本來比。

探針：`/health` 是 liveness，`/ready` 是 readiness（設定載入後才回 200）。

## 配套 CLI

與 exporter 共用同一份解析程式，所以檢查的結果就是上線後的行為。兩支都包在 `da-tools` 裡（`da-tools guard`、`da-tools parser`）。

| CLI | 用途 | 參考 |
|---|---|---|
| `da-guard` | 合併前檢查 `conf.d/`：壞檔、超過上限、多餘的覆寫；也能印出每個租戶實際生效的值與來源 | [guard](../../docs/cli-reference.md#guard) |
| `da-parser` | 解析既有的 PrometheusRule，標出只有 VictoriaMetrics 才支援的寫法 | [parser](../../docs/cli-reference.md#parser) |

```bash
da-guard --config-dir conf.d/                 # 檢查整棵樹；結束碼 0 沒問題、1 要修，其他見 CLI 參考
da-guard effective --config-dir conf.d/       # 每個租戶最後用哪個值、來自哪個檔
da-parser import --input rules.yaml --output rules.json
```

⚠️ `da-guard` 不檢查通知路由。CI 要另外跑 `da-tools generate-routes --config-dir conf.d/ --validate --strict`；兩步都有的 GitHub Actions 範本是 [`guard-defaults-impact.yml`](../../.github/workflows/guard-defaults-impact.yml)。

## 開發

程式在 `app/`，主程式與 CLI（`app/cmd/`）是同一個 Go module。

| 指令 | 用途 |
|---|---|
| `make dc-go-test` | 在 dev container 跑 Go 測試 |
| `make component-build COMP=threshold-exporter` | 建映像並載入 kind |
| `make component-deploy COMP=threshold-exporter ENV=local` | 把 `config/conf.d`（含 `examples/`）部署到 kind；加 `CONFDIR=<目錄>` 換成別棵樹 |
| `make exporter-reference` | 改了端點、旗標或指標後，重新產生 [REFERENCE.md](REFERENCE.md) |

回報熱重載問題時，請附上 `da_config_reload_trigger_total` 與 `da_config_blast_radius_tenants_affected` 連續 5 分鐘的取樣：[Issue tracker](https://github.com/vencil/Dynamic-Alerting-Integrations/issues)。
