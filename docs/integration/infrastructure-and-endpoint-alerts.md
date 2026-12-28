---
title: "磁碟與端點告警"
tags: [integration, prometheus, custom-alerts, blackbox]
audience: [platform-engineer, sre]
lang: zh
---
# 磁碟與端點告警

> **Language / 語言：** **中文 (Current)** | [English](./infrastructure-and-endpoint-alerts.en.md)

三種告警都是選用的，要先加抓取設定才會有資料。先照[接上你自己的 Prometheus](byo-prometheus-integration.md)接好，再挑需要的做：

| 想知道 | 需要 | 看 |
|---|---|---|
| 磁碟快滿了 | 會回報用量的 CSI driver | [磁碟快滿](#磁碟快滿) |
| 磁碟讀寫量異常 | 本機或區塊儲存（NFS 之類的網路儲存不行） | [磁碟讀寫異常](#磁碟讀寫異常) |
| 網址連不到、憑證快到期、回應變慢 | 自己部署的 blackbox_exporter | [端點探測](#端點探測) |

前兩種由租戶在 `_custom_alerts` 宣告。改完要重新編譯規則並載入，做法見 [GitOps 部署](gitops-deployment.md)；各種寫法見[自訂告警的常見寫法](custom-alert-patterns.md)。

前兩種還有這些前提：

- 已接好 [Kubernetes 指標](byo-prometheus-integration.md#kubernetes-指標)，並掛上 `kubernetes` 規則包。沒有它，磁碟告警失效時不會有人知道。
- 一個 namespace 只能屬於一個租戶。namespace 的名稱與租戶 ID 不同時，要先[宣告它屬於誰](byo-prometheus-integration.md#其他對應方式)。
- ⛔ 抓取時**不要**寫 `tenant`：平台從 `namespace` 認租戶，多寫會讓租戶自己寫的規則選不到資料。

## 磁碟快滿

### 前提：CSI driver 要回報用量

儲存不支援的話，告警永遠不會響。先加下面的 job，再查 Prometheus 有沒有 `kubelet_volume_stats_available_bytes`。查不到時，先確認 `up{job="kubelet-volume-stats"}` 是 `1`、`regex` 涵蓋你的 namespace；都沒問題才是儲存不支援：

- 支援：雲端廠商的 CSI（EBS、PD、Azure Disk 等）、`csi-driver-host-path`。
- 不支援：kind 預設的 `local-path`。

### 1. 抓用量

Prometheus 的 ServiceAccount 需要 `nodes` 的 list、watch 與 `nodes/proxy` 的 get，寫法見 [`rbac-prometheus.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/03-monitoring/rbac-prometheus.yaml)。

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
      # 先篩掉非租戶 namespace 的 volume-stats（只是預先篩選，
      # 規則包只判定 conf.d 宣告的租戶，被這裡濾掉的宣告租戶由 CustomRecipeDiskInert 指出）
      - source_labels: [namespace]
        action: keep
        regex: "shop|payments|db-a"        # ← 換成你的租戶 namespace，名稱不限
      - source_labels: [__name__]
        action: keep
        regex: "kubelet_volume_stats_.*"
```

### 2. 租戶宣告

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

### 3. 確認

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
```

`step4_disk_recipe_prereq` 是 `pass` 就好了；還沒有租戶宣告時是 `skip`。`warn` 多半是查不到租戶有 Pod 在跑，檢查 kube-state-metrics。

### 收到 `CustomRecipeDiskInert` 時

租戶宣告了磁碟告警、Pod 也在跑，但平台看不到它的磁碟資料。依序查：

1. **沒有掛磁碟**（最常見）：Pod 沒用 PVC、PVC 卡在 `Pending`，或 StatefulSet 漏寫 `volumeClaimTemplates`。
2. **沒抓到**：上面的 job 沒加，或 `regex` 沒涵蓋這個 namespace。
3. **儲存不支援**：見上面的前提。

`kubelet_volume_stats_available_bytes` 與 `kubelet_volume_stats_capacity_bytes` 缺任何一個都會響，兩個都要查。租戶跑在多個叢集時，看告警的 `da_cluster`，到那個叢集查。

⚠️ 這裡看到的是租戶申請的空間。儲存池超賣、實體空間用完時，數字仍然正常，要由平台團隊另外監控儲存系統。

## 磁碟讀寫異常

用來抓失控的查詢或備份造成的大量讀寫。先看它的限制：

- **看的是容器，不是磁碟**：一個 Pod 掛多顆磁碟時分不開（[cAdvisor #3588](https://github.com/google/cadvisor/issues/3588)）。
- **看不到網路儲存**：NFS、EFS、Azure Files 的數字永遠是 0（[cAdvisor #1702](https://github.com/google/cadvisor/issues/1702)）。
- **不代表磁碟已滿載**：那要看節點層級的指標，由平台團隊用 `node_disk_*` 監控。

### 1. 抓讀寫量

用的是 [Kubernetes 指標](byo-prometheus-integration.md#kubernetes-指標)的 `kubelet-cadvisor` job，接好了就不用再加。確認它的 `regex` 涵蓋你的 namespace；漏掉的租戶會收到 `ContainerMetricsMissing`。不要把保留的指標放寬成 `container_fs_.*`，序列數會暴增。

### 2. 租戶宣告

```yaml
tenants:
  db-a:
    _custom_alerts:
      - recipe: rate
        name: disk_write_iops_high
        metric: container_fs_writes_total      # ops/秒；要看吞吐改 _bytes_total
        op: ">"
        window: 5m
        threshold: "500:warning"               # ★ 先量平常的值再填
        selectors:
          container: "mariadb"                 # ★ 強烈建議 pin 到 DB 容器（避開 sidecar 噪音）
```

先在 Prometheus 查平常的數值，再決定閾值。告警逐叢集判斷，所以查詢也按叢集分開：

```promql
sum by (da_cluster) (rate(container_fs_writes_total{namespace="db-a", container="mariadb"}[5m]))
```

`container` 指定資料庫的容器，不要把 sidecar 算進來。

### 3. 用真的負載確認

⛔ 上線前一定要做：看不到讀寫的告警，比沒有告警更危險。跑一段有代表性的負載，同時檢查：

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
```

兩件事都成立才啟用：

- `step5_disk_iops_recipe_prereq` 是 `pass`。
- 負載期間，`rate(container_fs_reads_total{namespace="db-a"}[5m])` 或 `rate(container_fs_writes_total{namespace="db-a"}[5m])` 至少一個有合理的數值。

不成立時依序查：job 有沒有保留這些指標與這個 namespace、儲存是不是走網路、負載是不是真的有讀寫磁碟。更換 cgroup 版本或儲存 driver 後要重做一次。

## 端點探測

`prometheus-rules-blackbox` 規則包從外面看端點：連不到、憑證快到期、回應變慢。你要自己部署 [blackbox_exporter](https://github.com/prometheus/blackbox_exporter)，並掛上這個規則包。設計理由見 [ADR-111](../adr/111-endpoint-probes.md)。

### 1. 加上探測 job

用 Prometheus Operator 時改用 `Probe` 資源，見 [Prometheus Operator 整合](prometheus-operator-integration.md)。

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
      # 記下用的是哪個模組：多個模組探測同一個端點時，序列才不會混在一起
      - source_labels: [__param_module]
        target_label: module
      # 實際連線的對象是 blackbox_exporter，改成你的位址
      - target_label: __address__
        replacement: "blackbox-exporter.monitoring:9115"
      # ⛔ 規則只讀 job="tenant-exporters" 的探測
      - target_label: job
        replacement: tenant-exporters
```

- 一個端點一條 `targets`，同一個租戶的可以放在一起。
- ⛔ 端點清單由平台團隊維護，不要讓租戶自己填：blackbox_exporter 會去連它收到的任何位址，包含叢集內部的服務。也不要把它的 `/probe` 對外公開。
- 同一個端點可以用多個模組探測，任一個失敗就算這個端點失敗。用多台 blackbox_exporter 探測時，每個 job 要另外加一個能區分的標籤，否則結果會混進同一條序列。
- 憑證由內部 CA 簽發時，在模組的 `tls_config.ca_file` 指定那個 CA。關掉憑證驗證的模組測不出憑證無效。

### 2. 租戶宣告門檻

```yaml
tenants:
  db-a:
    _expected_exporters: [blackbox]          # 探測整個停掉時告警；已有其他種類就加在同一個列表
    blackbox_cert_expiry_days: "21"          # 選填，預設 14 天；憑證效期只有幾天時要調低
    blackbox_probe_duration_seconds: "2"     # 沒有預設值；不寫就沒有慢探測告警
```

### 3. 確認

每個端點一列，值是 `1`：

```bash
curl -s http://localhost:9090/api/v1/query \
  --data-urlencode 'query=probe_success{job="tenant-exporters"}' \
  | jq '.data.result[] | {tenant: .metric.tenant, endpoint: .metric.instance, value: .value[1]}'
```

探測失敗時，在叢集內直接向 blackbox_exporter 問一次，`debug=true` 會列出每一步：

```bash
curl -G 'http://blackbox-exporter.monitoring:9115/probe' \
  -d module=http_2xx -d debug=true --data-urlencode 'target=https://shop.example.com/healthz'
```
