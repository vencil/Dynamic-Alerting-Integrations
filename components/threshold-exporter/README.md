# Threshold Exporter (v2.9.0)

<!-- 標題版號 = 最後 released tag。Release wrap 切各線 tag 時，本標題 + §Deploy 的 helm --version 跟著批次同步 bump。 -->

> 把告警閾值寫成 YAML、SHA-256 熱重載的多租戶 Prometheus exporter——**改一個數字即生效，不碰 Prometheus rule**（用 chart 部署時是一次滾動重啟）。

**先跑起來？** → **[QUICKSTART.md](QUICKSTART.md)**（build + 跑，≤5 分鐘看到 YAML 閾值變 live metric）。本篇 README 是配置與營運的**參考手冊**。

> **這份文件給誰？** 給操作 exporter、撰寫平台／領域 `_defaults.yaml` 與 recipe 的 **Platform Engineer** 與 **Domain Expert**。
> 你是 **Tenant**（只想調自己租戶的閾值或加告警）→ 直接走 **[Tenant 入門](../../docs/getting-started/for-tenants.md)** 用 portal 自助，通常不必碰這份參考。
> 不確定角色？→ **[選擇你的角色](../../docs/index.md)**。

**相關文件：** [Helm chart](../../helm/threshold-exporter/) · [架構與設計](../../docs/architecture-and-design.md) · [遷移指南](../../docs/migration-guide.md) · [Rule Packs](../../rule-packs/README.md) · [版本歷程 CHANGELOG](../../CHANGELOG.md)

---

## 目錄

1. [這是什麼](#1-這是什麼) — 一分鐘理解輸入 / 輸出 / 邊界
2. [核心能力](#2-核心能力) — 六項能力速覽
3. [營運參考](#3-營運參考) — endpoints / 旗標 / metrics / exit codes
4. [配置參考](#4-配置參考) — 檔案規則 / 繼承 / 閾值語法 / 自訂告警
5. [配套 CLI](#5-配套-cli) — da-guard / da-parser
6. [部署](#6-部署) — Helm + 熱重載模型
7. [開發](#7-開發) — build / test / 驗證

---

## 1. 這是什麼

把 `conf.d/` 裡的 YAML 配置轉成 Prometheus 閾值 metrics 的 **config-driven exporter**。平台團隊只維護一套告警 rule，各租戶的閾值由 YAML 決定——改 YAML、exporter 載入新設定（Helm chart 部署時以 rolling restart 換上，見 [§6](#6-部署)），**不重啟 Prometheus、不改 rule**。

| | |
|---|---|
| **輸入** | `conf.d/` 下的 `*.yaml` / `*.yml`（副檔名不分大小寫；`.` 開頭的檔與目錄略過）——單檔扁平 _或_ `<domain>/<region>/<tenant>.yaml` 階層；由 K8s ConfigMap volume 在 runtime 注入 |
| **輸出** | Prometheus gauge `user_threshold{tenant, component, metric, severity, …}` + 數個營運狀態 gauge + 一組 reload 觀測 metrics |
| **解決的問題** | 千租戶場景下，避免「改一個閾值要動 PromQL recording rule + 重啟 Prometheus」 |
| **不做的事** | 不執行 PromQL（只輸出 threshold gauge）· 不做告警路由（交給 Alertmanager）· 不持久化（無狀態，ConfigMap 是唯一真實來源） |

> 9 個核心設計概念（Severity Dedup / Sentinel Alert / 四層路由 / Dual-Perspective / Tenant API …）見 [架構與設計 §設計概念總覽](../../docs/architecture-and-design.md#設計概念總覽)。本 README 只負責營運層的 quick-reference。

---

## 2. 核心能力

| 能力 | 一句話 |
|------|--------|
| **Config-driven 閾值** | YAML 數字直接變 `user_threshold` metric；三態（自訂值 / 套預設 / 停用；適用條件見 [§4.3](#43-三態--嚴重度)）+ 嚴重度後綴 |
| **四層繼承** | 平台 → domain → region → tenant 逐層 deep-merge，租戶只寫差異 |
| **熱重載** | SHA-256 內容比對 + debounce；掛載目錄的內容就地變更後幾十秒內自動套用，不重啟 Pod（chart 部署時設定變更是 rolling restart，見 [§6](#6-部署)） |
| **維度標籤** | 同一 metric 依 label（精確或 regex）設不同閾值，無爆增 series |
| **自訂告警** | 租戶用平台 recipe 宣告自己的告警，**完全不寫 PromQL**（見 [§4.5](#45-自訂告警-_custom_alerts)） |
| **Cardinality Guard** | 每租戶 metric 數上限 + 確定性截斷，並用 gauge 把超限量曝露出來 |

> **版本歷程** 一律見 [CHANGELOG](../../CHANGELOG.md)（本 README 不重複維護「What's New」清單，避免過時）；升級風險點見 [遷移指南](../../docs/migration-guide.md)。

---

## 3. 營運參考

### 3.1 Endpoints

| Path | Method | 用途 |
|------|--------|------|
| `/metrics` | GET | Prometheus scrape（Go runtime metrics + 本 exporter 自訂 collector + promhttp handler 自身的錯誤計數）。gather 失敗（例如兩個 key 產生同一條 series）時整次回 500、`up` 歸 0（`ThresholdExporterDown` 會 fire）；成因看 exporter log 裡 `error gathering metrics:` 那一行（#2032） |
| `/health` | GET | Liveness probe（process 起來即 200） |
| `/ready` | GET | Readiness probe（config 載入完成才回 200，否則 503） |
| `/api/v1/config` | GET | Resolved config + 租戶清單（debug；支援 `?at=<RFC3339>` 模擬未來時間點；`at` 不是 RFC 3339 時間、空值、出現兩次或帶了別的參數回 400 `text/plain`） |
| `/api/v1/tenants/simulate` | POST | Ephemeral 合併預覽——帶 base64 的 tenant YAML + defaults chain，回傳 `merged_hash` + 完整 inheritance 預覽。**不寫 disk、不改 manager 狀態**。exporter 載入時會整份丟棄的 payload（租戶檔、或 chain 根層 L0 `_defaults.yaml` 過不了 exporter 自己的完整解析，例如 `defaults` 值是字串）回 **400**，`{error}` 點名是 `tenant_yaml` 還是 `defaults_chain_yaml[0]`（[#1981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1981)），錯誤最多列 10 條再附總數；租戶檔或 L0 會被整份丟棄時，即使 `tenant_id` 不在檔內也優先回 400 而非 404。L1 以下的 chain 檔值的型別寬鬆，與 exporter 相同；但 L1 以下出現 YAML 語法錯誤時 simulate 仍回 400（exporter 只丟該層），追蹤於 [#2296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2296)。請求本文經 `pkg/strictjson` 判讀（與 tenant-api 共用）：同名鍵出現兩次、不認得或只差大小寫的鍵、JSON 值之後還有資料，回 400 並點名路徑（[#4714](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4714)）；不是 UTF-8 的位元組與沒有成對的代理跳脫也回 400（[#4722](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4722)） |

路由與它接受的 query 都宣告在同一張表（`app/routes.go`）。`/api/v1/*` 兩條路由的 query 經 `pkg/strictquery` 判讀（與 tenant-api 共用）：無法解析、同名參數出現兩次、路由沒宣告的參數（含只差大小寫），在 handler 寫出任何東西之前就回 400 `text/plain` 並點名；`/simulate` 不接受任何參數。這兩條路由在表上的方法之外回 405 並帶 `Allow`（`GET` 也接受 `HEAD`；`/simulate` 的 405 不再是 `{error}` JSON）。`/metrics`、`/health`、`/ready` 不讀 query，也不判 query 或方法（任何方法都照常回應；[#4769](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4769)）。

### 3.2 旗標 / 環境變數

| 旗標 | 環境變數 | 預設 | 說明 |
|------|---------|------|------|
| `-config-dir` | `CONFIG_DIR` | (auto) | conf.d 目錄路徑（**優先**，推薦） |
| `-config-decode-dir` | `CONFIG_DECODE_DIR` | (auto) | 未設＝不解碼（「auto」在這一列只表示預設值為空）。`-config-dir` 是**路徑編碼的 ConfigMap 掛載**時（`make configmap-assemble` 或 `da-tools init --deploy kustomize` 從帶子目錄的 conf.d 組出，key 以 `..` 代表 `/`、帶 `.da-confd-encoding` 標記）：每次 walk 前把它解碼成這個目錄裡的真實目錄樹再載入（目錄須為空或由解碼器建立、不可是 symlink）。沒有標記的掛載原樣複製。chart 值 `thresholdConfig.pathEncoded`。未設時遇到帶標記的掛載一律拒絕、保留上一份設定（[#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)）。watch 路徑上解碼失敗計 `da_config_scan_failures_total{reason="mount_decode"}`、未設卻遇到帶標記的掛載計 `reason="encoded_mount"`（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)） |
| `-config` | `CONFIG_PATH` | (auto) | 單檔 legacy 模式 |
| `-listen` | `LISTEN_ADDR` | `:8080` | HTTP listen address |
| `-reload-interval` | — | `30s` | 熱重載 watch tick 間隔 |
| `-scan-debounce` | — | `300ms` | 變更 burst 的合併窗口（設 `0` 停用、回同步行為） |
| `-free-os-mem-after-reload` | — | `false` | 每次 reload 後主動把閒置 heap 還給 OS（持續高頻 reload 才需要；代價是每次多一次 GC） |
| `-own-shards` | — | (auto) | 只給 chart 的 shard-owner init container 用：把 `-own-shards-as` 指的 ReplicaSet 加為這些 ConfigMap（空白分隔）的擁有者、把結果寫進 `-shard-owner-status`，然後以 0 結束，不啟動 exporter |
| `-own-shards-as` | — | (auto) | 配合 `-own-shards`：要加為擁有者的 ReplicaSet 名稱 |
| `-shard-owner-status` | — | (auto) | 未設＝不送這個 gauge。shard-owner init container 的狀態檔；設了就在啟動時讀一次、送出 `da_shard_owner_unowned_shards`（chart 開了 `shardOwner` 時自動帶上） |
| — | `OPERATOR_CRD_SOURCE` | — | 非空時，`threshold_exporter_config_info` 的 `config_source` 標為 `operator`（設定目錄有 `.git-revision` 時仍是 `git-sync`）；只影響這個 label。repo 內的 chart 不設它 |

> 這張表與 §3.1 由 `app/ops_readme_parity_test.go` 對原始碼比對：路徑、旗標、環境變數兩向一致，旗標預設值相同，環境變數與旗標的配對相同。`GOMEMLIMIT` 由 Go runtime 套用、不列在這裡，見 [deployment-sizing](../../docs/integration/deployment-sizing.md)。
>
> **自動偵測序**：`CONFIG_DIR` → `-config-dir` → `CONFIG_PATH` → `-config` → `/etc/threshold-exporter/conf.d/`（目錄存在時）→ `/etc/threshold-exporter/config.yaml`。

### 3.3 Metrics

**閾值域**（Prometheus 告警 rule 直接消費；label set 隨配置動態變化）：

| Metric | Type | 用途 |
|--------|------|------|
| `user_threshold` | Gauge | resolved 閾值（labels: tenant / component / metric / severity + 維度 labels；自訂告警為 `component="custom"`） |
| `user_state_filter` | Gauge | 狀態型告警 filter 旗標（label: tenant / filter / severity） |
| `user_silent_mode` | Gauge | silent mode 生效中（告警仍進 TSDB，只抑制通知；label: tenant / target_severity） |
| `user_severity_dedup` | Gauge | 租戶開著 severity dedup（critical 觸發時抑制同租戶、同 `metric_group`、同叢集的 warning 通知）；只送 `mode="enable"`，設 `disable` 的租戶沒有序列（label: tenant / mode）。抑制本身是 route generator 產生的兩條 inhibit rule（告警帶 `da_cluster` 與不帶各一條），不讀這個指標 |
| `user_slo_objective` | Gauge | 租戶在 `slo_burn_rate` 自訂告警宣告的 SLO 目標百分比；`objective: "disable"` 不發（labels: tenant / recipe_id；ADR-105 §11） |
| `tenant_metadata_info` | Gauge | 租戶 `_metadata` 的資訊指標，值恆 1（labels: tenant / runbook_url / owner / tier）；Rule Pack 不 join 它，告警的 annotation 以固定的查詢樣板讀出（#3483） |
| `tenant_expected_exporter` | Gauge | per-tenant exporter liveness 期望，值恆 1（labels: tenant / pack；逐叢集的條目 `kind@cluster` 多一個 `expected_cluster`，只寫 kind 的條目沒有這個 label；**僅對在 `_expected_exporters` 宣告 exporter kind 的租戶 emit**，每個條目一條）。`TenantExporterAbsent` anti-join 的左手邊（#869、#4097） |
| `da_partition_owner` | Gauge | 共用資料庫的分區歸屬，值恆 1（labels: tenant（資料庫擁有者）/ db_name / tablespace / partition_tenant；**僅對在 `_partition_owners` 宣告分區、且整個值都被讀取的擁有者 emit**，每個條目一條）。Oracle、DB2 tablespace 規則以 `on(tenant, db_name, tablespace)` join 它，把該資料庫每台 instance 的序列移給 `partition_tenant`（#4391、#4581、[ADR-110](../../docs/adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)） |
| `user_threshold_unset` | Gauge | 平台不出貨值、對該租戶沒有送出任何門檻值、租戶也沒寫 `disable` 的閾值 key，值恆 1（labels: tenant / pack / key；這些鍵由內建層以 off 值宣告，租戶寫值即生效，不必平台先宣告，#4163）。**只對 state filter `unset_thresholds` 開著的租戶輸出**（出貨預設關閉；平台設 `default_state: enable` 全開，租戶寫 `_state_unset_thresholds: enable\|disable` 自選）。各 rule pack 的 `<Pack>ThresholdNotConfigured`（info，例如 `RedisThresholdNotConfigured`）讀它（#1200 D-A A3、#1175） |
| `da_config_event` | Gauge | timed config 失效事件（silent / maintenance 自動解除；labels: tenant / event / reason / target_severity / metric_key；`metric_key` 只在 `event="threshold_expired"` 填該閾值的 key，其他事件為空字串；同租戶兩個過期 key 由它區分，不再靠 reason 文字，#2031） |
| `da_custom_alert_parse_errors` | Gauge | 每租戶被丟棄的 `_custom_alerts` 數（fail-loud；0 = 全數有效；送出的 series 與清單中較前面一項相同的項目也丟棄並計入，[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)；label: tenant） |
| `da_tenant_metrics_over_limit` | Gauge | 每租戶超出 cardinality 上限的量（`max(0, 產出數 − 上限)`；持續超限就持續報該值；label: tenant） |
| `da_config_deprecated_keys` | Gauge | 每租戶設定裡仍在用的舊 key 拼法數（#1231 改名過渡期；只供觀察遷移進度，沒有告警；label: tenant） |

**營運域**（觀測 exporter 自身的熱重載健康）：

| Metric | Type | 用途 |
|--------|------|------|
| `threshold_exporter_config_info{config_source,git_commit}` | Gauge | 設定來源與 git revision，值恆 1（GitOps drift 觀察用） |
| `da_config_reload_trigger_total{reason}` | Counter | 就地重載時判為有變更的租戶數，每個租戶加 1，reason: `source` / `defaults` / `new` / `delete`；程序載入過 `_defaults.yaml` 之後才累計，啟動時的載入不計 |
| `da_config_scan_failures_total{reason}` | Counter | watch 路徑掃描失敗次數（[#2452](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2452)），reason 為封閉集合：`duplicate_tenant`（同一租戶 id 在兩個檔宣告；有無 `_defaults.yaml` 兩種目錄模式都會）/ `walk_error`（設定目錄不存在或不是目錄）/ `root_unreadable`（設定目錄存在但列不出內容，例如權限不足；[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)）/ `empty_tree`（掃描結果沒有任何可用的設定檔：全被刪除或全讀不到；#2592）/ `mount_decode`（`-config-decode-dir` 把路徑編碼的 ConfigMap 掛載解碼失敗：key 不合編碼、key 不是一般檔、解碼目錄不是解碼器建立的、寫入被拒；掛載點本身不存在或不是目錄仍計 `walk_error`、列不出內容仍計 `root_unreadable`，與不解碼時相同；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）/ `encoded_mount`（沒開 `-config-decode-dir` 卻遇到帶編碼標記的掛載：chart 的 `thresholdConfig.pathEncoded` 與掛上的 ConfigMap 不一致；#4477），全部從 0 起（#4477 之前後兩種都計在 `walk_error`）。失敗時不套用任何變更、上一列的 reload 計數不動（#2592 前，後兩種情況在階層模式會把每個租戶都計成 `delete`）、`/ready` 仍 200；持續失敗每 tick 加 1，失敗出現前已排定、尚未執行的 debounced reload 再各加 1。告警 `ConfigScanFailing`：有掃描失敗，且 `da_config_last_scan_complete_unixtime_seconds` 已超過 5 分鐘沒更新（設定已超過 5 分鐘無法掃描） |
| `da_config_unreadable_files{reason}` | Gauge | 最近一次掃描因為讀不到而略過的設定檔／子目錄數（[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)），reason 為封閉集合：`stat_error`（stat 失敗，例如懸空的 symlink）/ `read_error`（讀檔失敗，例如權限不足）/ `walk_error`（根目錄以下的子目錄列不出內容，一個目錄計 1）/ `special_file`（不是一般檔：FIFO、socket、裝置檔，或指向它們的 symlink；一律不開不讀，[#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939)），全部從 0 起。被略過的檔裡的租戶不會出現在 `/metrics`，其他租戶照常 reload；每次完成的掃描都重設，修好後回 0。掃描本身失敗（設定目錄不見或不是目錄）時保留上一輪的值，那時 `ConfigScanFailing` 會響（`reason="walk_error"`）。根目錄本身列不出內容不在此計，而是掃描失敗（上一列的 `root_unreadable`）。告警 `ConfigFilesUnreadable`（critical：讀不到的檔讓其中的租戶整個從 `/metrics` 消失、所有閾值告警停止，子目錄讀不到時底下全部租戶一起消失）：`> 0` 持續 10 分鐘。⚠️ 限制（[#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)）：已成功讀取過的檔（前次結果可沿用；例外是掃描標為解析失敗的租戶檔，每次掃描都重讀，不受此限；`_` 開頭的保留檔如 `_defaults.yaml` 不在掃描時解析，即使內容解析失敗仍受此限），之後只改權限（chmod／chown，內容、mtime、大小都沒動）時，只要那次掃描距該檔 mtime 已超過 2 秒保護窗（看的是掃描當下距 mtime 多久，與 chmod 何時發生無關；預設每 30 秒掃一次，實務上幾乎都超過），掃描就沿用前次結果不重讀——不計入、不印 `cannot read`、租戶照常服務，直到 mtime 或大小改變，或重啟時的冷掃描讀不到它（`da_config_defaults_unusable{reason="unreadable"}` 同）；先前就讀不到而被略過的檔，修好權限後下一次掃描即會讀到 |
| `da_config_defaults_unusable{reason}` | Gauge | 目前這份設定無法使用的 `_defaults.yaml` 檔數（兩種副檔名、任何層級；[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)），reason：`parse_failure`（解析失敗，整組 defaults 被丟掉，ADR-201）/ `unreadable`（stat 或讀檔失敗，或不是一般檔），兩者從 0 起。根目錄那份無法使用時，所有租戶從它繼承的閾值都消失（對應的 `user_threshold` series 不見）。整個子目錄列不出內容（`walk_error`）時，裡面的 `_defaults.yaml` 不計入這裡（掃描看不到它），該目錄下的租戶整批消失由 `da_config_unreadable_files{reason="walk_error"}` 與 `ConfigFilesUnreadable`（critical）兜底。與只在 reload 讀到壞檔那一刻才增加的 `da_config_parse_failure_total` 不同，這個值在檔案修好前一直維持，修好後回 0：`parse_failure` 在每次目錄模式的 config commit 重設；`unreadable` 在每次完成的掃描重設（讀不到的檔不算變更偵測的輸入，刪掉或新增它都不會觸發 commit），掃描本身失敗時保留上一輪的值。告警 `ConfigDefaultsUnusable`（critical）：`> 0` 持續 10 分鐘，檔案壞多久就響多久 |
| `da_config_platform_files_unusable` | Gauge | 目前這份設定解析不了的根目錄平台檔數（`_defaults.yaml` 以外的根目錄 `_*.yaml`，如 `_profiles.yaml`，兩種副檔名；[#4415](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4415)）。這類檔都可以放 `profiles:` 與 `tenants:`，壞掉時整份內容被丟掉：選用其中 profile 的租戶失去 profile 給的閾值，`tenants:` 條目不套用。子目錄裡的 `_*.yaml` 本來就不合併，不計入；`_defaults.yaml` 計在 `da_config_defaults_unusable`；讀不到的檔計在 `da_config_unreadable_files`。每次目錄模式的 config commit 重設，檔案壞多久就維持多久，修好後回 0，從 0 起。告警 `ConfigPlatformFilesUnusable`（critical）：`> 0` 持續 10 分鐘 |
| `da_config_last_reload_successful` | Gauge | 最後一次設定載入或重載是否成功（[#4414](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4414)），三種模式都有：提交了設定、或來源與已提交的相同時為 1；失敗時為 0——單檔模式是檔案讀不到或解析不了，目錄模式是整棵樹掃描失敗或重載回傳錯誤（如樹被清空、同一租戶宣告兩次；掃描失敗的原因由 `ConfigScanFailing` 指名）。為 0 時 exporter 照送最後一份正確的設定，`/metrics` 看起來正常、改動卻都沒生效。每次嘗試都重設，失敗多久維持多久，重載成功或來源改回已提交的內容後回 1。目錄樹裡個別檔案解析不了時其餘照常重載，不算失敗（看 `da_config_defaults_unusable`／`da_config_platform_files_unusable`／`da_config_unreadable_files`）。第一次載入失敗時 exporter 直接結束，所以第一次 scrape 起就是 1。告警 `ConfigReloadFailing`（warning）：`== 0` 持續 10 分鐘 |
| `da_shard_owner_unowned_shards{replicaset}` | Gauge | 只在 chart 開了 `shardOwner`（預設開、且有切片清單）時送出（`-shard-owner-status`）：shard-owner init container 沒能把本 pod 的 ReplicaSet（label `replicaset`）掛上擁有者的切片數，啟動時讀一次（[ADR-207](../../docs/adr/207-configuration-split-into-immutable-configmaps.md) §決策 第 7 點）。0 表示全部掛上；-1（`replicaset` 為空）表示讀不到 init container 的狀態檔。同一個 ReplicaSet 只要有一個 pod 為 0 就代表都掛上了。告警 `ConfigShardsNotOwned`（warning）：同一 ReplicaSet 沒有任何 pod 為 0 持續 1 分鐘 |
| `da_config_values_not_served{reason}` | Gauge | 目前這份設定裡，`/metrics` 沒有照寫的值送出的閾值值數（[#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065)），reason：`value_unparsed`（租戶的值不是 exporter 讀得懂的數字，改送平台預設值）/ `value_unparsed_dropped`（同上，但 key 是 `_critical`、維度 key 或 `optional_overrides:` 宣告的 key，沒有預設值可退，該 series 不送）/ `window_invalid`（排程覆寫的 `window:` 不是 UTC `HH:MM-HH:MM`、或起訖相同，該時段永遠不生效）/ `value_rejected`（子目錄 `_defaults.yaml` 的值不是閾值形狀，且正是該租戶顯示的值，租戶沿用較淺層的值）/ `spelling_duplicate`（勝出那一層的同一個 mapping 把一個閾值寫成兩種拼法——維度 key 的 label 順序或引號不同、或 #1231 新舊兩名——只送其中一種，計另一種；[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)），五者從 0 起，一律以（租戶, key）計、只計閾值 key。判定取自 resolver 與 build 自己的記錄，與 `da-guard effective` 的 `not_served`、`da-guard` 的 `value_not_served` 同源；`/metrics` 送出的值不因此改變。每次 config commit（Load 與每次 reload）重設，修好後回 0；WARN log 點名租戶、key 與 reason（不點名檔案，來源檔用 `da-guard effective` 查），**只在集合變化時印一次**。⚠️ **沒有出貨任何 PrometheusRule**，`> 0 for 10m` 是合理起點 |
| `da_config_reload_duration_seconds` | Histogram | 完整 reload 耗時（scan + parse + merge + commit） |
| `da_config_scan_duration_seconds` | Histogram | 目錄掃描耗時 |
| `da_config_initial_load_duration_seconds` | Gauge | 啟動時那一次載入的秒數；只在載入成功時設一次，之後的 reload 不動它。HTTP server 在載入完成後才啟動，startupProbe 的上限要大於這個值（[#2153](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2153)） |
| `da_config_max_tenants_per_file` | Gauge | 所有檔案中，單一檔案 `tenants:` 宣告的租戶數最大值；整棵樹一個值、無檔名 label；解析失敗的檔不計；每次 config commit 重設（#2153） |
| `da_config_max_mapping_keys` | Gauge | 所有檔案中，單一 mapping（`defaults`／`state_filters`／`tenants`／單一租戶覆寫／`profiles`／單一 profile）鍵數最大值。YAML 解碼對 mapping 的鍵兩兩比對，成本隨鍵數平方成長。只計 exporter 解碼進設定的 mapping（未知 key、巢狀 `_` 檔、被檔案擺放規則剝掉的區塊、解析失敗的檔不計）；每次 config commit 重設（#2153） |
| `da_config_metadata_string_form` | Gauge | 目前這份設定裡，`tenants:`／`profiles:` 底下把 `_metadata` 寫成字串而不是 mapping 的項目數（[#2859](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2859)）。自 [#3638](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3638) 起 exporter 不讀字串寫法：該項目的每個 metadata 欄位都是空的；conf.d schema lint 會失敗；tenant-api 拒收寫入內容裡**目標租戶自己段落**的字串寫法。profile 或根目錄平台檔裡被計數的非空字串項目，會讓繼承它的租戶標籤讀不到（空字串 `_metadata: ""` 也被計數，但讀成沒有 metadata，不算讀不到）：tenant-api 把這些租戶當成標籤未知，有範圍限制的讀者看不到它們，也只有平台管理者能寫，直到該項目改寫成 mapping。逐檔計數（同一項目寫在兩個檔各算一次），解析失敗的檔不計；每次 config commit 重設，全部改成 mapping 後回 0；WARN log 在每次 commit 點名項目。沒有出貨 PrometheusRule |
| `da_config_profile_routing_keys` | Gauge | 目前這份設定裡，閾值 profile（`profiles:`）寫了路由層鍵（`_severity_dedup`，以及所有以 `_routing` 開頭的鍵）的數量，逐（檔案、profile、鍵）計數；exporter 不把這些鍵補進任何租戶。原因與該寫在哪裡見 [`routing_in_unread_location`](../../docs/cli-reference.md#guard)（[#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)）。每次 config commit 重設，profile 不再寫這些鍵後回 0；ERROR log 在每次 commit 點名檔案、profile 與鍵。沒有出貨 PrometheusRule，`> 0 for 10m` 是合理起點 |
| `da_config_builtin_defaults_info{digest}` | Gauge | 這個 exporter 編譯進去的內建預設值表（平台出貨即啟用的閾值與平台值，[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)），值恆 1；`digest` 是表的摘要（SHA-256 前 12 碼，與 `da-guard effective` 的 `builtin_defaults.digest` 相同）。tenant-api 以 `tenant_api_builtin_defaults_info` 送自己的。平台規則包帶它生成時那份登錄表的摘要，摘要不同、或 exporter 沒有送這一列（內建層之前的版本）持續 30 分鐘時觸發 `BuiltinDefaultsDigestMismatch`（[#3831](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3831)）。⚠️ 這條告警只隨平台規則包出貨，threshold-exporter chart 不出貨規則包 |
| `da_config_builtin_default_state{key,state}` | Gauge | 內建表裡每個鍵在目前這份設定裡的處理，不帶租戶標籤（[#3831](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3831)）。每個鍵四條，目前的狀態為 1、其餘為 0。`state`：`builtin`（根層 `_defaults.yaml` 沒給值，由內建層給平台值）、`overridden`（根層 `defaults:` 給了數字，每個租戶繼承它）、`opted_out`（根層寫 `"disable"`，每個租戶繼承）、`withheld`（根層 `_defaults.yaml` 讀不了，內建層撤掉，這個鍵在根層沒有值；`ConfigDefaultsUnusable` 會響）。子目錄 `_defaults.yaml` 或租戶檔仍可在根層之下覆寫或關掉它，逐租戶的來源看 `da-guard effective`。每次 config commit 重設，第一次 commit 前沒有序列。沒有出貨 PrometheusRule |
| `da_config_debounce_batch_size` | Histogram | 每次 fire 吸收的 trigger 數（debounce 健康指標） |
| `da_config_parse_failure_total{file_basename}` | Counter | YAML parse 失敗次數（定位壞檔）。租戶檔：**每次掃描計一次**（#1957 起由 walker 計、平面層不重計）；注意 watch 偵測到變更的那個 tick 會掃兩次（detectChange＋reload），所以「每次掃描」≠「每次 reload」。壞掉的 defaults 檔：平面層計一次，**另外每個受影響租戶再計一次**（刻意的，計數即影響範圍；例如根目錄 `_defaults.yaml` 壞、底下 3 個租戶，一次冷載計 4） |
| `da_config_parse_refused_total{file_basename,kind}` | Counter | 上一列的解析失敗中，原因是 `da-guard parse-tree` 判為讀不了的那些（封閉清單的每一種，語法錯誤與重複鍵也算；parse-tree 讀得了、只是 exporter 型別解碼失敗的只計上一列），帶 `kind`（parse-tree 的封閉清單，例如 `multiple_documents`、`tag_not_allowed`、`non_specific_tag`、`bom_not_at_start`、`null_key`、`syntax_error`；[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)，[ADR-203](../../docs/adr/203-conf-d-is-parsed-once.md) §2）。計數單位與 `da_config_parse_failure_total` 相同，每次加一時那一支也加一；`kind` 另開一支 counter，好讓既有告警仍以 `file_basename` 單一標籤讀那一支。修法：改正該檔，`da-guard --config-dir <dir>` 會以 exit 3 點名 |
| `da_config_defaults_change_noop_total` | Counter | 純 cosmetic 的 `_defaults` 變更（註解 / 排序，無實質影響） |
| `da_config_defaults_shadowed_total` | Counter | `_defaults` 變更被租戶 override 擋下的數量 |
| `da_config_blast_radius_tenants_affected{reason,scope,effect}` | Histogram | 每次 tick 受影響租戶的分佈 |
| `da_config_last_scan_complete_unixtime_seconds` | Gauge | 上次掃描完成時間（`time() − 此值` = 卡住偵測） |
| `da_config_last_reload_complete_unixtime_seconds` | Gauge | 上次 reload 完成時間 |
| `da_config_info{config_hash}` | Gauge | 目前服務的那一版設定，值恆 1，`config_hash` 是它的身分：目錄模式是 conf.d walk 的身分（每個留下的檔一筆：根相對路徑與 SHA-256，所以改名也是另一版），與 `da-guard parse-tree` 及每份 da-guard 文件的 `config_hash` 同一個值；單檔模式是該檔位元組的 SHA-256。每次安裝設定時換掉，因 parse 失敗而略過檔案的 reload 也會換（略過的檔看 `da_config_parse_failure_total`）；第一次安裝前沒有這條 series。要確認 Pod 服務的是不是你寫的那棵樹，拿這個標籤比 `da-guard parse-tree --config-dir <那棵樹>` 的 `config_hash`（[#2069](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2069)） |
| `da_config_valid_until_unixtime_seconds` | Gauge | 已提交設定的下一個閾值 `expires:`（0 = 沒有）；過了這一刻 5 分鐘仍未重新合併時告警 `ConfigExpiryRebuildOverdue`（[#4263](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4263)） |
| `da_config_free_os_memory_total` | Counter | 主動還記憶體給 OS 的次數（未開 `-free-os-mem-after-reload` 時恆 0） |
| `da_config_subtree_undeliverable_tenants` | Gauge | 繼承了「只存在於子目錄 `_defaults.yaml`」之 key 的租戶數。`/effective` 會列出該 key 的值，但 collector 不會為它產生 `user_threshold`——collector 只走內建層（threshold registry 的每個 key）、conf.d **根目錄** `_defaults.yaml` 與宣告面（`optional_overrides:`），巢狀 `_defaults.yaml` 都不餵——所以該租戶在這個 key 上的告警永遠不會觸發；租戶的其他 key 照常送出。修法：把 key 宣告在根目錄 `_defaults.yaml` 或 `optional_overrides:`（registry 的 key 由內建層宣告，不計入本 gauge）；子目錄寫的 `<base>_critical` 另需基底在根目錄 `defaults:` 有值或由內建層給值（registry 的基底一律算有值，包括 off）才送（基底只在 `optional_overrides:` 宣告、或根目錄與內建層都沒有基底時也計入本 gauge，[#3378](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3378)）；`_` 開頭的 key 不是閾值，在任何一層都不產生閾值列，子目錄也不往下帶，不計入本 gauge。exporter 不交付子目錄範圍的 key，改在驗證時拒收（[#1976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1976)）：同一份判定中的閾值 key 在 merge 前由 `da-guard` 以 [`subtree_default_undeliverable`](../../docs/cli-reference.md#guard) error 報出（exit 1），`da-guard served-values` 把它列進 `unserved`；本 gauge 與 ERROR log 涵蓋沒經過 da-guard 就送到 exporter 的樹，計入的租戶與 da-guard 這個 finding 報的是**同一份**（[#3379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3379)）：保留鍵與 `_silent_*`、`_state_*` 等鍵由 `subtree_default_reserved_key` 報（[#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388)），`_routing`／`_routing_*` 交 route generator 判（da-guard 自 [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) 起列為未判定、exit 4），兩者都不計入；子目錄把根目錄沒有值可送的 key（根目錄 `defaults:` 與 `optional_overrides:` 都沒宣告；`<base>_critical` 則是根目錄 `defaults:` 對基底與它本身都沒給值）在每個時段都關掉（`disable`）時，`/metrics` 與根目錄有值後再關掉相同，也不計入，改印一行 WARN（`conf.d subtree default disables an undeclared key`），提醒 key 可能拼錯；這行 WARN 與下述 ERROR 一樣，只在集合變化時印。每次 config commit 重設；ERROR log 點名租戶、來源檔與 key，**只在受影響集合「變化」時印一次**（含冷啟動、以及歸零後再度發生）。⚠️ **沒有出貨任何 PrometheusRule**，`> 0 for 10m` 是合理起點。⚠️ **BREAKING（#1957）**：取代舊的 conf.d 掃描器分歧 gauge（舊名見 CHANGELOG）；舊 gauge 的另一成因（同一個檔被兩平面解析出不同租戶）已因共用同一份完整解析而消失，故移除；解析失敗的檔宣告的租戶在兩平面都不存在：exporter 從 `/metrics` 移除、tenant-api 回 404、da-guard 以 exit 3 把該檔列入 `parse_failed`（增量 tenant-only reload 原本會保留最後正確值，[#1980](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1980) 起不再保留）；根目錄 `_` 開頭檔案裡 `tenants:` 給既有租戶的值兩平面都套用（[#1982](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1982)、[#2019](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2019)） |
| `promhttp_metric_handler_errors_total{cause}` | Counter | `/metrics` handler 失敗次數，cause: `gathering` / `encoding`（兩條皆從 0 起）。gather 失敗時整次 scrape 回 500，所以這個值**只在恢復後第一次成功 scrape 才看得到**——供事後回溯，不拿來告警；即時訊號是 `up == 0`（#2032） |

### 3.4 Exit Codes（CLI binaries）

| Code | `da-guard` | `da-parser` |
|------|-----------|-------------|
| 0 | clean | parse OK |
| 1 | 發現錯誤（擋 merge） | gate 失敗（non-portable / ambiguous） |
| 2 | caller error（旗標 / 路徑） | caller error |
| 3 | exporter 無法 decode 或讀不到的設定檔（見 [cli-reference §guard](../../docs/cli-reference.md#guard)；#2123） | — |
| 4 | 未判定：樹上有只能由 route generator 判的路由／domain policy 內容（[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)；優先序 3 > 1 > 4 > 0，見 [cli-reference §guard](../../docs/cli-reference.md#guard)） | — |

---

## 4. 配置參考

### 4.1 檔案邊界規則

**誰寫哪個檔**：`_*.yaml`（平台 / 各層 `_defaults.yaml`、policy、recipe 定義）由 **Platform Engineer / Domain Expert** 維護；`<tenant>.yaml`（含 `_custom_alerts`）是 **Tenant 自己的**，且通常經由 portal 代寫而非手改 YAML。下表是各檔允許的區塊：

| 檔名 pattern | 允許區塊 | 違規行為 |
|-------------|---------|---------|
| `_*.yaml`（如 `_defaults.yaml`） | `defaults` / `state_filters` / `tenants`（通常只放 defaults） | — |
| `<tenant>.yaml` | 僅 `tenants`（含子鍵 `_metadata` / `_silent_mode` / `_state_maintenance` / `_severity_dedup` / `_custom_alerts`） | 其他區塊自動忽略 + WARN log |

> 同一租戶 id 同時出現在扁平與階層路徑 → `Load()` 直接拒絕（保留前一份 known-good config），不靜默 last-wins。

### 4.2 四層繼承

```
conf.d/
├── _defaults.yaml             L0 平台預設
└── mysql/
    ├── _defaults.yaml         L1 domain 預設
    └── us-east/
        ├── _defaults.yaml     L2 region 預設
        └── db-a.yaml          L3 tenant override
```

合併語義：**deep merge**（map 遞迴）+ **array 整包替換**（不串接）+ **閾值寫 `null` 等於這一層沒寫**（要關掉寫 `"disable"`；其他鍵見[繼承與合併規格 §4](../../docs/design/conf-d-inheritance.md#4-閾值寫-null-等於這一層沒寫)）+ **前綴保留**（`_state_*` / `_routing*` / `_metadata` 等只允許在 `_` 前綴檔）。

⚠️ **子目錄 `_defaults.yaml` 的 defaults 不帶保留鍵**（`_state_*`、`_silent_mode`、`_severity_dedup`、`_metadata`、`_custom_alerts` 等；`_routing`／`_routing_*` 由 route generator 判）：exporter 不論值為何都不套用，寫了非 null 的值時 `da-guard` 報 `subtree_default_reserved_key` error（結束碼 1）。`/effective`、`not_served`、送出的值與哪些寫法算 null 見 [繼承與合併規格 §4 的表](../../docs/design/conf-d-inheritance.md#4-閾值寫-null-等於這一層沒寫)，finding 的條件與修法見 [CLI 參考](../../docs/cli-reference.md#guard)。受承認的鍵要讓值生效，寫進租戶自己的 `tenants:` 條目；未登錄的鍵（如 `_x`）與根目錄未宣告的 `_state_<filter>` 在租戶條目也沒有讀取端，照訊息刪除或宣告（`_state_<filter>` 也可改根目錄 `state_filters.<filter>.default_state`，影響樹中所有租戶），再從子目錄檔刪掉（[#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388)、[#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341)）。

### 4.3 三態 + 嚴重度

| 設定 | Prometheus 輸出 |
|------|----------------|
| `"70"` | `user_threshold{…} 70`（severity=warning） |
| `"40:critical"` | `user_threshold{…,severity="critical"} 40` |
| 省略不寫 | 套繼承來的 default：`_defaults.yaml` 的 `defaults:` 值，沒寫則用內建的平台值（⚠️ 沒有平台值的 key 不送） |
| `"disable"` | 不產生 metric |

⚠️ **沒有平台值的 key 只有兩態**：threshold registry 裡平台不給值的 key（內建層的值是 off），與列在 `_defaults.yaml` 頂層 `optional_overrides:` 的自訂 key，平台只認得 key 名、不主張值——沒有 default 可繼承，**省略＝沒有值＝不產生 metric**，不是「套預設」。

### 4.4 閾值語法速查

| 形式 | 範例 key | 範例 value | 備註 |
|------|---------|-----------|------|
| 純量閾值 | `mysql_connection_usage_percent` | `"70"` | 最常見 |
| 維度標籤（精確） | `"redis_connected_clients{instance='redis-orders:6379'}"` | `"500:critical"` | YAML key 必加引號；不繼承 defaults；每個 label 都要在根 `_defaults.yaml` 的 `dimensions:` 為該 base 宣告，否則不產生 metric（ADR-205 §11）。⚠️ 出貨的 Rule Pack 以 `max by(tenant)` 取租戶最大值，維度鍵改到的是整個租戶的門檻（[#3475](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3475)） |
| 維度標籤（regex） | `"oracle_tablespace_used_percent{tablespace=~'SYS.*'}"` | `"95"` | 輸出 `tablespace_re` label，交 PromQL `label_replace` 匹配；`dimensions:` 要為該 base 宣告的是 `tablespace_re`（送出的名稱），否則不產生 metric |
| 排程式閾值 | `mysql_connection_usage_percent:` | `default + overrides[]` | UTC `HH:MM-HH:MM` 窗口，多窗口 first-match-wins |
| 租戶 metadata | `_metadata` | `{runbook_url, owner, tier, …}` | 注入 `tenant_metadata_info` |
| Silent mode | `_silent_mode` | `"warning"` 或 `{target, expires, reason}` | `expires` 自動失效 |
| Maintenance | `_state_maintenance` | `{target, expires, reason, recurring[]}` | 窗口內抑制狀態告警 |
| Severity dedup | `_severity_dedup` | `"enable"` | `"enable"`（預設）/ `"disable"`；critical 觸發時抑制 warning 通知 |
| 自訂告警 | `_custom_alerts` | recipe 清單 | 見 [§4.5](#45-自訂告警-_custom_alerts) |

範例配置：

- 單一 DB — [`config/conf.d/db-a.yaml`](config/conf.d/db-a.yaml)
- 多 DB 維度 / 路由 — [`config/conf.d/examples/`](config/conf.d/examples/)

### 4.5 自訂告警 `_custom_alerts`

讓租戶用平台預先定義的 **recipe** 宣告自己的告警，**完全不需要寫 PromQL**。租戶在自己的 YAML 裡填參數，平台編譯成實際的 rule。

```yaml
tenants:
  db-b:
    _custom_alerts:
      - recipe: threshold              # recipe 種類
        name: high_connections         # 同租戶內唯一
        metric: mysql_global_status_threads_connected
        op: ">"
        window: 5m
        threshold: "150:warning"       # 值 + 可選 :severity
        mode: page                     # page=通知 / silent=只進 dashboard
        for: 1m                        # 持續多久才觸發（enum-bounded）
```

可用 recipe（填的參數依 recipe 不同）：

| Recipe | 用途 |
|--------|------|
| `threshold` | 數值跨過閾值 |
| `rate` | 變化率超過閾值 |
| `ratio` | 兩個 counter 增率的比值超過閾值（需 `denominator_metric`） |
| `gauge_ratio` | 兩個 gauge 當下值的比值越過分數門檻，例如 PVC 已用／容量（需 `denominator_metric`；`instances` 選逐實例或租戶總和；[ADR-100](../../docs/adr/100-gauge-ratio-recipe.md)） |
| `change` | gauge 現在的值與 `window` 前相比的變化量越過帶正負號的閾值，例如可用副本一小時內少了兩個（`measure` 選差值或比例；`instances` 預設租戶總和；[ADR-101](../../docs/adr/101-change-recipe.md)） |
| `absence` | metric 在窗口內消失（`threshold` 仍必填：數值不參與判斷，只用來帶嚴重度，例如 `"1:critical"`） |
| `p99_latency` | p99 延遲超過閾值 |
| `forecast` | 線性預測在 `horizon` 內會跨過閾值（容量耗盡預警） |
| `slo_burn_rate` | SLO burn-rate：宣告 `objective` 即編譯出 fast(critical)/slow(warning) 雙檔多窗告警（需 `denominator_metric`；[ADR-105](../../docs/adr/105-custom-alert-engine.md) §11） |

要點：

- 嚴重度用 `threshold: "值:severity"`（`warning` / `critical`，省略為 warning）。
- `slo_burn_rate` 例外：**不填 `threshold`、不填 `window`**，改填 `objective: "99.9"`（SLO 目標百分比，字串、(0,100) 開區間；`"disable"` 三態關閉）；severity 由 recipe 固定（fast→critical、slow→warning）。選用 `slo_period: 28d|30d`（預設 30d，只影響倍率、改值不換 shape）與 `min_events`（預設 10，fast 短窗壞事件絕對數下限——低流量防誤報樓層）。
- `gauge_ratio` **不填 `window`**，持續多久由 `for` 決定；預設 `instances: per_instance_any` 把分子每條序列除以標籤相同的分母序列、任一越線就觸發（標籤不同的組合配不到、不會響），`instances: tenant_total` 比租戶的分子總和除以分母總和。名稱以 `_total`／`_bucket`／`_created` 結尾的 counter 會被拒收，改用 `ratio`。
- `change` 的 `window` 只收 `15m`／`30m`／`1h`／`6h`／`24h`，且 `for` 必須短於 `window`；方向由閾值正負號與 `op` 表示（下降用 `op: "<"` 配負閾值）。`measure: percent` 的閾值寫分數，`window` 前的值為 0 或以下（或低於 `min_base`）時不產生值。預設 `instances: tenant_total` 先加總再相減，擴縮容會被讀成變化；`per_instance_any` 逐序列相比，`window` 內改名的序列看不到。counter 會被拒收，改用 `rate`。
- 選用 `selectors:`（精確）/ `selectors_re:`（regex）加 label 過濾；保留 label（`tenant` / `severity` / `__name__` 等）不可用。
- 輸出為 `user_threshold{component="custom", …}`；解析失敗的項目會被丟棄並計入 `da_custom_alert_parse_errors`（fail-loud）。
- 每租戶有 recipe 數量上限（成本護欄；`slo_burn_rate` 一條宣告展開 critical+warning 兩個 severity、計 2）。
- 租戶跨多個叢集時，每個 recipe 逐叢集計算與比對，告警帶 `da_cluster`：`rate`、`ratio`、`slo_burn_rate` 的加總與比值只用各叢集自己的序列，不跨叢集合算。`absence` 例外，任一個叢集有該指標就算存在。閾值是整個租戶一組（[ADR-401](../../docs/adr/401-multi-cluster-deployment.md)）。

> 用 portal 的 Recipe Builder 可用表單產生上面這段 YAML，不必手寫（`slo_burn_rate` 表單精靈規劃中，目前走 YAML）。完整 recipe 參數與生命週期見 [架構與設計](../../docs/architecture-and-design.md)、[ADR-105](../../docs/adr/105-custom-alert-engine.md)（`slo_burn_rate` 見 §11）。

---

## 5. 配套 CLI

三隻 CLI 都從 `app/cmd/<binary>` build，與 runtime 共用 `internal/` + `pkg/config`，確保「CLI 行為」與「線上行為」不漂移。

### `da-guard` — `_defaults.yaml` 的 pre-merge 守門員

在 CI / pre-commit 階段攔 schema / cardinality / 冗餘 override 問題，不讓壞改動進到線上。

走過 `--config-dir` 的每份 JSON 文件都帶 `config_hash`：這次 walk 讀到的樹的身分，讀同一份位元組時與 exporter 的 `da_config_info{config_hash}` 是同一個值（conf.d 有 CRLF 檔的 checkout 與 Pod 不同：Pod 掛的是 `da-guard confd-split` 把 CRLF 正規化成 LF 後的切片；[#3965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3965)；適用範圍見 [cli-reference §guard](../../docs/cli-reference.md#guard)）。

⚠️ 自 [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)（ADR-203 §9）起不再判路由與 domain policy：樹上有路由鍵、`_domain_policy`、`_routing_profiles`、產生器讀不了的檔等只能由 route generator 判的內容時，報告列為「未判定」（JSON 的 `undetermined`）並回 **exit 4**（優先序 3 > 1 > 4 > 0）；判定交給 `da-tools generate-routes --config-dir <conf.d> --validate --strict`（da-guard 的提示會帶入這次的 `--config-dir`），CI 裡兩步一起跑。Go 端的路由檢查（`app/pkg/routingpolicy` 與 `internal/guard` 的路由部分）已在 ADR-203 步驟 3（[#2905](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2905)）刪除；產生器會整份拒收、exporter 卻照讀的檔（例如重複鍵）也只列為未判定證據、回 exit 4，不再是 exit 3。exit code 與證據格式見 [cli-reference §guard](../../docs/cli-reference.md#guard)。

```bash
da-guard --config-dir conf.d/ --required-fields cpu,memory   # 上限取根 _defaults.yaml 的 max_metrics_per_tenant（未設 = 500）
da-guard --config-dir conf.d/ --format json --output guard-report.json
```

GitHub Actions 範本：[`guard-defaults-impact.yml`](../../.github/workflows/guard-defaults-impact.yml)——客戶可整份 copy，於 `**/_defaults.yaml` 變更時自動跑 da-guard 與 route generator 並貼 PR comment。

子命令 `served-values`（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)）以 JSON 印出 `/metrics` 對每個租戶實際發出的值，值由 exporter 自己的載入與解析算出；Python 讀取端經 `scripts/tools/_lib_tenant_values.py` 呼叫。輸出欄位與 exit code 見 [cli-reference §guard](../../docs/cli-reference.md#guard)。

```bash
da-guard served-values --config-dir conf.d/ --at 2026-07-01T03:00:00Z
```

子命令 `effective`（[#2564](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2564)）以 JSON 印出每個租戶在 tenant-api `/effective` 的答案（同一個 `pkg/config` resolver），另加綁定的 profile 與每個 key 的來源層級與檔案，並一律輸出 `not_served`（範圍內 `/metrics` 不送的 key 與 exporter 自己給的原因；過期 override 目前不標）與 `chain_parse_failed`（[#2296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2296)）；Python 讀取端經 `scripts/tools/_lib_tenant_values.py` 的 `load_effective()` 呼叫。輸出欄位與 exit code 見 [cli-reference §guard](../../docs/cli-reference.md#guard)。

```bash
da-guard effective --config-dir conf.d/
```

子命令 `threshold-values`（[#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267)）不讀樹：從 stdin 讀一個 JSON 陣列，每筆 `{"key": "<閾值 key>", "text": "<原文>"}`，在 stdout 依同樣順序印出 exporter 怎麼讀每一筆——`number`（共用的 `value[:severity]` 文法讀到的有限數值，讀不到為 `null`）、`non_finite`（數值那半讀成 NaN／±Inf 時為 `"NaN"`／`"+Inf"`／`"-Inf"`，含 `1e999` 這類溢位，否則 `""`）、`severity`（後綴的 severity；沒有後綴為 `warning`，後綴被拒為 `""`）、`refused`（exporter 對這個 key 拒收的原因 `non_finite`／`unparsed`，讀得到或 `disable` 為 `""`；`<key>_critical` 整個值當數字讀，所以只有這欄與 key 有關）。判定全部來自 `pkg/config` 讀閾值的同一組函式（`ReadThresholdText`），`check_threshold_unit_sanity.py` 每次執行把所有值一次送進來。結束碼：0 正常；2 為多了參數、讀不到 stdin，或 stdin 不是這種陣列。

```bash
echo '[{"key":"mysql_connection_usage_percent","text":"70:critical"},{"key":"mysql_connection_usage_percent","text":"1e999"}]' | da-guard threshold-values
# [{"key":"mysql_connection_usage_percent","text":"70:critical","number":70,"non_finite":"","severity":"critical","refused":""},
#  {"key":"mysql_connection_usage_percent","text":"1e999","number":null,"non_finite":"+Inf","severity":"warning","refused":"unparsed"}]
```

子命令 `key-spellings`（[#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556)）不讀樹：從 stdin 讀一個租戶設定鍵的 JSON 字串陣列，在 stdout 依同樣順序印出每個鍵的 `{key, canonical, spellings}`——`canonical` 是 exporter 的現行拼法（退役的 #1231 別名套在鍵的前段上，完全相同或帶 `_critical`，`{…}` 原樣保留），`spellings` 是同一個閾值的所有拼法，現行拼法排第一（沒有別名的鍵為 `[key]`）。判定全部來自 `pkg/config` 的 `SpellingsOf`；Policy-as-Code、`diagnose`、`backtest-threshold`、`threshold-recommend` 都用它比對新舊拼法，Python 不另寫一份。結束碼：0 正常；2 為多了參數、讀不到 stdin，或 stdin 不是字串陣列。

```bash
echo '["mysql_threads_running_critical{db=\"a\"}","mysql_connection_usage_percent"]' | da-guard key-spellings
# [{"key":"mysql_threads_running_critical{db=\"a\"}","canonical":"mysql_threads_running_critical{db=\"a\"}","spellings":["mysql_threads_running_critical{db=\"a\"}","mysql_cpu_critical{db=\"a\"}"]},
#  {"key":"mysql_connection_usage_percent","canonical":"mysql_connection_usage_percent","spellings":["mysql_connection_usage_percent"]}]
```

da-guard 讀的每一份 JSON 輸入（`write --input`、`parse-tree --inputs`／`--names`、`threshold-values`、`key-spellings`、`confd-encode`、`confd-decode --keys`）都經 `pkg/strictjson` 判讀，與 tenant-api 的請求本文同一份（[#4723](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4723)）：同名鍵出現兩次、不是欄位的鍵（含只差大小寫，訊息列出可用欄位）、JSON 值之後還有資料、不是 UTF-8 的位元組、沒有成對的代理跳脫，一律結束碼 2；`null` 也拒收（字串陣列的頂層或元素、`threshold-values` 的欄位）；`write --input` 的 `tenants` 與操作的 `path` 裡的 `null` 例外，照舊讀成空字串（Python 呼叫端不會送）。以前有幾個入口收下其中幾種，結束碼 0：`parse-tree --inputs` 重複的 `path` 取最後一個值、`PATH` 對上 `path`，它與 `threshold-values` 把不是 UTF-8 的位元組和孤立代理讀成 U+FFFD；`parse-tree --names` 把頂層 `null` 當成沒有名稱、孤立代理讀成 U+FFFD；`confd-encode`、`confd-decode --keys` 只讀第一個值、把 `null` 當成空陣列。golangci 的 forbidigo 擋下 `cmd/da-guard` 直接用 `json.Unmarshal`／`json.NewDecoder`。

`served-values --config-facts` 的每個租戶帶 `severity_dedup`（[#3621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3621)）：`_severity_dedup` 的模式（`enable`／`disable`），取自 exporter 自己的載入（合併各層）與 `ResolveSeverityDedupLogf`（collector 用的同一個 resolver）；文件另列 exporter 讀不懂的值（`severity_dedup_problems`，在寫出它的檔與層判，與 key verdict 的 value_unread 同一個來源）與寫成排程的值（`severity_dedup_schedules`：reserved key 沒有排程，exporter 只讀 `default`）。路由產生器據此決定哪些租戶列進那一條 severity dedup inhibit rule 的 `tenant!~` 排除清單（`disable` 的租戶），Python 不另有詞表；每次載入只跑這一次，custom-alert 送達檢查讀同一份結果（[#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)）。

```bash
da-guard served-values --config-dir conf.d/ --config-facts
# {"schema": "da-guard.served-values/v7", "tenants": {"tenant-a": {..., "severity_dedup": "disable"}, ...},
#  "severity_dedup_problems": [{"file": "tenant-b.yaml", "layer": "tenant", "owner": "tenant-b",
#                "problem": "unknown severity_dedup value (valid: enable, disable)", "value": "no"}],
#  "severity_dedup_schedules": [], ...}
```

### `da-parser` — kube-prometheus 規則 → ParseResult JSON

導入既有 PrometheusRule 的第一步：解析、dialect 分類（標準 PromQL / VictoriaMetrics-only）、可選 portability gate。

```bash
da-parser import --input rules.yaml --output rules.json
da-parser import --input rules.yaml --fail-on-non-portable
da-parser allowlist                 # 印出 VM-only allowlist（introspection）
```

> **Python 包裝**：`da-tools guard *` / `da-tools parser *` 會 shell-out 到對應 Go binary。Binary 解析序：`--<bin>-binary` 旗標 → `$DA_<BIN>_BINARY` 環境變數 → `$PATH`。

---

## 6. 部署

用 [`helm/threshold-exporter/`](../../helm/threshold-exporter/) 部署（chart 內容與參數見該目錄 README）。Chart 會建立 Deployment（多副本 + PDB）/ Service，**不建立 conf.d 的 ConfigMap**（[ADR-207](../../docs/adr/207-configuration-split-into-immutable-configmaps.md)）：conf.d 先以 `da-guard confd-split`（da-tools 映像裡是 `da-tools guard confd-split`，本 repo 是 `make configmap-assemble`）切成不可變、以內容命名的 ConfigMap 切片並 server-side 套用，再以必填的 `thresholdConfig.configMaps` 列給 chart（清單空著時渲染失敗）；exporter 與 config-validation CronJob 以一個 projected volume 掛載它們。config **完全由 ConfigMap volume 注入，Docker image 不含任何 config 檔**。

⚠️ 已發布的 chart 2.9.0 仍自己渲染 ConfigMap、不認得切片清單，v2.9.0 的 da-tools 映像也沒有 `confd-split`；這套流程隨下一版 exporter／chart 發布。

```bash
# --out-dir 不能放在 conf.d 裡面
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config --namespace monitoring --custom-alert-rules configmap
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -   # 已存在也不報錯
kubectl apply --server-side -n monitoring -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml   # 後者是自訂告警的規則，你的 Prometheus 要掛載它
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -n monitoring -f values-override.yaml -f .build/threshold-config/values.yaml
```

`values-override.yaml` 只放其他 chart 設定；`thresholdConfig` 只剩 `configMaps` 與 `pathEncoded`，平台設定（`defaults`、`dimensions`、`state_filters`、`optional_overrides`、`max_metrics_per_tenant`）寫在 conf.d 根層 `_defaults.yaml`，租戶寫在 `<tenant>.yaml`。從舊版 chart 的 values 遷移見 [從舊版 chart 搬到切片](../../docs/integration/gitops-deployment.md#從舊版-chart-搬到切片)；GitOps 與 `da-tools init` 產生的 pipeline 怎麼產生、套用切片見 [`docs/integration/gitops-deployment.md`](../../docs/integration/gitops-deployment.md)。

### 熱重載模型

**Helm chart 部署**：conf.d 變更 → 新的切片名稱 → `helm upgrade` 換掉 pod 模板裡的清單 → Deployment **rolling restart**，新 pod 啟動時載入新設定。舊切片由 shardOwner init container（預設開）掛上的 ownerReferences，隨最後一個掛載它的 ReplicaSet 被垃圾回收。

**熱重載**適用於 exporter 讀的掛載目錄內容就地變更時（例如自行管理的可變 ConfigMap，由 K8s 在 1–2 分鐘內 propagate 到 Pod volume）：內容變更 → exporter 下個 tick（`-reload-interval`，預設 30s）偵測 `merged_hash` 變化 → 套 debounce → atomic-swap config + 累加 `da_config_reload_trigger_total{reason}`。**全程不重啟 Pod。**

---

## 7. 開發

| Make target | 用途 |
|-------------|------|
| `make component-build COMP=threshold-exporter` | Build Go binary + 載入 Kind |
| `make component-deploy COMP=threshold-exporter ENV=local` | 把本 repo 的開發 conf.d（`config/conf.d`，含 `examples/`）組成切片、server-side 套用，再以 `helm/threshold-exporter/values-local.yaml` 加切片清單 `helm upgrade`。部署整棵樹（連同 `examples/` 的 `es-prod`、`mongo-prod`、`redis-prod` 租戶）是預期行為：與客戶端 `configmap-assemble` 切整棵 `CONFDIR` 相同，所以不提供排除旗標；要部署別的內容，請帶 `CONFDIR=<另一棵完整的樹>`（含它自己的 `_defaults.yaml`，不要指向子目錄）。`examples/_routing_profiles.yaml` 寫了外部接收端（slack、pagerduty、`alerting.internal` webhook），但這個目標只部署 exporter、不改 Alertmanager 設定：kind 上的 `alertmanager-config` 來自 `k8s/03-monitoring/` 的靜態檔，裡面沒有任何租戶接收端，只有手動跑 `da-tools generate-routes --config-dir <conf.d> --apply` 時才會把整棵樹的路由（連同這些接收端）寫進去（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)） |
| `make dc-go-test` | Dev container 內跑 Go tests（race + count=1） |
| `make benchmark-report` | benchmark 套組 |
| `make pre-tag` | ⛔ 打 tag 前必跑 |
| `make pr-preflight` | ⛔ PR merge 前必跑 |

本機快速 build + 跑見 [QUICKSTART.md](QUICKSTART.md)。改閾值用 `python3 scripts/tools/ops/patch_config.py --config-dir <conf.d> <tenant> <metric> <value>`（只改本機 conf.d），部署後 exporter 下個 reload tick 自動載入。

驗證部署：

```bash
kubectl port-forward svc/threshold-exporter 8080:8080 -n monitoring &
curl -s http://localhost:8080/metrics | grep user_threshold
curl -s http://localhost:8080/api/v1/config                      # resolved view
curl -s -XPOST http://localhost:8080/api/v1/tenants/simulate \
  -H 'Content-Type: application/json' -d @simulate-payload.json   # 合併預覽
```

`/simulate` 回 400 而 `{error}` 寫著 `the exporter would skip this …` 時，代表同一份內容 commit 進 conf.d 也不會生效（exporter 整份略過該檔：log 印 `skip unparseable`、累加 `da_config_parse_failure_total`）——修正點名的那份檔再重試。

---

> **回報問題** — [Issue tracker](https://github.com/vencil/Dynamic-Alerting-Integrations/issues)。若是熱重載 / debounce / merged_hash 相關，請附 `da_config_reload_trigger_total` 與 `da_config_blast_radius_tenants_affected` 連續 5 分鐘的 scrape 樣本。
