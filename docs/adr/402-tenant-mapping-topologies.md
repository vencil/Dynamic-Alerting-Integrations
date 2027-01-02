---
title: "ADR-402: 租戶映射拓撲 (1:1, N:1)"
tags: [adr, architecture]
audience: [platform-engineers]
lang: zh
id: ADR-402
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-03-16
updated_at: 2027-01-02
---
# ADR-402: 租戶映射拓撲 (1:1, N:1)

> **Language / 語言：** **中文 (Current)** | [English](./402-tenant-mapping-topologies.en.md)

## 狀態

**Accepted**（2026-03-16）

## 決策摘要

**一條序列屬於哪個租戶，由它的 `namespace` 決定；namespace 屬於哪個租戶由平台在 conf.d 宣告，沒宣告的租戶就是與它的 ID 同名的 namespace。資料庫指標與磁碟、PVC、節點這類基礎設施指標都是這樣認。exporter 不在租戶的 namespace 裡、或資料要跨叢集送到中央時，改由平台的抓取 job（`tenant-exporters`）在抓取時寫上 `tenant`。** 支援一個 namespace 是一個租戶（1:1，預設），與多個 namespace 屬於同一個租戶（N:1）。一個實例裡有好幾個租戶（1:N）時，Oracle 與 DB2 的 tablespace 使用率在規則評估時移轉租戶，見 [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)；其他帶分區 label 的指標由使用者在抓取時自己改寫 `tenant`。

## 背景

企業環境中，資料庫實例與租戶的對應並非總是一對一：

| 拓撲 | 說明 | 典型場景 |
|:-----|:-----|:---------|
| **1:1** | 一個 namespace／實例對應一個租戶 | 獨立部署的微服務、專用 DB |
| **N:1** | 多個 namespace／實例聚合為一個租戶 | 多叢集同租戶、DR 對、讀寫分離 |
| **1:N** | 單一實例內含多個邏輯租戶 | Oracle 多 schema、DB2 多 tablespace、共享 RDS |

**1:N。** 共享實例的指標只帶 `instance`，不帶租戶；租戶藏在 `schema`、`tablespace` 這類 label 裡，或根本不在指標上。exporter 不知道實例內部怎麼劃分給租戶。要讓規則包對同一個實例上的不同租戶套用不同的閾值，`tenant` 必須寫在規則包讀的那條序列上。

**基礎設施指標。** 抓取設定可以把幾個 namespace 的資料庫指標標成同一個 `tenant`，但基礎設施指標（磁碟、PVC、節點這類）只帶 `namespace`，看不到那層設定：

- **只憑名稱認租戶會漏告警。** 租戶 `db-a` 的 Pod 跑在 `db-a-read` 與 `db-a-write` 時，拿租戶 ID 找 namespace 找不到任何序列，告警永遠不觸發。namespace 的名稱往往早就定了，不能為了告警改名。
- **只憑名稱認租戶也會認錯。** 有人建立了一個 ID 恰好與別人的 namespace 同名的租戶，就會收到那個 namespace 的告警。
- **1:N 本質上做不到。** 一顆 PVC 無法按 schema／tablespace 拆給不同租戶。

## 決策

支援兩種拓撲：

1. **1:1（預設）**：一個 namespace 是一個租戶，不需要額外設定。
2. **N:1**：多個 namespace 屬於同一個租戶。在 conf.d 宣告一次，資料庫與 Kubernetes 告警都照它認，見〈[基礎設施指標的租戶歸屬](#基礎設施指標的租戶歸屬)〉。由平台的抓取 job 寫 `tenant` 時，那個 job 的 `relabel_configs` 也要把這幾個 namespace 標成同一個租戶；`scaffold_tenant.py --namespaces ns1,ns2` 產生這段設定。

### 資料庫指標的租戶歸屬

規則包讀 exporter 序列時，兩種來源都認：

- **平台的抓取 job（`job="tenant-exporters"`）**：用序列上的 `tenant`。
- **其他任何 job**：序列沒有 `tenant`，由 `namespace` 對照 conf.d 的宣告補上。沒有宣告的 namespace 不讀。

所以原本就在抓的 exporter 不必為了平台改抓取設定，序列只要帶 `namespace`。這個 `namespace` 必須由抓取設定寫上（target label），job 也不能開 `honor_labels`：不然 exporter 自己送的 `namespace` 會被當真，一個租戶就能把序列算到別的租戶頭上。blackbox 探測例外：探測序列的 namespace 是探測程式的，不是被探測端點的擁有者，只認平台的抓取 job。

**其他 job 的序列自己帶著 `tenant` 時不採信，也不讀。** 抓取設定沒有寫 `tenant` 時，序列上的值是 exporter 自己送的，相信它就等於讓一個租戶把資料掛到另一個租戶名下。

**同一台 exporter 被兩種來源都抓到時，只用平台的 job。** 加總才不會變兩倍。同一台指 `namespace`、叢集與 `instance` 都相同；只有你的 job 在抓的那幾台照樣讀，所以可以逐台換成平台的 job。兩邊都用 Kubernetes 服務探索、沒有改寫 `instance` 時，值都是 `<Pod IP>:<port>`。有一邊改寫了 `instance` 時，同一台會被當成兩台，加總變兩倍：讓兩邊寫一樣的值，或只留一個 job。

規則包的作者只寫指標名稱，這段讀法由產生器寫進每條規則，它的檢查模式會擋下其他寫法。

範例：conf.d 有租戶 `shop`，沒有其他宣告，Prometheus 裡有這三條序列：

```text
redis_up{job="redis-metrics", namespace="shop", instance="a"} 0
redis_up{job="redis-metrics", namespace="lab", instance="b"} 0
redis_up{job="redis-metrics", namespace="dev", instance="c", tenant="shop"} 0
```

只有第一條會告警，歸 `shop`。`lab` 不是任何租戶的 namespace；第三條的 `tenant` 是 exporter 自己寫的。這些情形釘在 `tests/rulepacks/tenant-from-namespace_test.yaml`。

對照表是 recording rule `tenant:exporter_namespace:info`，由 `da_tenant_namespace` 算出。threshold-exporter 停掉時沿用停掉前的內容，直到它恢復，這段期間資料庫掛掉仍然會告警。例外是 Prometheus 也在這段期間停了超過一小時：對照會遺失，要等 threshold-exporter 恢復。

同一個 namespace 裡有好幾個租戶、各有自己的 exporter 時，抓取設定從 Service 的 label 或 annotation 寫 `tenant`（[接上你自己的 Prometheus](../integration/byo-prometheus-integration.md#其他對應方式)）；每個 exporter 仍只屬於一個租戶，等同 1:1。

N:1 的一個常見情形是同一個租戶跑在好幾個叢集。這時每台 Prometheus 另外標出自己在哪個叢集，規則逐（租戶、叢集）計算，見 [ADR-401](./401-multi-cluster-deployment.md)「多叢集同租戶」。下面說的基礎設施告警也逐叢集判定；namespace 的宣告不分叢集，同一個 namespace 名稱在每個叢集都屬於同一個租戶。

**一個實例裡有好幾個租戶（1:N，例如一台 Oracle 的多個 schema）時，分區層級的指標由實例擁有者宣告歸屬，在規則評估時移轉租戶，見 [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)。** 共用實例的指標分兩種：帶分區 label（`tablespace`、`schema` 這類）的可以分給各租戶，實例層級的（連線數、記憶體、等待事件、存活判定）屬於整台實例，歸給實例的擁有者，也就是 namespace 那個租戶。目前支援的是 Oracle 與 DB2 的 tablespace 使用率：擁有者在自己的 `_partition_owners` 寫「哪個資料庫（`db_name`）的哪個 tablespace 交給哪個租戶」，threshold-exporter 送出 `da_partition_owner`，tablespace 的 recording rule 以 join 把序列移給該租戶，沒宣告的留給擁有者。

規則包讀的是抓到的那條序列，所以另外產生一條帶 `tenant` 的平行序列不會改變告警落在哪個租戶（見「考慮過的替代方案」）。也不能讓每個 schema 各跑一個 exporter：平台附的 Oracle 與 DB2 exporter 設定（`rule-packs/exporters/`）讀的是整台實例的視圖（Oracle 的 `v$session`、`dba_tablespace_usage_metrics`，DB2 的 `MON_GET_DATABASE`），每個 exporter 都會送出同一份數字，告警重複、連線倍增。

其他帶分區 label 的指標，**在抓取時自己寫 `metric_relabel_configs`**（Prometheus 在每條抓到的序列存進資料庫前套用的 relabel 規則）：依序列上區分租戶的 label 改寫 `tenant`。平台不產生也不檢查這段設定。

### 範例：共用實例的 `metric_relabel_configs`

加在抓共用實例的那個 scrape job 下。`metric_relabel_configs` 在 `relabel_configs` 之後套用，所以會蓋過從 namespace 寫進去的 `tenant`。

範例沿用 tablespace 序列只為示範寫法。Oracle 與 DB2 的 tablespace 使用率請改用 `_partition_owners`，**兩者不能用在同一批序列上**：relabel 在抓取時就改掉 `tenant`，宣告的鍵（擁有者、`db_name`、tablespace）對不上任何序列，分區不會移轉；擁有者在那個資料庫上還有其他 tablespace 序列時（例如下面留給擁有者的 `SYSTEM`），`PartitionOwnerUnmatched` 會對擁有者告警。


```yaml
metric_relabel_configs:
  # 一台共用的 Oracle：APP_A_* 這些 tablespace 屬於 db-a，APP_B_* 屬於 db-b
  - source_labels: [tablespace]
    regex: "APP_A_.*"
    target_label: tenant
    replacement: db-a
  - source_labels: [tablespace]
    regex: "APP_B_.*"
    target_label: tenant
    replacement: db-b
```

抓到的序列（指標與 label 是平台附的 Oracle exporter 設定 `rule-packs/exporters/oracle.yaml` 定義的）：

```text
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="APP_A_DATA", type="PERMANENT", db_name="ORCL", dbid="1234567890"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="APP_B_DATA", type="PERMANENT", db_name="ORCL", dbid="1234567890"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="SYSTEM", type="PERMANENT", db_name="ORCL", dbid="1234567890"}
query_interval{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", query="oracle_liveness"}
```

存進 Prometheus 的序列：

```text
oracledb_tablespace_used_percent{db_name="ORCL", dbid="1234567890", instance="oracle-prod-01:9161", namespace="db-shared", tablespace="APP_A_DATA", tenant="db-a", type="PERMANENT"}
oracledb_tablespace_used_percent{db_name="ORCL", dbid="1234567890", instance="oracle-prod-01:9161", namespace="db-shared", tablespace="APP_B_DATA", tenant="db-b", type="PERMANENT"}
oracledb_tablespace_used_percent{db_name="ORCL", dbid="1234567890", instance="oracle-prod-01:9161", namespace="db-shared", tablespace="SYSTEM", tenant="db-shared", type="PERMANENT"}
query_interval{instance="oracle-prod-01:9161", namespace="db-shared", query="oracle_liveness", tenant="db-shared"}
```

沒配中的 tablespace（`SYSTEM`）與沒有 `tablespace` 的序列（存活判定讀的 `query_interval{query="oracle_liveness"}`）留在原本的 `tenant`：實例層級的指標分不給任何一個 schema 租戶。

### 基礎設施指標的租戶歸屬

**一個 namespace 屬於哪個租戶，由平台在 conf.d 根目錄 `_defaults.yaml` 的 `namespace_tenants:` 宣告（namespace → 租戶）。沒列到的租戶，就是與它的 ID 同名的那個 namespace；列到的租戶，只有列出來的那些 namespace。**

以 namespace 當鍵，所以一個 namespace 不會有兩個租戶，一個租戶可以有好幾個 namespace。這個區段寫在租戶自己的檔案裡不生效：認領一個 namespace 等於收下它的告警，資料本身看不出認領對不對，只能由平台決定。一列寫錯（名稱不合法、租戶沒宣告）時，那個 namespace 不屬於任何人，該租戶也不退回同名，由 `da-guard` 報錯；退回會讓打錯的字變成別人的告警。

threshold-exporter 把完整的對照（包含沒宣告、用同名的）送成 `da_tenant_namespace{tenant, tenant_namespace}`，讀它的規則不必自己補預設。

例：根目錄 `_defaults.yaml` 寫了下面這段，conf.d 另有沒列在這裡的租戶 `db-a`：

```yaml
namespace_tenants:
  shop-prod: shop
  shop-read: shop
```

threshold-exporter 送出三條，Kubernetes 規則包因此把 `shop-prod` 與 `shop-read` 的 Pod 都算給 `shop`，`db-a` 維持同名；名叫 `shop` 的 namespace 不屬於任何租戶：

```text
da_tenant_namespace{tenant="db-a", tenant_namespace="db-a"} 1
da_tenant_namespace{tenant="shop", tenant_namespace="shop-prod"} 1
da_tenant_namespace{tenant="shop", tenant_namespace="shop-read"} 1
```

[ADR-105](105-custom-alert-engine.md) 的自助告警讓租戶對平台的基礎設施指標（例如 kubelet 的 `kubelet_volume_stats_*`）設條件。這些指標來自 cAdvisor、kubelet 與 kube-state-metrics，原生只帶 `namespace`、不帶 `tenant`。

**抓取時不寫 `tenant`；需要租戶的地方從 `namespace` 推出來。** 平台附的 Prometheus 設定（`k8s/03-monitoring/configmap-prometheus.yaml`）的 kubelet 抓取 job 只保留 `db-` 開頭的 namespace，不寫 `tenant`；自建的 Prometheus 與 Prometheus Operator 的 kubelet ServiceMonitor 也不必寫。推導發生在三處：

- 平台規則包的 recording rule（Prometheus 預先計算並存成新序列的查詢）以 join 從上面的對照取得 `tenant`。
- 自助告警的編譯器讀這類指標時，序列已帶 `tenant` 就沿用，沒有才以 join 從上面的對照取得。編譯出的規則包自己記錄一份 `custom:tenant_namespace:info`，內容與 Kubernetes 規則包的租戶集合相同，所以沒裝 Kubernetes 規則包也能用。哪些指標屬於這類，由 `rule-packs/threshold-registry.yaml` 裡沒有 `presence` 的 pack（kubernetes）的 `metric_prefixes` 決定：`container_`、`kube_`、`kubelet_`。
- 租戶自己寫的規則以 `namespace="<租戶的 namespace>", tenant=""` 選這類序列；寫成 `tenant="<租戶>"` 會被自訂規則 lint 擋下，因為那樣選不到任何序列。

**哪些 namespace 算租戶，由 conf.d（租戶設定目錄）宣告的租戶決定，不由 namespace 的名稱決定。** Kubernetes 規則包先把 `da_tenant_namespace` 整理成租戶集合 `tenant:namespace_declared:info`（每個 namespace 一條，帶它的 `tenant`，不帶 `da_cluster`），需要租戶的規則都以 `* on(namespace) group_left(tenant)` 與這個集合 join，不在集合裡的 namespace 不讀。Prometheus 裡還沒有 `da_tenant_namespace` 時（exporter 或邊緣的聯邦設定還沒更新），集合改用 `tenant_metadata_info` 以同名建立。平台附的抓取設定仍只保留 `db-` 開頭的 namespace，但那只是為了少抓一些序列，不決定租戶身分：宣告了、namespace 卻不是 `db-` 開頭的租戶，在平台附的設定下抓不到它的資料，看門告警 `CustomRecipeDiskInert` 會指出來；沒宣告的 namespace，即使是 `db-` 開頭，Kubernetes 規則包也不判定。

集合的來源只在 threshold-exporter 所在的那台 Prometheus。多叢集部署時（[ADR-401](./401-multi-cluster-deployment.md)、[多叢集整合指南](../integration/federation-integration.md#步驟-4把-kubernetes-規則包拆到邊緣)），threshold-exporter 在中央，而 Kubernetes 規則包的 recording rule 在邊緣算，所以邊緣要多一個 federation job 從中央拉 `da_tenant_namespace` 與 `tenant_metadata_info`；中央從邊緣拉資料時則要排除這兩條，否則同一個租戶會有兩份。`da-tools rule-pack-split` 的報告在 `validation.edge_central_inputs` 列出邊緣規則讀的中央序列。邊緣沒拉到時，Kubernetes 規則包在那個叢集沒有任何租戶，告警全部靜默；中央的 `KubernetesTenantScopeMissing` 會指出「這個叢集有租戶 exporter 在回報，卻沒有送回租戶集合」。

多叢集集中評估時，邊緣只送帶 `tenant` 的序列，外加租戶 namespace 裡的 cAdvisor（`container_*`）與 kubelet（`kubelet_*`）序列，自訂告警在中央從 `namespace` 推出租戶（[多叢集整合指南](../integration/federation-integration.md#步驟-3把資料送到中央)）。kube-state-metrics 的原始序列不送，所以讀 `kube_*` 的自訂告警在這種部署不會觸發，Kubernetes 規則包的 recording rule 也因此一律在邊緣算。

例：kubelet 送出 `kubelet_volume_stats_available_bytes{namespace="db-a", persistentvolumeclaim="data"}` 與同名的 `_capacity_bytes` 時，看門告警讀的 recording rule 得到 `tenant:kubelet_volume_stats:count{tenant="db-a"}`；只帶 `tenant`、沒有 `namespace` 的序列不算任何租戶的（`tests/rulepacks/rule-pack-kubernetes-custom-disk-inert_test.yaml` 的 B 與 B2 兩個案例）。

例：conf.d 宣告了 `db-a` 與 `shop-a`，都沒列在 `namespace_tenants:`，叢集裡另有沒宣告的 `db-x`。`tenant:namespace_declared:info` 只有 `{namespace="db-a"}` 與 `{namespace="shop-a"}`；`db-x` 的 Pod 不進任何租戶的計數。`shop-a` 設了磁碟告警、Pod 在跑，但平台附的抓取設定濾掉了它的 kubelet 指標，於是 `CustomRecipeDiskInert{tenant="shop-a"}` 響起；同樣情形的未宣告 namespace 不響（同一個測試檔的 K 與 L 兩個案例，以及 `tests/rulepacks/rule-pack-kubernetes-tenant-scope_test.yaml`）。

## 後果與已知限制

### 共用實例

以下是那段 `metric_relabel_configs` 的限制；前兩項（實例層級的指標分不開、只有擁有者宣告 exporter）對 [ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) 的分區宣告也一樣，它的其他限制寫在那篇。

- **`metric_relabel_configs` 只分得開帶租戶 label 的序列。** 實例層級的指標（存活判定、整個實例的連線數）留在 namespace 那個租戶，讀它們的告警不會分到 schema 租戶。
- **只有 namespace 那個租戶宣告這個 exporter。** exporter 存活判定讀的序列（Oracle 是 `query_interval{query="oracle_liveness"}`）沒有 tablespace label，留在 namespace 租戶。schema 租戶若在 `_expected_exporters` 宣告 `oracle`，`TenantExporterAbsent` 找不到它的存活序列，會一直觸發。
- **這段設定由使用者自己維護。** 平台不產生也不檢查；regex 沒配中時序列留在原本的 `tenant`，不會報錯。寫的人得知道 schema 怎麼對應到 exporter 的 label。
- **設定目錄裡的 `_instance_mapping.yaml` 沒有任何東西讀。** threshold-exporter 本來就不讀它，產生與探索它的工具也已移除。留著不會報錯，也不生效，可以刪掉。

### 資料庫指標

- **序列要帶 `namespace`。** 沒有 `namespace`、也不是平台的 job 抓的序列，不屬於任何租戶，不會告警，也沒有東西提醒。
- **不在租戶 namespace 裡的 exporter 要用平台的抓取 job。** 例如集中放在一個 namespace 的 exporter、監控 RDS 的 exporter。
- **多叢集仍然要在邊緣寫 `tenant`。** 對照表只在評估告警的 Prometheus 上有；邊緣送到中央的資料也是用 `tenant` 挑的。
- **同一個 namespace 裡，平台的 job 只抓了其中一台時，其他 job 抓的同一個指標不會讀。** 一個 namespace 的同一種 exporter 用同一個 job 抓。
- **租戶 namespace 裡一般應用的 `jvm_*`、`nginx_*` 也會被判斷。** 應用自己送出同名指標，就和 exporter 送的一樣。

### 基礎設施指標

- **租戶自己寫的規則要給 lint 看 conf.d。** `da-tools lint` 與 `migrate` 帶 `--config-dir` 才讀得到這份對照；不帶時以同名判定：`lint` 會擋下 namespace 與 ID 不同名的租戶讀這類指標的規則；`migrate` 只擋寫明其他 namespace 的規則，沒寫 namespace 的會改寫成只讀同名的那個，因此讀錯地方。
- **自己寫的規則不會跟著宣告變。** 這種規則把 namespace 寫死在選擇器裡。namespace 改給別的租戶之後，原租戶已載入的規則仍讀得到它，直到規則改掉並重新載入；`lint` 只看得到檔案，看不到 Prometheus 載入了什麼。所以要先處理原租戶的規則，再改宣告。規則包與 `_custom_alerts` 每次評估都讀對照，沒有這個問題。
- **宣告不分叢集。** 同一個 namespace 名稱在兩個叢集屬於不同租戶時，無法宣告。
- **沒宣告時，能建立租戶的人就能取得同名 namespace 的告警。** 要避免這件事，把那個 namespace 宣告給它真正的租戶。
- **同一租戶的兩個 namespace 有同名的 Pod、PVC 或工作負載時，告警取較差的那個，不會分開。** 這類告警只帶租戶與物件名稱，不帶 `namespace`。
- **根目錄的 `_defaults.yaml` 整份解析失敗時，宣告跟著失效，全部退回同名判定**，直到檔案修好；設定解析失敗本身會告警。
- **忘了宣告時沒有告警提醒。** 宣告與抓取設定寫的租戶互相矛盾時，`NamespaceTenantScrapeMismatch` 會響；沒有宣告的 namespace 則無從比對。 [ADR-105](105-custom-alert-engine.md) 的看門告警 `CustomRecipeDiskInert` 只看已對到租戶的 namespace 裡有沒有 Pod 在跑，所以不會指出漏掉的宣告；導入時要自己確認。
- **分層評估多一份部署契約。** 邊緣要從中央拉 `da_tenant_namespace` 與 `tenant_metadata_info`。只拉後者時，邊緣以同名判定，不讀宣告，中央的 `KubernetesTenantScopeStale` 會指出是哪個叢集；兩個都漏設時中央的 `KubernetesTenantScopeMissing` 會響，但在它 `for: 10m` 之前，那個叢集的 Kubernetes 告警是靜默的。threshold-exporter 停止回報超過 5 分鐘時集合也會清空，這段期間由 `ThresholdExporterAbsent` 告警。
- **查詢成本。** 租戶範圍以 join 決定，Prometheus 要先選出全部 namespace 的序列再比對，無法在選擇器裡就濾掉；大叢集上規則評估讀的序列較多，抓取端的 `db-` 篩選仍在時差異有限。

## 考慮過的替代方案

### 資料庫指標的 `tenant` 寫在哪裡

- **一律在抓取時寫**：規則最簡單。但每個已經有 Prometheus 的團隊都要改抓取設定、換掉原本的 job，用舊 `job` 篩選的規則與 dashboard 也要跟著改；N:1 的對照要在抓取設定與 conf.d 各寫一次。
- **把每個指標先轉成帶 `tenant` 的另一條序列**：規則只要換名字。但每個租戶的 exporter 序列都多存一份，還要維護一份指標清單，漏列的指標不會告警也不會報錯。
- **序列上有 `tenant` 就用，沒有才對照**：少一個條件。但 exporter 自己送的 `tenant` 也會被採信。
- **只信平台的 job，其餘由 `namespace` 對照**（採用）：已經在抓的不用改，對照只寫一次。代價是每個讀取多一次 join，規則檔變長，由產生器維護。

### 共用實例的租戶在哪一層切開

- **用 recording rule 產生帶 `tenant` 的平行序列**：不必動 exporter 與抓取設定。但規則包讀的是原始序列上的 `tenant`，平行序列另有名字，告警仍落在 namespace 那個租戶；要接上，每個規則包都得改讀平行序列，而被切開的那部分序列數還會加倍。
- **在 exporter 內建映射**：單一元件處理，但 exporter 的職責是把 YAML 設定轉成指標，映射屬於資料正規化，放進去就越界；映射一改就要重啟 exporter，影響所有租戶的指標；HA 部署下兩個 exporter 還得維持一致的映射。
- **在 Alertmanager 映射**：只影響通知路徑，但太晚：Alertmanager 只處理已觸發的告警，無法在指標層級拆分；Grafana 這類工具直接查 Prometheus，看不到映射。
- **外部 proxy**：完全解耦，但多一個元件、多一段延遲、運維更複雜。
- **每個 schema 各跑一個 exporter**：不需要映射。但平台附的 exporter 設定讀的是整台實例的視圖，每個 exporter 送出同一份數字：告警重複、連線倍增。
- **在抓取時寫 `tenant`**（分區宣告不涵蓋的指標仍用這個做法）：規則包不必改，序列數也不加倍。但與基礎設施指標的取捨相同：要每一種安裝方式（平台附的 Prometheus、自建的、Prometheus Operator 的 ServiceMonitor）都照做才成立，改了要重新載入，regex 沒配中不會報錯，平台也驗不到實際生效的設定。代價見「後果與已知限制」的「共用實例」。
- **規則評估時依分區歸屬接上租戶**（採用，[ADR-110](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)）：宣告寫在 conf.d，由 threshold-exporter 送出、熱重載，不必動 Prometheus 設定，與安裝方式無關，和基礎設施指標「在規則裡推導」的選擇一致。宣告用精確值，同一個分區宣告兩次可以在讀設定時擋下。代價是每條分區層級的規則多一段 join，由產生規則包的工具生成。

### 基礎設施指標的租戶在哪裡寫

- **抓取時把 `namespace` 寫成 `tenant`**：規則可以直接讀 `tenant`。但這要每一種安裝方式都照做才成立，平台只控制得了自己附的 Prometheus 設定。Prometheus Operator 的安裝裡，kubelet 的 ServiceMonitor 來自上游 chart（kube-prometheus-stack）；Helm 覆寫 list 時整份取代，客戶加一條 relabel 就得連同上游預設的那幾條 drop 一起抄，而那些預設會隨 chart 版本改變，平台的文件守不住。漏做的安裝上，讀這些指標的規則選不到序列、不會告警。kube-state-metrics 的指標本來就只以 `namespace` 讀，兩種做法並存也讓「這類指標帶不帶 `tenant`」沒有單一答案。
- **在規則裡從 `namespace` 推導**（採用）：與安裝方式無關，也與 kube-state-metrics 的讀法一致。代價是每條讀這類指標的規則都要推導一次，由規則包的 recording rule 與自助告警的編譯器負責，租戶自己寫的規則則由 lint 檢查寫法。

### 哪些 namespace 算租戶

- **以 namespace 名稱的正規表示式認定（例如 `db-.+`）**：寫法簡單，選擇器裡就能濾掉。但租戶的清單就有了兩份：conf.d 一份、正規表示式一份，兩份不一致時規則包判定的租戶與平台認得的租戶不同；而把租戶命名慣例寫進規則，違反規則不得寫死租戶的原則。
- **在中央相交**：邊緣不必拉租戶清單。但邊緣得把所有 namespace 的序列都送到中央，federation 的流量與中央的序列數隨叢集裡的 namespace 數成長，而不是隨租戶數。
- **讓每個邊緣設定自己的正規表示式**：不必聯邦。但每個叢集各一份租戶清單，與第一項同樣的問題，只是份數更多。
- **要求租戶 ID 與 namespace 同名**：不必宣告，規則最簡單。但 namespace 往往早於平台存在，改名等於重新部署；讀寫分離這種一個租戶兩個 namespace 的情形也做不到。
- **讀 namespace 上的 label 或 annotation**：Kubernetes 內建，不必動 conf.d。但 kube-state-metrics 預設不送 namespace 的 label，要另外開；能改 namespace 的人就能決定告警送給誰，而平台審核設定的流程看不到這個改動。
- **由租戶在自己的檔案認領 namespace**：不必經過平台。但沒有任何資料能驗證認領，寫錯或惡意都會收走別人的告警。
- **與 conf.d 宣告的租戶集合 join**（採用）：租戶清單只有一份，與其他規則包一致。代價是 namespace 與租戶 ID 不同名時要由平台多寫一列、分層評估時邊緣要從中央聯邦兩條序列，以及上面列的查詢成本。

## 相關

- [ADR-401](./401-multi-cluster-deployment.md) — 多叢集部署：同一個租戶跨叢集時的叢集身分 `da_cluster`
- [ADR-403](./403-operator-native-integration-path.md) — 規則包以 projected volume 分發
- [ADR-105](105-custom-alert-engine.md) — 自助告警與基礎設施指標
- [多叢集整合指南](../integration/federation-integration.md)
- [Prometheus Recording Rules](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/)
- [Prometheus `metric_relabel_configs`](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#metric_relabel_configs)
