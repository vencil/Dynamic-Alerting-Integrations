---
title: "ADR-107: 計畫性維護與運維作業期間的告警 — 不建抑制子系統，也不建機器呼叫的靜音入口"
tags: [adr, alerting, maintenance, k8s, mariadb]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
id: ADR-107
tracking_kind: adr
status: accepted
domain: k8s
created_at: 2026-06-18
updated_at: 2026-12-25
---

# ADR-107: 計畫性維護與運維作業期間的告警 — 不建抑制子系統，也不建機器呼叫的靜音入口

> **Language / 語言：** **中文 (Current)** | [English](./107-alerts-during-planned-maintenance-and-operations.en.md)

## 狀態

**Accepted**（2026-06-18）

## 決策摘要

**不建「維護抑制子系統」，也不建給運維執行系統呼叫的即時靜音入口。** Kubernetes 節點維修、多叢集滾動升級、資料庫的計畫性作業（切換 primary、換版、還原）期間要擋的告警，由既有機制處理。

## 背景

起點是「想在 node 維修時做 node-level 靜音，又不波及其他叢集」。但靜音是手段，目的是：**讓預期內的擾動對人隱形，同時讓預期外的真實事故照樣可見。** 用這把尺量，「整個叢集一鍵靜音」就不成立：它蓋掉預期內擾動的同時，也蓋掉維護窗內的真實事故。

所以先問：乾淨的 `kubectl drain` 期間，到底有哪些告警會響、能不能用既有機制擋掉？

下表最後一欄是維護期間的行為：`mute` 是擋掉，`page` 是照樣叫人。

| 告警 | 乾淨 drain 會響？ | 維護期間 |
|---|---|---|
| `NodeNotReady`（`for: 3m`） | cordon 不等於 NotReady → 不會 | `mute` |
| `NodeReadinessFlapping`（15 分鐘內就緒狀態變動超過 2 次） | 一次維修每個節點至多 NotReady 一次，就緒狀態只變動 2 次 → 不會 | `mute` |
| `ContainerCrashLoop` | graceful evict 不是 crash → 不會 | `mute` |
| 閾值類（例如連線數過高） | 看負載 | 依各條標籤 |
| 租戶自訂告警 | 看宣告 | `mute`（編譯器一律寫入排除條件） |
| `TenantExporterAbsent`（critical） | 單實例 exporter 的節點被 drain，3 分鐘內沒有在別處起來 → **會** | `page` |
| `OracleDatabaseDown`、`DB2DatabaseDown`（critical） | 資料庫實例被 drain、它的 exporter 還在回報 → **會** | `page` |

上表裡擋不掉的有兩類。最後一列是告警分級還沒改到的引擎，計畫性 drain 前要自己下 Alertmanager silence。另一類是 `TenantExporterAbsent` × 單實例 exporter。這條告警對租戶在 `_expected_exporters` 宣告的每一種 exporter 各判一次（宣告寫成 `種類@叢集` 時逐叢集判，但只在 exporter 的存在序列帶 `da_cluster` 時成立；不帶時，這一種的任一 exporter 回應就算所有宣告的叢集都在），某一種全部沒有回應就響。它刻意標成 `page`，因為「這一種 exporter 一台都沒在回應」在維護窗內也可能是真的停機。HA exporter 下，drain 一個節點還有別的副本在回應，這條告警不會響。

表外還有各引擎標成 `page` 的叢集與複寫告警，例如 `RedisMasterLinkDown`、`MariaDBNoPrimary`、`PostgreSQLNoPrimary`、`MariaDBSemiSyncReplicasGone`：drain 到 primary 或唯一的 replica、又沒有及時接手時會響。drain 前查規則的 `maintenance` 標籤，需要的一併下 silence。

另有一類平台自我監控告警會在升級時響，受眾是平台 SRE，多半是「升級期間本來就該看到」的。處置是寫進 runbook，不是抑制。

客戶現場的資料支持這個方向：客戶的 mariadb／mongodb 都是 HA 叢集，上表最後兩列在他們的拓撲上不會響。他們 drain 時真正的噪音，是「單一 instance 的 `<db>_up == 0` 被定成 critical」，正常 failover 切一台 replica 就誤叫醒人。這是告警分級錯置，這兩種引擎連同 PostgreSQL、Redis 都改為 instance 級 warning（例如 `MariaDBDown`）、叢集存活 critical（例如 `MariaDBClusterDown`）。代價是同一叢集裡放了幾套互相獨立的 PostgreSQL 或 Redis 時，其中一套停機只是 warning，維護期間也不響：指標分不出獨立實例與 replica。

資料庫的計畫性作業另有一個來源：同一個 MariaDB 領域裡有一個協同產品的任務平面，負責**執行**運維動作（切換 primary、blue-green 換版、邏輯還原、刪 pod）。本平台只負責告警，兩者互不認識。曾有提議讓任務平面在作業前呼叫一個受限的 API 靜音告警，不建的理由見〈不建機器呼叫的即時靜音入口〉。

## 決策

要擋的告警由既有機制處理，分四點：

1. **exporter 以 HA 部署為主。** 單實例 exporter 所在的節點被 drain、3 分鐘內沒有在別處起來時，租戶宣告的這一種 exporter 全部沒有回應，`TenantExporterAbsent` 會響，維護旗標擋不掉。exporter 跑兩個以上副本並分散到不同節點（anti-affinity），這條告警就不會在 drain 時響。這是根因解：不替單點故障掩蓋告警。
2. **HA 叢集的 drain 噪音交給告警分級，不是維護抑制。** 單一 instance 掛掉是 warning、可在維護期間擋掉；叢集選不出 primary、租戶宣告的某一種 exporter 全部沒有回應這類「叢集存活」訊號是 critical，維護期間照樣叫。⚠️ 目前 MariaDB、MongoDB、PostgreSQL、Redis、Nginx、Elasticsearch 的規則包照這樣分級；Oracle、DB2 的「單一 instance 掛掉」仍是維護期間照樣叫人的 critical（見〈還沒做、各自的觸發條件〉）。
3. **重用既有機制，不加常駐元件。** 每條租戶告警都標明維護期間擋不擋（`maintenance: mute` 或 `page`），租戶以 `_state_maintenance` 開啟維護；臨時靜音用 Alertmanager silence，sentinel／inhibit 照 [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)。不引入 controller／operator，延續 [ADR-403](403-operator-native-integration-path.md)。
4. **運維執行系統不經新入口靜音。** 負責執行運維動作的系統（例如替 MariaDB 切換 primary、刪 pod 的任務平面）不能在作業前呼叫一個 API 靜音告警；計畫性作業的靜音走既有的路，理由見下方〈不建機器呼叫的即時靜音入口〉。

### 範例：同一個維護旗標，兩條告警的結果不同

租戶設定開啟維護（也可寫成帶 `target`、`expires`、`reason` 的結構化格式）：

```yaml
tenants:
  db-a:
    _state_maintenance: "enable"
```

threshold-exporter 因此對這個租戶輸出 `user_state_filter{filter="maintenance"} 1`。標 `mute` 的告警，規則尾端帶著這個旗標的排除條件，維護期間不觸發，TSDB 也沒有紀錄：

```yaml {.quote src="rule-packs/rule-pack-kubernetes.yaml"}
      - alert: NodeNotReady
        expr: |
          rule_pack_kubernetes:node_not_ready:core
          unless on(tenant)
          (user_state_filter{filter="maintenance"} == 1)
        for: 3m
        # ...
        keep_firing_for: 10m
        labels:
          severity: warning
          maintenance: mute
```

`keep_firing_for` 讓這條告警在條件消失後多響 10 分鐘（節點反覆 NotReady 時只通知一次，而不是每個週期一次）。排除條件生效也是「條件消失」的一種：租戶在告警**已經響著**的時候才開啟維護，這條告警要再過 10 分鐘才解除；先開維護、節點才 NotReady，則完全不觸發。

租戶宣告的某一種 exporter 全部沒有回應（`TenantExporterAbsent`）則標 `page`，規則不帶排除條件，維護期間照常觸發：

```yaml {.quote src="rule-packs/rule-pack-liveness.yaml"}
        for: 3m
        labels:
          severity: critical
          maintenance: page
```

這組標籤是「維護期間擋不擋」唯一寫下決定的地方；`mute` 告警的排除條件由產生器依標籤寫入，逐條清單見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)的「維護期間」欄。週期維護窗（租戶設定的 `recurring:`，`weekdays` 加 UTC 的 `window`）走同一條路：exporter 在窗內輸出同一個旗標。細節見[設定驅動設計](../design/config-driven.md#27-三態運營模式-operational-modes) §2.7 的 Maintenance Mode 段。

### 範例：一次 MariaDB 計畫性作業會打中哪些告警

下表取自 `rule-pack-mariadb.yaml` 與 `rule-pack-liveness.yaml`；「維護期間」是每條告警的 `maintenance` 標籤。每條告警要等多久才響，見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)的 `for` 欄。

| 告警 | 嚴重度 | 維護期間 | 會被哪類作業打中 |
|---|---|---|---|
| `MariaDBDown` | warning | mute | 任何讓 mysqld 停的動作 |
| `MariaDBRecentRestart` | info | mute | 重啟 |
| `MariaDBSemiSyncDegraded` | warning | mute | 動 replica |
| `MariaDBReplicationLag` | warning | mute | 還原、重新同步 |
| `MariaDBReplicationLagCritical` | critical | mute | 還原、重新同步 |
| `MariaDBClusterDown` | critical | page | 全部實例停機 |
| `MariaDBNoPrimary` | critical | page | 切換 primary |
| `MariaDBSemiSyncReplicasGone` | critical | page | 殺掉唯一的 semi-sync replica |
| `MariaDBReplicaIOThreadDown` | critical | page | `STOP SLAVE`、重新指向 |
| `MariaDBReplicaSQLThreadDown` | critical | page | 同上 |
| `TenantExporterAbsent` | critical | page | 租戶宣告的某一種 exporter 全部缺席 |

所以「殺掉一個 replica pod 不會叫人」只在沒有啟用 semi-sync 時成立：單一 semi-sync replica 的拓撲下，殺掉它之後就是一條維護期間也照常叫人的 critical。replica 執行緒停掉的兩條 critical 不給維護期間靜音是刻意的：規則旁的註解寫明，停掉的複寫執行緒會侵蝕非同步複寫的持久性，計畫性的 `STOP SLAVE` 要走 Alertmanager silence。

## 不建機器呼叫的即時靜音入口

提議的形狀：只准靜音白名單內的 alertname、`MariaDBClusterDown`／`MariaDBNoPrimary` 永不可靜音、強制最長時效與理由、回傳 silence id 供主動解除。以下四點各自就足以否決它：

- **網路不通。** `k8s/03-monitoring/network-policies.yaml` 的 `allow-alertmanager-ingress` 只放行 monitoring namespace 裡 `app: prometheus` 的 pod 連 Alertmanager 的 9093；任務平面的 pod 不在其中。
- **核心保證做不到。** 「`MariaDBClusterDown`／`MariaDBNoPrimary` 永不可靜音」是這個提案唯一的安全論證。但 Alertmanager 設定裡由 `TenantSilentCritical` 觸發的 inhibit 規則，target matcher 是 `severity="critical"`、`tenant=~".+"`、`alert_source!="platform"`，完全不分 alertname：租戶只要進入 silent-critical，這兩條照樣被壓。新入口拒絕靜音它們，只是把呼叫端推向那條更粗的路。
- **更粗的等價機制早就存在。** 租戶設定 `_silent_mode: critical` 就是整個租戶的 critical 通知靜音，機器可以呼叫 `da-tools patch-config <tenant> _silent_mode critical --config-dir <conf.d>` 寫進 conf.d，經部署流程生效。它不是即時的（要等部署與 pod 滾動重啟），但入口已經在。
- **它依賴一張會漂移的身分對照，而漂移的後果是靜音錯的租戶。** 以租戶為單位的靜音要本平台的 tenant id；呼叫端只知道 `kubectl context`、namespace 與實例名，兩邊沒有橋，換算只能靠一張宣告式對照表。表一漂移，就是把別人家的 critical 藏起來，而上述任何護欄都不檢查 tenant 對不對。最壞的情形是座標被重用（實例改名後舊的 namespace 加名稱仍存在、只是指向別的東西），任何「查得到就算對」的檢查都會回綠，要區分只能靠本平台沒有的身分憑證（例如 CR 的 uid）。所以這類對照若要寫下來，只能給人看，不得拿來驅動任何自動動作（靜音、寫設定、觸發任務）。

計畫性作業的靜音因此走既有的三條路：

| 路 | 範圍 | 生效 | 結束 |
|---|---|---|---|
| `_state_maintenance`（宣告式） | 只擋標 `mute` 的告警；規則不觸發 | 經部署流程 | 可帶 `expires` 自動到期；`recurring:` 週期窗自己開關 |
| `_silent_mode: critical` | 租戶所有非平台的 critical 照常觸發，只是不通知 | 經部署流程 | `patch-config` 只能寫純量值，不會自動到期，作業結束後以同一條路寫 `_silent_mode disable`；要到期就在租戶檔寫成帶 `expires` 的 mapping（見[租戶生命週期](../scenarios/tenant-lifecycle.md) §2.3） |
| Alertmanager silence | 指定的告警 | 立即 | silence 自己的到期時間 |

**重新評估的觸發條件**：前兩點任一被獨立的理由改掉時，例如 Alertmanager 前面多了一個帶認證的 API gateway，或 silent-mode 的 inhibit 改成分 alertname。即使如此，重開前也必須先解掉第四點的座標重用問題。

## 後果與已知限制

- **單實例 exporter 的租戶，drain 時會被叫醒。** 這是刻意的：平台分不出「維護中缺席」與「真的停機」。平台可以提供預設 HA 的 exporter chart 來降低門檻，但目前沒有，要由部署方自己把 exporter 跑成多副本。
- **exporter 缺席偵測是 opt-in。** 只有在 `_expected_exporters` 宣告了種類的租戶，才會被 `TenantExporterAbsent` 監看；沒宣告的租戶，exporter 消失不會有這條告警。
- **維護以租戶為單位，不分叢集。** 排除條件以 `on(tenant)` 配對，一個租戶跑在好幾個叢集時（[ADR-401](401-multi-cluster-deployment.md)），開啟維護會擋掉它在所有叢集的 `mute` 告警。
- **帶 `keep_firing_for` 的告警，維護開啟後不會立刻安靜。** `NodeNotReady` 與 `ContainerCrashLoop` 若在開啟維護時已經響著，會再響滿它們的 `keep_firing_for`（10 分鐘）才解除。要避免，先開維護再動手。平台沒有全平台一致的 `keep_firing_for` 規則，只有實際會來回觸發的告警各自設定。
- **擋掉的告警沒有紀錄。** `mute` 告警在維護期間不觸發，TSDB 沒有 `ALERTS` 紀錄；要事後看「維護期間發生過什麼」，得看原始指標。
- **任務平面與本平台仍然互不認識。** 作業前要不要開維護、要不要靜音，由執行作業的人決定。
- **告警點名了 Silence API，卻沒給走法。** `MariaDBClusterDown` 與 `MongoDBClusterDown` 的 description 要計畫性停機的人走 Alertmanager silence，但沒說怎麼到。告警的 `runbook_url` annotation 取自租戶 `_metadata` 的自由 URL，可以由部署方指向這類步驟，目前沒有內建。若指向任務平面，只指向唯讀的診斷任務，不指向切換、刪除這類破壞性任務：值班人從告警點進去的第一步不該是會改狀態的動作。平台無法強制這一點，URL 由部署方填。
- **「一種計畫性作業會打中哪些告警」沒有單一出處。** 哪些告警在維護期間可擋，已有[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)的「維護期間」欄；但「切換 primary 會打中哪些」仍要自己對照，上面那張 MariaDB 表就是這樣拼出來的。
- **沒有量到的事。** 計畫性切換期間 `Slave_IO_Running=No` 會不會持續超過 `for: 1m`、切換瞬間 master server id 會不會歸零而讓規則自己的條件（`master_server_id > 0`）壓下告警，要真的 MariaDB 叢集才量得到。
- **方向要先用現場資料驗。** 這個決策是在實作前拿到客戶拓撲之後才定下的；新的抑制需求，也先確認「這是不是客戶真的會遇到的噪音」，再投入設計。

## 暫緩的設計：讓 exporter 缺席告警在維護期間可擋

**觸發條件：第一個 exporter 只能跑單實例的客戶。** 在那之前不做，追蹤在 [#870](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/870)（以 not planned 關閉，觸發時重開）。

要做的是把 `TenantExporterAbsent` 改成維護期間可擋，要點：

- **兩條路開啟維護。** 計畫性維護走設定（`_state_maintenance`，經 GitOps 審核，本來就提前規劃）；緊急延長走 Alertmanager silence API（秒級，不依賴 exporter 還活著）。
- **緊急延長要有 CLI。** 目前沒有這個入口，需要新做。
- **盲區護欄。** 擋掉存活告警等於維護窗內對真實停機失明，所以維護旗標要有強制的到期上限，事後對帳。

暫緩的理由不是場景罕見（維護窗靜音是標準需求），而是三點不對稱：

1. **目前沒有需求。** 現有客戶都是 HA，這條告警在 drain 時不會響。
2. **出錯的代價高。** 這個功能本質是「維護期間靜音一條 critical 存活告警」，設定一錯就能藏住真實停機。
3. **之後補很便宜。** 這條告警的 expr 由 `scripts/tools/_lib_exporter_presence.py` 生成：在 `alert_exprs()` 的 `TenantExporterAbsent` 項目加上維護條件、標籤改成 `mute` 即可，不動 `MassExporterOutage` 也在用的 `absent_expr()`；要另外做的只有上面的 CLI 與護欄。

## 考慮過的替代方案

| 方案 | 為什麼不採用 |
|---|---|
| 整個叢集一鍵靜音 | 會蓋掉維護窗內的預期外事故 |
| 跟著 cordon 自動抑制的資料面子系統 | 要抑制的只剩一類告警，不值得一套常駐元件，也違反 [ADR-403](403-operator-native-integration-path.md)「不建 controller」 |
| 本平台主動偵測運維作業（輪詢 K8s 或 watch CR） | 違反 [ADR-403](403-operator-native-integration-path.md)；偵測不到就靜默失效，是 fail-open |
| 動態產生每個租戶的規則、自建 operator | [ADR-403](403-operator-native-integration-path.md) 已取消 |
| 為單實例建正式的服務等級（Service Tier）系統 | 過度；單實例能期待什麼，一行說明即可 |
| 機器呼叫的即時靜音入口 | 見〈不建機器呼叫的即時靜音入口〉 |
| 讓任務平面經 `PUT /api/v1/tenants/{id}` 寫 conf.d | 技術上安全（有 `X-DA-Base-Hash` 樂觀併發控制，預設的 `direct` 寫入模式沒有核可延遲，[ADR-301](301-tenant-api-writes-tenant-config-back-to-git.md)），但把一次性的運維事件寫進設定的唯一來源，而且同樣受身分對照問題所限 |

## 還沒做、各自的觸發條件

- **讓 exporter 缺席告警在維護期間可擋**：見〈暫緩的設計〉。
- **`MariaDBSemiSyncReplicasGone` 要不要在維護期間可擋**：只有一台 semi-sync replica 時，重啟那一台就會在維護期間叫人。觸發條件是第一個啟用 semi-sync 的客戶回報維護窗被叫醒。
- **把 Oracle、DB2 的單一 instance 掛掉降成 warning**：要先有該引擎的「選不出 primary」告警，否則降級後 primary 掛掉就沒有 critical 會叫人（Redis 由 `RedisMasterLinkDown` 與 `RedisClusterNotOk` 擔任這個角色）。觸發條件是該引擎有這條告警可用。
- **只靜音某一個叢集**（A 叢集維護、B／C／D 照常）：觸發條件是有租戶跨叢集部署、且需要逐叢集維護。
- **跟著 taint／cordon 自動宣告維護**：手動開旗標在大規模下會累人，但要先有「節點 ↔ 租戶」的對應。觸發條件是手動旗標真的成為負擔。
- **全 CRD 原生介面／operator**：維持 [ADR-403](403-operator-native-integration-path.md) 的 deferred。觸發條件是客戶 RFP 要 kubectl 原生介面。

## 相關

- [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) — sentinel 與 inhibit
- [ADR-401](401-multi-cluster-deployment.md) — 一個租戶跑在多個叢集
- [ADR-403](403-operator-native-integration-path.md) — 取消 operator；本 ADR 延續「不建 controller」
- [ADR-301](301-tenant-api-writes-tenant-config-back-to-git.md) — tenant-api 的寫入模式
- [ADR-105](105-custom-alert-engine.md) — 自訂告警編譯器
- [ADR-106](106-alerting-plane-self-liveness.md) — 告警平面自我存活
- [生命週期治理矩陣](../internal/monitoring-lifecycle-governance-matrix.md)
- [#870](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/870) — 暫緩的維護抑制設計
