---
title: "自訂告警規格"
tags: [architecture, custom-alerts, alerting, slo, threshold-exporter, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# 自訂告警規格

> **Language / 語言：** **中文 (Current)** | [English](./custom-alerts.en.md)

> ← [返回主文件](../architecture-and-design.md)

租戶的 `_custom_alerts` 怎麼宣告與寫入、寫入時驗什麼、各 recipe 編成什麼條件、門檻與可用的值、相關告警何時觸發，都在這裡。**決定了什麼、為什麼這樣選**，以及一條宣告從設定到閾值序列到規則的完整範例，在 [ADR-105](../adr/105-custom-alert-engine.md)。各 recipe 的用途、參數與宣告語法在 [recipe 庫 README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md)。

recipe 是平台寫好的參數化告警樣板；shape（形狀）由 recipe、metric、運算子、窗口、`for` 等組成，不含閾值；宣告同一個 shape 的租戶共用一組規則，它的識別字串是 `recipe_id`。

節號與 ADR-105 相同：程式註解寫「ADR-105 §3」時，決定在 ADR 的 §3，細節在本頁的 §3。§1（版本感知閾值）、§2（告警 metadata）、§6（靜默與路由隔離）只在 ADR。

## 3. 宣告與寫入

租戶的條目取自哪一處，見 [ADR-105 §3](../adr/105-custom-alert-engine.md#3-自訂告警平台寫好的參數化-recipe租戶不寫-promql)。

**寫了但不會送出的位置與寫法**：

- `_defaults.yaml` 裡的 `_custom_alerts`（任何一層，不論在頂層或 `defaults:` 底下）：不做子樹繼承，da-guard（檢查 conf.d 的工具）報成 error。⚠️ 寫在根 `_defaults.yaml` 的 `defaults:` 底下最嚴重：整份檔解碼失敗，檔裡其他預設值也一併不送出。
- 根目錄平台檔（例如 `_platform.yaml`）頂層的 `_custom_alerts`。
- 寫成純量的 `_custom_alerts`，即使是內容為清單文字的字串：整塊不送出、計為解析錯誤，寫入關卡同樣拒絕。空字串例外，等於沒有宣告，不計錯誤。

被丟棄的條目計入 `da_custom_alert_parse_errors`。這個計數不能用來判斷已經關掉的條目（例如 `threshold: disable`）合不合法：有些錯不計入，寫入關卡與 da-guard 也一樣放行。要看 `compile-custom-alerts` 的判定，不合法的列為 `rejected`、不產生規則。編譯器對 exporter 拒收的條目印警告後跳過，其餘照常編譯。

**一組租戶共用的告警寫在 profile**：

```yaml {.quote src="rule-packs/recipes/examples/conf.d/_profiles.yaml"}
profiles:
  finance:
    _custom_alerts:
      - recipe: ratio
        name: payment_failure_ratio
        metric: payment_failed_total
        denominator_metric: payment_attempts_total
        op: ">"
        window: 5m
        threshold: "0.01:critical"
```

同一棵範例樹裡，`pay-a` 只寫 `_profile: finance`，送出 `payment_failure_ratio`；`pay-b` 綁同一個 profile 又寫了自己的清單，只送出自己的 `pending_settlements_high`。

**tenant-api 的端點**：

- `GET /api/v1/tenants/{id}/metrics` 列出最近 24 小時內帶該租戶標籤的指標，給 recipe 表單當選項。租戶可以先為之後才會出現的指標建告警，所以後端不擋不存在的指標。
- `PUT /api/v1/tenants/{id}/custom-alerts` 寫入清單。請求要帶讀取時的檔案 hash（`X-DA-Base-Hash`），檔案已被別人改過就回 409。

## 4. 向量化編譯

為什麼規則數隨 shape 數成長、有哪些護欄，見 [ADR-105 §4](../adr/105-custom-alert-engine.md#4-向量化編譯規則數隨-shape-數成長)。編譯器依 shape 把宣告分組，每個 shape 產生一組規則：

- **shape 的組成**：recipe、metric、op、window、quantile、denominator、selectors，以及 `for`、`horizon`、`min_events` 等會寫進規則的參數；完整清單見 [recipe 庫 README 的〈哪些宣告會共用一條規則〉](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md)。
- **label 過濾條件**只能寫在 `selectors`（`=`）與 `selectors_re`（`=~`）兩個 map，由編譯器組裝：檢查 key、跳脫 value，擋下 PromQL 注入。

編出的規則還有這幾個性質：

- 告警名是固定的 shape 名稱，由宣告它的租戶共用。
- 嚴重度由租戶決定，每個 shape 只產生有人宣告過的嚴重度。`slo_burn_rate` 例外，嚴重度由 recipe 固定（§11）。
- `mode`（`page` 或 `silent`）不在 shape 裡，由閾值序列經 `group_left(name, mode)` 帶成告警的標籤。同一個 shape、不同 `mode` 的兩個租戶共用一條規則，仍各自照自己的 `mode` 處理。
- 自訂告警的閾值不帶 `version` 標籤，規則把它當成 `default`。

## 5. 驗證

- **寫入時（tenant-api）**：驗格式、列舉、保留標籤、值域與每租戶上限。無效回 400 並列出違規。
- **CI**：以 `da-guard compile-custom-alerts` 對整棵樹產生規則，再以 promtool 測試。編譯器拒絕覆寫時會列出那些規則；什麼情況會被拒、怎麼處理，見 [CLI 參考的 compile-custom-alerts](../cli-reference.md#compile-custom-alerts)。

### 試算會不會觸發

portal 的自訂告警表單可以填一個測試值，當場看這條告警會不會觸發，不必先存檔。後面是 `POST /api/v1/tenants/{id}/recipe-preview`：tenant-api 檢查讀取權限後，由同一個 pod 裡的 recipe-preview 用同一套編譯器與 promtool 判定。

- **支援 `threshold` 與 `absence`**。`absence` 不看測試值，一律模擬指標不存在。其他 recipe、以及用了 `selectors_re` 的條目，回 `supported: false`，不代表寫錯。
- **它回答的是「這個值會不會越過閾值」**，不是「我會不會收到通知」：輸入是一條固定不變的假資料，不看真實指標，也不算靜默與路由。

部署、設定與判定方式見 [recipe-preview README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/recipe-preview/README.md)。

## 7. Forecast recipe

**兩種模式**：

- 有 `capacity_metric` 時是比例模式，預測「可用量 ÷ 容量」會不會低於閾值。
- 沒有時預測 gauge（可升可降的當下值）會不會越過絕對閾值。

| 項目 | 值 |
|---|---|
| `horizon`（預測多遠） | `1h` 到 `48h` 的列舉值 |
| 回看長度 | `max(2 × horizon, 1h)` |
| 冷啟動門檻 | 回看範圍內樣本數大於 3 才評估 |
| 比例模式的附加條件 | 目前的比例低於 0.5 |
| 比例模式的閾值 | 因為上一列，必須在 (0, 0.5) 之間；越界的條目 tenant-api 拒收、exporter 不送出 |

例如比例模式 `horizon: 4h`，編出的規則是 `predict_linear(…[28800s], 14400)`（回看 8 小時、預測 4 小時），並帶 `< 0.5` 與 `count_over_time(…[28800s]) > 3` 兩個條件。

**`for`** 限定為 `0s`、`1m`、`5m`、`15m`、`30m`、`1h`，預設 `1m`。

## 8. Recipe 生命週期

三種狀態的意義與 eol 擋什麼，見 [ADR-105 §8](../adr/105-custom-alert-engine.md#8-recipe-生命週期activedeprecatedeol)。

編譯器為每個使用中的 shape 與嚴重度產生 `custom_recipe_info{recipe_id, severity, recipe, status}`，接上用量就看得到退役的進度：

```promql
count by(recipe_id)(count by(recipe_id, tenant)(user_threshold{component="custom"}))
  * on(recipe_id) group_left(recipe, status) max by(recipe_id, recipe, status) (custom_recipe_info)
```

## 9. recipe 契約檔的產生物

recipe 契約檔 `recipe_contract.json` 的副本都由 `scripts/tools/dx/gen_recipe_contract.py` 產生，`--check` 比對到差異就紅：

| 產生物 | 用途 |
|---|---|
| `docs/schemas/tenant-config.schema.json` 的自訂告警條目定義 | 編輯器提示、schema 檢查 |
| portal 的 `recipe-enums.json`、`recipe-status.json` | recipe 表單的選項與狀態標示 |
| `rule-packs/recipes/*.yaml` 的狀態、多實例語意與參數說明 | 給人讀的說明 |
| `.github/custom-rule-policy.yaml` 的 forecast 最長回看 | 自訂規則 lint 的查詢範圍上限 |
| `scripts/tools/_lib_constants.py` 的格式常數 | Python 工具的格式檢查 |

## 10. 磁碟與 PVC 告警

| 要問的 | 用哪個 recipe |
|---|---|
| 現在用了多少比例（已用 ÷ 容量） | `gauge_ratio`（[ADR-100](../adr/100-gauge-ratio-recipe.md)） |
| 照趨勢何時寫滿 | `forecast` 的比例模式 |
| 剩餘 bytes 低於某個值 | `threshold` |
| IOPS、吞吐 | `rate` |

- **粒度**：容量指標 `kubelet_volume_stats_*` 每顆 PVC 一組序列，前提與抓取設定見「磁碟與端點告警」的[磁碟快滿](../integration/infrastructure-and-endpoint-alerts.md#磁碟快滿)。I/O 指標 `container_fs_*` 是每個容器一組，它看不到什麼（特定 PVC、NFS 這類網路儲存）見同頁的[磁碟讀寫異常](../integration/infrastructure-and-endpoint-alerts.md#磁碟讀寫異常)。
- **`group_by`** 只收 `persistentvolumeclaim` 這一個值，`absence` 與 `slo_burn_rate` 不支援。
- **`CustomRecipeDiskInert`** 在 15 分鐘後觸發並送給租戶。常見原因與怎麼查，見[出問題時](../integration/infrastructure-and-endpoint-alerts.md#收到-customrecipediskinert-時)。
- CI 另以 `check_scrape_reachability.py` 確認規則用到的每個指標，都有 repo 裡的抓取設定收進來。

## 11. SLO burn-rate recipe

```yaml {.quote src="rule-packs/recipes/examples/conf.d/shop-a.yaml"}
      - recipe: slo_burn_rate
        name: checkout_availability
        metric: checkout_requests_errors_total
        denominator_metric: checkout_requests_total
        objective: "99.9"
```

`metric` 是壞事件的 counter，`denominator_metric` 是總事件的 counter，`objective` 是 SLO 目標百分比。編出兩條告警：

| 檔 | 嚴重度 | 錯誤率閾值（30 天預算） | 觸發條件（要同時成立） |
|---|---|---|---|
| fast | critical | 14.4 × 0.001 = 0.0144 | 1h 與 5m 的錯誤率都超過，且 5m 內壞事件多於 10 個 |
| slow | warning | 6 × 0.001 = 0.006 | 6h 與 30m 的錯誤率都超過，且 30m 內壞事件多於 60 個 |

- **`objective`** 是 (0, 100) 之間的字串，寫 `"disable"` 停用。原始值另送成 `user_slo_objective`，供儀表板與除錯。
- **倍數與 `slo_period`**：倍數怎麼由預算消耗率導出，見 [SLO 與錯誤預算 §4.2](../alerting-slo-error-budget.md#42-burn-rate量燒的速度而不是燒沒燒)；`slo_period`（`28d` 或 `30d`，預設 `30d`）各自的倍數見[同頁 §5.1](../alerting-slo-error-budget.md#51-把-4-配方變成一條宣告slo_burn_rate)。
- **`min_events`**：上表是預設值下的門檻。它怎麼換算到 slow 檔見[同頁 §5.1](../alerting-slo-error-budget.md#51-把-4-配方變成一條宣告slo_burn_rate)，流量持續很低的服務怎麼設也在那裡。
- **規則數**：每個 shape 12 條，其他 recipe 宣告一種嚴重度時是 4–6 條。
- **多叢集時逐叢集判斷**：錯誤率與壞事件數按 `da_cluster`（叢集身分的標籤）分開算，各條件要在同一個叢集同時成立。
- **維護期間只停告警，不停量測**：錯誤率與壞事件數照常記錄。
- **嚴重度去重**：兩檔帶同一個 `metric_group`，同時觸發時 critical 壓下 warning 的通知。
- **大範圍故障時想少收通知**：這兩條告警帶標籤 `slo_burn="true"`，可以在 Alertmanager 設定抑制。平台不預設啟用，因為故障期間該不該安靜由各團隊決定：

    ```yaml
    inhibit_rules:
      - source_matchers:
          - alertname="MassExporterOutage"   # 換成代表整體故障的告警
          - da_migrated=""
        target_matchers:
          - slo_burn="true"
    ```

    它只擋通知，錯誤預算照常計算。沒有寫 `equal`，所以會擋下**所有租戶**的這類通知。要加進本 repo 的 `try-local/alertmanager.yml` 或 `k8s/` 的 Alertmanager 設定，會被 `tests/alertmanager-inhibit` 擋下：那兩份的抑制規則都必須限定在同一個租戶。

## 規則載入

`make configmap-assemble` 執行的是 `da-guard confd-split --custom-alert-rules configmap`，規則寫進 ConfigMap `prometheus-rules-custom-alerts`，部署細節見 [GitOps 部署](../integration/gitops-deployment.md#不用-init自己切設定)。

規則沒載入，或編譯的來源不是 exporter 實際載入的 conf.d，持續 15 分鐘時，平台 pack 的 `CustomAlertRulesNotLoaded` 會觸發，指出缺哪個 shape 的哪個嚴重度。它發現不了兩種情形：

- 它只看評估它的那個 Prometheus：規則拆到各叢集時（[ADR-401](../adr/401-multi-cluster-deployment.md)），邊緣漏載入不會被它發現。
- 錄製規則與告警規則分成兩個檔時，只載入前者也不會。

## 實作位置

| 本文用語 | 程式碼 |
|---|---|
| 條目的判定、每租戶上限 | `components/threshold-exporter/app/pkg/config/custom_alert.go`、`recipe_kind.go` |
| recipe 契約檔 | 同目錄的 `recipe_contract.json`、`recipe_contract.go` |
| 編譯器 | 同目錄的 `custom_alert_compile.go`；子命令 `cmd/da-guard/compile_custom_alerts.go`；Python 入口 `scripts/tools/dx/compile_custom_alerts.py` |
| tenant-api 改 YAML、擋 eol 擴張 | `components/tenant-api/internal/customalerts`；端點 `internal/handler/tenant_custom_alerts.go` |
| metric 名稱提示 | `components/tenant-api/internal/handler/discovery.go`、`internal/federation/fedpolicy/discovery.go` |
| 規則的觸發與不觸發測試 | `tests/dx/test_custom_alerts_promtool.py`、`tests/rulepacks/rule-pack-custom-alerts_test.yaml` |
