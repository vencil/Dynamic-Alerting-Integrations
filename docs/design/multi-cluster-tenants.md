---
title: "多叢集同租戶規格"
tags: [architecture, federation, multi-cluster, alerting, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# 多叢集同租戶規格

> **Language / 語言：** **中文 (Current)** | [English](./multi-cluster-tenants.en.md)

> ← [返回主文件](../architecture-and-design.md)

同一個租戶跑在多個叢集時，規則、告警與檢查工具的細節：叢集身分怎麼寫、規則怎麼寫、存在判定、各 recipe 與各告警的逐叢集語意、已知的誤報與漏報。**決定了什麼、為什麼這樣選**在 [ADR-401](../adr/401-multi-cluster-deployment.md)。

節號與 ADR-401〈契約〉的項次相同：程式註解寫「ADR-401 §契約 第 6 點」時，決定在 ADR 的第 6 點，細節在本頁的 §6。第 2 點（叢集 ID），以及中央 Exporter 與邊緣 Prometheus 的決策，只在 ADR。

## 1. 叢集身分的來源

設定的寫法見[接上你自己的 Prometheus](../integration/byo-prometheus-integration.md#開始之前)；用 prometheus-operator 時見 [Prometheus Operator 整合](../integration/prometheus-operator-integration.md)。

external label 是 Prometheus 在資料離開它時加上的：送往 Alertmanager 的告警、`/federate`、remote write 都會帶。所以兩個叢集的序列或告警相遇的地方（中央 Prometheus、Alertmanager）看到的資料已經分得出叢集；只評估自己叢集的 Prometheus，序列上沒有這個 label，規則的分組自然等同逐租戶。

設上去之後會看到的變化：

- **升級順序不拘。** 規則在沒有 `da_cluster` 的序列上照樣運作，結果與不分叢集時相同；external label 設上去之後，離開那台 Prometheus 的資料才開始帶它。
- **告警在 Alertmanager 那一端多一個 label。** 設上 external label 之後，Alertmanager 把帶新 label 的告警視為另一條：新的立刻出現並通知一次，舊的那條要等到它過期才消失，中間兩條並存。
- **既有的 silence 仍然有效。** silence 以它列出的 label 比對，告警多一個 label 不影響。
- **在邊緣叢集本地看不到叢集。** 邊緣 Prometheus 的查詢、`ALERTS` 序列、告警 annotation 裡的 `$labels.da_cluster` 都是空的；值在資料到了 Alertmanager 或中央之後才有。

## 3. 閾值收成一份

閾值、維護狀態、租戶 metadata 的序列若是從別的叢集 federate 上來，身上也會帶 `da_cluster`；規則一律先以 `by(tenant)` 收成一份，再用 `on(tenant) group_left` 套到該租戶的每個叢集（`group_left` 表示右邊一條序列可以配左邊多條），所以帶不帶結果相同。

每個叢集各有一份 threshold-exporter 並 federate 到中央時，中央以 `by(tenant)` 把它們收成一份，取其中較大的值；內容不一致時，中央用的不是任何一個叢集自己的那組。

## 4. 規則的寫法

`check_cluster_identity.py`（pre-commit）讀規則的語法樹檢查決策第 4 點；刻意跨叢集看的規則，在規則正上方寫 `# da_cluster: tenant-wide <finding 種類> (<labels>) — <理由>` 宣告，例如 `TenantExporterReplicaDown`。

「該租戶所有實例加總」的規則（例如鎖等待、deadlock 次數）在每個叢集各自加總、各自比對閾值。

## 5. 告警上的叢集、去重與通知

**label 的值有兩種來源。** 規則算出來的告警若已經帶著 `da_cluster`（它讀的序列來自哪個叢集），就是那個值；沒有的，Prometheus 送出時補上自己的 external label，也就是「評估這條規則的那台 Prometheus 所在的叢集」。只讀 threshold-exporter 序列的告警（例如「租戶沒設定閾值」）帶的是後一種值：它講的是整個租戶，label 上的叢集只代表是哪一台算出來的。

**去重。** 兩條抑制規則怎麼配對見 [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md#嚴重度去重)；同一個 `metric_group` 的 warning 與 critical 叢集範圍不一致時的後果見 [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md#後果與已知限制)。`check_metric_group_pairs.py`（pre-commit）對規則包裡每個 `metric_group` 的 warning 與 critical 檢查叢集範圍是否相同，判定與 `check_cluster_identity.py` 是同一套；兩條都不帶是允許的，同一台 Prometheus 評估時它們送出去帶的是同一個值（或都沒有），照樣成對。

**通知。** 預設的分組、內建模板各自看得到什麼、把 `da_cluster` 加進 `group_by` 的寫法與兩項代價，見 [通知路由與收件者](../integration/notification-routing.md#一個租戶跑在多個叢集)。租戶自助告警（`Custom_*`）走另一條分組固定為 `[tenant, alertname]` 的路由，租戶的 `group_by` 對它們不適用。

預設不改成逐叢集分組的原因有兩個：

- 租戶的 route 帶不帶 `group_by`，看部署的 `_routing_defaults`、routing profile 與租戶自己的 `_routing` 合起來最後有沒有值（`da-tools init` 產生的 `_defaults.yaml` 有給）；最後沒有值的租戶（哪一層都沒給，或租戶把它寫成 `null` 或空列表蓋掉）才沿用根 route 的分組，所以改平台預設值只會影響到這一部分租戶，不是全部。
- 講整個租戶的告警，在幾台 Prometheus 評估同一批規則時會變成每台各一則（整合指南列的第一項代價）。

## 6. 逐叢集的存在判定

### 宣告的寫法

`_expected_exporters` 的完整規則（可用的種類、`種類@叢集` 與叢集 ID 的字元）見[宣告有哪些 exporter](tenant-reserved-keys.md#宣告有哪些-exporter)。與叢集有關的補充：叢集 ID 大小寫有別；`da_cluster` 的值含其他字元（例如 `/`、`:`）的叢集目前無法逐叢集宣告。

### 宣告的範例

租戶 `db-a` 的設定：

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

### 在哪裡評估

- **逐叢集的存在判定要在序列帶 `da_cluster` 的地方評估。** 也就是收了各叢集資料的中央 Prometheus；規則分層部署時告警規則本來就放在那裡。各叢集拿同一份租戶設定、各自評估告警規則的部署，本地序列沒有 `da_cluster`，`種類@叢集` 在那裡等同只寫種類：本地有這一種 exporter 就全部算存在，本地沒有時則對該種類每一個宣告的叢集各發一則，告警上的叢集是本地 Prometheus 看不到的那些。這種部署請只寫種類，各叢集用各自的租戶設定。邊緣 Prometheus 若在抓取 job 上自己寫了 `da_cluster`、又拿共用的租戶設定自行評估，情況更糟：本地序列只帶本地那個叢集，其他宣告的叢集即使全部健康也會一直告警。
- **沒有 `da_cluster` 的存在序列，對每個宣告的叢集都算存在。** 上一項的另一面：中央 Prometheus 若自己也直接抓租戶 exporter，那份本地序列會讓所有宣告的叢集都不告警。要逐叢集判定，就在那個抓取 job 上寫 `da_cluster`。

## 7. 上線檢查

- `da-tools federation-check edge` 讀實際那台 Prometheus 的設定，`external_labels.da_cluster` 沒有值時 `edge_cluster_identity` 這項檢查失敗。
- `da-tools byo-check prometheus` 的 `cluster_identity` 檢查同一件事；沒設、讀不到設定、對著 Thanos Querier 或 VictoriaMetrics 時各自的結果與結束碼，見 [CLI 參考](../cli-reference.md#byo-check)。
- `da-tools onboard --scrape-config` 分析既有的 `prometheus.yml` 時，沒有值會在 stderr 印出 WARN；`cluster_identity` 的三種判定見 [CLI 參考](../cli-reference.md#onboard)。
- 本 repo 自己的 Prometheus 設定由 `check_scrape_reachability.py` 檢查同一件事（`CLUSTER-IDENTITY`）。

## 租戶自助告警

以下是 `Custom_*` 的逐叢集語意；給租戶看的摘要在[租戶指南](../getting-started/for-tenants.md)。

- 除了 `absence`，每一種 recipe 都以（租戶、叢集）為單位計算與比對：取最大值的（`threshold`）用該叢集自己的值；加總的（`rate`）只加該叢集的序列；算比值的（`ratio`、`forecast` 的比值模式、`slo_burn_rate`）分子與分母都只用該叢集的；分位數（`p99_latency`）與趨勢預測（`forecast`）也各叢集各算。
- `slo_burn_rate` 的長窗、短窗與壞事件下限要在同一個叢集同時成立，一個叢集的長窗不會與另一個叢集的短窗湊成一則告警。
- 「等於某個代碼」的寫法（`op: "=="`）每個符合的叢集各發一則。
- 告警帶 `da_cluster`，值是那個叢集自己的；閾值與維護狀態仍是租戶一份（決策第 3 點）。
- 所以在收了多個叢集資料的 Prometheus 上，要兩個叢集相加才越過閾值的告警不觸發（兩個叢集各 40/s、閾值 50/s：不告警），被另一個叢集流量沖淡的比值照樣觸發（`east` 沒有錯誤、流量是 `west` 的一百倍，`west` 的錯誤率是 10%、閾值 5%：合算約 0.1%，逐叢集則 `west` 告警，值是 10%）。
- 在序列沒有 `da_cluster` 的單一 Prometheus 上，結果與不分叢集時相同。
- **`absence` recipe 維持「任一個叢集有就算有」。** recipe 沒有地方宣告指標該出現在哪些叢集，依決策第 6 點，沒宣告時在至少一個叢集出現就算存在。所以租戶的所有叢集都沒有這個指標時才告警；只有某個叢集缺、別的叢集還有時不告警。邊緣評估時，邊緣只錄製自己這個叢集有沒有樣本，由中央判定。這則告警講的是整個租戶，規則算出來時不帶叢集（送出時補上的是評估它的那台 Prometheus 的叢集，同 §5 開頭）。編譯出來的規則檔在這條規則正上方寫 `# da_cluster: tenant-wide by-drops-cluster (tenant) — …`，註明它是刻意跨叢集判定的。
- **自訂告警不能只針對某一個叢集。** recipe 的 `selectors` 與 `selectors_re` 不接受 `da_cluster`，這一條自訂告警在載入時被拒，租戶的其他自訂告警照常載入。原因是序列只有在各叢集資料相遇的地方才帶這個 label：同一份設定在中央 Prometheus 上會只看指定的叢集，在各叢集自己評估規則的部署上卻沒有任何序列符合，告警不會響，也沒有提示。

## 兩項 Kubernetes 檢查

「設了自訂 recipe 的磁碟告警卻沒有對應資料」（`CustomRecipeDiskInert`）以（租戶、叢集）為單位，「設了依版本區分的閾值卻沒有版本資料」（`VersionAwareThresholdInert`）以叢集為單位，兩者都不需要宣告叢集。各自在什麼情況下響、什麼情況下不響、怎麼修：

- `CustomRecipeDiskInert`：[磁碟與端點告警](../integration/infrastructure-and-endpoint-alerts.md#收到-customrecipediskinert-時)。租戶沒有 Pod 在跑的叢集不告警。
- `VersionAwareThresholdInert`：[版本感知閾值](../integration/version-aware-thresholds.md#for-platform-operators-ksm-allowlist-remediation)。它只看容器 CPU 的版本閾值；只設了 memory 版本閾值的租戶不在這條告警的範圍內。

### 誤報與漏報

這兩項檢查假設同一個叢集的兩種資料帶同一個 `da_cluster`。兩種資料指的是「有 Pod 在跑」與它要對照的那一種（磁碟資料、Pod label 資料）；它們經過同一台 Prometheus，所以要嘛都帶、要嘛都不帶。假設不成立時，結果可能是誤報，也可能是漏報。

- 誤報：一種帶 `da_cluster`、另一種不帶，或同一個叢集同時經由帶 label 的 federation 與不帶 label 的本地抓取進來、而對照的資料只在其中一條路徑上，告警會對其實正常的叢集響（不分叢集時不響）。
- 漏報：對照的資料以「另一個叢集」的身分進來時會替它消掉告警。例如叢集 A 的 Pod 資料不帶 label、也真的沒有 Pod label 資料，而叢集 B 的 Pod label 資料不帶 label，B 的資料就被當成 A 的。

這裡刻意不採用「沒有 `da_cluster` 的資料替每個叢集都算數」的寬鬆規則（exporter 缺席告警有這條）：那樣中央 Prometheus 自己抓的叢集有資料時，會遮住另一個真的缺資料的叢集。中央自己抓的叢集（不帶 label）與 federate 上來的叢集（帶 label）並存時，兩邊各自判定，結果正確。

## 刻意跨叢集的告警

- 「多個租戶的 exporter 同時缺席」的彙總告警（`MassExporterOutage`）以（租戶、種類）為單位計數，一個種類宣告了幾個叢集都算一組，規則算出的告警不帶 `da_cluster`（到 Alertmanager 時只帶評估它那台 Prometheus 的叢集），不會指出是哪個叢集大量缺席。
- 「同租戶還有健康的抓取目標、但其中一個掛了」的告警（`TenantExporterReplicaDown`）刻意維持跨叢集比對：只寫種類的租戶某個叢集整個掛掉時，只要那個叢集的抓取目標仍被發現、讀到 `up=0`，那是唯一的訊號。目標本身已經不在（例如 Service 被移除）時這條告警也不會響，而只寫種類的租戶因為另一個叢集有回應，exporter 缺席告警（`TenantExporterAbsent`）同樣不響：這種情形沒有任何訊號，要逐叢集宣告才有。
- 「租戶沒有可寫的 primary」的告警（`MariaDBNoPrimary`）逐叢集各發，但其中「這個租戶在別的叢集有沒有可寫節點」刻意跨叢集看：一組複寫橫跨兩個叢集（primary 在一邊、replica 在另一邊）時，只有 replica 的那個叢集不必告警。代價是兩個叢集各有一組獨立的複寫時，一個叢集失去 primary、而它還有 replica 的 IO thread 連著來源，另一個叢集的 primary 會讓它不告警。
- 分區擁有者的三條告警（`PartitionOwnerUnmatched`、`PartitionOwnerDatabaseUnseen`、`PartitionOwnerDatabaseAmbiguous`）刻意以整個租戶判定，理由見 [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)。

租戶自助告警的 `absence` recipe 也不分叢集，見〈租戶自助告警〉。

## da-tools 的分析與遷移

`diagnose`、`backtest`、`threshold-recommend` 逐叢集判定。`da-tools migrate` 照客戶原本的寫法保留分組、不補 `da_cluster`，點名 `tenant`、`instance`、`pod`、`namespace`、`node` 卻沒有 `da_cluster` 的 `by(...)`／`on(...)` 只在報告標出，要不要補由人判斷；遷移後的規則由 edge（或單一 Prometheus）載入。

## 測試

- 決策第 4 點：`tests/rulepacks/rule-pack-cluster-masking_test.yaml`（一個叢集健康、另一個故障時只對故障的叢集告警）、`tests/rulepacks/test_cluster_metamorphic.py`（每個規則包測試加上叢集 label 重跑）、`tests/dx/fixtures/custom_alerts_promtool/per_cluster.yaml`（每一種自助告警 recipe 在兩個叢集上的結果，含〈租戶自助告警〉列的情形）
- 決策第 5 點：`tests/alertmanager-inhibit/inhibit_semantics_test.go`（去重）、`tests/lint/test_check_metric_group_pairs.py`（同一個 `metric_group` 的叢集範圍一致）
- 決策第 6 點：`tests/rulepacks/rule-pack-liveness-per-cluster_test.yaml`、`components/threshold-exporter/app/pkg/config/expected_exporters_test.go`
- 決策第 7 點：`tests/ops/test_federation_check.py`、`tests/ops/test_byo_check.py`、`tests/ops/test_onboard_platform.py`、`tests/lint/test_check_scrape_reachability.py`
- 兩項 Kubernetes 檢查：帶 `da_cluster` 的情形在 `tests/rulepacks/rule-pack-kubernetes-sentinels-per-cluster_test.yaml`，單一 Prometheus 的情形在 `tests/rulepacks/rule-pack-kubernetes-sentinel_test.yaml` 的案例 F、F2

## 實作位置

- 規則的檢查（pre-commit）：`scripts/tools/lint/check_cluster_identity.py`、`scripts/tools/lint/check_metric_group_pairs.py`
- 存在判定的規則：`rule-packs/rule-pack-liveness.yaml`
- 自助告警的編譯：`components/threshold-exporter/app/pkg/config/custom_alert_compile.go`
- 上線檢查：§7 列的工具
