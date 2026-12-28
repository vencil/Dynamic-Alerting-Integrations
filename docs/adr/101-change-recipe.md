---
title: "ADR-101: change recipe — gauge 在一段時間內的變化量，以差值或比例判定"
tags: [adr, threshold-exporter, custom-alerts, alerting]
audience: [platform-engineers, sre, domain-experts]
lang: zh
id: ADR-101
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-21
updated_at: 2026-12-28
---
# ADR-101: change recipe — gauge 在一段時間內的變化量，以差值或比例判定

> **Language / 語言：** **中文 (Current)** | [English](./101-change-recipe.en.md)

## 狀態

**Accepted**（2026-12-21）

## 決策摘要

**新增平台自撰的 recipe（自訂告警的形狀，租戶填參數、平台編成規則，見 [ADR-105](105-custom-alert-engine.md)）`change`：把一個 gauge 現在的值與它 `window` 之前的值相比，變化量與一個帶正負號的門檻比較。租戶用 `measure` 選差值（`delta`，預設）或比例（`percent`），用與 `gauge_ratio` 同一個 `instances` 欄位選多實例時怎麼比：`tenant_total`（預設，先加總再相減）或 `per_instance_any`（每條序列與自己的過去相比，任一越線就觸發）。** 典型用途是可用副本數一小時內少了兩個以上、工作池的就緒數三十分鐘內掉了三成。

## 背景

「跟剛才比變了多少」是一類常見告警：可用副本突然少了、佇列消費者掉了一半、快取項目數暴跌。平台原本的 recipe 都只比當下值（`threshold`、`gauge_ratio`）、counter 的增率（`rate`、`ratio`）或預測（`forecast`），租戶只能拿固定門檻近似，在基準值會隨時間或租戶規模變動時要不是太吵就是太晚。

業界的做法：Datadog 的 change monitor 把一段時間的值與更早一段時間的值相比，可選差值或百分比；Prometheus 與 Grafana 的寫法是 `offset` 修飾子（讀某個時間點之前的值）直接相減，或用 `delta()` 函數。`delta()` 不適合這裡：它在區間內做線性外插，算出的不是「現在減當時」；它只能逐序列計算，`tenant_total` 要的是「現在的總和減當時的總和」；而且它要讀區間內的每個樣本，24 小時的窗成本遠高於 `offset` 的兩個時間點。

多實例時兩種讀法都有道理，而且在擴縮容與換名時給出相反的答案（見〈決策〉的表），所以兩種都給，沿用 `gauge_ratio` 已有的 `instances` 欄位與 recipe 契約裡的同一份列舉。預設選 `tenant_total`：Pod 換名在 Kubernetes 上天天發生（每次滾動更新），逐實例看不到 `window` 內換了名字的序列，這個盲點更常踩到；擴縮容造成的誤報則可以由租戶用門檻與 `for` 調整，或改用逐實例。這個預設與 `gauge_ratio` 的預設（`per_instance_any`）不同，recipe 契約的 `instances` 本來就逐 recipe 宣告預設值。

## 決策

- **`measure: delta`**：現在減 `window` 前，單位同指標。**`measure: percent`**：(現在 − 當時) ÷ 當時，門檻寫分數（`-0.3` 是掉了 30%、`0.5` 是漲了 50%），與 `gauge_ratio` 的門檻同一種寫法。非負的 gauge 最多掉到 0，也就是 −1，所以比例門檻低於 −1、或 −1 配 `<`／`>=`（永遠越不過或永遠越過）會被拒收；「掉到 0」寫 `op: "<="` 配 `-1`。`measure` 一定進 recipe_id（預設值也寫出）。
- **方向由門檻的正負號與 `op` 表達**：下降寫 `op: "<"` 配負門檻，上升寫 `op: ">"` 配正門檻。沒有取絕對值的模式。
- **`min_base`（只給 `percent`，選填）**：`window` 前的值低於它時沒有結果、不會觸發，免得 5 → 1 這種小基數的變動被算成 −80%。寫成帶引號的十進位數（例如 `"10"`），大於 0、沒有前後多餘的 0、沒有指數；進 recipe_id 為 `minb<值>`（`.` 寫成 `_`），只在有寫時出現。`window` 前的值為 0 或負數時，不論有沒有 `min_base` 都沒有結果，不會算出 ±Inf 或 NaN。
- **`window` 只收列舉值** `15m`、`30m`、`1h`、`6h`、`24h`（在 recipe 契約裡），進 recipe_id；**`for` 必須比 `window` 短**，否則拒收。
- **差值的算法兩種都給**（`instances`）：
  - `tenant_total`（預設）：`sum by(tenant) (M) - sum by(tenant) (M offset W)`；比例是 `sum(M) / (sum(M offset W) > 0) - 1`。Pod 換名不影響，擴縮容會被當成變化。
  - `per_instance_any`：每條序列 `M - M offset W`（比例是 `M / (M offset W > 0) - 1`），再依 `op` 取 `max`（`>`、`>=`）或 `min`（`<`、`<=`）。擴縮容不影響，`window` 內換了名字的序列看不到。
- **不接受 counter**：指標名以 `_total`、`_bucket`、`_created` 結尾就拒收，錯誤訊息指向 `rate`；與 `gauge_ratio` 共用同一個檢查。
- **不收** `denominator_metric`、`capacity_metric`、`reduce`、`horizon`、`quantile`、`objective`、`slo_period`、`min_events`，寫了就拒收。`measure` 與 `min_base` 是 `change` 自己的欄位，其他 recipe 寫了一樣拒收。`group_by` 兩種模式都可用。

### 範例

宣告（節錄自範例樹 `rule-packs/recipes/examples/conf.d/shop-a.yaml`）：

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: change
        name: replicas_dropped
        metric: kube_deployment_status_replicas_available
        op: "<"
        window: 1h
        threshold: "-2:critical"
        for: 5m
```

recipe_id 是 `change__kube_deployment_status_replicas_available__lt__w1h__delta__inst_tenant_total__for5m`。`da-tools compile-custom-alerts --config-dir rule-packs/recipes/examples/conf.d --out <規則包>` 編出的指標端（省略「只留宣告租戶」的過濾）：

```promql
label_replace(sum by(tenant, da_cluster) ((kube_deployment_status_replicas_available{tenant=""} * on(namespace) group_left(tenant) custom:tenant_namespace:info or kube_deployment_status_replicas_available{tenant!=""}))
  -
sum by(tenant, da_cluster) ((kube_deployment_status_replicas_available{tenant=""} offset 1h * on(namespace) group_left(tenant) custom:tenant_namespace:info or kube_deployment_status_replicas_available{tenant!=""} offset 1h)), "version", "default", "version", "^$")
```

kube-state-metrics 的指標只帶 `namespace`，所以「現在」與「一小時前」兩次讀取都查 `custom:tenant_namespace:info`，得到 namespace 屬於哪個租戶（[ADR-402](402-tenant-mapping-topologies.md)），`offset` 加在每一個選擇器上。租戶兩個 Deployment 原本 6 + 4 個副本，`api` 掉到 3：一小時後的值是 7 − 10 = −3，小於 −2，持續 5 分鐘後觸發，描述是 `changed by -3.00 over the last 1h`。

比例、逐實例、帶 `min_base` 的宣告：

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: change
        name: workers_dropped
        metric: worker_pool_ready
        instances: per_instance_any
        measure: percent
        min_base: "10"
        op: "<"
        window: 30m
        threshold: "-0.3:warning"
        for: 5m
```

recipe_id 是 `change__worker_pool_ready__lt__w30m__percent__minb10__inst_per_instance_any__for5m`，指標端：

```promql
min by(tenant, version, da_cluster) (
label_replace(label_replace(min by(tenant, version, da_cluster) (
  worker_pool_ready
  /
  (worker_pool_ready offset 30m >= 10)
  - 1
), "__version", "$1", "version", "(.*)"), "version", "default", "version", "^$")
)
```

不帶 `version` 的序列算作 `default`。租戶可能同時送出「不帶」與 `version="default"` 兩種，所以先照原樣聚合，把原本的 `version` 暫存在 `__version` 再補值，然後用同一個聚合函式再合併一次：兩種都算進去，也不會因為補值後標籤相同而讓整條規則對所有租戶失敗。

同一個指標以租戶總和比較（範例樹的 `workers_dropped_total`，沒有 `min_base`）：

```promql
label_replace(sum by(tenant, da_cluster) (worker_pool_ready)
  /
(sum by(tenant, da_cluster) (worker_pool_ready offset 30m) > 0)
  - 1, "version", "default", "version", "^$")
```

兩種算法對同一筆資料的答案（promtool 測試 `tests/dx/fixtures/custom_alerts_promtool/change.yaml` 的案例）：

| 情境 | `tenant_total` | `per_instance_any` |
|---|---|---|
| 工作池 a 20 → 12，b 維持 20 | (32 − 40) ÷ 40 = −0.2，不觸發 | a 是 −0.4，觸發 |
| 縮容：三個池各 20，b、c 下線，a 維持 20 | (20 − 60) ÷ 60 ≈ −0.67，**觸發（誤報：沒有東西壞掉）** | a 是 0，b、c 沒有現在的值，不觸發 |
| 換名：池 a（20）被 a2 取代，a2 只有 2 | (2 − 20) ÷ 20 = −0.9，觸發 | a 沒有現在的值、a2 沒有 30 分鐘前的值，**看不到** |
| 池 a 5 → 1 | −0.8，觸發（沒有 `min_base`） | 5 < `min_base` 10，不判定 |

## 後果與已知限制

- **`tenant_total` 會把擴縮容當成變化。** 縮容讀成下降、擴容讀成上升，即使沒有任何東西壞掉。量級跟著擴縮比例：三個實例縮成一個是 −67%。HPA 頻繁調整的工作負載，請用 `per_instance_any`，或選一個不受實例數影響的指標。
- **`per_instance_any` 看不到 `window` 內換了名字的序列。** 新序列要等有了 `window` 前的值才會被判定；換名同時發生的下降，在這段時間內不會觸發。換名本身也算：版本升級若改了 `version` 標籤，逐實例模式在 `window` 內同樣看不到。`tenant_total` 不以 `version` 分組，升級前後的總和照樣相減。
- **冷啟動：`window` 前沒有樣本就沒有結果，不會觸發。** 新上線的指標在第一個 `window` 內是靜默的。這只看原始指標，與宣告的時間無關：對一個早已存在的指標新加的宣告，馬上就能比較。
- **`window` 前的值為 0 或負數時，`percent` 沒有結果。** 從 0 長起來的指標要用 `delta`。
- **`window` 只有五個值，最長 24 小時。** 規則評估端要保留至少 `window` 加上 5 分鐘的資料；Prometheus 的預設保留期是 15 天，本專案隨附的部署設為 7 天，撐不起 `7d` 的窗。週對週（`7d`）延後：現行的 window 格式不收 `d`，也要先確認多叢集部署裡評估端的保留期。
- **`for` 必須比 `window` 短。** `for` 等於 `window` 時，告警觸發的那一刻，「`window` 前」已經落在變化之後，比的不再是變化本身。
- **兩端平滑延後，第一版兩端都讀當下值，寫 `reduce` 會被拒收。** 只出現一個樣本的尖峰由 `for` 擋下：自訂告警的 group 沒有自己設評估間隔，照評估端的全域間隔跑（隨附的 Prometheus 設定是 15 秒，抓取也是 15 秒一次）；一端的單一樣本只在下一次抓取取代它之前被讀到，而 `for` 預設 1m 要條件連續成立一分鐘的評估。只要指標抓取得比 `for` 頻繁，就擋得住。擋不住的是 `for: 0s`、很久才抓一次的指標，以及持續上下震盪的 gauge（例如佇列長度）。
  - **日後的形狀**：比照 [Datadog 的 change 告警](https://docs.datadoghq.com/monitors/types/change-alert/)（`pct_change(avg(last_5m),last_30m)`），取值區間與往回比的時間分開設：`reduce` 選聚合方式，另加一個取值長度欄位，值是契約列舉、進 recipe_id，兩端用同一個長度。沒寫時照現在讀當下值，既有 recipe_id 不變，所以之後加不是 breaking change。
  - **不採的做法**：取值長度等於 `window`，比的會變成「這一段平均對上一段平均」，是另一種告警；取 `window` 的固定比例，是一個寫死、沒有業界依據的數字。
  - **重開條件**：租戶回報 `for` 仍擋不住的誤報，或擴充常見監控項目時遇到要對持續震盪的 gauge 做 change 告警。
- **counter 的檢查只看名稱字尾**，與 `gauge_ratio` 相同：不照命名慣例的 counter 擋不到。counter 請用 `rate`；第一版沒有 `increase` 模式。
- **would-fire 預覽還不支援**：portal 的 recipe-builder 可以填這個 recipe 的每個參數（`selectors`、`selectors_re`、`group_by` 除外），但預覽對 `change` 回 `supported: false`，與 `ratio` 相同。
- **既有規則不受影響**：新 recipe 的 recipe_id 前綴不與既有的任何 ID 相同，既有 recipe 編出的規則一字未變。

## 考慮過的替代方案

| 方案 | 為什麼不採用 |
|---|---|
| 在 `threshold` 加模式欄位 | 不檢查未知欄位的舊版工具會略過它，照樣編成當下值的門檻、算出另一個 recipe_id，而且不出聲；新 recipe 名在舊工具上會被直接拒收 |
| 用 PromQL 的 `delta()` | 區間內線性外插，算出的不是「現在減當時」；只能逐序列，做不出總和相減；長窗要讀區間內每個樣本 |
| 第一版就給 `increase`（counter 的增量） | counter 已有 `rate`；`increase` 也是外插值，重設時的行為與 gauge 的差值不同，混在同一個 recipe 裡容易讀錯 |
| 取絕對值的模式（漲跌都觸發） | 方向由門檻正負號與 `op` 就能表達；兩個方向都要時宣告兩條，各自的門檻也常常不同 |
| `percent` 的門檻寫百分數（`-30`） | 與 `gauge_ratio` 的分數門檻不一致，也和 PromQL 算出的值差 100 倍，在 Grafana 上對照容易看錯 |
| `window` 寫任意時長 | 偏移量直接決定要保留多久的資料，`for` 也要能與它比較；列舉值讓兩者都可檢查 |
| 只給一種差值算法 | 擴縮容與換名在兩種算法下的答案相反（見範例的表），各有工作負載只適合其中一種 |

## 相關

- [ADR-100](100-gauge-ratio-recipe.md) —— `instances` 欄位、counter 檢查、新 recipe 名而非模式欄位的同一套理由
- [ADR-105](105-custom-alert-engine.md) —— 自訂告警與 recipe 契約
- [自訂告警的常見寫法](../integration/custom-alert-patterns.md#多個實例時怎麼判斷) —— 多實例語意（`per_instance_any`／`tenant_total`）
- [`rule-packs/recipes/change.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/change.yaml) —— recipe 的人讀契約
- [#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990) —— 功能追蹤
