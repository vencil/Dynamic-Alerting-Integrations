---
title: "Federation Integration Guide"
tags: [federation, multi-cluster]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---
# Federation Integration Guide

> **Language / 語言：** **中文 (Current)** | [English](./federation-integration.en.md)

> **v2.9.0** — 多叢集聯邦部署指南：中央評估與邊緣評估兩種架構

## 1. 概覽

本文件描述 Dynamic Alerting 平台在多叢集（multi-cluster）環境中的部署架構。核心原則是 **中央集中閾值管理，邊緣各自收集指標**，透過 Prometheus federation 或 remote-write 實現全域統一告警。

快速部署步驟見 [場景快速指引](../scenarios/multi-cluster-federation.md)。

### 1.1 適用場景

本文件適用於以下條件：

- 多個 Kubernetes 叢集（邊緣/分支/區域），各自運行資料庫與業務負載
- 需要統一的告警閾值管理和通知路由
- 中央 SRE/NOC 團隊負責全域監控
- 各邊緣叢集已有或將部署 Prometheus + DB exporter

不適用的場景：單叢集部署（直接參考主 README）。

> **方向別搞混**：本文件是**平台內部**跨叢集 federation（邊緣 → 中央，inbound）。若你要的是「**租戶把自己的 metrics 拉出平台邊界**」（cross-boundary、outbound、ADR-404），那是另一篇 —— 見 [`tenant-federation.md`](tenant-federation.md)。

### 1.2 架構選擇：中央評估 vs 邊緣評估

| 面向 | 中央評估 | 邊緣評估 |
|------|---------|---------|
| threshold-exporter 位置 | 中央叢集 | 中央叢集（邊緣評估時，邊緣從中央拉 §8.4 的序列） |
| Rule Pack 評估位置 | 中央 Prometheus | 邊緣 Prometheus |
| 資料傳輸 | federation / remote-write 原始指標 | federation / remote-write recording rule 結果 |
| 延遲 | 受 scrape interval × 2 影響 | 接近即時 |
| 複雜度 | 低（單點部署） | 高（Rule Pack 需拆分） |
| 適合規模 | < 20 邊緣叢集 | 20+ 邊緣叢集或跨區高延遲 |

§2–§7 描述中央評估架構，§8 描述邊緣評估（Rule Pack 分層）架構。

## 2. 架構圖

```mermaid
graph TB
    subgraph Central["Central Cluster"]
        TE["threshold-exporter<br/>conf.d/*.yaml<br/>×2 HA replicas"]
        CP["Central Prometheus<br/>• scrape threshold-exporter<br/>• federation / remote-write<br/>• Rule Packs (all parts)<br/>• Alert evaluation"]
        AM["Alertmanager<br/>generated routes.yaml"]
        CP -->|"scrape :8080"| TE
        CP -->|alert rules| AM
    end

    subgraph EdgeA["Edge Cluster A"]
        PA["Prometheus + DB exporter<br/>relabel: tenant=db-a, cluster=edge-a"]
    end
    subgraph EdgeB["Edge Cluster B"]
        PB["Prometheus + DB exporter<br/>relabel: tenant=db-b, cluster=edge-b"]
    end
    subgraph EdgeC["Edge Cluster C"]
        PC["Prometheus + DB exporter<br/>relabel: tenant=db-c, cluster=edge-c"]
    end

    PA -->|"federation / remote-write"| CP
    PB -->|"federation / remote-write"| CP
    PC -->|"federation / remote-write"| CP
```

## 3. 邊緣叢集配置

### 3.1 external_labels

每個邊緣 Prometheus 必須設定 `external_labels` 以區分來源叢集：

```yaml
# prometheus.yml (edge cluster)
global:
  scrape_interval: 15s
  external_labels:
    cluster: "edge-asia-1"     # 唯一叢集識別
    da_cluster: "edge-asia-1"  # 平台用的叢集身分（ADR-401），與 cluster 同值；規則逐（租戶，叢集）計算
    environment: "production"   # 選填：環境標籤
```

### 3.2 Tenant relabel

邊緣 Prometheus 負責將 DB exporter 指標打上 `tenant` 標籤。兩種常見模式：

**模式 1：1:1 Namespace-Tenant 映射**

```yaml
scrape_configs:
  - job_name: "tenant-exporters"   # ⛔ 名稱固定：租戶 rule pack 選 up{job="tenant-exporters"}
    kubernetes_sd_configs:
      - role: endpointslice
        namespaces:
          names: ["db-a"]
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop                  # 平台元件不是租戶 exporter（見下方說明）
        regex: "platform"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_namespace]
        target_label: tenant
      # #4763：租戶 exporter 所在的 namespace 與 Pod（diagnose 依此找 Pod；tenant 改寫過時仍正確，
      # 共用 namespace 裡只認 exporter 指名的 Pod）
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
    metric_relabel_configs:
      # 平台專用的名稱（閾值、錄製規則的結果、kube-state-metrics 等）不收租戶 exporter 送來的
      - source_labels: [__name__]
        action: drop
        regex: "(custom|namespace_job|namespace_pod|rule_pack_kubernetes|tenant|tenant_consumergroup|tenant_consumergroup_topic|tenant_instance|tenant_version):.*|(alertmanager_|container_|da_|federation_revocation_|kube_|kubelet_|prometheus_|tenant_api_|vector_).*|custom_recipe_info|federation_gateway_revocation_load_errors|federation_gateway_revoked_set_missing|federation_gateway_revoked_set_reload_rejected|rule_pack_builtin_defaults_info|tenant_expected_exporter|tenant_federation_requests_total|tenant_log_query_requests_total|tenant_metadata_info|threshold_exporter_config_info|up|user_severity_dedup|user_silent_mode|user_slo_objective|user_state_filter|user_threshold|user_threshold_unset"
```

> **平台專用的序列名稱**（[#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)）：最後那段 `metric_relabel_configs` 丟掉租戶 exporter 送來、與平台同名的序列：threshold-exporter 的序列（閾值、維護、靜音、租戶資料）、錄製規則的結果，以及 kube-state-metrics、kubelet 與其他平台元件的序列。規則以名稱選這些序列；收進來的話，租戶可以在 `conf.d` 之外讓自己進維護，也能讓別的租戶收不到告警。每個抓租戶 exporter 的 job 都要有這段，regex 照抄。前綴 `alertmanager_`、`container_`、`da_`、`federation_revocation_`、`kube_`、`kubelet_`、`prometheus_`、`tenant_api_`、`vector_` 整個丟掉；應用程式自己的 `user_logins_total`、`tenant_orders_total` 這類名稱不受影響。kube-state-metrics 與平台元件要用另外的 job 抓，不要放進這個 job。

> **標準尾段**（[#4883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4883)）：抓取契約讀的 `namespace`、`pod`、`job` 寫法固定——該 label 最後一個寫入步驟就是從對應 meta label 原樣複製（`source_labels: [__meta_kubernetes_…]` → `target_label`，不加 `regex`／`replacement`），緊接一條 `keep` 要它非空；之後不得再改寫它（`metric_relabel_configs` 也算），job 不可設 `honor_labels: true`，也不可有步驟寫 `__meta_*` label（把 Kubernetes label／annotation 映射成同名的 `labelmap` 除外）。meta label 為空的 target（例如沒有 Pod 的 endpoint）因此被丟棄，不會帶著 exporter 自己的 `pod` 被抓。其他寫法即使結果相同，`check_scrape_reachability` 也判紅。這道檢查只讀本 repo 自己的 `k8s/03-monitoring/configmap-prometheus.yaml`，不讀你的 Prometheus 設定，所以沒有豁免機制：你的設定不照這個寫法，不會被任何工具擋下，但依賴這些 label 的判讀（例如 `diagnose` 的 Pod 檢查）就沒有保證。

**模式 2：Pod Label 映射**

```yaml
scrape_configs:
  - job_name: "tenant-exporters"
    kubernetes_sd_configs:
      - role: endpointslice           # target 是 Service 後的每個 pod，帶得到 pod label
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_pod_label_tenant]
        target_label: tenant
      # #4763：租戶 exporter 所在的 namespace 與 Pod（diagnose 依此找 Pod；tenant 改寫過時仍正確，
      # 共用 namespace 裡只認 exporter 指名的 Pod）
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
      - source_labels: [tenant]
        regex: ""
        action: drop   # 丟棄沒有 tenant label 的 pod
    metric_relabel_configs:
      # 平台專用的名稱（閾值、錄製規則的結果、kube-state-metrics 等）不收租戶 exporter 送來的
      - source_labels: [__name__]
        action: drop
        regex: "(custom|namespace_job|namespace_pod|rule_pack_kubernetes|tenant|tenant_consumergroup|tenant_consumergroup_topic|tenant_instance|tenant_version):.*|(alertmanager_|container_|da_|federation_revocation_|kube_|kubelet_|prometheus_|tenant_api_|vector_).*|custom_recipe_info|federation_gateway_revocation_load_errors|federation_gateway_revoked_set_missing|federation_gateway_revoked_set_reload_rejected|rule_pack_builtin_defaults_info|tenant_expected_exporter|tenant_federation_requests_total|tenant_log_query_requests_total|tenant_metadata_info|threshold_exporter_config_info|up|user_severity_dedup|user_silent_mode|user_slo_objective|user_state_filter|user_threshold|user_threshold_unset"
```

> 兩種模式都要 Service 帶 `prometheus.io/scrape: "true"` 與指向 pod port 的 `prometheus.io/port`，並需要 `endpointslices` 的 list／watch 權限；這段 relabel 用到的 `keepequal` 自 Prometheus 2.41 起才有。載入 rule pack 的那一台（中央評估時是中央 Prometheus，§8 邊緣評估時也包括邊緣）另需 Prometheus ≥ 2.42（見 [BYO Prometheus 整合](byo-prometheus-integration.md) 的前置條件）。帶 `dynamic-alerting.io/scrape: platform` 的是平台 chart 的 Service，要丟掉：被這裡抓到時 `job` 會變成 `tenant-exporters`，`up{job="threshold-exporter"}` 這類平台告警就找不到它。

### 3.3 適用的 Exporter

邊緣叢集只需部署對應的 exporter，不需要 threshold-exporter：

每個 pack 用哪個 exporter、它的文件在哪，見 [Rule Packs 的 exporter 表](../rule-packs/README.md#exporter-文件連結)。Oracle 與 DB2 用 query-exporter，查詢在 `rule-packs/exporters/oracle.yaml`、`rule-packs/exporters/db2.yaml`。

> RabbitMQ 另外要在 `rabbitmq.conf` 開 `prometheus.return_per_object_metrics = true`：沒開時 plugin 把佇列指標加總成節點一條，佇列類規則沒有資料。

### 3.4 N:1 Namespace-Tenant 映射

當一個邊緣叢集內多個 namespace 對應同一個 tenant 時，可使用 scaffold 工具自動產出 relabel 片段：

```bash
# 自動產出 Prometheus relabel_configs snippet
python3 scripts/tools/ops/scaffold_tenant.py \
  --tenant db-a --db postgresql --namespaces ns-prod,ns-staging
```

產出的 `relabel_configs` snippet 直接貼入邊緣 Prometheus 的 scrape_configs 即可；tenant YAML 不記錄 namespace（`_namespaces` 已退役，沒有任何讀取端讀它）。詳見 `architecture-and-design.md` §2.3。

## 4. 中央叢集配置

### 4.1 Option One: Prometheus Federation

適用於邊緣叢集數量較少（< 10）且 scrape interval 可接受雙倍延遲的場景。

```yaml
# prometheus.yml (central cluster)
scrape_configs:
  # 1. 本地的 threshold-exporter（HA ×2）：每個 pod 一個 target，job 取自 Service 名
  #    （不要以 Service 位址靜態抓，原因見 BYO Prometheus 整合的步驟 2）
  - job_name: "platform-components"
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: keep
        regex: "platform"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_service_name]
        target_label: job
      - source_labels: [job]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+

  # 2. Federate from edge clusters
  - job_name: "federation-edge-asia-1"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        # Only pull tenant-labeled metrics (DB exporters)
        - '{tenant!=""}'
        # + cAdvisor / kubelet series of the tenant namespaces: they carry the
        #   tenant only as `namespace`; custom recipes read them (#4178)
        - '{__name__=~"(container|kubelet)_.+", namespace=~"db-.+"}'
    static_configs:
      - targets: ["prometheus-edge-asia-1.example.com:9090"]
        labels:
          federated_from: "edge-asia-1"
    scrape_interval: 30s
    scrape_timeout: 25s

  - job_name: "federation-edge-europe-1"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        - '{tenant!=""}'
        - '{__name__=~"(container|kubelet)_.+", namespace=~"db-.+"}'
    static_configs:
      - targets: ["prometheus-edge-europe-1.example.com:9090"]
        labels:
          federated_from: "edge-europe-1"
    scrape_interval: 30s
    scrape_timeout: 25s
```

注意事項：

- `honor_labels: true` 確保邊緣的 `tenant`, `cluster` 標籤被保留
- `match[]` 使用 `{tenant!=""}` 限縮只拉取有 tenant 標籤的指標，避免拉回邊緣的基礎設施指標。例外是第二條 selector：租戶 namespace 裡的 cAdvisor（`container_*`）與 kubelet（`kubelet_*`）序列。它們只以 `namespace` 標示租戶、不帶 `tenant`，而租戶的自訂磁碟與 IOPS recipe 在中央讀它們，租戶由編譯器從 `namespace` 推出（[ADR-402「基礎設施指標的租戶歸屬」](../adr/402-tenant-mapping-topologies.md)）。實際送上來的只有邊緣抓取設定保留的那幾個指標。這條 selector 的 `namespace=~"db-.+"` 是控制基數的預過濾（沿用範例的 namespace 命名），不是租戶範圍：`match[]` 不能 join 其他序列，Kubernetes pack 的規則自己以 conf.d 宣告的租戶集合限定範圍，所以這個樣式只要涵蓋所有已宣告租戶的 namespace。kube-state-metrics（`kube_*`）不送：序列多，中央的規則也不讀原始 KSM，所以讀 `kube_*` 的自訂 recipe 在中央評估架構下不會觸發。
- `scrape_interval` 建議設 30s，配合邊緣 15s 的 interval 確保資料一致性
- Federation 端點不支援 TLS client cert by default，跨公網需額外設置 VPN 或 reverse proxy

### 4.2 方案二：Remote Write

適用於邊緣叢集數量較多（10+）、需要即時推送或邊緣網路不穩定的場景。

**邊緣 Prometheus 設定：**

```yaml
# prometheus.yml (edge cluster)
remote_write:
  - url: "https://central-prometheus.example.com/api/v1/write"
    write_relabel_configs:
      # Only push tenant-labeled metrics, and the cAdvisor / kubelet series of
      # the tenant namespaces (they carry the tenant only as `namespace`, #4178)
      - source_labels: [tenant, __name__, namespace]
        regex: ".+;.*;.*|;(container|kubelet)_.+;db-.+"
        action: keep
    queue_config:
      max_samples_per_send: 5000
      batch_send_deadline: 5s
      min_backoff: 30ms
      max_backoff: 5s
    tls_config:
      cert_file: /etc/certs/client.crt
      key_file: /etc/certs/client.key
```

**中央 Prometheus 設定：**

```yaml
# 中央 Prometheus 需啟用 remote-write receiver
# prometheus.yml
# 啟動參數加上: --web.enable-remote-write-receiver
```

### 4.3 threshold-exporter 設定

中央叢集的 threshold-exporter 管理所有邊緣租戶的閾值：

```yaml
# conf.d/_defaults.yaml (central)
defaults:
  pg_connections: 80
  pg_replication_lag: 30
  mysql_connection_usage_percent: 80  # 連線使用率（佔 max_connections 的 %）
  mysql_threads_running: 30  # threads_running 飽和（併發執行緒數，NOT host CPU%；#1231 由 mysql_cpu 改名）。平台不給預設，依主機給值（#3778），30 只是示範

# conf.d/db-a.yaml (edge-asia-1 tenant)
tenants:
  db-a:
    pg_connections: "70"
    pg_connections_critical: "90"
    _routing:
      receiver:
        type: "webhook"
        url: "https://noc.example.com/asia/alerts"

# conf.d/db-b.yaml (edge-europe-1 tenant)
tenants:
  db-b:
    mysql_connection_usage_percent: "60"
    _routing:
      receiver:
        type: "email"
        to: ["dba-europe@example.com"]
        smarthost: "smtp.example.com:587"
        from: "alertmanager@example.com"
```

### 4.4 Rule Pack 部署

中央 Prometheus 掛載所有 Rule Pack（與單叢集部署相同）。Recording rule 在中央評估 federated/remote-write 過來的原始指標：

```
邊緣 mysql_global_status_threads_connected、mysql_global_variables_max_connections{tenant="db-a"}
    → federation/remote-write →
中央 recording rule: tenant:mysql_connection_usage:percent = max by(tenant) (...)
中央 alert rule: MariaDBHighConnections (比對 tenant:alert_threshold:mysql_connection_usage_percent)
    → Alertmanager → 依據 db-a 的 _routing 通知
```

## 5. Prometheus Helm Integration Guide

若使用 Helm 管理 Prometheus（如 kube-prometheus-stack），以下為推薦的 values 設定。本節描述的是顧客自帶的 Prometheus Helm chart 配置，非 threshold-exporter chart 本身。

### 5.1 externalLabels 注入

```yaml
# values.yaml (kube-prometheus-stack 或同類 chart)
prometheus:
  prometheusSpec:
    externalLabels:
      cluster: "central-prod"
      da_cluster: "central-prod"   # ADR-401：與 cluster 同值
      region: "us-east-1"
```

### 5.2 Federation Scrape 注入

```yaml
# values.yaml
prometheus:
  prometheusSpec:
    additionalScrapeConfigs:
      - job_name: "federation-edge-1"
        honor_labels: true
        metrics_path: "/federate"
        params:
          "match[]":
            - '{tenant!=""}'
            - '{__name__=~"(container|kubelet)_.+", namespace=~"db-.+"}'   # §4.1
        static_configs:
          - targets: ["edge-1.example.com:9090"]
```

若使用 K8s ConfigMap 直接管理 Prometheus，將上述 `external_labels` 和 `scrape_configs` 段落直接加入 `prometheus.yml` ConfigMap 即可（參考 §4.1 範例）。

## 6. 驗證 Checklist

部署後依序驗證：

### 6.1 邊緣叢集

```bash
# 確認 external_labels 生效
curl -s edge-prometheus:9090/api/v1/status/config | jq '.data.yaml' | grep external_labels

# 確認 tenant label 存在
curl -s edge-prometheus:9090/api/v1/query?query=pg_up | jq '.data.result[].metric.tenant'

# 確認 federate 端點可訪問 (federation 方案)
curl -s "edge-prometheus:9090/federate?match[]={tenant!=%22%22}" | head -5
```

### 6.2 中央叢集

```bash
# 確認收到邊緣指標
curl -s central-prometheus:9090/api/v1/query?query=count(pg_up) | jq '.data.result'

# 確認 recording rule 有產出
curl -s central-prometheus:9090/api/v1/query?query=tenant:pg_connection_usage:ratio

# 確認 threshold-exporter 指標正常
curl -s central-prometheus:9090/api/v1/query?query=user_threshold | jq '.data.result | length'

# 確認 alert rules 有載入
curl -s central-prometheus:9090/api/v1/rules | jq '.data.groups[].name'

# 使用 validate-config 一站式驗證
python3 scripts/tools/ops/validate_config.py \
  --config-dir components/threshold-exporter/config/conf.d/ \
  --policy .github/deployment-policy.yaml \
  --rule-packs rule-packs/ \
  --lint-policy .github/custom-rule-policy.yaml \
  --version-check
```

> 直接跑 `validate_config.py` 需要 da-guard：先 `make da-guard-build` 並設 `DA_GUARD_BINARY=.build/da-guard`（da-tools 映像已內建）；詳見 [validate-config 的前置需求](../cli-reference.md#validate-config)。

### 6.3 端對端測試

```bash
# 使用 check_alert.py 確認跨叢集租戶的 alert 狀態
python3 scripts/tools/ops/check_alert.py MariaDBHighConnections db-a \
  --prometheus http://central-prometheus:9090

# 使用 diagnose.py 確認租戶健康
python3 scripts/tools/ops/diagnose.py db-b \
  --prometheus http://central-prometheus:9090
```

## 7. 效能考量

### 7.1 Federation 延遲

Federation 的 scrape interval 疊加在邊緣的 scrape interval 之上。最壞情況下，從指標產生到告警觸發的延遲：

```
邊緣 scrape (15s) + federation scrape (30s) + recording rule eval (15s) + alert for 持續 (30s)
= 最壞 ~90s
```

對於需要秒級回應的場景，建議改用 remote-write（延遲約 5-10s）。

### 7.2 Cardinality 管理

中央 Prometheus 會累積所有邊緣叢集的指標。每新增一個邊緣叢集，cardinality 成線性增長。

緩解措施：
- 邊緣 `write_relabel_configs` 只推送 `{tenant!=""}` 指標與租戶 namespace 的 cAdvisor／kubelet 序列（§4.2）
- Federation `match[]` 限縮拉取範圍
- threshold-exporter `max_metrics_per_tenant` 限制每租戶指標數（只認 conf.d 根目錄的 `_defaults.yaml`，Helm chart 沒有對應的值；未設＝500）
- 監控 `prometheus_tsdb_head_series` 追蹤 cardinality 趨勢

### 7.3 高可用

- threshold-exporter ×2 HA replicas（`max by(tenant)` 防 HA 翻倍已內建）
- 中央 Prometheus 建議使用 Thanos/Cortex/VictoriaMetrics 做 HA + 長期儲存
- Alertmanager 雙實例 + gossip clustering

## 8. 邊緣評估：Rule Pack 分層 (v2.3.0)

邊緣評估架構將 Rule Pack 拆成兩層，讓邊緣叢集在本地完成資料正規化，中央叢集只負責閾值比對和告警。適用於 20+ 邊緣叢集或跨區高延遲環境。

### 8.1 分層架構

| 層級 | 部署位置 | 內容 | Rule Pack 部分 |
|------|---------|------|---------------|
| Edge | 邊緣 Prometheus | Data Normalization（recording rules） | Part 1: `*-normalization` groups |
| Central | 中央 Prometheus | Threshold Normalization + Alert Rules | Part 2+3: `*-threshold-normalization` + `*-alerts` groups |

邊緣 Prometheus 運行 Part 1 後，透過 federation/remote-write 只推送 recording rule 結果（如 `tenant:mysql_connection_usage:percent`），大幅降低跨叢集資料量。中央在接收到 normalized 指標後，搭配 threshold-exporter 的閾值做比對和告警。threshold-exporter 只在中央；部分 pack 的邊緣錄製規則需要它的租戶清單或閾值，所以邊緣反向從中央拉這些序列（§8.4）。

```mermaid
graph TB
    subgraph Edge["Edge Cluster (×N)"]
        EP["Edge Prometheus<br/>Part 1: normalization rules"]
        DB["DB Exporters"]
        DB -->|scrape| EP
    end
    subgraph Central["Central Cluster"]
        TE["threshold-exporter<br/>conf.d/*.yaml"]
        CP["Central Prometheus<br/>Part 2+3: threshold + alerts"]
        AM["Alertmanager"]
        CP -->|scrape| TE
        CP -->|alert rules| AM
    end
    EP -->|"federation / remote-write<br/>recording rule 結果"| CP
    CP -->|"federation<br/>§8.4 的序列"| EP
```

### 8.2 Using da-tools rule-pack-split

`da-tools rule-pack-split` 自動將 Rule Pack 目錄拆為 edge 和 central 兩組 YAML：

```bash
# 基本拆分
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/

# 產出 Operator CRD 格式
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/ \
    --operator --namespace monitoring

# GitOps 模式（排序鍵、確定性輸出）
da-tools rule-pack-split --rule-packs-dir rule-packs/ --gitops

# 試跑 + JSON 報告
da-tools rule-pack-split --rule-packs-dir rule-packs/ --dry-run --json
```

輸出結構：

```
split-output/
├── edge-rules/
│   ├── rule-pack-mariadb.yaml      # Part 1: mariadb-normalization group
│   ├── rule-pack-redis.yaml        # Part 1: redis-normalization group
│   └── ...
├── central-rules/
│   ├── rule-pack-mariadb.yaml      # Part 2+3: threshold-normalization + alerts groups
│   ├── rule-pack-redis.yaml
│   └── ...
└── validation-report.json          # 交叉驗證報告
```

### 8.3 分層驗證

拆分後須驗證中央 Part 2 引用的 metric 名稱都存在於邊緣 Part 1 的 recording output 中。工具內建驗證邏輯，也可搭配 `da-tools federation-check` 做端對端測試：

```bash
# 拆分時自動驗證（不通過則 exit code 1）
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/

# 部署後端對端驗證
da-tools federation-check e2e \
    --prometheus http://central:9090 \
    --edge-urls http://edge-1:9090,http://edge-2:9090
```

### 8.4 邊緣要從中央拉的序列

Kubernetes pack 的錄製規則只讀 conf.d 宣告的租戶的 namespace：它們以 `and on(namespace) tenant:namespace_declared:info` 限定範圍，這個租戶集合由 threshold-exporter 的 `tenant_metadata_info` 算出（[ADR-402「基礎設施指標的租戶歸屬」](../adr/402-tenant-mapping-topologies.md)）。拆分後這些錄製規則跑在邊緣，threshold-exporter 卻只在中央，所以每個邊緣 Prometheus 都要反向從中央拉這個序列；沒拉的邊緣，租戶集合是空的，該叢集所有租戶的 Kubernetes 告警都不會響。

另外三個 pack 也一樣，邊緣載入哪個就要拉哪個的序列：

| 邊緣載入的 pack | 要從中央拉 | 沒拉的後果 |
|---|---|---|
| kubernetes | `tenant_metadata_info` | 該叢集的 Kubernetes 告警都不會響 |
| custom-alerts | `user_threshold`、`user_state_filter` | 自訂告警沒有閾值可比，都不會響；只缺 `user_state_filter` 時，維護中的租戶仍會收到自訂告警。`absence` 除外：它由中央判定，不受影響 |
| oracle、db2 | `da_partition_owner` | 共用資料庫裡已交給別的租戶的 tablespace，仍算在擁有者頭上（沒有租戶宣告 `_partition_owners` 時不受影響） |

```yaml
# prometheus.yml (edge cluster)
scrape_configs:
  - job_name: "federation-central-inputs"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        - '{__name__=~"da_partition_owner|tenant_metadata_info|user_state_filter|user_threshold"}'
    static_configs:
      - targets: ["prometheus-central.example.com:9090"]
    scrape_interval: 30s
    scrape_timeout: 25s
```

中央拉邊緣時要排除同一組名字，否則邊緣的副本會帶著邊緣的叢集標籤被送回中央，與中央自己抓的序列並存：

```yaml
      "match[]":
        - '{tenant!="", __name__!~"da_partition_owner|tenant_metadata_info|user_state_filter|user_threshold"}'
```

- `da-tools rule-pack-split` 在輸出的 NOTE 行與 `validation-report.json` 的 `validation.edge_central_inputs` 列出每個 pack 的邊緣規則讀了哪些只在中央的序列，並印出涵蓋全部的 `match[]`。
- `da-tools federation-check e2e` 從每台邊緣實際載入的錄製規則找出它需要的中央序列，逐一比對兩邊的租戶；中央有、邊緣沒有的租戶會列名並判失敗。整個序列都要拉，不要在 `match[]` 加 `tenant=~` 只拉一部分：工具不知道哪些租戶在那個叢集，會判失敗。加上 `--edge-rules split-output/edge-rules/` 時，另外確認目錄裡的錄製規則每台邊緣都已載入、評估沒有錯誤。
- 自訂告警的 `absence` 問的是「租戶的任何一個叢集有沒有樣本」，只有中央看得到全部叢集。拆分後，邊緣只錄製自己這個叢集有沒有樣本（`custom:present:*`），判定留在中央。舊版 da-tools 編譯的 custom-alerts pack 沒有這條錄製規則，拆分工具會印 WARN，請先重編。之後每次重編或新增 `absence`，都先更新全部邊緣再更新中央：中央先換會對所有租戶誤報，邊緣先換則只是換完前不會響。
- 邊緣評估的 `absence` 只容忍邊緣到中央斷線約 5 分鐘，不論 `window` 寫多長；斷得更久時，只在那個叢集執行的租戶會收到告警。
- 租戶集合讀的是 5 分鐘內最後一個值，中央的 threshold-exporter 短暫重啟或 federation 漏抓一兩次不影響範圍；threshold-exporter 停掉超過 5 分鐘時，各邊緣的集合一起清空，由平台 pack 的 `ThresholdExporterAbsent` 告警。
- 中央的 `KubernetesTenantScopeMissing`（Kubernetes pack）在某個叢集的租戶 exporter 有送到中央、卻沒有送 `tenant:namespace_declared:info` 時，對那個叢集告警。中央自己評估整份 pack（沒有拆分）時它不會響。

### 8.5 部署步驟

1. **拆分**：`da-tools rule-pack-split` 產出 edge/central YAML
2. **邊緣部署**：將 `edge-rules/*.yaml` 部署到各邊緣叢集的 Prometheus（ConfigMap 或 PrometheusRule CRD）
3. **Federation/Remote-Write**：確保邊緣 recording rule 結果可被中央叢集接收；每個邊緣從中央拉 §8.4 的序列，中央拉邊緣時排除它們；走 remote-write 的，在邊緣的 `write_relabel_configs` 以 `action: drop` 排除同一組名字
4. **中央部署**：將 `central-rules/*.yaml` 部署到中央 Prometheus，搭配 threshold-exporter；平台 pack（`rule-pack-platform.yaml`）不拆分，照原樣留在中央
5. **驗證**：`da-tools federation-check e2e` 確認端對端告警流程

### 8.6 從中央評估遷移到邊緣評估

邊緣可以一台一台準備，中央的規則則一次切換。中央載入完整 Rule Pack 時，會自己從邊緣的原始指標算出錄製結果；這時若也收邊緣算好的同名結果，同一條告警會響兩次。

1. 先讓中央收不到邊緣的錄製結果與 §8.4 的序列：中央拉邊緣的第一條 `match[]` 改成 `'{tenant!="", __name__!~".+:.+|da_partition_owner|tenant_metadata_info|user_state_filter|user_threshold"}'`（錄製規則的名稱帶冒號，原始指標沒有）。§4.1 的第二條（`container`／`kubelet`）留著，否則讀它們的自訂告警會誤報或不響。走 remote-write 的，在每台邊緣的 `write_relabel_configs` 排除同一組名字。邊緣若原本就有自己的錄製規則、中央也有告警讀它們，改為只排除 `edge-rules/` 裡的名稱
2. 逐台邊緣部署 `edge-rules/`（Part 1），並加上從中央拉序列的 federation job（§8.4）。這段期間告警仍由中央的完整 Rule Pack 判定
3. 執行 `da-tools federation-check e2e --edge-rules split-output/edge-rules/ …`，確認每台邊緣的 `edge_rules_loaded` 與 `edge_central_inputs` 各項都是 pass
4. 全部邊緣就緒後切換中央：
   - 走 federation：同一次變更裡把中央的 Rule Pack 換成 `central-rules/`（Part 2+3，平台 pack 照舊保留），並把 `match[]` 換成 §8.4 的版本
   - 走 remote-write：先逐台邊緣解除錄製結果的排除（§8.4 的序列繼續排除）。在中央查 `count by(cluster) (count by(cluster, tenant, __name__) ({__name__=~".+:.+", __name__!~"tenant:container_loop(_unmuted)?:by_container", tenant!="", cluster!=""}))`，每個 `cluster` 的數字與那台邊緣自己查 `count(count by(tenant, __name__) ({__name__=~".+:.+", tenant!=""}))` 的結果相同後（排除的兩個名稱是中央自己算的），再換中央的 Rule Pack；還沒送到就換，只在那個叢集執行的租戶會收到 `absence` 誤報，其他告警則不會響。解除到換完之間同一條告警可能響兩次；順序相反時，還沒解除的叢集沒有告警

切換時錄製結果改由邊緣送來，標籤與中央自己算的不同（例如多了 federation job 的 `job`），正在觸發的告警因此會先解除，再重新等一次 `for:`（多久見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)的 `for` 欄）才觸發。請在沒有進行中事故、也沒有人正在改 `_partition_owners` 的時段切換。要退回時，把中央的 Rule Pack 與第 1 步的排除一起換回；只換回 Rule Pack 會響兩次。

## 相關資源

| 資源 | 相關性 |
|------|--------|
| ["Federation Integration Guide"] | ⭐⭐⭐ |
| ["場景：多叢集聯邦架構 — 中央閾值 + 邊緣指標"](../scenarios/multi-cluster-federation.md) | ⭐⭐⭐ |
