---
title: "共用資料庫分區移轉規格"
tags: [architecture, rule-packs, exporter, multi-tenant, design]
audience: [platform-engineer, sre, contributors]
lang: zh
parent: architecture-and-design.md
---
# 共用資料庫分區移轉規格

> **Language / 語言：** **中文 (Current)** | [English](./shared-database-partitions.en.md)

> ← [返回主文件](../architecture-and-design.md)

資料庫擁有者把共用資料庫的 tablespace 交給其他租戶時用到的細節：`_partition_owners` 的欄位與錯誤條件、`db_name` 的取值、join 的運算式、四條告警何時響。**決定了什麼、為什麼這樣選**在 [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)，「資料庫擁有者」「分區」「分區租戶」的定義也在那裡。

§1 到 §4 的節號與 ADR-110〈決策〉的項次相同，〈範例〉與〈多叢集〉對應它的同名小節；〈資料庫名稱〉與〈DB2 沒有上限的 tablespace〉是用語與〈後果與已知限制〉裡同名事項的細節。其餘的後果、延後決定的事與考慮過的替代方案只在 ADR。

## 資料庫名稱

`db_name` 是平台附的 exporter 查詢設定（`rule-packs/exporters/oracle.yaml`、`db2.yaml`）在 tablespace 查詢的 SQL 裡讀出、送成 label 的值：

- **Oracle** 是 `v$database.name`，即資料庫的 `DB_NAME`（在 PDB，也就是 Oracle 的可插拔資料庫裡，是裝著它的容器資料庫的名稱），連到 PDB 時再接上 `/` 與 PDB 名稱，例如 `FREE/FREEPDB1`；不用 `SYS_CONTEXT('USERENV','DB_NAME')`，它在 PDB 裡回的是 PDB 自己的名字。
- **DB2** 是 `CURRENT SERVER`（實際的資料庫名，不是連線字串用的別名）。

同一個 RAC、pureScale 或 DPF（DB2 的分區資料庫）的每個 instance 或 member 回報同一個值，所以一筆宣告涵蓋全部，新增節點不必改宣告。DPF 已在 DB2 11.5.9 實測；RAC 與 pureScale 需要共享磁碟叢集，沒有實測。

要知道某個資料庫的 `db_name` 寫什麼，查擁有者目前送出的值：

```promql
count by(tenant, db_name) (oracledb_tablespace_used_percent or db2_tablespace_used_percent)
```

各種情形下的行為：

- **升級時先換 exporter 查詢設定，再改宣告。** exporter 換上帶 `db_name` 的查詢設定之前，它的序列沒有 `db_name`，任何宣告都配對不到，分區留在擁有者，`PartitionOwnerDatabaseUnseen` 在 30 分鐘後指出來。
- **Data Guard 主備切換後宣告仍有效。** 用的是 `DB_NAME`，不是每個站點各自不同的 `DB_UNIQUE_NAME`。主備兩邊 `DB_NAME` 相同是依 Oracle 的定義推論，CI 沒有 Data Guard 可以量。
- **non-CDB 與 CDB root 的 Oracle 只用 `DB_NAME`。** 依 Oracle 文件，非多租戶架構（non-CDB）的資料庫 `CON_ID` 回 0，連到容器資料庫的 root 時回 1，查詢在這兩種情況不接 PDB 名稱。CDB root 在 Oracle Free 23 實測成立；non-CDB 沒有實測。
- **PDB 搬到另一個容器資料庫後，宣告要跟著改。** `db_name` 的前半與 `dbid` 都取自容器資料庫，PDB 拔下後插到另一個容器資料庫（unplug／plug、relocate）時兩者都會變，舊宣告對不上，分區回到擁有者，`PartitionOwnerDatabaseUnseen` 在 30 分鐘後指出來。
- **DB2 用別名連線時，`db_name` 仍是實際的資料庫名稱。** 在 DB2 11.5.9 實測；宣告寫實際名稱，不寫別名。

## 1. 宣告的欄位與錯誤

`_partition_owners` 的值是一個列表，每筆四個欄位：

| 欄位 | 內容 |
|---|---|
| `db_name` | exporter 序列上的 `db_name`（見〈資料庫名稱〉） |
| `label` | 分區 label，目前只能是 `tablespace` |
| `value` | 分區的精確值，不接受正則 |
| `tenant` | 分區租戶 |

下列情形在租戶檔與根平台檔的 `tenants:` 都是 error，整個值不送出任何一筆：

- 不是列表、超過 500 筆；
- 某筆不是剛好這四個非空字串欄位；
- `label` 不是分區 label、`tenant` 不是合法租戶 ID；
- 同一個分區（資料庫、label、值）寫兩次；
- 交給擁有者自己、交給 conf.d 裡沒有宣告的租戶。

寫在 profile 裡不被讀取，da-guard 報 `not_read_in_profile`（error）。tenant-api 只寫租戶檔的 `tenants:` 區塊，帶 `profiles:` 的內容直接被拒，所以經 tenant-api 寫不進 profile。

這個鍵與其他保留鍵一樣登錄在 `reserved_keys.json`。`da-guard served-values` 在 `values._partition_owners` 列出 exporter 實際送出的條目。

## 2. 送出的序列

每筆宣告一條：

```text
da_partition_owner{tenant=<擁有者>, db_name, tablespace, partition_tenant} 1
```

## 3. join 的運算式

配對到的序列以 `group_left(partition_tenant)` 帶上分區租戶，再寫進 `tenant`；沒配對到的以 `or … unless` 原樣留給擁有者。沒有 `db_name` 的序列（exporter 還在用加入 `db_name` 之前的查詢設定）配對不到任何宣告，同樣留給擁有者。左側每個鍵可以有多條序列（每台 instance 一條），`group_left` 全部帶走。

**右側先收成每個鍵一列，再 join：**

```promql
topk by(tenant, db_name, tablespace) (1, max by(tenant, db_name, tablespace, partition_tenant) (da_partition_owner{tablespace!=""}))
```

`max by` 去掉 exporter 副本自己的 label（Prometheus 抓 threshold-exporter 時寫上的副本位址 `instance`、`pod` 等；兩個副本送同一筆宣告是兩條序列）；`topk` 讓同一個分區即使同時被交給兩個租戶也只剩一列。沒有這一步，「一對多」會變成「多對多」，Prometheus 拒絕評估這條規則，所有租戶的 tablespace 告警一起停掉。threshold-exporter 的 Helm chart 預設跑兩個副本，熱重載的那一下兩邊可能讀到不同版本，所以這一步不是理論情形。

**左側改寫 `tenant` 之前，先留下原本的擁有者。** 左側也有一種會讓整條規則失敗的情形：兩個擁有者抓同一個資料庫（序列只差在 `tenant`），又都把同一個分區交給同一個租戶，`tenant` 被改寫後兩條序列的 label 完全相同，Prometheus 回報 `vector cannot contain metrics with the same labelset`。所以改寫 `tenant` 之前，先把原本的擁有者留在 `partition_owner`，外層的 `max by` 再把它去掉。

**衝突從哪裡來。** `topk` 選中哪一列不保證。同一個值寫兩次在讀設定時就被擋，所以衝突只會來自 exporter 副本讀到不同版本，或各叢集的設定內容不同。

**成本。** 右側的序列數等於宣告的筆數（每個擁有者最多 500 筆）乘上 exporter 副本數，評估成本隨宣告數成長，不隨原始序列數加倍。

### 運算式由程式產生

規則包是手寫的 YAML。join 的運算式不手寫：`scripts/tools/_lib_partition_owner.py` 依一張表（哪個規則包、哪條 recording rule、哪個原始指標、哪個分區 label）產生 recording rule 與四條告警的 `expr`，`--write` 就地改寫規則包裡的那幾段。

`tests/rulepacks/test_partition_owner.py` 檢查規則包裡的運算式與它產生的一字不差，並檢查表裡的分區 label 與 exporter 接受的、schema 列出的相同，每個原始指標在 exporter 查詢設定裡都宣告了 `db_name`（Oracle 另有 `dbid`）。CI 以只有查詢設定表頭所列授權的監控帳號，對真的 Oracle 與 Db2 跑這些查詢，並檢查每條 tablespace 序列的 `db_name`（與 `dbid`）非空、同一個 exporter 只有一個值。

## 4. 四條告警

四條都發給擁有者，在擁有者維護中時靜音。

| 告警 | 條件 | 持續 |
|---|---|---|
| `PartitionOwnerConflict` | 同一個分區同時交給兩個以上的租戶 | 10 分鐘（避開重載瞬間） |
| `PartitionOwnerDatabaseUnseen` | 擁有者任何一條 tablespace 序列都不帶宣告的 `db_name` | 30 分鐘 |
| `PartitionOwnerUnmatched` | 宣告的資料庫送著擁有者的 tablespace 序列，就是沒有宣告的這一個 | 30 分鐘 |
| `PartitionOwnerDatabaseAmbiguous`（只有 Oracle） | 擁有者的序列以同一個宣告的 `db_name` 帶著兩個以上的 DBID（Oracle 建庫時算出的資料庫識別碼，exporter 以 `dbid` label 送出） | 15 分鐘 |

- `PartitionOwnerDatabaseUnseen`：名稱打錯、資料庫改名、exporter 還在用沒有 `db_name` 的舊查詢設定，都是這一條。它最多回看一小時，所以與 Prometheus 保留資料多久無關。
- `PartitionOwnerUnmatched`：分區刪了或名稱寫錯。DB2 的 SMS 與暫存 tablespace 不送 `db2_tablespace_used_percent`，宣告它們永遠對不上，這條告警的說明寫明這一點。

exporter 停掉時，能分辨「exporter 不在」與「分區不存在」的只有擁有者：前者是 `TenantExporterAbsent`，後者是 `PartitionOwnerUnmatched`；宣告的資料庫一條序列都沒有時是 `PartitionOwnerDatabaseUnseen`。

### 停機時哪些宣告不響

有兩種情況 `PartitionOwnerDatabaseUnseen` 交給別的告警，只對「一小時內由那台 exporter 送出過」的資料庫的宣告不響，擁有者其餘宣告照響（同一個擁有者別的資料庫上打錯的宣告也是）：

- 那台 exporter 的資料庫沒在回應，由 `OracleDatabaseDown`／`DB2DatabaseDown` 回報。「在回應」看的是存活查詢（liveness，exporter 每輪都跑的固定查詢）最近 90 秒有沒有成功過；查詢名稱取自平台的 exporter 存在登錄（`threshold-registry.yaml` 的 `presence:`），與 `TenantExporterAbsent` 看的是同一組。
- 那台 exporter 本身停了：抓取目標抓不到（`up` 為 0）、一小時內在那個位址看過某一種（Oracle 或 DB2）的存活序列、擁有者在 `_expected_exporters` 宣告了同一種。`TenantExporterAbsent`（擁有者還有別的 exporter 在時是 `TenantExporterReplicaDown`）已經指名它。

這與「資料庫停機時不判斷分區在不在」屬於同一類取捨。下列情形照樣會響：

- 抓取目標整個被移除（連 `up` 都沒有）；
- exporter 停了而擁有者沒宣告 `_expected_exporters`；
- 停超過一小時（最後一筆樣本後 1 小時 30 分）；
- 從未送過分區指標的資料庫（例如還沒有 tablespace 序列就停了）：沒有東西可以對應；
- exporter 送 tablespace 指標，但不送上面說的存活查詢序列（平台附的 query-exporter 查詢設定會送）：看不出資料庫停機。

「哪台 exporter 送過哪個資料庫」讀一條記錄規則 `tenant_instance:partition_db_name:present`：每台 exporter 目前送出的分區指標帶著哪些 `db_name`，每台只有幾列，回看一小時不必掃每個 tablespace 的原始序列。互斥寫在告警的 expr 裡，不靠 Alertmanager 的抑制規則。

### 同名資料庫的偵測

兩個資料庫同名，一筆宣告會把兩邊的分區一起移走；預設名稱（例如 `FREE`、`ORCL`）讓這不算罕見。`PartitionOwnerDatabaseAmbiguous` 靠 DBID 區分，有三個缺口：

- 從另一個資料庫 clone 出來的庫 DBID 相同，看不出來；
- 兩個資料庫要同時在線才看得到兩個值；
- DB2 沒有 DBID，不偵測，預設安裝下（例如 `SAMPLE`）兩個資料庫同名時一筆宣告會移走兩邊。

## DB2 沒有上限的 tablespace

平台附的 DB2 exporter 設定（`rule-packs/exporters/db2.yaml`）照 Oracle `DBA_TABLESPACE_USAGE_METRICS` 的算法：`db2_tablespace_used_percent` = 已用 ÷ min（tablespace 自己的上限，目前大小 + 它的 container 所在檔案系統的剩餘空間），label `bound` 標出封頂的是哪一個（`maxsize`／`fs`）。所以會自動擴充又沒有上限（MAXSIZE NONE，預設資料庫的 automatic-storage tablespace）的 tablespace 也有序列，可以交出去。

代價是：同一個檔案系統承載多個租戶的 tablespace、或還有其他資料時，任何一方把它填滿，每個 `bound="fs"` 的分區使用率都會一起上升，分區租戶會因為不是自己的資料收到 `DB2TablespaceAlmostFull`。

要讓分區只對自己的用量負責，就替它設定 MAXSIZE：檔案系統還容得下這個 MAXSIZE 時序列是 `bound="maxsize"`，容不下時又回到 `bound="fs"`。

## 範例

情境與宣告見 [ADR-110 的範例](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md#範例)。threshold-exporter 兩個副本各送一份宣告。輸入序列（`tests/rulepacks/rule-pack-partition-owner_test.yaml` 的第一組）：

```yaml {.quote src="tests/rulepacks/rule-pack-partition-owner_test.yaml"}
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '85x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '82x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '40x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '45x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="SYSTEM", type="PERMANENT", db_name="ORCL", dbid="1", job="tenant-exporters"}'
        values: '90x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="old:9161", tablespace="APP_A", type="PERMANENT", job="tenant-exporters"}'
        values: '97x40'
      - series: 'da_partition_owner{tenant="t-owner", db_name="ORCL", tablespace="APP_A", partition_tenant="t-part-a", instance="te-0:8080", pod="te-0"}'
        values: '1x40'
# ...
```

`tenant:oracle_tablespace_used_percent:max` 的結果是 `t-part-a` 85、`t-part-b` 45、`t-owner` 97。同一組測試裡 `t-part-a` 的閾值是 80，`OracleTablespaceAlmostFull` 對它觸發；擁有者的閾值是 95，對 97 觸發。

## 多叢集

[ADR-401](../adr/401-multi-cluster-deployment.md) 規定以租戶 exporter 序列為輸入的聚合與配對要以（tenant、da_cluster）為單位；threshold-exporter 送出的序列則是租戶一份，從別的叢集 federate 上來時可能帶 `da_cluster`，規則一律先 `by(tenant)` 收掉。`da_partition_owner` 屬於後者，所以右側的 `max by` 不帶 `da_cluster`。原始序列在 `group_left` 的左側，自己的 `da_cluster` 原樣保留。`check_cluster_identity.py` 對這三個規則包判定通過。

**各叢集的宣告要一致；同一個名稱在兩個叢集指的是同一個資料庫。** 宣告是租戶一份，各叢集送上來的內容不同時就是 §3 的衝突。擁有者在兩個叢集各有一個同名資料庫時，一筆宣告兩邊都會移轉；Oracle 的兩個 DBID 會讓 `PartitionOwnerDatabaseAmbiguous` 響。

## 實作位置

- 資料庫名稱：`rule-packs/exporters/oracle.yaml`、`db2.yaml` 的 tablespace 查詢；CI 檢查：`scripts/tools/lint/check_exporter_queries.py`（`identity_findings`）。
- 讀取與判定：`components/threshold-exporter/app/pkg/config/partition_owners.go`；登錄：`pkg/config/reserved_keys.json`。
- 送出：`components/threshold-exporter/app/internal/scrape/collector.go`（`collectPartitionOwners`）。
- tenant-api 寫入檢查：`components/tenant-api/internal/gitops/validate.go`（`keyChecks` 讀整棵樹的租戶清單）。
- 規則運算式產生器：`scripts/tools/_lib_partition_owner.py`；規則：`rule-packs/rule-pack-oracle.yaml`、`rule-pack-db2.yaml`、`rule-pack-liveness.yaml`（`partition-owner` 群組）。
- 行為測試：`tests/rulepacks/rule-pack-partition-owner_test.yaml`（promtool）、`tests/rulepacks/test_partition_owner.py`。
