# Custom Alert Recipes（ADR-024 §3，#741）

平台 authored 的**參數化告警 recipe 庫**。平台與租戶填表即可自訂告警，**永不寫 PromQL**（守住宣告式地基）。

## 核心 recipe

| recipe | 用途 | 關鍵參數 |
|---|---|---|
| [`threshold`](threshold.yaml) | gauge 越過閾值（`reduce` 選讀瞬時值或窗內 avg／max／min） | `metric` `op` `window` `reduce` `threshold` |
| [`rate`](rate.yaml) | counter 每秒增率越界 | `metric` `op` `window` `threshold` |
| [`ratio`](ratio.yaml) | 兩 counter 增率比值越界（除零安全） | `metric` `denominator_metric` `op` `window` `threshold` |
| [`absence`](absence.yaml) | 指標在時間窗內缺席（自我圈定） | `metric` `window` `threshold` |
| [`p99_latency`](p99_latency.yaml) | histogram 分位數延遲越界 | `metric` `quantile` `op` `window` `threshold` |
| [`forecast`](forecast.yaml) | 線性預測 gauge/餘量比例在提前量內越界（趨勢/耗盡） | `metric` `capacity_metric` `op` `horizon` `threshold` |
| [`gauge_ratio`](gauge_ratio.yaml) | 兩 gauge 當下值的比值越過分數門檻（除零安全；`instances` 選逐實例或租戶總和） | `metric` `denominator_metric` `op` `instances` `threshold` |
| [`change`](change.yaml) | gauge 現在的值與 `window` 前相比的變化（差值或比例）越過帶正負號的閾值 | `metric` `op` `window` `threshold`（選填 `measure` `min_base` `instances`） |
| [`slo_burn_rate`](slo_burn_rate.yaml) | SLO 錯誤預算 burn-rate（multi-window AND；fast→critical、slow→warning） | `metric` `denominator_metric` `objective` `slo_period` `min_events` |

每個 `.yaml` 是該 recipe 的**治理契約**（參數、範例）；可執行形式是 exporter 的 Go 編譯器
（[`pkg/config/`](../../components/threshold-exporter/app/pkg/config/)，`da-guard compile-custom-alerts`）。
`.yaml` 的 `status:`、`instances:` 與整段 `params:`（每個參數的 required／enum／default 與說明 `desc`）由
[recipe 契約](../../components/threshold-exporter/app/pkg/config/recipe_contract.json)生成（`scripts/tools/dx/gen_recipe_contract.py --check` 把關）：
參數說明只寫在契約裡——該 recipe 的 `param_desc`，沒有就用欄位的 `desc`——要改說明請改契約再跑 `make recipe-contract`。
`summary`、`caveat` 與 `example` 是手寫的。`.yaml` 不抄編譯出的 PromQL（抄本沒有檢查、會漂移）；要看一個範例實際編成什麼規則，
把它放進一棵 conf.d 某租戶的 `_custom_alerts`，跑 `da-tools compile-custom-alerts --config-dir <conf.d> --out <規則包>`（見下方〈編譯〉）。

## 宣告語法（`_custom_alerts`）

exporter 為每個租戶只從一處取 `_custom_alerts`，依序是租戶自己的條目、根目錄平台檔（例如 `_platform.yaml`）裡該租戶的 `tenants:` 條目、租戶綁定的 profile，**不合併**。`_defaults.yaml` 頂層或 `defaults:` 底下的 `_custom_alerts` 不會送出；一組租戶共用的告警寫在 profile。編譯器就是 exporter 的判定（`da-guard compile-custom-alerts`，[#3229](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3229)），所以 exporter 送出的 recipe 都有規則，`_defaults.yaml` 裡的則不送出、也沒有規則（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)）。（規則見 [ADR-024 §3「宣告位置」](../../docs/adr/024-version-aware-threshold-via-dimensional-label.md)）。

租戶檔（tenant leaf，只作用該租戶）：

```yaml
tenants:
  shop-a:
    _custom_alerts:
      - recipe: rate
        name: http_5xx_spike        # 租戶自訂名（scope 內唯一，顯示用）
        metric: http_requests_total
        selectors_re: {status: "5.."}   # 正則 label 過濾（=~）
        selectors: {method: "POST"}     # 精確 label 過濾（=）
        op: ">"
        window: 5m
        threshold: "50:warning"     # value:severity（severity 預設 warning）
```

根目錄平台檔（`_platform.yaml`）的 `tenants:` 條目——租戶沒有自己的 `_custom_alerts` 時取這份；兩處都寫則 exporter 只取租戶自己的：

```yaml
tenants:
  shop-b:
    _custom_alerts:
      - {recipe: threshold, name: queue_depth_high, metric: queue_depth, op: ">", window: 5m, threshold: "500:warning"}
```

## 安全與向量化

- **防注入**：`metric` 嚴格 `^[a-zA-Z_][a-zA-Z0-9_]*$`（禁冒號/括號/運算子）；label 過濾只能走 `selectors`/`selectors_re`，由編譯器組裝 + value 跳脫。保留 label（`tenant`/`version`/`severity`/…）禁設。
- **向量化（O(M)）**：相同 shape signature `(recipe, metric, op, window/horizon, reduce, quantile, denominator/capacity, instances, measure, min_base, selectors, for, min_events)` 的多租戶**共用一條規則**（`on(tenant) group_left`）；規則數 = shape 數，非租戶數。`for` 入 signature（控制平面靜態屬性）；`forecast` 用 `horizon`（推導 lookback）取代 `window`；`slo_burn_rate` 無 `window`（burn 窗固定屬 recipe 語意）、`objective`/`slo_period` 走資料平面**不入 shape**（改值不 re-slug），`min_events` 入 shape（字面值寫進規則）；`threshold` 的 `reduce` 只有不是預設值 `last` 時才入 slug（`reduce_<值>`），既有 recipe_id 不變，`reduce: last` 等同不寫（說明見 [自訂規則治理 §8](../../docs/custom-rule-governance.md)）；`gauge_ratio` 的 `instances` 一定入 slug（`inst_<值>`，預設值也寫出），兩種判定是兩條規則；`change` 的 `window`、`measure`、`instances` 一定入 slug（`w<值>`、`delta`／`percent`、`inst_<值>`），`min_base` 有寫才入（`minb<值>`）。
- **只帶 `namespace` 的指標**：cAdvisor（`container_*`）、kubelet（`kubelet_*`）、kube-state-metrics（`kube_*`）的序列抓取時不寫 `tenant`，只以 `namespace` 標出租戶。編譯器讀這類指標時，序列已帶 `tenant` 就沿用，沒有才從 `namespace` 補上（一個 namespace 對一個租戶）；哪些前綴屬於這類由 `rule-packs/threshold-registry.yaml` 生成。見 [ADR-006「基礎設施指標的租戶歸屬」](../../docs/adr/006-tenant-mapping-topologies.md)（[#4178](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4178)）。
- **逐叢集判定**：租戶跨多個叢集時（序列帶叢集身分 `da_cluster`），每個 recipe 以（租戶、叢集）為單位聚合與比對，告警帶 `da_cluster`；加總（`rate`）與比值（`ratio`、`gauge_ratio`、`forecast` 比值模式、`slo_burn_rate`）與變化量（`change`）只用該叢集自己的序列，SLO 的多窗條件要在同一個叢集成立。`absence` 例外：任一個叢集有該指標就算存在，編譯出的規則上方有 `# da_cluster: tenant-wide …` 註記。閾值與維護狀態是租戶一份。見 [ADR-004「多叢集同租戶」](../../docs/adr/004-federation-central-exporter-first.md)。
- **`ratio`／`gauge_ratio` 的分母為 0 時不產生值**：`gauge_ratio` 同樣以分母 `> 0` 守衛，容量或上限為 0 時沒有值、不會觸發。以下就 `ratio` 說明：分母那一側帶 `> 0`，沒有流量的窗不會算出 `+Inf`，也就不會觸發——包括 `op: "<"`，「比值掉到門檻以下」在分母為 0 時不成立。沒有流量要另外告警：counter 還在被抓取但不再增加，用 `rate` 對分母那個 counter 設 `op: "<="`、`threshold: "0"`；序列整個不見了，才用 `absence`（它只看有沒有樣本，不看 counter 有沒有增加）。
- **每個租戶、每個形狀、每個 severity 只能一條**：規則以 `on(tenant)` join 租戶的門檻列，同一租戶兩條同形狀、同 severity 的 recipe（名稱或 mode 不同也一樣）會讓這條共用規則對所有租戶評估失敗。exporter 只送清單中的第一條、丟棄其餘並計入 `da_custom_alert_parse_errors`，da-guard 以 `custom_alert_duplicate_series` 報出（[#3112](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3112)）。
- **shape slug = `recipe_id`**：去重鍵 + recording-rule 名 + alertname + `user_threshold` 上的選擇 label。exporter 送出的序列與編譯出的規則取自同一個 Go 函式，由 [`tests/dx/fixtures/recipe_id_vectors.json`](../../tests/dx/fixtures/recipe_id_vectors.json) 釘住：改 slug 會改名所有已部署的規則與序列。

## slo_burn_rate 補充

### 運營：通知風暴抑制與吵度回顧

- **infra 事故時的通知風暴抑制（選用）**：`slo_burn="true"` 標籤是為此準備的 inhibit target discriminator——可操作範本與「為什麼不預設出貨」的取捨見[設計文件 §Alertmanager inhibit_rules 範本](../../docs/design/config-driven.md#27-三態運營模式-operational-modes)。量測永不抑制：inhibit 只擋通知，recording 與 `ALERTS` 評估照常。
- **告警吵度回顧**：讀 `ALERTS` 歷史的三條 documented queries（吵度排行／episode 數／風暴群聚）見[告警系列篇三 §6.1](../../docs/alerting-best-practices.md#61-告警吵度回顧三條-documented-queries)；SLO burn 告警可用 `{slo_burn="true"}` 過濾單看。

### cap、覆寫與低流量邊界

- **嚴重度由 recipe 固定**：fast 檔 critical、slow 檔 warning，一條宣告一定展開兩個嚴重度；不收 `threshold`。
- **cap 計 2，覆寫有代價**：一條租戶自己的宣告佔自訂告警上限 2 個名額。建議寫在 profile 讓租戶綁定（向量化、單一 shape）；租戶要不同的 `objective` 或 `min_events` 就得寫自己的 `_custom_alerts`，花 2 個名額，而且**整份取代** profile 的清單（profile 的其他 recipe 要一併照抄）；改 `min_events`（shape 的一部分）還會多一組約 12 條規則。見 [ADR-024](../../docs/adr/024-version-aware-threshold-via-dimensional-label.md) §11。
- **低流量邊界**：預設 `min_events: 10` 時，fast 檔要 5 分鐘內超過 10 個壞事件、slow 檔要 30 分鐘內超過 60 個，兩者都是「每分鐘超過 2 個壞事件」。所以**持續**低於約每分鐘 2 個請求的服務，即使 100% 錯誤也觸發不了任何一檔——這是防護照設計運作（2 個請求錯 1 個不該叫人）。slow 檔補的是**間歇性**故障（30 分鐘的總量撫平 5 分鐘窗之間的空檔），不是持續低流量。很小的服務要有意識地調低 `min_events`（最好所有租戶同一個值，shape 才維持一個），或接受持續低流量不受涵蓋。

### latency / freshness 型 SLI：instrumentation 先行（recipe 支援 deferred）

v1 的 `slo_burn_rate` 只接 availability／error-ratio 型（兩個 counter 的比率）。latency 與 freshness 型的 **recipe 支援是 defer-with-trigger**（首個客戶需求觸發，見 [ADR-024](../../docs/adr/024-version-aware-threshold-via-dimensional-label.md) §11），但 instrumentation 可以現在就鋪——等 recipe 到位時資料已在：

- **latency 型（如「95% 請求 < 300ms」）**：宣告介面的 `selectors` 同時套用分子分母，histogram 的 `le` 會污染分母——正解不是等 recipe 吃 histogram，而是**在源頭產出 counter 對**：instrument 一個 `*_slow_requests_total`（超過門檻的請求數）counter，與既有 `*_requests_total` 配對。**這其實是今天就能用的 workaround**：把「慢」定義成「壞事件」，availability 型宣告（`metric: *_slow_requests_total` / `denominator_metric: *_requests_total`、`objective: "95"`）現在就能算 latency SLO 的 burn rate——代價是門檻（300ms）燒死在 instrumentation、改門檻要改 code。
- **freshness 型（如「資料不超過 N 分鐘未更新」）**：本質是 timestamp 差值、非 counter 比率。鋪法三選一：K8s 內 batch job 完成時寫 completion-timestamp gauge 到 node-exporter **textfile collector**（job 寫 `.prom` 檔）；無常駐 exporter 的短命 job 用 **Pushgateway**；log-only 系統用 **Vector `log_to_metric`** transform 從完成 log 派生 gauge。**誠實邊界：completion-timestamp gauge 今天接不上任何 recipe**——「太舊」語意需要 `time() - gauge > N` 的時間差運算，recipe 宣告介面沒有它（這正是 freshness 型被 deferred 的原因；epoch timestamp 對靜態閾值恆真或恆假＝死告警）。過渡期要告警，得由平台側 raw rule 承接 `time() - gauge > N`，或改鋪「持續刷新的 age gauge」（值＝現在−完成時刻，需常駐程序計算）再配 `threshold` recipe。先鋪 timestamp gauge 的價值在於**資料先落 TSDB**——未來 freshness recipe 會直接消費同一 gauge。

## 編譯

```bash
make custom-alerts-compile   # _custom_alerts 宣告 → 向量化規則（編譯器；只編本 repo 的 conf.d）
```

客戶編自己的 conf.d：`da-tools compile-custom-alerts --config-dir <conf.d> --out <規則包>`，見 [cli-reference](../../docs/cli-reference.md#compile-custom-alerts)（[#4225](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4225)）。

行為驗證（promtool fire/no-fire/隔離 golden）由 pytest 驅動：
`tests/dx/test_custom_alerts_promtool.py` 編譯 [`examples/conf.d/`](examples/conf.d/) → temp pack → 跑 `promtool test rules`（promtool 不在時自動 skip）。

> 設計與 epic 拆解見 [#741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/741) / [ADR-024](../../docs/adr/024-version-aware-threshold-via-dimensional-label.md)。
