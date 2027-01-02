---
title: "ADR-112: 既有的告警規則編成一套共用規則，以 namespace 認租戶"
tags: [adr]
audience: [platform-engineers]
lang: zh
id: ADR-112
tracking_kind: adr
status: accepted
created_at: 2026-12-31
updated_at: 2027-01-02
---

# ADR-112: 既有的告警規則編成一套共用規則，以 namespace 認租戶

> **Language / 語言：** **中文 (Current)** | [English](./112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.en.md)

## 狀態

**Accepted**（2026-12-31）

## 決策摘要

**同一份 chart 裝了很多次、每次各帶一份告警規則時，把這些規則編成一套所有租戶共用的規則，以抓取時寫上的 `namespace` 認租戶，閾值改由 conf.d 供給。** 客戶不必改抓取設定。threshold-exporter 停擺時，共用規則先沿用最後的閾值一小時，之後退回 chart 原本的數字。編不動的規則原樣保留並列出原因，不擋其他規則。新規則先與舊規則並行、不送通知，比對過再逐租戶切換。

## 背景

很多團隊用同一份 Helm chart 替每個服務裝一座資料庫，chart 每裝一次就產生一份 `PrometheusRule`（Prometheus Operator 用來裝告警規則的 Kubernetes 物件）。以 CloudNativePG 的 `cluster` chart 為例，一份有 19 條告警，裝到 100 個 namespace 就是 1,900 條，內容只差 namespace 名稱。這帶來三個問題：

- **評估成本隨租戶數成長。** 每個租戶各算一次同樣的運算式。
- **閾值調不動。** 數字寫死在 chart 的模板裡，租戶只能整條關掉。
- **規則寫錯時影響所有人。** 某條規則漏了 namespace 條件，一個租戶出事，每一份規則都會各響一次，而且標成各自的租戶。

`da-tools migrate` 一次搬一個租戶、原樣保留規則：1,900 條搬過來仍是 1,900 條。它又要求資料帶 `tenant` 標籤，而這類 chart 的抓取設定不寫這個標籤。改用平台內建的規則包則要逐條對照，告警行為也會改變。

## 決策

### 1. 相同的規則合成一條

把每份規則裡的 namespace 換成佔位符之後相同的，合成一條。合成後的規則：

- 選取條件由 `namespace="shop-002"` 改成 `namespace!=""`；原本漏寫 namespace 條件的，補上。
- 聚合與比對加上 `namespace`，每個租戶各算各的。
- 告警名稱、`for` 與其他標籤不變，並補上 `tenant`，讓通知路由認得。

補上漏寫的 namespace 條件會改變行為，所以逐條列在報告裡，由客戶確認。chart 有新舊版本時，運算式不同就各留一條，只套用到裝了該版本的 namespace。

chart 常把安裝名稱寫進條件，例如 `pod=~"pg-[0-9]+"`，各租戶取的名稱不同時，同一條規則就不再相同。這時名稱也寫進已加入租戶的清單（第 3 節），共用規則從 `pod` 的值取出名稱，只留下和該 namespace 的名稱相符的。代價是每筆資料都要多算一次，所以只在名稱真的不同時這樣寫。同一個值可能有兩種切法時不轉換，那個租戶自己留一條：名稱是 `pg-1`、條件是 `pg-1-[0-9]+.*` 時，`pg-1-0` 也可能屬於名稱是 `pg` 的安裝。

### 2. 只用抓取端寫上的 `namespace` 認租戶

`namespace` 由 Prometheus 在抓取時依目標寫上，應用程式自己帶的同名標籤會被改名，冒充不了別人。**抓取設定開了 `honorLabels: true` 就不成立**：應用程式的標籤會蓋掉抓取端的。從規則看不出它讀的是哪個目標，所以工具只列出有這個設定的目標，由客戶確認，範圍限於交給它的抓取設定與監控物件；kube-state-metrics 這類替別人回報資料的元件本來就要開。應用程式自己寫的標籤（例如 `team`）不能用來認租戶。

namespace 對應到哪個租戶，照 [ADR-402](./402-tenant-mapping-topologies.md) 的宣告。第一版一個 namespace 只支援一份 chart；裝了兩份以上的列在報告裡，不轉換。

### 3. 租戶清單寫在規則檔裡，通知由路由逐租戶切換

哪些 namespace 已經改用共用規則，由編譯時產生的 `migrated:tenant_namespace:info` 記錄，每個 namespace 一筆固定值。它不從 threshold-exporter 讀，exporter 停擺時才知道還有哪些租戶要看；「整座資料庫離線」這種靠資料消失來判斷的告警也需要它。

加入清單不等於開始通知。每條共用告警都帶 `da_migrated: "true"`，Alertmanager 的路由把帶這個標籤的告警送到不通知任何人的接收端，直到租戶在 conf.d 寫上 `_routing_migrated: active`。這和[逐租戶搬規則](../shadow-monitoring-sop.md)用的是同一套路由。所以全部租戶的共用規則可以一次上線，再一個一個切換：

- **切換**：先寫 `_routing_migrated: active` 並套用路由，再移除這個租戶的舊規則。中間同一件事會短暫通知兩次；順序反過來，中間就沒有人收到通知。
- **退回整個租戶**：先載回舊規則，等它們跑滿各自的 `for`，再把設定改回 `shadow`。
- **只退回一條規則**：同樣先載回舊的那條、等它跑滿 `for`，再把它列進「留在舊的」清單，重新產生，那條共用規則就不再看這個 namespace。不能把 namespace 移出租戶清單，否則它其他的共用規則也會停。

退回時要等，是因為載回的規則從零開始計算 `for`；太早關掉共用那邊，中間兩邊都不會響。等待期間同一件事會通知兩次。

「留在舊的」清單是一份放在版本控制裡的檔案，每項是 namespace 與告警名，產生與比對共用規則時都讀它。離線比對無法證明的規則也列在這裡。

每條原規則在報告裡都有一列，寫明屬於哪個租戶、切換後刪掉還是必須留下。重新產生時，工具會和上次的報告比對：共用中的告警若從輸入消失或變成不能共用，就拒絕產出，除非明講要結束它或讓它留在舊的。已經切換的租戶，chart 裡的舊規則已經關掉，從叢集匯出的輸入少了它們時，共用告警會跟著消失而沒有人知道。

切換以租戶為單位。已經切換的租戶再加入新的 namespace 時，新 namespace 的共用告警會直接通知，沒有並行的期間。先前用[逐租戶搬規則](../shadow-monitoring-sop.md)寫過 `_routing_migrated: active` 的租戶也一樣。

### 4. 閾值分三層取得

chart 原本的數字寫進 conf.d 的平台預設值，租戶在自己的檔案覆寫。規則依序取：

| 順序 | 何時用 | 閾值 |
|---|---|---|
| 1 | exporter 正常 | 即時值 |
| 2 | exporter 停擺一小時內 | 最後一次的值 |
| 3 | 停擺更久 | chart 原本的數字，寫在規則裡 |

exporter 還在送某個租戶的 `da_tenant_namespace`，卻沒有某個閾值，代表租戶停用了那條告警，不補值。

### 5. 換過去之前要通過的檢查

1. **閾值與規則內容逐租戶比對**：每個租戶的每條規則，conf.d 的值要等於 chart 原本的數字，或有明確的停用；`for`、標籤與說明文字也要和舊規則一致。共用規則檔要和用同一份舊規則重新產生的相同，手改過或過期的檔不算通過。新的預設值會套用到所有租戶，所以也要確認沒有租戶因此超過閾值列數上限，包含沒有參加遷移的。
2. **離線比對新舊規則**：用 promtool（Prometheus 官方的規則測試工具）在同一份資料上評估完整的新舊規則檔，逐租戶比對哪些告警會響。工具只向客戶的 Prometheus 讀目前有哪些序列，不讀數值；數值由工具產生，要落在每個閾值的兩側，也要包含資料消失與 exporter 停擺超過一小時。每個租戶的每條規則列為三級之一，不擋其他規則：
    - **已證明**：用真實序列的標籤，測到會響，也測到有資料時不響，而且每分鐘新舊一致。
    - **以假設的標籤證明**：同樣測過，但規則讀的某些序列目前不存在，例如還沒有人用的功能，所以標籤是工具補的。補了哪些會列出來，客戶確認符合實際之後才切換。
    - **無法證明**：沒有測到「響」與「不響」兩種情況。附上原因，把它列進「留在舊的」清單。
3. **預期的差異列成清單**：有些行為本來就會變，例如舊規則漏寫 namespace 條件、會替別的租戶響。這些差異逐條列出，由客戶確認；清單以外的差異一律算不通過。
4. **短期並行**：新規則先上線、不送通知，與舊規則比對後才切換。離線比對看不到部署上的問題，所以這一步不能省。工具在並行一段時間後執行一次，從同一座 Prometheus 讀：
    - **部署**：新舊規則都已載入，內容與檔案相同，沒有評估錯誤；每個租戶的閾值都在。少了閾值的告警等於停用，看起來就像平靜的一週，所以不等告警響就先查。
    - **這段時間的表現**：在告警響過的時段，把新舊兩邊的運算式在相同的時刻重算，逐租戶比對；共用規則的條件成立時，還要真的有告警。不直接比對告警紀錄，因為兩組規則評估的時刻不同，數值在閾值附近時紀錄本來就會差幾輪；舊告警也不一定看得出屬於哪個租戶。
    - **範圍**：只比對目前這一版共用規則確實在跑的時間，由每條告警旁的 `migrated:rule:info` 證明，它替每個 namespace 各記一筆，並回報實際比對了多久。一個 namespace 加入或離開，不影響其他租戶已經累積的時間，除非規則的寫法因此改變，例如第一個安裝名稱不同的加入。閾值被調整過的期間不比對。

[ADR-109](./109-fault-injection-validation-of-alert-rules.md) 不要求新舊等價，因為它面對的是拿不到舊規則的遷移。這裡舊規則就在手上，所以直接比對。

### 範例

輸入，每個 namespace 各一份：

```yaml
- alert: HighConn
  expr: |
    sum by (pod) (cnpg_backends_total{namespace="shop-002"})
      / max by (pod) (cnpg_pg_settings_setting{name="max_connections",namespace="shop-002"}) * 100
    > 80
  for: 5m
  labels: {severity: warning}
```

輸出，所有租戶共用一份；`migrated:tenant_namespace:info` 每個 namespace 一筆，這裡只有一個 namespace：

```yaml
- record: migrated:tenant_namespace:info
  expr: vector(1)
  labels: {tenant: shop-002, namespace: shop-002}
- record: migrated:threshold:warning_high_conn
  expr: |-
    max by (tenant) (user_threshold{component="migrated",metric="warning_high_conn",severity="warning"})
    or on (tenant) (
      max by (tenant) (last_over_time(user_threshold{component="migrated",metric="warning_high_conn",severity="warning"}[1h]))
      unless on (tenant) da_tenant_namespace
    )
    or on (tenant) (
      (max by (tenant) (0 * migrated:tenant_namespace:info + 80))
      unless on (tenant) last_over_time(da_tenant_namespace[1h])
    )
- alert: HighConn
  expr: |-
    (sum by (pod, namespace) (cnpg_backends_total{namespace!=""}) / max by (pod, namespace) (cnpg_pg_settings_setting{name="max_connections",namespace!=""}) * 100)
    > on (namespace) group_left (tenant) (
      migrated:tenant_namespace:info * on (tenant) group_left () migrated:threshold:warning_high_conn
    )
  for: 5m
  labels: {severity: warning, da_migrated: "true"}
- record: migrated:rule:info
  expr: migrated:tenant_namespace:info
  labels: {alertname: HighConn, rule: dfc6511f81d6}
```

`migrated:rule:info` 的 `rule` 是這條告警內容的雜湊，內容一改就不同；適用哪些 namespace 不算在內。chart 的數字放進 conf.d，鍵由嚴重度與告警名組成，實際的鍵列在報告裡：

```yaml
defaults:
  migrated_warning_high_conn: 80
```

三個租戶的連線使用率都是 90%。`shop-001` 沒有改閾值，`shop-002` 改成 95，`shop-003` 停用這條告警。exporter 在第 60 分鐘停擺：

| 時間 | 響的租戶 |
|---|---|
| 第 30 分鐘 | `shop-001` |
| 第 90 分鐘（停擺 30 分鐘） | `shop-001` |
| 第 135 分鐘（停擺 75 分鐘） | `shop-001`、`shop-002`、`shop-003` |

## 後果與已知限制

- **exporter 停擺超過一小時，租戶的調整會失效。** 調高過或停用的告警可能多響；調低過的會回到較高的數字，可能晚響或不響。`ThresholdExporterAbsent` 在停擺約一分鐘後就會通知平台。
- **停擺前一小時內才停用的告警，停擺時可能再響。** 停用前的閾值還在一小時的範圍內，第 2 層會拿它當最後的值，直到那個值超過一小時。同一段時間內調整過數字的不受影響，用的是新值。
- **一個租戶的異常資料可能讓整條共用規則評估失敗。** 兩個指標相除或比對時，某個租戶（還沒加入的 namespace 也算）有重複的序列，Prometheus 會讓整條規則出錯，所有租戶都收不到這條告警。舊規則各算各的，沒有這個風險。因此評估失敗要有告警。
- **先部署 conf.d，再部署規則。** 反過來的話，exporter 已經在送租戶、卻還沒有新的閾值，會被當成停用。第 5 節的第 1 項檢查會擋下這種情況。
- **先有影子路由，再載入共用規則。** Alertmanager 還沒有把 `da_migrated="true"` 送到不通知的接收端時，同一件事會通知兩次。Alertmanager 設定不是由本平台產生的客戶要自己加這條路由。
- **切換後，共用告警不能當抑制規則的來源。** Alertmanager 的抑制規則（一條告警響時不送另一條）由本平台產生路由設定時，來源一律要排除 `da_migrated`，避免還沒切換的告警壓掉正式的通知，切換後也一樣。同名、不同嚴重度的告警都共用時，因此兩條都會通知；留下的原規則仍可當來源。報告會點名它們。
- **並行比對只看得到發生過的事。** 期間沒有響過的規則，只確認它已載入、有在評估、閾值正確，是否等價以離線比對為準。新舊規則要在同一座 Prometheus；有兩座互為備援時，逐座比對。
- **離線比對只證明測過的情況。** 差距很小的錯（例如 4 寫成 4.2），產生的數值沒有落在兩者之間就看不出來，所以閾值另外直接比。它用的是 promtool 的計算方式；客戶的規則由其他相容系統評估時，以短期並行的結果為準。
- **不是每條都能調閾值。** 以資料消失或布林狀態判斷的規則沒有可調的數字，只共用、不開放調整。
- **平台內建的規則包仍讀 `tenant` 標籤。** 之後要改用規則包的客戶，還是要改抓取設定。

## 考慮過的替代方案

- **每個租戶各留一份規則，只換標籤**：最簡單，一個租戶的異常資料不影響別人。但評估成本與規則數不變，閾值還是寫死。編不動的規則用這個做法。
- **要求客戶在抓取設定加上 `tenant`**：和規則包一致。但每個 release 都要改，而這個值通常就是從 namespace 抄來的，隔離沒有更強。
- **用應用程式自己寫的標籤認租戶**：不必改抓取設定。但應用程式寫錯或冒充時，告警會送到別的租戶，原本的租戶收不到。
- **直接換成平台規則包**：之後不必維護客戶的規則。但告警條件不同，無法用新舊比對來驗證；留給客戶在搬完之後自行選擇。
- **沒有即時閾值就直接用 chart 的數字**：規則較短。但停用的告警也沒有即時閾值，會因此重新響起。
- **exporter 停擺時不補值**：規則最短。但所有租戶的共用告警會一起靜音，包括「資料庫離線」。
- **只在客戶的 Prometheus 上回放歷史，不做離線比對**：用的是真實數值。但健康的環境幾乎沒有故障，沒響過的規則證明不了。並行期間的比對用同樣的方法，只重算告警響過的時段。
- **用路由例外退回單條規則**：不必重新產生，生效較快。但每條例外都要多一項設定，自行管理 Alertmanager 的客戶也要多維護一條路由。
- **把留下的規則複製成另一份檔，原本的整份關掉**：chart 只能整份開關規則時才需要。多一份檔就可能忘了載入，留下的告警會兩邊都沒有。遇到這種 chart 再做。
- **用規則檔裡的清單切換通知**：不需要路由配合。但不在清單裡的租戶，共用規則根本不評估，也就沒有並行期間可以比對。
- **並行期間持續執行一支比對程式**：每隔幾分鐘比一次目前的告警。但它要常駐、中斷就要重新計時，而且只比告警紀錄，分不出是真的不同還是評估時刻不同。Prometheus 已經存了這段歷史，事後讀一次就夠。
- **做成叢集內的 operator，自動轉換**：客戶不必跑指令。但轉換結果會繞過設定的審查流程，而且要長期持有讀寫規則的權限。先做指令工具。

## 相關

- [ADR-402](./402-tenant-mapping-topologies.md) — namespace 屬於哪個租戶
- [ADR-109](./109-fault-injection-validation-of-alert-rules.md) — 故障注入驗證
- [ADR-105](./105-custom-alert-engine.md) — 租戶自己新增告警
- [遷移指南](../migration-guide.md)
- [Prometheus `honor_labels`](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#scrape_config)
