---
title: "ADR-106: 告警平面自我存活性 — 讓告警系統能偵測自己的死亡"
tags: [adr, alerting, observability, prometheus, alertmanager, gitops]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-106
tracking_kind: adr
status: accepted
domain: observability
created_at: 2026-06-14
updated_at: 2026-12-27
---

# ADR-106: 告警平面自我存活性 — 讓告警系統能偵測自己的死亡

> **Language / 語言：** **中文 (Current)** | [English](./106-alerting-plane-self-liveness.en.md)

## 狀態

**Accepted**（2026-06-14）

## 決策摘要

平台持續送一條永遠在觸發的心跳告警到平台外部的監測服務，收不到時由外部叫人；監測服務與它的 URL 由 operator 自備，沒設定前沒有這層保護。連不到外部的環境，改由叢集外部輪詢健康端點。高可用與大規模儲存交給 operator，平台不內建。

## 背景

監控系統無法監控自己。平台出貨的 Prometheus 與 Alertmanager 各只跑一個副本，平台自我監控的告警全部由這個 Prometheus 評估；它或 Alertmanager 一死，這些告警都不會觸發，畫面一片安靜，其實整條告警鏈已經停了。

已有的高可用只涵蓋資料平面（threshold-exporter 兩個副本、規則以 `max by(tenant)` 去重，見[高可用性設計](../design/high-availability.md)）。租戶可以用 `absence` 規則顧自己的指標（見[指標消失](../integration/custom-alert-patterns.md#指標消失)），但修不好死掉的平台 Prometheus，也不該為此被呼叫。這份 ADR 從平台 operator 的視角，補監控平面自己的存活。

## 決策

1. **存活心跳送到平台外部。** 一條永遠在觸發的告警 `Watchdog`，經一條獨立、排在最前面的路由，固定頻率送到平台外部的心跳監測服務；外部「該收到卻沒收到」時才呼叫人。
2. **斷網環境由叢集外部輪詢健康端點。**
3. **高可用與大規模儲存交給 operator。**

Operator 要做的設定、TTL 怎麼抓、靜音與抑制的禁區，見 [Operator 指南](../integration/alerting-plane-self-liveness.md)。

### 範例：心跳的規則、路由與 receiver

規則：表達式永遠成立，所以告警永遠處於 firing。

```yaml {.quote src="rule-packs/rule-pack-platform.yaml"}
      - alert: Watchdog
        expr: vector(1)
        labels:
          severity: none
        annotations:
          summary: "Alerting pipeline heartbeat — if this stops reaching the external monitor, Prometheus/Alertmanager is down"
```

Alertmanager 設定：`Watchdog` 是 `routes` 的第一條，有自己的分組與頻率，`continue: false` 讓它不再往下比對；receiver 從掛載的 Secret 讀心跳 URL。

```yaml {.quote src="k8s/03-monitoring/configmap-alertmanager.yaml"}
route:
  group_by: ["alertname", "tenant"]
# ...
  routes:
# ...
    - matchers:
        - alertname="Watchdog"
        - da_migrated=""
      group_by: ["alertname"]
      group_wait: 0s
      group_interval: 1m
      repeat_interval: 3m
      receiver: "watchdog-heartbeat"
      continue: false
# ...
receivers:
# ...
  - name: "watchdog-heartbeat"
# ...
    webhook_configs:
      - url_file: /etc/alertmanager/secrets/watchdog-heartbeat/watchdog-heartbeat-url
        send_resolved: false
```

結果：`promtool test rules tests/rulepacks/platform-watchdog_test.yaml` 斷言 `Watchdog` 在第 0 與第 30 分鐘都在觸發、標籤只有 `severity: none`，不需要輸入序列。Alertmanager 收到後立刻送出（`group_wait: 0s`），之後每 3 分鐘重送（`repeat_interval: 3m`）。外部監測設 5 分鐘逾時：Prometheus 死、Alertmanager 死、或訊號出不了叢集（防火牆、憑證），5 分鐘內收不到，外部就呼叫人。

### 1. 存活心跳送到平台外部

這種「永遠觸發、停了才代表出事」的告警業界稱為 *Watchdog*；接收端「收不到訊號才觸發」的監測稱為 dead-man's switch。

**接收端一定要在平台外部。** 和 Prometheus 同叢集或同網路的接收端會跟它一起死。

**路由必須是第一條。** Alertmanager 由上往下比對路由，前面一條範圍較廣、`continue: false` 的路由（例如租戶自訂告警的隔離路由）會先吃掉 `Watchdog`。路由產生器（`da-tools generate-routes`）每次產生設定都先移除所有 `Watchdog` 路由、再放回一條在第一位。分組用 `[alertname]`、不繼承 root 的 `[alertname, tenant]`，心跳頻率才不被分組打亂；`da_migrated=""` 讓 `da-tools migrate` 遷移過來的同名舊規則告警不進這條。

**心跳不能被靜音或抑制擋掉。** 進了第一條路由的心跳，送出前仍可能被 Silence（重大故障時壓告警海嘯的萬用靜音）或 `inhibit_rules`（例如叢集掛掉時抑制所有常規告警）擋下，外部就會誤報「平台已死」。Alertmanager 沒有「免於抑制」的設定，`severity: none` 只讓它躲開以 severity 為目標的抑制，所以改用兩道約束：

- **抑制規則由路由產生器檢查。** 組出最終設定時，若某條 `inhibit_rules` 的 `target_matchers` 全部比對得上 Alertmanager 收到的 `Watchdog`，就拒絕輸出。比對用的標籤是 `alertname="Watchdog"`、`severity="none"`；另外 Prometheus 會把 external label 加到每條告警上，叢集標籤 `da_cluster` 的值設定裡無從得知，所以對它的 matcher 一律視為比對得上：只靠 `da_cluster` 鎖定叢集的抑制也會被拒，要另加 `alertname!="Watchdog"`。例如 `target_matchers: ['severity=~".*"']` 會得到：

  ```text
  ADR-106 invariant violated: inhibit rule(s) would suppress the always-firing Watchdog heartbeat (inhibit_rules[0] target=['severity=~".*"']). No inhibit_rules target_matchers may match alertname="Watchdog" — the heartbeat must always reach the external dead-man's-switch. Remove or narrow the rule (see the alerting-plane self-liveness runbook).
  ```

- **靜音由 operator 規範約束。** 不得對 `alertname="Watchdog"` 下 Silence，萬用靜音要明確排除它。這一條沒有機械檢查。

**外部逾時要比重送間隔長**，吸收網路延遲與高負載下規則評估落後造成的延遲。`repeat_interval: 3m` 時建議 5 分鐘，並設首次心跳的寬限期，避免平台重啟時誤報。

**心跳 URL 是設定，不是硬性依賴。** URL 內嵌 token，不寫進 ConfigMap：receiver 以 `url_file` 在送出時讀掛載的 Secret，輪換不必重載 Alertmanager。出貨的 Secret 是佔位值，送不出去時 `AlertmanagerWebhookNotificationsFailing` 觸發，提示 operator 設定。路由產生器也檢查 `watchdog-heartbeat` receiver 有沒有接上任何通知設定：沒接時印警告；以 operator 自己的 base 設定組裝（`--base-config`，或 `--apply` 時叢集上的設定）又帶 `--strict` 時，改為錯誤、結束碼 1。要送到兩個外部監測，在這個 receiver 裡加多個 `webhook_configs`，不要拆成多條路由：產生器只放回一條，手寫設定裡第二條也會被第一條的 `continue: false` 擋住。

### 2. 斷網環境：由叢集外部輪詢健康端點

完全斷網的環境（金融內網、產線邊緣）送不出心跳，改由叢集外部的上層網管系統定期探測 Prometheus 與 Alertmanager 的 `/-/ready`、`/-/healthy`。這不是 Kubernetes 的 readiness／liveness probe：那只會重啟 Pod 或移出服務，不對外發告警，斷網或整個節點死掉時也幫不上忙。

### 3. 高可用與大規模儲存交給 operator

平台不把多副本 Prometheus／Alertmanager 或大規模時序儲存做進產品。平台只負責規則與授權、對儲存後端保持中立，同一套規則在任何相容的後端都能跑；正式環境的 operator 預期自帶高可用的監控棧；出貨的範例部署維持單副本，是示範用的姿態。

### 其餘平台告警怎麼送到人

上面的路由只處理 `Watchdog`，其餘平台自我監控告警走既有機制：

- 除 `Watchdog` 外都帶 `alert_source: platform`，讓沒有 tenant 標籤的平台告警能被正向條件選到；`Watchdog` 刻意不帶，免得心跳被拉進第二條投遞路徑（`TestPlatformAlertSourceContract` 檢查兩個方向）。
- 出貨預設不投遞：它們落在沒有通知設定的 root `default` receiver。operator 要收，用 `_routing_enforced`（平台級的強制路由）比對 `alert_source="platform"`，見[平台自己的告警](../integration/alerting-plane-self-liveness.md#3-接收平台的其他告警)。

## 後果與已知限制

- **一條規則加一條路由、不新增元件**，就補上「告警系統自己死掉沒人知道」的盲點，也不和客戶的儲存後端衝突。
- **外部心跳是 operator 要自備的依賴。** Secret 還是佔位值時沒有心跳保護；斷網環境的退路是外部輪詢健康端點。
- **`AlertmanagerWebhookNotificationsFailing` 不分 receiver。** 表達式只篩 `integration="webhook"`，任一租戶的 webhook 壞掉也會觸發它。它設為 `warning`、`for: 15m`。
- **心跳只證明引擎活著，不證明規則評估正確。** 租戶自訂告警的編譯管線或 exporter 悄悄斷掉，`Watchdog` 看不到；這要靠 runtime canary（見〈還沒做〉）。
- **抑制規則的檢查有三個缺口。** 只涵蓋路由產生器組出的設定，直接手改 `alertmanager.yml` 不受檢查；`da_cluster` 以外、客戶自己加的 external label（例如 `region`）產生器不知道，只靠它鎖定的抑制會放行、上線後卻壓掉該叢集的心跳；Silence 完全沒有機械檢查。
- **單副本的範例部署出事時要人工復原。**

配套的檢查：

- **pint**：CI 以 `alerts/template` 檢查所有 rule pack 來源（含平台 rule pack），攔「聚合砍掉了告警模板用到的標籤，告警永遠不觸發」；設定在 `.pint.hcl`。
- **後端相容性**：每個 PR 把所有 promtool 測試資料跑過 VictoriaMetrics 的 `vmalert-tool unittest`，未登記在 `tests/rulepacks/vm_deviation_catalog.yaml` 的差異會失敗；另有釘版變更時與每晚的真實後端比對，見 [backend-compat-baseline.md](../internal/backend-compat-baseline.md)。
- **合成探測的對接面**：帶 `component="synthetic-probe"` 的告警一定落到 `synthetic-receiver`、`continue: false`（`da-tools migrate` 遷移的舊規則告警除外），客戶可用自己的探測器驗證端到端投遞而不呼叫到人，見[平台自己的告警](../integration/alerting-plane-self-liveness.md#4-用你的合成探測驗證通知管線)。

## 考慮過的替代方案

- **和平台同生共死的自架心跳監測**：同叢集或同網路會一起死。要自架，得放在真正獨立的叢集或機器。
- **拿既有的日誌管線當心跳來源**：日誌儲存不評估告警，等於另蓋一套；而且它在平台內部，不是外部錨點。
- **後端相容性用 `promql-compliance-tester`**：它跑固定的通用 PromQL 題庫，驗不到平台自己編出來的寫法（`and on()`、`group_left`、`max by` 等）。
- **把 canary 做成 CI 閘門**：和既有的 absence 測試、標籤契約、路由測試大幅重疊；CI 沒有 exporter，序列得自己合成，驗到的只剩測試資料本身。

## 還沒做、各自的觸發條件

| 項目 | 內容 | 觸發條件 |
|---|---|---|
| runtime canary 的常駐部署 | 常駐假租戶加一條必觸發的 dead-man's switch（`CustomAlertPipelineCanaryDown`），抓 `Watchdog` 看不到的 exporter／編譯管線靜默死亡；設計見下面的〈Runtime canary 怎麼做〉 | 重大的規則編譯或多租戶路由改寫之前；或正式環境第一次發生「告警評估悄悄失敗」之後 |
| 平台自建的端到端合成探測 | 平台主動發合成告警走完 Prometheus → Alertmanager → 外部；客戶多半用對接面就夠 | 心跳與 canary 上線後仍發生「規則評估悄悄失敗」 |
| 後端的時間外插語意 | `predict_linear` 在客戶後端上外插是否正確；密集的測試資料驗不出 | 沒有明確觸發條件，仍開 |

取捨的軸：客戶多半已在用成熟的監控產品，該做到哪由被取代的產品設標準。所以先做評估階段拿得出來的設計與可跑範例（便宜），常駐元件（昂貴）等觸發條件；客戶已有的能力走對接，不重造。

### Runtime canary 怎麼做

**補什麼。** 租戶的自訂告警要經過一條鏈才會響：conf.d 的宣告 → exporter 送出閾值 → Prometheus 抓取 → 編譯出的規則載入並評估。`Watchdog` 是 `vector(1)`，不經過這條鏈。規則沒載入由 `CustomAlertRulesNotLoaded` 告警（見[自訂告警規格](../design/custom-alerts.md#規則載入)）；exporter 還活著卻不再送出自訂閾值、或指標抓取中斷時，症狀只是「沒有告警」，和一切健康長得一樣。canary 補的是這一段。

**做法。** 保留一個假租戶，用和真實租戶相同的方式宣告一條永遠成立的告警：平台固定送出值為 1 的 `canary_pipeline_heartbeat`，門檻是 0。`mode: silent` 讓它不通知任何人。

```yaml {.quote src="tests/rulepacks/runtime-canary-recipe/platform-canary.yaml"}
tenants:
  platform-canary:
    _custom_alerts:
    - {recipe: threshold, name: pipeline_heartbeat, metric: canary_pipeline_heartbeat, op: ">", window: 5m, threshold: "0:warning", mode: silent}
```

另有一條手寫的平台規則，在這條告警的錄製規則消失 5 分鐘後觸發：

```yaml {.quote src="tests/rulepacks/runtime-canary.meta.rules.yaml"}
  - alert: CustomAlertPipelineCanaryDown
    expr: absent(custom:threshold__canary_pipeline_heartbeat__gt__w5m__for1m:warning:core{tenant="platform-canary"})
    for: 5m
```

**兩個設計選擇：**

- **宣告放 conf.d，不直接寫規則。** 直接寫規則會繞過 exporter 與編譯器，它們壞了 canary 還是會響。
- **看錄製規則在不在，不看 `ALERTS`。** 靜默租戶另有一條只看閾值的 `CustomRecipeSilent`，以租戶比對 `ALERTS` 會被它滿足，心跳指標斷了也不會發現。也不把 `absent()` 乘上 `up` 之類的指標來補標籤：那個指標一起消失時，告警就不響了。

**它看不到什麼。** 規則整份載不進來時，canary 與盯它的規則會一起消失；Prometheus 整個停掉也一樣，後者由 `Watchdog` 的外部逾時發現。

**常駐部署前要補的：**

- 固定送出 `canary_pipeline_heartbeat` 的來源。首選由 exporter 自己送，不必多一個元件。
- `CustomAlertPipelineCanaryDown` 要有人收，並納入抑制規則的檢查。現在的檢查只保護 `Watchdog`；一條「叢集掛掉就抑制所有 critical」的規則會把它一起壓掉。
- 保留租戶不能進維護模式（錄製規則會消失、誤觸發），也不該占用配額。

**現在就能驗證。** `promtool test rules tests/rulepacks/runtime-canary_test.yaml` 檢查三件事：心跳在時 canary 觸發；同一條規則的另一個租戶帶極端值，不影響 canary 那一列；exporter 停送閾值後 `CustomAlertPipelineCanaryDown` 觸發。CI 每次都跑，規則由真的編譯器產生。

## 相關

- [平台自己的告警](../integration/alerting-plane-self-liveness.md) — 心跳設定、TTL、靜音與抑制禁區、排障
- [高可用性設計](../design/high-availability.md) — 資料平面的高可用（互補）
- [平台自己的告警](../integration/alerting-plane-self-liveness.md#4-用你的合成探測驗證通知管線)
- 實作位置：規則在 `rule-packs/rule-pack-platform.yaml`；路由與 receiver 由 `scripts/tools/ops/_grar_routes.py` 產生、`scripts/tools/ops/_grar_render.py` 組裝，抑制規則的檢查在 `scripts/tools/ops/_grar_validate.py`；出貨的 Alertmanager 設定在 `k8s/03-monitoring/configmap-alertmanager.yaml`，佔位 Secret 在 `k8s/03-monitoring/secret-watchdog-heartbeat.yaml`
