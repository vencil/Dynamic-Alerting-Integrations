---
title: "ADR-006: 租戶映射拓撲 (1:1, N:1)"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: zh
id: ADR-006
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-03-16
updated_at: 2026-12-20
---
# ADR-006: 租戶映射拓撲 (1:1, N:1)

> **Language / 語言：** **中文 (Current)** | [English](./006-tenant-mapping-topologies.en.md)

## 狀態

✅ **Accepted**（v2.1.0）。

2026-06-14 修訂：磁碟、PVC、節點這類基礎設施指標只支援 1:1 歸屬（見「基礎設施指標的租戶歸屬」）。

2026-11-21 修訂：同一個租戶跑在多個叢集時，以每台 Prometheus 的 external label `da_cluster` 標出叢集，規則與告警逐叢集計算（見「多叢集同租戶」）。

2026-11-22 修訂：通知的分組預設不按叢集拆；租戶可以逐叢集宣告預期的 exporter（`種類@叢集`）；Kubernetes 的兩項「設定了卻沒有對應資料」檢查逐叢集判定。

2026-11-23 修訂：租戶自助告警（`Custom_*`）逐叢集判定，只有 `absence` recipe 維持整個租戶；`da-tools byo-check prometheus` 與 `da-tools onboard` 也指出沒設 `da_cluster` 的 Prometheus。

2026-11-24 修訂：改寫為現行行為。決策不變。補上兩項限制：產生的 1:N 映射規則不在平台附的 Prometheus 部署裡，平台的規則包也不讀映射後的序列。

2026-11-28 修訂：基礎設施指標在抓取時不再把 `namespace` 寫成 `tenant`；需要租戶的規則與自助告警從 `namespace` 推出租戶，平台附的 Prometheus、自建的 Prometheus 與 Prometheus Operator 三種安裝方式都一樣（見「基礎設施指標的租戶歸屬」）。

2026-11-25 修訂：同一個 `metric_group` 的 warning 與 critical 必須有相同的叢集範圍，由 CI 檢查；「多叢集同租戶」哪些逐叢集、哪些不逐叢集改寫為現況，補上 `MariaDBNoPrimary` 與 `da-tools migrate` 兩項限制。

2026-11-28 修訂：以 recording rule 產生映射序列的 1:N 做法與它的工具一併移除。共用實例改為規劃在規則評估時依「分區歸屬」接上租戶（[#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)），在那之前於抓取時自己寫 `metric_relabel_configs`（見「共用實例」）。

2026-12-03 修訂：共用實例的 tablespace 由實例擁有者在 `_partition_owners` 交給其他租戶，Oracle 與 DB2 的 tablespace 規則在評估時依它移轉租戶（[ADR-040](./040-partition-owner-join.md)）；其餘共用實例的指標仍在抓取時自己寫 `metric_relabel_configs`。

2026-12-20 修訂：Kubernetes 規則包判定的租戶 namespace 改由 conf.d 宣告的租戶集合決定，不再以 namespace 名稱的 `db-` 前綴認定；抓取設定的 `db-` 篩選只剩減少抓取量的作用。多叢集分層評估時，邊緣要從中央聯邦拉租戶清單（見「基礎設施指標的租戶歸屬」）。

## 決策

**租戶與實例的對應關係在抓取時處理：抓取設定把序列標上 `tenant`。threshold-exporter 不處理映射。** 支援兩種拓撲：

1. **1:1（預設）**：一個 namespace 是一個租戶。抓取時把 `namespace` 寫成 `tenant`，不需要額外設定。
2. **N:1**：多個 namespace 屬於同一個租戶。抓取設定用 `relabel_configs` 的 regex 把這幾個 namespace 都標成同一個 `tenant`；`scaffold_tenant.py --namespaces ns1,ns2` 產生這段設定。

同一個 namespace 裡有好幾個租戶、各有自己的 exporter 時，抓取設定從 Service 的 label 或 annotation 寫 `tenant`（[設計文件 §2.3](../design/config-driven.md#23-tenant-namespace-映射模式-tenant-namespace-mapping)）；每個 exporter 仍只屬於一個租戶，等同 1:1。

N:1 的一個常見情形是同一個租戶跑在好幾個叢集。這時每台 Prometheus 另外標出自己在哪個叢集，規則逐（租戶、叢集）計算，見下方「多叢集同租戶」。

**一個實例裡有好幾個租戶（1:N，例如一台 Oracle 的多個 schema）時，分區層級的指標由實例擁有者宣告歸屬，在規則評估時移轉租戶，見 [ADR-040](./040-partition-owner-join.md)。** 共用實例的指標分兩種：帶分區 label（`tablespace`、`schema` 這類）的可以分給各租戶，實例層級的（連線數、記憶體、等待事件、存活判定）屬於整台實例，歸給實例的擁有者，也就是 namespace 那個租戶。目前支援的是 Oracle 與 DB2 的 tablespace 使用率：擁有者在自己的 `_partition_owners` 寫「哪個資料庫（`db_name`）的哪個 tablespace 交給哪個租戶」，threshold-exporter 送出 `da_partition_owner`，tablespace 的 recording rule 以 join 把序列移給該租戶，沒宣告的留給擁有者。

規則包讀的是抓到的序列上的 `tenant`，所以另外產生一條帶 `tenant` 的平行序列不會改變告警落在哪個租戶（見「考慮過的替代方案」）。也不能讓每個 schema 各跑一個 exporter：平台附的 Oracle 與 DB2 exporter 設定（`rule-packs/exporters/`）讀的是整台實例的視圖（Oracle 的 `v$session`、`dba_tablespace_usage_metrics`，DB2 的 `MON_GET_DATABASE`），每個 exporter 都會送出同一份數字，告警重複、連線倍增。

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
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="APP_A_DATA", type="PERMANENT"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="APP_B_DATA", type="PERMANENT"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", tablespace="SYSTEM", type="PERMANENT"}
query_interval{instance="oracle-prod-01:9161", namespace="db-shared", tenant="db-shared", query="oracle_liveness"}
```

存進 Prometheus 的序列：

```text
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tablespace="APP_A_DATA", tenant="db-a", type="PERMANENT"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tablespace="APP_B_DATA", tenant="db-b", type="PERMANENT"}
oracledb_tablespace_used_percent{instance="oracle-prod-01:9161", namespace="db-shared", tablespace="SYSTEM", tenant="db-shared", type="PERMANENT"}
query_interval{instance="oracle-prod-01:9161", namespace="db-shared", query="oracle_liveness", tenant="db-shared"}
```

沒配中的 tablespace（`SYSTEM`）與沒有 `tablespace` 的序列（存活判定讀的 `query_interval{query="oracle_liveness"}`）留在原本的 `tenant`：實例層級的指標分不給任何一個 schema 租戶。

### 多叢集同租戶：叢集身分與告警粒度

**同一個租戶可以出現在多個叢集。每台 Prometheus 用一個 external label `da_cluster` 說明自己在哪個叢集；凡是以租戶 exporter 序列為輸入的規則，聚合與比對都以（tenant、da_cluster）為單位，告警也逐叢集各發一次。**

這是 N:1 裡「多叢集同租戶、DR 對（主站與備援站各一套）」的契約。逐叢集的有：規則包、Alertmanager 的 warning／critical 去重、exporter 缺席告警（租戶逐叢集宣告時，第 6 點）、Kubernetes 的兩項「設定了卻沒有對應資料」檢查、租戶自助告警（`Custom_*`，`absence` recipe 除外）。工具方面，`da-tools federation-check`、`byo-check`、`onboard` 會指出沒設 `da_cluster` 的 Prometheus（第 7 點）；`diagnose`、`backtest`、`threshold-recommend` 逐叢集判定；`migrate` 原樣保留客戶規則的分組，沒帶 `da_cluster` 的只標出來。不逐叢集的部分列在「後果與已知限制」。

#### 契約

1. **叢集身分的來源。** 每台 Prometheus 在 `global.external_labels` 設 `da_cluster: <叢集 ID>`，一台一行，抓取 job 不必寫任何東西。external label 是 Prometheus 在資料離開它時加上的：送往 Alertmanager 的告警、`/federate`、remote write 都會帶。所以兩個叢集的序列或告警相遇的地方（中央 Prometheus、Alertmanager）看到的資料已經分得出叢集；只評估自己叢集的 Prometheus，序列上沒有這個 label，規則的分組自然等同逐租戶。單一叢集的部署也要設，值固定即可。
2. **叢集 ID。** 在整個平台內唯一，每個叢集一個、不隨時間改變；同一個叢集裡的 Prometheus 副本（HA 對）用同一個值。已經照 [Federation 整合指南](../integration/federation-integration.md) 設了 `external_labels.cluster` 的部署，`da_cluster` 用同一個值、與它並列。
3. **閾值仍是租戶一份。** 閾值、維護狀態、租戶 metadata 由 threshold-exporter 送出，一個租戶一組，不分叢集。這些序列若是從別的叢集 federate 上來，身上也會帶 `da_cluster`；規則一律先以 `by(tenant)` 收成一份，再用 `on(tenant) group_left` 套到該租戶的每個叢集（`group_left` 表示右邊一條序列可以配左邊多條），所以帶不帶結果相同。前提是各叢集送上來的閾值內容一致。
4. **規則的寫法。** 輸入是租戶 exporter 序列的聚合，`by(...)` 只要含 `tenant`、`instance`、`pod`、`namespace`、`node` 任一個，就必須同時含 `da_cluster`。兩邊都是這類序列的配對（`on(...)`）也一樣。`check_cluster_identity.py`（pre-commit）讀規則的語法樹檢查這一點；刻意跨叢集看的規則，在規則正上方寫 `# da_cluster: tenant-wide <finding 種類> (<labels>) — <理由>` 宣告，例如 `TenantExporterReplicaDown`。
5. **告警帶 `da_cluster`。** 送到 Alertmanager 的告警都有這個 label：規則算出來的告警若已經帶著（它讀的序列來自哪個叢集），就是那個值；沒有的，Prometheus 送出時補上自己的 external label，也就是「評估這條規則的那台 Prometheus 所在的叢集」。Alertmanager 的 warning／critical 去重（[ADR-001](./001-severity-dedup-via-inhibit.md)）把它納入，兩個叢集的同名告警互不壓制。去重只把「兩則都帶 `da_cluster`」或「兩則都不帶」的告警配成一對，所以同一個 `metric_group` 裡的 warning 與 critical 必須有相同的叢集範圍：規則算出來的結果都帶 `da_cluster`，或都不帶。一條逐叢集、另一條講整個租戶時，在序列帶 `da_cluster` 的 Prometheus 上兩則配不成對，critical 觸發時 warning 照樣通知。`check_metric_group_pairs.py`（pre-commit）對規則包裡每個 `metric_group` 的 warning 與 critical 檢查這一點，叢集範圍的判定與 `check_cluster_identity.py` 是同一套；兩條都不帶是允許的，同一台 Prometheus 評估時它們送出去帶的是同一個值（或都沒有），照樣成對。通知的分組（`group_by`，決定哪些告警合成同一則通知）預設不變：同一條告警在幾個叢集同時觸發時是一則通知，裡面裝著各叢集的告警；會不會逐條列出告警與它的 `da_cluster`，取決於接收端用的模板（見已知限制）。要每個叢集各收一則的部署或租戶，把 `da_cluster` 加進自己的 `group_by`。租戶自助告警（`Custom_*`）例外：它們走另一條分組固定為 `[tenant, alertname]` 的路由，租戶的 `group_by` 對它們不適用。只讀 threshold-exporter 序列的告警（例如「租戶沒設定閾值」）帶的是後一種值：它講的是整個租戶，label 上的叢集只代表是哪一台算出來的。
6. **「該有卻沒有」逐叢集判定。** 租戶可以在設定裡宣告自己預期出現在哪些叢集；有宣告時，任一個宣告的叢集沒有回報就告警。沒宣告時，只要在至少一個叢集出現就算存在。宣告的位置是租戶頂層的 `_expected_exporters`（見 [ADR-010](./010-multi-tenant-grouping.md)），它列出租戶跑哪些種類的 exporter：條目只寫種類（`mariadb`）就是沒宣告叢集；寫成 `種類@叢集`（`mariadb@edge-a`）就是宣告「這個叢集要有這一種 exporter 在回報」，其中叢集是該叢集 Prometheus 的 `da_cluster` 值。同一個種類只能擇一寫法，兩種並寫會被拒收。叢集 ID 只能用英數字與 `.`、`_`、`-`（英數字開頭與結尾，最長 63 個字元，大小寫有別）；`da_cluster` 的值含其他字元（例如 `/`、`:`）的叢集目前無法逐叢集宣告。逐叢集的缺席告警（`TenantExporterAbsent`）帶的 `da_cluster` 就是宣告的那個叢集。平台沒有叢集清單，不檢查宣告的叢集是否存在：叢集 ID 打錯時，結果是對那個不存在的叢集發缺席告警。
7. **沒設 `da_cluster` 的 Prometheus 在上線時被指出來。** `da-tools federation-check edge` 讀實際那台 Prometheus 的設定，`external_labels.da_cluster` 沒有值時 `edge_cluster_identity` 這項檢查失敗；`da-tools byo-check prometheus` 同樣讀實際載入的設定，沒有值時 `cluster_identity` 這項檢查失敗、結束碼 1（同一輪有呼叫錯誤時是 2）；對著回 404 的查詢層（Thanos Querier、VictoriaMetrics）時這項略過，要用 `federation-check edge` 逐台檢查。`da-tools onboard --scrape-config` 分析既有的 `prometheus.yml` 時，沒有值會在 stderr 印出 WARN，並寫進 `scrape-analysis.yaml` 的 `cluster_identity`（`set`、`missing`，檔案沒有 `global` 段時是 `unknown`）。本 repo 自己的 Prometheus 設定由 `check_scrape_reachability.py` 檢查同一件事（`CLUSTER-IDENTITY`）。這些檢查都只看一個地方，不需要推算 relabel 的結果。

這些條款由下列測試守住：`tests/rulepacks/rule-pack-cluster-masking_test.yaml`（一個叢集健康、另一個故障時只對故障的叢集告警）、`tests/rulepacks/test_cluster_metamorphic.py`（每個規則包測試加上叢集 label 重跑）與 `tests/dx/fixtures/custom_alerts_promtool/per_cluster.yaml`（每一種自助告警 recipe 在兩個叢集上的結果）守第 4 點；`tests/alertmanager-inhibit/inhibit_semantics_test.go` 守第 5 點的去重，`tests/lint/test_check_metric_group_pairs.py` 守同一個 `metric_group` 的叢集範圍一致；`tests/rulepacks/rule-pack-liveness-per-cluster_test.yaml` 與 `components/threshold-exporter/app/pkg/config/expected_exporters_test.go` 守第 6 點；`tests/ops/test_federation_check.py`、`tests/ops/test_byo_check.py`、`tests/ops/test_onboard_platform.py` 與 `tests/lint/test_check_scrape_reachability.py` 守第 7 點。

#### 範例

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

逐叢集宣告的實際樣子（第 6 點）。租戶 `db-a` 的設定：

```yaml
tenants:
  db-a:
    _expected_exporters: [mariadb@edge-a, mariadb@edge-b, redis]
```

`edge-a` 的 MariaDB exporter 消失、`edge-b` 的還在，Redis exporter 只在 `edge-b`。中央 Prometheus 上的序列：

```text
tenant_expected_exporter{tenant="db-a", pack="mariadb", expected_cluster="edge-a"}  1
tenant_expected_exporter{tenant="db-a", pack="mariadb", expected_cluster="edge-b"}  1
tenant_expected_exporter{tenant="db-a", pack="redis"}                               1
mysql_up{job="tenant-exporters", tenant="db-a", da_cluster="edge-b"}                1
redis_up{job="tenant-exporters", tenant="db-a", da_cluster="edge-b"}                1
```

三分鐘後有一則告警：`TenantExporterAbsent{tenant="db-a", pack="mariadb", da_cluster="edge-a"}`。`edge-b` 的 MariaDB 與只寫種類的 Redis 都不告警。同樣的序列，若租戶只寫 `_expected_exporters: [mariadb, redis]`，沒有任何告警：`edge-b` 有一台在回報就算存在。這兩種情形是 `tests/rulepacks/rule-pack-liveness-per-cluster_test.yaml` 的 L1 與 L2（測試用的叢集名是 `east`、`west`）。

### 基礎設施指標的租戶歸屬

**磁碟、PVC、節點這類基礎設施指標，只支援 1:1 的租戶歸屬（一個 namespace 是一個租戶）。**

[ADR-024](024-version-aware-threshold-via-dimensional-label.md) 的自助告警讓租戶對平台的基礎設施指標（例如 kubelet 的 `kubelet_volume_stats_*`）設條件。這些指標來自 cAdvisor、kubelet 與 kube-state-metrics，原生只帶 `namespace`、不帶 `tenant`。

**抓取時不寫 `tenant`；需要租戶的地方從 `namespace` 推出來，一個 namespace 就是一個租戶。** 平台附的 Prometheus 設定（`k8s/03-monitoring/configmap-prometheus.yaml`）的 kubelet 抓取 job 只保留 `db-` 開頭的 namespace，不寫 `tenant`；自建的 Prometheus 與 Prometheus Operator 的 kubelet ServiceMonitor 也不必寫。推導發生在三處：

- 平台規則包的 recording rule（Prometheus 預先計算並存成新序列的查詢）以 `label_replace` 把 `namespace` 複製成 `tenant`。
- 自助告警的編譯器讀這類指標時，序列已帶 `tenant` 就沿用，沒有才從 `namespace` 補上。哪些指標屬於這類，由 `rule-packs/threshold-registry.yaml` 裡沒有 `presence` 的 pack（kubernetes）的 `metric_prefixes` 決定：`container_`、`kube_`、`kubelet_`。
- 租戶自己寫的規則以 `namespace="<租戶>", tenant=""` 選這類序列；寫成 `tenant="<租戶>"` 會被自訂規則 lint 擋下，因為那樣選不到任何序列。

**哪些 namespace 算租戶，由 conf.d 宣告的租戶決定，不由 namespace 的名稱決定。** threshold-exporter 為每個宣告的租戶輸出一條 `tenant_metadata_info{tenant="<租戶>"}`；Kubernetes 規則包先把它整理成租戶集合 `tenant:namespace_declared:info`（`namespace` 等於租戶 id，不帶 `da_cluster`），每條把 `namespace` 寫成 `tenant` 的規則都以 `and on(namespace)` 與這個集合相交。平台附的抓取設定仍只保留 `db-` 開頭的 namespace，但那只是為了少抓一些序列，不決定租戶身分：宣告了、namespace 卻不是 `db-` 開頭的租戶，在平台附的設定下抓不到它的資料，看門告警 `CustomRecipeDiskInert` 會指出來；沒宣告的 namespace，即使是 `db-` 開頭，Kubernetes 規則包也不判定。這也代表：租戶 id 與 namespace 不同名的租戶，收不到基礎設施告警；N:1 宣告的 namespace（例如 `ns-prod`）規則包不讀。

集合的來源只在 threshold-exporter 所在的那台 Prometheus。多叢集分層評估時（[Federation 整合指南](../integration/federation-integration.md) §8），threshold-exporter 在中央，而 Kubernetes 規則包的 recording rule 在邊緣算，所以邊緣要多一個 federation job 從中央拉 `tenant_metadata_info`（§8.4）；中央從邊緣拉資料時則要排除它，否則同一個租戶會有兩條。`da-tools rule-pack-split` 的報告在 `validation.edge_central_inputs` 列出邊緣規則讀的中央序列。邊緣沒拉到時，Kubernetes 規則包在那個叢集沒有任何租戶，告警全部靜默；中央的 `KubernetesTenantScopeMissing` 會指出「這個叢集有租戶 exporter 在回報，卻沒有送回租戶集合」。

多叢集集中評估時，邊緣只送帶 `tenant` 的序列，外加租戶 namespace 裡的 cAdvisor（`container_*`）與 kubelet（`kubelet_*`）序列，自訂告警在中央從 `namespace` 推出租戶（[Federation 整合指南](../integration/federation-integration.md) §4）。kube-state-metrics 的原始序列不送，讀 `kube_*` 的自訂告警在這種部署不會觸發。

例：kubelet 送出 `kubelet_volume_stats_available_bytes{namespace="db-a", persistentvolumeclaim="data"}` 與同名的 `_capacity_bytes` 時，看門告警讀的 recording rule 得到 `tenant:kubelet_volume_stats:count{tenant="db-a"}`；只帶 `tenant`、沒有 `namespace` 的序列不算任何租戶的（`tests/rulepacks/rule-pack-kubernetes-custom-disk-inert_test.yaml` 的 B 與 B2 兩個案例）。

例：conf.d 宣告了 `db-a` 與 `shop-a`，叢集裡另有沒宣告的 `db-x`。`tenant:namespace_declared:info` 只有 `{namespace="db-a"}` 與 `{namespace="shop-a"}`；`db-x` 的 Pod 不進任何租戶的計數。`shop-a` 設了磁碟告警、Pod 在跑，但平台附的抓取設定濾掉了它的 kubelet 指標，於是 `CustomRecipeDiskInert{tenant="shop-a"}` 響起；同樣情形的未宣告 namespace 不響（同一個測試檔的 K 與 L 兩個案例，以及 `tests/rulepacks/rule-pack-kubernetes-tenant-scope_test.yaml`）。

## 背景

企業環境中，資料庫實例與租戶的對應並非總是一對一：

| 拓撲 | 說明 | 典型場景 |
|:-----|:-----|:---------|
| **1:1** | 一個 namespace／實例對應一個租戶 | 獨立部署的微服務、專用 DB |
| **N:1** | 多個 namespace／實例聚合為一個租戶 | 多叢集同租戶、DR 對、讀寫分離 |
| **1:N** | 單一實例內含多個邏輯租戶 | Oracle 多 schema、DB2 多 tablespace、共享 RDS |

**1:N。** 共享實例的指標只帶 `instance`，不帶租戶；租戶藏在 `schema`、`tablespace` 這類 label 裡，或根本不在指標上。exporter 不知道實例內部怎麼劃分給租戶。要讓規則包對同一個實例上的不同租戶套用不同的閾值，`tenant` 必須寫在規則包讀的那條序列上。

**多叢集同租戶。** 規則裡有兩類寫法在同租戶跨叢集時會出錯：

- **互相遮蔽。** 存活判定寫成「預期存在的實例，扣掉有成功回報的實例」，兩邊以 `on(tenant, instance)` 配對。兩個叢集各有一台位址相同的實例時（各叢集內部網段重複很常見），健康的那台會把故障的那台消掉，故障的叢集不告警。
- **悄悄合併。** `sum by(tenant)` 會把兩個叢集加在一起，`max by(tenant)` 只留下較大的那個。值班人員看不出是哪個叢集，數值也不再對應任何一個資料庫。

**基礎設施指標。** 本 ADR 的 N:1 靠抓取設定把幾個 namespace 標成同一個 `tenant`，而基礎設施指標直接以 `namespace` 當租戶，拿不到那層映射：

- **N:1 會靜默漏告警。** 指標被標成 `tenant="db-a-read"`，但租戶的設定用的是 `db-a` 這個名字，兩者對不上，告警永遠不觸發。
- **1:N 本質上做不到。** 一顆 PVC 無法按 schema／tablespace 拆給不同租戶。

## 後果與已知限制

### 共用實例

以下是那段 `metric_relabel_configs` 的限制；前兩項（實例層級的指標分不開、只有擁有者宣告 exporter）對 [ADR-040](./040-partition-owner-join.md) 的分區宣告也一樣，它的其他限制寫在那篇。

- **`metric_relabel_configs` 只分得開帶租戶 label 的序列。** 實例層級的指標（存活判定、整個實例的連線數）留在 namespace 那個租戶，讀它們的告警不會分到 schema 租戶。
- **只有 namespace 那個租戶宣告這個 exporter。** exporter 存活判定讀的序列（Oracle 是 `query_interval{query="oracle_liveness"}`）沒有 tablespace label，留在 namespace 租戶。schema 租戶若在 `_expected_exporters` 宣告 `oracle`，`TenantExporterAbsent` 找不到它的存活序列，會一直觸發。
- **這段設定由使用者自己維護。** 平台不產生也不檢查；regex 沒配中時序列留在原本的 `tenant`，不會報錯。寫的人得知道 schema 怎麼對應到 exporter 的 label。
- **設定目錄裡的 `_instance_mapping.yaml` 沒有任何東西讀。** threshold-exporter 本來就不讀它，產生與探索它的工具也已移除。留著不會報錯，也不生效，可以刪掉。

### 多叢集同租戶的已知限制

- **升級順序不拘。** 規則在沒有 `da_cluster` 的序列上照樣運作，結果與不分叢集時相同；external label 設上去之後，離開那台 Prometheus 的資料才開始帶它。
- **告警在 Alertmanager 那一端多一個 label。** 設上 external label 之後，Alertmanager 把帶新 label 的告警視為另一條：新的立刻出現並通知一次，舊的那條要等到它過期才消失，中間兩條並存。
- **既有的 silence 仍然有效。** silence 以它列出的 label 比對，告警多一個 label 不影響。
- **在邊緣叢集本地看不到叢集。** 邊緣 Prometheus 的查詢、`ALERTS` 序列、告警 annotation 裡的 `$labels.da_cluster` 都是空的；值在資料到了 Alertmanager 或中央之後才有。
- **一台 Prometheus 直接抓好幾個叢集時不適用。** external label 只有一個值。這種部署要自己在各叢集的抓取 job 上寫 `da_cluster`（序列上已有的值優先於 external label），lint 不檢查那個寫法。
- **各叢集的閾值要一致。** 每個叢集各有一份 threshold-exporter 並 federate 到中央時，中央以 `by(tenant)` 把它們收成一份，取其中較大的值；內容不一致時，中央用的不是任何一個叢集自己的那組。
- **加總是逐叢集的。** 「該租戶所有實例加總」的規則（例如鎖等待、deadlock 次數）在每個叢集各自加總、各自比對閾值。
- **租戶自助告警（`Custom_*`）逐叢集判定。** 除了 `absence`，每一種 recipe 都以（租戶、叢集）為單位計算與比對：取最大值的（`threshold`）用該叢集自己的值；加總的（`rate`）只加該叢集的序列；算比值的（`ratio`、`forecast` 的比值模式、`slo_burn_rate`）分子與分母都只用該叢集的；分位數（`p99_latency`）與趨勢預測（`forecast`）也各叢集各算。`slo_burn_rate` 的長窗、短窗與壞事件下限要在同一個叢集同時成立，一個叢集的長窗不會與另一個叢集的短窗湊成一則告警。「等於某個代碼」的寫法（`op: "=="`）每個符合的叢集各發一則。告警帶 `da_cluster`，值是那個叢集自己的；閾值與維護狀態仍是租戶一份（第 3 點）。所以在收了多個叢集資料的 Prometheus 上，要兩個叢集相加才越過閾值的告警不觸發（兩個叢集各 40/s、閾值 50/s：不告警），被另一個叢集流量沖淡的比值照樣觸發（`east` 沒有錯誤、流量是 `west` 的一百倍，`west` 的錯誤率是 10%、閾值 5%：合算約 0.1%，逐叢集則 `west` 告警，值是 10%）。在序列沒有 `da_cluster` 的單一 Prometheus 上，結果與不分叢集時相同。這些情形由 `tests/dx/fixtures/custom_alerts_promtool/per_cluster.yaml` 守住。
- **`absence` recipe 維持「任一個叢集有就算有」。** recipe 沒有地方宣告指標該出現在哪些叢集，依第 6 點，沒宣告時在至少一個叢集出現就算存在。所以租戶的所有叢集都沒有這個指標時才告警；只有某個叢集缺、別的叢集還有時不告警。這則告警講的是整個租戶，規則算出來時不帶叢集（送出時補上的是評估它的那台 Prometheus 的叢集，同第 5 點後半）。編譯出來的規則檔在這條規則正上方寫 `# da_cluster: tenant-wide by-drops-cluster (tenant) — …`，註明它是刻意跨叢集判定的。
- **自訂告警不能只針對某一個叢集。** recipe 的 `selectors` 與 `selectors_re` 不接受 `da_cluster`，這一條自訂告警在載入時被拒，租戶的其他自訂告警照常載入。原因是序列只有在各叢集資料相遇的地方才帶這個 label：同一份設定在中央 Prometheus 上會只看指定的叢集，在各叢集自己評估規則的部署上卻沒有任何序列符合，告警不會響，也沒有提示。
- **逐叢集的存在判定要在序列帶 `da_cluster` 的地方評估。** 也就是收了各叢集資料的中央 Prometheus；規則分層部署時告警規則本來就放在那裡。各叢集拿同一份租戶設定、各自評估告警規則的部署，本地序列沒有 `da_cluster`，`種類@叢集` 在那裡等同只寫種類：本地有這一種 exporter 就全部算存在，本地沒有時則對該種類每一個宣告的叢集各發一則，告警上的叢集是本地 Prometheus 看不到的那些。這種部署請只寫種類，各叢集用各自的租戶設定。邊緣 Prometheus 若在抓取 job 上自己寫了 `da_cluster`、又拿共用的租戶設定自行評估，情況更糟：本地序列只帶本地那個叢集，其他宣告的叢集即使全部健康也會一直告警。
- **沒有 `da_cluster` 的存在序列，對每個宣告的叢集都算存在。** 上一項的另一面：中央 Prometheus 若自己也直接抓租戶 exporter，那份本地序列會讓所有宣告的叢集都不告警。要逐叢集判定，就在那個抓取 job 上寫 `da_cluster`。
- **「設定了卻沒有對應資料」的兩項 Kubernetes 檢查逐叢集判定，不需要宣告。** 「設了自訂 recipe 的磁碟告警卻沒有對應資料」（`CustomRecipeDiskInert`）以（租戶、叢集）為單位：租戶在某個叢集有 Pod 在跑、那個叢集卻沒有它的磁碟資料，就對那個叢集告警，別的叢集有資料不算數；租戶沒有 Pod 在跑的叢集不告警。「設了依版本區分的閾值卻沒有版本資料」（`VersionAwareThresholdInert`）以叢集為單位：設了這種閾值的租戶有 Pod、卻完全沒有 Pod label 資料的叢集各發一則。它只看容器 CPU 的版本閾值；只設了 memory 版本閾值的租戶不在這條告警的範圍內（它的閾值同樣會因為沒有 Pod label 而不生效，但這條告警不會指出來）。只跑其他租戶的叢集不告警，那裡沒有要套用的版本閾值。兩條告警都帶 `da_cluster`，annotation 會寫出是哪個叢集。在序列都沒有 `da_cluster` 的單一 Prometheus 上，設了版本閾值的租戶全都沒有 Pod 時，`VersionAwareThresholdInert` 不響，即使別的租戶有 Pod、也沒有 Pod label 資料；租戶的第一個 Pod 出現後才會響。帶 `da_cluster` 的情形由 `tests/rulepacks/rule-pack-kubernetes-sentinels-per-cluster_test.yaml` 守住，單一 Prometheus 的情形由 `tests/rulepacks/rule-pack-kubernetes-sentinel_test.yaml` 的案例 F、F2 守住。
- **這兩項檢查假設同一個叢集的兩種資料帶同一個 `da_cluster`。** 兩種資料指的是「有 Pod 在跑」與它要對照的那一種（磁碟資料、Pod label 資料）；它們經過同一台 Prometheus，所以要嘛都帶、要嘛都不帶。假設不成立時，結果可能是誤報，也可能是漏報。誤報：一種帶 `da_cluster`、另一種不帶，或同一個叢集同時經由帶 label 的 federation 與不帶 label 的本地抓取進來、而對照的資料只在其中一條路徑上，告警會對其實正常的叢集響（不分叢集時不響）。漏報：對照的資料以「另一個叢集」的身分進來時會替它消掉告警。例如叢集 A 的 Pod 資料不帶 label、也真的沒有 Pod label 資料，而叢集 B 的 Pod label 資料不帶 label，B 的資料就被當成 A 的。這裡刻意不採用「沒有 `da_cluster` 的資料替每個叢集都算數」的寬鬆規則（exporter 缺席告警有這條）：那樣中央 Prometheus 自己抓的叢集有資料時，會遮住另一個真的缺資料的叢集。中央自己抓的叢集（不帶 label）與 federate 上來的叢集（帶 label）並存時，兩邊各自判定，結果正確。
- **不逐叢集的部分。** 「多個租戶的 exporter 同時缺席」的彙總告警（`MassExporterOutage`）以（租戶、種類）為單位計數，一個種類宣告了幾個叢集都算一組，規則算出的告警不帶 `da_cluster`（到 Alertmanager 時只帶評估它那台 Prometheus 的叢集），不會指出是哪個叢集大量缺席。租戶自助告警的 `absence` recipe 不分叢集（見上）。「同租戶還有健康的抓取目標、但其中一個掛了」的告警（`TenantExporterReplicaDown`）刻意維持跨叢集比對：只寫種類的租戶某個叢集整個掛掉時，只要那個叢集的抓取目標仍被發現、讀到 `up=0`，那是唯一的訊號。目標本身已經不在（例如 Service 被移除）時這條告警也不會響，而只寫種類的租戶因為另一個叢集有回應，exporter 缺席告警（`TenantExporterAbsent`）同樣不響：這種情形沒有任何訊號，要逐叢集宣告才有。「租戶沒有可寫的 primary」的告警（`MariaDBNoPrimary`）逐叢集各發，但其中「這個租戶在別的叢集有沒有可寫節點」刻意跨叢集看：一組複寫橫跨兩個叢集（primary 在一邊、replica 在另一邊）時，只有 replica 的那個叢集不必告警。代價是兩個叢集各有一組獨立的複寫時，一個叢集失去 primary、而它還有 replica 的 IO thread 連著來源，另一個叢集的 primary 會讓它不告警。`da-tools migrate` 照客戶原本的寫法保留分組、不補 `da_cluster`，點名 `tenant`、`instance`、`pod`、`namespace`、`node` 卻沒有 `da_cluster` 的 `by(...)`／`on(...)` 只在報告標出，要不要補由人判斷；遷移後的規則由 edge（或單一 Prometheus）載入。
- **維護模式是整個租戶。** 無法只對一個叢集進維護。
- **各叢集不能有不同的閾值。** 同一個租戶在所有叢集用同一組閾值。
- **通知預設不按叢集拆。** 平台不附通知模板，看到的是 Alertmanager 內建模板的輸出。兩個叢集同時觸發時，email 內文、PagerDuty 的 details、webhook payload 逐條列出告警與它的 `da_cluster`；單行標題是 `[FIRING:2] <告警名> <租戶> (<其他共同 label>)`，沒有叢集（只有一個叢集觸發時，標題會帶出叢集，因為那時它是整組共同的 label）。內建的 Slack 模板只有標題、沒有內文，兩個叢集同時觸發時看不出是哪兩個，要用逐條列出告警的自訂模板。PagerDuty 一組是一個 incident，所有叢集都恢復後才 resolve。預設不改的原因：租戶的 route 帶不帶 `group_by`，看部署的 `_routing_defaults`、routing profile 與租戶自己的 `_routing` 合起來最後有沒有值（`da-tools init` 產生的 `_defaults.yaml` 有給）；最後沒有值的租戶（哪一層都沒給，或租戶把它寫成 `null` 或空列表蓋掉）才沿用根 route 的分組，所以改平台預設值只會影響到這一部分租戶，不是全部；另一個原因是下面的第一項代價。
- **把 `da_cluster` 加進 `group_by` 有兩項代價。** 一、講整個租戶的告警（第 5 點後半）帶的是評估它的那台 Prometheus 的叢集，幾台 Prometheus 評估同一批規則時會變成每台各一則。二、在運作中的 Alertmanager 上改一條 route 的 `group_by`，該 route 當下觸發中的每一組都會再通知一次（分組的 key 變了），以分組為 key 的接收端（PagerDuty）會開新的 incident；舊的 incident Alertmanager 不會替它 resolve（恢復通知送到的是新的 key），要手動關閉。設定寫法見 [BYO Alertmanager 整合指南](../integration/byo-alertmanager-integration.md)。

### 基礎設施指標

- **N:1 客戶在遷移當天就會收到訊號。** [ADR-024](024-version-aware-threshold-via-dimensional-label.md) 的看門告警 `CustomRecipeDiskInert`：租戶設了磁碟告警、它的 Pod 也在跑，但歸屬後的磁碟指標一直沒出現，它就會響。N:1 客戶因此收到「這條告警沒生效」的明確訊號，而不是無聲漏報。
- **N:1 不支援。** 等真有 N:1 客戶（例如讀寫分離的資料庫）需要基礎設施告警，再把映射補上。
- **租戶 id 必須等於 namespace。** 租戶集合以租戶 id 當 namespace 比對，不同名的租戶收不到基礎設施告警，也沒有訊號指出這件事。
- **分層評估多一份部署契約。** 邊緣要從中央拉 `tenant_metadata_info`；漏設時中央的 `KubernetesTenantScopeMissing` 會響，但在它 `for: 10m` 之前，那個叢集的 Kubernetes 告警是靜默的。threshold-exporter 停止回報超過 5 分鐘時集合也會清空，這段期間由 `ThresholdExporterAbsent` 告警。
- **查詢成本。** 以前 namespace 篩選寫在選擇器裡，Prometheus 選序列時就濾掉；現在先選出全部 namespace 的序列再相交，大叢集上規則評估讀的序列變多，抓取端的 `db-` 篩選仍在時差異有限。

## 考慮過的替代方案

### 共用實例的租戶在哪一層切開

- **用 recording rule 產生帶 `tenant` 的平行序列**：不必動 exporter 與抓取設定。但規則包讀的是原始序列上的 `tenant`，平行序列另有名字，告警仍落在 namespace 那個租戶；要接上，每個規則包都得改讀平行序列，而被切開的那部分序列數還會加倍。
- **在 exporter 內建映射**：單一元件處理，但 exporter 的職責是把 YAML 設定轉成指標，映射屬於資料正規化，放進去就越界；映射一改就要重啟 exporter，影響所有租戶的指標；HA 部署下兩個 exporter 還得維持一致的映射。
- **在 Alertmanager 映射**：只影響通知路徑，但太晚：Alertmanager 只處理已觸發的告警，無法在指標層級拆分；Grafana 這類工具直接查 Prometheus，看不到映射。
- **外部 proxy**：完全解耦，但多一個元件、多一段延遲、運維更複雜。
- **每個 schema 各跑一個 exporter**：不需要映射。但平台附的 exporter 設定讀的是整台實例的視圖，每個 exporter 送出同一份數字：告警重複、連線倍增。
- **在抓取時寫 `tenant`**（分區宣告不涵蓋的指標仍用這個做法）：規則包不必改，序列數也不加倍。但與基礎設施指標的取捨相同：要每一種安裝方式（平台附的 Prometheus、自建的、Prometheus Operator 的 ServiceMonitor）都照做才成立，改了要重新載入，regex 沒配中不會報錯，平台也驗不到實際生效的設定。代價見「後果與已知限制」的「共用實例」。
- **規則評估時依分區歸屬接上租戶**（採用，[ADR-040](./040-partition-owner-join.md)）：宣告寫在 conf.d，由 threshold-exporter 送出、熱重載，不必動 Prometheus 設定，與安裝方式無關，和基礎設施指標「在規則裡推導」的選擇一致。宣告用精確值，同一個分區宣告兩次可以在讀設定時擋下。代價是每條分區層級的規則多一段 join，由產生規則包的工具生成。

### 基礎設施指標的租戶在哪裡寫

- **抓取時把 `namespace` 寫成 `tenant`**：規則可以直接讀 `tenant`。但這要每一種安裝方式都照做才成立，平台只控制得了自己附的 Prometheus 設定。Prometheus Operator 的安裝裡，kubelet 的 ServiceMonitor 來自上游 chart（kube-prometheus-stack）；Helm 覆寫 list 時整份取代，客戶加一條 relabel 就得連同上游預設的那幾條 drop 一起抄，而那些預設會隨 chart 版本改變，平台的文件守不住。漏做的安裝上，讀這些指標的規則選不到序列、不會告警。kube-state-metrics 的指標本來就只以 `namespace` 讀，兩種做法並存也讓「這類指標帶不帶 `tenant`」沒有單一答案。
- **在規則裡從 `namespace` 推導**（採用）：與安裝方式無關，也與 kube-state-metrics 的讀法一致。代價是每條讀這類指標的規則都要推導一次，由規則包的 recording rule 與自助告警的編譯器負責，租戶自己寫的規則則由 lint 檢查寫法。

### 哪些 namespace 算租戶

- **以 namespace 名稱的正規表示式認定（例如 `db-.+`）**：寫法簡單，選擇器裡就能濾掉。但租戶的清單就有了兩份：conf.d 一份、正規表示式一份，兩份不一致時規則包判定的租戶與平台認得的租戶不同；而把租戶命名慣例寫進規則，違反規則不得寫死租戶的原則。
- **在中央相交**：邊緣不必拉租戶清單。但邊緣得把所有 namespace 的序列都送到中央，federation 的流量與中央的序列數隨叢集裡的 namespace 數成長，而不是隨租戶數。
- **讓每個邊緣設定自己的正規表示式**：不必聯邦。但每個叢集各一份租戶清單，與第一項同樣的問題，只是份數更多。
- **與 conf.d 宣告的租戶集合相交**（採用）：租戶清單只有一份，與其他規則包一致。代價是分層評估時邊緣要從中央聯邦一條序列，以及上面列的查詢成本。

### 多叢集的叢集身分

- **沿用 `cluster` 這個名字。** RabbitMQ、Elasticsearch 的 exporter 自己就輸出 `cluster`（該服務自己的叢集名），而 Prometheus 遇到同名 label 有兩種行為，兩種都會出錯。預設情況下保留抓取設定寫的值、把 exporter 的改名為 `exported_cluster`，讀 exporter 那個 `cluster` 的規則就讀到平台的叢集 ID。設了 `honor_labels: true` 時（中央從邊緣拉資料的 federation job 就是）保留 exporter 的值，叢集身分被換成服務自己的叢集名。所以用平台專屬的名字。
- **在每個抓取 job 用 relabel 寫入 `da_cluster`。** 好處是規則評估時序列上就有值。但要寫的地方有四處（租戶 exporter、容器指標、volume 指標、Pod 狀態指標），其中一處還得限定在單一 Service 上；只寫了一部分時，需要把兩種來源配對的容器告警會配不上而靜默。要在部署前擋下這種設定，檢查工具就得靜態推算 relabel 的結果，等於重做一遍 Prometheus 的行為，補不完。而規則真正需要叢集身分的地方只有兩個叢集的資料相遇之處，那裡的資料已經帶著 external label。
- **只在已經帶 `instance` 這類 label 的地方加 `da_cluster`，租戶層級的聚合維持跨叢集一份。** 要改的地方少得多。但規則分層部署時（[ADR-004](./004-federation-central-exporter-first.md)、[Federation 整合指南](../integration/federation-integration.md) §8 的邊緣評估），租戶層級的 recording rule 是在各邊緣叢集算的：兩個邊緣各送一條同名序列到中央，結果與「全部在中央評估」時不同。逐叢集是兩種部署方式下結果一致的最粗粒度。比值類的規則也無法把各邊緣的比值再合成整個租戶的比值。
- **不支援，並擋下跨叢集的租戶。** 要擋也得先有叢集身分；而 DR 對與多地部署正是 N:1 列出的典型場景。

## 相關

- [ADR-001](./001-severity-dedup-via-inhibit.md) — 嚴重度去重的 inhibit 規則，逐叢集配對
- [ADR-004](./004-federation-central-exporter-first.md) — Federation 架構
- [ADR-008](./008-operator-native-integration-path.md) — 規則包以 projected volume 分發
- [ADR-010](./010-multi-tenant-grouping.md) — `_expected_exporters`
- [ADR-024](024-version-aware-threshold-via-dimensional-label.md) — 自助告警與基礎設施指標
- [Federation 整合指南](../integration/federation-integration.md)
- [BYO Alertmanager 整合指南](../integration/byo-alertmanager-integration.md)
- [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097) — 多叢集同租戶的討論與實作紀錄
- [Prometheus Recording Rules](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/)
- [Prometheus `metric_relabel_configs`](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#metric_relabel_configs)
