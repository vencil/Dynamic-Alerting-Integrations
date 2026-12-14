---
title: "ADR-040: 共用實例的分區由實例擁有者交給其他租戶，規則評估時以 join 移轉租戶"
tags: [adr, architecture, rule-packs, exporter, multi-tenant]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-040
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-03
updated_at: 2026-12-14
---

# ADR-040: 共用實例的分區由實例擁有者交給其他租戶，規則評估時以 join 移轉租戶

> **Language / 語言：** **中文 (Current)** | [English](./040-partition-owner-join.en.md)

## 狀態

✅ **Accepted**（2026-12-03）。第一版涵蓋 Oracle 與 DB2 的 tablespace 使用率。

修訂（2026-12-06）：每個擁有者最多宣告 500 筆，超過時整個值不送出。

修訂（2026-12-06）：DB2 沒有上限的 tablespace 也送出使用率，可以交出去（見「後果與已知限制」）。

修訂（2026-12-06）：宣告對不上的告警分成兩條：instance 上沒有擁有者的 exporter，與 instance 在、分區不在（決策 4）。

修訂（2026-12-14）：宣告的 instance 上的 Oracle 或 DB2 exporter 停了、而擁有者在 `_expected_exporters` 宣告了同一種時，`PartitionOwnerInstanceUnseen` 不響，交給 exporter 的告警。

## 決策

**一台資料庫實例服務多個租戶時，由實例擁有者在自己的設定檔宣告「哪個實例的哪個分區交給哪個租戶」。threshold-exporter 把每筆宣告送成一條 `da_partition_owner` 序列，分區層級的 recording rule 在評估時以 join 把序列移給宣告的租戶；沒有宣告的分區留給擁有者。**

這裡的用語：

- **實例擁有者**：抓這台實例的 exporter 序列原本就歸屬的租戶，也就是抓取設定依 namespace 寫進 `tenant` 的那一個（[ADR-006](./006-tenant-mapping-topologies.md) 的 1:1／N:1）。
- **分區**：帶在指標 label 上、能分給不同租戶的資料範圍。第一版只有 `tablespace`。
- **分區租戶**：資料放在某個分區裡、要收到這個分區告警的租戶。

具體分成四件事。

1. **宣告寫在擁有者的檔案，用保留鍵 `_partition_owners`。** 值是一個列表，每筆四個欄位：`instance`（exporter 序列上的 `instance`）、`label`（分區 label，目前只能是 `tablespace`）、`value`（分區的精確值，不接受正則）、`tenant`（分區租戶）。分區租戶不在自己的檔案裡認領。這個鍵與其他保留鍵一樣登錄在 `reserved_keys.json`，值由 exporter 的讀取函式判定；da-guard、tenant-api 與 exporter 共用同一個判定套件（[ADR-036](./036-single-parser-effective-config.md) 的單一解析器、[ADR-038](./038-unread-keys-judged-by-readers.md) 的「由讀者判定」）。這個鍵只能寫在租戶檔，或根平台檔 `tenants:` 下該租戶的那一段；寫在 profile 裡不被讀取，da-guard 報 error（`not_read_in_profile`）。profile 會套到每一個綁定它的租戶，等於每個租戶都把同樣的分區交出去，各自對自己未必抓取的實例送出宣告。tenant-api 只寫租戶檔的 `tenants:` 區塊，帶 `profiles:` 的內容直接被拒，所以經 tenant-api 寫不進 profile。下列情形在租戶檔與根平台檔的 `tenants:` 都是 error，整個值不送出任何一筆：不是列表、超過 500 筆、某筆不是剛好這四個非空字串欄位、`label` 不是分區 label、`tenant` 不是合法租戶 ID、同一個分區（實例、label、值）寫兩次、交給擁有者自己、交給 conf.d 裡沒有宣告的租戶。`da-guard served-values` 在 `values._partition_owners` 列出 exporter 實際送出的條目。
2. **exporter 依宣告送出 info metric。** 每筆一條 `da_partition_owner{tenant=<擁有者>, partition_instance, tablespace, partition_tenant} 1`（info metric：只帶 label、值恆為 1、用來被 join 的序列）。宣告的實例放在 `partition_instance`，因為 Prometheus 抓 threshold-exporter 時會把 exporter 副本自己的位址寫進 `instance`。設定熱重載後下一次抓取即生效，不必改 Prometheus 設定。
3. **分區層級的 recording rule 以擁有者在內的鍵 join。** 鍵是 `(tenant, instance, tablespace)`，其中原始序列的 `tenant` 是擁有者：一筆宣告只能移動原本就歸擁有者的序列，寫在 A 檔案裡的宣告動不到 B 的序列。配對到的序列以 `group_left(partition_tenant)` 帶上分區租戶，再寫進 `tenant`；沒配對到的以 `or … unless` 原樣留給擁有者。右側先收成每個鍵一列，再 join：
   `topk by(tenant, instance, tablespace) (1, label_replace(max by(tenant, partition_instance, tablespace, partition_tenant) (da_partition_owner{tablespace!=""}), "instance", "$1", "partition_instance", "(.*)"))`。
   `max by` 去掉 exporter 副本自己的 label（副本位址 `instance`、`pod` 等；兩個副本送同一筆宣告是兩條序列），`label_replace` 再把宣告的實例 `partition_instance` 複製成 `instance`，鍵才對得上原始序列的 `instance`；`topk` 讓同一個分區即使同時被交給兩個租戶也只剩一列。沒有這一步，「一對多」會變成「多對多」，Prometheus 拒絕評估這條規則，所有租戶的 tablespace 告警一起停掉。threshold-exporter 的 Helm chart 預設跑兩個副本，熱重載的那一下兩邊可能讀到不同版本，所以這一步不是理論情形。
   左側也有一種會讓整條規則失敗的情形：兩個擁有者以同一個抓取位址抓同一台實例（靜態或 DNS 目標，序列只差在 `tenant`），又都把同一個分區交給同一個租戶，`tenant` 被改寫後兩條序列的 label 完全相同，Prometheus 回報 `vector cannot contain metrics with the same labelset`。所以改寫 `tenant` 之前，先把原本的擁有者留在 `partition_owner`，外層的 `max by` 再把它去掉。這兩步保證的是：宣告重複、副本不一致、兩個擁有者交出同一個分區時，規則照樣評估；不保證衝突時哪個租戶拿到分區（見「後果與已知限制」）。
4. **三條告警看宣告本身，都發給擁有者。** `instance` 是抓取位址，讀設定時無從檢查，序列出現後才知道對不對，所以後兩條拿宣告和實際抓到的序列比：
   - `PartitionOwnerConflict`：同一個分區同時交給兩個以上的租戶，持續 10 分鐘（避開重載瞬間）。
   - `PartitionOwnerInstanceUnseen`：宣告的 instance 上抓不到擁有者的 Oracle 或 DB2 exporter，持續 30 分鐘。exporter 在不在，看的是它的存活查詢（liveness，exporter 每輪都跑的固定查詢）有沒有帶這個 instance 的序列；查詢名稱取自平台的 exporter 存在登錄（`threshold-registry.yaml` 的 `presence:`），與 `TenantExporterAbsent` 看的是同一組。位址打錯、port 指到別的 exporter、pod 重建後 IP 變了，都是這一條。以下三件同時成立時不響：這個 instance 有擁有者的抓取目標、只是抓取失敗（`up` 為 0）；一小時內在這個 instance 看過某一種（Oracle 或 DB2）的存活序列；擁有者在 `_expected_exporters` 宣告了同一種。這時位址是對的、是 exporter 停了，由 `TenantExporterAbsent`（同租戶還有別的抓取目標在回應時是 `TenantExporterReplicaDown`）回報。這兩條都只看有宣告 `_expected_exporters` 的租戶，所以沒宣告的擁有者照舊收到這一條。port 指到擁有者另一個剛好掛著、而且不是 Oracle 或 DB2 的 exporter 時，那個位址從沒送過存活序列，這一條照響；exporter 停了之後，最後一筆存活序列離開一小時的回看範圍、再過 30 分鐘，這一條也會響（最後一筆之後 1 小時 30 分），因為那時已看不出位址對不對。已知邊界：exporter 搬到新位址、舊的抓取目標還留著（`up` 為 0）而宣告仍指向舊位址時，和「多副本中一台停了」在指標上無法區分，這一條要等到上述 1 小時 30 分才響；在那之前擁有者收到的是指名舊抓取目標的 `TenantExporterReplicaDown`。兩條的互斥寫在告警規則的條件裡，不靠 Alertmanager 的抑制規則（inhibit），自建 Alertmanager 的環境也一樣。
   - `PartitionOwnerUnmatched`：宣告的 instance 送著擁有者的 tablespace 序列，就是沒有宣告的這一個，持續 30 分鐘：分區刪了或名稱寫錯。

   exporter 在、資料庫沒在回應時兩條都不響：存活序列還在，tablespace 序列全部消失，這由 `OracleDatabaseDown`／`DB2DatabaseDown` 回報。三條都在擁有者維護中時靜音。

規則包是手寫的 YAML。join 的運算式不手寫：`scripts/tools/_lib_partition_owner.py` 依一張表（哪個規則包、哪條 recording rule、哪個原始指標、哪個分區 label）產生 recording rule 與三條告警的 `expr`，`--write` 就地改寫規則包裡的那幾段；`tests/rulepacks/test_partition_owner.py` 檢查規則包裡的運算式與它產生的一字不差，並檢查表裡的分區 label 與 exporter 接受的、schema 列出的相同。

### 範例

擁有者 `t-owner` 的 Oracle 有三個 tablespace，`APP_A` 交給 `t-part-a`、`APP_B` 交給 `t-part-b`，`SYSTEM` 沒宣告。exporter 兩個副本各送一份宣告。輸入序列（`tests/rulepacks/rule-pack-partition-owner_test.yaml` 的第一組）：

```yaml {.quote src="tests/rulepacks/rule-pack-partition-owner_test.yaml"}
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora:9161", tablespace="APP_A", type="PERMANENT"}'
        values: '85x20'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora:9161", tablespace="APP_B", type="PERMANENT"}'
        values: '40x20'
      - series: 'oracledb_tablespace_used_percent{tenant="t-owner", instance="ora:9161", tablespace="SYSTEM", type="PERMANENT"}'
        values: '97x20'
      - series: 'da_partition_owner{tenant="t-owner", partition_instance="ora:9161", tablespace="APP_A", partition_tenant="t-part-a", instance="te-0:8080", pod="te-0"}'
        values: '1x20'
      - series: 'da_partition_owner{tenant="t-owner", partition_instance="ora:9161", tablespace="APP_A", partition_tenant="t-part-a", instance="te-1:8080", pod="te-1"}'
        values: '1x20'
# ...
```

`tenant:oracle_tablespace_used_percent:max` 的結果：`t-owner` 是 97（只剩 `SYSTEM`），`t-part-a` 是 85，`t-part-b` 是 40。之後的告警照舊以 `on(tenant)` 配閾值，所以 `APP_A` 用的是 `t-part-a` 的閾值：同一組測試裡 `t-part-a` 的閾值是 80，`OracleTablespaceAlmostFull` 對它觸發；擁有者的閾值是 95，對 `SYSTEM` 的 97 觸發。

產生這個結果的宣告寫在擁有者的檔案裡，例如：

```yaml {.illustrative reason="分區租戶必須是 conf.d 裡已宣告的租戶，單獨一個檔案的範例讀不出完整的樹；同樣的寫法由 threshold-exporter 的 TestPartitionOwnersOnMetrics 載入整棵樹驗證"}
# conf.d/t-owner.yaml
tenants:
  t-owner:
    _partition_owners:
      - instance: "ora:9161"
        label: tablespace
        value: APP_A
        tenant: t-part-a
      - instance: "ora:9161"
        label: tablespace
        value: APP_B
        tenant: t-part-b
```

### 多叢集：`da_cluster` 不在 join 的鍵裡

[ADR-006](./006-tenant-mapping-topologies.md) 規定以租戶 exporter 序列為輸入的聚合與配對要以（tenant、da_cluster）為單位，但也規定 threshold-exporter 送出的序列是「租戶一份、不分叢集」（第 3 點）：從別的叢集 federate 上來時可能帶 `da_cluster`，規則一律先 `by(tenant)` 收掉。`da_partition_owner` 屬於後者，所以右側的 `max by` 不帶 `da_cluster`，一筆宣告對擁有者在每個叢集的序列都有效。原始序列在 `group_left` 的左側，自己的 `da_cluster` 原樣保留，recording rule 的結果仍是逐（tenant、da_cluster）。`check_cluster_identity.py` 對這三個規則包判定通過。

## 後果與已知限制

- **只有分區層級的指標會移轉。** 實例層級的指標（連線數、PGA、等待事件）與存活判定沒有分區 label，留在擁有者。
- **分區租戶看不到「exporter 不在」。** exporter 的存活序列與 `_expected_exporters` 只屬於擁有者，`TenantExporterAbsent` 只發給擁有者。分區租戶不要在 `_expected_exporters` 宣告這個 exporter：它找不到自己的存活序列，會一直告警。exporter 停掉時，分區租戶的 tablespace 告警只是不再觸發，不會有任何訊號告訴它；能分辨「exporter 不在」與「分區不存在」的只有擁有者（前者是 `TenantExporterAbsent` 與 `PartitionOwnerInstanceUnseen`，後者是 `PartitionOwnerUnmatched`）。exporter 停掉但抓取目標還在、擁有者也宣告了 `_expected_exporters` 時，擁有者收到的是 `TenantExporterAbsent` 或 `TenantExporterReplicaDown`；抓取目標整個被移除時，30 分鐘後那台實例上的宣告另外觸發 `PartitionOwnerInstanceUnseen`，擁有者有沒有別台實例都一樣。
- **移轉後的序列套用分區租戶的設定。** 閾值、維護模式、靜音、路由都以移轉後的 `tenant` 為準，也就是分區租戶的。擁有者進維護不會讓分區租戶的 tablespace 告警靜音。
- **擁有者單方面決定。** 分區租戶不必同意就會開始收到這個分區的告警；平台只檢查目標租戶存在、不是擁有者自己。
- **`instance` 是抓取位址。** 平台附的抓取設定裡它是 `<pod IP>:<port>`，pod 重建就會改變，宣告隨之失效、分區回到擁有者，`PartitionOwnerInstanceUnseen` 在 30 分鐘後指出來。穩定的做法是讓 exporter 經由固定位址被抓（例如 Service 名稱）。
- **DB2 沒有上限的 tablespace 以檔案系統封頂，共用檔案系統時分區租戶也看得到別人的用量。** 平台附的 DB2 exporter 設定（`rule-packs/exporters/db2.yaml`）照 Oracle `DBA_TABLESPACE_USAGE_METRICS` 的算法：`db2_tablespace_used_percent` = 已用 ÷ min（tablespace 自己的上限，目前大小 + 它的 container 所在檔案系統的剩餘空間），label `bound` 標出封頂的是哪一個（`maxsize`／`fs`）。所以會自動擴充又沒有上限（MAXSIZE NONE，預設資料庫的 automatic-storage tablespace）的 tablespace 也有序列，可以交出去。代價是：同一個檔案系統承載多個租戶的 tablespace、或還有其他資料時，任何一方把它填滿，每個 `bound="fs"` 的分區使用率都會一起上升，分區租戶會因為不是自己的資料收到 `DB2TablespaceAlmostFull`。要讓分區只對自己的用量負責，就替它設定 MAXSIZE：檔案系統還容得下這個 MAXSIZE 時序列是 `bound="maxsize"`，容不下時又回到 `bound="fs"`。SMS 與暫存 tablespace 不送這個序列，宣告它們永遠對不上，`PartitionOwnerUnmatched` 的說明寫明這一點。
- **衝突時哪個租戶拿到分區沒有定義。** 規則照樣評估，`topk` 選中哪一列不保證；`PartitionOwnerConflict` 會點名這個分區。同一個值寫兩次在讀設定時就被擋，所以衝突只會來自 exporter 副本讀到不同版本，或各叢集的設定內容不同。
- **各叢集的宣告要一致；同一個位址在兩個叢集指的是同一台。** 宣告是租戶一份，各叢集送上來的內容不同時就是上一項的衝突。擁有者在兩個叢集各有一台實例、抓取位址又剛好相同時，一筆宣告兩邊都會移轉。
- **宣告要在 recording rule 評估的地方看得到。** 規則分層部署、在邊緣叢集評估 recording rule 時，那台 Prometheus 必須也抓得到（或 federate 到）`da_partition_owner`，條件與閾值序列相同。
- **與暫行的 `metric_relabel_configs` 不並用。** 已經在抓取時把 `tenant` 改成分區租戶的序列不再屬於擁有者，宣告對不上，`PartitionOwnerUnmatched` 會響。改用宣告時，先拿掉那段 relabel。
- **規則不限定 `da_partition_owner` 的來源。** 與 `user_threshold`、`user_state_filter` 這些 threshold-exporter 序列一樣，規則只以名稱選它，不限定抓取 job：平台無法控制每一種安裝方式下 threshold-exporter 用什麼 job 被抓。租戶自己的 exporter 若送出同名序列，因為 join 的鍵含 `tenant`，它只能移動自己名下的序列，但可以移給任意的 label 值，繞過「目標租戶必須已宣告」的檢查。這點留待之後處理。
- **每條分區層級的規則多一段 join。** 右側的序列數等於宣告的筆數（每個擁有者最多 500 筆）乘上 exporter 副本數，評估成本隨宣告數成長，不隨原始序列數加倍。

## 延後決定的事

- **按 schema 分連線數。** 需要 exporter 新增按 username 分組的查詢，並在表裡加一列（新的分區 label 也要加進 exporter 接受的清單與 schema）。觸發條件：有客戶要求按 schema 看連線數。
- **改用 Prometheus 的 `info()` 函式。** `info()` 就是為了省掉這類 join 而設計的。2026-12-03 查 [Prometheus 函式文件](https://prometheus.io/docs/prometheus/latest/querying/functions/)與 [2025-12-16 的介紹文章](https://prometheus.io/blog/2025/12/16/introducing-info-function/)：它仍是實驗功能，要開 `--enable-feature=promql-experimental-functions`，行為可能改變甚至移除；配對用的識別 label 固定是 `instance` 與 `job`，不能指定其他 label。本決策的配對鍵是 `(tenant, instance, tablespace)`，而 `da_partition_owner` 的 `instance`／`job` 是 threshold-exporter 自己的，所以目前用不上。觸發條件：`info()` 不再是實驗功能，而且能指定自訂的識別 label。

## 考慮過的替代方案

- **分區租戶在自己的檔案認領分區。** 租戶可以經 tenant-api 改自己的檔案；認領寫在那裡，任何租戶都能把別人的 tablespace 拿走。改成擁有者宣告，又把擁有者放進 join 的鍵，宣告只能處理自己的序列。
- **允許寫在 profile。** 幾個租戶共用同一份宣告看似省事，但 profile 套到每個綁定它的租戶：每個租戶都會對同一個實例送出宣告，沒抓這台實例的租戶得到一條永遠不會解除的 `PartitionOwnerInstanceUnseen`，而其中被交付的那個租戶自己的宣告變成「交給自己」。宣告是擁有者對自己抓的那台實例說的話，所以只讀擁有者自己的層。
- **join 的鍵不含 `tenant`。** 任何租戶的宣告都能移動別人實例上的序列，而且兩個擁有者宣告同一個位址時會互相干擾。
- **分區值用正則。** 兩筆正則是否重疊，讀設定時判斷不了，重疊就是多對多，規則停止評估。精確值的重複在讀設定時就能擋下。
- **右側不收斂，直接 `group_left`。** 宣告重複或兩個副本短暫不一致時，規則評估失敗，所有租戶的 tablespace 告警一起停掉。收斂的代價是衝突時結果不確定，由 `PartitionOwnerConflict` 補上訊號。
- **用 recording rule 產生帶 `tenant` 的平行序列。** 規則包讀的是原始序列上的 `tenant`，平行序列不會改變告警落在哪個租戶（[ADR-006](./006-tenant-mapping-topologies.md)「考慮過的替代方案」）。
- **在抓取時寫 `tenant`。** 要每一種安裝方式（平台附的 Prometheus、自建的、Prometheus Operator）都照做才成立，平台也驗不到實際生效的設定；仍是支援之前的暫行做法（ADR-006「共用實例」）。
- **每個 schema 各跑一個 exporter。** 平台附的 exporter 設定讀整台實例的視圖，每個 exporter 都送同一份數字：告警重複、連線倍增。

## 實作位置

- 讀取與判定：`components/threshold-exporter/app/pkg/config/partition_owners.go`；登錄：`pkg/config/reserved_keys.json`。
- 送出：`components/threshold-exporter/app/internal/scrape/collector.go`（`collectPartitionOwners`）。
- tenant-api 寫入檢查：`components/tenant-api/internal/gitops/writer.go`（`keyChecks` 讀整棵樹的租戶清單）。
- 規則運算式產生器：`scripts/tools/_lib_partition_owner.py`；規則：`rule-packs/rule-pack-oracle.yaml`、`rule-pack-db2.yaml`、`rule-pack-liveness.yaml`（`partition-owner` 群組）。
- 行為測試：`tests/rulepacks/rule-pack-partition-owner_test.yaml`（promtool）、`tests/rulepacks/test_partition_owner.py`。

## 相關

- [ADR-006](./006-tenant-mapping-topologies.md)：租戶映射拓撲、多叢集同租戶、共用實例。
- [ADR-036](./036-single-parser-effective-config.md)、[ADR-038](./038-unread-keys-judged-by-readers.md)：保留鍵的解析與判定。
- [#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)
