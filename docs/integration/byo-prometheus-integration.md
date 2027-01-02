---
title: "接上你自己的 Prometheus"
tags: [integration, prometheus, byop]
audience: [platform-engineer, sre]
lang: zh
---
# 接上你自己的 Prometheus

> **Language / 語言：** **中文 (Current)** | [English](./byo-prometheus-integration.en.md)

你已經有 Prometheus，不必換掉。加兩個抓取 job、掛上規則包，就能用平台的動態閾值。現有的規則與 dashboard 大多不用改；只有用 `job` 或 `instance` 篩選資料庫 exporter 的要改（見步驟 1）。

用 Prometheus Operator（kube-prometheus-stack）的話，改看 [Prometheus Operator 整合](prometheus-operator-integration.md)。

## 開始之前

- **Prometheus ≥ 2.42**，它的 ServiceAccount 能 list、watch `discovery.k8s.io` 的 `endpointslices`。少了這個權限，會找不到任何抓取對象。
- **threshold-exporter 已裝在同一個叢集**，見 [chart 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.md)。
- 能執行 `da-tools`，見 [Docker 用法](../cli-reference.md#怎麼執行)。

指令裡的 `localhost:9090` 換成你的 Prometheus 位址，或先 port-forward。

⛔ **先設叢集名稱。** 規則會分叢集計算，只有一個叢集也要設：

```yaml
global:
  external_labels:
    da_cluster: cluster-a   # 這個叢集的 ID；單一叢集也要設，值固定即可
```

這個標籤會跟著告警與跨叢集的資料送出去。中央 Prometheus 若也自己抓租戶的 exporter，要另外處理，見[多叢集的租戶](../design/multi-cluster-tenants.md)。

## 步驟 1：抓租戶的 exporter

💡 **不想手寫抓取設定**：一個 namespace 一個租戶、Prometheus 2.43 以上時，步驟 3 的 chart 會一併產生步驟 1、2 的兩個 job。看完下面的對照表，先照步驟 2 的[限制誰能貼平台標籤](#限制誰能貼平台標籤)做完，再做步驟 3，裝好後回來跑這兩步的確認指令。

規則用 `tenant` 標籤把「現在的數值」和「這個租戶的閾值」配成一對。資料庫的 exporter 本身沒有這個標籤，要在抓取時加上。⛔ 標籤對不上時沒有任何錯誤訊息，告警就是不會響。

先決定 `tenant` 從哪裡來。它的值必須和 `conf.d` 裡的租戶名稱完全相同：

| 你的情況 | 做法 |
|---|---|
| 一個 namespace 一個租戶（建議） | 照抄下面的 job |
| 多個 namespace 屬於同一個租戶 | 改掉寫 `tenant` 的那一步，見[其他對應方式](#其他對應方式) |
| 多個租戶共用 namespace，各有自己的 exporter | 同上 |
| 一個資料庫給多個租戶用 | 照抄下面的 job，再宣告分區歸屬，見[其他對應方式](#其他對應方式) |

```yaml
scrape_configs:
  # ⛔ 這個 job 會寫 tenant，所以名稱必須是 tenant-exporters：規則不採信別的 job 寫的
  # tenant，取別的名字，健康的租戶也會被 TenantExporterAbsent 當成缺席而 page。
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
        regex: "shop|payments|db-a"        # ← 換成你的租戶 namespace，名稱不限
      # 平台元件交給步驟 2 的 platform-components：裝在 tenant namespace 的平台 chart
      # 若也被這裡抓到，job 會變成 tenant-exporters，平台告警就找不到它
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
      # 每個 pod 只留 annotation 指定的那個 port（annotation 要寫 pod 實際監聽的 port）
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      # metrics 不在 /metrics 時，讀 annotation 寫的路徑
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_path]
        action: replace
        target_label: __metrics_path__
        regex: (.+)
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

照抄時只改 namespace 的 `regex`：列出你的租戶 namespace，用 `|` 隔開，新增租戶時要補上。namespace 叫什麼都可以，但這個範例把 namespace 的名稱當成租戶 ID，所以 **`conf.d` 的租戶 ID 要和它同名**，例如 namespace 是 `shop`，租戶 ID 就寫 `shop`（要對到不同名稱，見[其他對應方式](#其他對應方式)）。哪些算租戶由 `conf.d` 決定，這一行只用來避免把其他服務當成租戶抓進來。其他部分有這些原因：

- **job 名稱**一定要是 `tenant-exporters`：規則只採信這個 job 寫的 `tenant`。已經有別的 job 在抓、序列上有 `namespace` 而沒有 `tenant` 的，可以照舊，不必換成這一個：規則會依 `conf.d` 的 `namespace_tenants:`（沒宣告就是同名的租戶）認出租戶。`namespace` 要由那個 job 的 `relabel_configs` 寫上，也不要開 `honor_labels`，否則 exporter 可以自稱在別人的 namespace。同一台 exporter 被兩個 job 都抓時，兩邊的 `instance` 要相同，否則會算兩次。這要 v2027.1.0 以上的 threshold-exporter。
- **`namespace`、`pod` 那幾步**照原樣放在最後，`da-tools diagnose` 靠它們找 Pod。
- **`metric_relabel_configs`** 丟掉與平台同名的序列。少了它，租戶可以自己送出閾值或維護狀態，影響別的租戶。每個抓租戶 exporter 的 job 都要有。
- kube-state-metrics 與平台元件要用別的 job 抓，不要放進這裡。

exporter 的 Service 要有兩個 annotation：`prometheus.io/scrape: "true"`，以及 `prometheus.io/port`，值是 **Pod 實際監聽的 port**。沒寫 port 就不會被抓。

⚠️ 換成這個 job 後，`job` 都是 `tenant-exporters`，`instance` 是 `<Pod IP>:<port>`。用舊的 `job` 或 `instance` 篩選的規則、靜音與 dashboard 會查不到資料，要改用 `tenant`。

確認每個租戶都有一列、`up` 是 `1`：

```bash
curl -s http://localhost:9090/api/v1/query --data-urlencode 'query=up{job="tenant-exporters"}' \
  | jq '.data.result[] | {tenant: .metric.tenant, instance: .metric.instance, up: .value[1]}'
```

租戶還要在 `conf.d` 用 `_expected_exporters` 寫明自己有哪些 exporter（例如 `[mariadb]`）。沒寫的話，exporter 整個消失時不會告警，租戶也會收到 `TenantExporterUndeclared`。

### 其他對應方式

**多個 namespace 屬於同一個租戶**：例如 `shop-read` 與 `shop-write` 都算 `shop`。保留寫 `tenant` 的那一步，在它後面加上這一步；名稱不符合的 namespace 照舊用自己的名稱：

```yaml
- source_labels: [__meta_kubernetes_namespace]
  target_label: tenant
  regex: "(.+)-(?:read|write)"        # ← 換成你的後綴
  replacement: "$1"
```

**多個租戶共用 namespace**：在各個 Service 加上 `tenant` 標籤，把寫 `tenant` 的那一步換成：

```yaml
- source_labels: [__meta_kubernetes_service_label_tenant]
  target_label: tenant
- source_labels: [tenant]
  action: keep
  regex: .+
```

沒貼標籤的 Service 不會被抓。⚠️ 能改這個標籤的人，可以把自己的指標算到別的租戶頭上，要限制誰能改。

**一個資料庫給多個租戶用**：Oracle 與 DB2 的 tablespace 使用率可以用 `_partition_owners` 交給其他租戶，見 [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)。其他指標仍全部算在資料庫擁有者頭上。

⛔ 上面這幾種做法只對資料庫指標有效。CPU、記憶體、磁碟這類 Kubernetes 告警預設只看**與租戶 ID 同名的 namespace**。名稱不同時，在 `conf.d` 根目錄的 `_defaults.yaml` 寫出 namespace 屬於哪個租戶：

```yaml
namespace_tenants:
  shop-prod: shop
  shop-read: shop
```

- threshold-exporter 要用 v2.9.0 之後的版本；v2.9.0 與更早的版本不讀這份宣告，要先升級。
- 列到的租戶只看列出來的 namespace；與 ID 同名的那個也要的話，一起列進去。
- 只有這個檔案裡的宣告有效，寫在租戶檔不生效。
- 租戶在 `_custom_alerts` 寫的告警也讀這份宣告，但要用新版 da-tools 重新編譯規則包才生效。
- 租戶[自己寫的 PromQL 規則](../custom-rule-governance.md)讀磁碟、CPU 這類指標時，`da-tools lint` 要帶 `--config-dir`，才會照這份宣告檢查。
- 把 namespace 改給別的租戶時，先改掉或移除原租戶寫死那個 namespace 的 PromQL 規則並重新載入，再改宣告；已載入的規則不會跟著宣告變。
- 宣告完用 `da-tools byo-check prometheus` 確認：它會列出在自己的 namespace 裡沒有 Pod 的租戶。

原因與限制見 [ADR-402](../adr/402-tenant-mapping-topologies.md)。

## 步驟 2：抓 threshold-exporter

再加一個 job。它依 Service 上的平台標籤找對象，chart 裝在哪個 namespace 都找得到：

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

⛔ 不要用 `static_configs` 寫 Service 位址。那樣只有一個抓取對象，少掉一個副本時看不出來，副本數告警也會一直響。

確認每個副本一列（預設 2 列）、`up` 是 `1`，而且每個租戶都有閾值：

```bash
curl -s http://localhost:9090/api/v1/query --data-urlencode 'query=up{job="threshold-exporter"}' \
  | jq '.data.result[] | {instance: .metric.instance, up: .value[1]}'
curl -s http://localhost:9090/api/v1/query --data-urlencode 'query=count by(tenant) (user_threshold)' \
  | jq '.data.result[] | {tenant: .metric.tenant, thresholds: .value[1]}'
```

### 限制誰能貼平台標籤

這個 job 相信任何帶 `dynamic-alerting.io/scrape: platform` 的 Service。能貼這個標籤的人，就能替任何租戶送出閾值與維護狀態。

租戶能在叢集裡建立或修改 Service 的話，請套用准入政策（Kubernetes 1.30 以上）。它只准這種 Service 放在標為平台的 namespace。⚠️ 先標 namespace 再套用，否則平台的 chart 會裝不上：

```bash
# 1. 列出現有帶這個標籤的 Service：每一個都應該是平台 chart 的。不是的先刪掉，政策不會移除既有的
#    （Prometheus 把標籤鍵裡的符號都讀成 `_`，所以寫法相近的鍵也要列）
kubectl get svc -A -o json | jq -r '.items[]
  | select(any((.metadata.labels // {}) | to_entries[]; .value == "platform"
      and (.key | gsub("[^a-zA-Z0-9]"; "_")) == "dynamic_alerting_io_scrape"))
  | "\(.metadata.namespace)/\(.metadata.name)"'
# 2. 上面列出的每個平台 namespace 都標為平台
kubectl label namespace monitoring dynamic-alerting.io/platform=true
# 3. 套用政策（檔案在這個 repo 裡，先 clone）
kubectl apply -f k8s/admission/platform-scrape-label.yaml
# 4. 再跑一次步驟 1：套用前才貼上標籤的 Service 不會被移除
```

要讓它有效，租戶不能建立 namespace、不能改 namespace 的標籤，也不能改這份政策（見[不要給的權限](../cross-tenant-configmap-hardening.md#不要給的權限)）。平台 chart 也不要裝在租戶的 namespace。

### 限制誰能連 exporter

chart 建的 NetworkPolicy 預設只限 port、不限來源。只想放行你的 Prometheus，就設 `networkPolicy.allowExternal: false`，並填 `networkPolicy.prometheusNamespace` 與 `networkPolicy.prometheusPodLabels`，兩個都要填。

## 步驟 3：載入規則包

⚠️ 規則一載入就會開始送告警。Prometheus 若已接到你的 Alertmanager，先[接好 Alertmanager](byo-alertmanager-integration.md)，載入產生器產生的設定：`Watchdog` 永遠在響，`TenantSilentWarning` 與 `TenantSilentCritical` 是給靜音用的訊號，沒先接好會全部送到預設收件者。

**1. 安裝規則包 chart。** `-n` 填 Prometheus 所在的 namespace，因為 Pod 只能掛同一個 namespace 的 ConfigMap：

```bash
helm install rule-packs oci://ghcr.io/vencil/charts/rule-packs --version 0.0.0-dev -n monitoring \
  --set 'scrape.tenantNamespaces={shop,payments,db-a}'
```

- `--version` 填 [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 上比 v2.9.0 新的版號，更早的版本沒有這個 chart。也可以 clone 這個 repo，改用 `./helm/rule-packs`、不帶 `--version`。
- `scrape.tenantNamespaces` 列出租戶的 namespace，chart 才會產生抓取設定。已經照步驟 1、2 自己寫了，就不要帶這個參數，否則會抓兩份。
- 每個規則包是一個 ConfigMap。用不到的可以留著，沒有對應的 exporter 就不會告警。例外是 `kubernetes`：抓了 cAdvisor 卻沒抓 kube-state-metrics 時，`PodStateMetricsMissing` 會提醒你。要拿掉，見 [chart 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/rule-packs/README.md)。
- 以前用 `kubectl apply` 套用過同名的 ConfigMap，加 `--take-ownership`（Helm 3.17 以上）交給 chart 管。

裝完會印出下面第 2、3 步要貼的內容，已列好每個規則包，照貼即可。要再看一次，執行 `helm get notes rule-packs -n monitoring`。

**2. 掛到 Prometheus。** `platform`、`liveness`、`operational` 三個一定要掛，而且不要寫 `optional`：少了它們，靜音模式與「exporter 不見了」的告警會無聲消失。節錄：

```yaml
volumes:
  - name: dynamic-alerting
    projected:
      sources:
        # 必掛，不要寫 optional
        - configMap: {name: prometheus-rules-platform}
        - configMap: {name: prometheus-rules-liveness}
        - configMap: {name: prometheus-rules-operational}
        # 其他規則包
        - configMap: {name: prometheus-rules-mariadb, optional: true}
        - configMap: {name: prometheus-rules-redis, optional: true}
        # ...
  - name: dynamic-alerting-scrape          # 有設 scrape.tenantNamespaces 才有
    configMap: {name: prometheus-scrape-dynamic-alerting}
```

```yaml
volumeMounts:
  - name: dynamic-alerting
    mountPath: /etc/prometheus/rules/dynamic-alerts
    readOnly: true
  - name: dynamic-alerting-scrape          # 有設 scrape.tenantNamespaces 才加
    mountPath: /etc/prometheus/scrape/dynamic-alerts
    readOnly: true
```

**3. 讓 Prometheus 讀這些目錄。**

```yaml
rule_files:
  - "/etc/prometheus/rules/*.yml"                    # 你現有的規則
  - "/etc/prometheus/rules/dynamic-alerts/*.yml"     # 新增
scrape_config_files:                                 # 有設 scrape.tenantNamespaces 才加；Prometheus 2.43 以上
  - "/etc/prometheus/scrape/dynamic-alerts/*.yml"    # 新增
```

**4. 重新載入。**

```bash
curl -X POST http://localhost:9090/-/reload     # 要先啟用 --web.enable-lifecycle
```

沒啟用的話，對 Prometheus 的程序送 `SIGHUP`。第 2 步改了 Pod，Prometheus 會重啟一次；之後升級 chart 或 ConfigMap 有更新，等 1 到 2 分鐘同步到 Pod 再重新載入即可。

有些規則包還需要其他資料：

| 要用 | 還要做什麼 |
|---|---|
| `kubernetes` | 抓 kube-state-metrics 與 cAdvisor，見[Kubernetes 指標](#kubernetes-指標) |
| `blackbox`、磁碟告警 | 見[磁碟與端點告警](infrastructure-and-endpoint-alerts.md) |
| 租戶的自訂告警 | 另外掛 `prometheus-rules-custom-alerts`，見 [GitOps 部署](gitops-deployment.md) |

### Kubernetes 指標

可以參考 [`configmap-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/configmap-prometheus.yaml) 的兩個 job：

- **`monitoring-components`** 抓 kube-state-metrics。它只找 `monitoring` namespace，裝在別處要改。kube-state-metrics 要加參數 `--metric-labels-allowlist=pods=[app.kubernetes.io/version]`，依版本設定的閾值才會生效。
- **`kubelet-cadvisor`** 抓容器的 CPU、記憶體與磁碟讀寫。範例裡的 `db-.+` 是示範環境的名稱，照抄時換成你的租戶 namespace，或刪掉那一步（會多存其他 namespace 的資料）。漏掉的租戶會收到 `ContainerMetricsMissing`。Prometheus 的 ServiceAccount 需要 `nodes` 的 list、watch 與 `nodes/proxy` 的 get，寫法見 [`rbac-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/rbac-prometheus.yaml)。

⛔ 同一種指標只能由一個 job 抓。你若已經在抓 cAdvisor 或 kube-state-metrics，就沿用原本的，不要再加：抓兩份會讓 CPU、記憶體的使用率變成兩倍而誤告警。沿用時確認需要的指標有保留，而且沒有寫 `tenant`。

## 驗證

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
```

⛔ 只看到 `PASS` 還不夠，`⚠` 不會讓它失敗。逐項看過：

- 沒有 `✗`，每個 `⚠` 都查過原因。
- `step1_tenant_label` 要列出你的租戶。`⚠` 表示沒抓到租戶的 exporter，或有抓取對象沒帶 `tenant`。

各項檢查與結束碼見 [CLI 參考](../cli-reference.md#byo-check)。

再確認數值與閾值真的配對成功。以 MariaDB 為例，下面的查詢應該每個租戶一列；沒有結果，就是 `tenant` 對不上或沒抓到：

```bash
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=tenant:mysql_connection_usage:percent - on(tenant) group_left() tenant:alert_threshold:mysql_connection_usage_percent' \
  | jq '.data.result[] | {tenant: .metric.tenant, diff: .value[1]}'
```

舊的告警規則不會衝突，兩邊用的指標名稱不同。要換掉舊規則，先[並行比對再切換](../shadow-monitoring-sop.md)。

**下一步**：[接上你自己的 Alertmanager](byo-alertmanager-integration.md)，讓告警送到各租戶手上。

## 出問題時

| 症狀 | 原因與處理 |
|---|---|
| 步驟 1 查不到任何結果 | `endpointslices` 權限不足、namespace 的 `regex` 沒涵蓋，或 Service 少了 annotation |
| `cluster_identity` 失敗 | 沒設 `da_cluster`，見[開始之前](#開始之前) |
| `external_labels_tenant` 失敗 | `external_labels` 裡寫了 `tenant`，請刪掉。它會讓平台告警看起來像某個租戶的，而被靜音 |
| `reserved_series` 失敗 | 有抓租戶 exporter 的 job 少了步驟 1 的 `metric_relabel_configs` |
| `step3c_mysql_max_connections` 警告 | mysqld_exporter 沒送出 `max_connections`，連線使用率告警不會響。啟用 `--collect.global_variables` |
| `step6_infra_tenant_label` 警告 | 抓 cAdvisor 或 kubelet 的 job 寫了 `tenant`，請拿掉。這些序列只靠 `namespace` 認租戶 |
| `step8_tenant_namespace` 警告 | 列出的租戶在自己的 namespace 裡沒有 Pod，Kubernetes 告警不會響。自己的 namespace 是 `namespace_tenants:` 宣告的那些，沒宣告就是同名的，見[其他對應方式](#其他對應方式) |
| Prometheus Pod 起不來 | 三個必掛的 ConfigMap 有缺，或不在同一個 namespace |
| threshold-exporter 只有一列 | 還在用 Service 位址抓，見步驟 2 |
| 規則計算很慢 | 叢集裡有數千個非租戶的 Pod。cAdvisor 可以只留租戶的 namespace。kube-state-metrics 要留租戶**與平台元件**的 namespace（例如 `monitoring`），以及沒有 `namespace` 標籤的序列（例如 `kube_node_*`），否則平台自己的告警會失效 |

## 用 Thanos 或 VictoriaMetrics

規則包只用標準 PromQL。

- **Thanos**：把規則包載入 Thanos Ruler，並確認 Querier 同時查得到租戶指標與閾值。`byo-check` 對著 Querier 時讀不到叢集名稱而略過那一項，請用 `da-tools federation-check edge` 檢查後面的每台 Prometheus。
- **VictoriaMetrics**：抓取設定相同，規則用 vmalert 載入。參數、驗證方式，以及少數和 Prometheus 不同的結果，見 [接上 VictoriaMetrics](victoriametrics-integration.md)。

多個叢集各有 Prometheus 時，見[多個叢集：集中管理告警](federation-integration.md)。

## 規則包清單

「R」是錄製規則，「A」是告警規則。這張表由程式產生，請勿手改。

<!-- BYO_RULEPACK_TABLE_START -->
| ConfigMap 名稱 | 內容 | 規則數 |
|----------------|------|--------|
| `prometheus-rules-mariadb` | `mariadb-recording.yml`, `mariadb-alert.yml` | 19R + 25A |
| `prometheus-rules-kubernetes` | `kubernetes-recording.yml`, `kubernetes-alert.yml` | 58R + 31A |
| `prometheus-rules-redis` | `redis-recording.yml`, `redis-alert.yml` | 18R + 21A |
| `prometheus-rules-mongodb` | `mongodb-recording.yml`, `mongodb-alert.yml` | 11R + 15A |
| `prometheus-rules-elasticsearch` | `elasticsearch-recording.yml`, `elasticsearch-alert.yml` | 18R + 18A |
| `prometheus-rules-oracle` | `oracle-recording.yml`, `oracle-alert.yml` | 15R + 13A |
| `prometheus-rules-db2` | `db2-recording.yml`, `db2-alert.yml` | 18R + 13A |
| `prometheus-rules-clickhouse` | `clickhouse-recording.yml`, `clickhouse-alert.yml` | 20R + 15A |
| `prometheus-rules-postgresql` | `postgresql-recording.yml`, `postgresql-alert.yml` | 16R + 18A |
| `prometheus-rules-kafka` | `kafka-recording.yml`, `kafka-alert.yml` | 12R + 8A |
| `prometheus-rules-rabbitmq` | `rabbitmq-recording.yml`, `rabbitmq-alert.yml` | 16R + 14A |
| `prometheus-rules-jvm` | `jvm-recording.yml`, `jvm-alert.yml` | 12R + 10A |
| `prometheus-rules-nginx` | `nginx-recording.yml`, `nginx-alert.yml` | 9R + 9A |
| `prometheus-rules-blackbox` | `blackbox-recording.yml`, `blackbox-alert.yml` | 8R + 6A |
| `prometheus-rules-platform` | `platform-alert.yml` | 2R + 76A |
| `prometheus-rules-liveness` | `liveness-recording.yml`, `liveness-alert.yml` | 4R + 7A |
| `prometheus-rules-operational` | `operational-alert.yml` | 0R + 3A |
<!-- BYO_RULEPACK_TABLE_END -->
