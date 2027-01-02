---
title: "接上 VictoriaMetrics"
tags: [integration, victoriametrics, vmagent, vmalert, metricsql]
audience: [platform-engineers, sre, vm-operators]
lang: zh
---
# 接上 VictoriaMetrics

> **Language / 語言：** **中文 (Current)** | [English](./victoriametrics-integration.en.md)

規則包只用標準 PromQL，可以直接交給 vmalert 執行，不必改寫。這頁說明 VictoriaMetrics（以下簡稱 VM）和 Prometheus 做法不同的地方；相同的步驟連到[接上你自己的 Prometheus](byo-prometheus-integration.md)，以下簡稱「Prometheus 那一頁」。

⛔ 這頁假設**一套 VM 只收一個叢集的資料**。多個叢集寫進同一套 VM 時，不要加步驟 2 的 `-external.label`：vmalert 會用它蓋掉資料原本的叢集名稱，告警會指到錯的叢集。這種架構的其他考量見[多叢集的租戶](../design/multi-cluster-tenants.md)。

| Prometheus 做的事 | VM 由誰做 |
|---|---|
| 抓取指標 | vmagent |
| 儲存與查詢 | 單機版 VM，或叢集版的 vminsert、vmselect、vmstorage |
| 執行規則、送告警 | vmalert |

## 步驟 1：用 vmagent 抓指標

照 Prometheus 那一頁的[步驟 1](byo-prometheus-integration.md#步驟-1抓租戶的-exporter)與[步驟 2](byo-prometheus-integration.md#步驟-2抓-threshold-exporter)，把 `global.external_labels.da_cluster` 和兩個抓取 job 放進 vmagent 的 `-promscrape.config`。內容不用改，vmagent 讀得懂同樣的寫法。權限也一樣，要給 vmagent 的 ServiceAccount。

`da_cluster` 在 VM 上會寫進每一筆資料。確認沒有漏掉的，下面的查詢應該沒有結果：

```promql
up{da_cluster=""}
```

## 步驟 2：用 vmalert 載入規則包

⚠️ 規則一載入就會開始送告警。先[接好 Alertmanager](byo-alertmanager-integration.md)，載入產生器產生的設定。

照 Prometheus 那一頁的[步驟 3](byo-prometheus-integration.md#步驟-3載入規則包) 建立 ConfigMap，挑選規則包，掛到 **vmalert** 的 Pod。`platform`、`liveness`、`operational` 三個一樣必掛。vmalert 的參數：

```yaml
args:
  - -rule=/etc/prometheus/rules/dynamic-alerts/*.yml
  - -configCheckInterval=1m                        # 沒設的話，ConfigMap 更新後不會重新載入
  - -datasource.url=http://victoria-metrics:8428
  - -remoteWrite.url=http://victoria-metrics:8428  # 必填：錄製規則的結果寫回這裡，告警要讀它
  - -remoteRead.url=http://victoria-metrics:8428   # vmalert 重啟後接續原本的告警狀態
  - -notifier.url=http://alertmanager:9093
  - -external.label=da_cluster=cluster-a           # 和 vmagent 的值相同
```

叢集版的網址不同：

| 參數 | 網址 |
|---|---|
| `-datasource.url`、`-remoteRead.url` | `http://vmselect:8481/select/0/prometheus` |
| `-remoteWrite.url` | `http://vminsert:8480/insert/0/prometheus` |

⛔ `-datasource.queryStep` 保留預設的 5 分鐘。改短的話，抓取稍有中斷，告警的時間就會和 Prometheus 不同，見[和 Prometheus 的差異](#和-prometheus-的差異)。

## 步驟 3：監控 vmalert 自己

規則包裡的 `PrometheusRuleEvaluationFailing`、`PrometheusConfigReloadFailed`、`PrometheusRuleEvaluationsMissed` 與 `PrometheusNotificationsDropped` 讀的是 Prometheus 自己的指標：**看不到 vmalert 的問題**，Prometheus 關掉後也不會再響。讓 vmagent 抓 vmalert 的 `/metrics`，再加上這四條：

```yaml
groups:
  - name: vmalert-health
    rules:
      - alert: VmalertRuleEvaluationFailing
        expr: |
          sum(increase(vmalert_alerting_rules_errors_total[10m])) > 0
          or sum(increase(vmalert_recording_rules_errors_total[10m])) > 0
        for: 15m
        labels: {severity: critical, alert_source: platform}
        annotations:
          summary: "vmalert 有規則執行失敗，依賴它的告警可能不會響"
      - alert: VmalertConfigReloadFailed
        expr: vmalert_config_last_reload_successful == 0
        for: 2m
        labels: {severity: warning, alert_source: platform}
        annotations:
          summary: "vmalert 載入規則失敗，還在用舊的規則"
      - alert: VmalertEvaluationsMissed
        expr: increase(vmalert_iteration_missed_total[10m]) > 0
        for: 15m
        labels: {severity: warning, alert_source: platform}
        annotations:
          summary: "vmalert 跳過了規則群組 {{ $labels.group }} 的評估，告警會晚到"
      - alert: VmalertNotificationsFailing
        expr: increase(vmalert_alerts_send_errors_total[10m]) > 0
        for: 15m
        labels: {severity: warning, alert_source: platform}
        annotations:
          summary: "vmalert 有告警送不到 {{ $labels.addr }}"
```

後兩條在問題持續超過 5 分鐘或反覆發生時響，響的時候可能已經恢復。

vmalert 整個停掉時，這四條不會響；連不到任何 Alertmanager 時，它們響了也送不出去。這兩種情況要靠心跳告警 `Watchdog`，見[平台自己的告警](alerting-plane-self-liveness.md)。

## 步驟 4：驗證

單機版的 VM（叢集版是 vmselect）加上 `-vmalert.proxyURL=http://vmalert:8880`，它才答得出載入了哪些規則。接著執行：

```bash
da-tools byo-check prometheus --prometheus http://victoria-metrics:8428
```

叢集版的網址用 `http://vmselect:8481/select/0/prometheus`。怎麼看結果，見 Prometheus 那一頁的[驗證](byo-prometheus-integration.md#驗證)。VM 上有兩點不同：

- `cluster_identity` 看的是資料有沒有帶 `da_cluster`，不是設定檔。裡面有多個叢集時會出現 `⚠`。
- 讀不到 vmagent 的設定，所以少了兩項檢查。請自己確認：`metric_relabel_configs` 有照抄，而且 `global.external_labels` 裡沒有 `tenant`。

## 和 Prometheus 的差異

規則在兩邊的結果大多相同，只有下面的情況不同。這些是 VM 刻意的設計，不是錯誤。

| 情況 | VM 上會怎樣 | 怎麼辦 |
|---|---|---|
| 新的序列剛出現、exporter 重啟，或抓取中斷很久之後 | 速率類告警（`rate(…) > 閾值`，例如 `OracleHighWaitTime`）可能早響，最多早一個計算視窗（5 分鐘） | 並行比對時，VM 先響、Prometheus 幾分鐘內跟上，屬於正常 |
| 同上 | `TenantHAReplicasDegraded` 與 `WorkloadRolloutStuck`（StatefulSet）約晚 10 分鐘才響 | 剛部署或剛重啟時，不要用「沒有告警」判斷副本正常 |
| 計數器第一次出現就帶著不大的數字。常見於剛裝好 VM，或 kube-state-metrics 換了 Pod | VM 當成從 0 開始增加，`increase` 類的告警會誤響一次。例如累計重啟過 4 到 9 次的 Pod，會觸發 `ThresholdExporterHighRestarts` | 查計數器現在有沒有增加。沒有就是誤響，過了計算視窗（這個例子是 1 小時）會自己解除 |
| 計算「幾分鐘內發生幾次」（`increase`） | VM 用實際次數，Prometheus 會推估成略高的數字。5 分鐘內剛好 5 次、閾值也是 5 時，只有 Prometheus 會響 | 閾值是個位數時，留意剛好等於閾值的情況 |
| 每次評估 | vmalert 預設查 30 秒前的資料（`-rule.evalDelay`），告警約晚 30 秒。讀錄製規則的告警再晚一到兩次評估，沒寫 `interval` 的群組預設每 1 分鐘評估一次 | 想縮短就設 `-evaluationInterval=15s`，和平台附的 Prometheus 設定相同 |
| 把 `-datasource.queryStep` 改短 | 資料中斷一兩次抓取，VM 就當成「不見了」：`absent()` 提早響，有 `for:` 的告警重新計時而晚響 | 保留預設值。非改不可時，自己寫的 `absent(X)` 改成 `absent_over_time(X[5m])` |

vmalert 會在每個告警多加一個 `alertgroup` 標籤，值是規則群組的名稱，不影響平台的路由。不想要的話，加上 `-disableAlertgroupLabel`。

出貨的規則每次修改都會用 vmalert 的引擎測試，測到的差異登記在 [`vm_deviation_catalog.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/vm_deviation_catalog.yaml)。

## 從現有的 Prometheus 換過來

先換儲存，穩定之後再動規則。同時換的話，告警不一樣時分不出原因。整個過程 Prometheus 照常抓取、照常通知，直到第 3 步。

### 1. 讓 VM 也收到資料

| 做法 | 適合 | 代價 |
|---|---|---|
| 另外部署 vmagent，抓同樣的目標（建議） | 一般情況 | 每個目標被抓兩次 |
| 在 Prometheus 加 `remote_write` 送到 VM | 目標承受不了抓兩次 | Prometheus 多用記憶體；之後仍要換成 vmagent，Prometheus 才能關 |

選一種就好。兩種都開，同一筆資料會寫進兩次。

用 `remote_write` 時，要擋掉 Prometheus 自己算出來的結果。不擋的話，它們會和 vmalert 寫回的結果混在同一條序列，比對就沒有意義：

```yaml
remote_write:
  - url: http://victoria-metrics:8428/api/v1/write
    write_relabel_configs:
      - source_labels: [__name__]
        regex: 'ALERTS|ALERTS_FOR_STATE|.+:.+|rule_pack_builtin_defaults_info|custom_recipe_info'
        action: drop
```

這個式子擋掉告警狀態、平台附的錄製規則，以及自訂告警編譯出來的錄製規則。你自己的錄製規則名稱沒有冒號時，要一條條加進去。

先收一週，再用 VM 的 `vm_data_size_bytes` 推算磁碟，比事前估算準，算法見[官方的容量規劃](https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/#capacity-planning)。舊資料不會自己搬過去；需要的話用官方的 [vmctl](https://docs.victoriametrics.com/victoriametrics/vmctl/) 匯入，不需要就等舊資料過期再關 Prometheus。

### 2. 讓 vmalert 執行同一份規則，但不通知

照[步驟 2](#步驟-2用-vmalert-載入規則包)設定 vmalert，載入 Prometheus 現在用的全部規則，把 `-notifier.url` 換成 `-notifier.blackhole`。它會照常評估，把告警狀態寫進 VM，但不送給 Alertmanager。

在兩邊各執行一次，列出的告警應該一條條相同，不能只比數量。標籤也要相同，只有你用 `-external.label` 加的可以是 vmalert 多出來的：

```promql
count without (alertgroup) (ALERTS{alertstate="firing"})
```

不同的話，先對照[和 Prometheus 的差異](#和-prometheus-的差異)；不在表裡的，要查出原因再往下走。比對期間至少要包含一個週末與平常的批次作業。

### 3. 切換通知

**先讓兩邊送出的標籤相同。** Alertmanager 要標籤完全相同才會合成一則；少一個標籤，也可能走到別的路由。第 2 步的查詢看不出這個差異，因為有些標籤是送出時才加的。打開 Prometheus 網頁的 Status → Configuration，照抄這兩段：

| Prometheus 的設定 | vmalert 的寫法 |
|---|---|
| `global.external_labels` 的每一項 | 各加一個 `-external.label=<名稱>=<值>` |
| `alerting.alert_relabel_configs` | 寫進下面的 `-notifier.config` 檔。沒有這一段就不用這個檔 |

`-notifier.config` 會取代 `-notifier.url`，所以 Alertmanager 的位址也要寫在檔裡：

```yaml
# notifier.yaml
static_configs:
  - targets: ["alertmanager:9093"]
alert_relabel_configs: []   # 換成你照抄的那一段
```

再照這個順序切換。順序不能顛倒，否則中間沒有人會收到告警：

1. vmalert 拿掉 `-notifier.blackhole`，改用 `-notifier.url`（或上面的 `-notifier.config`）送給 Alertmanager，並加上 `-disableAlertgroupLabel`。
2. 確認 vmalert 真的送到了：它的 `vmalert_alerts_sent_total` 持續增加，`vmalert_alerts_send_errors_total` 沒有增加。再到 Alertmanager 看，同一個告警應該只有一則；出現兩則，就是標籤還不同，先不要往下做。
3. 從 Prometheus 的設定拿掉 `rule_files` 後重新載入。它不再評估規則，但仍可查詢。用 Prometheus Operator 時，改 `ruleSelector` 讓它選不到任何規則。

要退回就反過來：先放回 `rule_files` 並重新載入（Prometheus 已經關掉的話要先開回來），等它的 Rules 頁面顯示規則都評估過、該響的告警也都回到 firing，再把 vmalert 改成 `-notifier.blackhole`。

### 4. 把查詢的一方也換過去

Grafana 新增 VM 的資料來源，再把 dashboard 改過去。⚠️ 有些 dashboard 把資料來源的 UID 寫死在變數或註解查詢裡，介面上看不到，要直接搜尋 dashboard 的 JSON。其他設定了 Prometheus 網址的工具也要一起改。

### 5. 關掉 Prometheus

**1. 確認 vmagent 抓到全部的目標。** 原本用 `remote_write` 的，先部署 vmagent，`remote_write` 先留著。用兩邊的目標清單逐一比對，包含目前是 `down` 的；只比數量，看不出是不是同一批目標：

```bash
targets() {
  curl -sf "http://localhost:$1/api/v1/targets?state=active" -o "$2.json" &&
  jq -r '.data.activeTargets[] | "\(.labels.job) \(.labels.instance) \(.health)"' "$2.json" > "$2.txt" &&
  sort -o "$2.txt" "$2.txt" && [ -s "$2.txt" ] || { echo "no target list from $2"; return 1; }
}
targets 9090 prometheus && targets 8429 vmagent &&
  diff prometheus.txt vmagent.txt && echo "same targets"
```

印出 `same targets` 才往下做。`<` 開頭是 vmagent 漏掉或狀態不同的目標。vmagent 或 Prometheus 有分片時，要把每一份的清單合起來比。

**2. 拿掉 `remote_write`**（有用的話）。順序不能顛倒：先拿掉的話，vmagent 漏抓的目標會立刻沒有資料，它的告警也跟著失效。

**3. 停掉 Prometheus。** 等到沒有人再查舊資料，把副本數設成 0，**先不要 `helm uninstall`**：

| 部署方式 | `helm uninstall` 會不會刪掉資料 |
|---|---|
| `prometheus-community/prometheus`（chart 直接建立 PVC） | 會。StorageClass 的 `reclaimPolicy` 是 `Delete` 時救不回來 |
| `kube-prometheus-stack`（由 Prometheus Operator 建立 PVC） | 預設不會，除非把 `persistentVolumeClaimRetentionPolicy.whenDeleted` 設成 `Delete` |

用 Operator 時，改 `prometheus.prometheusSpec.replicas: 0`；直接 `kubectl scale` 會被 Operator 改回來。⚠️ `persistentVolumeClaimRetentionPolicy.whenScaled` 如果是 `Delete`，縮到 0 也會刪資料，先確認它是預設的 `Retain`。

## 把你的規則搬進來

規則搬遷的步驟見[遷移指南](../migration-guide.md)。VM 使用者先檢查規則有沒有用到 MetricsQL 專有的寫法，`da-tools migrate` 不接受這種規則：

```bash
da-tools parser import --input prom-rules.yaml --fail-on-non-portable
```

結束碼是 0，表示每一條都能在 Prometheus 上執行；是 1，就看輸出裡 `prom_compatible` 為 `false` 的規則，先改成標準 PromQL。欄位說明見 [CLI 參考](../cli-reference.md#parser)。
