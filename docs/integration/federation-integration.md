---
title: "多個叢集：集中管理告警"
tags: [federation, multi-cluster]
audience: [platform-engineer]
lang: zh
---
# 多個叢集：集中管理告警

> **Language / 語言：** **中文 (Current)** | [English](./federation-integration.en.md)

你有好幾個 Kubernetes 叢集，各有自己的 Prometheus，想用同一份閾值與路由管理全部的告警。做法是：每個**邊緣叢集**照舊抓自己的指標，再送到一個**中央叢集**；threshold-exporter、告警規則與 Alertmanager 都只在中央。

```mermaid
graph LR
    subgraph Edge["邊緣叢集 ×N"]
        DB["資料庫 exporter"] --> EP["Prometheus"]
    end
    subgraph Central["中央叢集"]
        TE["threshold-exporter"] --> CP["Prometheus<br/>規則包"]
        CP --> AM["Alertmanager"]
    end
    EP -->|"帶 tenant 的序列"| CP
    CP -->|"租戶清單"| EP
```

只有一個叢集的話，看[接上你自己的 Prometheus](byo-prometheus-integration.md)。要讓**租戶把自己的指標拉出去**，看[租戶取回自己的指標與日誌](tenant-federation.md)，那是相反方向的另一個功能。

## 選一種做法

兩種做法的告警都在中央發出，差別是錄製規則（先把原始指標整理成規則要用的數值）在哪裡算：

| | 中央評估（建議） | 邊緣評估 |
|---|---|---|
| 錄製規則在哪算 | 中央；只有 Kubernetes 規則包在邊緣算 | 全部在邊緣 |
| 要部署規則的地方 | 中央，加上每個邊緣一個檔案 | 中央與每個邊緣，更新時要照順序 |
| 適合 | 大多數情況 | 中央 Prometheus 算不動，或自訂告警要讀 `kube_*` |

先用中央評估，之後可以[換成邊緣評估](#從中央評估換成邊緣評估)。架構上的取捨見 [ADR-401](../adr/401-multi-cluster-deployment.md)。

## 步驟 1：設定每個邊緣叢集

邊緣不需要 threshold-exporter。在每個邊緣的 Prometheus：

**1. 設叢集名稱。** 每個叢集一個，不能重複，兩個標籤填同一個值：

```yaml
global:
  external_labels:
    cluster: "edge-asia-1"
    da_cluster: "edge-asia-1"   # 規則依這個標籤分叢集計算
```

⛔ 不要在這裡寫 `tenant`，它會讓平台告警看起來像某個租戶的。

**2. 抓租戶的 exporter。** 照[接上你自己的 Prometheus 的步驟 1](byo-prometheus-integration.md#步驟-1抓租戶的-exporter)。

**3. 抓 Kubernetes 指標。** 要用 CPU、記憶體、Pod 狀態這類告警時才需要，照[同一頁的說明](byo-prometheus-integration.md#kubernetes-指標)。

## 步驟 2：設定中央叢集

照[接上你自己的 Prometheus](byo-prometheus-integration.md) 做：設叢集名稱、步驟 2（抓 threshold-exporter）、步驟 3（載入規則包）。所有租戶的設定都放在中央的 `conf.d`，不分叢集。

`kubernetes` 規則包先不要掛，等[步驟 4](#步驟-4把-kubernetes-規則包拆到邊緣)。

## 步驟 3：把資料送到中央

兩種方式選一種。邊緣叢集不多、中央連得到邊緣，用聯邦抓取；邊緣很多、網路不穩，或只能由邊緣往外連，用 remote write。

⛔ Prometheus 的 `/federate` 與 remote write 接收端預設都沒有驗證身分。跨公網時要加上 TLS 與驗證，或走 VPN。

### 方式一：中央來拉（聯邦抓取）

中央的 Prometheus 為每個邊緣加一個 job：

```yaml
scrape_configs:
  - job_name: "federation-edge-asia-1"
    honor_labels: true                 # 保留邊緣送來的 tenant、da_cluster
    metrics_path: "/federate"
    params:
      "match[]":
        # 帶 tenant 的序列；排除的六個名稱只能由中央自己產生
        - '{tenant!="", __name__!~"da_partition_owner|da_tenant_namespace|tenant:exporter_namespace:info|tenant_metadata_info|user_state_filter|user_threshold"}'
        # 租戶 namespace 的容器與磁碟序列：只有自訂告警會讀，沒用到可以拿掉
        - '{__name__=~"(container|kubelet)_.+", namespace=~"shop|payments|db-a"}'   # ← 換成你的租戶 namespace
    static_configs:
      - targets: ["prometheus-edge-asia-1.example.com:9090"]
    scrape_interval: 30s
    scrape_timeout: 25s
```

用 kube-prometheus-stack 時，把這個 job 放進 `prometheus.prometheusSpec.additionalScrapeConfigs`。

**資料會晚到。** 新的值最多晚一個 `scrape_interval`。邊緣上**消失**的序列更久：中央最多再看到它約 5 分鐘，所以靠它解除的告警會晚約 5 分鐘解除，「沒有資料」這類告警也會晚這麼久才響。需要更即時就用 remote write。

⛔ 不要為了縮短這 5 分鐘打開 `track_timestamps_staleness`。打開後，只要有一次抓取失敗，那個邊緣正在響的告警就會解除（設了 `keep_firing_for` 的除外），恢復後再重新計時。Prometheus 2.48 以前也不認得這個設定，會拒絕載入整份設定檔。

**替抓取失敗設告警。** 中央抓不到某個邊緣時，約 5 分鐘後那個叢集的資料就會消失。在中央載入這條規則：

```yaml
groups:
  - name: federation-scrape
    rules:
      - alert: FederationEdgeUnreachable
        expr: up{job=~"federation-edge-.+"} == 0
        for: 2m
        labels:
          severity: critical
          alert_source: platform
        annotations:
          summary: "中央抓不到 {{ $labels.job }}（{{ $labels.instance }}），那個叢集的告警不可信"
```

### 方式二：邊緣來送（remote write）

中央的 Prometheus 加啟動參數 `--web.enable-remote-write-receiver`，每個邊緣加：

```yaml
remote_write:
  - url: "https://central-prometheus.example.com/api/v1/write"
    write_relabel_configs:
      # 送出的內容與方式一相同
      - source_labels: [tenant, __name__, namespace]
        regex: ".+;.*;.*|;(container|kubelet)_.+;(shop|payments|db-a)"   # ← 換成你的租戶 namespace
        action: keep
      - source_labels: [__name__]
        regex: "da_partition_owner|da_tenant_namespace|tenant:exporter_namespace:info|tenant_metadata_info|user_state_filter|user_threshold"
        action: drop
    tls_config:
      cert_file: /etc/certs/client.crt
      key_file: /etc/certs/client.key
```

兩種方式都不送 kube-state-metrics 的 `kube_*`，因為數量太多。所以讀 `kube_*` 的自訂告警在中央評估時不會響。

## 步驟 4：把 Kubernetes 規則包拆到邊緣

Kubernetes 告警要讀 `kube_*`，而這些序列不送中央，所以它的錄製規則要在邊緣算。⛔ 整包掛在中央的話，CPU、記憶體、重啟這些告警都不會響，每個租戶還會收到一條 `PodStateMetricsMissing`。

**1. 拆成兩份。** 目錄裡只放這一個規則包：

```bash
mkdir k8s-pack && cp rule-packs/rule-pack-kubernetes.yaml k8s-pack/
da-tools rule-pack-split --rule-packs-dir k8s-pack/ --output-dir k8s-split/
```

**2. 載入。** 每個邊緣與中央都建立同名的 ConfigMap，再掛到 Prometheus（[掛法](byo-prometheus-integration.md#步驟-3載入規則包)）。鍵名要寫成 `.yml`，那一頁的 `rule_files` 只讀這個副檔名：

```bash
# 在每個邊緣叢集
kubectl create configmap prometheus-rules-kubernetes -n monitoring --dry-run=client -o yaml \
  --from-file=kubernetes.yml=k8s-split/edge-rules/rule-pack-kubernetes.yaml | kubectl apply -f -
# 在中央叢集
kubectl create configmap prometheus-rules-kubernetes -n monitoring --dry-run=client -o yaml \
  --from-file=kubernetes.yml=k8s-split/central-rules/rule-pack-kubernetes.yaml | kubectl apply -f -
```

**3. 讓邊緣知道有哪些租戶。** 這些規則只計算 `conf.d` 宣告的租戶，而這份清單在中央，所以每個邊緣要從中央拉：

```yaml
scrape_configs:
  - job_name: "federation-central-inputs"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        - '{__name__=~"da_tenant_namespace|tenant_metadata_info"}'
    static_configs:
      - targets: ["prometheus-central.example.com:9090"]
    scrape_interval: 30s
    scrape_timeout: 25s
```

少了這個 job，那個叢集的 Kubernetes 告警都不會響；中央會以 `KubernetesTenantScopeMissing` 指出是哪個叢集。

在 `namespace_tenants:` 把 namespace 改給別的租戶時，邊緣的 Prometheus 會保留舊對照約 5 分鐘，之後才換過去，不用處理。換過去時會怎樣，依步驟 3 的做法而不同：

- **聯邦抓取**：中央也會保留舊結果約 5 分鐘，所以改完後約 10 分鐘內，原租戶仍會收到那個 namespace 的 Kubernetes 告警，與新租戶重疊。
- **remote write**：沒有重疊。那個 namespace 引起的告警，原租戶的當下就停，新租戶的要重新等滿 `for:` 才響（CPU、記憶體是 2 分鐘），這段時間兩邊都收不到，請挑沒有事故的時段改。CPU、記憶體告警依租戶、叢集與 Pod 的版本分組：同一組裡，原租戶別的 namespace 也超標時不會停，新租戶本來就在響時也不必重等。

## 驗證

依序跑，前一步過了再跑下一步：

```bash
# 每個邊緣：叢集名稱、tenant 標籤、/federate
da-tools federation-check edge --prometheus http://edge-asia:9090

# 中央：收到邊緣的資料、錄製規則有結果、告警規則已載入
da-tools federation-check central --prometheus http://central:9090

# 全部一起，並確認每個邊緣都載入了拆出來的規則、也拉到了租戶清單
da-tools federation-check e2e --prometheus http://central:9090 \
  --edge-urls http://edge-asia:9090,http://edge-europe:9090 \
  --edge-rules k8s-split/edge-rules/
```

⛔ 結束碼 0 還不夠，`warn` 不會讓它失敗，每一項都要看過。它也不會逐台確認資料有沒有到中央，只要有一台送到就算通過，所以要在中央查：

```promql
count by(da_cluster) ({tenant!="", da_cluster!=""})
```

每個邊緣的名稱都要出現，少了哪個，就是那台沒送到。最後挑一個租戶看結果：

```bash
da-tools diagnose <租戶> --prometheus http://central:9090
```

### 讓邊緣失聯時有告警

⛔ 一個邊緣整個停掉或送不出資料時，那個叢集正在響的告警約 5 分鐘後會自己解除，看起來像恢復正常。要收到通知，請在 `conf.d` 根目錄的 `_defaults.yaml` 列出全部叢集，名稱填各台的 `da_cluster`，並讓中央載入平台規則包（`rule-pack-platform.yaml`）：

```yaml
clusters: [edge-asia-1, edge-europe-1]
```

- **`ExpectedClusterAbsent`（critical）**：列出的叢集沒有任何租戶 exporter 的資料送到中央，失聯後 5–10 分鐘響，直到叢集恢復，或從清單拿掉為止。
- **`ClusterUndeclared`（warning）**：有租戶 exporter 的資料送到、卻沒列在清單裡的叢集；只送其他指標的不算。沒寫 `clusters:` 時兩條都不會響。

用聯邦抓取時，再載入[方式一](#方式一中央來拉聯邦抓取)的 `FederationEdgeUnreachable`：中央抓不到邊緣約 2 分鐘就響，比較快，但看不出「抓得到，卻沒有租戶 exporter 資料」。用 remote write 時，那條規則不會響，要靠上面這份清單。

列叢集時要注意：

- 沒有租戶 exporter 的叢集不要列，否則會一直響。
- 中央自己也抓租戶 exporter 時，那個 job 要加上中央自己的 `da_cluster`，才能把中央列進來。
- exporter 還抓得到目標、只是全部掛掉（`up` 是 0）時不響；那由租戶的宣告負責。

清單只看整個叢集。要在某個叢集少了某一種 exporter 時收到通知，租戶要用 `種類@叢集` 宣告：

```yaml
tenants:
  shop:
    _expected_exporters: [mariadb@edge-asia-1]
```

這樣 `TenantExporterAbsent` 會響並帶上叢集名稱。只寫 `mariadb` 時，租戶在其他叢集還有同種的 exporter 就不會響。中央自己也抓這個租戶的同種 exporter、而那個 job 沒加 `da_cluster` 時，也不會響。寫法見[宣告有哪些 exporter](../design/tenant-reserved-keys.md#宣告有哪些-exporter)。

## 邊緣評估

全部規則包的錄製規則都在邊緣算，中央只留閾值比對與告警。中央的規則仍要讀一部分原始序列（例如 exporter 是否存活），所以送到中央的資料不會因此變少。

### 拆分

```bash
# 有自訂告警時，先編譯進同一個目錄
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml

da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/
```

- `edge-rules/`：部署到每個邊緣。
- `central-rules/`：部署到中央，取代原本的規則包。
- `validation-report.json`：拆分結果與檢查。中央要用的結果邊緣沒有算時，結束碼是 1。

平台規則包（`rule-pack-platform.yaml`）不拆，照原樣留在中央。要輸出 PrometheusRule 等選項見 [CLI 參考](../cli-reference.md#rule-pack-split)。

### 邊緣要從中央拉的序列

有些錄製規則要用只有中央才有的資料。邊緣載入哪個規則包，就要把對應的序列加進步驟 4 的 `federation-central-inputs`：

| 規則包 | 序列 | 沒拉的後果 |
|---|---|---|
| kubernetes | `da_tenant_namespace`、`tenant_metadata_info` | 那個叢集的 Kubernetes 告警都不會響；只缺前者時，`namespace_tenants:` 的宣告在那個叢集不生效 |
| 自訂告警 | `user_threshold`、`user_state_filter` | 自訂告警不會響；只缺 `user_state_filter` 時，維護中的租戶仍會收到。`absence` 不受影響 |
| oracle、db2 | `da_partition_owner` | 已交給別的租戶的 tablespace 仍算在擁有者頭上。沒人用 `_partition_owners` 就沒有影響 |

全部都用到時：

```yaml
      "match[]":
        - '{__name__=~"da_partition_owner|da_tenant_namespace|tenant:exporter_namespace:info|tenant_metadata_info|user_state_filter|user_threshold"}'
```

- 你的規則包實際需要哪些，`rule-pack-split` 會印在 `NOTE` 開頭的行。
- 整個序列都要拉，不要用 `tenant=~` 只拉一部分。`federation-check e2e` 會比對兩邊的租戶，少了就判失敗。
- 中央的 threshold-exporter 短暫重啟沒有影響。停超過 5 分鐘，每個邊緣的租戶清單都會清空，中央會響 `ThresholdExporterAbsent`。

### 自訂告警的 `absence`

`absence` 問的是「這個租戶在任何一個叢集有沒有資料」，只有中央看得到全部，所以由中央判定，邊緣只回報自己有沒有。

- ⛔ 每次重新編譯自訂告警，**先更新全部邊緣，再更新中央**。中央先換，所有租戶都會誤報。
- 拆分時出現 `absence` 的 `WARN`，表示規則是舊版 da-tools 編譯的，要先重新編譯。
- 邊緣與中央斷線超過約 5 分鐘，只在那個叢集執行的租戶就會收到告警，不論 `window` 設多長。

### 從中央評估換成邊緣評估

邊緣可以一台一台準備，中央則一次切換。中央還在自己算的時候，若也收到邊緣算好的同名結果，同一條告警會響兩次，所以要先擋住。

請先完成[步驟 4](#步驟-4把-kubernetes-規則包拆到邊緣)，並挑沒有事故、也沒有人在改 `_partition_owners` 的時段切換。

1. **擋住邊緣的結果。** 列出邊緣將算出的名稱（Kubernetes 的除外，那些已經在用）：

    ```bash
    ls split-output/edge-rules/*.yaml | grep -v kubernetes | xargs grep -h 'record:' \
      | awk '{print $NF}' | sort -u | paste -sd'|' -
    ```

    把輸出加進步驟 3 排除的名稱：聯邦抓取加在中央第一條 `match[]` 的 `__name__!~`，remote write 加在每個邊緣 `action: drop` 的 `regex`。
2. **逐台更新邊緣。** 載入 `edge-rules/`，並拉齊上面表格的序列。這段時間告警仍由中央原本的規則判定。
3. **確認每台都好了。** 每個邊緣的 `edge_rules_loaded` 與 `edge_central_inputs` 都要是 pass：

    ```bash
    da-tools federation-check e2e --prometheus http://central:9090 \
      --edge-urls http://edge-asia:9090,http://edge-europe:9090 \
      --edge-rules split-output/edge-rules/
    ```

4. **切換中央。**
    - 聯邦抓取：在同一次變更裡，把規則包換成 `central-rules/`，並把 `match[]` 改回步驟 3 的樣子。
    - remote write：先逐台拿掉第 1 步加的名稱，確認資料到齊（見下方）再換中央的規則包。這段時間同一條告警可能響兩次。順序不能反過來，否則還沒送結果的叢集沒有告警。

remote write 確認到齊的方法：第一個查詢在中央跑，每個 `cluster` 的數字要和那台邊緣自己跑第二個查詢的結果相同。

```promql
count by(cluster) (count by(cluster, tenant, __name__) ({__name__=~".+:.+", __name__!~"tenant:container_loop(_unmuted)?:by_container", tenant!="", cluster!=""}))
```

```promql
count(count by(tenant, __name__) ({__name__=~".+:.+", tenant!=""}))
```

切換時，正在響的告警會先解除，再等一次 `for:` 才重新響（多久見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)）。要退回時，把中央的規則包與第 1 步的排除**一起**換回。

## 出問題時

| 症狀 | 原因與處理 |
|---|---|
| `federation-check edge` 失敗 | 連不上、沒設 `da_cluster`、`external_labels` 裡寫了 `tenant`，或抓租戶 exporter 的 job 少了 `metric_relabel_configs` |
| `edge` 出現 `edge_tenant_label` 警告 | 沒抓到租戶的 exporter，見步驟 1 |
| `federation-check central` 失敗 | `match[]` 或 `write_relabel_configs` 擋掉了資料，或沒抓到 threshold-exporter |
| `edge_rules_loaded` 失敗 | 規則檔沒載入。先看副檔名是否符合 `rule_files` |
| 每個租戶都響 `PodStateMetricsMissing` | 中央掛了整包 Kubernetes 規則，見步驟 4 |
| 響 `KubernetesTenantScopeMissing` | 那個叢集沒從中央拉租戶清單，或沒載入 `edge-rules/` 的規則，見步驟 4 |
| 響 `KubernetesTenantScopeStale` | 那個叢集的 namespace 對照與 conf.d 不同，多半是沒從中央拉 `da_tenant_namespace`，見步驟 4 |
| 響 `ExpectedClusterAbsent`，或某個叢集的告警全部解除但問題還在 | 那個邊緣可能停了或送不出資料，見[讓邊緣失聯時有告警](#讓邊緣失聯時有告警) |
| 同一條告警響兩次 | 中央和邊緣算了同一個規則包 |
| 檢查都通過但沒收到告警 | 租戶在靜音或維護中，或路由沒設好：`da-tools diagnose <租戶>` |
| 中央 Prometheus 記憶體一直增加 | 序列數隨叢集增加。看 `prometheus_tsdb_head_series`，並確認只送了帶 `tenant` 的序列 |
