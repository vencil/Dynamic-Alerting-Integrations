# 自訂告警 recipe

> 平台沒有內建的告警，填幾個欄位就能自己加。你選一種 recipe、填指標與門檻，PromQL 由平台產生。

這頁說明有哪些 recipe、怎麼寫、有什麼限制。

| 你想要 | 看這裡 |
|---|---|
| 用表單填，不碰 YAML | [租戶入門](../../docs/getting-started/for-tenants.md) |
| 送出前先試會不會觸發 | [自訂告警規格](../../docs/design/custom-alerts.md) 與 tenant-api 的 [recipe-preview](../../components/recipe-preview/README.md) |
| 每個 recipe 編成什麼條件 | [自訂告警規格](../../docs/design/custom-alerts.md) |
| 為什麼這樣設計 | [ADR-105](../../docs/adr/105-custom-alert-engine.md) |

## 選一種 recipe

| 要問的問題 | recipe |
|---|---|
| 現在的值超過多少？（可改看一段時間的平均、最大、最小） | [`threshold`](threshold.yaml) |
| 每秒增加得太快？（counter） | [`rate`](rate.yaml) |
| 失敗佔比太高？（兩個 counter） | [`ratio`](ratio.yaml) |
| 用量佔容量太高？（兩個 gauge） | [`gauge_ratio`](gauge_ratio.yaml) |
| 比一段時間前變了多少？ | [`change`](change.yaml) |
| 照趨勢，多久內會用完？ | [`forecast`](forecast.yaml) |
| 延遲的 p99 太高？（histogram） | [`p99_latency`](p99_latency.yaml) |
| 指標不見了？ | [`absence`](absence.yaml) |
| 錯誤預算燒得太快？ | [`slo_burn_rate`](slo_burn_rate.yaml) |

點進去看必填與選填的參數、可用的值、預設與範例。

## 怎麼寫

寫在租戶自己的設定檔裡：

```yaml
tenants:
  shop-a:
    _custom_alerts:
      - recipe: rate
        name: http_5xx_spike            # 顯示用，同一租戶內不可重複
        metric: http_requests_total
        selectors: {method: "POST"}     # 標籤完全相同
        selectors_re: {status: "5.."}   # 標籤符合正則
        op: ">"
        window: 5m
        threshold: "50:warning"         # 值:嚴重度，嚴重度預設 warning
```

一組租戶共用的告警寫在 [profile](examples/conf.d/_profiles.yaml)，再讓租戶綁定。

平台依序找三個地方，**用第一個找到的，不會合併**：

1. 租戶自己的條目
2. 根目錄平台檔（例如 `_platform.yaml`）的 `tenants:` 裡，該租戶的條目
3. 租戶綁定的 profile

所以租戶一旦寫了自己的 `_custom_alerts`，profile 裡的就全部不用了，想留的要一併抄過來。⛔ 不要寫在 `_defaults.yaml`：不會生效；寫在根目錄那份的 `defaults:` 底下，還會讓整份檔作廢，其他預設閾值也跟著失效。

寫完編譯成規則：

```bash
da-tools compile-custom-alerts --config-dir <conf.d> --out <規則檔>
```

參數見 [CLI 參考](../../docs/cli-reference.md#compile-custom-alerts)；部署見 [GitOps 部署](../../docs/integration/gitops-deployment.md)。

## 限制

- **數量上限**：每個租戶的上限見 [ADR-105 §4](../../docs/adr/105-custom-alert-engine.md#4-向量化編譯規則數隨-shape-數成長)。`slo_burn_rate` 一條算兩個；來自 profile 的不算。
- **不能重複**：同一租戶、同一個形狀、同一個嚴重度只能有一條，名稱不同也算重複。只有第一條會送出，其餘丟棄並計入 `da_custom_alert_parse_errors`。
- **名稱與標籤**：`metric` 只收字母、數字與底線，且不能以數字開頭。不能過濾 `tenant`、`version`、`severity` 等平台保留的標籤。
- **分母為 0 時不觸發**：`ratio` 與 `gauge_ratio` 在分母為 0 時沒有值，`op: "<"` 也一樣。要抓「沒有流量」，用 `rate` 對分母設 `op: "<="`、`threshold: "0"`；序列整個消失才用 `absence`。
- **跨叢集的租戶**：每個叢集分開判斷，告警帶 `da_cluster`。`absence` 例外，任何一個叢集有這個指標就算存在。
- **Kubernetes 的指標**（`container_*`、`kubelet_*`、`kube_*`）沒有 `tenant` 標籤時，由 `namespace` 推得，前提是一個 namespace 只屬於一個租戶。見 [ADR-402](../../docs/adr/402-tenant-mapping-topologies.md)。

## slo_burn_rate 要知道的事

一條宣告產生兩條告警：燒得快的是 critical，燒得慢的是 warning。嚴重度固定，所以不填 `threshold`。計算方式見 [SLO 與錯誤預算](../../docs/alerting-slo-error-budget.md)。

- **流量很低的服務不會觸發**：預設要每分鐘超過 2 個錯誤。持續低於這個量的服務，即使全部失敗也不會響；調低 `min_events`，並盡量讓所有租戶用同一個值。
- **大範圍故障時想少收通知**：這兩條告警帶標籤 `slo_burn="true"`，可以在 Alertmanager 設定抑制。平台不預設啟用，因為故障期間該不該安靜由各團隊決定。範例：

  ```yaml
  inhibit_rules:
    - source_matchers:
        - alertname="MassExporterOutage"   # 換成代表整體故障的告警
        - da_migrated=""
      target_matchers:
        - slo_burn="true"
  ```

  它只擋通知，錯誤預算照常計算。沒有寫 `equal`，所以會擋下**所有租戶**的這類通知。
- **想知道哪些告警太吵**：見[告警吵度回顧](../../docs/alerting-best-practices.md#61-告警吵度回顧三條-documented-queries)。

### 延遲與新鮮度的 SLO

它只算「壞事件 ÷ 全部事件」，兩個都要是 counter。

- **延遲**（例如 95% 的請求低於 300 ms）：讓程式多輸出一個「超過 300 ms 的請求數」counter，把它當壞事件，`objective: "95"`。代價是改 300 ms 要改程式。
- **新鮮度**（例如資料不能超過 10 分鐘沒更新）：沒有 recipe 能直接用「完成時間」的 timestamp 指標；拿它配 `threshold` 會永遠觸發或永遠不觸發。改輸出一個持續更新的「資料年齡」gauge 再用 `threshold`，或由平台另寫一條規則判斷 `time() - <指標> > N`。

## 給開發者

### 哪些宣告會共用一條規則

除了門檻，其他寫進規則的參數都相同的宣告，共用同一組規則，所以規則數不隨租戶數成長。這組參數稱為 shape，識別字串是 `recipe_id`。

- **算在內**：`recipe`、`metric`、`op`、`window` 或 `horizon`、`reduce`、`quantile`、分母或容量指標、`instances`、`measure`、`min_base`、selectors、`group_by`、`for`、`min_events`。
- **不算在內**：`threshold`、`mode`、`objective`、`slo_period`。改它們不會產生新規則。

⛔ 改 `recipe_id` 的組法會讓所有已部署的規則與序列改名，由 [`recipe_id_vectors.json`](../../tests/dx/fixtures/recipe_id_vectors.json) 的測試守住。

### 檔案

`.yaml` 的 `status`、`instances`、`params` 由 [recipe 契約](../../components/threshold-exporter/app/pkg/config/recipe_contract.json)產生：改契約後執行 `make recipe-contract`。`summary`、`caveat`、`example` 是手寫的。

判定與編譯都在 [`pkg/config/`](../../components/threshold-exporter/app/pkg/config/)；觸發與不觸發的測試是 `tests/dx/test_custom_alerts_promtool.py`，用 [`examples/conf.d/`](examples/conf.d/) 當輸入（沒有 promtool 時會略過）。
