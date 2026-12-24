---
title: "ADR-100: gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定"
tags: [adr, threshold-exporter, custom-alerts, alerting]
audience: [platform-engineers, sre, domain-experts]
version: v2.9.0
lang: zh
id: ADR-100
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-20
updated_at: 2026-12-24
---
# ADR-100: gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定

> **Language / 語言：** **中文 (Current)** | [English](./100-gauge-ratio-recipe.en.md)

## 狀態

**Accepted**（2026-12-20）

## 決策

**新增平台自撰的 recipe（自訂告警的形狀，租戶填參數、平台編成規則，見 [ADR-105](105-custom-alert-engine.md)）`gauge_ratio`：把一個 gauge 的當下值除以另一個 gauge 的當下值，與一個分數門檻比較。租戶用 `instances` 欄位選擇多實例時怎麼判定：`per_instance_any`（預設，逐實例相除、任一越線就觸發）或 `tenant_total`（租戶的分子總和除以分母總和）。** 典型用途是 PVC 已用／容量、連線池 active／max。

- **是新的 recipe 名，不是 `ratio` 的模式。** `ratio` 除的是兩個 counter 的增率（`rate()/rate()`），對 gauge 會算出兩個幾乎不變的值的變化率，分母被 `> 0` 守衛擋掉，靜默不響。若改成在 `ratio` 加一個模式欄位，不檢查未知欄位的舊版工具會略過它，照樣編成 rate 比值、算出另一個 recipe_id，而且不出聲；新的 recipe 名在每一版工具上都會被當成未知 recipe 直接拒收。
- **`instances` 的值就是平台既有的兩種實例語意**（recipe 契約 `recipe_contract.json` 裡 `instances` 的列舉），進 recipe_id（`inst_<值>`），預設值也寫進去：同一對指標的兩種判定是兩條規則，日後改預設值也不會讓既有規則改名。這個欄位名刻意通用，之後的 recipe 要讓租戶選語意時沿用同一個欄位。
- **門檻是分數，只要求大於 0，不設上限 1**：有些分子可以超過分母（例如超賣的資源用量對配額）。
- **分母守衛**：分母那一側帶 `> 0`，分母為 0 或負數時沒有結果，不會算出 `+Inf`。
- **不接受 counter**：指標名以 `_total`、`_bucket`、`_created` 結尾（counter、histogram 的 bucket 與建立時間）就拒收，錯誤訊息指向 `ratio`。`_count`、`_sum` 不擋：`pg_stat_activity_count` 這類 gauge 也以 `_count` 結尾。
- **沒有 `window` 與 `reduce`**：比的是當下值，持續多久由 `for` 決定。寫了 `window`、`reduce`、`horizon`、`capacity_metric` 等其他 recipe 的欄位會被拒收，不是略過。
- **`selectors`／`selectors_re` 同時套在分子與分母。** 兩種模式都支援 `group_by`。

### 範例

宣告（節錄自範例樹 `rule-packs/recipes/examples/conf.d/shop-a.yaml`）：

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: gauge_ratio
        name: pvc_almost_full
        metric: kubelet_volume_stats_used_bytes
        denominator_metric: kubelet_volume_stats_capacity_bytes
        op: ">"
        threshold: "0.9:critical"
        for: 5m
        group_by: [persistentvolumeclaim]
```

recipe_id 是 `gauge_ratio__kubelet_volume_stats_used_bytes__gt__den_kubelet_volume_stats_capacity_bytes__inst_per_instance_any__for5m__gb_persistentvolumeclaim`。`da-tools compile-custom-alerts --config-dir rule-packs/recipes/examples/conf.d --out <規則包>` 編出的指標端（省略「只留宣告租戶」的過濾）：

```promql
max by(tenant, version, da_cluster, persistentvolumeclaim) (
  (label_replace(kubelet_volume_stats_used_bytes{version!="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_used_bytes{version!="", tenant!=""})
  /
  ((label_replace(kubelet_volume_stats_capacity_bytes{version!="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_capacity_bytes{version!="", tenant!=""}) > 0)
)
or
label_replace(max by(tenant, version, da_cluster, persistentvolumeclaim) (
  (label_replace(kubelet_volume_stats_used_bytes{version="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_used_bytes{version="", tenant!=""})
  /
  ((label_replace(kubelet_volume_stats_capacity_bytes{version="", tenant=""}, "tenant", "$1", "namespace", "(.+)") or kubelet_volume_stats_capacity_bytes{version="", tenant!=""}) > 0)
), "version", "default", "version", "^$")
```

帶 `version` 與不帶的序列分開讀，不帶的補成 `default`；合在一起補的話，租戶同時送出「不帶」與 `version="default"` 兩條，整條規則會對所有租戶失敗。

kubelet 的指標只帶 `namespace`，所以兩側都從 `namespace` 推出租戶。`op` 是 `<`／`<=` 時聚合改成 `min`：單一門檻下 `max > t` 等於「有一個實例 > t」，`min < t` 等於「有一個實例 < t」。

同一個租戶掛兩顆 PVC：10GB 那顆用了 9.5GB（0.95），500GB 那顆用了 100GB（0.2）。逐實例判定得到兩個比值，0.95 那顆觸發，告警帶 `persistentvolumeclaim="small"`；若先加總再相除，(9.5 + 100) / (10 + 500) ≈ 0.21，不會觸發。這組數字是 promtool 測試 `tests/dx/fixtures/custom_alerts_promtool/gauge_ratio.yaml` 的第一個案例。

寫 `instances: tenant_total` 時（範例樹的 `pool_saturated`，`db_pool_active_connections` 對 `db_pool_max_connections`），指標端是租戶總和的比值：

```promql
label_replace(sum by(tenant, da_cluster) (db_pool_active_connections)
  /
(sum by(tenant, da_cluster) (db_pool_max_connections) > 0), "version", "default", "version", "^$")
```

這和 `forecast` 比值模式的基底是同一段編譯程式。

## 背景

容量與飽和度的告警，信號多半是兩個 gauge 的比：PVC 的已用與容量、連線池的使用中與上限。平台原本的 recipe 都不合用：`threshold` 只讀一個指標；`ratio` 除的是 counter 的增率；`forecast` 的比值模式預測未來何時越線，不回答「現在是不是已經 90%」。拿 `ratio` 算磁碟容量，得到的是永遠不響的告警。

一個租戶通常有好幾個實例（好幾顆 PVC、好幾個 Pod 的連線池），兩種讀法都合理，而且答案相反：

- **逐實例**：任一顆 PVC 快滿就要叫人，大的空碟不能掩蓋小的滿碟。這要求分子與分母的序列能一對一配上：同一個 exporter 成對送出的 gauge（kubelet 的 volume used／capacity）才配得上。
- **租戶總和**：一組 Pod 共用的資源，看的是總量；分子與分母各自加總後再除，實例之間不必一一對應。

平台的 recipe 契約原本就為每個 recipe 宣告這兩種語意之一（`per_instance_any`、`tenant_total`），`forecast` 用 `capacity_metric` 有無切換。`gauge_ratio` 的兩種語意都有實際用途，所以兩種都給，由租戶選。

## 後果與已知限制

- **逐實例模式只配得上標籤完全相同的兩個 gauge。** 分子的每條序列除以分母裡所有標籤（除了指標名）都相同的那一條。標籤不同的組合配不到，結果是空的、**靜默不響**：
  - `pg_stat_activity_count`（帶 `datname`、`state`）對 `pg_settings_max_connections`：判斷連線是否用滿，用平台 rule pack `rule-pack-postgresql.yaml` 的 `tenant:pg_connection_usage:ratio`（逐台 server 相除、再取租戶內最大值）。`tenant_total` 只配租戶與叢集，比的是租戶全部連線對全部上限，只適合看租戶的總用量：它會遮住單一已滿的 server，例如兩台上限各 100、連線數 100 與 0，比值是 0.5。
  - cAdvisor 的 `container_memory_working_set_bytes` 對 kube-state-metrics 的 `kube_pod_container_resource_limits`：**兩種模式都不適用。** `kube_pod_container_resource_limits` 用 `resource` 標籤區分 cpu、memory 等資源，`tenant_total` 會把不同資源的 limit 加在一起；分子又含 pod 層的 cgroup 序列（`container=""`），重複計算。`selectors` 兩側同套，寫 `resource="memory"` 會把沒有這個標籤的分子整個濾掉。結果不是不響，而是**數值錯誤、不報錯**。這組請用平台的 `rule-pack-kubernetes.yaml`。

  JVM heap 這類需要挑 pool 再相除的組合，用 `rule-pack-jvm.yaml` 的 heap 告警，配對與聚合由平台寫好。
- **不支援**：租戶自選 `on()`／`ignoring()` 的配對標籤、分子與分母各自不同的 selector、負向 regex selector。前兩者等於讓租戶寫 PromQL 的配對語法；需要時用平台 rule pack。
- **counter 的檢查只看名稱字尾。** 不照命名慣例的 counter（不以 `_total` 結尾）擋不到，會編成一個比值隨程序運行時間變動的告警。`_count`、`_sum` 不擋也不警告：exporter 端沒有「警告但接受」的驗證通道，為此另開一條不划算。
- **分母為 0 時沒有值，也就不會觸發**，包括 `op: "<"`。分母消失要另外用 `absence` 告警。
- **recipe_id 比其他 recipe 長一段**（`inst_per_instance_any` 或 `inst_tenant_total`），換來兩種判定不會共用一個 ID。
- **would-fire 預覽還不支援**：portal 的 recipe-builder 可以選 `instances`，但預覽目前只支援 `threshold` 與 `absence`，對 `gauge_ratio` 回 `supported: false`，與 `ratio` 相同。
- **既有規則不受影響**：新的 recipe_id 前綴不與既有的任何 ID 相同，既有 recipe 編出的規則一字未變。

## 考慮過的替代方案

| 方案 | 為什麼不採用 |
|---|---|
| 在 `ratio` 加模式欄位（例如 `kind: gauge`） | 不檢查未知欄位的舊版工具會略過它，照樣編成 `rate()/rate()`、算出不同的 recipe_id，告警靜默不響；新 recipe 名在舊工具上會被大聲拒收 |
| 只給逐實例 | `pg_stat_activity_count` 對 `pg_settings_max_connections` 這類標籤不同的組合全部配不到，又沒有替代寫法 |
| 只給租戶總和 | 大的空碟掩蓋小的滿碟，正是 PVC 告警要避免的情況（ADR-105 §10） |
| 逐實例時寫死 `max` | `op: "<"`（例如可用比例低於門檻）時要全部實例都低於才響，不是「任一實例」；依 op 選 `max`／`min` 才符合宣告的語意 |
| 讓租戶寫 `on()`／`ignoring()` | 等於開放 PromQL 的配對語法，擴大租戶查詢的表達力（[ADR-108](108-cross-tenant-query-isolation-for-tenant-custom-alerts.md)）；標籤不同的組合交給平台 rule pack |
| 提供 `window`／`reduce` | 第一版用 `for` 表達持續；平滑需求出現時再加，屆時沿用 `threshold` 的 `reduce` |

## 相關

- [ADR-105](105-custom-alert-engine.md) —— 自訂告警、recipe 契約、§10 磁碟與 PVC 告警
- [ADR-105](105-custom-alert-engine.md) §11 —— 另一個 recipe 的同類決策（新 recipe、宣告形狀、護欄）
- [自訂規則治理 §8](../custom-rule-governance.md) —— 多實例語意（`per_instance_any`／`tenant_total`）
- [`rule-packs/recipes/gauge_ratio.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/gauge_ratio.yaml) —— recipe 的人讀契約
- [#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990) —— 功能追蹤
