---
title: "ADR-103: 通知層抑制——嚴重度去重與租戶靜默"
tags: [adr, architecture]
audience: [platform-engineers]
lang: zh
id: ADR-103
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-03-13
updated_at: 2027-01-01
---
# ADR-103: 通知層抑制——嚴重度去重與租戶靜默

> **Language / 語言：** **中文 (Current)** | [English](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.en.md)

## 狀態

**Accepted**（2026-03-13）

## 決策摘要

平台有兩件事要「少發通知」：同一件事同時觸發 warning 與 critical 時只通知 critical（嚴重度去重），以及租戶設成靜默時不通知（Silent）。兩件事都交給 Alertmanager 的抑制規則（`inhibit_rules`）在通知層處理：告警照常觸發、照常留在 TSDB，只是不送通知。嚴重度去重以 critical 告警為抑制來源；靜默以一則表示租戶狀態的 sentinel 告警為抑制來源。

## 名詞

- **抑制規則（inhibit rule）**：Alertmanager 的設定。符合「來源」條件的告警正在觸發時，符合「目標」條件的告警不送通知；`equal` 列出的標籤在兩邊必須同值，規則才成立。被抑制的告警仍然存在，只是不通知。
- **TSDB**：Prometheus 的時間序列資料庫。告警觸發時 Prometheus 會寫入 `ALERTS` 時間序列，事後可以查。
- **Rule Pack**：平台隨附的一組 Prometheus 規則檔（recording rule 與告警規則），每個檔案對應一種資料庫或用途，例如 `rule-pack-mariadb.yaml`。
- **嚴重度去重（severity dedup）**：同一件事同時觸發多個嚴重度的告警時，只送出最高等級的通知。
- **`metric_group`**：告警規則上的標籤，用來把同一件事的 warning 與 critical 配成一對（兩者的告警名稱不同）。
- **Sentinel 告警（哨兵告警）**：本身不代表故障，只用來表達「某個租戶目前處於某個狀態」的告警。平台的 sentinel 告警一律帶 `severity: none` 與 `component: sentinel`。
- **旗標指標**：threshold-exporter 依租戶設定輸出、值為 1 的指標，例如 `user_silent_mode`。設定拿掉，指標就消失。
- **base 設定**：產生器合併進去的那份 Alertmanager 設定（你自己的設定，`--base-config`）；產生器的輸出 = base ＋ 從 conf.d 產生的部分。

## 背景

有兩種情況，告警該觸發，但不該每一則都送到人手上：

1. **嚴重度去重**：平台的閾值分 warning 與 critical 兩級。例如 CPU 使用率同時超過 70%（warning）與 90%（critical）時，值班的人只需要收到 critical 那一則。
2. **租戶的運營狀態**：租戶有三種狀態。Normal 正常觸發、正常通知；Silent（靜默）告警照常觸發，但不送通知；Maintenance（維護）讓帶 `maintenance: mute` 標籤的告警規則不觸發。狀態要能隨租戶設定動態切換，而且排查時看得出是哪個狀態擋掉了通知。

兩件事都可以放在兩個地方做：

- **PromQL 層**：在告警規則加上 `unless` 之類的條件，讓告警不觸發。
- **Alertmanager 層**：告警照常觸發，由 `inhibit_rules` 擋下通知。

## 決策

**嚴重度去重與 Silent 都在 Alertmanager 通知層以抑制規則處理。** Prometheus 保留每一則告警的完整紀錄，Alertmanager 只決定要不要通知。Maintenance 不屬於這個決策：它要的是規則本身不觸發（見〈後果與已知限制〉的不涵蓋範圍）。

### 嚴重度去重

抑制規則不用手寫：`generate_alertmanager_routes.py` 讀 conf.d/ 的租戶設定，產生**兩條**涵蓋所有租戶的規則——同一個租戶、同一個 `metric_group`、同一個叢集的 critical 正在觸發時，warning 不送通知。規則數不隨租戶數增加。租戶設 `_severity_dedup: "disable"` 就列進兩條規則目標側的排除清單（`tenant!~"<清單>"`），兩個等級的通知都會收到；沒有任何租戶開著去重時不產生規則。

叢集由告警上的 `da_cluster` 標籤辨識（每個 Prometheus 在 `external_labels.da_cluster` 設定，見 [ADR-401](./401-multi-cluster-deployment.md)）。兩條規則只差在怎麼讀這個標籤：

1. **兩邊都帶 `da_cluster`**（`da_cluster=~".+"`）：`equal` 是 `tenant`、`metric_group`、`da_cluster`。一個租戶跑在多個叢集時，一個叢集的 critical 不抑制另一個叢集的 warning——那則 warning 是另一個叢集唯一的通知。
2. **兩邊都不帶 `da_cluster`**（`da_cluster=""`，即 Prometheus 沒設這個 external label）：`equal` 是 `tenant`、`metric_group`，整個租戶配對。

帶標籤的告警與不帶標籤的告警不會互相配對。一條規則直接把 `da_cluster` 加進 `equal`、不加存在性條件，配對結果其實相同（Alertmanager 把「兩邊都沒有這個標籤」視為相等）。分成兩條，是因為本專案要求 `equal` 裡的每個標籤至少在一側有存在性條件，讓兩則告警都缺的標籤不會默默被當成相等；把「都不帶」寫成自己的一條規則，這項檢查就不必開例外。

這兩條規則只由產生器產生。base 設定裡若有產生器自己寫出的 dedup 規則（現在的兩條之一、不分叢集的單一規則，或每個租戶一條的規則；比對以產生器重建的結果為準：matcher 的寫法不影響，但排除清單須是產生器的寫法——排序、去重），產生器拒絕合併（結束碼 1、不寫檔）：它會原樣進到輸出，蓋過 conf.d 的 `_severity_dedup`，`disable` 也就失效。這種 base 通常是舊版產物被當成來源傳回。其他檢查照常適用，例如 Watchdog 心跳不得被抑制、`equal` 列的標籤要有存在性條件。

平台告警與租戶告警的嚴重度去重只由產生器負責；運維在 base 手寫的通用抑制規則，只管運維自己的告警。例如常見的「critical 抑制 warning、只比對 `cluster`」，來源比對得到任何租戶的 critical：它會抑制平台自我監控的 warning、別的租戶的 warning，也會蓋過 `_severity_dedup: "disable"`。產生器依規則的來源決定怎麼處理，只看規則本身，不查告警名稱清單（由上往下，用第一列符合的）：

| 規則的來源 | 目標須符合 | 不符合時 |
|---|---|---|
| 只有租戶告警符合：要求有 `tenant`，或 `alert_source="tenant"` | 排除平台告警：`alert_source!="platform"` | 拒收（結束碼 1、不寫檔） |
| 租戶告警不會符合，例如 `alert_source="platform"` 或 `tenant=""` | 不限 | — |
| 以 `alertname` 指定了告警，例如 `NodeDown` | 排除平台告警：`alert_source!="platform"` | 警告，`--strict` 也不擋 |
| 其餘，任何告警都可能符合，例如只有 `severity="critical"` | 排除平台告警與租戶告警：`alert_source=""` | 警告；`--strict` 拒收 |

來源不要求 `tenant` 時，若規則的 `equal` 含 `alertname`，則不檢查：同名才會抑制，而平台隨附的租戶告警與平台告警沒有同名的。指定了告警名稱的只警告，是因為從名稱看不出它是不是租戶的告警，而大範圍故障時抑制租戶告警是正當的做法。

來源要求有 `tenant`、目標也已排除平台告警的手寫規則，仍屬運維政策，不檢查它是否蓋過 `_severity_dedup`。

例外：`da-tools migrate` 原樣遷移的舊規則，告警帶 `da_migrated="true"`；兩條規則的 source 都要求 `da_migrated=""`，所以這種 critical 不抑制任何 warning（遷移影子期它與舊規則的告警並存，不能讓它代替舊規則去抑制）。反方向不變：沒帶這個標記的 critical，仍會抑制同租戶、同 `metric_group` 的 migrated warning。

### 嚴重度去重的範例

輸入：兩個租戶，`shop` 用預設值，`batch` 關掉去重。

```yaml
# conf.d/shop.yaml
tenants:
  shop:
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/alerts"
```

```yaml
# conf.d/batch.yaml
tenants:
  batch:
    _severity_dedup: "disable"
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/batch"
```

```bash
python3 scripts/tools/ops/generate_alertmanager_routes.py --config-dir conf.d/ --output-alertmanager --dry-run
```

輸出（節錄）：兩條規則，`batch` 在兩條的排除清單裡。

```
  INFO: batch: severity_dedup disabled, excluded from the severity dedup inhibit rule
...
inhibit_rules:
- source_matchers:
  - severity="critical"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=~".+"
  - da_migrated=""
  target_matchers:
  - severity="warning"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=~".+"
  - tenant!~"batch"
  - alert_source!="platform"
  equal:
  - tenant
  - metric_group
  - da_cluster
- source_matchers:
  - severity="critical"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=""
  - da_migrated=""
  target_matchers:
  - severity="warning"
  - metric_group=~".+"
  - tenant=~".+"
  - da_cluster=""
  - tenant!~"batch"
  - alert_source!="platform"
  equal:
  - tenant
  - metric_group
```

讀法：某個租戶（例如 `shop`）有 critical 告警正在觸發時，同一個租戶、同一個 `metric_group`、同一個 `da_cluster` 的 warning 告警不送通知（第一條）；告警不帶 `da_cluster` 時，同一個租戶、同一個 `metric_group` 的 warning 不送通知（第二條）。`batch` 的 warning 不是這兩條規則的目標。`tenant!~` 是正規表示式比對，Alertmanager 會錨定整個值，所以 `batch` 不會排除 `batch2`。告警規則這一側要讓成對的告警帶相同的 `metric_group`，例如 Rule Pack 裡的 `MariaDBHighConnections`（warning）與 `MariaDBHighConnectionsCritical`（critical）都帶 `metric_group: "mysql_connection_usage_percent"`。

### 租戶靜默：sentinel 告警

Silent 的抑制來源不是業務告警本身，而是一則表示「這個租戶正在靜默」的 sentinel 告警，分三段：

1. **threshold-exporter**：讀租戶設定，輸出旗標指標 `user_silent_mode`（每個要靜默的等級一條序列）。
2. **Prometheus**：`rule-pack-operational.yaml` 的告警規則讀旗標，產生 sentinel 告警 `TenantSilentWarning`、`TenantSilentCritical`。
3. **Alertmanager**：抑制規則以 sentinel 告警為來源、同租戶同等級的告警為目標，擋下通知。

業務告警規則因此完全不必知道租戶處於什麼狀態。抑制規則由路由產生器寫進每一份產物，和 conf.d 的內容無關。base 設定不用寫；base 裡有同一條規則時（不論新舊寫法），產生器換成自己的版本。若由人寫在 base，漏寫時每個租戶的靜默都無效，而且沒有任何訊息。

- **目標排除平台告警**：目標側帶 `alert_source!="platform"`。平台自我監控的告警都帶 `alert_source="platform"`，租戶的靜默設定擋不到它們；租戶 Rule Pack 的告警（`alert_source="tenant"`）與沒有 `alert_source` 標籤的告警（租戶自己寫的規則）都在目標內。心跳告警 Watchdog 不帶 `alert_source`，但它的 severity 是 `none`，本來就不在目標內。
- **整個租戶，不分叢集**：`equal` 只有 `tenant`。sentinel 由 threshold-exporter 的序列算出，它帶的 `da_cluster` 只代表是哪一台 Prometheus 評估的，不代表被靜默的告警來自哪個叢集；把 `da_cluster` 放進 `equal`，租戶的靜默就只在一個叢集有效。
- **遷移的告警不當來源**：來源側帶 `da_migrated=""`，`da-tools migrate` 遷移來、剛好同名的告警不會靜默租戶的告警。
- **sentinel 本身不通知**：sentinel 帶租戶標籤，沒有區隔就會被路由給租戶或值班中心當成通知送出。產生器在租戶路由之前放一條 `component="sentinel"` 的路由，把它導到不送通知的接收端 `sentinel-sinkhole`；抑制不看路由，所以靜默照常生效。每則 `severity: none` 的告警（Watchdog 除外）都必須帶 `component: sentinel`，有測試守住。

同一個模式也用在單一自訂告警的靜默（`CustomRecipeSilent`，`equal` 是 `tenant` 與 `name`）。

### 租戶靜默的範例

輸入：租戶 `db-a` 只想靜默 warning 等級的通知（各個值的意思見 [租戶設定鍵](../design/tenant-reserved-keys.md#靜默還是維護)）。

```yaml
tenants:
  db-a:
    _silent_mode: "warning"
```

threshold-exporter 的 `/metrics` 輸出（節錄自 exporter 的測試）：

```text {.quote src="components/threshold-exporter/app/collector_test.go"}
user_silent_mode{target_severity="warning",tenant="db-a"} 1
```

`rule-pack-operational.yaml` 把它轉成 sentinel 告警。exporter 跑多個副本、每個副本各送一條序列，`max without(instance, pod)` 把它們收成每個租戶一則告警：

```yaml {.quote src="rule-packs/rule-pack-operational.yaml"}
- alert: TenantSilentWarning
  expr: max without(instance, pod) (user_silent_mode{target_severity="warning"}) == 1
  labels:
    severity: none
    maintenance: page
    alert_source: tenant
    component: sentinel
    tenant: "{{ $labels.tenant }}"
```

Alertmanager 的抑制規則：

```yaml {.quote src="k8s/03-monitoring/configmap-alertmanager.yaml"}
- source_matchers:
    - alertname="TenantSilentWarning"
    - tenant=~".+"
    - da_migrated=""
  target_matchers:
    - severity="warning"
    - tenant=~".+"
    - alert_source!="platform"
  equal: ["tenant"]
```

結果：`db-a` 的 warning 告警照常觸發、留在 TSDB，通知被擋下；critical 告警照常通知。把 `_silent_mode` 拿掉，旗標指標消失，sentinel 告警解除，通知恢復。

## 後果與已知限制

**得到的**

- TSDB 保留每一則告警的紀錄：事後查得到 warning 觸發過幾次，不受 critical 是否同時觸發影響；靜默期間發生過什麼也查得到。
- 告警規則不必各自寫去重或狀態判斷，兩者都集中在 Alertmanager 管理。新增一種「只擋通知」的狀態時，業務告警規則不用改：新增旗標、sentinel 告警規則與抑制規則即可。
- 改抑制規則只需要 Alertmanager 重新載入設定，不必重啟 Prometheus。
- Alertmanager UI 看得到哪些告警被抑制，sentinel 告警也看得到：排查時能看到原本的狀態，以及是哪個租戶處於什麼狀態，而不是只看到告警消失。

**要承擔的**

- 去重要和告警規則的標籤對齊：成對的告警缺 `metric_group`，或兩邊的值不同，抑制就不成立，會收到兩則通知。成對的告警還要有相同的叢集範圍：同一個 `metric_group` 裡的 warning 與 critical，規則算出來的結果都帶 `da_cluster`，或都不帶；一條逐叢集、另一條講整個租戶時，兩條抑制規則都配不成對，critical 觸發時 warning 照樣通知。CI 以 `check_metric_group_pairs.py` 檢查這兩件事（叢集範圍的判定見 [ADR-401](./401-multi-cluster-deployment.md) §契約 第 5 點）；它不涵蓋的情況——名稱不成對的告警、檢查會誤判的寫法、不在它讀的檔案裡的租戶自助告警與 `da-tools migrate` 產物——列在該檔開頭的說明。
- Kubernetes Rule Pack 的 4 對容器告警（`PodContainerHighCPU`、`PodContainerHighMemory`、`PodContainerCPUThrottled`、`ContainerOOMKilled` 與各自的 `…Critical`）每對帶一個固定的 `metric_group`。同一個租戶同時跑兩個 `version` 時，一個版本的 critical 會抑制另一個版本的 warning。把 `version` 加進 `equal` 就得同時加上 `version=~".+"` 的存在性條件，而那會讓所有不帶 `version` 的告警退出去重，所以接受這個殘餘（[#1199](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1199)）。
- 沒有 `metric_group` 或 `tenant` 標籤的告警不參與去重：兩條規則的來源與目標都要求這兩個標籤存在。
- 沒設 `external_labels.da_cluster` 的 Prometheus，它的告警維持整個租戶配對：兩個叢集都沒設時，一個叢集的 critical 仍會抑制另一個叢集的 warning。一個租戶跑在多個叢集時，每個 Prometheus 都要設這個標籤。
- 去重規則寫的是「誰不參與」：告警帶 `tenant`、但那個租戶不在 conf.d 裡（例如還沒納管），也會被去重。關掉去重的租戶越多，排除清單越長；規則數仍是兩條。
- 手寫的通用抑制規則要加上 `alert_source=""` 才通過 `--strict`。下列情況檢查不到：
    - 運維或租戶自己寫、不帶 `alert_source` 的告警都算「運維自己的告警」，彼此仍會抑制；帶 `tenant` 的也一樣。
    - `equal` 含 `alertname` 的規則：自己寫的租戶告警若與平台告警同名，會抑制它。租戶自訂告警的名稱不含租戶與嚴重度，同一種自訂告警的 critical 會抑制別的租戶的 warning；`equal` 同時列出 `tenant` 就不會。
    - 以名稱指定租戶告警當來源（例如只寫 `alertname="TenantSilentWarning"`）只有警告。
- 抑制要靠來源告警在場。Alertmanager 重啟會清空告警，Prometheus 重送齊之前，靜默與去重都不成立；`group_wait` 擋不住，早就觸發的告警不等它。所以參考部署用 `--dispatch.start-delay=90s` 讓重啟後的前 90 秒不送通知，代價是這段時間的新告警也晚送。沒設這個參數（Alertmanager 0.30 起才有）時，每次重啟都可能通知靜默中的租戶。設定方式見 [BYO Alertmanager](../integration/byo-alertmanager-integration.md#3-部署並重新載入)。
- Silent 多了 sentinel 告警這一層，概念上較複雜：排查時要同時看 exporter 的旗標指標、sentinel 告警規則與抑制規則。

**不涵蓋的範圍**

- **Maintenance 不走抑制規則。** 抑制規則只擋通知，被擋的告警仍會觸發並留在 TSDB；維護模式要讓規則本身不觸發。帶 `maintenance: mute` 標籤的告警規則，expr 尾端有 `unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`，租戶以 `_state_maintenance` 開啟維護時不觸發，TSDB 也沒有紀錄；帶 `maintenance: page` 的告警維護期間照常觸發。三種狀態的行為矩陣、`expires` 自動失效與設定語法見 [租戶設定鍵](../design/tenant-reserved-keys.md#靜默還是維護)。
- **嚴重度去重沒有 sentinel 告警。** 去重本身就是上面那兩條 critical→warning 規則。哪些租戶開著去重，看 `user_severity_dedup` 指標；去重預設開啟，若用告警顯示狀態，每個租戶都會常駐觸發，只增加評估成本。

## 考慮過的替代方案

### 在 PromQL 層處理（不採用）

在每條 warning 規則加上「critical 存在就不觸發」的條件，或在每條業務告警規則包上「靜默旗標存在就不觸發」的條件。規則本身自足、概念簡單，但：

- 被濾掉的告警不會觸發，TSDB 裡沒有它的紀錄，事後查不到某段時間的完整狀態。
- 使用者只看到告警消失，看不到原本的多等級狀態，也看不到是哪個狀態擋掉的，不好排查。
- 每條告警規則都要手動加這段條件，新增的規則很容易漏；Rule Pack 改版時這些條件要一起改。

### 由接收通知的一方去重（不採用）

讓每個接收端自己過濾。好處是與 Alertmanager 解耦，但同樣的邏輯要在每個接收端各做一次，無法統一管理。

### 在 Alertmanager 路由層處理靜默（不採用）

把靜默租戶的告警路由到不送通知的接收端。不必修改告警規則，但租戶層級的複雜邏輯不好表達。

## 相關

- [靜默還是維護](../design/tenant-reserved-keys.md#靜默還是維護) — 兩者的差別、`expires` 到期與寫法
- [嚴重度去重](../design/tenant-reserved-keys.md#嚴重度去重) — 租戶怎麼設定
- [ADR-403: Operator-Native 整合路徑](./403-operator-native-integration-path.md) — sentinel 告警規則隨 Rule Pack 出貨，交付方式見該 ADR
- [`generate_alertmanager_routes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/ops/generate_alertmanager_routes.py) — 抑制規則與 sentinel 路由的產生器
- [`rule-packs/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/README.md) — Rule Pack 總覽
