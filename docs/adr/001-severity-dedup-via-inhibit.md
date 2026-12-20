---
title: "ADR-001: 嚴重度 Dedup 採用 Inhibit 規則"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: zh
id: ADR-001
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-03-13
updated_at: 2026-11-25
---
# ADR-001: 嚴重度 Dedup 採用 Inhibit 規則

> **Language / 語言：** **中文 (Current)** | [English](./001-severity-dedup-via-inhibit.en.md)

**決策摘要**：同一件事同時觸發 warning 與 critical 告警時，只通知 critical。這件事交給 Alertmanager 的抑制規則（`inhibit_rules`）在通知層處理；Prometheus 的告警規則不做去重，兩個等級照常觸發，也都留在 TSDB。

## 狀態

✅ **Accepted**（v1.0.0）

2026-11-14 修訂：抑制規則由「每個租戶一條」改為「所有租戶共用一條、關掉去重的租戶列在排除清單」；dedup 規則不可再寫在 base 設定裡（[#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899)）。

2026-11-21 修訂：去重改為同一個叢集內才成立——一個租戶跑在多個叢集時，一個叢集的 critical 不再抑制另一個叢集的 warning；規則由一條變兩條（[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）。

2026-11-25 修訂：同一個 `metric_group` 的 warning 與 critical 必須有相同的叢集範圍，CI 會檢查。

## 名詞

- **嚴重度去重（severity dedup）**：同一件事同時觸發多個嚴重度的告警時，只送出最高等級的通知。
- **抑制規則（inhibit rule）**：Alertmanager 的設定。符合「來源」條件的告警正在觸發時，符合「目標」條件的告警不送通知；`equal` 列出的標籤在兩邊必須同值，規則才成立。被抑制的告警仍然存在，只是不通知。
- **TSDB**：Prometheus 的時間序列資料庫。告警觸發時 Prometheus 會寫入 `ALERTS` 時間序列，事後可以查。
- **Rule Pack**：平台隨附的一組 Prometheus 規則檔（recording rule 與告警規則），每個檔案對應一種資料庫或用途，例如 `rule-pack-mariadb.yaml`。
- **`metric_group`**：告警規則上的標籤，用來把同一件事的 warning 與 critical 配成一對（兩者的告警名稱不同）。
- **base 設定**：產生器合併進去的那份 Alertmanager 設定（你自己的設定，`--base-config`）；產生器的輸出 = base ＋ 從 conf.d 產生的部分。

## 背景

平台的閾值分 warning 與 critical 兩級。例如 CPU 使用率同時超過 70%（warning）與 90%（critical）時，值班的人只需要收到 critical 那一則。

去重可以放在兩個地方：

1. **PromQL 層**：在 warning 規則加上 `unless()` 或 `absent()`，critical 存在時 warning 就不觸發。
2. **Alertmanager 層**：兩個等級都照常觸發，由 `inhibit_rules` 擋下 warning 的通知。

## 決策

**採用 Alertmanager `inhibit_rules` 做嚴重度去重。** Prometheus 保留每個等級的完整告警紀錄，Alertmanager 只決定要不要通知。

抑制規則不用手寫：`generate_alertmanager_routes.py` 讀 conf.d/ 的租戶設定，產生**兩條**涵蓋所有租戶的規則——同一個租戶、同一個 `metric_group`、同一個叢集的 critical 正在觸發時，warning 不送通知。規則數不隨租戶數增加。租戶設 `_severity_dedup: "disable"` 就列進兩條規則目標側的排除清單（`tenant!~"<清單>"`），兩個等級的通知都會收到；沒有任何租戶開著去重時不產生規則。

叢集由告警上的 `da_cluster` 標籤辨識（每個 Prometheus 在 `external_labels.da_cluster` 設定，見 [ADR-006](./006-tenant-mapping-topologies.md)）。兩條規則只差在怎麼讀這個標籤：

1. **兩邊都帶 `da_cluster`**（`da_cluster=~".+"`）：`equal` 是 `tenant`、`metric_group`、`da_cluster`。一個租戶跑在多個叢集時，一個叢集的 critical 不抑制另一個叢集的 warning——那則 warning 是另一個叢集唯一的通知。
2. **兩邊都不帶 `da_cluster`**（`da_cluster=""`，即 Prometheus 沒設這個 external label）：`equal` 是 `tenant`、`metric_group`，整個租戶配對。

帶標籤的告警與不帶標籤的告警不會互相配對。一條規則直接把 `da_cluster` 加進 `equal`、不加存在性條件，配對結果其實相同（Alertmanager 把「兩邊都沒有這個標籤」視為相等）。分成兩條，是因為本專案要求 `equal` 裡的每個標籤至少在一側有存在性條件，讓兩則告警都缺的標籤不會默默被當成相等；把「都不帶」寫成自己的一條規則，這項檢查就不必開例外。

這兩條規則只由產生器產生。base 設定裡若有產生器自己寫出的 dedup 規則（現在的兩條之一、不分叢集的單一規則，或每個租戶一條的規則；比對以產生器重建的結果為準：matcher 的寫法不影響，但排除清單須是產生器的寫法——排序、去重），產生器拒絕合併（結束碼 1、不寫檔）：它會原樣進到輸出，蓋過 conf.d 的 `_severity_dedup`，`disable` 也就失效。這種 base 通常是舊版產物被當成來源傳回。運維自己在 base 寫的抑制規則屬於運維政策，這個檢查不判，即使它會蓋過 `_severity_dedup`（含 `disable`）；其他檢查照常適用，例如 Watchdog 心跳不得被抑制、平台自監控告警不得被租戶觸發的規則靜音、`equal` 列的標籤要有存在性條件。

### 範例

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
  equal:
  - tenant
  - metric_group
```

讀法：某個租戶（例如 `shop`）有 critical 告警正在觸發時，同一個租戶、同一個 `metric_group`、同一個 `da_cluster` 的 warning 告警不送通知（第一條）；告警不帶 `da_cluster` 時，同一個租戶、同一個 `metric_group` 的 warning 不送通知（第二條）。`batch` 的 warning 不是這兩條規則的目標。`tenant!~` 是正規表示式比對，Alertmanager 會錨定整個值，所以 `batch` 不會排除 `batch2`。告警規則這一側要讓成對的告警帶相同的 `metric_group`，例如 Rule Pack 裡的 `MariaDBHighConnections`（warning）與 `MariaDBHighConnectionsCritical`（critical）都帶 `metric_group: "mysql_connection_usage_percent"`。

例外：`da-tools migrate` 原樣遷移的舊規則，告警帶 `da_migrated="true"`；兩條規則的 source 都要求 `da_migrated=""`，所以這種 critical 不抑制任何 warning（遷移影子期它與舊規則的告警並存，不能讓它代替舊規則去抑制）。反方向不變：沒帶這個標記的 critical，仍會抑制同租戶、同 `metric_group` 的 migrated warning。

## 後果與已知限制

**得到的**

- TSDB 保留每個等級的告警紀錄，事後查得到 warning 觸發過幾次，不受 critical 是否同時觸發影響。
- 告警規則不必各自寫去重邏輯，去重集中在 Alertmanager 一處管理。
- 改抑制規則只需要 Alertmanager 重新載入設定，不必重啟 Prometheus。
- Alertmanager UI 看得到哪些告警被抑制，排查時能看到原本的狀態。

**要承擔的**

- Alertmanager 的設定變多，而且要和告警規則的標籤對齊：成對的告警缺 `metric_group`，或兩邊的值不同，抑制就不成立，會收到兩則通知。CI 會檢查同名成對的告警（`X` 與 `XCritical`）帶相同的 `metric_group`（`check_metric_group_pairs.py`）；名稱不成對的告警不在這個檢查的範圍內。
- 成對的告警還要有相同的叢集範圍：同一個 `metric_group` 裡的 warning 與 critical，規則算出來的結果都帶 `da_cluster`，或都不帶。一條逐叢集、另一條講整個租戶時，在序列帶 `da_cluster` 的 Prometheus 上，上面兩條抑制規則都配不成對，critical 觸發時 warning 照樣通知。CI 對規則包裡每個 `metric_group` 的 warning 與 critical 檢查這一點（同一支 `check_metric_group_pairs.py`，叢集範圍的判定見 [ADR-006](./006-tenant-mapping-topologies.md) §契約 第 5 點）。兩條都不帶是允許的：同一台 Prometheus 評估時，兩則告警送出去帶的是同一個 `da_cluster`（或都沒有），照樣成對。告警規則自己的 `labels:` 寫了 `da_cluster` 時，規則會蓋掉式子算出來的值，這個檢查直接判為無法判定（失敗）。有三種寫法檢查會放行、實際卻配不成對：用 `label_replace` 把 `da_cluster` 清成空字串、`absent()` 的選擇器裡寫了 `da_cluster="…"`、以及不在式子最外層而兩側範圍不同的 `or`；清單在 `check_metric_group_pairs.py` 開頭的說明裡。租戶自助告警與 `da-tools migrate` 產生的規則不在這個檢查讀的檔案裡，各由產生它們的程式的測試守住同一件事。
- Kubernetes Rule Pack 的 4 對容器告警（`PodContainerHighCPU`、`PodContainerHighMemory`、`PodContainerCPUThrottled`、`ContainerOOMKilled` 與各自的 `…Critical`）彙總到 `{tenant, version, da_cluster}`（OOM 只到 `{tenant, da_cluster}`），每對帶一個固定的 `metric_group`。代價：同一個租戶同時跑兩個 `version` 時，一個版本的 critical 會抑制另一個版本的 warning；把 `version` 加進 `equal` 就得同時加上 `version=~".+"` 的存在性條件（`equal` 標籤至少一側要有存在性條件的檢查），而那會讓所有不帶 `version` 的 Rule Pack 告警退出去重，所以接受這個殘餘（[#1199](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1199)）。
- 沒有 `metric_group` 標籤的告警不參與去重：抑制規則的來源與目標都要求 `metric_group=~".+"`；沒有 `tenant` 標籤的告警同理。
- 沒設 `external_labels.da_cluster` 的 Prometheus，它的告警維持整個租戶配對：兩個叢集都沒設時，一個叢集的 critical 仍會抑制另一個叢集的 warning。一個租戶跑在多個叢集時，每個 Prometheus 都要設這個標籤。
- 規則寫的是「誰不參與」：告警帶 `tenant`、但那個租戶不在 conf.d 裡（例如還沒納管），也會被去重。
- 關掉去重的租戶越多，排除清單越長；規則數仍是兩條。
- 建議定期檢視 Alertmanager 的抑制狀態，確認符合預期。

## 考慮過的替代方案

### PromQL 層去重（不採用）

在每條 warning 規則加上「critical 存在就不觸發」的條件。好處是規則本身自足，但：

- 被濾掉的 warning 不會觸發，TSDB 裡沒有它的紀錄，事後查不到某段時間 warning 等級的完整狀態。
- 平台工程師只看得到過濾後的結果，看不到原本的多等級狀態，不好排查。
- 每條告警規則都要手動加這段條件，容易漏。

### 由接收通知的一方去重（不採用）

讓每個接收端自己過濾。好處是與 Alertmanager 解耦，但同樣的邏輯要在每個接收端各做一次，無法統一管理。

## 相關

- [ADR-003: Sentinel Alert 模式](./003-sentinel-alert-pattern.md) — 同樣以抑制規則實作靜默模式
- [Config-Driven 架構設計 §2.8](../design/config-driven.md#28-severity-dedup嚴重度去重) — 行為矩陣與租戶設定
- [`generate_alertmanager_routes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/ops/generate_alertmanager_routes.py) — 抑制規則的產生器
