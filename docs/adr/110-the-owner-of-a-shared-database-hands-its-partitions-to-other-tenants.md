---
title: "ADR-110: 共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶"
tags: [adr, architecture, rule-packs, exporter, multi-tenant]
audience: [platform-engineers, sre, contributors]
lang: zh
id: ADR-110
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-03
updated_at: 2027-01-01
---

# ADR-110: 共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶

> **Language / 語言：** **中文 (Current)** | [English](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.en.md)

## 狀態

**Accepted**（2026-12-03）

## 決策摘要

**一個資料庫服務多個租戶時，由資料庫擁有者在自己的設定檔宣告「哪個資料庫的哪個分區交給哪個租戶」。資料庫以它自己回報的名稱識別，exporter 的查詢在 SQL 裡讀出、帶在每條 tablespace 序列上。threshold-exporter 把每筆宣告送成一條 `da_partition_owner` 序列，分區層級的 recording rule 在評估時以 join 把序列移給宣告的租戶；沒有宣告的分區留給擁有者。**

## 背景

一台 Oracle 或 DB2 常放著好幾個租戶的資料，每個租戶用自己的 tablespace。抓取設定依 namespace 寫 `tenant`，所以這台資料庫的每一條序列都歸同一個租戶：某個 tablespace 快滿時，告警用這個租戶的閾值判定、也只送給它，真正要處理的租戶收不到。

哪個 tablespace 屬於誰，指標上看不出來，exporter 也不知道，要有人宣告。平台原本的兩種租戶映射（[ADR-402](./402-tenant-mapping-topologies.md) 的 1:1 與 N:1）都讓一個 exporter 的序列全部歸同一個租戶，表達不了這件事。

## 決策

這裡的用語：

- **資料庫擁有者**：抓這個資料庫的 exporter 序列原本就歸屬的租戶，也就是抓取設定依 namespace 寫進 `tenant` 的那一個（[ADR-402](./402-tenant-mapping-topologies.md) 的 1:1／N:1）。
- **分區**：帶在指標 label 上、能分給不同租戶的資料範圍。目前只有 `tablespace`，涵蓋 Oracle 與 DB2 的 tablespace 使用率。
- **分區租戶**：資料放在某個分區裡、要收到這個分區告警的租戶。
- **資料庫名稱（`db_name`）**：平台附的 exporter 查詢設定在 tablespace 查詢的 SQL 裡讀出、送成 label 的值。Oracle 是資料庫的 `DB_NAME`，連到 PDB（Oracle 的可插拔資料庫）時再接上 `/` 與 PDB 名稱，例如 `FREE/FREEPDB1`；DB2 是實際的資料庫名。同一個 RAC 或 pureScale 資料庫的每台 instance 回報同一個值（[取值與各種情形](../design/shared-database-partitions.md#資料庫名稱)）。

分區屬於資料庫，不屬於 instance：多節點的資料庫，每台 instance 各送一份同樣的 tablespace 序列。以資料庫名稱宣告，一筆就涵蓋所有 instance，新增節點不必改宣告；名稱由資料庫自己回報，不靠 operator 手寫一份節點清單去同步。

具體分成四件事。

1. **宣告寫在擁有者的檔案，用保留鍵 `_partition_owners`。** 每筆寫明哪個資料庫的哪個分區交給哪個租戶，分區只收精確值，不接受正則。分區租戶不在自己的檔案裡認領。這個鍵只能寫在租戶檔，或根平台檔 `tenants:` 下該租戶的那一段；寫在 profile 裡不被讀取，da-guard 報 error。profile 會套到每一個綁定它的租戶，等於每個租戶都把同樣的分區交出去，各自對自己未必抓取的資料庫送出宣告。目標租戶必須是 conf.d 裡已宣告的租戶，而且不是擁有者自己；有一筆不合格，整個值就不送出任何一筆。值由 exporter 的讀取函式判定，da-guard、tenant-api 與 exporter 共用同一個判定套件（[ADR-203](./203-conf-d-is-parsed-once.md) 的單一解析器、[ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.md) 的「由讀者判定」）。欄位、筆數上限與全部錯誤條件見[規格 §1](../design/shared-database-partitions.md#1-宣告的欄位與錯誤)。
2. **exporter 依宣告送出 info metric。** 每筆一條 `da_partition_owner`（info metric：只帶 label、值恆為 1、用來被 join 的序列）。設定熱重載後下一次抓取即生效，不必改 Prometheus 設定。
3. **分區層級的 recording rule 以擁有者在內的鍵 join。** 鍵是 `(tenant, db_name, tablespace)`，其中原始序列的 `tenant` 是擁有者：一筆宣告只能移動原本就歸擁有者的序列，寫在 A 檔案裡的宣告動不到 B 的序列。沒配對到的序列原樣留給擁有者。join 之前，宣告那一側先收成每個鍵一列；不這樣做，宣告重複或兩個 exporter 副本短暫不一致時 Prometheus 會拒絕評估這條規則，所有租戶的 tablespace 告警一起停掉。規則保證的是：宣告重複、副本不一致、兩個擁有者交出同一個分區時，規則照樣評估；不保證衝突時哪個租戶拿到分區（見「後果與已知限制」）。運算式見[規格 §3](../design/shared-database-partitions.md#3-join-的運算式)；它與下一點四條告警的運算式都由程式產生，不手寫。
4. **四條告警看宣告本身，都發給擁有者。** 資料庫名稱讀設定時無從檢查，序列出現後才知道對不對，所以後三條拿宣告和實際抓到的序列比：
   - `PartitionOwnerConflict`：同一個分區同時交給兩個以上的租戶。
   - `PartitionOwnerDatabaseUnseen`：擁有者任何一條 tablespace 序列都不帶宣告的 `db_name`，例如名稱打錯、資料庫改名。資料庫或 exporter 停機、已有別的告警指名時，那台 exporter 一小時內送過的資料庫的宣告不響。
   - `PartitionOwnerUnmatched`：宣告的資料庫送著擁有者的 tablespace 序列，就是沒有宣告的這一個：分區刪了或名稱寫錯。
   - `PartitionOwnerDatabaseAmbiguous`（只有 Oracle）：擁有者有兩個資料庫同名，一筆宣告會把兩邊的分區一起移走。

   持續多久才響、停機時哪些宣告不響，見[規格 §4](../design/shared-database-partitions.md#4-四條告警)。

### 範例

擁有者 `t-owner` 的 Oracle RAC 資料庫 `ORCL` 有兩台 instance，`APP_A` 交給 `t-part-a`、`APP_B` 交給 `t-part-b`，`SYSTEM` 沒宣告；另有一台 exporter 還在用沒有 `db_name` 的舊查詢設定。宣告寫在擁有者的檔案裡：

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

`tenant:oracle_tablespace_used_percent:max` 的結果：`t-part-a` 是 85（兩台 instance 的 `APP_A` 是 85 與 82，都移過去，取最大），`t-part-b` 是 45（40 與 45 取最大），`t-owner` 是 97（沒有 `db_name` 的那條留給擁有者；`SYSTEM` 的 90 也是它的）。之後的告警照舊以 `on(tenant)` 配閾值，所以 `APP_A` 用的是 `t-part-a` 的閾值。輸入序列與告警結果見[規格〈範例〉](../design/shared-database-partitions.md#範例)。

### 多叢集：`da_cluster` 不在 join 的鍵裡

[ADR-401](./401-multi-cluster-deployment.md) 規定 threshold-exporter 送出的序列是「租戶一份、不分叢集」（第 3 點）。`da_partition_owner` 屬於這一類，所以一筆宣告對擁有者在每個叢集的序列都有效；原始序列自己的 `da_cluster` 原樣保留，recording rule 的結果仍是逐（tenant、da_cluster）（[運算式怎麼處理](../design/shared-database-partitions.md#多叢集)）。

## 後果與已知限制

- **只有分區層級的指標會移轉。** 實例層級的指標（連線數、PGA、等待事件）與存活判定沒有分區 label，留在擁有者。
- **分區租戶看不到「exporter 不在」。** exporter 的存活序列與 `_expected_exporters` 只屬於擁有者，`TenantExporterAbsent` 只發給擁有者。分區租戶不要在 `_expected_exporters` 宣告這個 exporter：它找不到自己的存活序列，會一直告警。exporter 停掉時，分區租戶的 tablespace 告警只是不再觸發，不會有任何訊號告訴它。
- **移轉後的序列套用分區租戶的設定。** 閾值、維護模式、靜音、路由都以移轉後的 `tenant` 為準，也就是分區租戶的。擁有者進維護不會讓分區租戶的 tablespace 告警靜音。
- **擁有者單方面決定。** 分區租戶不必同意就會開始收到這個分區的告警；平台只檢查目標租戶存在、不是擁有者自己。
- **衝突時哪個租戶拿到分區沒有定義。** 規則照樣評估，`PartitionOwnerConflict` 會點名這個分區。衝突只會來自 exporter 副本讀到不同版本，或各叢集的設定內容不同，所以各叢集的宣告要一致。一筆宣告對每個叢集都有效，擁有者在兩個叢集的同名資料庫會一起移轉。
- **同名資料庫的偵測有缺口。** `PartitionOwnerDatabaseAmbiguous` 靠 DBID（Oracle 建庫時算出的資料庫識別碼）區分，從另一個資料庫 clone 出來的庫看不出來；兩個資料庫也要同時在線，才看得到兩個值；DB2 沒有 DBID，不偵測。避免的方法是讓同一個擁有者底下的資料庫名稱不重複（[細節](../design/shared-database-partitions.md#同名資料庫的偵測)）。
- **序列上的 `db_name` 與宣告對不上時，分區留在擁有者。** exporter 還沒換上帶 `db_name` 的查詢設定、或 PDB 搬到另一個容器資料庫，都是這種情形，由 `PartitionOwnerDatabaseUnseen` 指出來。升級順序、Data Guard 主備切換，以及哪些情形只依廠商文件、沒有實測，見[規格〈資料庫名稱〉](../design/shared-database-partitions.md#資料庫名稱)。
- **每個擁有者最多宣告 500 筆。** 一筆只交出一個分區，所以一個擁有者最多交出 500 個；超過時整份宣告都不送出，所有分區留在擁有者，da-guard 報 error。
- **停機時不誤報，只對平台附的查詢設定成立。** 判斷資料庫是不是停機，看的是 query-exporter 依平台查詢設定送出的存活序列。換用別的 exporter 送同名的 tablespace 指標時，分區照樣移轉，但資料庫停機超過 30 分鐘，`PartitionOwnerDatabaseUnseen` 會對寫對的宣告也響。
- **DB2 沒有上限的 tablespace 以檔案系統封頂，共用檔案系統時分區租戶也看得到別人的用量。** 分區租戶會因為不是自己的資料收到 `DB2TablespaceAlmostFull`；算法與用 MAXSIZE 避開的條件見[規格](../design/shared-database-partitions.md#db2-沒有上限的-tablespace)。
- **宣告要在 recording rule 評估的地方看得到。** 規則分層部署、在邊緣叢集評估 recording rule 時，那台 Prometheus 必須也抓得到（或 federate 到）`da_partition_owner`，條件與閾值序列相同。
- **不與改寫 `tenant` 的 `metric_relabel_configs` 並用。** 已經在抓取時把 `tenant` 改成分區租戶的序列不再屬於擁有者，宣告對不上，`PartitionOwnerUnmatched` 會響。改用宣告時，先拿掉那段 relabel。
- **規則不限定 `da_partition_owner` 的來源，要靠抓取端擋下冒名的序列。** 與 `user_threshold`、`user_state_filter` 這些 threshold-exporter 序列一樣，規則只以名稱選它，不限定抓取 job：平台無法控制每一種安裝方式下 threshold-exporter 用什麼 job 被抓。抓取契約要求每個抓租戶 exporter 的 job 丟掉平台專用的序列名稱（[BYO Prometheus 整合](../integration/byo-prometheus-integration.md)步驟 1，`da-tools byo-check` 會檢查）。沒加這段設定的 Prometheus，租戶可以把自己名下的序列移給任意的 label 值，繞過「目標租戶必須已宣告」的檢查。
- **每條分區層級的規則多一段 join。** 評估成本隨宣告數成長，不隨原始序列數加倍。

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
- **以「最近 N 天內出現過」判斷宣告的資料庫存在。** 平台附的 Prometheus 保留 7 天、資料放在 `emptyDir`，重建就清空，判斷結果會隨重啟改變；所以只看當下序列，停機的資料庫、以及擁有者在 `_expected_exporters` 宣告過的停機 exporter，再以一小時內的紀錄排除（[規格 §4](../design/shared-database-partitions.md#停機時哪些宣告不響)）。

## 相關

- [共用資料庫分區移轉規格](../design/shared-database-partitions.md)：欄位與錯誤條件、`db_name` 取值、join 的運算式、告警條件與實作位置。
- [ADR-402](./402-tenant-mapping-topologies.md)：租戶映射拓撲、共用實例。
- [ADR-401](./401-multi-cluster-deployment.md)：多叢集同租戶。
- [ADR-203](./203-conf-d-is-parsed-once.md)、[ADR-205](./205-keys-no-reader-reads-are-judged-by-measurement.md)：保留鍵的解析與判定。
- [#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)、[#4581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4581)
