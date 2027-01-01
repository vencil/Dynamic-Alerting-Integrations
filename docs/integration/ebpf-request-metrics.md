---
title: "用 eBPF 看請求錯誤與延遲"
tags: [integration, prometheus, custom-alerts, ebpf]
audience: [platform-engineer, sre]
lang: zh
---
# 用 eBPF 看請求錯誤與延遲

> **Language / 語言：** **中文 (Current)** | [English](./ebpf-request-metrics.en.md)

[OBI](https://opentelemetry.io/docs/zero-code/obi/)（OpenTelemetry eBPF Instrumentation）從 Linux 核心觀察程序的 HTTP 請求與資料庫呼叫。應用不必改程式、也不必加 SDK，租戶就能對 HTTP 的錯誤率與延遲設[自訂告警](custom-alert-patterns.md)。

⚠️ **先看過[限制](#限制)。** OBI 停掉時，錯誤率與延遲告警不會響，由步驟 3 的 `ObiNotMeasuring` 通知你。[負擔](#負擔)只在 CI 的虛擬機上量過，先在測試叢集用你的流量跑，比較開啟前後的 CPU 與 p99。

## 先確認

- 節點是 Linux 5.8 以上（RHEL 系 4.18 以上），核心支援 BTF。
- 你能接受 OBI 的權限：root 或多項核心權限，並能看到節點上所有程序。平台的 chart 不包含 OBI，由你自己部署與升級。
- 只有一個叢集。多叢集的中央 Prometheus 目前收不到這些指標。
- 每個 namespace 只屬於一個租戶。名稱與租戶 ID 不同時，先[宣告它屬於誰](byo-prometheus-integration.md#其他對應方式)。

## 1. 部署 OBI

照[官方的 Kubernetes 步驟](https://opentelemetry.io/docs/zero-code/obi/setup/kubernetes/)部署成 DaemonSet，映像固定在一個版本（這份指南用 v1.0.1 驗證過），放在 `obi` namespace，裡面不要放別的 DaemonSet（步驟 3 的告警用它的節點數判斷有沒有缺）。符合下面三點，抓取設定才找得到它：

- Pod 有標籤 `app.kubernetes.io/name: obi`。
- 容器埠 `8999` 命名為 `metrics`。
- 用下面這份設定檔，把 `team-*` 改成你的租戶 namespace。

```yaml
# OBI 設定檔
discovery:
  instrument:
    - k8s_namespace: "team-*"
    - k8s_namespace: obi              # OBI 也量自己，步驟 3 的告警靠它
      exe_path: "*/obi"
  default_exclude_instrument:         # 取代預設的排除清單，那份清單會排除 OBI 自己
    - exe_path: "*otelcol*"
prometheus_export:
  port: 8999
  features: [application_red]
attributes:
  kubernetes:
    enable: true
  select:
    http.server.request.duration:
      include: ["instance", "k8s.namespace.name", "k8s.owner.name", "http.route", "http.response.status_code"]
    http.client.request.duration:
      include: ["instance", "k8s.namespace.name", "k8s.owner.name", "http.response.status_code"]
    db.client.operation.duration:
      include: ["instance", "k8s.namespace.name", "k8s.owner.name", "db.system.name", "db.operation.name", "db.namespace", "server.address", "error.type"]
```

- ⛔ 每一項都要保留 `instance`：下一步靠它認租戶，少了它，那種指標會整個被丟掉。
- ⛔ `instrument` 裡 `obi` 那一項與 `default_exclude_instrument` 都要保留，少一個 `ObiNotMeasuring` 就會一直響。這樣寫也取消了 `monitoring`、`kube-system` 等 namespace 的預設排除，所以 `team-*` 不要改成 `*`。
- `http.client` 不要加 `server.address`：應用連多少個外部網域，就多幾倍序列。
- 不要監測 ClickHouse：OBI 的文件記載可能讓它當掉。

## 2. 加上抓取 job

```yaml
scrape_configs:
  - job_name: "obi"
    honor_labels: false               # ⛔ 不要改成 true：OBI 的 instance 要變成 exported_instance
    kubernetes_sd_configs:
      - role: pod
        namespaces:
          names: ["obi"]
    relabel_configs:
      - source_labels: [__meta_kubernetes_pod_label_app_kubernetes_io_name, __meta_kubernetes_pod_container_port_name]
        regex: obi;metrics
        action: keep
      - source_labels: [__meta_kubernetes_pod_node_name]
        target_label: node
    metric_relabel_configs:
      # 只收 HTTP 與資料庫的指標
      - source_labels: [__name__]
        regex: (http|db)_.+
        action: keep
      # ★ 租戶只從 exported_instance（<namespace>.<pod>.<container>）認
      - regex: tenant|namespace
        action: labeldrop
      - source_labels: [exported_instance]
        regex: ([a-z0-9-]+)\.[a-z0-9.-]+\.[a-z0-9-]+
        target_label: namespace
      # 認不出 namespace 的不收
      - source_labels: [namespace]
        regex: .+
        action: keep
      # 自訂告警靠 obi_ 前綴知道要從 namespace 推出租戶
      - source_labels: [__name__]
        regex: (.+)
        target_label: __name__
        replacement: obi_$1
```

⛔ **不要改用 `k8s_namespace_name` 認租戶。** 任何人都能在自己的 Pod 加 `resource.opentelemetry.io/k8s.namespace.name` 註解改掉它，把指標算到別的租戶頭上。其他 `k8s_*` 標籤也一樣，只能參考。

⛔ 也不要用 `tenant-exporters` job 抓 OBI：所有指標會變成同一個租戶。

⛔ **抓租戶 exporter 的 job 要擋掉 `obi_` 開頭的名稱**，否則租戶能自己送出同名指標，讓自己的告警在出事時不響。把那個 job 的 `metric_relabel_configs` 換成[最新的範例](byo-prometheus-integration.md)，再用 `da-tools byo-check` 確認 `reserved_series` 通過。

## 3. 加上規則

`ratio` 告警的篩選條件會同時套在分子與分母，所以 5xx 要先另存成一個指標，才算得出它佔全部請求的比例。`ObiNotMeasuring` 則在 OBI 沒有在量時通知平台。把它們載入 Prometheus：

```yaml
groups:
  - name: obi-http-errors
    rules:
      - record: obi_http_server_request_errors_count
        expr: obi_http_server_request_duration_seconds_count{http_response_status_code=~"5.."}
  - name: obi-health
    rules:
      - alert: ObiNotMeasuring        # OBI 沒有在量
        expr: |
          group by (node) (up{job="obi"})
            unless on (node) group by (node) (obi_http_server_request_duration_seconds_count{namespace="obi"})
          or absent(up{job="obi"})
          or max(kube_daemonset_status_desired_number_scheduled{namespace="obi"}) > count(group by (node) (up{job="obi"}))
        for: 5m
        labels:
          severity: warning
          alert_source: platform
        annotations:
          summary: "OBI is not measuring{{ with $labels.node }} on node {{ . }}{{ end }}: error-rate and latency alerts on obi_ metrics stay quiet"
          summary_zh: "OBI 沒有在量{{ with $labels.node }}（節點 {{ . }}）{{ end }}：用 obi_ 指標的錯誤率與延遲告警不會響"
          runbook_url: "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/integration/ebpf-request-metrics.md#obinotmeasuring"
```

錯誤數的名稱要以 `obi_` 開頭，也不要拿掉 `namespace`，否則認不出租戶。

`ObiNotMeasuring` 在三種情況會響：OBI 在卻沒有量到自己、完全沒有 OBI，或有節點該有 OBI 卻沒有（這一種要有 kube-state-metrics）。它帶 `alert_source: platform`，要[指定平台告警送給誰](alerting-plane-self-liveness.md#3-接收平台的其他告警)才會通知你。這些規則是你自己貼的，升級後請對照最新的指南重貼。

## 4. 租戶設定告警

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: ratio                 # 5xx 超過 5%
        name: http_5xx
        metric: obi_http_server_request_errors_count
        denominator_metric: obi_http_server_request_duration_seconds_count
        op: ">"
        window: 5m
        threshold: "0.05:critical"
      - recipe: p99_latency           # 請求的 p99 超過 1 秒
        name: http_p99
        metric: obi_http_server_request_duration_seconds
        quantile: "0.99"
        op: ">"
        window: 5m
        threshold: "1:warning"
```

- **只看一個服務**：兩種告警都能加 `selectors: {k8s_owner_name: <Deployment 名稱>}`。不加就是租戶所有服務合在一起算，流量大的服務會蓋過小的。
- **請求很少時，比例容易跳動**：5 分鐘只有 5 個請求，錯 1 個就是 20%。這種服務把 `window` 拉長。
- **p99 的門檻要低於 10 秒**：OBI 的最後一格是 10 秒，更慢的請求也算成 10 秒。

改完要重新編譯規則並載入，做法見 [GitOps 部署](gitops-deployment.md)。可用的指標（單位是秒，各有 `_bucket`、`_count`、`_sum`）：

| 指標 | 量的是 | 主要標籤 |
|---|---|---|
| `obi_http_server_request_duration_seconds` | 服務收到的 HTTP 請求 | `http_route`、`http_response_status_code` |
| `obi_http_server_request_errors_count`（步驟 3 的規則，只有這一個） | 其中回 5xx 的次數 | 同上 |
| `obi_http_client_request_duration_seconds` | 服務發出的 HTTP 請求 | `http_response_status_code` |
| `obi_db_client_operation_duration_seconds` | 服務對資料庫的呼叫。⛔ 只供查問題，[不要拿來告警](#資料庫指標不要拿來告警) | `db_system_name`、`db_operation_name`、`server_address`、`error_type` |

管理介面的指標選單不會列出它們，請照上表填。`db_system_name` 對 MariaDB 也是 `mysql`。

### 資料庫指標不要拿來告警

`obi_db_client_operation_duration_seconds` 可以用來查「哪個服務在呼叫哪個資料庫、哪一種操作慢」，但拿來告警會誤報，也會漏報：

- **會漏掉成功的查詢。** 連線在 OBI 開始監測那個服務之前就建立時，OBI 可能不認得已經 prepare 過的語句，不計入它們，失敗的查詢卻照樣計入。[上游寫明](https://github.com/open-telemetry/opentelemetry-ebpf-instrumentation/blob/v1.0.1/devdocs/features.md) MySQL、PostgreSQL 與 MSSQL 都有這個限制；我們在 PostgreSQL 上重現過。錯誤率因此可能高達 100%，查詢變慢也看不出來。OBI 重啟後會這樣；新部署的服務也會，因為 OBI 要過幾秒才開始監測新的程序，而服務多半一啟動就連線。服務重新連線後才恢復。
- **資料庫停擺時幾乎沒有錯誤數。** 連不上資料庫，就沒有查詢可以算。

資料庫的影響看 HTTP 的錯誤率與延遲；資料庫本身用它的 exporter 與[規則包](../design/rule-packs.md)。

## 5. 確認

每個容器一列，包含每個節點的 OBI 自己；`pod` 是 `<namespace>.<pod>.<container>`：

```bash
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=count by (node, exported_instance) (obi_http_server_request_duration_seconds_count)' \
  | jq '.data.result[] | {node: .metric.node, pod: .metric.exported_instance, series: .value[1]}'
```

沒有資料時依序查：`up{job="obi"}` 是不是 `1`、服務在 OBI 啟動後有沒有收到請求、`team-*` 有沒有改、設定檔是不是每一項都有 `instance`。

### ObiNotMeasuring

響起時，那個節點的錯誤率與延遲告警都不可信。沒有寫節點，表示完全沒有 OBI，或有節點缺 OBI。

1. `kubectl -n obi get pods -o wide`：那個節點有沒有 OBI、是不是一直重啟或排不上去。
2. 有在跑：看 `kubectl -n obi logs <pod>`，並確認步驟 1 設定檔裡 `obi` 那一項與 `default_exclude_instrument` 都在。
3. 都正常就刪掉那個 Pod 讓它重啟。重啟後約一分鐘內要能在上面的查詢看到它。

告警解除只表示 OBI 又量得到自己。再看一次上面的查詢，確認有流量的服務都在。

## 負擔

<!-- OBI_OVERHEAD_START -->

| OBI 在做什麼 | 每秒請求 | OBI 用的 CPU | 應用多用的 CPU | 整台多用的 CPU | p50 多 | p99 多 |
|---|---:|---:|---:|---:|---:|---:|
| 監測同節點的其他服務，不含這個 | 500 | 2m | 5m（5m 到 9m） | 18m（9m 到 25m） | 0.01 ms（0.01 ms 到 0.02 ms） | 量不出來 |
| 監測同節點的其他服務，不含這個 | 2,000 | 2m | 22m（12m 到 25m） | 55m（28m 到 59m） | 0.02 ms（0.01 ms 到 0.02 ms） | 0.02 ms（0.01 ms 到 0.03 ms） |
| 監測這個 Go 服務 | 500 | 8m | 38m（21m 到 42m） | 52m（33m 到 54m） | 0.05 ms（0.04 ms 到 0.06 ms） | 0.06 ms（0.05 ms 到 0.09 ms） |
| 監測這個 Go 服務 | 2,000 | 29m | 132m（74m 到 152m） | 164m（97m 到 184m） | 0.05 ms（0.03 ms 到 0.05 ms） | 0.11 ms（0.04 ms 到 0.17 ms） |
| 監測這個服務，只用核心探針（監測其他語言時的做法） | 500 | 9m | 13m（11m 到 20m） | 32m（27m 到 52m） | 0.03 ms（0.02 ms 到 0.03 ms） | 量不出來 |
| 監測這個服務，只用核心探針（監測其他語言時的做法） | 2,000 | 29m | 49m（31m 到 65m） | 110m（73m 到 157m） | 0.03 ms（0.01 ms 到 0.03 ms） | 0.08 ms（0.06 ms 到 0.15 ms） |

OBI v1.0.1，2027-01-01 在 3 台 GitHub Actions 的 VM（4 顆 CPU）上各量 5 輪，每項 20 秒。數字是所有輪的中位數，括號裡是各台中位數的範圍；1000m 是一顆 CPU。應用是幾乎不做事的 Go 服務，沒有 OBI 時每秒 2,000 個請求的 p50 是 0.16 ms、p99 是 0.24 ms。「整台」包含同一台上的負載產生器。不到九成的輪往同一個方向變時，寫量不出來。OBI 的記憶體在每次負載後讀，最高 312 MiB，沒有量啟動時的峰值；算到的請求最少 99.95%。

<!-- OBI_OVERHEAD_END -->

- **多用的 CPU 有一大部分算在應用身上**，不在 OBI 的用量裡，因為探針在應用的程序裡執行；Go 服務最明顯。應用有設 CPU limit 時，開啟前先確認還有餘裕。
- **沒被監測的服務也受影響**，因為核心探針對整個節點的 TCP 連線都會執行。
- **請求越多，多用的 CPU 越多。** 延遲增加不到 0.2 ms，原本就很快的服務才看得出來。
- 沒有量：資料庫呼叫、TLS、其他語言的服務本身、一個節點監測很多服務，以及更高的流量。

## 限制

- **OBI 停掉時，所有租戶的 `absence` 告警會一起響**，錯誤率與延遲告警則會安靜。看到 `ObiNotMeasuring` 時，那些 `absence` 可能是誤報；平台不壓下它們，因為服務也可能真的掛了。
- **`ObiNotMeasuring` 看不到這些情況**：只漏掉某個 Pod、OBI 正常後才卡在分析新的大型程式，以及只有非 Go 語言的量測壞掉（OBI 是 Go 程式，量自己走的是 Go 的量法）。沒有 kube-state-metrics 時，也看不到單一節點缺 OBI。
- **上游列為[已知問題](https://github.com/open-telemetry/opentelemetry-ebpf-instrumentation/blob/v1.0.1/TELEMETRY.md)：Pod 啟動或重啟後，它的指標可能一直沒有出現，直到 OBI 重啟。** 原因還沒確認。我們每週在單一節點、低流量下大量重啟 Pod，沒有重現。部署後跑步驟 5 的查詢，確認有流量的 Pod 都在；少了就重啟那個節點的 OBI。
- **卡死的請求不會出現在延遲裡**，要等請求結束才算。每條延遲告警都搭配一條錯誤率告警。
- **`absence` 告警只適合一直有流量的服務。** 5 分鐘沒有請求，OBI 就移除那些序列，看起來和服務消失一樣。
- **服務改用 OpenTelemetry SDK 送指標後，OBI 預設不再量它**，要改看 SDK 的指標。
- **同一個請求經過 nginx 再到應用，會各算一次。** 只想看其中一個時，用步驟 4 的 `k8s_owner_name`。
- 路由、資料庫名稱與資料庫主機名稱會出現在標籤裡；SQL 全文不會。
