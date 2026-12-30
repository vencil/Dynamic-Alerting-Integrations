---
title: "ADR-401: 多叢集部署"
tags: [adr, architecture]
audience: [platform-engineers]
lang: zh
id: ADR-401
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-04-07
updated_at: 2026-12-29
---
# ADR-401: 多叢集部署

> **Language / 語言：** **中文 (Current)** | [English](./401-multi-cluster-deployment.en.md)

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

## 狀態

**Accepted**（2026-04-07）

## 決策摘要

多叢集部署採「中央 Exporter + 邊緣 Prometheus」：一個 threshold-exporter 放在中央叢集，管理所有租戶的閾值，告警規則在中央評估；Rule Pack 的正規化部分可以拆到邊緣評估。「每個邊緣叢集各放一個 exporter」的架構延後。同一個租戶跑在多個叢集時，每台 Prometheus 以 external label `da_cluster` 標出自己的叢集，規則與告警逐（租戶、叢集）計算。

## 名詞

- **Federation（聯邦）**：把多個 Prometheus 的資料彙整到一處。本文指平台內部的跨叢集部署：邊緣叢集收集指標，中央叢集統一管理閾值與告警。
- **中央叢集／邊緣叢集**：中央叢集負責統一的監控與告警；邊緣叢集是各自跑業務與資料庫的 Kubernetes 叢集。
- **Rule Pack（規則包）**：平台隨附的一組 Prometheus 規則檔（recording rule 與告警規則），每個檔案對應一種資料庫或用途，例如 `rule-pack-mariadb.yaml`。
- **邊緣正規化**：Rule Pack 裡先把各資料庫 exporter 的原始指標整理成統一格式的 recording rule（例如 `tenant:mysql_connection_usage:percent`）。放在邊緣叢集評估時，就叫邊緣正規化。
- **External label**：Prometheus 設定 `global.external_labels` 裡的 label。Prometheus 在資料離開它時加上：送往 Alertmanager 的告警、`/federate`、remote write 都會帶；它自己本地的序列上沒有。

## 背景

### 部署架構

企業通常把業務分散在多個 Kubernetes 叢集上，需要統一的告警管理。多叢集部署有兩種主要架構：

**中央 Exporter + 邊緣 Prometheus**

- 一個 threshold-exporter 部署在中央叢集，管理所有邊緣租戶的閾值。
- 資料流：邊緣 Prometheus 以聯邦抓取（federation）或 `remote_write` 把指標送到中央；中央 Prometheus 抓 exporter 的閾值，在中央評估告警。

**邊緣 Exporter + 中央聚合**

- 每個邊緣叢集各自部署 threshold-exporter。
- 複雜度：N 個 exporter 實例、N 份設定，以及中央的協調邏輯。

| 標準 | 中央 Exporter | 邊緣 Exporter |
|:-----|:-----:|:-----:|
| Exporter 部署數 | 1 | N |
| 設定管理複雜度 | 低 | 高 |
| 涵蓋的使用情境（決策時估計） | 約 80% | 約 20% |
| 實作時間 | 短 | 長 |

### 同一個租戶跨多個叢集

同一個租戶可以跑在多個叢集，例如多地部署，或主站與備援站各一套的 DR 對；這是 [ADR-402](./402-tenant-mapping-topologies.md) N:1 拓撲的典型場景。規則裡有兩類寫法在這時會出錯：

- **互相遮蔽。** 存活判定寫成「預期存在的實例，扣掉有成功回報的實例」，兩邊以 `on(tenant, instance)` 配對。兩個叢集各有一台位址相同的實例時（各叢集內部網段重複很常見），健康的那台會把故障的那台消掉，故障的叢集不告警。
- **悄悄合併。** `sum by(tenant)` 會把兩個叢集加在一起，`max by(tenant)` 只留下較大的那個。值班人員看不出是哪個叢集，數值也不再對應任何一個資料庫。

## 決策

### 中央 Exporter 與邊緣 Prometheus

**採用「中央 Exporter + 邊緣 Prometheus」架構。** threshold-exporter 只部署在中央叢集；告警規則在中央評估。依決策當時的估計，約八成的企業採用中央管理的監控架構（統一的告警策略、一個 exporter 就能應付多個叢集），這個架構能用較短的時間涵蓋大多數情境。

Rule Pack 可以整包放在中央評估，也可以拆成兩份：邊緣 Prometheus 評估正規化的 recording rule，中央評估與閾值比對的規則和告警。`da-tools rule-pack-split` 依 group 名稱的字尾拆分：

- 以 `-normalization` 結尾的 group 整組放邊緣；
- 以 `-threshold-normalization` 或 `-alerts` 結尾的 group 整組放中央；
- 不照這些字尾命名的 group 逐條拆分：recording rule 放邊緣，告警規則放中央。

不論哪一種，Rule Pack 的告警都在中央評估。

Kubernetes 規則包是例外，兩種做法都要拆：它的 recording rule 讀 kube-state-metrics 的 `kube_*` 序列，這些序列數量多、不送到中央，整包放在中央時 CPU、記憶體這類告警不會響。

### 拆分 Rule Pack 的範例

中央 Prometheus 的抓取設定（抓本地的 threshold-exporter、以 `/federate` 從各邊緣拉帶 `tenant` 的序列，或改用 `remote_write`）寫在[多叢集整合指南](../integration/federation-integration.md#步驟-3把資料送到中央)，本文不另抄一份。

把 Rule Pack 拆成邊緣與中央兩份。輸入目錄 `my-packs/` 只放 `rule-pack-mariadb.yaml`，它有四個 group：

```yaml {.quote src="rule-packs/rule-pack-mariadb.yaml"}
groups:
# ...
  - name: mariadb-normalization
# ...
  - name: mariadb-threshold-normalization
# ...
  - name: mariadb-alerts
# ...
  - name: mariadb-unset-thresholds
    rules:
      - alert: MariaDBThresholdNotConfigured
```

```bash
da-tools rule-pack-split --rule-packs-dir my-packs/ --output-dir split-output/
```

`split-output/edge-rules/rule-pack-mariadb.yaml` 只含 `mariadb-normalization`，部署到邊緣；`split-output/central-rules/rule-pack-mariadb.yaml` 含其餘三組，部署到中央（`mariadb-unset-thresholds` 不照字尾命名，裡面只有告警規則，所以整組在中央）。`split-output/validation-report.json` 記錄每個檔案的拆分結果與檢查。`tests/ops/test_rule_pack_split_real_packs.py` 對 repo 裡的全部 Rule Pack 驗證每條規則恰好落在一邊。

### 多叢集同租戶：叢集身分與告警粒度

**同一個租戶可以出現在多個叢集。每台 Prometheus 用一個 external label `da_cluster` 說明自己在哪個叢集；凡是以租戶 exporter 序列為輸入的規則，聚合與比對都以（tenant、da_cluster）為單位，告警也逐叢集各發一次。**

逐叢集的有：規則包、Alertmanager 的 warning／critical 去重、exporter 缺席告警（租戶逐叢集宣告時，第 6 點）、Kubernetes 的兩項「設定了卻沒有對應資料」檢查、租戶自助告警（`Custom_*`，`absence` recipe 除外）。每一條告警、recipe 與工具的逐叢集語意，見[多叢集同租戶規格](../design/multi-cluster-tenants.md)。

#### 契約

1. **叢集身分的來源。** 每台 Prometheus 在 `global.external_labels` 設 `da_cluster: <叢集 ID>`，一台一行，抓取 job 不必寫任何東西；單一叢集的部署也要設，值固定即可。Prometheus 在資料離開它時才加上這個 label，所以兩個叢集的資料相遇的地方分得出叢集，只評估自己叢集的 Prometheus 上則等同逐租戶（[細節](../design/multi-cluster-tenants.md#1-叢集身分的來源)）。
2. **叢集 ID。** 在整個平台內唯一，每個叢集一個、不隨時間改變；同一個叢集裡的 Prometheus 副本（HA 對）用同一個值。已經照 [多叢集整合指南](../integration/federation-integration.md) 設了 `external_labels.cluster` 的部署，`da_cluster` 用同一個值、與它並列。
3. **閾值仍是租戶一份。** 閾值、維護狀態、租戶 metadata 由 threshold-exporter 送出，一個租戶一組，不分叢集；規則一律先以 `by(tenant)` 收成一份，再套到該租戶的每個叢集。前提是各叢集送上來的閾值內容一致（[不一致時](../design/multi-cluster-tenants.md#3-閾值收成一份)）。
4. **規則的寫法。** 輸入是租戶 exporter 序列的聚合，`by(...)` 只要含 `tenant`、`instance`、`pod`、`namespace`、`node` 任一個，就必須同時含 `da_cluster`；兩邊都是這類序列的配對（`on(...)`）也一樣。pre-commit 檢查這一點，刻意跨叢集看的規則要在規則正上方宣告理由（[寫法](../design/multi-cluster-tenants.md#4-規則的寫法)）。
5. **告警帶 `da_cluster`。** 送到 Alertmanager 的告警都有這個 label：規則算出來就帶著的，是序列所屬的叢集；沒有的，送出時補上評估它的那台 Prometheus 的叢集。Alertmanager 的 warning／critical 去重（[ADR-103](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)）把它納入，兩個叢集的同名告警互不壓制，所以同一個 `metric_group` 裡的 warning 與 critical 必須有相同的叢集範圍；通知的分組（`group_by`）預設不變（[細節](../design/multi-cluster-tenants.md#5-告警上的叢集去重與通知)）。
6. **「該有卻沒有」逐叢集判定。** 租戶在 `_expected_exporters`（見 [ADR-302](./302-multi-tenant-grouping-architecture.md)）把條目寫成 `種類@叢集`（`mariadb@edge-a`），就是宣告那個叢集要有這一種 exporter 在回報，沒有回報就對那個叢集告警；只寫種類（`mariadb`）時，在至少一個叢集出現就算存在。有哪些叢集由平台在 `conf.d` 根目錄 `_defaults.yaml` 的 `clusters:` 宣告，不從收到的資料推測；列了之後，da-guard 擋下清單外的叢集 ID，tenant-api 拒收寫入時新加的（原本就在檔案裡、或從 profile 與平台檔來的只提醒），所以新叢集要先由平台列入，租戶才能宣告；列出的叢集沒有任何租戶 exporter 資料送到時，中央對它告警，直到恢復或從清單拿掉（[寫法與注意事項](../integration/federation-integration.md#讓邊緣失聯時有告警)）。`clusters:` 選填，沒寫時叢集 ID 打錯的結果是對那個不存在的叢集發缺席告警（[寫法與範例](../design/multi-cluster-tenants.md#6-逐叢集的存在判定)）。
7. **沒設 `da_cluster` 的 Prometheus 在上線時被指出來。** `da-tools federation-check edge` 與 `byo-check prometheus` 讀實際那台 Prometheus 的設定，沒有值就失敗；`da-tools onboard --scrape-config` 分析既有的 `prometheus.yml` 時印出 WARN。`byo-check` 對著查詢層（Thanos Querier、VictoriaMetrics）時略過這一項，要改用 `federation-check edge` 逐台檢查。這些檢查都只看一個地方，不需要推算 relabel 的結果（[各項檢查](../design/multi-cluster-tenants.md#7-上線檢查)）。

守住這些條款的測試列在[規格〈測試〉](../design/multi-cluster-tenants.md#測試)。

#### 叢集身分的範例

本 repo 的 Prometheus 設定（每台各填自己的值）：

```yaml {.quote src="k8s/03-monitoring/configmap-prometheus.yaml"}
global:
# ...
  external_labels:
    da_cluster: lab
```

同一個租戶 `db-a` 在 `edge-a`、`edge-b` 各有一台位址同為 `10.0.0.5:50000` 的資料庫，`edge-a` 那台故障。中央 Prometheus 從兩個叢集收到的序列：

```text
db_expected{tenant="db-a", da_cluster="edge-a", instance="10.0.0.5:50000"}  1
db_expected{tenant="db-a", da_cluster="edge-b", instance="10.0.0.5:50000"}  1
db_up{tenant="db-a", da_cluster="edge-a", instance="10.0.0.5:50000"}        0
db_up{tenant="db-a", da_cluster="edge-b", instance="10.0.0.5:50000"}        1
```

配對不含叢集身分：沒有結果，不告警（`edge-b` 的成功把 `edge-a` 遮掉）。

```promql
max by(tenant, instance) (db_expected)
  unless on(tenant, instance)
max by(tenant, instance) (db_up == 1)
```

配對含叢集身分：一筆結果 `{tenant="db-a", da_cluster="edge-a", instance="10.0.0.5:50000"}`。

```promql
max by(tenant, da_cluster, instance) (db_expected)
  unless on(tenant, da_cluster, instance)
max by(tenant, da_cluster, instance) (db_up == 1)
```

`db_expected` 與 `db_up` 是為了說明而取的名字，不是平台的指標。規則包裡同樣形狀的實際案例（`DB2DatabaseDown`，兩個叢集的實例位址相同）在 `tests/rulepacks/rule-pack-cluster-masking_test.yaml`。

逐叢集宣告 exporter（第 6 點）的設定、序列與告警，見[規格〈宣告的範例〉](../design/multi-cluster-tenants.md#宣告的範例)。

## 後果與已知限制

### 中央 Exporter 架構

- 閾值只有一份部署要管：exporter 以多副本做高可用，邊緣的 Prometheus 之間沒有相依，也不需要協調邏輯。
- 邊緣評估時，邊緣的 recording rule 若讀 threshold-exporter 送出的序列，邊緣要從中央聯邦拉這些序列；`da-tools rule-pack-split` 的報告在 `validation.edge_central_inputs` 列出來。例如 Kubernetes 規則包的租戶集合（[ADR-402](./402-tenant-mapping-topologies.md)「基礎設施指標的租戶歸屬」）與租戶自助告警的閾值；每個規則包要拉哪些，見[多叢集整合指南](../integration/federation-integration.md#邊緣要從中央拉的序列)。
- 若之後「每個邊緣叢集各放一個 exporter」的需求很大，要面對部分重新設計。

### 多叢集同租戶的已知限制

- **一台 Prometheus 直接抓好幾個叢集時不適用。** external label 只有一個值。這種部署要自己在各叢集的抓取 job 上寫 `da_cluster`（序列上已有的值優先於 external label），lint 不檢查那個寫法。
- **維護模式是整個租戶。** 無法只對一個叢集進維護。
- **各叢集不能有不同的閾值。** 同一個租戶在所有叢集用同一組閾值。
- **兩個叢集相加才越過閾值的告警不觸發。** 規則包的加總與租戶自助告警都在每個叢集各自計算、各自比對閾值（[各 recipe 的語意](../design/multi-cluster-tenants.md#租戶自助告警)）。
- **`absence` recipe 維持「任一個叢集有就算有」。** 租戶的所有叢集都沒有這個指標時才告警；只有某個叢集缺、別的叢集還有時不告警。原因是 recipe 沒有地方宣告指標該出現在哪些叢集。
- **自訂告警不能只針對某一個叢集。** recipe 的 selector 不接受 `da_cluster`，這一條自訂告警在載入時被拒。
- **只寫種類的租戶可能沒有任何訊號。** 某個叢集的抓取目標已經不在（例如 Service 被移除）、另一個叢集還有回應時，`TenantExporterReplicaDown` 與 `TenantExporterAbsent` 都不響，要逐叢集宣告才有。
- **逐叢集的存在判定要在序列帶 `da_cluster` 的地方評估。** 也就是收了各叢集資料的中央 Prometheus。各叢集拿同一份租戶設定、各自評估告警規則的部署請只寫種類，否則本地沒有這一種 exporter 時，會對每一個宣告的叢集各發一則。中央 Prometheus 自己直接抓、沒帶 `da_cluster` 的 exporter 序列，會讓那一種在所有宣告的叢集都不告警，要在那個抓取 job 寫上 `da_cluster`（[各種部署的結果](../design/multi-cluster-tenants.md#在哪裡評估)）。
- **叢集失聯的告警只看有租戶 exporter 的叢集。** 沒有租戶 exporter 的叢集列進 `clusters:` 會一直響；各叢集自己評估告警規則的部署，會對其他每個列出的叢集告警，本地抓取沒寫 `da_cluster` 時連自己也算在內，請不要在那裡寫這份清單。
- **兩項 Kubernetes「設定了卻沒有對應資料」檢查可能誤報或漏報。** 它們假設同一個叢集的兩種資料帶同一個 `da_cluster`，假設不成立時就會誤報或漏報（[情形](../design/multi-cluster-tenants.md#誤報與漏報)）。另外，`VersionAwareThresholdInert` 只看容器 CPU 的版本閾值，只設 memory 的租戶不會被指出來。
- **通知預設不按叢集拆。** 同一條告警在幾個叢集同時觸發時是一則通知，內建的 Slack 模板看不出是哪幾個叢集。要每個叢集各收一則，把 `da_cluster` 加進 `group_by`；租戶自助告警（`Custom_*`）的分組固定，不受這個設定影響。做法與代價見 [通知路由與收件者](../integration/notification-routing.md#一個租戶跑在多個叢集)，預設不改的原因見[規格 §5](../design/multi-cluster-tenants.md#5-告警上的叢集去重與通知)。
- **遷移來的客戶規則不會自動按叢集計算。** `da-tools migrate` 保留客戶原本的分組、不補 `da_cluster`，只在報告標出。
- **有幾條告警刻意跨叢集看。** `MassExporterOutage` 不會指出是哪個叢集；兩個叢集各有一組獨立的複寫時，另一個叢集的 primary 可能讓 `MariaDBNoPrimary` 不告警。完整清單與理由見[規格〈刻意跨叢集的告警〉](../design/multi-cluster-tenants.md#刻意跨叢集的告警)。

設上 external label 之後告警、silence 與邊緣本地查詢會看到的變化，見[規格 §1](../design/multi-cluster-tenants.md#1-叢集身分的來源)；規則在沒有 `da_cluster` 的序列上照樣運作，升級順序不拘。

## 考慮過的替代方案

### 部署架構

| 方案 | 判斷 | 原因 |
|------|------|------|
| 邊緣 Exporter + 中央聚合 | 延後 | 每個邊緣都要各自設定，中央要追蹤 N 個實例；N 個 exporter 升級版本時要彼此協調；中央彙整邊緣資料時可能出現資料重複或遺漏。決策當時估計要多 6–8 週開發（實例管理框架、彙整邏輯、多層設定驗證） |
| 同時實作兩種架構 | 不採用 | 時程延後、初期複雜度過高、難以測試 |
| 只實作邊緣架構 | 不採用 | 違背先交付最小可用版本的原則，也拖累客戶的時程 |

### 多叢集的叢集身分

- **沿用 `cluster` 這個名字。** RabbitMQ、Elasticsearch 的 exporter 自己就輸出 `cluster`（該服務自己的叢集名），而 Prometheus 遇到同名 label 有兩種行為，兩種都會出錯。預設情況下保留抓取設定寫的值、把 exporter 的改名為 `exported_cluster`，讀 exporter 那個 `cluster` 的規則就讀到平台的叢集 ID。設了 `honor_labels: true` 時（中央從邊緣拉資料的 federation job 就是）保留 exporter 的值，叢集身分被換成服務自己的叢集名。所以用平台專屬的名字。
- **在每個抓取 job 用 relabel 寫入 `da_cluster`。** 好處是規則評估時序列上就有值。但要寫的地方有四處（租戶 exporter、容器指標、volume 指標、Pod 狀態指標），其中一處還得限定在單一 Service 上；只寫了一部分時，需要把兩種來源配對的容器告警會配不上而靜默。要在部署前擋下這種設定，檢查工具就得靜態推算 relabel 的結果，等於重做一遍 Prometheus 的行為，補不完。而規則真正需要叢集身分的地方只有兩個叢集的資料相遇之處，那裡的資料已經帶著 external label。
- **只在已經帶 `instance` 這類 label 的地方加 `da_cluster`，租戶層級的聚合維持跨叢集一份。** 要改的地方少得多。但規則分層部署時（本文的邊緣評估、[多叢集整合指南](../integration/federation-integration.md#邊緣評估)），租戶層級的 recording rule 是在各邊緣叢集算的：兩個邊緣各送一條同名序列到中央，結果與「全部在中央評估」時不同。逐叢集是兩種部署方式下結果一致的最粗粒度。比值類的規則也無法把各邊緣的比值再合成整個租戶的比值。
- **不支援，並擋下跨叢集的租戶。** 要擋也得先有叢集身分；而 DR 對與多地部署正是 N:1 列出的典型場景。

## 實作位置

- `da-tools federation-check` 可分別驗證邊緣叢集、中央叢集與端對端（`edge` / `central` / `e2e`）。
- `da-tools rule-pack-split` 把 Rule Pack 拆成邊緣與中央兩部分，也能輸出 Prometheus Operator 使用的 PrometheusRule CRD（Kubernetes 自訂資源，`--operator`）。
- `da-tools operator-generate --kustomize` 產生列出所有 CRD 檔的 `kustomization.yaml`；`da-tools drift-detect --mode operator` 比對叢集上的 PrometheusRule CRD 與本地檔案。
- 多叢集同租戶的部分見[規格〈實作位置〉](../design/multi-cluster-tenants.md#實作位置)。

## 相關

- [多叢集同租戶規格](../design/multi-cluster-tenants.md) — 規則與告警的逐叢集語意、存在判定、上線檢查、測試與實作位置
- [ADR-103](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) — 嚴重度去重的 inhibit 規則，逐叢集配對
- [ADR-402](./402-tenant-mapping-topologies.md) — 租戶與 namespace 的映射（1:1、N:1）；基礎設施指標的租戶歸屬
- [ADR-403](./403-operator-native-integration-path.md) — Rule Pack 怎麼掛進 Prometheus（ConfigMap 或 Operator）
- [ADR-302](./302-multi-tenant-grouping-architecture.md) — `_expected_exporters`
- [多叢集整合指南](../integration/federation-integration.md) — 詳細的整合步驟
- [接上你自己的 Alertmanager](../integration/byo-alertmanager-integration.md)
