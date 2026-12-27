---
title: "ADR-105: 自訂告警引擎——租戶選 recipe、填參數，平台編成告警規則"
tags: [adr, threshold-exporter, custom-alerts, alerting, slo, gitops]
audience: [platform-engineers, contributors, sre]
version: v2.9.0
lang: zh
id: ADR-105
tracking_kind: adr
status: accepted
domain: threshold-exporter
created_at: 2026-05-30
updated_at: 2026-12-25
---

# ADR-105: 自訂告警引擎——租戶選 recipe、填參數，平台編成告警規則

> **Language / 語言：** **中文 (Current)** | [English](./105-custom-alert-engine.en.md)

## 狀態

**Accepted**（2026-05-30）

## 決策摘要

**標準 rule pack（平台出貨的告警規則）涵蓋不到的告警，租戶從平台寫好的 recipe（參數化的告警樣板）選一種、填參數，平台把它編成 Prometheus 規則。租戶只寫 YAML，不寫 PromQL（Prometheus 的查詢語言）。**

## 背景

標準 rule pack 涵蓋不到各領域與應用層的告警，租戶需要能自訂，但不能因此被迫寫 PromQL。SLO（服務水準目標）的 burn rate（錯誤預算的消耗速度）是最明顯的例子：從一張 SLO 表格到正確的規則，要經過多窗口、倍數換算、條件合成與低流量防護，適合由平台包成 recipe。

## 決策

閾值與規則分兩條路走，在 Prometheus 會合：threshold-exporter 把租戶填的閾值送成 `user_threshold` 序列；編譯器為每一種告警形狀產生一組所有租戶共用的規則，規則以 `tenant` 標籤配對各租戶自己的閾值。租戶維護期間不觸發。

### 範例

租戶設定（開發範例 conf.d 裡的 `db-b`，節錄）：

```yaml {.quote src="components/threshold-exporter/config/conf.d/db-b.yaml"}
tenants:
  db-b:
# ...
    _custom_alerts:
      # threshold (page): MariaDB connection count climbing toward the cap.
      - recipe: threshold
        name: mariadb_conns_high
        metric: mysql_global_status_threads_connected
        op: ">"
        window: 5m
        threshold: "150:warning"
        mode: page
```

threshold-exporter 送出的閾值序列：

```text
user_threshold{component="custom",metric="mysql_global_status_threads_connected",mode="page",name="mariadb_conns_high",recipe_id="threshold__mysql_global_status_threads_connected__gt__w5m__for1m",severity="warning",tenant="db-b"} 150
```

編譯器為這個形狀產生的告警規則（節錄；`make configmap-assemble` 對部署的 conf.d 產出同樣的規則）：

```yaml {.quote src="rule-packs/recipes/examples/rule-pack-custom-alerts.yaml"}
      - alert: Custom_threshold__mysql_global_status_threads_connected__gt__w5m__for1m
        expr: custom:threshold__mysql_global_status_threads_connected__gt__w5m__for1m:warning:core
        for: 1m
        labels:
          severity: warning
          maintenance: mute
          alert_source: tenant
          tenant: '{{ $labels.tenant }}'
          recipe: threshold
          component: custom
          mode: '{{ $labels.mode }}'
```

`recipe_id` 是這條告警的 **shape**（形狀）的識別，由 recipe、metric、運算子、窗口、`for`（條件要持續多久才觸發）等組成。宣告同一個 shape 的租戶共用這條規則，閾值不在 shape 裡。

### 1. 版本感知閾值

見 [ADR-102](102-version-aware-thresholds-via-a-version-label.md) §1。

### 2. Rule pack 的版本處理與告警 metadata

見 [ADR-102](102-version-aware-thresholds-via-a-version-label.md) §2。自訂告警的 metadata（runbook_url、owner、tier）同樣走 annotation。

### 3. 自訂告警：平台寫好的參數化 recipe，租戶不寫 PromQL

- **recipe 庫**：每種 recipe 一份給人讀的說明，總表在 [recipe 庫 README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md)。*取捨*：表達力受 recipe 庫限制，換來合法的參數一定產生合法的 PromQL。
- **宣告位置：每個租戶只取一處宣告，不合併**。exporter 依序找：租戶自己的 `_custom_alerts`、根目錄平台檔（例如 `_platform.yaml`）`tenants:` 底下該租戶的條目、租戶綁定的 profile（可由多個租戶共用的一份設定），取到第一處就停。
- **`_defaults.yaml` 與根目錄平台檔頂層的 `_custom_alerts` 都不送出**。寫在根目錄 `_defaults.yaml` 的 `defaults:` 底下更嚴重：整份檔作廢，其他預設閾值也不送出。一組租戶共用的告警寫在 profile。
- **編譯器編的就是 exporter 送出的清單**。條目合不合法、是否重複、它的 recipe_id 與 PromQL，由同一份 Go 程式決定（§9），不會有「閾值送出了、卻沒有對應規則」的條目。
- **metric 名稱提示**：tenant-api 列出最近 24 小時內帶該租戶標籤的指標，給 portal 的 recipe 表單當選項；不在清單上的也可以填。每次都向 Prometheus 重查，不另存清單。查詢的租戶條件由後端組出，租戶只能給受字元集限制的名稱前綴，看不到別的租戶的指標；流量由 API 既有的每呼叫者限流擋，不另設一道。
- **寫入由後端負責**：portal 只送 JSON，由 tenant-api 改 YAML 並保留註解；檔案在讀取之後已被別人改過就拒絕。

寫錯位置的後果、profile 的範例與 API 的細節見[自訂告警規格 §3](../design/custom-alerts.md#3-宣告與寫入)。

### 4. 向量化編譯：規則數隨 shape 數成長

編譯器為每個 shape 產生一組規則，以「指標 `> on(tenant) group_left(name, mode)` 閾值」涵蓋所有宣告它的租戶，所以規則數跟著 shape 數走，不跟著租戶數走。

這只對共用同一個指標的租戶成立：租戶 A 的 `order_created_total` 與租戶 B 的 `payment_failed_total` 一定是兩組規則。[benchmarks.md](../benchmarks.md) 量到的「規則數不隨租戶數成長」因此只適用標準 rule pack，自訂告警要靠護欄：

- **每租戶上限 20 列閾值**：`slo_burn_rate` 一條算兩列，停用的與來自 profile 的不算。超過時 tenant-api 拒收寫入，da-guard 在 CI 擋（`custom_alert_over_cap`）。
- **編譯結果的檢查**：CI 以 promtool（Prometheus 的規則檢查工具）對各 recipe 編出的規則跑觸發與不觸發的測試，並確認 commit 的規則包與 conf.d 一致。
- **全域規則數預算還沒做**：數值要以實測的規則評估時間反推。

### 5. 驗證雙層：同一份 Go 程式，寫入時看單一租戶、CI 看整棵樹

寫入時，tenant-api 驗這個租戶的 `_custom_alerts`，無效就拒收，壞的輸入進不了 repo。exporter 逐筆判定同一份規則，一筆寫錯只有那一筆不送出。CI 對整棵樹產生規則，再跑 §4 的測試。

- **recipe 契約沒有的欄位也算無效**：略過它，送出的就是少了那個設定的另一條告警。
- **編譯器不認得某筆宣告的 recipe、欄位或列舉值，而覆寫會刪掉同 recipe、同 metric 的現有規則時，拒絕覆寫**：那通常是工具版本較舊，不是規則包過期。代價是一筆這樣寫錯的宣告會擋住整棵樹重編，直到它被修正；經 tenant-api 寫入的不會走到這一步。

*取捨*：tenant-api 與 exporter 的映像不帶 promtool。租戶不寫 PromQL，promtool 能多抓到的只有樣板本身的錯，那是平台的問題，留給 CI。需要整棵樹的檢查也只在 CI 做：tenant-api 本機的樹在 GitOps 同步前不是最新的，拿它判斷會誤放。

驗哪些項目見[自訂告警規格 §5](../design/custom-alerts.md#5-驗證)。

### 6. 靜默與路由隔離

- **`mode: silent` 用 sentinel 加 inhibit，不路由到空的 receiver**，與 [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) 相同：sentinel 是專門用來抑制別的告警的告警，inhibit 是 Alertmanager「來源告警存在時，壓下目標告警的通知」的規則。編譯器產生 `CustomRecipeSilent`，每個靜默的（租戶、告警名）一條，只壓下那一條的通知。被壓下的告警仍在 Prometheus 的 `ALERTS` 序列裡，所以 `silent` 等於只在儀表板上看得到。
- **路由隔離**：每條自訂告警帶 `component: custom`，由 Alertmanager 專用的路由收走，不往下傳（`continue: false`），租戶的告警風暴灌不進平台值班的管道。有設 `_routing` 的租戶送到自己的 receiver；沒設的落到 `custom-alerts-firehose`，它沒有通知出口，告警只在 Alertmanager UI 與 `ALERTS` 看得到。

### 7. Forecast recipe：預測趨勢多久後耗盡

`forecast` 回答「照目前趨勢，N 小時內會不會耗盡」。直接用 `predict_linear`（線性外插）容易誤報，所以平台把誤報來源先擋掉：

- **回看長度由平台推導**：租戶只選 `horizon`（預測多遠），因為回看長度最容易設錯。
- **樣本太少時不評估**：避免剛部署時斜率亂跳。
- **預測「可用量 ÷ 容量」時，還要求目前已低於 0.5**：擋掉容量充足的磁碟上的寫入突波。

**`for` 是 shape 的一部分。** 它是規則的固定屬性，無法像 `mode` 一樣由資料帶進來；不放進 shape，共用規則的兩個租戶就會有一個的 `for` 被忽略。它只收列舉值，shape 數才不會因任意值膨脹。

兩種模式、推導公式、門檻與列舉值見[自訂告警規格 §7](../design/custom-alerts.md#7-forecast-recipe)。

### 8. Recipe 生命週期：active、deprecated、eol

recipe 的狀態決定租戶能不能繼續用：

- **active**：正常使用。
- **deprecated**：照常編譯、仍可新增，編譯器印警告、portal 標示。
- **eol**：既有宣告照常編譯，退役一個 recipe 不會刪掉已部署的告警；但寫入時擋下擴張。

**eol 只擋擴張。** 一次寫入裡，使用某個 eol recipe 的條目數不得超過檔案現況：擋新增與換成另一個 eol recipe，放行改參數、改名與刪除。刻意不擋「任何含 eol recipe 的寫入」，否則一個兩年前留下的 eol recipe 會擋住租戶在事故中新增救急告警。擋在寫入端，因為只有 tenant-api 同時看得到現況與將寫入的內容；CI 分不出哪些是新宣告，只能警告。

**eol 不是緊急下線。** 有害的 recipe 要立即停用，就從 recipe 契約檔（§9）刪掉它：使用它的條目會被當成未知 recipe，閾值不再送出、規則不再產生，新的寫入也被拒收。

退役進度怎麼查見[自訂告警規格 §8](../design/custom-alerts.md#8-recipe-生命週期)。

### 9. Recipe 規則只有一份：Go 實作與 recipe 契約檔

tenant-api 的寫入檢查、exporter 送出閾值、CI 編譯規則、recipe-preview（以近期資料試算一條 recipe 會不會觸發的服務），判斷「合不合法、算哪個 shape、產生什麼 PromQL」都用同一份 Go 程式（`components/threshold-exporter/app/pkg/config/`），不靠多份實作加比對測試：比對只能抽樣，抽不到的地方會各自演變。portal 的表單在瀏覽器裡只做即時提示，合不合法以 tenant-api 為準。

規則裡的**資料**（各 recipe 的欄位、列舉、預設值、格式、值域、生命週期狀態、每租戶上限、參數說明）寫在同一個目錄的 recipe 契約檔 `recipe_contract.json`，編譯時嵌進執行檔。其他地方的副本都由它產生，比對到差異就紅，清單見[自訂告警規格 §9](../design/custom-alerts.md#9-recipe-契約檔的產生物)。

### 10. 磁碟與 PVC 告警

磁碟與 PVC（Kubernetes 的持久磁碟）的告警用既有的 `gauge_ratio`、`forecast`、`threshold`、`rate`；哪個問題用哪一個、指標的粒度與抓取，見[自訂告警規格 §10](../design/custom-alerts.md#10-磁碟與-pvc-告警)。IOPS 與吞吐的指標對不到特定 PVC，在 NFS 這類網路儲存上一直是 0，這時 `rate` 告警不會響。

⚠️ **不要用 `ratio` 算使用率。** 它除的是兩個 counter（只增不減的累計值）的增率，用在磁碟容量這種 gauge 上，分母的增率接近 0 而被濾掉，告警永遠不響，也不報錯。

- **前提**：PVC 的 CSI driver（儲存驅動程式）要實作 `NodeGetVolumeStats`，kubelet 才會送出容量指標。
- **租戶歸屬**：平台抓取的這類指標只帶 `namespace`，編譯出的規則從它推出租戶，一個 namespace 對一個租戶（[ADR-402](402-tenant-mapping-topologies.md)「基礎設施指標的租戶歸屬」）。
- **逐顆判斷**：寫 `group_by: [persistentvolumeclaim]`（`absence` 與 `slo_burn_rate` 不支援），任一顆達標就觸發，告警標出是哪一顆。不寫的話，`forecast` 的比例模式會先把整個租戶加總，99% 滿的 10GB 小碟會被 10% 滿的 500GB 大碟蓋住。
- **看不到資料時要出聲**：租戶宣告了磁碟 recipe、Pod 在跑，但該叢集沒有它的容量指標，`CustomRecipeDiskInert` 會觸發並送給租戶。

### 11. SLO burn-rate recipe

SLO（服務水準目標）burn rate 是錯誤預算的消耗速度：1 代表剛好在期限內用完，14.4 代表 30 天的預算約兩天燒光。`slo_burn_rate` 讓一條宣告展開成 Google SRE Workbook 第 5 章的多窗口告警。租戶只給壞事件與總事件兩個 counter，以及 SLO 目標百分比 `objective`。

- **編出兩條告警**：fast 是 critical，slow 是 warning。每一條都要長、短兩個窗口的錯誤率同時超過閾值，且短窗口內的壞事件夠多。
- **`objective` 取代 `threshold`**：exporter 算好閾值才送出，所以改 objective 不會產生新規則。
- **`min_events` 是低流量防護**：少量請求裡錯一兩個不該叫醒人。它在 shape 裡，改它會多一組規則。
- **建議用 profile 共用**：租戶要不同的 objective 就得寫自己的清單，花掉 2 個名額，並整份取代 profile 的清單。
- **基礎設施整體故障**：告警帶 `slo_burn: "true"`，可以當 inhibit 的目標。這時該不該靜音是組織決策，平台只提供範本（[recipe 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md#slo_burn_rate-要知道的事)），不預設啟用。

宣告範例、兩檔的窗口與閾值、參數見[自訂告警規格 §11](../design/custom-alerts.md#11-slo-burn-rate-recipe)。

已知限制：

- **只支援「壞事件 ÷ 總事件」這一型**（availability）。延遲分位數型要讓分子分母用不同的條件，但 `selectors` 同時套在兩邊；資料新鮮度型是時間差，不是比率。兩者等第一個客戶提出需求再做。
- **兩檔是刻意簡化**：Workbook 裡 6 倍那一檔也叫醒人，這裡降為 warning，因為照這個速度 30 天的預算還有 5 天才燒光，當天處理即可。
- **portal 沒有這個 recipe 的表單**，只提示直接寫 YAML；平台也不附 SLO 儀表板，不代管錯誤預算政策。表單等第一個客戶實際使用這個 recipe 再做，儀表板在表單之後；四檔全譜等第一個客戶要求更細的分級。

## 後果與已知限制

- ⚠️ **編出的規則要由部署者載入 Prometheus。** `make configmap-assemble` 把規則與設定從同一棵 conf.d 一起產出，參考部署已掛載這個 ConfigMap；自己的 Prometheus 要自行掛載。沒載入時閾值照送、規則不存在，告警永遠不觸發；編譯的來源不是 exporter 實際載入的 conf.d 時，shape 對不上，結果相同。平台 pack 的 `CustomAlertRulesNotLoaded` 會報這兩種情況，但有發現不了的情形，見[自訂告警規格〈規則載入〉](../design/custom-alerts.md#規則載入)。
- **改 `mode` 或 `name` 時，那一條告警會短暫暫停。** 這兩個值是告警的標籤，exporter 的幾個副本要送出一致的值，規則才採用。正常約一兩分鐘；有副本卡在舊設定時會一直暫停，`CustomAlertReplicasDisagree` 在不一致持續 10 分鐘後觸發。
- **同一個租戶、同一個 shape、同一個嚴重度只能有一條。** 重複時 exporter 只送第一條。

## 考慮過的替代方案

| 方案 | 為什麼不採用 |
|---|---|
| 租戶直接寫 PromQL，或給一個受限的查詢語言 | 違反只宣告的約束，也要重新評估跨租戶隔離（[ADR-108](108-cross-tenant-query-isolation-for-tenant-custom-alerts.md)） |
| `_defaults.yaml` 裡的宣告套用到整棵子樹 | 一條 recipe 會同時對整棵子樹生效，而租戶要怎麼選擇不套用沒有定義 |
| 編譯器另外實作一份判定，或保留 Python 編譯器再用比對測試對齊 | 兩份實作各自演變，比對只能抽樣 |
| 契約檔改用 JSON Schema，由 Go 讀 | Go module 沒有 JSON Schema 函式庫；schema 是產生物，由它驅動程式等於把方向倒過來 |
| `_custom_alerts` 從清單改成以名稱為 key | 影響 exporter、tenant-api、portal 與編譯器；只取一處來源，也不需要依名稱合併 |
| SLO：租戶自己拼多條 `ratio` | recipe 之間不能用「而且」合成條件，一個 SLO 還要吃掉好幾個名額 |
| SLO：採用 Sloth 或 Pyrra（由 SLO 宣告產生規則的開源工具） | 每個 SLO 產生各自的規則，不能由租戶共用，也繞過 conf.d 與嚴重度去重 |
| SLO：在 PromQL 裡由 objective 算閾值 | 倍數要寫進規則，`slo_period` 就變成 shape 的一部分 |

## 相關

- [自訂告警規格](../design/custom-alerts.md) — 宣告、驗證、各 recipe 的參數與門檻、產生物與實作位置
- [ADR-100](100-gauge-ratio-recipe.md)、[ADR-101](101-change-recipe.md) — `gauge_ratio` 與 `change` recipe 的決策
- [ADR-204](204-config-diff-compares-rendered-output.md) — conf.d 變更的影響
- [Recipe 預覽設計](../design/recipe-would-fire-preview.md) — recipe-preview 服務
- [#741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/741) — 自訂告警；[#692](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/692) — 磁碟告警；[#1092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1092) — SLO burn-rate
