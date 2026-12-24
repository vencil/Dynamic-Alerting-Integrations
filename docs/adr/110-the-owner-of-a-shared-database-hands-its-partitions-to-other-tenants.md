---
title: "ADR-110: 共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶"
tags: [adr, architecture, rule-packs, exporter, multi-tenant]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-110
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-03
updated_at: 2026-12-23
---

# ADR-110: 共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶

> **Language / 語言：** **中文 (Current)** | [English](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)

## 狀態

**Accepted**（2026-12-03）

## 決策

**一個資料庫服務多個租戶時，由資料庫擁有者在自己的設定檔宣告「哪個資料庫的哪個分區交給哪個租戶」。資料庫以它自己回報的名稱識別，exporter 的查詢在 SQL 裡讀出、帶在每條 tablespace 序列上。threshold-exporter 把每筆宣告送成一條 `da_partition_owner` 序列，分區層級的 recording rule 在評估時以 join 把序列移給宣告的租戶；沒有宣告的分區留給擁有者。**

這裡的用語：

- **資料庫擁有者**：抓這個資料庫的 exporter 序列原本就歸屬的租戶，也就是抓取設定依 namespace 寫進 `tenant` 的那一個（[ADR-402](./402-tenant-mapping-topologies.md) 的 1:1／N:1）。
- **分區**：帶在指標 label 上、能分給不同租戶的資料範圍。目前只有 `tablespace`，涵蓋 Oracle 與 DB2 的 tablespace 使用率。
- **分區租戶**：資料放在某個分區裡、要收到這個分區告警的租戶。
- **資料庫名稱（`db_name`）**：平台附的 exporter 查詢設定（`rule-packs/exporters/oracle.yaml`、`db2.yaml`）在 tablespace 查詢的 SQL 裡讀出、送成 label 的值。Oracle 是 `v$database.name`，即資料庫的 `DB_NAME`（在 PDB，也就是 Oracle 的可插拔資料庫裡，是裝著它的容器資料庫的名稱），連到 PDB 時再接上 `/` 與 PDB 名稱，例如 `FREE/FREEPDB1`；不用 `SYS_CONTEXT('USERENV','DB_NAME')`，它在 PDB 裡回的是 PDB 自己的名字；DB2 是 `CURRENT SERVER`（實際的資料庫名，不是連線字串用的別名）。同一個 RAC 或 pureScale 資料庫的每台 instance 回報同一個值。

分區屬於資料庫，不屬於 instance：多節點的資料庫，每台 instance 各送一份同樣的 tablespace 序列。以資料庫名稱宣告，一筆就涵蓋所有 instance，新增節點不必改宣告；名稱由資料庫自己回報，不靠 operator 手寫一份節點清單去同步。

具體分成四件事。

1. **宣告寫在擁有者的檔案，用保留鍵 `_partition_owners`。** 值是一個列表，每筆四個欄位：`db_name`（exporter 序列上的 `db_name`）、`label`（分區 label，目前只能是 `tablespace`）、`value`（分區的精確值，不接受正則）、`tenant`（分區租戶）。分區租戶不在自己的檔案裡認領。這個鍵與其他保留鍵一樣登錄在 `reserved_keys.json`，值由 exporter 的讀取函式判定；da-guard、tenant-api 與 exporter 共用同一個判定套件（[ADR-203](./203-conf-d-is-parsed-once.md) 的單一解析器、[ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.md) 的「由讀者判定」）。這個鍵只能寫在租戶檔，或根平台檔 `tenants:` 下該租戶的那一段；寫在 profile 裡不被讀取，da-guard 報 error（`not_read_in_profile`）。profile 會套到每一個綁定它的租戶，等於每個租戶都把同樣的分區交出去，各自對自己未必抓取的資料庫送出宣告。tenant-api 只寫租戶檔的 `tenants:` 區塊，帶 `profiles:` 的內容直接被拒，所以經 tenant-api 寫不進 profile。下列情形在租戶檔與根平台檔的 `tenants:` 都是 error，整個值不送出任何一筆：不是列表、超過 500 筆、某筆不是剛好這四個非空字串欄位、`label` 不是分區 label、`tenant` 不是合法租戶 ID、同一個分區（資料庫、label、值）寫兩次、交給擁有者自己、交給 conf.d 裡沒有宣告的租戶。`da-guard served-values` 在 `values._partition_owners` 列出 exporter 實際送出的條目。
2. **exporter 依宣告送出 info metric。** 每筆一條 `da_partition_owner{tenant=<擁有者>, db_name, tablespace, partition_tenant} 1`（info metric：只帶 label、值恆為 1、用來被 join 的序列）。設定熱重載後下一次抓取即生效，不必改 Prometheus 設定。
3. **分區層級的 recording rule 以擁有者在內的鍵 join。** 鍵是 `(tenant, db_name, tablespace)`，其中原始序列的 `tenant` 是擁有者：一筆宣告只能移動原本就歸擁有者的序列，寫在 A 檔案裡的宣告動不到 B 的序列。配對到的序列以 `group_left(partition_tenant)` 帶上分區租戶，再寫進 `tenant`；沒配對到的以 `or … unless` 原樣留給擁有者。沒有 `db_name` 的序列（exporter 還在用加入 `db_name` 之前的查詢設定）配對不到任何宣告，同樣留給擁有者。左側每個鍵可以有多條序列（每台 instance 一條），`group_left` 全部帶走。右側先收成每個鍵一列，再 join：
   `topk by(tenant, db_name, tablespace) (1, max by(tenant, db_name, tablespace, partition_tenant) (da_partition_owner{tablespace!=""}))`。
   `max by` 去掉 exporter 副本自己的 label（Prometheus 抓 threshold-exporter 時寫上的副本位址 `instance`、`pod` 等；兩個副本送同一筆宣告是兩條序列）；`topk` 讓同一個分區即使同時被交給兩個租戶也只剩一列。沒有這一步，「一對多」會變成「多對多」，Prometheus 拒絕評估這條規則，所有租戶的 tablespace 告警一起停掉。threshold-exporter 的 Helm chart 預設跑兩個副本，熱重載的那一下兩邊可能讀到不同版本，所以這一步不是理論情形。
   左側也有一種會讓整條規則失敗的情形：兩個擁有者抓同一個資料庫（序列只差在 `tenant`），又都把同一個分區交給同一個租戶，`tenant` 被改寫後兩條序列的 label 完全相同，Prometheus 回報 `vector cannot contain metrics with the same labelset`。所以改寫 `tenant` 之前，先把原本的擁有者留在 `partition_owner`，外層的 `max by` 再把它去掉。這兩步保證的是：宣告重複、副本不一致、兩個擁有者交出同一個分區時，規則照樣評估；不保證衝突時哪個租戶拿到分區（見「後果與已知限制」）。
4. **四條告警看宣告本身，都發給擁有者。** 資料庫名稱讀設定時無從檢查，序列出現後才知道對不對，所以後三條拿宣告和實際抓到的序列比：
   - `PartitionOwnerConflict`：同一個分區同時交給兩個以上的租戶，持續 10 分鐘（避開重載瞬間）。
   - `PartitionOwnerDatabaseUnseen`：擁有者任何一條 tablespace 序列都不帶宣告的 `db_name`，持續 30 分鐘。名稱打錯、資料庫改名、exporter 還在用沒有 `db_name` 的舊查詢設定，都是這一條。它最多回看一小時，所以與 Prometheus 保留資料多久無關。有兩種情況交給別的告警，只對「一小時內由那台 exporter 送出過」的資料庫的宣告不響，擁有者其餘宣告照響：
     - 那台 exporter 的資料庫沒在回應，由 `OracleDatabaseDown`／`DB2DatabaseDown` 回報。「在回應」看的是存活查詢（liveness，exporter 每輪都跑的固定查詢）最近 90 秒有沒有成功過；查詢名稱取自平台的 exporter 存在登錄（`threshold-registry.yaml` 的 `presence:`），與 `TenantExporterAbsent` 看的是同一組。
     - 那台 exporter 本身停了：抓取目標抓不到（`up` 為 0）、一小時內在那個位址看過某一種（Oracle 或 DB2）的存活序列、擁有者在 `_expected_exporters` 宣告了同一種。`TenantExporterAbsent`（擁有者還有別的 exporter 在時是 `TenantExporterReplicaDown`）已經指名它。

     「哪台 exporter 送過哪個資料庫」讀一條記錄規則 `tenant_instance:partition_db_name:present`：每台 exporter 目前送出的分區指標帶著哪些 `db_name`，每台只有幾列，回看一小時不必掃每個 tablespace 的原始序列。互斥寫在告警的 expr 裡，不靠 Alertmanager 的抑制規則。
   - `PartitionOwnerUnmatched`：宣告的資料庫送著擁有者的 tablespace 序列，就是沒有宣告的這一個，持續 30 分鐘：分區刪了或名稱寫錯。
   - `PartitionOwnerDatabaseAmbiguous`（只有 Oracle）：擁有者的序列以同一個宣告的 `db_name` 帶著兩個以上的 DBID（Oracle 建庫時算出的資料庫識別碼，exporter 以 `dbid` label 送出），持續 15 分鐘。兩個資料庫同名，一筆宣告會把兩邊的分區一起移走；預設名稱（例如 `FREE`、`ORCL`）讓這不算罕見。

   四條都在擁有者維護中時靜音。

規則包是手寫的 YAML。join 的運算式不手寫：`scripts/tools/_lib_partition_owner.py` 依一張表（哪個規則包、哪條 recording rule、哪個原始指標、哪個分區 label）產生 recording rule 與四條告警的 `expr`，`--write` 就地改寫規則包裡的那幾段；`tests/rulepacks/test_partition_owner.py` 檢查規則包裡的運算式與它產生的一字不差，並檢查表裡的分區 label 與 exporter 接受的、schema 列出的相同，每個原始指標在 exporter 查詢設定裡都宣告了 `db_name`（Oracle 另有 `dbid`）。CI 以只有查詢設定表頭所列授權的監控帳號，對真的 Oracle 與 Db2 跑這些查詢，並檢查每條 tablespace 序列的 `db_name`（與 `dbid`）非空、同一個 exporter 只有一個值。

### 範例

擁有者 `t-owner` 的 Oracle RAC 資料庫 `ORCL` 有兩台 instance，`APP_A` 交給 `t-part-a`、`APP_B` 交給 `t-part-b`，`SYSTEM` 沒宣告；另有一台 exporter 還在用沒有 `db_name` 的舊查詢設定。threshold-exporter 兩個副本各送一份宣告。輸入序列（`tests/rulepacks/rule-pack-partition-owner_test.yaml` 的第一組）：

```yaml {.quote src="tests/rulepacks/rule-pack-partition-owner_test.yaml"}
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '85x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_A", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '82x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '40x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-2:9161", tablespace="APP_B", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '45x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora-1:9161", tablespace="SYSTEM", type="PERMANENT", db_name="ORCL", dbid="1"}'
        values: '90x40'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="old:9161", tablespace="APP_A", type="PERMANENT"}'
        values: '97x40'
      - series: 'da_partition_owner{tenant="t-owner", db_name="ORCL", tablespace="APP_A", partition_tenant="t-part-a", instance="te-0:8080", pod="te-0"}'
        values: '1x40'
# ...
```

`tenant:oracle_tablespace_used_percent:max` 的結果：`t-part-a` 是 85（兩台 instance 的 `APP_A` 都移過去，取最大），`t-part-b` 是 45，`t-owner` 是 97（沒有 `db_name` 的那條留給擁有者；`SYSTEM` 的 90 也是它的）。之後的告警照舊以 `on(tenant)` 配閾值，所以 `APP_A` 用的是 `t-part-a` 的閾值：同一組測試裡 `t-part-a` 的閾值是 80，`OracleTablespaceAlmostFull` 對它觸發；擁有者的閾值是 95，對 97 觸發。

產生這個結果的宣告寫在擁有者的檔案裡，例如：

```yaml {.illustrative reason="分區租戶必須是 conf.d 裡已宣告的租戶，單獨一個檔案的範例讀不出完整的樹；同樣的寫法由 threshold-exporter 的 TestPartitionOwnersOnMetrics 載入整棵樹驗證"}
# conf.d/t-owner.yaml
tenants:
  t-owner:
    _partition_owners:
      - db_name: ORCL
        label: tablespace
        value: APP_A
        tenant: t-part-a
      - db_name: ORCL
        label: tablespace
        value: APP_B
        tenant: t-part-b
```

要知道某個資料庫的 `db_name` 寫什麼，查擁有者目前送出的值：

```promql
count by(tenant, db_name) (oracledb_tablespace_used_percent or db2_tablespace_used_percent)
```

### 多叢集：`da_cluster` 不在 join 的鍵裡

[ADR-401](./401-multi-cluster-deployment.md) 規定以租戶 exporter 序列為輸入的聚合與配對要以（tenant、da_cluster）為單位，但也規定 threshold-exporter 送出的序列是「租戶一份、不分叢集」（第 3 點）：從別的叢集 federate 上來時可能帶 `da_cluster`，規則一律先 `by(tenant)` 收掉。`da_partition_owner` 屬於後者，所以右側的 `max by` 不帶 `da_cluster`，一筆宣告對擁有者在每個叢集的序列都有效。原始序列在 `group_left` 的左側，自己的 `da_cluster` 原樣保留，recording rule 的結果仍是逐（tenant、da_cluster）。`check_cluster_identity.py` 對這三個規則包判定通過。

## 後果與已知限制

- **只有分區層級的指標會移轉。** 實例層級的指標（連線數、PGA、等待事件）與存活判定沒有分區 label，留在擁有者。
- **分區租戶看不到「exporter 不在」。** exporter 的存活序列與 `_expected_exporters` 只屬於擁有者，`TenantExporterAbsent` 只發給擁有者。分區租戶不要在 `_expected_exporters` 宣告這個 exporter：它找不到自己的存活序列，會一直告警。exporter 停掉時，分區租戶的 tablespace 告警只是不再觸發，不會有任何訊號告訴它；能分辨「exporter 不在」與「分區不存在」的只有擁有者（前者是 `TenantExporterAbsent`，後者是 `PartitionOwnerUnmatched`；宣告的資料庫一條序列都沒有時是 `PartitionOwnerDatabaseUnseen`）。
- **移轉後的序列套用分區租戶的設定。** 閾值、維護模式、靜音、路由都以移轉後的 `tenant` 為準，也就是分區租戶的。擁有者進維護不會讓分區租戶的 tablespace 告警靜音。
- **擁有者單方面決定。** 分區租戶不必同意就會開始收到這個分區的告警；平台只檢查目標租戶存在、不是擁有者自己。
- **升級時先換 exporter 查詢設定，再改宣告。** exporter 換上帶 `db_name` 的查詢設定之前，它的序列沒有 `db_name`，任何宣告都配對不到，分區留在擁有者，`PartitionOwnerDatabaseUnseen` 在 30 分鐘後指出來。
- **資料庫或 exporter 停機時，`PartitionOwnerDatabaseUnseen` 只讓那台 exporter 一小時內送過的資料庫的宣告不響。** 這與「資料庫停機時不判斷分區在不在」屬於同一類取捨；停機本身由 `OracleDatabaseDown`／`DB2DatabaseDown` 或 exporter 的告警回報（見決策 4）。同一個擁有者別的資料庫上打錯的宣告照響。抓取目標整個被移除（連 `up` 都沒有）、exporter 停了而擁有者沒宣告 `_expected_exporters`、或停超過一小時（最後一筆樣本後 1 小時 30 分）時照樣會響；從未送過分區指標的資料庫（例如還沒有 tablespace 序列就停了）也沒有東西可以對應，它的宣告照響。
- **同名資料庫的偵測有缺口。** `PartitionOwnerDatabaseAmbiguous` 靠 DBID 區分：從另一個資料庫 clone 出來的庫 DBID 相同，看不出來；兩個資料庫要同時在線才看得到兩個值；DB2 沒有 DBID，不偵測，預設安裝下（例如 `SAMPLE`）兩個資料庫同名時一筆宣告會移走兩邊。避免的方法是讓同一個擁有者底下的資料庫名稱不重複。
- **Data Guard 主備切換後宣告仍有效。** 用的是 `DB_NAME`，不是每個站點各自不同的 `DB_UNIQUE_NAME`。主備兩邊 `DB_NAME` 相同是依 Oracle 的定義推論，CI 沒有 Data Guard 可以量。
- **non-CDB 與 CDB root 的 Oracle 只用 `DB_NAME`。** 依 Oracle 文件，非多租戶架構（non-CDB）的資料庫 `CON_ID` 回 0，連到容器資料庫的 root 時回 1，查詢在這兩種情況不接 PDB 名稱。CI 的 Oracle 連的是 PDB，這兩個分支都沒有實測。
- **PDB 搬到另一個容器資料庫後，宣告要跟著改。** `db_name` 的前半與 `dbid` 都取自容器資料庫，PDB 拔下後插到另一個容器資料庫（unplug／plug、relocate）時兩者都會變，舊宣告對不上，分區回到擁有者，`PartitionOwnerDatabaseUnseen` 在 30 分鐘後指出來。
- **DB2 的 `CURRENT SERVER` 回實際的資料庫名稱，是依 IBM 文件。** CI 的連線字串直接用資料庫名稱，別名與名稱相同，量不出差別。
- **DB2 沒有上限的 tablespace 以檔案系統封頂，共用檔案系統時分區租戶也看得到別人的用量。** 平台附的 DB2 exporter 設定（`rule-packs/exporters/db2.yaml`）照 Oracle `DBA_TABLESPACE_USAGE_METRICS` 的算法：`db2_tablespace_used_percent` = 已用 ÷ min（tablespace 自己的上限，目前大小 + 它的 container 所在檔案系統的剩餘空間），label `bound` 標出封頂的是哪一個（`maxsize`／`fs`）。所以會自動擴充又沒有上限（MAXSIZE NONE，預設資料庫的 automatic-storage tablespace）的 tablespace 也有序列，可以交出去。代價是：同一個檔案系統承載多個租戶的 tablespace、或還有其他資料時，任何一方把它填滿，每個 `bound="fs"` 的分區使用率都會一起上升，分區租戶會因為不是自己的資料收到 `DB2TablespaceAlmostFull`。要讓分區只對自己的用量負責，就替它設定 MAXSIZE：檔案系統還容得下這個 MAXSIZE 時序列是 `bound="maxsize"`，容不下時又回到 `bound="fs"`。SMS 與暫存 tablespace 不送這個序列，宣告它們永遠對不上，`PartitionOwnerUnmatched` 的說明寫明這一點。
- **衝突時哪個租戶拿到分區沒有定義。** 規則照樣評估，`topk` 選中哪一列不保證；`PartitionOwnerConflict` 會點名這個分區。同一個值寫兩次在讀設定時就被擋，所以衝突只會來自 exporter 副本讀到不同版本，或各叢集的設定內容不同。
- **各叢集的宣告要一致；同一個名稱在兩個叢集指的是同一個資料庫。** 宣告是租戶一份，各叢集送上來的內容不同時就是上一項的衝突。擁有者在兩個叢集各有一個同名資料庫時，一筆宣告兩邊都會移轉；Oracle 的兩個 DBID 會讓 `PartitionOwnerDatabaseAmbiguous` 響。
- **宣告要在 recording rule 評估的地方看得到。** 規則分層部署、在邊緣叢集評估 recording rule 時，那台 Prometheus 必須也抓得到（或 federate 到）`da_partition_owner`，條件與閾值序列相同。
- **不與改寫 `tenant` 的 `metric_relabel_configs` 並用。** 已經在抓取時把 `tenant` 改成分區租戶的序列不再屬於擁有者，宣告對不上，`PartitionOwnerUnmatched` 會響。改用宣告時，先拿掉那段 relabel。
- **規則不限定 `da_partition_owner` 的來源。** 與 `user_threshold`、`user_state_filter` 這些 threshold-exporter 序列一樣，規則只以名稱選它，不限定抓取 job：平台無法控制每一種安裝方式下 threshold-exporter 用什麼 job 被抓。租戶自己的 exporter 送出的同名序列由抓取端擋下：抓取契約要求每個抓租戶 exporter 的 job 丟掉平台專用的序列名稱（[BYO Prometheus 整合](../integration/byo-prometheus-integration.md)步驟 1，`da-tools byo-check` 會檢查）。沒加這段設定的 Prometheus，租戶可以把自己名下的序列移給任意的 label 值，繞過「目標租戶必須已宣告」的檢查。
- **每條分區層級的規則多一段 join。** 右側的序列數等於宣告的筆數（每個擁有者最多 500 筆）乘上 exporter 副本數，評估成本隨宣告數成長，不隨原始序列數加倍。

## 延後決定的事

- **按 schema 分連線數。** 需要 exporter 新增按 username 分組的查詢，並在表裡加一列（新的分區 label 也要加進 exporter 接受的清單與 schema）。觸發條件：有客戶要求按 schema 看連線數。
- **改用 Prometheus 的 `info()` 函式。** `info()` 就是為了省掉這類 join 而設計的。2026-12-03 查 [Prometheus 函式文件](https://prometheus.io/docs/prometheus/latest/querying/functions/)與 [2025-12-16 的介紹文章](https://prometheus.io/blog/2025/12/16/introducing-info-function/)：它仍是實驗功能，要開 `--enable-feature=promql-experimental-functions`，行為可能改變甚至移除；配對用的識別 label 固定是 `instance` 與 `job`，不能指定其他 label。本決策的配對鍵是 `(tenant, db_name, tablespace)`，所以目前用不上。觸發條件：`info()` 不再是實驗功能，而且能指定自訂的識別 label。

## 考慮過的替代方案

- **分區租戶在自己的檔案認領分區。** 租戶可以經 tenant-api 改自己的檔案；認領寫在那裡，任何租戶都能把別人的 tablespace 拿走。改成擁有者宣告，又把擁有者放進 join 的鍵，宣告只能處理自己的序列。
- **允許寫在 profile。** 幾個租戶共用同一份宣告看似省事，但 profile 套到每個綁定它的租戶：每個租戶都會對同一個資料庫送出宣告，沒抓這個資料庫的租戶得到一條永遠不會解除的 `PartitionOwnerDatabaseUnseen`，而其中被交付的那個租戶自己的宣告變成「交給自己」。宣告是擁有者對自己抓的那個資料庫說的話，所以只讀擁有者自己的層。
- **以 instance（抓取位址）宣告。** 多節點資料庫的每台 instance 都要各寫一筆，新增節點時要記得補，漏了就是靜默地留在擁有者；抓取位址在平台附的設定裡是 pod IP，pod 重建就失效。分區屬於資料庫，宣告也就以資料庫為單位。
- **以 operator 手寫的叢集標記歸組 instance。** 例如替每台 instance 加一個 `rac_cluster` label（Datadog 的 Oracle RAC 設定就是這樣做）。標記是手寫的，與實際的叢集成員一樣會漂；改由資料庫自己回報名稱，沒有東西要同步。
- **以 `DB_UNIQUE_NAME` 識別。** Data Guard 每個站點的值不同，主備切換後宣告對不上，分區靜默回到擁有者。
- **label 取名 `database`。** 平台附的 query-exporter 把 `database` 留給它自己（標出哪一個資料庫連線設定），查詢設定裡的同名 label 會讓設定載入失敗。
- **join 的鍵不含 `tenant`。** 任何租戶的宣告都能移動別人資料庫上的序列，而且兩個擁有者宣告同一個名稱時會互相干擾。
- **分區值用正則。** 兩筆正則是否重疊，讀設定時判斷不了，重疊就是多對多，規則停止評估。精確值的重複在讀設定時就能擋下。
- **右側不收斂，直接 `group_left`。** 宣告重複或兩個副本短暫不一致時，規則評估失敗，所有租戶的 tablespace 告警一起停掉。收斂的代價是衝突時結果不確定，由 `PartitionOwnerConflict` 補上訊號。
- **用 recording rule 產生帶 `tenant` 的平行序列。** 規則包讀的是原始序列上的 `tenant`，平行序列不會改變告警落在哪個租戶（[ADR-402](./402-tenant-mapping-topologies.md)「考慮過的替代方案」）。
- **在抓取時寫 `tenant`。** 要每一種安裝方式（平台附的 Prometheus、自建的、Prometheus Operator）都照做才成立，平台也驗不到實際生效的設定；分區宣告不涵蓋的指標仍用這個做法（ADR-402「共用實例」）。
- **每個 schema 各跑一個 exporter。** 平台附的 exporter 設定讀整台實例的視圖，每個 exporter 都送同一份數字：告警重複、連線倍增。
- **以「最近 N 天內出現過」判斷宣告的資料庫存在。** 平台附的 Prometheus 保留 7 天、資料放在 `emptyDir`，重建就清空，判斷結果會隨重啟改變；所以只看當下序列，停機的資料庫、以及擁有者在 `_expected_exporters` 宣告過的停機 exporter，再以一小時內的紀錄排除（決策 4）。

## 實作位置

- 資料庫名稱：`rule-packs/exporters/oracle.yaml`、`db2.yaml` 的 tablespace 查詢；CI 檢查：`scripts/tools/lint/check_exporter_queries.py`（`identity_findings`）。
- 讀取與判定：`components/threshold-exporter/app/pkg/config/partition_owners.go`；登錄：`pkg/config/reserved_keys.json`。
- 送出：`components/threshold-exporter/app/internal/scrape/collector.go`（`collectPartitionOwners`）。
- tenant-api 寫入檢查：`components/tenant-api/internal/gitops/validate.go`（`keyChecks` 讀整棵樹的租戶清單）。
- 規則運算式產生器：`scripts/tools/_lib_partition_owner.py`；規則：`rule-packs/rule-pack-oracle.yaml`、`rule-pack-db2.yaml`、`rule-pack-liveness.yaml`（`partition-owner` 群組）。
- 行為測試：`tests/rulepacks/rule-pack-partition-owner_test.yaml`（promtool）、`tests/rulepacks/test_partition_owner.py`。

## 相關

- [ADR-402](./402-tenant-mapping-topologies.md)：租戶映射拓撲、共用實例。
- [ADR-401](./401-multi-cluster-deployment.md)：多叢集同租戶。
- [ADR-203](./203-conf-d-is-parsed-once.md)、[ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.md)：保留鍵的解析與判定。
- [#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)、[#4581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4581)
