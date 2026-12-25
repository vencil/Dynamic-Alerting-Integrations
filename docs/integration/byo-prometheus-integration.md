---
title: "Bring Your Own Prometheus (BYOP) — 現有監控架構整合指南"
tags: [integration, prometheus, byop]
audience: [platform-engineer, sre]
version: v2.9.0
lang: zh
---
# Bring Your Own Prometheus (BYOP) — 現有監控架構整合指南

> **Language / 語言：** **中文 (Current)** | [English](./byo-prometheus-integration.en.md)

> **受眾**：Platform Engineers、SREs
> **前置閱讀**：[架構與設計](../architecture-and-design.md) §1–§3（向量匹配與 Projected Volume 原理）
> **版本**：v2.9.0

---

## 概述

本平台採用**非侵入式 (Non-invasive)** 設計。如果你的組織已經擁有自建的 Prometheus、Thanos 或 VictoriaMetrics 叢集，**你不需要替換它**——現有的 scrape config、recording rule、dashboard 完全保留，不需要重訓練團隊或重建運維流程。

只要完成以下 **3 個最小整合步驟**（合計約 12 分鐘），你的現有監控基礎設施就能啟用動態閾值警報引擎：

| 步驟 | 動作 | 耗時估計 |
|------|------|----------|
| 1 | 注入 `tenant` 標籤 | ~5 分鐘 |
| 2 | 抓取 `threshold-exporter` | ~2 分鐘 |
| 3 | 掛載黃金規則包 (Rule Packs) | ~5 分鐘 |

整合後，你的 Prometheus 會新增：1 個 relabel 設定、1 個 scrape job、以及每個 Rule Pack 各一個 ConfigMap（可選擇性掛載）。**現有的 scrape job、recording rule、alerting rule 完全不受影響。**

```mermaid
graph LR
    subgraph YP["Your Existing Prometheus"]
        P["Prometheus<br/>Server"]
    end

    subgraph NS["Your Namespaces"]
        T1["Tenant A<br/>(namespace)"]
        T2["Tenant B<br/>(namespace)"]
    end

    subgraph DA["Dynamic Alerting (新增)"]
        TE["threshold-exporter<br/>×2 HA :8080"]
        RP["Rule Pack<br/>ConfigMaps"]
    end

    NS -->|"① relabel_configs<br/>namespace → tenant"| P
    TE -->|"② scrape job<br/>/metrics"| P
    RP -->|"③ projected volume<br/>掛載至 /etc/prometheus/rules/"| P

    style DA fill:#e8f4fd,stroke:#1a73e8
    style YP fill:#f5f5f5,stroke:#666
```

---

## 前提：為什麼需要 `tenant` 標籤？

本平台的核心機制是透過 `group_left` 向量匹配，將**租戶的即時指標**與 `threshold-exporter` 吐出的**動態閾值**進行比對：

```promql
# 簡化範例：當連線使用率（佔 max_connections 的 %）超過該租戶的自訂閾值時觸發
tenant:mysql_connection_usage:percent
  > on(tenant) group_left()
tenant:alert_threshold:mysql_connection_usage_percent
```

這要求兩邊的指標**都必須帶有相同的 `tenant` 標籤**。`threshold-exporter` 吐出的 `user_threshold` 指標天生自帶 `tenant`，Recording Rule 也會將其歸一化為 `tenant:alert_threshold:*` 系列。但你的資料庫 exporter（如 mysqld_exporter、redis_exporter）吐出的指標**預設沒有 `tenant`**。如果 `tenant` 標籤不匹配，`group_left` 會靜默返回空向量——沒有錯誤訊息、沒有警告，所有警報都不會觸發。這是最難診斷的故障模式：一切看似正常，直到真正需要告警時才發現。

---

## 步驟 1：注入 `tenant` 標籤

### 目標

讓你現有 Prometheus 抓取的資料庫指標都帶上 `tenant` 標籤，使其能與 `threshold-exporter` 的閾值向量配對。

### 方法：利用 K8s Service Discovery 的 relabel_configs

在你現有的 `scrape_configs` 中（抓取資料庫 exporter 的那些 job），加入以下 `relabel_configs`：

**方案 A — 以 Namespace 作為 tenant 名稱**（推薦，適用於一個 tenant 一個 namespace 的架構）

```yaml
scrape_configs:
  # ⛔ job 名稱必須是 tenant-exporters：每個租戶 rule pack 都選 up{job="tenant-exporters"}，
  # 取別的名字，健康的租戶也會被 TenantExporterAbsent 當成缺席而 page。
  - job_name: "tenant-exporters"
    scrape_interval: 10s
    kubernetes_sd_configs:
      - role: endpointslice              # 每個 pod 一個 target，停掉的那個才會讀到 up 0
    relabel_configs:
      # 只保留帶有 scrape 標記的 Service
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      # 先篩掉不可能是租戶的 namespace，少抓一些；誰是租戶由 conf.d 的宣告決定，
      # regex 只要涵蓋每個宣告租戶的 namespace（依你的命名規則調整）
      - source_labels: [__meta_kubernetes_namespace]
        action: keep
        regex: "db-.+"                    # ← 調整為涵蓋你所有租戶 namespace 的模式
      # 平台元件交給步驟 2 的 platform-components：裝在 tenant namespace 的平台 chart
      # 若也被這裡抓到，job 會變成 tenant-exporters，平台告警就找不到它
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
      # 每個 pod 只留 annotation 指定的那個 port（annotation 要寫 pod 實際監聽的 port）
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      # ★ 核心：將 namespace 名稱注入為 tenant 標籤
      - source_labels: [__meta_kubernetes_namespace]
        target_label: tenant
      # #4763：租戶 exporter 所在的 namespace（diagnose 依此找 Pod；tenant 改寫過時仍正確）
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
      # 標出來自哪個 Service、哪個 pod；instance 維持 Prometheus 給的 <pod IP>:<port>，不要覆寫
      - source_labels: [__meta_kubernetes_service_name]
        target_label: service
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

> **前置條件（逐 pod scrape）**：Prometheus 需 ≥ 2.42（scrape 設定用到 `keepequal`，rule pack 用到 `keep_firing_for`），其 ServiceAccount 需要 `discovery.k8s.io` 的 `endpointslices` list／watch 權限（缺了 service discovery 會是空的，`TenantExporterJobAbsent` 會響）。Service 的 `prometheus.io/port` 要寫 **pod 實際監聽的 port**；沒寫這個 annotation 的 Service 不會被抓。`instance` 是 `<pod IP>:<port>`，舊設定以 `instance=<namespace>` 寫的 silence 或 dashboard 要改用 `tenant`。

**方案 B — 以自訂 Label 作為 tenant 名稱**（適用於多個 tenant 共用 namespace 的架構）

```yaml
relabel_configs:
  # 從 Service 的 K8s label 讀取 tenant 名稱
  - source_labels: [__meta_kubernetes_service_label_tenant]
    target_label: tenant
```

> **⚠️ 重要**：`tenant` 標籤的值必須與 `threshold-exporter` ConfigMap 中的 tenant 名稱完全一致（例如 `db-a`、`db-b`）。請用 `scaffold_tenant.py` 產生的名稱作為基準。

> **叢集身分 `da_cluster`**：出貨的規則逐（租戶，叢集）計算（[ADR-401](../adr/401-multi-cluster-deployment.md)）。在這台 Prometheus 的 `global.external_labels` 設一行即可，抓取 job 不必寫（唯一的例外在這段最後：中央 Prometheus 自己也直接抓租戶 exporter 時）：
>
> ```yaml
> global:
>   external_labels:
>     da_cluster: cluster-a   # 這個叢集的 ID；單一叢集也要設，值固定即可
> ```
>
> prometheus-operator 寫在 Prometheus CR 的 `spec.externalLabels`。Prometheus 會把 external label 加在送往 Alertmanager 的告警、`/federate` 與 remote write 上，所以告警與中央 Prometheus 都分得出叢集。上線後用 `da-tools byo-check prometheus --prometheus <url>`（或 `da-tools federation-check edge --prometheus <url>`）檢查這一行有沒有設：兩者都讀實際那台 Prometheus 載入的設定，`external_labels.da_cluster` 沒有值就失敗。租戶若要逐叢集宣告預期的 exporter（`_expected_exporters: [mariadb@cluster-a, mariadb@cluster-b]`），`@` 後面寫的就是這個值；逐叢集的缺席判定在收了各叢集資料的中央 Prometheus 上才成立（[ADR-401](../adr/401-multi-cluster-deployment.md) 的已知限制）。中央 Prometheus 若**同時**自己直接抓租戶 exporter，`global.external_labels.da_cluster` 不會加在它本地抓到的序列上（external label 只在資料送出去時才加），要在那個抓取 job 上自己寫 `da_cluster`（`static_configs` 的 `labels` 或 `relabel_configs`）；否則那份沒有 `da_cluster` 的存在序列會讓該租戶這一種所宣告的每個叢集都算存在，缺席的叢集不會告警。只經 federation 收資料的部署不用改，沿用邊緣叢集的 external label。

### 驗證

```bash
# 確認指標帶有 tenant 標籤
curl -s 'http://<your-prometheus>:9090/api/v1/query?query=up{tenant!=""}' \
  | jq '.data.result[] | {tenant: .metric.tenant, instance: .metric.instance}'
```

**✅ 通過條件**：每個 tenant 的指標都帶有正確的 `tenant` 標籤值。若無結果，檢查 target 發現與 relabel_configs。

### 進階：彈性 Tenant-Namespace 映射

上述方案 A 假設 1:1（一個 namespace = 一個 tenant）。平台也支援其他映射模式：

- **N:1（多 Namespace → 一個 Tenant）**：例如 `db-a-read` 和 `db-a-write` 統一為 `db-a`。使用 regex 擷取 tenant 前綴：
  ```yaml
  - source_labels: [__meta_kubernetes_namespace]
    target_label: tenant
    regex: "(db-[^-]+).*"
    replacement: "$1"
  ```

- **共享 Namespace（一個 Namespace → 多個 Tenant，各有自己的 exporter）**：使用方案 B 的 Service label/annotation 區分 tenant。
- **一個資料庫實例 → 多個 Tenant（1:N）**：目前不支援，規劃中（[#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)）。在那之前於抓取時自己寫 `metric_relabel_configs`，見 [ADR-402](../adr/402-tenant-mapping-topologies.md)。

**關鍵約束**：無論映射方式如何，`tenant` 標籤值必須與 `threshold-exporter` ConfigMap 中的 tenant key 精確匹配。詳見[設計文件 §2.3](../design/config-driven.md#23-tenant-namespace-映射模式-tenant-namespace-mapping)與 [ADR-402](../adr/402-tenant-mapping-topologies.md)。

---

## 步驟 2：抓取 threshold-exporter

### 目標

讓你的 Prometheus 知道去哪裡讀取動態閾值指標（`user_threshold` 系列）。

### 設定

在你的 `prometheus.yml` 中新增一個 scrape job：

```yaml
scrape_configs:
  # ... 你現有的 jobs ...

  # ★ 平台元件（threshold-exporter 等）：依 chart 給 Service 的平台 label 探索，
  # 不列 namespace，chart 裝在哪個 namespace（helm -n）都找得到。
  - job_name: "platform-components"
    scrape_interval: 15s
    kubernetes_sd_configs:
      - role: endpointslice              # 每個 pod 一個 target，停掉的那個才會讀到 up 0
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: keep
        regex: "platform"
      # 每個 pod 只留 annotation 指定的那個 port
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      # ⛔ job 取自 Service 名：平台告警選 up{job="threshold-exporter"}，看的是最終的 job 標籤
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
      # 平台告警以 namespace 分組與配對，和 ServiceMonitor 寫的一樣
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
```

> **不要用 Service 位址靜態抓**：`static_configs` 寫 `threshold-exporter.monitoring.svc…:8080` 只有一個 target，每次抓取落在 Service 挑到的那一個副本。掛掉的副本讀不到 `up 0`，`ThresholdExporterTooFewReplicas`（`up == 1` 的副本數少於 2）對健康的兩個副本也會一直響。上面的 job 每個 pod 一個 target；兩個副本吐出的閾值相同，規則會把它們聚合掉。

> **前置條件**：與步驟 1 相同，Prometheus ≥ 2.42，ServiceAccount 需要 `endpointslices` 的 list／watch 權限。

> **誰能貼平台標籤**：上面的 job 收任何 namespace 帶 `dynamic-alerting.io/scrape: platform` 的 Service，並相信它送出的 `tenant`。能貼這個標籤的人，就能替任何租戶送出閾值與維護狀態。租戶能建立或修改 Service 的叢集，請套用選用的准入政策：這種 Service 只能放在標為平台的 namespace。需要 Kubernetes 1.30 以上；先貼 namespace 標籤再套用，否則那些平台 chart 的安裝與升級會被拒。
>
> ```bash
> # 1. 列出現有帶這個標籤的 Service：每一個都應該是平台 chart 的。不是的先刪掉，政策不會移除既有的
> #    （Prometheus 把標籤鍵裡的符號都讀成 `_`，所以寫法相近的鍵也要列）
> kubectl get svc -A -o json | jq -r '.items[]
>   | select(any((.metadata.labels // {}) | to_entries[]; .value == "platform"
>       and (.key | gsub("[^a-zA-Z0-9]"; "_")) == "dynamic_alerting_io_scrape"))
>   | "\(.metadata.namespace)/\(.metadata.name)"'
> # 2. 上面列出的每個平台 namespace 都標為平台
> kubectl label namespace monitoring dynamic-alerting.io/platform=true
> # 3. 套用政策（repo 內的檔案）
> kubectl apply -f k8s/admission/platform-scrape-label.yaml
> # 4. 再跑一次步驟 1：套用前才貼上標籤的 Service 不會被移除
> ```
>
> 這道限制成立的前提：租戶不能建立 namespace、不能改 namespace 的標籤，也不能改這份政策與它的 Binding（[跨租戶 ConfigMap 硬化基線](../cross-tenant-configmap-hardening.md) §2.1 第二條）。平台 chart 不要裝在租戶的 namespace：標為平台之後，那個租戶就不受限。

> **NetworkPolicy**：chart 預設替 exporter 建 NetworkPolicy，入站**只限 metrics port、不限來源**（`networkPolicy.allowExternal: true`）——chart 無從得知你的 Prometheus 帶什麼 pod label，猜錯會讓 scrape 靜默斷掉。要把入站收到只放 Prometheus，設 `networkPolicy.allowExternal: false`，並填 `networkPolicy.prometheusNamespace`（它所在的 namespace）與 `networkPolicy.prometheusPodLabels`（它 pod 上的 label）；兩者都不可為空，否則 chart 拒絕 render。

### 驗證

```bash
# 確認 target 狀態為 UP 且閾值指標可查詢
curl -s 'http://<your-prometheus>:9090/api/v1/query?query=up{job="threshold-exporter"}' \
  | jq '.data.result[] | {instance: .metric.instance, up: .value[1]}'

curl -s 'http://<your-prometheus>:9090/api/v1/query?query=user_threshold{component="mysql", metric="connection_usage_percent"}' \
  | jq '.data.result[] | {tenant: .metric.tenant, value: .value[1]}'
```

**✅ 通過條件**：`up{job="threshold-exporter"}` 每個副本一筆（預設 2 筆，`instance` 各不相同），值都是 `1`；`user_threshold` 指標可正常查詢。只有一筆時，多半還在以 Service 位址抓。

---

## 步驟 3：掛載黃金規則包 (Rule Packs)

### 目標

將預寫好的 Recording Rule + Alert Rule 載入你的 Prometheus，實現動態閾值比對。

### 可用的規則包

<!-- BYO_RULEPACK_TABLE_START -->
| ConfigMap 名稱 | 內容 | 規則數 |
|----------------|------|--------|
| `prometheus-rules-mariadb` | `mariadb-recording.yml`, `mariadb-alert.yml` | 19R + 24A |
| `prometheus-rules-kubernetes` | `kubernetes-recording.yml`, `kubernetes-alert.yml` | 58R + 28A |
| `prometheus-rules-redis` | `redis-recording.yml`, `redis-alert.yml` | 17R + 20A |
| `prometheus-rules-mongodb` | `mongodb-recording.yml`, `mongodb-alert.yml` | 11R + 13A |
| `prometheus-rules-elasticsearch` | `elasticsearch-recording.yml`, `elasticsearch-alert.yml` | 16R + 17A |
| `prometheus-rules-oracle` | `oracle-recording.yml`, `oracle-alert.yml` | 15R + 13A |
| `prometheus-rules-db2` | `db2-recording.yml`, `db2-alert.yml` | 18R + 13A |
| `prometheus-rules-clickhouse` | `clickhouse-recording.yml`, `clickhouse-alert.yml` | 20R + 15A |
| `prometheus-rules-postgresql` | `postgresql-recording.yml`, `postgresql-alert.yml` | 15R + 18A |
| `prometheus-rules-kafka` | `kafka-recording.yml`, `kafka-alert.yml` | 12R + 8A |
| `prometheus-rules-rabbitmq` | `rabbitmq-recording.yml`, `rabbitmq-alert.yml` | 16R + 13A |
| `prometheus-rules-jvm` | `jvm-recording.yml`, `jvm-alert.yml` | 12R + 10A |
| `prometheus-rules-nginx` | `nginx-recording.yml`, `nginx-alert.yml` | 9R + 9A |
| `prometheus-rules-blackbox` | `blackbox-recording.yml`, `blackbox-alert.yml` | 8R + 6A |
| `prometheus-rules-platform` | `platform-alert.yml` | 1R + 68A |
| `prometheus-rules-liveness` | `liveness-alert.yml` | 1R + 7A |
| `prometheus-rules-operational` | `operational-alert.yml` | 0R + 4A |
<!-- BYO_RULEPACK_TABLE_END -->

> ℹ️ 這張表由 `scripts/tools/dx/generate_byo_rulepack_table.py` 從 `k8s/03-monitoring/deployment-prometheus.yaml` 的 projected volume（ConfigMap 名與檔名）與 Rule Pack 來源 YAML（規則數）產生，**請勿手改**——改了會被 `byo-rulepack-table-check` hook 擋下。新增 Rule Pack 時把它掛進 projected volume，這裡就會自己長出來。

> **你只需掛載與你環境相關的規則包。** 例如只用 MariaDB 和 Redis，就只掛這兩個。未使用的規則包即使掛載，因無對應 metric，evaluation 成本近乎零——但選擇性掛載可保持配置清晰。

### Configuration: Direct ConfigMap Mounting

將規則包 ConfigMap 掛載到 Prometheus Pod，並在設定中宣告讀取路徑。

**Step 3a — 修改 Prometheus Deployment/StatefulSet**

在你的 Prometheus 的 `volumes` 區段加入 Projected Volume（或個別 Volume）：

```yaml
# Projected Volume（推薦：所有規則包合併到單一掛載點）
volumes:
  - name: dynamic-alert-rules
    projected:
      sources:
        - configMap:
            name: prometheus-rules-mariadb
            optional: true                     # ← 規則包不存在時不影響 Prometheus 啟動
            items:
              - key: mariadb-recording.yml
                path: mariadb-recording.yml
              - key: mariadb-alert.yml
                path: mariadb-alert.yml
        - configMap:
            name: prometheus-rules-redis
            optional: true
            items:
              - key: redis-recording.yml
                path: redis-recording.yml
              - key: redis-alert.yml
                path: redis-alert.yml
        # ... 依需求加入其他規則包（kubernetes, mongodb, elasticsearch, platform）
```

在 Prometheus container 的 `volumeMounts` 加入：

```yaml
volumeMounts:
  - name: dynamic-alert-rules
    mountPath: /etc/prometheus/rules/dynamic-alerts
    readOnly: true
```

**Step 3b — 修改 prometheus.yml**

在 `rule_files` 中宣告新的規則目錄：

```yaml
rule_files:
  - "/etc/prometheus/rules/*.yml"                    # 你現有的規則（不要動）
  - "/etc/prometheus/rules/dynamic-alerts/*.yml"     # ★ 新增：動態閾值規則包
```

**Step 3c — 觸發 Prometheus 重新載入**

```bash
# 方法一：透過 lifecycle API（需啟用 --web.enable-lifecycle）
curl -X POST http://<your-prometheus>:9090/-/reload

# 方法二：送 SIGHUP
kill -HUP $(pidof prometheus)
```

### 驗證

```bash
# 確認規則已載入且無評估錯誤
curl -s 'http://<your-prometheus>:9090/api/v1/rules' \
  | jq '[.data.groups[].rules[] | select(.lastError != "")] | length'
# 預期：0（無錯誤）
```

**✅ 通過條件**：規則群組全部載入、無評估錯誤、recording rule 正常產出歸一化指標。

---

## 端到端驗證 Checklist

完成上述三個步驟後，使用自動化驗證工具一鍵執行端到端檢查：

```bash
# 自動化驗證（推薦）
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090

# JSON 輸出（適合 CI）
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090 --json
```

工具自動檢查：叢集身分（`external_labels.da_cluster`）→ tenant 標籤注入 → threshold-exporter scrape → user_threshold metrics → Rule Pack 載入 → recording rules 輸出 → 向量匹配 → MariaDB 的 `max_connections`。所有項目均通過後顯示 `PASS`。

第一項 `cluster_identity` 讀這台 Prometheus 實際載入的設定（`/api/v1/status/config`）：`global.external_labels.da_cluster` 有值就通過並顯示那個值；沒有值就失敗（結束碼 `1`），訊息寫出要加在哪裡，單一叢集也一樣（見步驟 1 的「叢集身分」）。設定讀不到（端點錯誤、回應格式不對、回來的內容不是 Prometheus 的設定）時這一項同樣列為失敗，訊息寫的是「讀不到」而不是「沒設」，結束碼是 `2`。指到查詢層（例如 Thanos Querier、VictoriaMetrics）時，那個端點沒有 `/api/v1/status/config`（回 HTTP 404），這一項列為 skip、不影響結束碼，訊息請你改用 `da-tools federation-check edge --prometheus <url>` 逐一檢查它後面的每台 Prometheus；這個行為沒有對真的 Thanos／VictoriaMetrics 量過。

設定讀得到時，緊接著的 `external_labels_tenant` 檢查同一份 external labels 裡**沒有** `tenant`：Prometheus 會把 external label 加在每一則送往 Alertmanager 的告警上，`tenant` 寫在這裡會讓每一則平台告警都帶上 tenant，租戶觸發的 inhibit 就可能把它們靜音。有值就失敗（結束碼 `1`），訊息點名那個值；租戶序列上的 `tenant` 由抓取寫入，不需要 external label（[#4434](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4434)）。`federation-check edge` 以 `edge_external_tenant` 做同一個判定，`onboard-platform` 在 Phase 3 讀到時印一行 `WARN`、結束碼不變。

再下一項 `reserved_series` 檢查同一份設定裡每個會寫 `tenant` 的抓取 job（以及名為 `tenant-exporters` 的 job）有沒有丟掉平台專用的序列名稱（步驟 1 的說明）。你自己的 `keep` 白名單若已擋掉這些名稱也算通過；只看單獨以 `__name__` 比對的 `keep`／`drop` 步驟。由 `labelmap`、`file_sd` 或 exporter 自己帶進來的 `tenant` 看不到，那種 job 要自己確認。`metrics_path` 結尾是 `/federate` 或 `/probe` 的 job，以及以 node 探索的 job，不判斷。沒擋就失敗（結束碼 `1`），訊息列出 job 與要加的設定。`federation-check edge` 以 `edge_reserved_series` 做同一個判定（[#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)）。

最後一項只在有 `mysql_global_status_threads_connected` 時檢查（沒有就 skip）：MariaDB 連線使用率是 `threads_connected ÷ max_connections`，分母 `mysql_global_variables_max_connections` 來自 mysqld_exporter 的 `global_variables` collector（預設開啟，`--collect.global_variables`）。缺這個指標或讀到 0 的 instance 會從比值裡消失，它的 `MariaDBHighConnections`／`Critical` 永遠不會響，所以這項列為 warn 並點名 collector。

> **手動驗證**：若需逐步手動確認，核心驗證為向量匹配測試：
> ```bash
> curl -s 'http://<prometheus>:9090/api/v1/query?query=tenant%3Amysql_connection_usage%3Apercent%20-%20on(tenant)%20tenant%3Aalert_threshold%3Amysql_connection_usage_percent' \
>   | jq '.data.result[] | {tenant: .metric.tenant, diff: .value[1]}'
> # 結果為空 → tenant 標籤不匹配，回頭檢查步驟 1
> ```

---

## Quick Verification with da-tools CLI

除了上述 `byo-check` 自動化驗證外，`da-tools` 提供更多診斷工具：

```bash
export PROM=http://prometheus.monitoring.svc.cluster.local:9090

# 確認特定 alert 的狀態
da-tools check-alert MariaDBHighConnections db-a

# 觀測現有指標，取得閾值建議
da-tools baseline --tenant db-a --duration 300

# 租戶健康檢查（exporter 狀態 + 運營模式）
da-tools diagnose db-a

# 一站式配置驗證（YAML + schema + routes + custom rules）
da-tools validate-config --config-dir /data/conf.d
```

> **提示**：`da-tools` 不需要 clone 整個專案，只需 `docker pull ghcr.io/vencil/da-tools:v2.9.0` 即可使用。

---

## 進階：磁碟填滿告警（Disk-Fill Recipes，需 CSI）

讓租戶自助宣告「磁碟快滿」告警——對 PVC 的 `kubelet_volume_stats_*` 指標跑 forecast（預測幾小時後填滿）或 ratio（使用率超標）recipe。這是**可選**能力，且有一個**硬前提**——請先讀完前提再決定是否啟用。

### 前提：叢集需有實作 NodeGetVolumeStats 的 CSI driver

`kubelet_volume_stats_*` 由 kubelet 透過 CSI 的 `NodeGetVolumeStats` 取得——**沒有，就完全沒有這組指標**，磁碟 recipe 會編譯成功但在叢集裡**永遠不會觸發**（fail-silent）。

- ❌ kind 預設的 `local-path`（hostPath）**不**實作 → 零 volume-stats。
- ✅ 雲商 CSI（EBS / PD / Azure Disk…）或 `csi-driver-host-path` 等有實作 → 正常吐指標。
- **如何確認**：查你的 Prometheus，若 `kubelet_volume_stats_available_bytes` 查不到**任何** series，代表你的儲存後端沒有 kubelet MetricsProvider。若想在配置 scrape 前就確認叢集能力，可參考內部 spike [`tests/manual/disk-stats-spike/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/tests/manual/disk-stats-spike)（部署一個 PVC + pod、直接驗 kubelet 是否吐 volume-stats）。

> **為何只支援 1:1 tenant 歸屬**（disk / PVC / node 等基礎設施指標不支援 N:1）：見 [ADR-402 租戶映射拓撲](../adr/402-tenant-mapping-topologies.md)。

### 步驟 A：抓取 kubelet volume-stats

volume-stats 原生帶 `namespace` 與 `persistentvolumeclaim`，不帶 `tenant`。新增一個抓 kubelet 主 `/metrics` 端點的 scrape job，保留租戶 namespace 的序列即可。**不要**把 `namespace` 寫成 `tenant`：平台的規則與 recipe 從 `namespace` 推出租戶（一個 namespace 對一個租戶），kube-state-metrics 的指標也是這樣讀。抓取時另寫 `tenant` 會讓租戶自訂規則選不到這些序列，`byo-check` 會提出警告。kubelet 指標的 `namespace` 是**原生 metric label**，所以 keep 寫在 `metric_relabel_configs`：

```yaml
scrape_configs:
  # ★ kubelet volume-stats（per-PVC 磁碟容量）— 需 CSI NodeGetVolumeStats
  - job_name: "kubelet-volume-stats"
    scheme: https
    tls_config:
      ca_file: /var/run/secrets/kubernetes.io/serviceaccount/ca.crt
      insecure_skip_verify: true
    bearer_token_file: /var/run/secrets/kubernetes.io/serviceaccount/token
    kubernetes_sd_configs:
      - role: node
    relabel_configs:
      # 經 apiserver node-proxy 抓 kubelet /metrics（避開直連 kubelet 的 TLS 問題）
      - target_label: __address__
        replacement: kubernetes.default.svc:443
      - source_labels: [__meta_kubernetes_node_name]
        regex: (.+)
        target_label: __metrics_path__
        replacement: /api/v1/nodes/${1}/proxy/metrics
    metric_relabel_configs:
      # 先篩掉非租戶 namespace 的 volume-stats（與步驟 1 同慣例；只是預先篩選，
      # 規則包只判定 conf.d 宣告的租戶，被這裡濾掉的宣告租戶由 CustomRecipeDiskInert 指出）
      - source_labels: [namespace]
        action: keep
        regex: "db-.+"                     # ← 改成涵蓋你叢集所有租戶 namespace 的模式！
      - source_labels: [__name__]
        action: keep
        regex: "kubelet_volume_stats_.*"
```

> 平台自帶的 reference 部署已含這個 job；完整可運行版本見 [`k8s/03-monitoring/configmap-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-prometheus.yaml) 的 `kubelet-volume-stats`。此 job 需 `nodes/proxy` RBAC（與既有的 kubelet-cadvisor job 相同）。非 CSI 叢集套了也**無害**——`metric_relabel_configs` 的 keep 會 drop 到 0 series。

### 步驟 B：租戶宣告磁碟 recipe

在租戶 conf.d 的 `_custom_alerts` 宣告（forecast ratio 模式，預測 PVC 在 horizon 內填滿）：

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: forecast
        name: disk_will_fill
        metric: kubelet_volume_stats_available_bytes
        capacity_metric: kubelet_volume_stats_capacity_bytes
        op: "<"
        horizon: 4h                        # 預測未來 4 小時
        threshold: "0.15:warning"          # 可用比例將跌破 15%
        for: 30m                           # 預測需持續 30m（濾掉瞬時斜率翻轉）
        group_by: [persistentvolumeclaim]  # 逐 PVC 評估（小卷快滿不被大空卷掩蓋）
```

完整範例（threshold / rate / ratio / p99 / absence / `==` 等所有 recipe）見 [`recipes/examples/conf.d/shop-a.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/examples/conf.d/shop-a.yaml)；recipe 語法、各模式語義與安全採用指引（含 dead-exporter 盲點）見 [Custom Rule Governance](../custom-rule-governance.md)。改完用 [`da-tools compile-custom-alerts --config-dir <你的 conf.d> --out <規則包>`](../cli-reference.md#compile-custom-alerts) 重編規則包，再交給 Prometheus 載入（`make custom-alerts-compile` 只編本 repo 自己的 conf.d）。

### 步驟 C：驗證

```bash
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090
```

`byo-check` 的磁碟 recipe 步驟會檢查：**宣告了磁碟 recipe 且有 Running pod 的租戶，是否真的從自己的 namespace 收到 volume-stats**。未到貨時會報出待查方向：CSI 與 scrape job。

**✅ 通過條件**：磁碟 recipe 步驟為 `pass`（尚未有租戶宣告磁碟 recipe 時為 `skip`）。

### 出問題時：`CustomRecipeDiskInert` 告警

即使略過上面的 byo-check，平台仍有 runtime 安全網：當租戶**宣告了磁碟 recipe、有 Running pod、但歸屬後的 volume-stats 缺席**時，`CustomRecipeDiskInert` 會觸發，並依序提示三個最常見原因：

1. 工作負載未掛載持久化磁碟（最常見；例如 Pod 為純無狀態服務、PVC 卡在 `Pending`、或 StatefulSet 漏寫 `volumeClaimTemplates`）→ 查該租戶的部署架構；
2. 缺 kubelet volume-stats scrape job，或它沒保留租戶的 namespace（步驟 A 漏做）；
3. CSI 未實作 NodeGetVolumeStats（前提不滿足）。

同一個租戶跑在好幾個叢集時，這條告警逐叢集判定（[ADR-401](../adr/401-multi-cluster-deployment.md)「多叢集同租戶」）：在收了各叢集資料的 Prometheus 上，租戶有 Running pod 卻沒有 volume-stats 的每個叢集各發一則，告警的 `da_cluster` 與 annotation 指出是哪一個；「沒有 volume-stats」指 `kubelet_volume_stats_available_bytes` 與 `kubelet_volume_stats_capacity_bytes` 兩者缺任何一個，只確認其中一個有資料不夠；別的叢集有 volume-stats 不會讓它不響。上面三個原因要在那個叢集查。

> **能力界線（誠實）**：volume-stats 反映租戶視角的**邏輯**配額。底層 thin-provisioning 的實體爆盤（`volume_stats` 仍顯示有空間、實際 I/O 已凍結）不在此告警範圍內，應由平台 SRE 以 `node_filesystem_*` / CSI controller 指標（基礎設施視角）防禦。

---

## 進階：磁碟 IOPS / 吞吐告警（Per-Container Disk I/O Recipes）

讓租戶對「磁碟 I/O 暴衝」設告警——抓 runaway query、backup storm 等異常 I/O。用 `rate` recipe 跑 `container_fs_*`（reads/writes 的 ops 或 bytes）。

> **⚠ 先讀懂界線（誠實）**：這個信號**比容量（disk-fill）弱、且有環境依賴**，請先確認它對你的環境有效再依賴：
> - **per-CONTAINER，非 per-PVC**：`container_fs_*` 來自 cAdvisor 的 cgroup blkio，**對不到特定 PVC**（[cAdvisor #3588](https://github.com/google/cadvisor/issues/3588)）。多 PVC 的 Pod 切不開，只能看容器總和。
> - **網路儲存看不到**：cgroup blkio 只記 block-layer I/O。**NFS / EFS / Azure Files 等網路儲存走 network stack、繞過 blkio → `container_fs` 永遠是 0**（[cAdvisor #1702](https://github.com/google/cadvisor/issues/1702)）。這類環境**無法**用此告警（byo-check 會明說）。
> - **不是 saturation**：raw IOPS/吞吐 ≠「磁碟飽和」（那是 node 級 %util / latency，屬平台 SRE，租戶側拆不出來）。把它當**相對於 baseline 的異常**信號用（`da-tools baseline` 取建議閾值），別當絕對 SLA。

### 步驟 A：抓取 container_fs

平台 reference 的 `kubelet-cadvisor` job 已把 `container_fs_{reads,writes}_total` + `_bytes_total` 納入 keep，並 drop `container=""`/`"POD"`（防 pod-root 重複計）；不寫 `tenant`，理由同磁碟填滿的步驟 A——完整版本見 [`k8s/03-monitoring/configmap-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-prometheus.yaml) 的 `kubelet-cadvisor` job。BYO 自建 Prometheus 請比照（緊 keep + container drop；別用寬 `container_fs_.*`，device label 會炸 cardinality）。同一 keep 也需含 `container_cpu_cfs_throttled_periods_total` + `container_cpu_cfs_periods_total`（CFS 掐頸告警 `PodContainerCPUThrottled` 的資料來源；僅設 cpu limit 的容器會發出，cardinality 為 cpu-usage 序列的子集，#944）。

### 步驟 B：租戶宣告 IOPS recipe

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: rate
        name: disk_write_iops_high
        metric: container_fs_writes_total      # ops/秒；要看吞吐改 _bytes_total
        op: ">"
        window: 5m
        threshold: "500:warning"               # ★ 用 da-tools baseline 取值，別憑空填
        selectors:
          container: "mariadb"                 # ★ 強烈建議 pin 到 DB 容器（避開 sidecar 噪音）
```

> recipe 聚合到 tenant 層（`sum by(tenant, …) (rate(...))`）、收掉 device/pod；`selectors.container` pin 到你的 DB 容器，只看它的 I/O。

### 步驟 C：Fidelity Gate（上線前必做）

container_fs 對你的環境**是否真的看得到** I/O，只有實證能答。上線此告警**前**：

```bash
# 1) 跑代表性負載（你的真實 workload，或 sysbench/pgbench）
# 2) 期間用 byo-check 確認 container_fs 跟著動：
da-tools byo-check prometheus --prometheus http://<your-prometheus>:9090
#   step5_disk_iops_recipe_prereq:
#     pass → container_fs 對宣告租戶有到貨 = 信號 high-fidelity，可安心啟用
#     fail → 沒到貨（沒 scrape、或儲存 blkio-bypass）→ 此環境不能用，別依賴
```

**✅ 通過條件**：`byo-check` 的 `step5` 為 `pass`，且負載期間 `rate(container_fs_reads_total{namespace="<you>"}[5m])` 或 `..._writes_total` **任一**有非零合理值（讀多寫少的 workload 看 reads 即可——與 gate 的 reads-OR-writes 一致）。**fail / 兩者全 0 就誠實別開**——一個量不到東西的 I/O 告警，比沒有更危險。

> **基礎設施變更後重跑**：cgroup 版本（v1→v2 遷移）或 storage driver 換掉時，底層 blkio 統計機制會改變——重跑這道 fidelity gate 即自動重新驗證 container_fs 在新環境仍 high-fidelity，無需信任任何靜態假設。

### 出問題時：byo-check step5 報 fail

依序查：(1) `container_fs_*` 是否在 cadvisor scrape keep 內、租戶的 namespace 是否被保留（步驟 A）；(2) 你的儲存是否走網路（NFS/EFS）而**繞過 cgroup blkio**——這類 container_fs 結構上就是 0，請改由平台 SRE 用 node 級 `node_disk_*` 監控；(3) 租戶 workload 是否真的有在寫磁碟（負載期間 baseline 應為非零）。

> **node 級 saturation 屬平台 SRE**：真正的「磁碟飽和」（%util、await/latency）是 node/device 級、無法 per-tenant 拆解，由平台 SRE 用 `node_disk_*` 監控——不在此租戶 recipe 範圍（同 disk-fill 的 thin-provisioning 界線）。

---

## 進階：端點探測（blackbox_exporter）

`prometheus-rules-blackbox` 規則包看的是「從外面連得到嗎」：端點探測失敗、憑證快到期、回應變慢。它需要你自己部署的 [blackbox_exporter](https://github.com/prometheus/blackbox_exporter)，以及一個把端點交給它探測的 job。設計與取捨見 [ADR-111](../adr/111-endpoint-probes.md)。

### 步驟 A：加上探測 job

```yaml
scrape_configs:
  - job_name: "tenant-probes"
    metrics_path: /probe
    params:
      module: [http_2xx]              # blackbox.yml 裡的模組名稱
    scrape_interval: 30s              # 不要超過 60 秒：規則看最近 5 分鐘的成功比例
    scrape_timeout: 10s
    static_configs:
      - targets: ["https://shop.example.com/healthz"]
        labels:
          tenant: db-a                # ★ 這個端點屬於哪個租戶
    relabel_configs:
      # 端點變成 /probe?target=…，並寫進 instance
      - source_labels: [__address__]
        target_label: __param_target
      - source_labels: [__param_target]
        target_label: instance
      # 實際連線的對象是 blackbox_exporter，改成你的位址
      - target_label: __address__
        replacement: "blackbox-exporter.monitoring:9115"
      # ⛔ 規則只讀 job="tenant-exporters" 的探測
      - target_label: job
        replacement: tenant-exporters
```

- 每個端點一條 `targets`；同一個租戶的端點可以放在同一組。
- 同一個端點用多個模組或多個 blackbox_exporter 探測時，每個 job 各加一個能區分的標籤（例如 `module`），否則結果會寫進同一條序列。任一個失敗就算這個端點失敗。
- 端點清單由管理 Prometheus 設定的人維護，不要讓租戶自己填 `target`：blackbox_exporter 會去連它收到的任何位址，包含叢集內部的服務。也不要把它的 `/probe` 對外公開。
- 會驗證憑證的模組（預設）才測得出「憑證無效」。內部 CA 簽的憑證，在模組的 `tls_config.ca_file` 指定那個 CA。

用 Prometheus Operator 時，改用 `Probe` 資源，見 [Prometheus Operator 整合](operator-prometheus-integration.md)。

### 步驟 B：租戶宣告並設定門檻

```yaml
tenants:
  db-a:
    _expected_exporters: [blackbox]          # 探測整個停掉時告警；已有其他種類就加在同一個列表
    blackbox_cert_expiry_days: "21"          # 選填，預設 14 天；憑證效期只有幾天時要調低
    blackbox_probe_duration_seconds: "2"     # 沒有預設值；不寫就沒有慢探測告警
```

### 步驟 C：驗證

```bash
# 每個端點一列，值是 1
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=probe_success{job="tenant-exporters"}' | jq '.data.result[] | {tenant: .metric.tenant, endpoint: .metric.instance, value: .value[1]}'
```

探測失敗時，用同一個模組手動打一次，`debug=true` 會列出每一步：`curl -G 'http://<blackbox_exporter>:9115/probe' -d module=http_2xx -d debug=true --data-urlencode 'target=https://shop.example.com/healthz'`。

## 進階：與 Thanos / VictoriaMetrics 整合

本平台的規則包只用標準 PromQL，可以直接載入 Thanos Ruler 與 vmalert。VictoriaMetrics 的評估結果在少數情況與 Prometheus 不同（已登記的差異見 [VictoriaMetrics 整合指南](victoriametrics-integration.md) §3.1、§3.2）：

**Thanos**：規則包可載入 Thanos Ruler。確保 Thanos Querier 能同時查詢到 tenant 指標和 `threshold-exporter` 指標（兩個 StoreAPI 都要註冊）。

**VictoriaMetrics**：使用 vmalert 載入規則包。閾值指標透過 VMAgent 的 `scrape_configs` 抓取（設定方式與原生 Prometheus 相同）。

---

## Prometheus Operator Integration

> 使用 Prometheus Operator (kube-prometheus-stack)？請參閱 [Prometheus Operator 整合手冊](prometheus-operator-integration.md)，包含完整的 CRD 產出工具、驗證流程與 GitOps 整合指引。

---

## 常見問題

**Q: 整合後，我需要重啟 Prometheus 嗎？**
A: 不需要。如果你啟用了 `--web.enable-lifecycle`，`curl -X POST /-/reload` 即可熱載入。ConfigMap 的變更也會由 Kubelet 自動同步到 Pod 的掛載路徑（通常延遲 1–2 分鐘）。

**Q: 我可以只掛載部分規則包嗎？**
A: 可以，你只需加入你需要的；選用的規則包設 `optional: true`，未掛載不會影響 Prometheus。liveness、operational、platform 三個是必載的，請一律掛上且不設 `optional`：少了它們，Silent Mode 與租戶 exporter 存活告警會無聲消失。

**Q: kube-state-metrics 與 cAdvisor 抓了整個叢集，要先限縮到租戶的 namespace 嗎？**
A: 判定結果一樣，差別在查詢成本。Kubernetes 規則包只取租戶的 namespace，但 Prometheus 要先讀出全部序列才能篩。以 50 個租戶、每 Pod 兩個容器、單機量測，整包錄製規則評估一輪（預設每 15 秒一次）的時間是：只抓租戶 0.04 秒；多 1,000 個其他 Pod 0.26 秒；5,000 個 1.7 秒；10,000 個 3.5 秒。其他 Pod 有數千個時，建議在抓取端只留租戶的 namespace。沒有 `namespace` 標籤的序列（`kube_node_*` 等）要保留：規則包用它們當 CPU 分母與判斷節點狀態，單純以 `keep` 比對 `namespace` 會把它們一起丟掉。

**Q: 我現有的 alerting rule 會衝突嗎？**
A: 不會。動態閾值規則包使用獨立的指標命名空間（`user_threshold`、`user_state_filter`、`tenant:*` recording rules），不會與你現有的規則衝突。但建議在 Shadow Monitoring 階段（參考 [Shadow Monitoring SOP](../shadow-monitoring-sop.md)）雙軌並行一段時間再切換。

**Q: threshold-exporter 需要部署在我的叢集裡嗎？**
A: 是的。`threshold-exporter` 需要存取 tenant ConfigMap，因此必須部署在同一叢集，預設裝在 `monitoring` namespace；chart 的資源跟著 `helm -n` 走，平台的 Prometheus 依 Service 的 `dynamic-alerting.io/scrape: platform` label 探索，不限 namespace。它是一個輕量的 Go binary，HA ×2 副本，資源消耗極低（< 50MB RSS）。

**Q: 如果我用的是 Thanos 多叢集架構怎麼辦？**
A: `threshold-exporter` 部署在資料叢集內（靠近 tenant ConfigMap）。Thanos Sidecar 會自動將閾值指標上傳到 Object Store。規則包載入到 Thanos Ruler，它會透過 Thanos Querier 進行跨叢集的向量匹配。

## 相關資源

| 資源 | 相關性 |
|------|--------|
| ["Bring Your Own Prometheus (BYOP) — Existing Monitoring Infrastructure Integration Guide"] | ⭐⭐⭐ |
| ["BYO Alertmanager 整合指南"](./byo-alertmanager-integration.md) | ⭐⭐⭐ |
| ["Threshold Exporter API Reference"](../api/README.md) | ⭐⭐ |
| ["性能基準 (Performance Benchmarks)"](../benchmarks.md) | ⭐⭐ |
| ["da-tools CLI Reference"](../cli-reference.md) | ⭐⭐ |
| ["Grafana Dashboard 導覽"](../grafana-dashboards.md) | ⭐⭐ |
| ["驗證場景與平台行為"](../scenarios/verified-scenarios.md) | ⭐⭐ |
| ["Shadow Monitoring SRE SOP"](../shadow-monitoring-sop.md) | ⭐⭐ |
