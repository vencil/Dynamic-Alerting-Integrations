---
title: "Runtime Canary 設計 — 自訂告警編譯管線的端到端活性保證"
tags: [architecture, alerting, canary, self-liveness, design]
audience: [platform-engineer, sre]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# Runtime Canary 設計

> **Language / 語言：** **中文 (Current)** | [English](./runtime-canary.en.md)

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

> ← [返回主文件](../architecture-and-design.md)
>
> **相關**：[ADR-106 告警平面自我存活性](../adr/106-alerting-plane-self-liveness.md)。本文是該 ADR〈還沒做、各自的觸發條件〉表中 **runtime canary** 項的**設計就緒 (design-readiness)** 產出——常駐部署仍 defer，觸發條件見文末。

## 它補的盲點

平台對「自己的告警平面會不會無聲死掉」已有兩道防線，但**都看不到**租戶**自訂告警**那條編譯管線：

| 既有防線 | 證明什麼 | 看**不到**什麼 |
|---|---|---|
| **Watchdog**（[ADR-106](../adr/106-alerting-plane-self-liveness.md)，`vector(1)` + 外部 dead-man's-switch） | Prometheus 引擎活著、且 Alertmanager → receiver 投遞鏈通 | 引擎活著、但租戶自訂告警的**資料側/規則側**悄悄斷了 |
| **pint**（CI 規則靜態檢查） | 規則在**作者時**語法/語意正確（如聚合不會砍掉 template 用到的 label） | 部署後的**執行期**——規則有沒有真的拿到資料、有沒有被載入 |

兩者之間有一條**端到端的活性**沒有人守：

```
租戶 conf.d 宣告 → threshold-exporter 發 user_threshold{component="custom"} →
  Prometheus scrape → compile_custom_alerts 產出規則 → Prometheus 載入並評估 →
  Alertmanager 路由
```

這條鏈的**任何一環**靜默斷掉，症狀都一樣：**告警不再觸發**——而「沒有告警」和「一切健康」長得**一模一樣**。具體的靜默死法（本 repo 都踩過或可預期）：

- exporter 停止發 `user_threshold`（conf.d parse 壞了、[#741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/741) collector 例外）→ 規則的 threshold 側永遠空 → join 永遠空。
- 編譯器產出空集合 / drift（規則被改沒了，但沒人發現）。
- scrape gap（exporter 還活著但 Prometheus 抓不到）。
- 規則沒被 Prometheus 載入（rule-pack 投影 / reload 壞了，[#731](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/731)-class 的 silent-strip）。

Watchdog 是平台的「心跳脈搏」，但它是一條 `vector(1)` 平台規則——**不經過**上面那條租戶編譯鏈，所以抓不到這些。**這正是 runtime canary 存在的理由。**

## 設計：常駐假租戶 + 必觸發 + dead-man's-switch

canary 不是新機制，而是把平台**既有**的自訂告警管線**拿來當探針**——這是它的價值所在：它走**完全相同**的那條鏈，所以鏈斷在哪都抓得到。

1. **一個保留的假租戶**（如 `platform-canary`），在 conf.d 宣告一條**必觸發**的 `threshold` recipe：對一個恆定為 1 的 heartbeat gauge 設 `> 0`——`1 > 0` 永遠成立，所以 canary 的 `Custom_` 告警**持續觸發**。
2. **`mode: silent`**：canary 永遠不 page 真人——它只是一條 dashboard-only 的 `ALERTS` series（經 ADR-103 sentinel + inhibit 抑制通知，不是 route-to-null）。**它的「存在」本身沒有意義；有意義的是它「消失」。**
3. **dead-man's-switch meta-alert** `CustomAlertPipelineCanaryDown`：當這條必觸發告警**停止**時 page NOC。

```yaml
# conf.d/platform-canary.yaml — 保留租戶，走真實 GitOps 編譯鏈
tenants:
  platform-canary:
    _custom_alerts:
      - recipe: threshold
        name: pipeline_heartbeat
        metric: canary_pipeline_heartbeat   # 平台恆定發 1 的 heartbeat
        op: ">"
        window: 5m
        threshold: "0:warning"
        mode: silent                        # 永不 page；只當 dashboard series
```

meta-alert 是一條**手寫的平台規則**（不是編譯產出），且**刻意盯 canary 的 core recording rule**，而非 `ALERTS{...}`：

```yaml
- alert: CustomAlertPipelineCanaryDown
  expr: absent(custom:threshold__canary_pipeline_heartbeat__gt__w5m__for1m:warning:core{tenant="platform-canary"})
  for: 5m          # 須 > canary 的 for:1m + scrape/eval 餘裕
  labels: { severity: critical, component: platform-canary }
```

為何盯 core record 而非 `absent(ALERTS{...})`：(a) `absent(ALERTS)` 會把 matcher label（`alertstate="firing"` + 一個內嵌的 `alertname`）漏到 meta-alert 上；(b) 若用 tenant-wide 的 `ALERTS{tenant="platform-canary"}` matcher，**`CustomRecipeSilent` sentinel 也會為這個租戶觸發**（它只看 `user_threshold` 存不存在），於是 heartbeat scrape 斷了、core 沒了，但 sentinel 還在 → matcher 仍被滿足 → **漏報**。盯 core record 的 `absent()` label 乾淨，且 exporter 停發 / scrape gap / **該規則**被編譯漂移掉這幾類靜默死亡都抓得到。

> **為何不把 `absent()` 乘上恆存指標來「錨定標籤」**：有人會建議寫成 `absent(…core…) * on() group_left() (up{job="prometheus"}*0+1)` 以繼承拓樸 label。**不採**——dead-man's-switch **絕不能依賴一個正向訊號存在**：當 Prometheus 自我 scrape `up{job="prometheus"}` 也在同一場故障中消失時，乘算結果變空 → meta-alert **不觸發**，正好在最該觸發時自廢；且 HA 下 `up` 為多 series → many-to-one join 報錯。本設計也**無此需求**：core 已 `by(tenant)` 聚合（沒有拓樸 label 可掉），而 `cluster` 等 external_labels 由 Prometheus 送往 Alertmanager 時**對 present/absent 一律均勻附加**，不存在 present/absent 間的 label 漂移。

> **誠實邊界（兩個它抓不到的情形）**：(1) meta-alert 自己也是經**同一條** rule-pack 投影載入的內部規則，所以「**整份** rule-pack 載不進來」這種失敗會**同時**讓 canary core 與 meta-alert 一起消失——這個「誰看守看守者」的遞迴盲點由 Watchdog 的**外部** dead-man's-switch 補（見下節分工）；canary 守的是「Prometheus 規則照常載入、但**該租戶的資料 / 該規則**這條路斷掉」的較窄情境。(2) core 帶 `unless … user_state_filter{filter="maintenance"}`，所以保留 canary 租戶若被誤置入 maintenance，core 會消失 → meta-alert **誤觸**——故保留租戶須一併排除於 maintenance window（見範圍邊界）。

## 為什麼 config 放 `conf.d/` GitOps，不寫死 `k8s/`

這是本設計唯一一個**有兩種看似合理選擇**的決策，結論由 canary 的目的反推：

- **寫死 `k8s/`（raw PrometheusRule / 直接塞 configmap）** → **繞過** conf.d scanner、編譯器、configmap regen——而這三個正是**最可能靜默壞掉**的環節。編譯器全死了 canary 還在燒 → **false green**，退化成「第二個 Watchdog」（只證 Prometheus→AM，Watchdog 已覆蓋）→ **失去意義**。
- **`conf.d/` GitOps + 保留租戶**（本設計）→ 走**真實**那條鏈，任一環斷 → canary 停 → meta-alert page。這才是 canary 的價值：**dogfood 它要守護的那條 pipeline**。

實務上，production 的 SSOT 是 [`components/threshold-exporter/config/conf.d/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/config/conf.d)——**exporter 與編譯器共用同一份 conf.d**（否則 `recipe_id` 對不上 emit）。保留租戶就是這裡的一個檔案，與真實租戶**零差別**地流過管線。

## 它跟 Watchdog / pint 的分工（互補，非重疊）

| 層 | 守護對象 | 機制 | 誰 page |
|---|---|---|---|
| **pint** | 規則**作者時**正確性 | CI 靜態檢查 | CI 擋 PR |
| **Watchdog** | **引擎**活性（Prometheus 評估 + AM 投遞） | `vector(1)` → 外部 DMS | 外部 dead-man's-switch |
| **runtime canary** | 租戶自訂告警的**編譯→投遞**執行期活性 | 常駐假租戶必觸發 → `absent()` meta-alert | meta-alert（內部，但盯的是被守護鏈本身） |

canary 由**同一個** single-replica Prometheus 評估——它守的是「引擎活著、但租戶編譯鏈悄悄斷了」這個 Watchdog 看不到的**較窄**情境。「整個 Prometheus 死掉」仍是 Watchdog + 外部 DMS 的職責。三者**疊起來**才完整：作者時 → 引擎 → 租戶管線。

## 「壞租戶隔離」——誠實的兩層說明

ADR-106〈還沒做〉表原本把 canary 的信任資產寫成：「故意注入一個損壞的租戶設定，canary 仍**成功編譯**、繞過單點錯誤、正確送出」。這句話寫下當時對照程式碼是**錯**的（編譯彼時整批 fail-closed，一個壞租戶讓所有人一起紅）；[#1008](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1008) 把編譯器改為 per-recipe fail-soft 後，它才真的在**編譯層**成立（現在逐條判定的是 exporter，見第一層）。但單句敘述仍掩蓋了結構——本平台的「壞租戶不拖垮好租戶」其實是**兩個不同的層**達成的，不是「壞的還能編譯」（壞 recipe 從不編譯，是被 exporter 拒收）：

**第一層 — exporter 逐條判定、編譯器只編 exporter 的判定 + 租戶可定位。** 編譯**不是**整批 fail-closed（舊行為：一個 schema 損壞的租戶設定讓**整個** `compile_custom_alerts.py` 回 exit 2——等於任一租戶的壞設定都能弄紅共用 CI gate、擋下**所有**租戶的 PR merge，一種跨租戶 availability DoS；[#1008](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1008) 起改為逐 recipe 處理）。判定一條 recipe 的是 **exporter**，不是編譯器（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)）：exporter 的 resolver 逐條判定每個租戶 `_custom_alerts` 的每一條——收下（`served`）、停用（`disabled`：給了值就會收下的那種）、拒收（`rejected`：缺必要欄位、非法 shape 參數如非法 window 或非法的 threshold severity 標記），或因與前面某條同 shape 同 severity 而丟掉（`duplicate`）——`da-guard served-values` 的 `custom_alerts` 逐條列出這些判定。編譯器編的就是這份判定（`da-guard compile-custom-alerts`，與 exporter 是同一份 Go 程式，[#3229](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3229)）：只為 `served` 與 `disabled` 建規則；`rejected`／`duplicate` 不編，stderr 逐筆一行，**指名 tenant、第幾條、name 與原因**；exporter 整份讀不進來的檔，其餘照編、stderr 點名該檔（[`compile_custom_alerts.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/dx/compile_custom_alerts.py) 的 stderr 報告）——**其餘 recipe 照編**。每租戶自訂告警上限不在編譯器判，由 da-guard `custom_alert_over_cap`（validate-config 經 `guard_errors` 列報它）與 tenant-api 的寫入檢查擋。關鍵不變式：**exporter 不送出的 recipe 不進 pack、永不部署**。所以隔離靠的是**exporter 逐條拒收 + 可定位診斷**：壞的被指名、不進 pack，好的照編照部署。**canary 在此沒有特殊魔法**——鄰居租戶的壞 recipe 不會拖垮它的編譯，而租戶清單裡 exporter 不送的每一條，編譯器都在 CI log 留一行；寫在 exporter 根本不讀的位置（`_defaults.yaml` 的 `_custom_alerts`）的，由 da-guard 的 `subtree_default_reserved_key` 與 `defaults_toplevel_ignored` 報出（validate-config 經 `guard_errors` 列報）。例外是編譯器不認得的條目（recipe、欄位或列舉值寫錯，或宣告是寫給較新版本的）：寫入會刪掉同 recipe、同 metric 的現有規則時，以 exit 1 整份拒寫（[ADR-105](../adr/105-custom-alert-engine.md) §5），否則舊版工具會靜默刪掉新版編出的告警；tenant-api 與 schema 檢查會先擋下這類條目。編譯以 exit 2 整個拒絕的情形只剩：exporter 整棵樹都拒收或 `/metrics` 收集不了的情形（例如同一租戶跨檔重複宣告；此時 exporter 本身也一個租戶都不送）、兩個不同 shape 撞同一個 recipe_id，以及 config 層級錯誤（config dir 不存在、沒有 da-guard、emit-time template-safety invariant）。（租戶本來就**不寫 PromQL**，編譯器代寫，所以租戶無法注入會在執行期炸掉的表達式。）由此可知：一個**畸形的 recipe**（非法 window、非法的 threshold severity 標記）在這一層即被 exporter 拒收、編譯器不為它建規則、**永不進入執行期**——所以第二層的執行期隔離測試（demo case 2）餵的是壞**資料**（鄰居帶極端值），而非壞 recipe；「執行期還在跑的壞 recipe 鄰居」在這個架構裡**不存在**。

**第二層 — 執行期 per-tenant row 獨立。** 一個**語法合法但行為異常**的租戶（資料壞掉、指標缺失、閾值設錯）只影響**它自己**在向量化規則裡的那一列。每條規則的聚合都以 `by(tenant, version, da_cluster)` 分組（聚合函式依 recipe 的實例語意與 op 是 `max`、`min` 或 `sum`，[#4276](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4276)；`da_cluster` 是叢集身分，租戶跨多個叢集時每個叢集一列）（[`custom_alert_compile.go` metricRecord](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/pkg/config/custom_alert_compile.go)）、join 都是 `on(tenant) group_left`（[`custom_alert_compile.go` thresholdRecord](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/pkg/config/custom_alert_compile.go)），所以一個租戶缺失的 series **無法**把另一個租戶的列清空。**這才是「別人的錯拖垮我的告警」真正被擋下的地方**，而 canary 正是端到端地**證明這層活著**：它與所有租戶共用同一條向量化規則，所以(a) 鏈全域斷 → canary 停 → meta page；(b) 單一租戶壞 → canary 照燒 → 證明隔離成立。

> 這個更精準的兩層框架取代了 ADR 原本的單句 hand-wave；本設計把它變成可驗證的 demo（見下）。

## Demo（promtool，CI-run）

設計就緒**附帶一個可跑、不會 rot 的 demo**——不是一份會跟程式碼漂移的文件，而是經由**真實編譯器**產出、且在 CI 跑的 promtool 測試：

- [`tests/rulepacks/runtime-canary-recipe/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/runtime-canary-recipe/platform-canary.yaml)：canary 那條 recipe 唯一的宣告處。
- [`tests/rulepacks/runtime-canary.compiled.rules.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/runtime-canary.compiled.rules.yaml)：`compile_custom_alerts.py` 對那條 recipe 的輸出，整份由 `make runtime-canary-compile` 寫出（證明它 dogfood 真實編譯鏈）。`make runtime-canary-compile-check`（pre-commit 與 CI）以同一支編譯器重編比對，編譯器的輸出一變、這份沒重產就擋下（[#3679](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3679)）。
- [`tests/rulepacks/runtime-canary.meta.rules.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/runtime-canary.meta.rules.yaml)：手寫的 dead-man's-switch meta-alert。
- [`tests/rulepacks/runtime-canary_test.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/runtime-canary_test.yaml)：三個 case 證明本文三項主張——
  1. **活性**：heartbeat 在 → canary 端到端觸發、meta 靜默。
  2. **隔離（containment）**：同 shape 的鄰居租戶帶極端值（9999）同時觸發 → canary 那一列仍是**自己的值（1.00）、不被污染**——兩列各自獨立（證明 join 不跨租戶混值）。
  3. **dead-man's-switch**：exporter 停發 `user_threshold` → canary 的 core record 消失 → `CustomAlertPipelineCanaryDown` 在 5m 後 page。

由 CI 的 promtool loop（`for t in tests/rulepacks/*_test.yaml`）執行；本地：`promtool test rules tests/rulepacks/runtime-canary_test.yaml`。

### try-local 現場跑法

要在 [`try-local/`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local) 看到 canary**真的**穿過 exporter→Prometheus 觸發（而非 promtool 餵 series），需要以下步驟——之所以是「步驟」而非「現成」，正是下一節 defer 的原因。try-local 的 threshold-exporter 已改為從同一份 checkout 建置（#4260），本身就支援 `_custom_alerts`；缺的是租戶、heartbeat 序列與規則：

1. 在 `try-local/seed/conf.d/` 加保留 canary 租戶（上面的 recipe）。
2. 推 heartbeat 序列。`seed/push-metrics.sh` 只推 mysql 指標，不能拿來推這個；直接推到 pushgateway：
   ```bash
   echo 'canary_pipeline_heartbeat{tenant="platform-canary"} 1' \
     | curl -sf --data-binary @- http://localhost:9091/metrics/job/platform-canary
   ```
3. 讓 Prometheus 載入 canary 規則：`make runtime-canary-compile` 重產 `tests/rulepacks/runtime-canary.compiled.rules.yaml`，把它與 `tests/rulepacks/runtime-canary.meta.rules.yaml` 掛進 Prometheus 容器並加進 `try-local/prometheus.yml` 的 `rule_files`（try-local 預設只載入 mariadb 與 operational 兩個 pack），再 `docker compose -f try-local/docker-compose.yaml kill -s SIGHUP prometheus` 讓它重載（try-local 的 Prometheus 不開 lifecycle API）。

> exporter 的**原始碼已支援** `_custom_alerts`（`custom_alert_collector_test.go`：一條合法宣告即發 `user_threshold{component="custom",…}`），production 也已用同一份 conf.d 串起整條鏈。**能力不缺**；try-local 預設不帶 canary 的租戶、序列與規則。

## 為什麼「常駐部署」仍 defer（觸發條件）

**設計就緒度高**——管線在 production 已串通（S3 已落地），上面的 recipe 經真實編譯器驗證可跑，demo 已綠。**defer 的不是能力，是營運承諾**：

- 一個**常駐的 heartbeat 來源**（發 `canary_pipeline_heartbeat=1`）。**首選做法是 threshold-exporter 的自我宣稱（self-metric）**——exporter 是我們 own 的 Go 原始碼，啟動時於 `/metrics` 直接吐 `canary_pipeline_heartbeat 1` 即可，stateless、零運維，免 Pushgateway / Cron 外部依賴（recipe 仍走 conf.d GitOps，故 conf.d→編譯路徑照樣被測）。這是 canary 唯一的小型常駐元件。
- **把 meta-alert 接上真實 on-call**（`CustomAlertPipelineCanaryDown` → 真的 pager，而非 demo sink），**並把它納入 Watchdog 同款的 inhibit 免疫**——meta-alert 是 `severity:critical`，但現行 `assert_watchdog_inhibit_immunity` 只護 `WATCHDOG_IDENTITY_LABELS`（`alertname="Watchdog"` / `severity="none"`，[`_grar_validate.py:101`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/ops/_grar_validate.py)），**不**涵蓋它。若不補，一條廣域 `ClusterDown → 抑制所有 critical` 的 inhibit 會在「基礎設施故障**同時**打斷自訂告警管線」這個最該收到訊號的相關性故障下，把管線死亡訊號在 Alertmanager 直接**窒息**。故常駐部署須把 `CustomAlertPipelineCanaryDown` 一併登記進該免疫檢查（或給它專屬防禦標籤並於廣域 inhibit 顯式排除）。

**defer 軸**（與 ADR-106 其他項一致）：門檻是**被取代/整合的外部成熟 incumbent 的標準**，不是我們內部成熟度。runtime canary 的成熟監控產品對應物（如 synthetic monitoring / blackbox 自我探測）是 evaluation-time 要拿得出的可信度——**本設計 + CI demo 已滿足**；常駐部署 defer 到：

- **觸發 A**：重大規則編譯重構 / 多租戶路由大改前——先佈署當安全網。
- **觸發 B**：首個 production 自訂告警「規則評估悄悄失敗」事件——事後佈署防再犯。

## 範圍邊界

- **不做** canary 自己的告警內容正確性測試（那是各 recipe 的 promtool golden 的事）；canary 只證**管線活性**。
- **不做** HA——canary 由 single-replica Prometheus 評估；整個引擎死掉是 Watchdog + 外部 DMS 的職責（[ADR-106 §3](../adr/106-alerting-plane-self-liveness.md)）。
- **不取代** Watchdog 或 pint——三者互補（見上表）。
- 保留租戶 id（`platform-canary`）須排除於 tenant-count / chargeback / quota / **maintenance window**（後者：maintenance 會讓 core 消失而誤觸 meta-alert，見上方誠實邊界）；命名前綴依 operator 慣例可調。
