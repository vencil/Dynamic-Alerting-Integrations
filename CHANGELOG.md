---
title: "Changelog"
tags: [changelog, releases]
audience: [all]
version: v2.10.0
lang: zh
---
# Changelog

All notable changes to the **Dynamic Alerting Integrations** project will be documented in this file.

## [Unreleased]

<!-- ⛔ 本區已凍結（#2102）：還沒發布的變更一律寫成 changelog.d/ 片段檔（格式見 changelog.d/README.md），在這裡新增條目會被 changelog-format 擋下。凍結前累積的條目已在 A1 濃縮成 changelog.d/legacy-*.md。預覽：`python3 scripts/tools/dx/generate_changelog.py --assemble`；release 收尾時組裝、濃縮成正式 `## [vX.Y.Z]` heading。 -->

## [v2.10.0] — conf.d 單一讀法 + tenant-api 信任邊界 + 多叢集告警正確性 (2026-12-09)

v2.10.0 的戰略主題是**「同一棵設定只有一種讀法，讀不到就要出聲」**。v2.9.0 讓租戶能自助宣告告警之後，本版回頭處理一個根因：平台各元件對同一棵 conf.d 會給出不同答案——exporter 送的值、da-guard 判的結論、tenant-api 擋的寫入、路由產生器產的路由各說各話，於是出現子目錄租戶從未產生指標、告警從未觸發卻全線綠燈這類靜默失效。本版讓 exporter、da-guard、tenant-api、路由產生器與每支 Python 工具共用 Go 實作的單一解析器與鍵判決（ADR-036／038），規則檔、Alertmanager 設定與 K8s manifest 也改以消費者自己的載入函式判讀；其餘三條主線是 tenant-api 信任邊界收緊（ADR-027）、多叢集／HA 告警正確性（`da_cluster` 叢集身分），以及 Rule Pack 以真實 exporter 校準。代價是大量原本靜默放行的寫法改為拒收、原本「沒驗到卻回 0」的工具改回 2——**升級前請先讀下方 Breaking changes，並以新版映像在 CI 對自己的 conf.d 跑一次 `da-tools guard defaults-impact`、`validate-config` 與 `generate-routes --validate --strict`**。

### Highlights — 5 條

- **conf.d 單一讀法（ADR-036／038）** — exporter、tenant-api、路由產生器與所有 da-tools 對同一棵 conf.d 只有一種讀法：da-guard `parse-tree`／`served-values`／`effective` 判讀、`da-guard write` 是唯一寫者、共用鍵判決擋下沒有讀取端的鍵；平台預設內建到 exporter，客戶根 `_defaults.yaml` 不再需要抄閾值。工具看到的，就是 exporter 與 Alertmanager 會讀到的。
- **分層 conf.d 端到端可用** — 子目錄租戶原本 `/metrics` 零列、告警永不觸發；現在子目錄租戶產生指標與路由，子目錄檔以路徑編碼的 ConfigMap key 出貨、`da-guard confd-split` 切成不可變 ConfigMap（ADR-042），分層樹第一次能部署到線上 exporter。
- **tenant-api 信任邊界與寫入把關（ADR-027）** — API 只在 Unix socket、經 pod 內 oauth2-proxy；RBAC 範圍軸一律強制、receiver 憑證遮罩、`/events`／`/prs`／群組逐租戶過濾；每筆寫入 commit 前由產生器容器判定、批次全有全無，宣告支援規模 2500 租戶。portal 移入 tenant-api pod。
- **多叢集與 HA 告警正確性** — 每台 Prometheus 帶 `da_cluster` 叢集身分，rule pack、自訂告警與 severity dedup 逐（租戶, 叢集）判定；exporter 存活改逐「租戶 × 種類」（`_expected_exporters`）、平台元件逐 pod 抓取，告警身分不再隨 metadata 翻動。
- **Rule Pack 以真實 exporter 校準** — CI 以真實 exporter 核對每條規則的選擇器；修掉多條在 prod 結構上不會觸發的告警（Kafka under-replicated、ClickHouse 複寫佇列、PostgreSQL 複寫延遲等），閾值比值化、Oracle／DB2 改 query-exporter，並補 16 組 critical 層與 RabbitMQ／Oracle／DB2／Kubernetes 新告警。

### conf.d 單一解析器與共用鍵判決（ADR-036／038）

- **da-guard 成為 conf.d 的唯一讀法**：`parse-tree`、`served-values`（exporter 實際送出的值，判整天）、`effective`（與 tenant-api `/effective` 同 resolver）；`validate-config`、`describe_tenant`、`diagnose`、`blind-spot`、`analyze-gaps`、`backtest` 等改讀它，看得到子目錄租戶與繼承值、結論不隨執行時刻改變；`--tenant` 只算指定租戶（5000 租戶 served-values 約 8.1 秒 → 2.0 秒）[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906) [#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115) [#3965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3965)。
- **`da-guard write`：conf.d 只剩一個寫者**：`patch-config`、`scaffold`、`init`、`onboard`、`migrate`、`offboard`、`deprecate`、`da_assembler` 等只送「改什麼」，文字由 Go 產生並讀回確認，整棵樹判一次、一個被拒就都不寫，可以修好樹、不能弄壞樹（`worsens_tree`）；tenant-api 共用 `pkg/confedit`，Python 的 PyYAML 改寫層刪除 [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206) [#3489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3489) [#3535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3535)。
- **共用鍵判決（`da-guard key-verdict`）**：拼錯鍵、未登錄的 `_` 鍵、租戶檔頂層鍵、子目錄保留鍵、讀不懂的保留鍵值、寫成時窗的保留鍵統一由一份判決報出；`da-tools explain-keys`（`--assert` 可進客戶 CI）、`validate-config`、`generate-routes --validate`、產生器容器與 tenant-api 寫入都讀它 [#3394](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3394) [#3489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3489) [#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)。
- **被丟掉的值一律出聲**：exporter 不服務 parse-tree 判為讀不了的檔（新 counter `da_config_parse_refused_total`）；新 gauge `da_config_values_not_served{reason}`，`/effective` 與 `da-guard effective` 新增 `not_served`、`chain_parse_failed`、`dead_entries`；da-guard 對讀不到的檔 exit 3、而非略過 [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206) [#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065) [#2588](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2588)。
- **規則檔、Alertmanager 設定、K8s manifest 改以消費者的讀法讀**：新 binary `da-read`（Prometheus `rulefmt`、Alertmanager 載入器、`promql-shape`／`promql-label-flow`）與 `da-crdecode`（Kubernetes 解碼）隨 da-tools 映像出貨；PromQL 一律由 Prometheus 語法樹判讀，第三方 promql-parser 退場 [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206) [#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426) [#4264](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4264)。
- **租戶身分只有一個定義**：tenant id 一律 DNS-1123 label、定義在 `definitions.tenantId`（ADR-035）；租戶檔名須等於宣告的 id；跨檔重複宣告在 `/metrics`、`/effective`、da-guard、tenant-api 全面大聲失敗；租戶 id 與 `_profile` 以原始文字讀（`010` 不再變成 `8`）[#2655](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2655) [#3157](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3157) [#2114](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2114)。

### 閾值語意與平台預設

- **閾值只剩一份數字文法**：`patterns.thresholdNumber`（十進位、尾數 ≤ 20 位）由 exporter、da-guard、tenant-api、RecipeBuilder、Python 工具與 schema 共讀；非有限數、`0x1F`／`1_000` 這類寫法、`70:high` 這類 severity 後綴一律拒收 [#3457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3457) [#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250) [#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)。
- **平台預設內建到讀取端**：threshold registry `arming: default` 的鍵成為合併鏈最底層、`arming: operator` 的鍵內建為 off，客戶根 `_defaults.yaml` 不再需要抄閾值；根層 `<鍵>: disable` 是唯一的整族關閉寫法，`da-tools migrate-builtin-defaults` 清理既有樹 [#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832) [#4163](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4163) [#3924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3924)。
- **出貨閾值有依據**：registry 每個 `arming: default` 鍵必附 vendor／consensus 來源並綁一支 promtool 測試；`arming`／`portability`／`blocker` 說明 chart 為何不出貨某個 key，退役鍵登記在 `retired_keys` [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) [#4534](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4534) [#3829](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3829)。
- **維度鍵、`disable`、`expires:` 語意明確化**：維度鍵需在根 `_defaults.yaml` 的 `dimensions:` 宣告 label；`X: disable` 連帶關掉 `X_critical` 與維度鍵；過期退回下一層而非直接退回根值（新增 `ConfigExpiryRebuildOverdue`）；根 `defaults:` 的 `<key>_critical` 成為每個租戶的 critical 預設 [#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046) [#4263](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4263) [#2544](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2544)。
- **靜默失效的寫法改為擋下**：閾值寫 null 在每一層都等於沒寫；根 `defaults:` 解不成數字丟掉整個區塊、空值送出 0 閾值等寫法改由 da-guard／validate-config 擋下；出貨範例樹 15 個從沒出列的閾值鍵修正 [#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518) [#2386](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2386) [#3014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3014)。
- **保留鍵依寫下的結構讀**：`_silent_mode`、`_state_<filter>`、`_metadata`、`_custom_alerts`、`_routing` 的純量不再被當成映射／清單；週期維護改由 exporter 以 `weekdays` + `window` 判斷、窗內規則不觸發（取代 `maintenance-scheduler` CronJob）；非 RFC3339 的 `expires` 忽略整筆而非永不到期 [#3638](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3638) [#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639) [#2000](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2000)。
- **`optional_overrides` 與時限化覆寫**：平台宣告、租戶設了才發射的第三種閾值狀態；閾值 `expires:` 與下界推薦 [#1189](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1189) [#916](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/916)。

### 分層 conf.d 與 GitOps 交付

- **子目錄租戶終於產生指標**：宣告在子目錄的租戶原本 `/effective` 查得到、`/metrics` 卻零 `user_threshold`，告警永不觸發且沒有任何訊號；熱重載的 ConfigMap 換版、profile 遺失、租戶移除等靜默失效一併修正 [#1521](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1521) [#1969](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1969) [#2028](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2028)。
- **子目錄租戶產生路由**：`_routing_defaults` 沿目錄鏈逐層淺合併（ADR-017 決策 9）[#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326)。
- **分層樹可部署**：子目錄檔以路徑編碼的 ConfigMap key 出貨（`team/db-x.yaml` → `team..db-x.yaml`，chart `thresholdConfig.pathEncoded` 預設開）；`make configmap-assemble` 改跑 `da-guard confd-split` 產出不可變切片（ADR-042），`threshold-config` 走 server-side apply [#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266) [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)。
- **`da-tools init` 可重現且不越權**：產物固定 da-tools 映像 tag 與 chart `--version`、CI 範本預設 `--strict`；`.da-init.yaml` 記錄檔案清冊、不覆寫不屬於它的檔；`--config-source git` 與 `--deploy argocd` 撤下 [#2900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2900) [#1465](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1465) [#1349](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1349)。
- **遷移工具重做**：`migrate` 以 PromQL 語法樹原樣遷移單一租戶規則並注入租戶隔離；`validate` 比對 legacy 與 migrated 的告警集合；`cutover` 寫 `_routing_migrated: active`，切換前 migrated 告警走不通知的影子路由 [#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226) [#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227) [#4277](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4277)。
- **da-assembler 每個 CR 寫成自己的目錄**，`spec.defaults` 終於生效 [#3671](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3671)。

### Alertmanager 路由產生器

- **合併取代 fragment**：`generate-routes` 三種輸出模式共用「平台路由與 enforced NOC → 你的路由 → 租戶路由」的合併，新增 `--output-alertmanager --base-config`；Operator 路徑改由 `generate-routes` 產出、經 Alertmanager CR 的 `configSecret` 載入 [#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211) [#3572](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3572)。
- **寫出／套用前先問 Alertmanager**：寫出、`--apply`、`--validate` 與 validate-config 的 `routes` 列共用同一道閘門，由 Alertmanager 自己的載入器判定；`--base-config` 不可用時不再靜默換成佔位值（先前客戶的 SMTP／Slack 設定消失而流水線仍綠）；`--apply` 改 `kubectl replace` 只換兩個 key，不再撞約 128 KiB 參數上限或刪掉 ConfigMap 其他內容 [#2219](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2219) [#1616](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1616) [#3900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3900)。
- **ADR-007 宣告開始生效**：routing profile 與 `_routing.routes:`、`require_critical_escalation`、inhibit `equal:` 檢查；`_routing.overrides` 成為租戶主路由的子路由，custom 告警也照租戶子路由分流 [#2245](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2245) [#2244](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2244) [#2252](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2252)。
- **severity dedup 收成兩條全域 inhibit rule、逐叢集配對**：規則數不隨租戶數成長；A 叢集的 critical 不再壓掉 B 叢集唯一的 warning [#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899) [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)。
- **receiver 憑證改 Secret 參照**：產生器拒收明文憑證，`da-tools migrate-credentials` 遷移既有樹，`--secret-mounts-out` 與 `operator-check --secret-mounts` 列出要掛載的 Secret；receiver 拒收 `_file`／`_ref` 欄位 [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) [#3257](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3257)。
- **可機讀、可追蹤、不誤送**：`--findings-json`（`da-tools.findings/v1`）；`explain-route --trace` 改由 Alertmanager 判定整棵路由樹並支援 `--label`；sentinel 改由平台 sinkhole route 吸收，不再送進租戶通知通道 [#2766](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2766) [#2293](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2293) [#1095](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1095)。
- **租戶不能靜音平台告警**：守衛改由 PromQL 語法樹的 label flow 判定（原 regex 認不出 `without (…)` 而 fail-open）[#4264](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4264) [#4447](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4447)。

### Custom Alerts

- **第 7 個 recipe `slo_burn_rate`（ADR-031）**、`threshold` 新增 `==`；custom 告警改依租戶投遞到 `tenant-<name>` receiver [#1092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1092)。
- **recipe 只剩一份 Go 實作**：列舉、界限、生命週期、SLO 窗口、每租戶上限寫在 `pkg/config/recipe_contract.json`；新增 `da-guard compile-custom-alerts` 與客戶端 `da-tools compile-custom-alerts`，Python `custom_alerts/` 刪除；編譯器只為 exporter 實際送出的條目產生規則 [#3229](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3229) [#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042) [#4225](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4225)。
- **would-fire 預覽經 tenant-api 授權**：`POST /api/v1/tenants/{id}/recipe-preview`；recipe-preview 成為 tenant-api pod 內的 socket 容器，以 compiler + `promtool` 判 firing [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040) [#657](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/657)。
- **逐叢集判定**：每個 recipe 保留 `da_cluster`，每個越界叢集各發一則、帶自己的值；`absence` 維持租戶範圍 [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)。
- **擋住會靜默失效的宣告**：每租戶上限 `custom_alert_over_cap`、被拒收條目 `custom_alert_rejected`；selector 不能釘 `le`（p99 會算出 NaN、永不觸發）；編不過的 `selectors_re` 同步拒收（先前讓 Prometheus 停在上一份規則）[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042) [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) [#4289](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4289)。
- **portal 編輯 custom alert 不再改壞設定**（severity 被改回 warning、`selectors`／`group_by` 被刪致比對範圍變寬）[#3826](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3826) [#3920](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3920)。

### Rule Packs 與告警語意

- **覆蓋擴充**：MariaDB replication、Kubernetes OOM／CFS throttle／HA／NodeNotReady；七個 pack 補 16 組 critical 層；新告警 `RabbitMQMemoryAlarm`／`DiskAlarm`、`OracleHighHardParseTime`、`DB2StoragePathAlmostFull`、`ContainerMetricsMissing`／`PodStateMetricsMissing`、`NodeReadinessFlapping` [#944](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/944) [#3658](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3658) [#3973](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3973)。
- **以真實 exporter 校準**：CI `Exporter Capture` 以真實 exporter 核對 pack 選擇器、每支 PR 逐筆參考驗證、VictoriaMetrics parity gate；Oracle／DB2 改 query-exporter + repo 出貨的查詢設定，PostgreSQL／MongoDB／JVM／RabbitMQ pack 註明核對過的 exporter 版本與必要旗標 [#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833) [#1182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1182) [#4354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4354)。
- **結構上不會觸發的告警復活**：`MariaDBHighCPU`（gauge 套 `rate()`）、Kafka under-replicated、ClickHouse 複寫佇列、PostgreSQL 死鎖短爆發與複寫延遲、JVM 執行緒（Micrometer）[#1181](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1181) [#3770](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3770) [#4328](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4328)。
- **比值化與 HA-aware**：MariaDB 連線、Oracle process／PGA 改為佔上限 %，DB2 deadlock 改每 5 分鐘次數，JVM GC 改 `jvm_gc_time_percent`，RabbitMQ 節點記憶體逐節點量；MongoDB／MariaDB 存活改 HA-aware 三層 [#3778](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3778) [#1320](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1320) [#4116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4116)。
- **告警身分穩定**：規則不再 join `tenant_metadata_info`，`runbook_url`／`owner`／`tier` 改為 annotation；每條租戶告警必填 `maintenance: mute｜page`；`ContainerCrashLoop` 涵蓋重啟迴圈、`NodeNotReady` 加 `keep_firing_for` [#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483) [#3309](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3309) [#1177](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1177)。
- **可訂閱的「沒設定閾值」提醒**：`unset_thresholds` filter + `<Pack>ThresholdNotConfigured`；tablespace 歸屬 `_partition_owners`（ADR-040）[#1175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1175) [#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)。
- **移除讀不到資料或語意錯誤的告警**：Kafka 三條、`ClickHouseHighMemoryUsage`、`JVMPerformanceDegraded`、11 條無消費者的 recording rule；缺席告警統一為 `TenantExporterAbsent` [#3783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3783) [#4116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4116) [#3618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3618)。

### 多叢集與抓取拓撲

- **叢集身分**：每台 Prometheus 設 `external_labels.da_cluster`；rule pack 聚合保留 `da_cluster`、告警逐（租戶, 叢集）一條；`byo-check`／`federation-check` 檢查叢集身分，`external_labels` 寫 `tenant` 會被擋 [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097) [#4434](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4434)。
- **exporter 存活逐「租戶 × 種類」**：租戶以 `_expected_exporters`（取代 `_metadata.db_type`）宣告 exporter 種類，可寫 `種類@叢集`；`TenantExporterAbsent`／`ReplicaDown`／`Undeclared` 逐種類判斷 [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097) [#3771](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3771) [#3737](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3737)。
- **抓取契約統一**：租戶 exporter 一律 `job="tenant-exporters"`（照舊 BYO／Operator 文件設定的健康租戶原本持續被 critical page）；平台元件以 Service label `dynamic-alerting.io/scrape: platform` 被 `platform-components` job 逐 pod 抓取，副本掛掉看得到 [#3720](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3720) [#1425](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1425) [#4582](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4582)。
- **基礎設施指標只以 `namespace` 標租戶**，三種安裝方式一致，Operator 安裝上 `CustomRecipeDiskInert` 不再誤報 [#4178](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4178)。
- **工具逐叢集判定**：`backtest`、`threshold-recommend`、`diagnose` 逐（租戶, `da_cluster`）判定，兩個叢集中一個沒有 exporter 時不再回 `healthy` [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)。

### threshold-exporter 與平台自我監控

- **設定壞掉時有持續訊號**：`ConfigScanFailing`、`ConfigPlatformFilesUnusable`、`ConfigReloadFailing`、`ConfigFilesUnreadable`／`ConfigDefaultsUnusable`、`BuiltinDefaultsDigestMismatch` 與載入規模指標 [#2452](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2452) [#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592) [#3831](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3831)。
- **告警平面存活性（ADR-025）**：`Watchdog`、`CronJobLastRunFailed`，每條平台告警帶 `runbook_url`；平台告警加 `alert_source: platform`、改由 `rule-pack-platform.yaml` 生成，Prometheus Operator 模式下也會跑 [#1242](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1242) [#1203](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1203) [#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)。
- **`GET /api/v1/config/identity`**：`patch-config` 以 `config_hash` 驗收，apply 後逐 pod 驗證、失敗即回滾 [#2069](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2069) [#1950](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1950)。
- **`/metrics` 不再整份 500 或送錯值**：維度 key 換 label 順序撞 series、`_custom_alerts` 同形重複、兩次 reload 交錯倒退回舊設定、新舊拼法互蓋等修正，da-guard 以 `metrics_not_gatherable` 事前擋下 [#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031) [#2122](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2122) [#2368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2368)。
- **chart**：預設 startupProbe、資源落在 release namespace、`thresholdConfig.existingConfigMap` 與 `values.schema.json`；`configValidation.enabled` 定期對線上 ConfigMap 跑 `validate-config` [#2153](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2153) [#1425](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1425) [#3353](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3353)。
- **效能與時鐘**：多租戶共檔每檔只解析一次、大型 YAML 解析由平方級改線性；`pkg/config` 不再讀牆鐘，時點一律由呼叫端給 [#2153](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2153) [#2681](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2681) [#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)。

### tenant-api：信任邊界與身分（ADR-027）

- **API 只在 Unix socket、經 pod 內 oauth2-proxy**：TCP 8080 只剩 `/health`、`/ready`、`/metrics`；portal 移入 tenant-api pod，oauth2-proxy 依路徑分流 [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040)。
- **RBAC 一律強制**：範圍軸無 open／shadow 模式、空 `_rbac.yaml` 拒絕存取；依 claim 與組織授權（`match:`、`org-scope:`），平台管理員可做 access-report／what-if 試算 [#962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/962) [#3160](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3160) [#2520](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2520)。
- **寫入隔離**：租戶分 API 管理與 git 管理（共用檔回 409 `TENANT_GIT_MANAGED`），`PUT` body 只能宣告自己，parse 前即有大小上限 [#3062](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3062) [#3064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3064) [#1681](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1681)。
- **不洩漏**：receiver 憑證遮罩；`/events`、`/prs`、群組、task 逐租戶過濾；錯誤與 `/ready` 不回原文 [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) [#3123](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3123) [#1700](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1700)。
- **fail-closed 啟動**：PR 模式以最新 base 判寫入範圍、AccountID 高水位防帳本被蓋回舊版、git 設定有 filter／diff／merge driver 時拒絕啟動 [#2857](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2857) [#2928](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2928) [#3175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3175)。
- **federation token 自助管理**：Tenant Manager 可簽發、列出、撤銷 federation token；token 只替 conf.d 宣告的租戶簽發 [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040) [#4601](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4601)。

### tenant-api：寫入平面

- **產生器容器把關每筆寫入**：commit 前把 base 與完整內容送 `da-tools generator-service` 判定（`generate-routes --validate --strict` + 鍵判決），容器自檢通過才 `ready`；宣告支援規模 2500 租戶，以 `GeneratorTreeNearSupportedSize` 告警與每週量測守住 [#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903) [#2902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2902) [#3354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3354)。
- **批次全有全無**：`/tenants/batch` 與 `/groups/{id}/batch` 在暫存 worktree 逐筆套用、全過才寫一個 commit；新增批次 `unset` [#2900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2900) [#2339](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2339) [#2341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2341)。
- **state store**：群組、views、federation 白名單與 AccountID 帳本搬出 conf.d，存 ConfigMap `tenant-api-state`（CAS 寫入）；新增 `tenant-api state show`／`state restore`／`config check` [#2856](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2856) [#2884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2884)。
- **錯誤契約**：錯誤一律 JSON 信封、一碼一處理，`tenant-api-errors.json` 由 `make error-contract` 產生，可重試錯誤補 `Retry-After` [#3202](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3202) [#3226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3226) [#3272](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3272)。
- **chart 部署的寫回終於送達 exporter**：chart 原本不傳 `--write-mode`，一律 `direct` 且不 push、重啟即失；`writeBack.mode` 改必填，可由 chart 啟用 PR 模式 [#2855](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2855)。
- **寫入不再靜默遺失或錯寫**：驗證移入寫入鎖（並行寫入可能留下一 id 兩檔）、超過上限原本截斷後照寫、PR 分支殘留時 direct 寫入落錯分支、直寫蓋掉外部 commit、`tenant_api_writes_total` 恆為 0 [#1681](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1681) [#2778](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2778) [#1535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1535)。
- **租戶集合與 exporter 一致**：列表與 `GET` 涵蓋子目錄與共檔租戶（唯讀），寫入範圍讀宣告檔的標記 [#4623](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4623) [#4628](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4628)。

### Federation、日誌彙整與 Vector

- **租戶日誌聯邦（ADR-021）**：logs token、`AccountID` 分區、自選可見欄位；`_log_projection` 由帳本與 conf.d 產生 Vector 設定，投影收成單一 sink `vl_tenant` 並每租戶限流 [#609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/609) [#4212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4212) [#4489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489)。
- **撤銷 tamper-evidence（ADR-028）**：`federation-reconciler` chart 對帳並告警；撤銷在文件化拓撲（store 與 gateway 不同 namespace）下原本從未生效，新增 `federation.store.namespace` 與 `FederationGatewayRevokedSetMissing` [#924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/924) [#1313](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1313)。
- **VictoriaLogs 前加 vmauth**，NetworkPolicy 由 `auth.consumers` 渲染；federation-gateway 每 token 並發上限、租戶日誌查詢須帶 `limit`、每租戶限流不再逐出租戶 [#1295](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1295) [#2789](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2789) [#4593](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4593)。
- **default-deny namespace 下連得出去**：federation-gateway、federation-proxy、chargeback-aggregator 補 egress [#1295](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1295) [#3807](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3807)。
- **租戶日誌分區靜默清空修正**：Vector origin spoof guard 比錯欄位形狀，所有合法 audit 列被判 `suspicious_audit` [#1293](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1293)；audit metrics sidecar 由 mtail 改 Vector [#1278](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1278)。

### da-tools CLI 契約與工具

- **結束碼 0/1/2 全面一致**：「沒能檢查」一律 2——crash、stdout 寫不進去、外部系統沒回答、旗標有給但值不可用；0/1/2 以外的碼須登記 [#3611](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3611) [#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090) [#1556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1556)。
- **`--json` stdout 只放工具自己的文件**（唯一編碼器）；輸入旗標宣告式判定、輸出分 operator 輸出與 repo 生成物兩個入口 [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) [#3755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3755) [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)。
- **沒量成不再報全綠**：`alert-quality`、`opa-evaluate`、`batch-diagnose`、`backtest`、`threshold-recommend` 在 Prometheus／Alertmanager／OPA 沒回答時改回 2，而非 GOOD 或「All policies passed」[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133) [#3065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3065) [#2724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2724)。
- **`config-diff` 改比渲染結果（ADR-037）**：平台預設、profile、根平台檔變更會報出受影響租戶，不再對 `_` 設定變更說「No changes detected」；JSON 為 `da-tools.config-diff/v1` [#1516](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1516) [#1420](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1420) [#2120](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2120)。
- **`lint` 租戶規則隔離**：依語法樹判定 `isolated_label`、`preserved_labels`，`owner`／`expiry` 為必填 annotation [#4136](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4136) [#4098](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4098) [#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275)。
- **閾值治理**：`threshold-govern` 只剩唯讀報告（寫入路徑撤下）；`threshold-recommend` 不再對全 NaN 建議門檻 0、LOW 信心不寫值行；`validate-config` 新增 `no_alert`、`tier_inversion`、`platform_defaults` 列 [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040) [#2956](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2956) [#3591](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3591)。
- **退役**：`blast_radius`（改用 `config-diff`）、`batch-pr`／`da-batchpr`、`discover-mappings`、`metric-dictionary.yaml`、`maintenance-scheduler` [#3230](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3230) [#4228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4228) [#4519](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4519)。
- **出貨映像**：修 `threshold-recommend`／`govern` 缺模組、`init --ci gitlab` 產出的 job 每個子命令都 `Tool script not found` 等執行期缺陷；映像另含 `amtool`、da-guard、da-read、da-crdecode [#1494](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1494) [#1501](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1501) [#2294](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2294)。

### Portal 與文件

- **bundle 移出 git、去 CDN**：Tailwind 建置時產生、lucide 圖示打包、CSP `script-src` 收窄；入口 bundle 與樣式表改每次重新驗證（原本升級後瀏覽器最多 7 天拿舊版）[#3738](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3738) [#4398](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4398) [#4529](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4529)。
- **401 一律導去登入**，離線與示範資料以橫幅標示且唯讀 [#3306](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3306)。
- **讀閾值改照 exporter**：模擬與 Lint 頁不再 `parseFloat`（`"0x1F"`、`"70:high"` 曾被照模擬）；Rule Pack 詳情與「套用推薦值」改由生成資料提供 [#3865](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3865) [#1226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1226) [#3681](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3681)。
- **文件照抄就能跑**：速查表、cli-reference、遷移與 Shadow Monitoring 快速入門依實跑結果重寫，`check_cli_contract` 以真的 argparse 驗文件指令；BYO scrape 教學不再讓平台告警誤報；文件站 GitHub Pages 長期 404 修復 [#1381](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1381) [#4553](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4553) [#1884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1884)。
- **新文件**：告警最佳實務三篇雙語文章；新 ADR-026、031、032、033、034。

### 供應鏈與安全

- **release 先掃再發布**、Trivy 不可被悄悄停用；已發布版號不可變（內容不同即失敗）[#1278](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1278) [#3870](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3870) [#3848](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3848)。
- **digest pin、每晚三桶 Trivy、GitHub Actions 一律釘 SHA**；Go 1.26.11、映像移除 pip、`apk upgrade` [#902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/902) [#4327](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4327) [#4432](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4432)。
- **第三方映像升版**：Prometheus v3.16.0、Alertmanager v0.34.2、Grafana 12.4.12、Vector 0.61.0 等，fixable HIGH/CRITICAL 大幅下降 [#1243](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1243) [#3520](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3520)。
- **加固**：`SECURITY.md`、jsx-loader XSS 修補；gateway log 不記 query string；輸出中的控制字元印成 `?`、GitHub Actions 標註跳脫，租戶 id 不能再偽造 `::error::` 或 `[PASS]` [#926](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/926) [#2469](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2469) [#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)。
- **發布閘門**：未發布 draft advisory、advisory patched 版號、`chart-image-flags`、只能釘已發布的第一方映像 [#1755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1755) [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477) [#4483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4483)。

### Breaking changes / Upgrade notes

> 每條：改了什麼 → 誰受影響 → 要做什麼。完整欄位、錯誤碼與遷移步驟見各 issue。

#### 升級前先做

- **元件同版升級**：exporter、da-tools 映像、tenant-api 與產生器映像之間的契約已升版（`da-guard.key-verdict/v6`、`served-values` v6、內建層摘要）；混用時工具 rc 2 → 一起升級 [#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703) [#3943](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3943)。
- **先以新版 da-guard 驗 conf.d**：exporter 不再服務 parse-tree 讀不了的檔（多份文件、`!!binary`、重複鍵、非 UTF-8 檔名等），讀寫 conf.d 的工具遇到會被點名的路徑一律 rc 2 → 升級前在 CI 跑 `da-tools guard defaults-impact`，修好 exit 3／4 列出的路徑 [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206) [#2123](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2123)。
- **平台預設改內建**（本版內建預設表摘要 `981b5923a866`，含 `jvm_gc_time_percent` 等鍵的啟用變更）：Helm `thresholdConfig.defaults` 改為空，`init`／`scaffold` 不再寫 registry 閾值鍵；配舊 exporter 時平台值不送 → chart 與 exporter 映像一起升，既有樹跑 `da-tools migrate-builtin-defaults` [#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832) [#3924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3924)。
- **Python 工具需要 Go reader**：`validate-config`、`generate-routes`、`describe_tenant`、`backtest`、`config-diff` 等找不到 da-guard／da-read／da-crdecode 即 rc 2 → 在 repo 外跑工具的人用 da-tools 映像，或設 `$DA_GUARD_BINARY`／`$DA_READ_BINARY`／`$DA_CRDECODE_BINARY` [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)。

#### Helm chart 與部署

- **tenant-api：產生器容器必備**：pod 固定帶一個跑 `generator-service` 的 da-tools 容器（chart 預設已釘本版映像）；`policy.unavailableOpen` 移除 → 刪掉該 key；若覆寫過 `generator.image`，要指向含 `generator-service` 的映像 [#2902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2902) [#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)。
- **tenant-api：`writeBack.mode` 必填、`--write-mode pr` 改 `pr-github`**：原生 K8s manifests 刪除；chart 改單一版號（`appVersion` == `version` == `tenant-api/v*` tag）→ 改用 `helm/tenant-api`；PR 模式需 `https://` 無帳密 `gitRepoUrl` 與 `writeBack.token.secretName`，`direct` 另設 `writeBack.directAcknowledgeNotDelivered=true` [#2855](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2855) [#1594](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1594)。
- **tenant-api：`values.schema.json` 拒收已移除的 key**：`oauth2Proxy.enabled`、`humanSocket`、`machineIdentity`、`rbac.*ScopeEnforce`、`confDir.type=hostPath`、帶小數的數值 env 讓 install／upgrade 失敗 → `helm get values` 匯出、刪掉這些 key後以 `--reset-values` 升級；hostPath 改 `confDir.pvc.existingClaim` [#1594](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1594) [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040)。
- **tenant-api：oauth2-proxy 改 `--alpha-config`**：client ID 改 `oauth2Proxy.clientID`、`cookieSameSite` 只收小寫、不再注入 `X-Forwarded-User`；4180 埠的 `/health`、`/ready` 要求登入 → 外部負載平衡器與監控改探 `/ping` [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040)。
- **tenant-api：state store 與拒絕啟動的設定**：必填 `--state-store`（開 `networkPolicy.egress` 時在 `extraEgress` 放行 K8s API）；federation 帳本空白或被蓋回舊版、git 設定有 filter／diff／merge driver（git-lfs、git-crypt）、空字串或打錯字的 `TA_*`、布林寫 `yes`／`on` 都拒絕啟動 → 首次啟動自動匯入舊檔，帳本問題跑 `tenant-api state restore` [#2856](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2856) [#3175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3175)。
- **da-portal chart 只剩純靜態部署**：`oauth2Proxy`、`ingress`、`portal.*` 等 key 讓 upgrade 失敗；`helm/recipe-preview` chart 刪除（改為 tenant-api 的 `recipePreview` 容器）→ 登入入口改到 tenant-api 的 Ingress，刪 key 後以 `--reset-values` 升級 [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040)。
- **threshold-exporter chart**：資源改落 release namespace（原寫死 `monitoring`）；`values.schema.json` 拒收 `rules.operator.ruleLabels` 等已移除 key；預設 startupProbe；`max_metrics_per_tenant` 只認根 `_defaults.yaml` → 非 monitoring 安裝預期 namespace 搬移與短暫重複 series，刪舊 key 改用 `operator-generate` 旗標 [#1425](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1425) [#2073](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2073)。
- **分層 conf.d 的出貨方式**：`thresholdConfig.pathEncoded` 預設開；`threshold-config` 只支援 server-side apply；`make configmap-assemble` 改跑 `da-guard confd-split`（`configmap_assemble.py` 刪除、單檔上限 512 KiB）並對內建範例樹硬擋 → 自行 apply 者加 `argocd.argoproj.io/sync-options: ServerSideApply=true`、改 `kubectl apply --server-side --force-conflicts`，先 apply 切片再以產出的 `values.yaml` 跑 `helm upgrade` [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477) [#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)。
- **VictoriaLogs 前加 vmauth、預設 `auth.mode: enforce`**；NetworkPolicy 改由 `auth.consumers[].from` 渲染 → 所有消費端沒帶帳密收 401、Vector 直接丟資料 → 先設 `auth.mode: observe`、為每個消費端在 `auth.existingSecrets` 指名 Secret 並補 `from`，確認後拿掉 observe[#1295](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1295)。
- **helm/vector**：須裝在獨立 privileged namespace；env 插值開啟（未提供的變數讓 pod 起不來，字面 `$` 寫成 `$$`）；投影改由帳本與 conf.d 產生，`tenantProjections` 與 `VectorProjection*` 告警移除 → 設 `logProjection.enabled`、租戶寫 `_log_projection: enable`，matcher 改對 `LogProjection*`／`VectorNotStarting`；Vector 0.61 的 `buffer_events`／`buffer_byte_size` 改名 `buffer_size_events`／`buffer_size_bytes` [#1018](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1018) [#4212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4212)。
- **helm/vector 0.16.0 單一 sink `vl_tenant`**：`tenantProjectionBufferMaxEvents` 移除，新必填 `tenantProjectionBufferTotalEvents`、`tenantProjectionRatePerTenant`；每租戶最壞長期平均變 2 倍額度 → `--reuse-values` 升級加 `--set tenantProjectionBufferMaxEvents=null --set tenantProjectionBufferTotalEvents=10000 --set tenantProjectionRatePerTenant=640`，chart 與產生器映像一起升 [#4489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489) [#4592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4592)。
- **helm/vector 0.17.1（0.17.0 起）：log-projection 經 threshold-exporter chart 的索引讀 conf.d 切片**：`logProjection.confd.configMapName` 移除，改 `logProjection.confd.indexName`（預設 `threshold-config-index`）；vector chart 不再在 conf.d namespace 建 Role，改由 threshold-exporter chart 的 `logProjectionReader`（預設關）渲染索引 ConfigMap 與只讀所掛名稱的 Role；tenant-api `log-projection` 的 `--confd-configmap` 換成 `--confd-index` → 先在 exporter chart 開 `logProjectionReader.enabled` 並設 `logProjectionReader.namespace`，再升 vector chart、同一次把 `logProjection.generator.image` 設成本版 tenant-api（舊版不認得 `--confd-index`）[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)。
- **federation-gateway**：audit sidecar 由 mtail 改 Vector（`auditLog.mtail` 改 `auditLog.metrics`），sidecar 映像 tag 改變、未 rebuild 會 ImagePullBackOff；egress 只放行 DNS 與 upstream namespace；每 token 並發上限預設 4（429）；`/select/logsql/query` 須帶 `limit`（上限 1000）；`rateLimit.perTenant.maxDynamicDescriptors` 移除 → 升級前 rebuild 並 push 映像、設 `networkPolicy.upstreamNamespace`、通知租戶；先升 tenant-api、等一個 token 效期再升 gateway [#1278](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1278) [#2789](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2789)。
- **federation-proxy、chargeback-aggregator 限制 egress**（chargeback 改 distroless、無 shell）；跨 namespace 安裝 federation 須設 `federation.store.namespace` → 照 gateway 同規則設 namespace／port [#3807](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3807) [#1313](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1313)。
- **參考部署與第三方映像**：Prometheus 補 `config-reloader`（rolling update 會讓 `emptyDir` 的 TSDB 歷史歸零）；Alertmanager v0.34.2 `api/v2` 不送 CORS header、拒絕 host 帶第二個冒號的 `proxy_url`；Grafana 關掉 4 個 Drilldown app plugin → 排維護窗；跨源直連加 `--web.cors.origin`，`proxy_url` 改單一 port [#1246](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1246) [#1243](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1243)。
- **`da-tools init` 產物**：`DA_TOOLS_IMAGE` 改版號 tag、`helm upgrade` 固定 `--version`、CI 範本加 `--strict`、`--deploy helm` 改切片部署（寫入切片前先驗 chart 認得 `thresholdConfig.configMaps`、PR 階段試切一次；GitLab 多一個 `check-chart` job）；沒有 `.da-init.yaml` 時不覆寫既有檔；`*_critical` 改放各租戶檔 → 已產生的專案不會自動更新，自行搬 `*_critical` [#2900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2900) [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477) [#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570) [#1218](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1218)。

#### Prometheus 抓取與叢集身分

- **每台 Prometheus 必須設 `global.external_labels.da_cluster`**（Operator 寫 `spec.externalLabels`；單叢集也要、HA pair 同值）→ 加上該行；新舊告警會並存到舊的過期 [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)。
- **`tenant` 不再來自 relabel**：`external_labels` 寫 `tenant` 被擋；平台 Prometheus 不再把 cAdvisor／kubelet 的 `namespace` relabel 成 `tenant`；OOM、CFS throttle 告警需更新 cAdvisor keep-list → 自訂規則改寫 `namespace="<租戶>", tenant=""`，移除自建 relabel [#4434](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4434) [#4178](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4178)。
- **租戶 exporter 抓取一律 `job="tenant-exporters"`**：BYO 教的 `tenant-db-exporters` 或以 Service 名當 job 的 Operator 部署會被判缺席 → 改名並用 `role: endpointslice` + `keepequal`、不覆寫 `instance`（需 Prometheus ≥ 2.41）；依 `instance` 的 silence 改用 `tenant` [#3720](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3720)。
- **平台元件由 `platform-components` job 逐 pod 抓取**（Service label `dynamic-alerting.io/scrape: platform`）：需 `endpointslices` 讀權限、series 多 `pod` label；舊文件的 `dynamic-thresholds` job、Service 靜態 target 與 exporter TLS 旗標都不成立 → 先升三個 chart 再改 Prometheus job（反序會讓平台告警靜默失效），限制租戶建立帶此 label 的 Service，自寫規則加 `max without(instance, pod)` [#1425](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1425) [#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)。
- **rule pack 逐叢集計算**：中央評估多叢集時加總型閾值改對單一叢集比較 → 重估閾值 [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)。

#### conf.d 語意與閾值

- **數字文法收窄**：閾值與 custom alert `threshold:` 以原文讀、只收十進位有限數（`0x1F`、`1_000`、`NaN` 拒收）；severity 後綴只收 `warning`／`critical`；被拒的值改送平台預設、`merged_hash` 變一次 → 改寫；同時寫 `70:Critical` 與 `<key>_critical` 會讓整個 `/metrics` 500，先跑新版 da-guard 再升 exporter [#3457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3457) [#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071)。
- **`X: disable` 連帶關掉 `X_critical` 與所有 `X{…}`** → 想只留 critical 的租戶改寫 `X: "N:critical"` 並刪掉 `X_critical`（兩者並存整份 `/metrics` 失敗）[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)。
- **null 等於沒寫、根 defaults 形狀**：根 `defaults:` 寫 null 不再送出門檻 0；數值須包在 `defaults:` 底下，`defaults:` 底下的 `_routing*` 與未註冊 `_` 鍵報錯；同目錄多個 `_defaults` 拼法只讀 `.yaml` → 根層給數字或列 `optional_overrides:`、`_routing` 改寫成頂層 `_routing_defaults:` [#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518) [#2386](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2386)。
- **子目錄 `_defaults.yaml` 不再帶保留鍵**（`_state_*`、`_silent_mode`、`_severity_dedup`、`_metadata` 等），exporter 不套用；子目錄給根層未宣告的 key 報 `subtree_default_undeliverable` → 把值搬進各租戶條目，key 宣告在根 defaults 或 `optional_overrides:` [#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388) [#3295](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3295)。
- **保留鍵只收讀得懂的純量／結構**：寫成時間窗或 `expires:` 排程報 `schedule_unread`；`_state_<filter>` 只有 `enable`／`disable`；`"yes"`、純量 `"target: critical"`、字串形 `_metadata`／`_custom_alerts` 不生效；非 RFC3339 的 `expires` 忽略整筆（以錯誤格式靜音的租戶開始收通知） → 依訊息改寫 [#3269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3269) [#2000](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2000)。
- **週期維護改 `weekdays` + `window`**：舊 `cron` + `duration` 不再開啟維護；`maintenance-scheduler` 子命令與 CronJob 移除 → 改寫並刪掉已部署的 scheduler [#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)。
- **維度鍵需宣告**：在根 `_defaults.yaml` 的 `dimensions:` 宣告 label，base 須在根 `defaults:` 或 `optional_overrides:`；根層維度鍵改送帶 label 的 series → 非 Helm 渲染根 defaults 的部署升級前加 `dimensions: {container_cpu: [version], container_memory: [version]}` [#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556) [#3475](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3475)。
- **`expires:` 改退回下一層**、新舊拼寫並存只採一行（都採用時新拼寫勝），`merged_hash` 變一次；沒有可退值的 `expires:` tenant-api 擋寫 → 確認退回值、刪掉舊拼寫 [#4263](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4263) [#4253](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4253)。
- **平台檔 `tenants:` 改「平台先套、租戶後蓋」且不得建立租戶**：只靠平台檔宣告的租戶從 `/metrics` 與路由消失 → 補租戶檔 [#1982](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1982) [#2370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2370)。
- **租戶檔規則**：tenant id 須為 DNS-1123 label；檔名須等於 id、一檔一租戶、頂層只能有 `tenants:`；同一租戶寫在兩個檔 rc 1；`conf.d` 底下再放 `conf.d` 不再支援 → 改名（`tenant` label 隨之改變）、攤平佈局 [#2655](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2655) [#3644](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3644)。
- **`_` 命名空間關閉**：未登錄的 `_` 鍵（含拼錯的保留鍵）由 WARN 變 FAIL、不產生 `user_threshold` 列、tenant-api 拒寫該檔；退役鍵在任何一層報 `retired` → 改用登錄表的鍵或替代 key，先改租戶檔再升 tenant-api [#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016) [#3829](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3829)。
- **`_metadata.db_type` 移除、無別名** → 在租戶頂層寫 `_expected_exporters`（宣告即打開 critical 的 `TenantExporterAbsent`，只宣告真的被 scrape 的 exporter）；`platform-data.json` 的 `db_type`、`rule_packs` 改讀 `expected_exporters` [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097) [#4141](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4141)。
- **布林、列舉與字串只依型別判斷**：`"true"`、未加引號 `yes`／`no` 所有模式 rc 1；schema 標為字串的欄位讀成數字（含未加引號閾值 `mysql_connections: 70`）exit 1 → 布林寫 `true`／`false`、字串加引號 [#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906) [#2164](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2164)。
- **熱重載不再保留壞檔的「最後正確值」**：壞檔或刪檔的租戶從 `/metrics` 移除 → 非原子寫入 conf.d 的部署改用暫存檔 + rename [#1980](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1980)。

#### 路由產生器

- **fragment 模式移除**：不帶模式旗標 rc 2、`--apply` 改為合併；base 帶生成標記或 `tenant-*` receiver rc 1 → 刪掉貼進去的 fragment，改 `--output-alertmanager --base-config` 或 `--output-configmap`，首次 `--apply` 前把設定放進 key `alertmanager.base.yml` [#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211)。
- **Operator 路徑不再產 AlertmanagerConfig**，`operator-manifests/` 刪除 → 改用 `generate-routes --output-alertmanager` 產出 Secret（key `alertmanager.yaml`）並設 `spec.configSecret`，以 `kubectl delete alertmanagerconfig -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting` 刪舊 CR；PrometheusRule 用 `operator-generate --components rules` [#3572](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3572) [#3427](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3427)。
- **寫出前由 Alertmanager 判定**：Alertmanager 會拒收或違反平台不變式（如 inhibit 讓租戶靜音平台告警）rc 1、沒有 `da-read` rc 2、`/-/reload` 失敗 rc 2；旗標誤用與 `--base-config` 不可用一律 rc 2 → 確保有 `da-read`，cron 的 `--apply` 加 `--yes` [#2219](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2219) [#2817](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2817)。
- **`--apply` 改 `kubectl replace` 只換兩個 key**：這兩個 key 由 Argo CD／Flux／Helm 管理時 rc 2 → 二擇一由單一工具管理 [#3900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3900)。
- **severity dedup 改兩條逐叢集的全域 inhibit rule**：來源留著舊去重規則時 rc 1 → 重新產生並刪掉舊規則；要每叢集各一則通知，把 `da_cluster` 加進 `group_by` [#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899) [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)。
- **receiver 驗證收緊**：PagerDuty `service_key`／`routing_key` 恰好一個、email `from` 必填、type 不正規化大小寫、同名 receiver rc 1 → 修正 receiver [#2137](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2137) [#2180](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2180)。
- **明文憑證與 `_file`／`_ref` 拒收**（`--validate` rc 1、tenant-api 422）；`watchdog-heartbeat` 改掛 `/etc/alertmanager/secrets/watchdog-heartbeat/` → 跑 `da-tools migrate-credentials` 並依 SOP 輪替 [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) [#3257](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3257)。
- **不讀的鍵改點名**：`continue`、`mute_time_intervals`、`matchers`、拼錯的 `_routing*`、寫在不讀位置的路由、扁平 `_routing_receiver_type` → 升級映像後 CI 的 `--validate --strict` 會轉紅，照訊息刪除或改寫 [#2960](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2960) [#2983](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2983)。
- **型別與寫法**：`group_by` 須為 list；時長只收 Alertmanager 寫法（`1.5h` 拒收）；`_routing` 非 mapping 不再靜默走 defaults（停用寫 `'off'`）；`routes[].match` 值須為字串 → 依訊息修正 [#3284](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3284) [#2490](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2490)。
- **domain policy**：`--strict` 下違規 blocking 且涵蓋 overrides；policy 不可用時所有模式拒收；`domain_policies:` 只能寫在 `_domain_policy.yaml`；`--policy` 只收 `allowed_domains`／`min_generator_version`／`shared_secrets`（lint 改 `--lint-policy`），沒寫 `allowed_domains` rc 2 → 拆檔、搬檔、補 `allowed_domains: []` [#2244](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2244) [#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116)。
- **`routes:`、`require_critical_escalation`、`_routing_enforced` 開始生效**：`{{tenant}}` 對每個租戶產生 NOC 路由（首次載入時觸發中的群組重新通知一次）；`match` 必須是非空字串 list（寫成 mapping 時原本 NOC 收全部告警）；override 改放租戶主路由底下、custom 告警照子路由分流 → 改寫 `match: ['severity="critical"']`，確認新落點 [#2245](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2245) [#2989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2989)。
- **migrated 告警走影子路由**：`da_migrated="true"` 預設不通知、不當 inhibit source → 切換完成的租戶寫 `_routing_migrated: active`，自寫 inhibit 加 `da_migrated=""` [#4277](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4277) [#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)。
- **輸出與訊息**：validate-config `schema` 列移除（`routes` 列即 `--validate`，無 route 的租戶 WARN→FAIL）；Alertmanager 拒收理由預設不印原文（`--show-loader-reason`）；YAML 一律以 libyaml 寫出 → 讀 `--json` 的 CI 改讀 `routes`，GitOps 生成檔預期一次格式 diff [#3788](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3788) [#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)。
- **`explain-route`／`test-notification`**：`--trace` 需要 `amtool`、JSON 移除 `inhibited`；`test-notification` 只測實際產出的 receiver（新狀態 `NOT_RENDERED`、`CONNECTION_ERROR`），`--ci` 0→1 → 更新解析 [#2293](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2293) [#3076](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3076)。

#### Custom Alerts

- **編譯器照 exporter 送出**：profile 與根 `_defaults.yaml` `tenants:` 的 recipe 開始產生規則；`_defaults.yaml` 頂層 `_custom_alerts` 不再編譯且報 error；`--max-custom-recipes` 移除 → 預期新告警，頂層 `_custom_alerts` 搬到 profile [#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042) [#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341)。
- **上限與契約收緊**：超過 20 列 exit 0→1；`name` 須符合 `^[a-z][a-z0-9_]*$`；ratio 必填 `denominator_metric`；`quantile` 寫成字串；selector 不能釘 `le`；編不過的 `selectors_re` 拒收 → 修正條目與流水線 [#3229](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3229) [#4289](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4289)。
- **逐叢集判定**：序列帶 `da_cluster` 時 `rate`／`ratio`／`forecast`／`slo_burn_rate` 不再跨叢集合算、告警多 `da_cluster` label（視為新告警）→ 預期觸發與 dedup 變化 [#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)。
- **依租戶投遞**到 `tenant-<name>` receiver（沒有有效 `_routing` 維持 `custom-alerts-firehose`）；送不出去的 page-mode 告警在 `--strict` 下 rc 1 → 確認新落點 [#1092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1092) [#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211)。

#### Rule Packs 與告警（升級後可能新響、停響或改名）

- **移除的告警**：`ClickHouseDown` 與四條 per-db `*ExporterAbsent`（改 `TenantExporterAbsent` + `pack`）、Kafka 三條、`ClickHouseHighMemoryUsage`、`JVMPerformanceDegraded`（無替代）→ 改 route／inhibit／silence matcher [#3618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3618) [#3783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3783)。
- **改名與 label 變化**：`MariaDBHighCPU` → `MariaDBHighThreadsRunning`；單節點 `<DB>Down` 降 warning、新增 `<DB>ClusterDown`／`<DB>NoPrimary`；MariaDB／MongoDB `metric_group` 改名；`ContainerCrashLoop` 不再帶 `namespace`、`reason` → 升級前讓路由與 silence 同時匹配新舊值 [#1231](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1231) [#3658](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3658)。
- **告警 label 改變**：`runbook_url`／`owner`／`tier` 改 annotation、新增必填 `maintenance: mute｜page`、平台告警加 `alert_source: platform`；觸發中的告警會 resolve 再觸發、`for:` 重算 → 依這些 label 路由的設定改用 `tenant`，在維護窗套用 [#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483) [#3309](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3309)。
- **recording rule 改名或移除**：11 條無消費者的 rule、`tenant:kafka_under_replicated_partitions:max` → `:sum`、`ha_replicas_degraded:core` → `:by_kind`、`tenant:rabbitmq_consumers:max` → `:min`、`tenant:pg_deadlocks:rate5m` 等 → 自建查詢與 dashboard 改讀新名稱 [#1204](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1204) [#3770](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3770)。
- **退役並換成比值的 key（無 alias）**：`mysql_connections`、`oracle_process_count`、`oracle_pga_allocated_bytes`、`db2_deadlock_rate`、`jvm_gc_pause`（換新 key 前沒有 GC 告警）；`mysql_threads_running` 不再有平台預設 → 依 baseline 重訂值 [#3778](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3778) [#1320](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1320)。
- **新預設出貨的閾值**：ES 磁碟／heap、Oracle tablespace 與 process、RabbitMQ 節點記憶體（80→90）、DB2 log／tablespace、`DB2StoragePathAlmostFull` → 不要就設 `disable`，先用 `da-tools backtest` 重播 [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) [#3929](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3929)。
- **開始依門檻觸發**：Kafka under-replicated（滾動重啟時 critical 可能觸發）、PostgreSQL 複寫延遲／連線使用率／死鎖、`ClickHouseReplicationLag`、JVM 執行緒與 heap → 先以實際讀數校閾值，重啟時開維護窗 [#3770](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3770) [#4354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4354)。
- **可能新收到的平台告警**：`TenantExporterReplicaDown`、`TenantExporterUndeclared`（補 `_expected_exporters`）、`ContainerMetricsMissing`／`PodStateMetricsMissing`、`TenantProjectionStampMissing`、`CustomAlertReplicasDisagree` [#3737](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3737) [#3771](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3771)。
- **16 組 critical 層與去重**：設了 `<base>_critical` 的租戶 critical 觸發時同組 warning 預設被抑制 → 不要就設 `_severity_dedup: "disable"`；`NodeNotReady` 加 `keep_firing_for: 10m`，解除晚 10 分鐘 [#3658](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3658) [#1177](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1177)。
- **exporter 要求**：Oracle／DB2 改 query-exporter（需授權）；RabbitMQ 改讀 `rabbitmq_prometheus` plugin、不再支援 kbudde/rabbitmq_exporter；MongoDB、postgres_exporter 需指定旗標；JVM 需 jmx_exporter ≥ 1.0；mysqld_exporter 開 `global_variables` → 依 pack 文件重新部署 exporter 與 `rule-packs/exporters/*.yaml` [#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833) [#4354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4354)。
- **平台告警與訂閱**：平台告警由 `rule-pack-platform.yaml` 生成、多副本只響一次且不帶 `instance`／`pod`，各 chart 新增 `serviceMonitor.enabled`；`<Pack>ThresholdNotConfigured` 要在 `_defaults.yaml` 加 `unset_thresholds` filter 才會收到 → 更新 route／silence [#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595) [#1175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1175)。

#### tenant-api API

- **API 只在 Unix socket**：8080 帶身分 header 一律 400；`TA_MACHINE_IDENTITY_*`、`X-DA-Write-Source` 移除 → 經 8080 呼叫 API 的元件改走 oauth2-proxy [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040)。
- **RBAC 一律強制、嚴格解析**：零規則拒絕所有存取；`--rbac-empty-open`、`--rbac-*-scope-enforce` 移除；`_rbac.yaml` 未知欄位或空 `match:` 載入失敗；帶 org-scope 的 `"*"` admin 做 views、access-report、federation policy 一律 403；不再信 `X-Real-IP` → 升級前跑 `tenant-api config check` 補標記 [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040) [#962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/962)。
- **API 管理與 git 管理之分**：共用檔、頂層有其他 key 的檔、子目錄與共檔租戶的寫入一律 409（`TENANT_GIT_MANAGED`、`TENANT_DECLARED_ELSEWHERE`），`PUT` body 只能宣告 `{id}` → 改走 git 或把租戶拆成單一檔 [#3062](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3062) [#4623](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4623)。
- **寫入限制**：`_` 開頭 id 與 `batch` 保留；租戶文件 64 KiB、batch 256 KiB、超過 `TA_MAX_BODY_BYTES` 一律 413；patch 最多 1000 key [#1681](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1681) [#2778](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2778)。
- **寫入由產生器判定**：`POLICY_VIOLATION`／`POLICY_UNAVAILABLE` 移除，改 422 `GENERATOR_FINDINGS`、429 `GENERATOR_BUSY`、503 `VALIDATOR_UNAVAILABLE`→ 更新錯誤處理 [#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903) [#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267)。
- **錯誤契約**：錯誤一律 JSON 信封、409／503 依情境拆成具名錯誤碼；`INTERNAL_ERROR` 不回原文、`GET /ready` body 只剩 `status`／`reason` → 依 `tenant-api-errors.json` 的 remedy 處理，原文改看 server log [#3202](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3202) [#3226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3226)。
- **批次全有全無**：任一筆被拒整批 422、其餘 `not_applied`；group batch 在 PR 模式合成一支 PR、忽略 `?async=true` → 依賴部分成功的呼叫端修正後重送整批 [#2900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2900) [#2339](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2339)。
- **直寫與 PR 模式**：檔案與 HEAD 不一致回 409 `TENANT_FILE_DIRTY`；PR 模式 push 失敗回 503 `GIT_PUSH_FAILED`、以最新 base 判寫入範圍；分支名改 `tenant-api/<租戶>/<UTC 秒>-<12 位十六進位>` → 先 commit 外部改動 [#1535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1535) [#1724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1724)。
- **遮罩與可見性**：沒有寫入權者看到 `<masked: write permission required>`；`/events`、`/prs` 逐租戶過濾（批次 PR 的 `tenant_id` 改空、新增 `tenants`）；看不到的 group、他人的 task、無權撤銷的 token 回 404，空群組只給 platform admin [#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) [#3123](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3123)。
- **讀不到根目錄平台檔時，寫入範圍也視為未標記**：每個租戶的 `_metadata` 改當未知——只有 RBAC 規則不限制 environment／domain 的 caller 通過寫入範圍判定，會改到標記的寫入（整檔寫入、動到範圍欄位的 batch 操作）只放行不受任何範圍限制的平台管理員；先前只用租戶檔的 `_metadata` 判定 → 平台檔讀不到時先修好平台檔再寫 [#4648](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4648) [#2370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2370)。
- **端點與欄位**：`POST /api/v1/tenants/{id}/recipe-preview` 取代 `GET /api/v1/tenants/{id}/access`；`GET /tenants` 的 `db_type` 參數改名 `expected_exporters`，`silent_mode`／`maintenance` 改讀 `config_derived`；federation token 只替已宣告的租戶簽發；OpenAPI 拿掉 `basePath` → 重產 client [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040) [#4601](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4601)。

#### da-tools CLI

- **結束碼**：crash 1→2、stdout 寫不進去 120→2；外部系統沒回答、旗標有給但值不可用、輸入路徑不可用一律 rc 2；`tenant-verify` 1／2 對調修正（1 = 驗證失敗、2 = 沒驗到）→ 把 2 當「沒能檢查」，不要靠拿掉旗標轉綠；依 Emergency Rollback checklist 寫的腳本更新 [#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133) [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393)。
- **工具輸出經過濾**：寫到 stdout／stderr 的 TAB、LF 以外的 C0、DEL、C1 印成 `?`，`GITHUB_ACTIONS=true` 時行首 `::`、行中 `##[` 前插 U+200B；`--json` 與寫成檔案的 JSON 改以 `\u` 跳脫、解析結果不變 → `dx-run` 轉印的顏色碼變成 `?`；`baseline_discovery.py` 進度改為每個採樣一行；非 JSON 的 `-o -` 含控制字元時與檔案不再逐位元組相同；`guard`／`parser` 的 Go binary 不再直連終端，其 stdout 與 stderr 的先後不保證 [#4626](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4626)。
- **`--json` 與輸出檔**：stdout 只有工具自己的文件，不再補 `caller_error` envelope；輸出路徑給 `-`、空值或指向 stdout 一律 rc 2，operator 輸出檔改 `0600` → 先看結束碼再 parse [#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)。
- **移除的命令與旗標**（rc 2）：`batch-pr`、`discover-mappings`、`blast_radius`（改 `config-diff --old-dir <base> --new-dir <pr>`）、`operator-check --config-dir`、`alert-quality --alertmanager`、`gitops-check repo`／`sidecar`、`migrate --no-dictionary`／`--no-ast`、`scaffold_tenant --generate-profile`／`--topology=1:N`、`backtest --git-diff` → 從指令與 CI 刪掉 [#4228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4228) [#3376](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3376)。
- **`threshold-govern` 只剩唯讀報告**：`--apply`、`--tenant-api-url`、`--auth-token` 等 rc 2，CronJob 與 `ThresholdGovernanceStale` 移除 → 刪掉排程 Job [#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040)。
- **`migrate`／`validate`／`cutover` 重做**：`migrate <rules.yml> --tenant X --owner O --expiry YYYY-MM-DD -o <草稿目錄>`；`validate` 改比告警集合（`--old`／`--new` 刪除、新增 `--legacy-prometheus`）；`cutover` 必填 `--config-dir` → 遷移中的客戶依新流程重跑 [#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226) [#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)。
- **`config-diff`**：JSON 改 `da-tools.config-diff/v1`；只改 `_` 設定由 rc 0 改 1；crash 改 rc 2 → 解析 JSON 的腳本更新 [#1516](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1516) [#1420](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1420)。
- **`validate-config` 的列**：`guard_errors` 列出 da-guard 全部 error，`values_not_served`、`policy`、`schema` 等列刪除；新增 `json_schema`、`tenant_file_name`、`tier_inversion`、`root_defaults`；空 `--config-dir` 改 FAIL → `--json` 消費端改讀新列 [#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387) [#2695](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2695)。
- **`lint` 政策**：租戶規則檔須放 `<掃描目錄>/<租戶>/`、selector 須帶 `tenant="<租戶>"`、alert 須有 `owner`／`expiry` annotation；`denied_patterns` 改 `preserved_labels`、`holt_winters` 移出內建政策 → 搬檔、補 annotation、更新政策檔 [#4136](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4136) [#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275)。
- **報告欄位**：`backtest` 以 series 為單位、未收錄的 key 標 `not_backtested`；`threshold-recommend` 新增 `low_confidence_changes`；`analyze-gaps`、`blind-spot`（`db_type` 改 `kind`）、`opa-evaluate`、`rule-pack-diff`（`fields_changed`）輸出改形 → 解析報告的腳本更新 [#3017](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3017) [#4026](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4026)。
- **`patch-config` 與 operator 產物**：`patch-config` apply 後逐 pod 驗收、失敗即回滾（需 `list pods` + `get pods/proxy`），`--exporter-namespace` 預設跟著 `--namespace`；`operator-generate` 預設帶 kube-prometheus-stack selector label、`migrate-to-operator` 改產 `da-rule-pack-<pack>` → 補 RBAC、刪除叢集上的舊名物件 [#1950](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1950) [#2075](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2075)。
- **寫 conf.d 的工具改經 `da-guard write`**：版面重排（字串雙引號、十進位展開）、權限一律 `0644`、一個被拒就都不寫；`deprecate` 以 `--subtree` 取代 `--plane`；`onboard`／`scaffold`／`migrate` 產物改寫進 `-o/.onboard/` 等點目錄；`da_assembler --render-cr` 升級或回滾前清空持久的 `--config-dir` → 預期一次版面 diff，更新讀取路徑 [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206) [#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)。

#### Portal

- **401 導去登入、示範資料唯讀**；portal 部署對 `POST /api/v1/tenants/simulate` 固定回 501；不再依租戶名猜 environment → 在 `_metadata` 寫明 environment [#3306](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3306) [#2830](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2830)。
- **自供靜態檔**：Tailwind 不再載 Play CDN、lucide 打包；入口 bundle 每次重新驗證 → 自訂 `jsx-loader.html` 改連 `assets/dist/tailwind.css`、拿掉 lucide `<script>`；自訂 nginx 在 7 天快取規則前加 `location ~ ^/assets/(?:dist/(?!chunk-)[^/]+\.js|(?:dist/)?[^/]+\.css)$ { expires -1; }` [#4398](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4398) [#4527](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4527)。
- **portal 先前編輯過的 custom alert 不會自動復原** → 檢查被改成 warning 的 severity，對照 git 補回被刪的 `selectors`／`group_by` [#3826](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3826)。

### 貢獻者與 CI

- **合併只走 `make squash-merge`**：繞過它的合併由 main 上的 `Landed commit message` 抓到；必要檢查 `commitlint` 改跑 `pr_preflight.py`，`Self-Review-Pass-2` 改為擋 merge [#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224) [#3935](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3935)。
- **每支 PR 跑全部必要檢查**：移除 `dorny/paths-filter`，被跳過或取消的 gate 判失敗；必要檢查清單以 `.github/required-checks.yaml` 為唯一來源；`Python Tests (3.13)`／`Go Tests (1.26)` 改名不帶版號、`Federation E2E` 新列必要檢查，repo owner 需同步 branch protection [#3756](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3756) [#3696](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3696) [#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)。
- **changelog 片段化**：未發布變更寫在 `changelog.d/` 片段檔，`CHANGELOG.md` 的 `[Unreleased]` 凍結；`make pre-tag` 擋未組裝片段，`changelog-tag-parity` 要求每個 tag 恰一段、日期對齊 [#2102](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2102) [#4396](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4396)。
- **Agent 指引跨 AI 中性化**：skills 與 subagent 角色 SSOT 移到 `.agents/`，`.claude/` 與 `AGENTS.md` 由 `make agent-adapters` 生成並由 drift gate 守住；SessionStart hook 自補閘門 [#1737](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1737) [#1719](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1719)。
- **工具鏈單一來源**：Python 由 `.python-version`（3.14.10）、Node 24、`ubuntu-24.04`，trivy／helm／kind 釘版並由 `test_toolchain_pin_parity.py` 守住；既有 dev container 需 rebuild [#1337](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1337)。
- **新增阻擋**：git-only chart 改內容須升 `version`、未 `helm push` 的 chart 須列 `GIT_ONLY`；coverage 低於 75 轉紅；`open-encoding-audit` 改阻擋；hadolint 等級改由 `check_iac_vibe_rules.py` 決定、WARN 須在 `_iac_warn_baseline.py` 登記；`bypass-lint:` 只認 PR 頁面看得到的最外層段落 [#1269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1269) [#3643](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3643) [#4442](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4442)。
- **pre-push 守衛真的在守**：改由獨立的 `prepush_dispatch.sh` 執行（pre-commit 先讀走 stdin 讓守衛恆印 `Passed`），安裝走 `scripts/ops/install_prepush_hook.sh`；Windows 逃生門 git 失敗回非 0、不再自動刪 lock [#1689](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1689) [#2328](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2328)。
- **bench（ADR-032／039）**：同 runner 成對交錯量測、接受帳本 `.github/bench-accepted.toml`；夜跑 `trend-watch` 移除；nightly race 依耗時分片、每個失敗指紋一張 issue [#1439](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1439) [#3468](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3468) [#3541](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3541)。
- **portal 開發**：`docs/assets/dist/` 移出 git（本機先 `make portal-build`）；設計 token 改 ESLint ratchet（`da/no-tailwind-palette` 等）；代號 lint 擴及 portal 出貨文字與全部 Markdown [#3738](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3738) [#4292](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4292) [#4369](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4369)。
- **追蹤項目一律 `TRK-<issue 號>`**，`trk-index-coverage.yaml` 擋手配新號 [#2106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2106)。

## [v2.9.1] — 安全 hotfix：header-trust NetworkPolicy 硬化 (GHSA-3g2h-rf85-5rrv) (2026-07-02)

Security hotfix，backport 於 v2.9.0 之上。收斂 tenant-api / da-portal 的身分標頭信任面（GHSA-3g2h-rf85-5rrv）——一個叢集內、需 monitoring/租戶 ns 立足點才可觸發的提權面（RED/High，非遠端可利用）。本版包含 Helm chart 與運維文件變更；da-portal 映像不變，tenant-api 映像以更新後的相依套件重建，應用程式碼不變。

### Security

- **tenant-api header-trust 面硬化（GHSA-3g2h-rf85-5rrv）**：內部 8080 埠刻意繞過 oauth2-proxy、盲信 `X-Forwarded-Groups` / `X-Forwarded-Email`，原 NetworkPolicy 僅 namespace 級 → monitoring ns 內任一 pod 可偽造身分（含 `platform-admins`）。收斂為 **pod 級白名單**（僅 `app=prometheus` + `component=threshold-govern`）＋ namespace **default-deny-ingress**；並把 `networkPolicy.enabled=false`（及空 `internalPortAllow` selector）codified 為 `helm template` 硬失敗（fail-closed）。
- **da-portal 收斂 + open-proxy guard**：`allowedNamespaces` 移除租戶 ns（`db-a`/`db-b`）；新增 render-time guard——`oauth2Proxy.enabled=false` 時強制 `portal.tenantApiUrl` 為空（否則 nginx 無 strip proxy 會把 client 原始標頭直送 header-trusting 後端＝未認證開放代理）。
- **文件 / 運維可見性**：`governance-security.md` 補 header-trust + **CNI-enforcement（security theater）** 警告；tenant-api / da-portal chart 新增 install-time `NOTES.txt`。此為 **L4 縱深止血**；與 CNI 無關的根因層 L7 caller 身分驗證另行追蹤。
- **依賴 CVE 清理（backport #895/#940）**：tenant-api Go binary 的 `golang.org/x/net`（→ `v0.55.0`）+ `golang.org/x/crypto`（→ `v0.52.0`），清掉 v2.9.0 發版後才披露的 HIGH CVE（CVE-2026-46595 SSH auth-bypass、CVE-2026-39821 IDNA punycode privesc、x/net HTTP/2 DoS 等）。appVersion `2.7.0` 不變（image tag rebuild 帶入新 deps）——release-time Trivy gate 所需。

### 版號

- 平台 `v2.9.0 → v2.9.1`；tenant-api chart `2.9.7 → 2.9.8`（OCI 重發，appVersion `2.7.0` 不變）。da-portal chart 不變（image 未動、chart 隨 repo 樹發佈）。

## [v2.9.0] — 租戶自助告警 (Custom Alerts) + 租戶聯邦 + 寫入平面韌性 (2026-06-09)

v2.9.0 把平台從「平台 authored 告警」推進為**租戶自助的宣告式告警引擎**，並讓 v2.8.0 outline 的多項深水區能力落地。戰略主題是**從第一個客戶的實際使用去 harden — reactive > predictive**：三條主線是 (1) **Custom Alerts**（租戶用平台 authored 的參數化 recipe 自訂告警、**不寫 PromQL**，ADR-024 能力 B）、(2) **Tenant Federation**（ADR-020 token endpoint + gateway + policy + offboarding 從 outline 走到可部署）、(3) **寫入平面 single-writer 韌性**（ADR-023 把 GitOps 寫入路徑的幽靈寫者 / 孤兒寫入 / rate-limit / 優雅關機系統性補強）。同時平台日誌彙整、IaC SAST 四層、與一輪 silent-failure 反應式硬化（含一個燒了兩個月的 P0 prod drift）一併收斂。

### Highlights — 5 條

- **Custom Alerts — 租戶自助宣告式告警** — 租戶選平台 authored 的 6 種參數化 recipe（`threshold`/`rate`/`ratio`/`absence`/`p99_latency`/`forecast`）、填參數即得合法告警，**無需寫 PromQL**。向量化編譯器把同指標的跨租戶扇出收斂（規則數 = shape 數、非 ×租戶數），portal `RecipeBuilder` + tenant-manager modal 一鍵 commit 回 GitOps；page/silent 路由復用既有 Sentinel+Inhibit 三態。詳 [ADR-024 §Custom Alerts](docs/adr/024-version-aware-threshold-via-dimensional-label.md)。
- **Tenant Federation 走到可部署（ADR-020）** — token endpoint + read-path proxy / API gateway（Envoy）Helm chart + 2-tier policy schema & admission validator + 簽章金鑰輪替 + offboarding（殭屍憑證偵測 + runbook）+ 全域 kill switch + 稽核日誌；請求路徑 E2E 覆蓋。
- **寫入平面 single-writer 韌性（ADR-023）** — `strategy: Recreate` 消滅滾動更新幽靈寫者、鎖內 fetch 新鮮 base 杜絕跨-merge silent data loss、load-shedding + ctx-aware 排隊杜絕孤兒寫入、circuit breaker 認得 GitHub secondary-rate-limit 403、SIGTERM 先廣播 `server_shutdown` 再優雅關 SSE。
- **平台日誌彙整（#539）** — Vector + VictoriaLogs 三階段（Phase 1 採集 → Phase 2 federation chargeback aggregation → Phase 3 SIEM fan-out compliance branch）+ #566 多批 hardening。
- **Reactive silent-failure 硬化** — 修一個 11/14 rule pack 閾值在 prod 靜默失效的 P0（exporter strip metric prefix）+ 加 AST contract test 永久封死迴音壁；連帶修 HA 多副本 `sum` 翻倍告警失效（~2 個月無聲 drift）與 cardinality 截斷非確定性 flapping。

### Custom Alerts（#741，ADR-024 能力 B，epic 收尾）

- **向量化編譯器核心（S1+S2）**：recipe 庫 + conf.d `_custom_alerts` 宣告語法 + `compile_custom_alerts.py`——依 shape signature 分組、每 shape 產一條 `app_metric > on(tenant) group_left(...) user_threshold{recipe_id}` 規則（規則數 = shape 數、跨租戶去重；惟不同 metric 必生不同規則，故隨自訂告警**種類**線性增長、不享 rule-pack 對 [benchmarks.md §2](docs/benchmarks.md) 的 O(M) 保證）。對抗 review 收斂的防禦：metric 嚴格 regex + 安全 selector 組裝（杜絕 PromQL 注入）、ratio 除零護欄、`mode`(page/silent) 搭資料平面 `group_left` 不入 shape signature。
- **資料平面 + 部署（S3a/S3b）**：threshold-exporter emit `user_threshold{component="custom", recipe_id, name, mode}`（`recipe_id` slug 為 Go↔Python 跨語言 golden-vector 契約，malformed 宣告 fail-loud → `da_custom_alert_parse_errors`）；live conf.d 源向量化 pack 正式 commit + 三副本硬閘門部署，custom 告警可在 prod fire。
- **第 6 個 recipe `forecast`（趨勢/耗盡預測）**：線性預測 gauge/餘量比例越界（磁碟/記憶體耗盡）；租戶只填 `horizon`（enum）、平台推導 lookback；cold-start 資料量 gate + `for` sustain 防 false-positive。
- **護欄與路由（S4/S5/S7/S8）**：per-tenant `max_custom_recipes` cap（只計 own、fail-loud；封自訂告警規則數的線性增長——全域 rule-count budget 規劃中、與 rule-eval-duration benchmark 一同 defer）；tenant-api in-process Go shift-left preflight（壞 recipe 絕不進 repo，跨語言驗證契約 fixture）；page 走專屬 `custom-alerts-firehose` route（居首 + `continue:false`，gate 正確性必需），silent 復用 ADR-003 Sentinel+Inhibit 三態（`CustomRecipeSilent` 全域 sentinel + AM inhibit）。
- **Portal 自助 UX（S6a/S6b）**：唯讀 metric discovery endpoint（24h lookback，server-side `tenant` label 強制鎖 + charset 白名單防注入）；免 PromQL 的 `RecipeBuilder` 表單（enum derive 自 schema + drift-guard）；tenant-manager Custom Alerts modal 一鍵 commit 回 GitOps（JIT fresh fetch OCC + dirty-guard + 409 非破壞性，後端擁 YAML round-trip、前端只送 JSON）。
- **GA-polish — recipe 生命週期治理（ADR-024 §8）**：platform-authored recipe 加 `status: [active|deprecated|eol]`（SSOT = `shape.py::RECIPE_STATUS`，6 份治理契約鏡射 + drift guard）；deprecated/eol 既有宣告**照常編譯絕不靜默丟告警**；tenant-api eol-expansion 寫入閘採 **inclusive「B2-寬」**（只拒擴張使用、放行改參數/rename/既有續存，不連坐 → 避免救火時被舊 eol recipe outage-hostage）；portal deprecated/eol 視覺標記 + 燃盡圖 info-metric `custom_recipe_info`。
- **盲點 follow-up**：blast-radius / config-diff 認得 `_custom_alerts` 為 alerting 變更（升 Tier A + recipe-level diff + silencing 高亮）；`describe_tenant` 對 `_custom_alerts` 改走編譯器 UNION 繼承解析（修 override 租戶漏報 P0 [#772](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/772)）；custom-alert `for` 納入 recipe_id slug（修向量化靜默覆蓋 [#751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/751)）。

### Version-Aware Threshold（#423，ADR-024 能力 A）

- **宣告式 cutover（ADR-024 核心）**：透過既有 dimensional `version` label 達成版本感知閾值——`rule-pack-kubernetes` pilot 落地 + da-guard 雙語 `version` label 驗證；既有未寫 `versioned:` 租戶行為 100% 等價（AC-1）。使用攻略見 [version-aware-thresholds 場景](docs/scenarios/version-aware-thresholds.md)。
- **PR3-pre 深挖出的三個 prod 靜默缺陷**：4 個 rule pack 的 `user_threshold` 聚合在 source/operator 副本誤用 `sum`、HA 多副本下閾值翻倍告警失效（~2 個月無聲 drift；新增 HA-max lint 防復發）；容器告警 metadata enrichment 由 inner-join 改 left-outer-join（消除新租戶 onboarding 真空期盲區）；per-tenant cardinality 截斷改確定性（消除 over-cap 租戶 alert flapping，AC-7）。
- **寫入路徑驗證對稱化**：tenant-only PUT body 不再被誤擋（ADR-024 PR4 探索發現）。

### Tenant Federation（ADR-020，outline → 可部署）

- **授權平面**：tenant federation token endpoint（每租戶 16-上限）+ read-path proxy / API gateway（Envoy）Helm chart + tenant-api chart federation 接線 + 簽章金鑰 bootstrap / 輪替。
- **政策與准入**：2-tier policy schema + endpoint + admission validator + storage blast-radius flags + 稽核日誌 / 異常 metric + 全域緊急斷路器（kill switch）。
- **生命週期與驗證**：offboarding 完整性（殭屍憑證偵測 + runbook）+ 請求路徑 E2E + 使用者文件（ADR-020 IV-2h）。
- **安全 hardening fixes**：proxy 注入 `tenant_id` vs 平台 data layer `tenant` 標籤名地雷修正；token 16-上限 TOCTOU 競態；gateway 在 prom-label-proxy 模式拒 `remote_read`；`/api/v1/read` 403 guard 的 non-canonical path / `%2F` escaped-slash 繞過；稽核 metric `tenant_federation_requests_total` 生產環境從未產出。

### 寫入平面韌性（ADR-023，tenant-api GitOps 寫入路徑）

- **single-writer invariant**：Deployment 補 `strategy: Recreate` 消滅滾動更新交疊期幽靈副本多寫者（#677）；PR 寫入在鎖內 `git fetch` 新鮮 base + 從 `origin/<base>` 開分支，杜絕共享檔跨-merge silent data loss（#671）。
- **過載與孤兒寫入**：寫入平面 load-shedding（token 模型 + `maxWriteAdmit` → 503 + `Retry-After`）+ context 綁排隊階段，client 斷線立即釋放永不執行（#673）；circuit breaker 認得 GitHub secondary-rate-limit 403 / GitLab 429 + 尊重 `Retry-After`（#672）。
- **優雅關機與連線生命週期**：SIGTERM 先廣播 `server_shutdown`（帶 reconnect hint）再關 SSE，消除 15s 關機卡死 + 生硬斷線（#675）；SSE `/api/v1/events` heartbeat + per-write deadline 修 slow-client goroutine leak（#143）；部署後 SSE 重連觀測護欄（#740）。
- **gitops Writer 硬化**：git CLI 逾時（卡住的 `git push` 凍結全租戶寫入，#630）+ SIGKILL 殘鎖自癒 + de-relativize checkout（#638）+ 本地 feature branch ref 慢洩漏（#641）+ PR-mode polling-staleness false 409（#644）。
- **silent-failure 可觀測性**：`da_config_parse_failure_total` / `ConfigReloadStuck` phantom-state alert（#631/#643/#647）+ runtime per-tenant cardinality 截斷可觀測性（#652）。
- **deploy-time 靜態強制（#786，TRK-317）**：ADR-023 單寫者不變式新增 Helm guard + static lint，把「writer `replicaCount` 必須 =1 / `Recreate` strategy」從 runtime 慣例升為**部署時機械強制**（layer-1/2 守門）；tenant-api PR-mode 錯誤處理 + 嚴格 env parsing 硬化（#795/#798）。

### 平台日誌彙整（#539）

- **三階段**：Phase 1 Vector + VictoriaLogs 採集；Phase 2 federation chargeback aggregation（#552）；Phase 3 SIEM fan-out compliance branch。
- **Hardening（#566 batch A–E）**：CSV tamper-evident、compliance-strict path、egress allowlist gate + GitOps-write-boundary doc、extraEnv 平台慣例對齊；含 runtime smoke-test 抓到的 chart bug 與預設值缺口。

### Container/k8s IaC SAST 四層防線（#448）

- **四層**：L1 Dockerfile（hadolint）/ L2 Helm template（kube-linter）/ L3 Helm values secret-shape（Vibe wrapper）/ L4 raw k8s manifest；hybrid policy（open-source engine + Vibe wrapper 取代 DIY-only）。Critical → BLOCK、High → 中央 EXEMPTIONS 列管。基線見 [iac-lint-baseline.md](docs/internal/iac-lint-baseline.md)。
- **Python SAST baseline（#455）**：bandit + dev-rules Rule #5 code-driven enforcement。

### DX / 工具鏈 / Skill 體系

- **Skill 體系（#570 epic）**：新增本地 skill `vibe-release` / `vibe-brainstorm` / `vibe-subagent-review`；hook↔skill 邊界稽核矩陣；CLAUDE.md AI-context 強化（TRK-301~303）；季度 rule-corpus drift 稽核（`audit_rules_drift.py`）。
- **da-tools UX consistency（#452）**：exit-code 0/1/2 SSOT 統一 + `--json` + packaging；新增 `da-tools runtime-audit`（Git rule-packs ↔ Prometheus runtime 唯讀對帳，RFC #747）。
- **Release / CI 安全網**：`#474` PR-time component Docker build + Trivy gate（補 trigger-asymmetry）；`pr-preflight` commit-scope 檢查根除 first-CI-red deadlock；CI `actions/checkout@v4→v6`。
- **Bench gate 根治**：交錯執行 + control canary（Phase 1）→ 降 informational + nightly sustained-trend watchdog（Phase 2）；修非確定性 `MB-sys`/`MB-heap` false-RED + benchstat 格式漂移 silent-pass + watchdog creep 改錨定中位數 / 狀態化 issue lifecycle（#608/#611/#702/#754）。
- **退役 / 收斂**：ADR-024 精煉重寫 + 實作落地對帳（739 → ~225 行、lead-with-decision、護欄三件組標明已實作 vs deferred）；`generate_cheat_sheet.py` 正名手工 SoT；threshold rule-pack contract test 補 orphan-record gate（#734）；SSOT 語言評估報告移出 repo → closed issue #145。
- **內部品質與文件收斂**：多 component god-function 拆解 + behavior-preserving 結構重構（exporter / tenant-api / portal / da-tools）+ testing-suite refactor（idiom / helper / coverage / dedup）；da-tools entrypoint 跨平台健壯性重構（7-cycle loop）+ exporter 增量 reload fast-path 修「同次 reload 內 tenant 跨檔搬移悄悄消失」（#790）；4 component README/QUICKSTART 刷新對齊現況；**文件認知門檻 refactor（#805）**——碼名清理 + 受眾/階段導引 + 導覽索引 + glossary signposts；e2e regression-naming SOP 對齊 TRK-1NN（#804）。

### try-local onboarding & Portal（#449 / #444）

- **try-local 一鍵體驗 stack**：#449 epic 5 PR（#464/#465/#466/#467 + multi-arch #463）——`docker compose up` 起 showcase stack、~1min 看到真實 critical 告警紅燈；onboarding UX polish + component 文件圖連結性（#626/#633）。
- **多架構 image**：release 4 個 component image 發 `linux/amd64,linux/arm64`（da-tools per-arch build），解鎖 Mac M-series 原生 arm64（#463）。
- **Portal design-token 遷移（#444 epic 收尾）**：硬編碼 hex/px → design token 全遷移 + token gate 根治 false-positive；portal dist bundle repo-wide 重建 + CI 同步閘門。
- **real-forge E2E（#616/#615/#636）**：tenant-api GitLab CE + GitHub >100-PR 真分頁端到端；⛔ 永不 `pull_request_target`。

### Benchmark（1000 tenants）

- **Scale 無回歸**：核心 config-load 路徑經本版重構（#789 loader 去重 / #791 incremental fast-path）後，**同機控制證實效能與 v2.8.0 持平**（1000-tenant 冷啟動載入：v2.8.0 172 ms vs v2.9.0 169 ms，同 host/同參數）。reference SLO 維持：**冷啟動 112 ms / 熱重載 1.3 ms @ 1000 tenants**（量測於 v2.8.0 reference 環境；本版量測機慢約 1.5×，故以同機相對比對佐證無回歸而非重列絕對值）。
- **記憶體 readiness**：60 分鐘 / 15s 高頻重載 soak（239 reloads / 120 polls）下 **RSS 持平**（`sys_bytes` +0.0%、44 MiB）、**無記憶體洩漏**（`heap_objects` −1.0%、goroutine 持平）。
- **Custom Alerts 成本誠實**：向量化編譯使「新增一種自訂告警 = **1 條跨租戶共用規則**」（規則數 = shape 數），而非每租戶 N 條；隨自訂告警**種類**增長、由 per-tenant cap 封頂（**非** rule-pack 對租戶數的 O(M) 保證）。

詳 [benchmarks.md](docs/benchmarks.md)。

### ADR 新增（ADR-021 / 022 / 023 / 024，4 條；ADR-020 outline → 實作）

- **ADR-021** Tenant Log Query Federation：Authorization-Plane-Only, Ingestion-Decoupled（TRK-316）
- **ADR-022** Dev Auth Bypass — 四層 containment（try-local `--dev-bypass-auth` 安全姿態）
- **ADR-023** Write-Plane Single-Writer Invariant：GitOps 寫入路徑韌性的設計依據
- **ADR-024** Version-Aware Threshold via Dimensional Label：宣告式 dimensional 告警引擎 + 兩個能力（A version-aware / B custom alerts）

### Breaking changes / Upgrade notes

- **tenant-api Deployment `strategy: Recreate`（#677）**：滾動更新改為先停後起，部署窗會**硬斷所有 `GET /api/v1/events` SSE 連線**（單次重連預期且自癒，client 收 `server_shutdown` + reconnect hint）。升前讀 [tenant-api-hardening.md §5.6](docs/api/tenant-api-hardening.md)。
- **component chart image 預設改由 `Chart.appVersion` 推導（#682）**：根除 image-tag 漂移；若有自訂 `image.tag` override 不受影響，未 override 者升版後 image 跟隨 chart appVersion。
- **Custom Alerts 寫入 eol-expansion 閘**：tenant-api `PUT .../custom-alerts` 對 eol recipe 拒絕**擴張**使用（新增/加量回 400 + Violations）；改參數 / rename / 既有續存放行。
- **新 env / 旋鈕**（皆有預設、不強制）：`TA_WRITE_QUEUE_DEPTH`（寫入排隊深度）、`TA_GIT_FETCH_TIMEOUT`（鎖內 fetch 逾時）、threshold-exporter `--free-os-mem-after-reload`（#459 記憶體 lever）、`networkPolicy.egress`（Custom Alerts discovery opt-in egress）。

---

## [v2.8.1] — secret-scan 四層防線 + Planning SSOT 自動化 + DX 工具鏈收斂 (2026-05-16)

v2.8.1 是 v2.8.0 之後的 **interim DX / 內部工具 release**（平台 tag only — component binary 與 v2.8.0 相同）。三條主線把原本「靠 reviewer / 靠人自覺」的開發紀律機械化：(1) secret leak 防線從單層補成 **L0–L3 四層**（含不可繞的 server-side gate）；(2) Planning SSOT（ADR-019）落地 **Layer 2/3 自動化**；(3) stdout-encoding / CI 排障 / trailer 等 DX 工具鏈收斂。

### Highlights — 3 條

- **Secret-scan 四層防線（#445）** — L0 GitHub push-protection → L1 pre-commit hook → **L2 不可繞 server-side workflow**（trufflehog → SARIF → Code Scanning）→ L3 release-time image digest 驗證；配套 ASSUME-COMPROMISE / ROTATE-FIRST incident SOP。
- **Planning SSOT 自動化（ADR-019 Layer 2/3，#378/#379）** — `TECH-DEBT`/`TD`/`HA`/`REG` 四 namespace 統一為 `TRK-NNN`；planning-index 與 status-sync 成 CI drift gate。
- **DX 工具鏈收斂** — stdout-encoding helper 全面遷移（消滅 Windows cp950 emoji crash）、PR CI 自動排障 CLI、Self-Review-Pass-2 trailer gate、MS Store Python stub 防呆。

### Secret-scan 四層防線（#445，五個 AC 全數完成）

- **L1 pre-commit `secrets-scan-staged`**：staged files 跑 trufflehog（offline），`--no-verify` 明禁 + binary 缺失 soft-skip。
- **L2 server-side `secret-scan.yml`**（不可繞）：PR diff-only（merge-base 起點，避 Git Ancestry Trap）+ nightly full-history；自寫 `trufflehog_to_sarif.py` 持 verified→block / unverified→warn policy；forked-PR 走 artifact fallback，⛔ 不用 `pull_request_target`。
- **L3 release-time digest 驗證**：`release.yaml` 4 個 job push 後 `skopeo inspect` 驗 digest（two-tag semantic：永遠驗 `:vVERSION`，chart appVersion 不符時加驗），寫進 job summary。
- **Remediation SOP**：`secret-leak-remediation-sop.md` 定義不等 approve 直接 rotate 的 5-step response + 反 SOP 表；Gemini 外審補 re-infection vector / JWT mass-logout / build-artifact poisoning 盲區。

### Planning SSOT 自動化（ADR-019 Layer 2/3）

- **`TRK-` namespace 統一（#379）**：四個分散 namespace 機械替換（含 ~150 非-md 檔 328 處 code-side sweep）+ `planning-id-mapping.md` 對映表。
- **planning-index + status-sync 自動化（#379 chunk 2a/2b）**：4-source 發現帶 `tracking_kind:` 的 entry → 渲染 `planning-index.md` + drift gate；PR commit `Resolves` trailer 驗 entry 存在 / `status: done` / `pr_ref` 對齊（ADR-019 Layer 3）。
- **frontmatter migration（#379 chunk 3）**：ADR-001~018 + dx-tooling-backlog 加 ADR-019 frontmatter spec；planning-index 擴至 39 entries。
- **Hub 索引自動化（#378）**：ADR 索引 generator + Migration Guide hub slim（−56%，雙語同步）+ pre-commit drift gate。

### DX 工具鏈收斂

- **stdout-encoding 全面遷移（#489 Phase A/B）**：`_lib_compat.try_utf8_stdout()` 取代 module-level `io.TextIOWrapper` 副作用-on-import；77 工具 + `pr_preflight` 遷移，repo 內 legacy pattern 完全退役。
- **`diag_pr_ci.py` PR CI 自動排障 CLI（#446）**：`make diag-pr` 把失敗 check 摘要成 markdown/JSON（4-endpoint 串接走 `gh api`，3 個 distinct prereq exit code）。
- **Self-Review-Pass-2 trailer CI gate（#454）**：git native trailer parser 掃 `<base>..HEAD`，軟性失敗（adoption 穩定後轉硬性），為 #453 mutmut 的 enabling step。
- **Windows MS Store Python stub 防呆（#436）**：commit-msg + pr_preflight 改 `py -3` candidate probe / `sys.executable`，繞過 exit-49 placeholder。
- **退役 phantom no-op lint `check-techdebt-drift`**：資料源已 phantom-delete，職責移交 `check_planning_status_sync.py`。

---

## [v2.8.0] — 客戶導入管線 + 千租戶 Scale 驗證 + 自動化收斂 (2026-05-12)

v2.8.0 把 v2.7.0 的 Scale Foundation I（`conf.d/` 階層 + dual-hash 熱重載）推進為**可導入既有 kube-prometheus 客戶**的完整 pipeline：4 條 Go binary 把客戶 PromRule corpus 自動化轉成 Profile-as-Directory-Default `conf.d/` 樹，三條交付路徑（Docker / static binary 6-arch / air-gapped tar）+ supply-chain provenance（cosign keyless + SBOM）滿足全光譜部署環境。Tenant Manager 在 1000+ 租戶規模上以 server-side search + virtualization 維持 p99 < 200 ms。56 個 pre-commit hook（39 auto + 14 manual + 3 pre-push）把開發規範從 reviewer convention 升級為 mechanical net。

### Highlights — 5 條

- **客戶導入自動化** — 4 隻新 Go CLI（`da-parser` / `da-tools profile build` / `da-batchpr` / `da-guard`）把 kube-prometheus 客戶現有 `PrometheusRule` corpus 導入到 `conf.d/` Profile-as-Directory 架構；1000 租戶導入從一週縮到一天。安裝見 [Migration Toolkit Installation](docs/migration-toolkit-installation.md)。
- **Tenant Manager 邁入 1000+ 租戶規模** — UI 直打 `/api/v1/tenants/search`（伺服端 search / pagination，page_size 預設 50 / 上限 500）取 live data；Saved Views frontend 接 v2.5.0 已存在的 backend CRUD；TenantCard 加 Alert Builder / Routing Trace deep link。
- **Defaults 變動可預演** — `/api/v1/tenants/simulate` ephemeral primitive 讓 CI 與 UI 在 commit 前預測 `_defaults.yaml` 變動對 inheritance 的影響（無 disk IO、無 manager state mutation）；新 `da_config_blast_radius_tenants_affected` histogram 量化每 tick 受影響 tenant 分佈。
- **Q2 2026 CVE 集中收斂** — Grafana / Prometheus 3.x / Alertmanager / oauth2-proxy / alpine-git / Python base / Go toolchain 一次 bump，清掉 50+ CVE（13 個 CRITICAL、35+ HIGH），涵蓋 auth bypass、RCE、memory safety、TLS DoS。詳見 [#100](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/100)。
- **API 邊界硬化** — `tenant-api` body-content range validation 在邊界 fail-fast（patch key/value 超長、`_timeout_ms` 超過 1 小時、`_silent_mode` 非 enum 都直接 400 + 完整 violations array）；flat + nested mixed-mode 同 tenant id 重複從 WARN 升級為 hard error。

### 客戶導入管線（5-step chain，新功能）

- **`da-parser`**：PromRule YAML → canonical JSON。dialect 偵測（`prom` / `metricsql` / `ambiguous`）+ VM-only function allowlist（`vm_only_functions.yaml` 走 `go:embed`，CI freshness gate 偵測新版 metricsql 上游函數）+ `StrictPromQLValidator` + provenance header。`prom_portable: bool` 旗標讓客戶遷入 VM 後仍能識別「可回 Prom」的子集 — anti-vendor-lock-in 具體承諾
- **`da-tools profile build`**：cluster 相似 rules → median 演算法決定 cluster 共通閾值 → 寫 `_defaults.yaml`、偏離 tenant 寫 `<id>.yaml` 只含 override；fuzzy matching opt-in 套 duration-equivalence canonicalisation（`[5m]` ≡ `[300s]` ≡ `[300000ms]`）；遵循 [ADR-018](docs/adr/018-profile-as-directory-default.md) Profile-as-Directory-Default
- **`da-batchpr apply` + `refresh`**：Hierarchy-Aware 分塊 — `_defaults.yaml` 變更打 Base Infrastructure PR、tenant PRs 標 `Blocked by:`；`refresh --base-merged` 在 Base merge 後自動 rebase tenant PRs；`refresh --source-rule-ids` 對 parser bug fix 細粒度重生 patch PR
- **`da-guard`**：Schema / Routing / Cardinality / Redundant-override 四層檢查；`.github/workflows/guard-defaults-impact.yml` 自動跑 + sticky PR comment（marker-based update vs create）+ artifact 14d retention
- **Migration Toolkit 三條交付路徑**：(a) Docker pull `ghcr.io/vencil/da-tools`；(b) Static binary linux/darwin/windows × amd64/arm64 共 18 個 archive；(c) Air-gapped tar（`docker save` export）。每條路徑 cosign keyless 簽 + SBOM SPDX/CycloneDX；客戶 `make verify-release` 一鍵驗

### Scale Foundation III — 千租戶生產驗證

- **1000-tenant baseline land**：`make benchmark-report` 17 benches × count=6 跑 nightly cron；mixed-mode flat+hierarchy benches 加入 trend tracking。Cold load 112 ms / steady-state reload 1.3 ms @ 1000 tenants
- **`/api/v1/tenants/simulate` + Ephemeral Graph**：tenant.yaml dry-run preview（不污染 watch loop）；CI gate `TestSimulate_VsResolve_ParityHash` 鎖死「simulate=commit-後 preview」契約
- **5-anchor end-to-end alert fire-through harness**（`tests/e2e-bench/`）：從 `conf.d/` 寫入 → exporter reload → Prometheus alert trigger → Alertmanager dispatch → webhook receiver 的完整鏈；n=30 + bootstrap 95% CI；docker-compose 6-service stack
- **Bench-gate 兩層 CI 治理**（[#433](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/433)）：Tier 1 per-PR single-runner sequential（同 VM 同 CPU by construction → INCONCLUSIVE ~0%）；Tier 2 release-time cumulative drift report（informational）；`override: bench-regress-ok` label 走獨立 `bench-override-audit.yaml` workflow event-scoped 驗證

### Customer-Facing Surface

- **Server-side Search API** `GET /api/v1/tenants/search`：page_size cap 500 + closed-field free-text + RBAC-before-pagination + 30s TTL `tenantSnapshotCache`，p99 < 200 ms @ 1000T
- **Tenant Manager JSX**：API-first 3-layer priority chain（API → platform-data.json → DEMO）+ 429 retry-with-backoff + URL state（`useURLState` + `useDebouncedValue`）+ self-written `useVirtualGrid`（>50 才 virtualize）
- **Master Onboarding Dual Entry**：Import Journey 5 步（parser → profile build → batch-pr → guard inline CLI）vs Wizard Journey 5 步（cicd-setup → deployment → alert-builder → routing-trace → tenant-manager — 全 5/5 真 wizards）
- **TenantCard × Wizard 整合**：footer 三鈕（Alert / Route / Preview）deep link + `?tenant_id=` URL 參數預填 + 獨立 `simulate-preview.jsx` widget（4-state machine + 500ms debounce + AbortController）
- **Smart Views**：`useSavedViews` + `SavedViewsPanel` 接 v2.5.0 backend `/api/v1/views` CRUD；RBAC-aware（Save/Delete hidden when `canWrite=false`）

### 測試與 CI 基礎設施

- **`ConfigManager` test-only setter 注入**：`m.SetMetrics` / `m.SetLogger` / `m.SetClock` 取代 v2.7.x 三類 global-swap（`withIsolatedMetrics` / `log.SetOutput` / WatchLoop `time.Sleep`）；過去因 global state race 必須 serial 的測試現在 `t.Parallel`-eligible，full app pkg `-count=5 -race` 12.1s（previously 20.7s）。AI agent quickref → [`test-map.md` §測試注入 Seam](docs/internal/test-map.md)
- **Policy-as-Code lint**：`check_hardcode_tenant.py`（dev-rules #2 PromQL label selector）/ `check_subprocess_timeout.py`（FATAL）/ `check_jsx_loader_compat.py` / `check_playwright_rtl_drift.py` / `check_codename_leak.py`（[#462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/462) / [#468](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/468)）等。56 hooks 共 39 auto + 14 manual + 3 pre-push
- **Tenant API hardening**：rate limit per-pod + `X-Request-ID` echo + tenant-scoped authz（4 endpoints）+ body-content range validation（go-playground/validator + struct tags + reservedKeyValidators registry）
- **`bump_docs.py` 跨四條 release line 機械 bump**：91+ 文件 frontmatter / helm Chart / Dockerfile / k8s cronjob image tag 一次同步（[#439](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/439)）

### 文件治理

- **Customer-facing docs codename leak sweep**（[#462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/462) / [#468](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/468)）：22 customer-facing 文件、~213 處 codename → feature-name 替換；`check_codename_leak.py` PATTERNS 加 `DEC-X` / `v\d+\.\d+\.\d+-(final\|rc\d*\|alpha\|beta\|preview\d*)`；default scope 從 T0 + component README 擴到 T1（`docs/**` 排除 `internal/`）；新 `PER_FILE_ALLOWLIST` 機制收 ADR-019。Layer 2 self-healing glossary gate → [#469](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/469)
- **Planning ID namespace 統一為 TRK**（[#379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/379) chunk 1）：依 [ADR-019 Option C refined hybrid](docs/adr/019-planning-ssot.md) 把 `TECH-DEBT-NNN` / `TD-NN` / `HA-NN` / `REG-NNN` 四個分散 namespace 統一為 `TRK-NNN`；新增 [`planning-id-mapping.md`](docs/internal/planning-id-mapping.md) 含完整對映表 + 三段分區編號政策
- **`docs/benchmarks.md` customer-first 重寫**（[#460](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/460)）：488/536 → 209/209 行（−57% / −61%），TL;DR 5 個數字 + v2.2.0 → v2.8.0 evolution + 1000-tenant Scale Gate + e2e fire-through + soak + sizing 七段；toolchain micro-bench detail 移到 [`benchmark-playbook.md §Engineering Reference Benchmarks`](docs/internal/benchmark-playbook.md)
- **ZH-primary SSOT policy lock**：v2.5.0 評估文 §7 原推薦切換 EN SSOT，pilot 工具於 `v2.7.0` 完成；v2.8.0 經內部維運手冊的 4-question audit（含「spec premise validation」一條）後 reverse 原計畫。Pilot 工具保留 dormant，trigger conditions 明確 codify

### Benchmark（1000 tenants, Dev Container, Intel Core 7 240H, Go 1.26.2 linux/amd64, `-benchtime=3s -count=6`）

| 指標 | 時間 | 語義 |
|:---|---:|:---|
| `FullDirLoad_1000` | 112 ms | Cold load（scan + YAML parse + merge + hash） |
| `IncrementalLoad_1000_NoChange` | 1.3 ms | Dual-hash steady-state reload（86x 快於 cold） |
| `Simulate_DeepChain` | 5 ms | `/simulate` endpoint per-call |
| 5-anchor e2e fire-through P99 | **4.98 s** | conf.d 寫入 → webhook receiver 全鏈（受 Prometheus 5 s scrape quantization 主導，near-flat 1000→5000 tenants；n=30, bootstrap 95% CI） |

SLO 維持 v2.7.0：cold load 112 ms / 1000 tenants；reload 熱路徑 1.3 ms 相對於預設 15 s scan_interval 僅 0.0087%，幾乎零 overhead。完整報告見 [`benchmarks.md`](docs/benchmarks.md)。

### ADR 新增（ADR-018 / 019 / 020，3 條）

- **ADR-018** Profile-as-Directory-Default：`_defaults.yaml` 為 cluster 共通閾值的權威位置
- **ADR-019** Planning SSOT：`TRK-NNN` namespace 統一政策（Option C refined hybrid）
- **ADR-020** Tenant Federation outline（v2.9.0+ design seed）

### Breaking changes

- **Mixed-mode duplicate tenant id**：flat + nested 同 tenant id 重複從 WARN 升級為 typed `*DuplicateTenantError` hard error。同 tenant id 出現在兩個位置會直接拒絕 load（state preservation invariant 保證舊 state 不被部分覆寫）
- **`tenant-api` body validation**：超出 range 的 patch 從 silently accept 變成 400 + 完整 violations array（`_timeout_ms` > 1 小時 / `_silent_mode` 非 enum / key|value 超長 等）。客戶 CI 若有 silently-tolerated bad payload 會在升 v2.8.0 後立刻 fail
- **`Open-mode` PUT/DELETE Groups**：tenant-scoped authz 補完後，open-mode 環境（缺 `_rbac.yaml`）下 PUT/DELETE Groups 從可寫變成 403。修補：補 5 行 `_rbac.yaml` `groups: [{name: dev, tenants: ["*"], permissions: [admin]}]`

### Upgrade notes

- 既有客戶：升 v2.8.0 後 mixed-mode duplicate tenant id 不再 silently tolerated — 升前先掃 `da-tools validate-config --strict` 確認沒有重複
- 開啟 Customer Migration Pipeline：見 [Migration Toolkit Installation](docs/migration-toolkit-installation.md)，三條交付路徑任選；客戶 `make verify-release` 驗 cosign + SBOM
- Tenant API hardening：升前讀 [`tenant-api-hardening.md`](docs/api/tenant-api-hardening.md) §3 affected endpoints + §5 known gaps（含 open-mode 升級 checklist）

---
## [v2.7.0] — 千租戶配置架構 + 元件健壯化 (2026-04-18)

v2.7.0 把租戶配置的資料結構升級為可支撐千租戶規模（`conf.d/` 階層 + `_defaults.yaml` 繼承引擎 + dual-hash 熱重載），把 v2.6.0 的 Design Token 定義推進到全面採用，並把測試與 CI 從「能跑」升級為「可規模化」。

### Scale Foundation I — 千租戶配置架構（ADR-016 / ADR-017）

- **`conf.d/<domain>/<region>/<env>/` 階層目錄**：任一層可放 `_defaults.yaml`，`L0 defaults -> L1 domain -> L2 region -> L3 tenant` 四層 deep merge，array replace / null-as-delete 語義明確
- **Dual-hash 熱重載**：`source_hash`（原始檔 SHA-256）+ `merged_hash`（canonical JSON SHA-256）並行追蹤，merged_hash 變才 reload；300ms debounce 吸收 K8s ConfigMap symlink rotation 的連續寫入
- **Mixed-mode**：舊扁平 `tenants/*.yaml` 與新 `conf.d/` 可共存，無強制一次遷移
- **`GET /api/v1/tenants/{id}/effective`**：回傳 merged config + 繼承鏈 + dual hashes，方便 debug 實際生效設定
- **新 CLI**：`da-tools describe-tenant`（含 `--what-if <file>` 模擬 `_defaults.yaml` 變動 -> diff merged_hash）+ `da-tools migrate-conf-d`（扁平 -> 階層自動 `git mv`，預設 `--dry-run`）
- **Schema 新增**：`tenant-config.schema.json` 加入 `definitions/defaultsConfig` + `_metadata.$comment`

### 元件健壯化

- **Design Token 全面遷移**：9 個 Tier 1 JSX 工具完成 Tailwind -> arbitrary value token 改寫（`wizard` / `deployment-wizard` / `alert-timeline` / `dependency-graph` / `config-lint` / `rbac` / `cicd-setup-wizard` / `tenant-manager` / `multi-tenant-comparison`）；剩餘 7 個 px-only 工具延 v2.8.0
- **`[data-theme]` 單軌 dark mode**（ADR-015）：移除 Tailwind `dark:` 雙軌橋接，解決 v2.6.0 誤用陷阱
- **Component Health Snapshot**（ADR-013）：`scan_component_health.py` 五維評分（LOC / Audience / Phase / Writer / Recency）-> Tier 1 = 11 / Tier 2 = 25 / Tier 3 = 3；新增 `token_density` 量化 token 採用進度
- **Colorblind 合規**（ADR-012）：`threshold-heatmap` 結構化 severity（不只靠顏色）
- **TECH-DEBT 類別獨立 budget**：從 REG budget 分出，不佔 REG P2/P3 配額
- **新 lint**：`check_aria_references.py` / `axe_lite_static.py` / `check_design_token_usage.py`

### 測試與基礎設施

- **`tests/` 子目錄分層**：`dx/` / `ops/` / `lint/` / `shared/`，匹配 `scripts/tools/` 的分層
- **1000-tenant synthetic fixture**：`generate_synthetic_tenants.py` 產可重現的千租戶資料，供 B-1 Scale Gate 量測
- **Blast Radius CI bot**：PR 變更自動計算影響的 tenants / rules / thresholds，comment 到 PR
- **Pre-commit**：31 auto + 13 manual-stage；`make pre-tag` 整合 `version-check` + `lint-docs` + `playbook-freshness-ll`

### Benchmark（1000 tenants, Intel Core 7 240H, Go 1.26.1, `-benchtime=3s -count=3`）

| 指標 | 時間 | 語義 |
|:---|---:|:---|
| `FullDirLoad_1000` | 112 ms | Cold load（scan + YAML parse + merge + hash） |
| `IncrementalLoad_1000_NoChange` | 2.45 ms | Dual-hash reload noop（45x 快於 cold） |
| `IncrementalLoad + MtimeGuard` | 1.30 ms | 加 mtime 短路（86x 快於 cold） |
| `MergePartialConfigs_1000` | 653 us | 階層 merge 本身 |

SLO：cold load 112 ms / 1000 tenants；reload 熱路徑 1.30 ms 相對於預設 15 s scan_interval 僅 0.0087%，幾乎零 overhead。完整報告見 [`benchmarks.md §1 規模`](docs/benchmarks.md#1-規模能撐多少租戶)。

### ADR 新增（ADR-012~017，6 條）

colorblind 結構化 severity / component health + token_density / TECH-DEBT 獨立 budget / token 遷移策略 / 單軌 dark mode / `conf.d/` 階層 / `_defaults.yaml` 繼承引擎 + dual-hash 熱重載。

### Breaking changes

無。`conf.d/` 與繼承引擎為**新增能力**；舊扁平 `tenants/*.yaml` 完全向後相容，Schema 只新增不改動。

### Upgrade notes

- 既有使用者：不需變更
- 想採用 `conf.d/` 分層：見 `docs/scenarios/multi-domain-conf-layout.md` + `incremental-migration-playbook.md`，或 `da-tools migrate-conf-d --dry-run`
- 熱重載：dual-hash 預設啟用，debounce window 300ms 可用 `--scan-debounce` 調整

---

## [v2.6.0] — Operator 遷移路徑 × PR Write-back × 設計系統統一 (2026-04-07)

v2.6.0 的核心是「讓 enterprise 客戶能信賴地在 Operator 環境下運營」：建立完整的 ConfigMap → Operator 遷移工具鏈與對稱文件（ADR-008 addendum），引入 PR-based 非同步寫入支援 GitHub 與 GitLab 雙平台（ADR-011），統一設計系統消除三套平行 CSS 的技術債，並新增 4 個互動工具強化價值傳達。

### K8s Operator 完整遷移路徑

v2.3.0 引入的 Operator 指南是單一文件；v2.6.0 將其擴展為與 ConfigMap 路徑完全對稱的文件體系與工具鏈。

- **ADR-008 addendum**：正式記錄架構邊界宣言——threshold-exporter 不 watch 任何 CRD，CRD → conf.d/ 轉換由外部控制器或 CI 負責。含 Mermaid 邊界圖 + 三問判斷標準（ZH + EN 雙語）
- **`operator-generate` 大幅增強**：AlertmanagerConfig 6 種 receiver 模板（Slack, PagerDuty, Email, Teams, OpsGenie, Webhook），每種自動產出 `secretKeyRef` 引用 K8s Secret（零明文 credential）。新增 `--receiver-template`、`--secret-name`、`--secret-key` 參數
- **三態抑制規則 CRD 化**：Silent / Maintenance mode 自動包含在每個 AlertmanagerConfig 產出（4 條 inhibit rules）
- **Helm `rules.mode` toggle**：threshold-exporter chart 新增 `configmap | operator` 切換 + ServiceMonitor 條件模板，operator section 含 ruleLabels、serviceMonitor、receiverTemplate、secretRef
- **`da-tools migrate-to-operator`**（新增 CLI）：讀取現有 ConfigMap rules → 產出等效 CRD + 6 階段遷移清單（Discovery → Generate → Shadow → Compare → Switch → Cleanup）+ rollback 程序。`validate_tenant_name()` RFC 1123 驗證確保 CRD apply 不失敗
- **Operator Setup Wizard**（新增 JSX）：互動式偵測環境 → 選 CRD 類型 → 產出命令，每步驟含 contextual help + 常見陷阱提示
- **Kustomization.yaml 自動產生**：`operator-generate --kustomize` 產出標準格式，含 commonLabels + sorted resources + namespace
- **`drift_detect.py` Operator 模式**：`--mode operator` 透過 kubectl 取得 PrometheusRule CRD 的 spec.groups SHA-256，與本地 YAML 比對。kubectl timeout 30s + 三種錯誤處理
- **Decision Matrix**：提升到 Getting Started 層級，決策樹 + 10 維度比較表（ZH + EN）
- **文件對稱化**：`prometheus-operator-integration.md` 拆分為 4 組子文件（Prometheus / Alertmanager / GitOps / Shadow Monitoring）各含 ZH + EN 版本 + 2 hub 導航頁 = 10 篇新文件

### PR-based Write-back + 非同步 API

v2.5.0 的 tenant-api 只支援 direct write（API → YAML → git commit）。v2.6.0 新增 PR 模式與非同步批量操作，讓高安全環境能透過 code review 流程管理配置變更。

- **ADR-011**（新增 ADR，ZH + EN 雙語）：定調 PR lifecycle state model（pending / merged / conflicted）、GitHub PAT 權限與 Secret 管理策略、多 PR 合併衝突處理、eventual consistency 語義
- **PR-based write-back**：`_write_mode: direct | pr` 配置切換（`-write-mode` flag + `TA_WRITE_MODE` env）。UI 操作 → 建立 PR → reviewer 核准 → 合併。PR-mode API response 回傳 `pr_url` + `status: "pending_review"`
- **Batch PR 合併**：群組批量操作合併為單一 PR（非 N 個），減少 reviewer 負擔
- **Async batch operations**：`?async=true` query param 啟用非同步模式，回傳 `task_id` + `status: "pending"`。goroutine pool 執行，GET `/tasks/{id}` polling 查詢進度
- **Orphaned task 容錯**：Pod 重啟後 in-memory task state 遺失，GET `/tasks/{id}` 回傳 404 附帶 `pod_may_have_restarted` hint
- **SSE 即時通知**：`GET /api/v1/events` 端點，gitops.Writer 寫入成功後自動推播 `config_change` 事件。採用 Server-Sent Events 實作，零外部依賴
- **tenant-manager.jsx**：Pending PRs 提示 banner（頂部顯示待審核 PR 數量與連結，30s 輪詢）

### Platform Abstraction Layer + GitLab 支援

為使 PR write-back 成為平台無關的能力，抽取 platform interface 並新增 GitLab MR 支援。

- **`internal/platform/platform.go`**（新增）：`PRInfo` struct、`Client` interface（5 methods: CreateBranch / CreatePR / ListOpenPRs / ValidateToken / DeleteBranch）、`Tracker` interface（6 methods）。handler 只依賴 interface，provider 可替換
- **`internal/gitlab/`**（新增套件）：GitLab REST API v4 client，`PRIVATE-TOKEN` header 認證，`url.PathEscape` 支援含 `/` 的 `group/subgroup/project` 路徑。全部 5 個 `platform.Client` 方法 + 6 個 `platform.Tracker` 方法
- **Write mode 路由**：`--write-mode direct | pr | pr-github | pr-gitlab` 四種模式，`pr` 為 `pr-github` alias（向後相容）
- **On-Premise 支援**：GitHub Enterprise Server（`TA_GITHUB_API_URL`）+ 自託管 GitLab（`TA_GITLAB_API_URL`）。`SetBaseURL()` 已納入 `platform.Client` interface
- **Compile-time interface assertions**：`var _ platform.Client = (*Client)(nil)` + `var _ platform.Tracker = (*Tracker)(nil)` 確保型別安全
- **錯誤訊息衛生化**：`doRequest` 在 HTTP 4xx/5xx 時 log 完整 response body（debugging），回傳 caller 的 error 只含 status code（不洩漏 API body 給前端）。GitHub + GitLab 兩端一致
- **GitLab state 正規化**：`normalizeState()` 將 GitLab `opened` 映射為 `open`（與 GitHub 一致）
- **ListOpenPRs pagination**：per_page=100, 10 pages safety limit

### 設計系統統一

v2.5.0 暴露了三套平行 CSS 系統（CSS variables / Tailwind / inline styles）是所有無障礙問題的根源。v2.6.0 建立 design token SSOT 並全面遷移。

- **`docs/assets/design-tokens.css`**（新增）：統一 CSS variable 定義（11 個類別：color, spacing, typography, shadow, radius, transition 等），按 §1-§11 組織，命名規範 `--da-{category}-{element}-{modifier}`
- **Dark mode 三態切換**：`[data-theme="dark"]` attribute 取代 `@media (prefers-color-scheme: dark)`。Portal 加入 Light / Dark / System 三態切換按鈕，狀態存 localStorage（fallback: in-memory + cookie）
- **tenant-manager.jsx 遷移**：消除 454 行 hardcoded inline styles，全面切換至 CSS variables + Tailwind classes
- **focus-visible 全局化**：CSS 層統一實作，不再依賴各 JSX 檔案自行加入
- **index.html 統一**：legacy aliases（`var(--bg)`, `var(--muted)`）全面遷移至 `var(--da-*)` tokens
- **`docs/internal/design-system-guide.md`**（新增）：design token 命名規範、使用方式、`[data-theme]` 切換機制、Light/Dark/System 三態邏輯

### 價值傳達與互動工具

讓潛在使用者與現有客戶能快速量化平台的採用價值。

- **ROI Calculator 增強**：新增 Quick Estimate 模式（單一輸入即出結果）+ 完整三維計算（Rule Maintenance + Alert Storm + Time-to-Market）
- **Migration ROI Calculator**（新增 JSX）：輸入 PromQL 行數 / rules / tenants → coverage estimation + migration effort + break-even analysis
- **Cost Estimator**（新增 JSX, 827 lines）：tenants × packs × scrape interval × retention × HA replicas × deployment mode → Resource Summary + Monthly Cost + ConfigMap vs Operator 比較 + Quick Recommendation
- **Notification Template Editor**（大幅改版, 897 lines）：從 Previewer 升級為 Editor——可編輯 title/body 模板 + template variable autocomplete + validation（unmatched braces, char limits）+ live preview + export YAML/JSON + template gallery（Detailed/Compact/Bilingual presets）
- **architecture-and-design.md** 每個子主題加入 business impact 欄位（ZH + EN，O(M) vs O(N×M) 複雜度對比、Onboard 2hr→5min 等量化指標）
- **release-notes-generator.jsx** 新增 `generateAutoSummary()` 函式，CHANGELOG 角色分流自動摘要（per-role "What's new for you"）

### 測試與品質

- **Playwright axe-core 整合**：`@axe-core/playwright` 自動偵測 WCAG 違規，整合到既有 5 個 smoke tests + 新增 Operator Wizard 12 tests
- **Property-based testing**（新增 22 tests）：Hypothesis 覆蓋 tenant name RFC 1123 validation、SHA-256 hashing、drift detection symmetry、YAML round-trip、kustomization builder。`@settings(max_examples=100)` 確保覆蓋
- **Go `-race` 全通過**：Phase .e 發現並修復 async/taskmanager.go + ws/hub_test.go data race。`Get()` 改為回傳 deep copy snapshot 防止併發讀寫
- **大型 Python 工具重構**：`generate_alertmanager_routes.py`（1,474→1,645 lines，21 helpers extracted，>100 行函式 4→0）+ `init_project.py`（1,404→1,438 lines，6 helpers extracted）
- **aria-live regions**：tenant-manager.jsx 新增 4 個 region（sidebar, PRs banner, batch, tenant grid）+ threshold-heatmap.jsx 新增 3 個 region
- **Batch response summary**：tenant_batch.go + group_batch.go 回傳 `summary` 欄位（"N succeeded, M failed"）
- **version-consistency hook 擴展**：覆蓋 e2e/package.json、JSX 工具版號
- **tool-registry.yaml 對齊**：補齊 3 個缺失條目（rbac-setup-wizard, release-notes-generator, threshold-heatmap）

### 數字

| 項目 | v2.5.0 | v2.6.0 | 變化 |
|------|--------|--------|------|
| JSX 互動工具 | 38 | 42 | +4 |
| ADRs | 10 | 11（+ ADR-011）+ ADR-008 addendum | +1 |
| Operator 子文件 | 1 | 10（4 ZH + 4 EN + 2 hub） | +9 |
| Go test packages（`-race` clean） | — | 11 packages, 0 race | NEW |
| Property-based tests (Hypothesis) | 0 | 22 | NEW |
| Helm chart features | — | `rules.mode` toggle + ServiceMonitor | NEW |
| Write-back 模式 | 1（direct） | 4（direct / pr / pr-github / pr-gitlab） | +3 |
| Platform providers | 0 | 2（GitHub + GitLab） | NEW |
| Python 工具 | 91 | 95 | +4 |
| Pre-commit hooks | 19 auto + 9 manual | 19 auto + 10 manual | +1 manual |
| 環境變數（tenant-api） | ~10 | ~18 | +8（Write-back + GitLab） |

### 🐛 Bug Fixes

- `migrate_to_operator.py`：`discover_tenant_configs()` 靜默過濾無效 tenant 名稱 → 改為回報至 `analysis["issues"]` 清單
- `tracker.go`：`RegisterPR()` 同 tenant 可能重複 append → 改為 replace-or-append 邏輯
- `migration-roi-calculator.jsx`：2 個 label 未翻譯
- index.html：light-mode `.journey-phase-badge` + `.card-icon` 殘留 hardcoded hex color → 全部改用 design tokens
- README.md / README.en.md：badge 版號 v2.5.0 → v2.6.0
- troubleshooting.en.md：缺少 Prometheus Operator 章節 → 新增完整診斷+修正步驟+Rollback 程序
- troubleshooting.md：Operator 章節僅有診斷 → 補充三種修正步驟 + Rollback 程序

---

## [v2.5.0] — Multi-Tenant Grouping × Saved Views × E2E Testing (2026-04-06)

v2.5.0 在 v2.4.0 建立的 Tenant API 基礎上，實現租戶分群管理（ADR-010）、Saved Views、Playwright E2E 測試基礎，並新增 4 個互動工具。

### Multi-Tenant Grouping（ADR-010）

- 新增 `conf.d/_groups.yaml` 儲存結構：靜態 `members[]` 成員清單，Git 版本化，可 code review
- Group CRUD API：`GET/PUT/DELETE /api/v1/groups/{id}` + `POST /api/v1/groups/{id}/batch` 批量操作
- Permission-filtered listing：ListGroups 只回傳使用者有權限存取至少一個成員的 group
- 批量操作逐 tenant 驗證寫入權限，部分失敗不影響已成功項目

### Saved Views API

- 新增 `conf.d/_views.yaml`：持久化篩選條件（environment + domain + 自訂 filter 組合）
- CRUD 端點：`GET/PUT/DELETE /api/v1/views/{id}`，支援使用者自建常用視圖
- 與 Portal tenant-manager 整合：一鍵切換預設篩選

### Tenant Metadata 擴展

- 新增可選欄位：`environment`、`region`、`domain`、`db_type`、`tags[]`、`groups[]`
- 全部向後相容——未設定 metadata 的 tenant 不受影響
- Metadata 僅 API/UI 層使用，不影響 Prometheus metric cardinality

### RBAC 增強

- `_rbac.yaml` 新增 `environments[]` 和 `domains[]` 可選過濾欄位
- 支援「特定 group 只能管理 production 環境」等細粒度控制

### 新增互動工具（34 → 38 JSX tools）

- **Deployment Profile Wizard** (`deployment-wizard.jsx`)：互動式 Helm values 產生器
- **RBAC Setup Wizard** (`rbac-setup-wizard.jsx`)：互動式 `_rbac.yaml` 產生
- **Release Notes Generator** (`release-notes-generator.jsx`)：從 CHANGELOG 自動產生角色導向更新摘要
- **Threshold Heatmap** (`threshold-heatmap.jsx`)：跨 tenant 閾值分佈熱力圖 + 離群偵測 + CSV 匯出

### Playwright E2E 測試基礎

- 5 個 critical path spec（38 個 test case）：portal-home、tenant-manager、group-management、auth-flow、batch-operations
- Mock API 隔離（無外部依賴）、GitHub Actions CI 整合
- `tests/e2e/playwright.config.ts` + `.github/workflows/playwright.yml`

### CI/CD 改進

- tenant-api Go 測試納入 CI pipeline（2,115 行測試程式碼）
- Release 流程強化：`make pre-tag` 閘門、`bump_docs.py` 新增 tenant-api 版號線

### 數字

| 項目 | v2.4.0 | v2.5.0 | 變化 |
|------|--------|--------|------|
| JSX 互動工具 | 34 | 38 | +4 |
| ADRs | 9 | 10 | +1（ADR-010） |
| Playwright E2E specs | 0 | 5（38 test cases） | NEW |
| API 端點 | ~10 | ~16 | +6（groups + views） |

---

## [v2.4.0] — 防守深化 × 體質精簡 × 租戶管理 API (2026-04-05)

v2.4.0 的核心是「從能用到好管」：將 v2.3.0 release 暴露的手動痛點全面自動化（Phase A），對膨脹的核心檔案進行結構性重構（Phase B/B.5），引入 Tenant Management API 作為管理平面（Phase C），並重整 Playbook 體系（Phase D）。

### Phase A — 防守工具補強

將 v2.3.0 release 過程中手動發現的 6 類問題轉化為 pre-commit hook，auto hooks 從 13 個增至 19 個。

- **`check_build_completeness.py`**：`build.sh` ↔ `COMMAND_MAP` 雙向同步檢查，防止 Docker image 中工具遺漏
- **`check_bilingual_structure.py`**：ZH/EN 文件 heading hierarchy 骨架比對 + README 雙語導航對稱性
- **`check_jsx_i18n.py`**：`TOOL_META` ↔ `CUSTOM_FLOW_MAP` key set 一致性、`window.__t` 雙參數驗證
- **`check_makefile_targets.py`**：每個 `dx/generate_*.py` 和 `dx/sync_*.py` 工具被至少一個 Makefile target 引用
- **`check_metric_dictionary.py`**：`metric-dictionary.yaml` 與 Rule Pack YAML 交叉驗證，偵測 stale/undocumented entries
- **`check_cli_coverage.py` hook 化**：從測試升級為 pre-commit auto hook，cheat-sheet ↔ cli-reference ↔ COMMAND_MAP 三向一致
- **`_lint_helpers.py`**：抽取 `parse_command_map()`、`parse_build_sh_tools()`、`BUILD_EXEMPT` 等共用邏輯，消除 ~80 行重複

### Phase B — Go config.go 分拆 + 程式碼體質改善

- **config.go 拆分**（2,093 行 → 4 檔案）：`config_types.go`（268 行，型別定義）+ `config_parse.go`（277 行，YAML 解析）+ `config_resolve.go`（750 行，ResolveAt + 驗證）+ `config.go`（823 行，ConfigManager + 公開 API）
- 拆分為純結構移動，public API 語意不變，benchmark 差異 -0.3% ~ -5.0%（±5% 以內）
- **config_test.go table-driven 重構**：4,236 → 3,929 行（-7.2%），38 個重複 test function 收斂為 8 個 table-driven test，test function 總數 145 → 115
- Go 全部 145 測試通過，Python 3,657 passed / 44 skipped / 0 failed

### Phase B.5 — 文件與測試瘦身

Phase B 做到了「結構整理」，B.5 補做「內容精簡」。

- **合併 `context-diagram.md` → `architecture-and-design.md`**：~70% 重疊內容消除，淨刪 ~1,165 行，docs/ 檔案數 115 → 113
- **`incremental-migration-playbook.md` 瘦身**：1,165 行 → 575 行（-50.6%），冗長 JSON 範例改為摘要，手動 kubectl 序列改為 `da-tools` 命令
- **三態說明集中化**：`tenant-lifecycle.md` 的 60 行重複三態解釋改為 hyperlink + 3 行速查
- **版號全域修正**：44 處過時版號更新 + 文件計數修正
- 文件總計：docs/ -2,362 行（-6.4%），-2 個檔案

### Phase C — Tenant Management API（ADR-009）

新增 `components/tenant-api/` Go 元件，為 da-portal 加入 Backend API。

**架構決策（ADR-009）**
- API 語言選 Go：與 threshold-exporter 共用 `pkg/config` 解析邏輯，避免 Go↔Python 雙端維護
- 認證用 oauth2-proxy sidecar：API server 零 auth 程式碼，讀 `X-Forwarded-Email` / `X-Forwarded-Groups` header
- 寫回用 commit-on-write：UI 操作 → API → 修改 YAML → git commit（操作者名義），保留完整 audit trail
- RBAC 用 `_rbac.yaml` + `atomic.Value` 熱更新：lock-free 讀取，與 threshold-exporter reload 模式一致
- 不引入資料庫——Git repo 就是 database

**`pkg/config/` 抽取**
- 將 threshold-exporter 的型別與解析邏輯抽入 `components/threshold-exporter/app/pkg/config/`（`types.go` + `parse.go` + `resolve.go`）
- tenant-api 透過 `go.mod replace` directive 直接 import 共用型別

**API 端點**
- `GET /api/v1/tenants` — 租戶列表（支援 group/env 篩選）
- `GET/PUT /api/v1/tenants/{id}` — 單一租戶 CRUD
- `POST /api/v1/tenants/{id}/validate` — 乾跑驗證（不寫入）
- `POST /api/v1/tenants/batch` — 批量操作（`sync.Mutex` 同步，response 預留 `task_id`）
- `GET /api/v1/tenants/{id}/diff` — 預覽變更差異
- Health check / readiness probe / Prometheus metrics

**Portal 降級安全**：API 不可用時，tenant-manager.jsx 自動降級為 platform-data.json 唯讀模式。

**交付物**：Go binary + Docker image（distroless base）+ Helm chart + K8s manifests + 五線版號新增 `tenant-api/v*`

### Phase D — Playbook 重整 + 文件治理

- Playbook 結構化：testing-playbook 五段分層、benchmark-playbook 加入決策樹、windows-mcp-playbook 32 個 pitfall 分類索引
- `bump_docs.py` 自動計數功能：掃描並更新散落各處的工具數量、Rule Pack 數量等
- doc-map.md 自動生成預設包含 ADR

### 數字

| 項目 | v2.3.0 | v2.4.0 | 變化 |
|------|--------|--------|------|
| Pre-commit hooks | 13 auto + 7 manual | 19 auto + 9 manual | +6 auto, +2 manual |
| Go config.go | 2,093 行 × 1 檔 | 4 檔（268 + 277 + 750 + 823） | 結構拆分 |
| config_test.go | 4,236 行 / 145 函式 | 3,929 行 / 115 函式 | -7.2% / table-driven |
| docs/ 行數 | 37,059 | 34,697 | -2,362（-6.4%） |
| Components | 3 | 4（+ tenant-api） | +1 |
| ADRs | 8 | 9（+ ADR-009） | +1 |
| JSX 互動工具 | 29 | 34 | +5 |
| 版號線 | 4 | 5（+ tenant-api/v*） | +1 |
| Python 工具 | 84 | 91 | +7 |

---

## [v2.3.0] — Operator-Native × Management UI × Platform Maturity (2026-04-04)

v2.3.0 聚焦四大主題：Operator-Native 整合、Multi-Instance Management UI、Portal & Doc 成熟度、品質閘門升級。

### Phase .a — Portal & DX Foundation

**Self-Service Portal 模組化**
- `self-service-portal.jsx`（1,376 行）→ 5 個模組：`portal-shared.jsx`（共用常數/函式/元件）+ `YamlValidatorTab.jsx` + `AlertPreviewTab.jsx` + `RoutingTraceTab.jsx` + coordinator
- 新增 `dependencies` frontmatter 機制：jsx-loader.html 支援 YAML frontmatter 中宣告依賴，依序載入 → `loadDependency()` / `loadDependencies()` / `transformImports()`
- `window.__portalShared` 模式：共用模組透過全域變數註冊，tab 模組解構取用

**Template Gallery 外部化**
- 24 個模板 → `docs/assets/template-data.json`（雙語 `{zh, en}` 物件格式 + `category` 欄位）
- `template-gallery.jsx` 改為 `useEffect` fetch 載入，新增 loading/error 狀態
- 檔案大小：806 → 293 行（-64%）

**Portal Hub 五層重組**
- 29 個工具卡片從 2 區（Interactive / Advanced）→ 5 層級：Start Here、Day-to-Day、Explore & Learn、Simulate & Analyze、Platform Operations
- 新增 Quick Access 面板（5 個常用工具快捷連結）
- 每層級附色彩標籤（Onboarding / Core Workflow / Reference / What-If / Engineer）
- Role filter 同時作用於 Quick Access chips
- Tour 步驟更新、Footer 版號同步

**文件模板系統**
- 新增 `docs/internal/doc-template.md`：定義文件標準結構（frontmatter + 必要 section + Related Resources）
- 新增 `scripts/tools/lint/check_doc_template.py`：frontmatter 完整性 + Related Resources 存在性 + 版號一致性

**`_lib_python.py` 模組拆分**
- `_lib_python.py` → 4 個子模組：`_lib_constants.py`（守護值/常數）+ `_lib_io.py`（檔案 I/O）+ `_lib_validation.py`（驗證邏輯）+ `_lib_prometheus.py`（HTTP/Prometheus 查詢）
- 原檔保留為 re-export facade（向後相容，53 行）

**SAST Rule 7**
- 新增 `TestStderrRouting`：AST 掃描 `print("ERROR..."` / `print("Error..."` 確保附帶 `file=sys.stderr`
- 支援 literal string 和 f-string 兩種格式偵測

---

### Phase .b — Operator-Native + Federation

**ADR-008: Operator-Native Integration Path**
- 雙路整合架構決策：既有 ConfigMap 路徑保留，新增 Operator-Native 模式作為 BYO 方案
- 工具鏈適配而非平台重寫原則——threshold-exporter Go 核心語意不變
- 新增 `detectConfigSource()` 函式：逐級檢測 operator env var → git-sync `.git-revision` 文件 → configmap（預設）

**Prometheus Operator 整合指南**
- 新增 `docs/prometheus-operator-integration.md`（雙語 zh + en）：架構圖、CRD 對應、3 個部署場景（all-in-one / mixed / operator-only）
- BYO 文件清理：移除 Prometheus Operator appendices，改為重定向至新指南
- ServiceMonitor / PrometheusRule / AlertmanagerConfig CRD 映射表

**da-tools Operator 工具**
- **`da-tools operator-generate`** — 從 Rule Packs + Tenant 配置產生 PrometheusRule / AlertmanagerConfig / ServiceMonitor CRD YAML
  - 支援 `--namespace` / `--labels` / `--annotations` 自訂，`--output-format yaml | json`
  - 整合於 da-tools entrypoint + build.sh 打包
- **`da-tools operator-check`** — CRD 驗證工具：PrometheusRule 語法 + AlertmanagerConfig 路由合法性 + ServiceMonitor label 一致性
  - 支援 `--kubeconfig` / `--context` 直連 K8s 驗證，亦支援離線 YAML 驗證
  - Registered in CI lint pre-commit hooks

**Config Info Metric（四層感知）**
- 新增 `threshold_exporter_config_info{config_source, git_commit}` info metric
- 三種模式 + 自動偵測：
  - `configmap`（預設）：從 ConfigMap mount path 讀取 config version
  - `git-sync`：讀取 `.git-revision` 共享 volume 文件，提供 git commit SHA
  - `operator`：讀取 env var `CONFIG_SOURCE=operator` + `GIT_COMMIT=<sha>`
- `detectConfigSource()` 呼叫於 reload 時，確保 metric 實時反映部署形態

**Federation Scenario B（邊緣-中央分裂）**
- **`da-tools rule-pack-split`** — Rule Pack 聯邦分裂工具：
  - Part 1（正規化層）：邊緣側 metric value 驗證、單位轉換、異常值濾除 → 產生 Prometheus RecordingRules
  - Parts 2+3（閾值 + 警報層）：中央側聚合、cross-edge 關聯、全域告警決策 → 產生 Alerting Rules
  - 支援 `--operator` CRD 輸出 + `--gitops` 模式（目錄結構）
  - 關鍵特性：無狀態 split（idempotent）、邊緣 auto-healing（快照回滾）
- **`federation-integration.md` §8** — Scenario B 完整文件：三階段部署（邊緣佈建 → 中央策略 → 端對端驗證）、MTTR 優化、成本模型

**Go 單元測試（+12 tests，覆蓋率 87% → 94%）**
- WatchLoop 整合測試：無檔案變動 / 新增檔案 / 更新現有檔案
- `resolveConfigPath()` 三情案例：configmap flag / git-sync flag / 未設定（預設 configmap）
- `detectConfigSource()` 四情案例：configmap（預設）/ git-sync / operator / precedence（operator > git-sync > configmap）
- Config Info metric 收集器三情案例：各模式 value 驗證 + label 正確性
- Fail-Safe Reload E2E：config 不可讀時 fallback 邏輯

---

### Phase .c — Management UI + Intelligence

**Tenant Manager Data Foundation**
- 新增 `scripts/tools/dx/generate_tenant_metadata.py`：從 `conf.d/` 目錄結構推斷租戶 metadata
  - Rule Pack 推斷：根據 YAML 中 metric prefix 比對 Rule Pack 定義
  - 運營模式推斷：`_silent_mode` / `_state_maintenance` 標誌偵測
  - 路由通道推斷：`_routing` 配置解析
- 擴展 `scripts/tools/dx/generate_platform_data.py`：產出的 `platform-data.json` 新增 `tenant_groups` + `tenant_metadata` 結構
- Tenant metadata 版本化：支援 `--output-dir` 自訂輸出路徑，方便 GitOps 集成

**Tenant Manager UI 元件**
- 新增 `docs/interactive/tools/tenant-manager.jsx`（~650 行）：
  - 響應式卡片牆佈局，環境/層級徽章（dev/staging/prod + app/infra/platform）
  - 運營模式指示器：Normal / Silent / Maintenance 視覺標記 + expires 倒數
  - 批量操作：批次維護/靜默模式 YAML 產生器，支援日期範圍選擇
  - 篩選+搜尋：按環境/層級/模式多維度過濾，模糊搜尋租戶名
- 加入 `tool-registry.yaml` + Portal Hub Tier 1 (Day-to-Day 層級)

**閾值推薦 × Portal 智慧**
- 新增 `docs/assets/recommendation-data.json`：15 個核心指標的 P50/P95/P99 預計算資料
  - 資料來源：歷史基線 + 業界最佳實踐
  - 格式：`{metric_name: {p50, p95, p99, source, last_updated}}`
- 擴展 `docs/interactive/tools/AlertPreviewTab.jsx`：
  - Progress bar 上疊加 recommended value marker 視覺指示
  - Confidence badge（high/medium/low）顯示推薦可信度
  - 新增 "Apply Recommended Values" 按鈕，一鍵生成更新 YAML

**OPA/Rego 策略整合**
- 新增 `scripts/tools/ops/policy_opa_bridge.py`（~450 行）：tenant YAML → OPA input JSON 轉換 + 雙模式評估
  - 轉換函式：YAML 欄位 → OPA JSON 輸入格式映射（支援 nested policies）
  - 評估模式：REST API 模式（連接遠端 OPA 伺服器）+ 本地 opa binary 模式
  - 違規輸出格式轉換：OPA violations → da-tools 標準格式（location + description）
- `scripts/policies/examples/` 新增三個 Rego 範例策略：
  - `routing-compliance.rego`：路由規則命名 / receiver type / group_wait 範圍 validation
  - `threshold-bounds.rego`：閾值範圍檢查 / 關鍵指標預留冗餘
  - `naming-convention.rego`：租戶/告警 ID 命名規範 + Prefix 合法性
- 登記為 `da-tools opa-evaluate` 子命令 + CI lint 整合

**Portal i18n Lint 工具**
- 新增 `scripts/tools/lint/check_portal_i18n.py`（~250 行）：掃描 JSX 檔案尋找硬編碼字串
  - AST 解析：偵測 string literal 未用 `window.__t()` 包裝的情況
  - 支援 `--fix-mode`：自動生成修復建議（帶位置資訊）
  - 排除清單：URL / 特殊字元序列 / i18n 函式呼叫內部字串
- 加入 pre-commit manual-stage hooks 為 `check-portal-i18n`

---

### Phase .d — Quality Gate + CI Maturity

**GitHub Actions CI Matrix**
- 新增 `.github/workflows/ci.yml`：Python 3.10/3.13 × Go 1.22/1.26 矩陣（4 × 2 = 8 組合）
- 4 個主 jobs：lint（文件+工具格式）、python-tests（pytest + coverage）、go-tests（threshold-exporter）、lint-docs（SAST + doc 品質）
- pip/Go module 緩存策略、coverage artifacts 產生、失敗時自動 debug log 產出

**Coverage Gate 強制**
- `pyproject.toml` 新增 `fail_under = 85`，CI 強制 `--cov-fail-under=85` 執行
- README.md 新增 CI badge 與 coverage badge（green ≥85%、yellow 80–85%、red <80%）
- Python 工具預期整體覆蓋率 ≥85%

**Python 型別系統加強**
- `_lib_constants.py`、`_lib_io.py`、`_lib_validation.py`、`_lib_prometheus.py` 加入完整型別提示
- 新增 `mypy.ini`：strict mode for all `_lib_*` modules、relaxed mode for test files
- CI lint job 新增 `mypy scripts/tools/_lib_*.py --config-file=scripts/tools/mypy.ini` 步驟

**Integration + Snapshot 測試**
- `tests/test_tool_exit_codes.py`（parametrized）：全部 84+ 工具的 `--help` + invalid args exit code 合約測試
- `tests/test_pipeline_integration.py`：scaffold → validate → routes 完整 pipeline 端對端測試
- `tests/test_snapshot.py`：help output stability snapshot tests，支援 `--snapshot-update` CI 模式

**Pre-commit Hook 驗證確認**
- 確認 13 個 auto-run hooks + 7 個 manual-stage hooks 全部運作，Phase .a–.c 新增項目完全涵蓋
- `make pre-commit-audit` 新增 make 目標印出 hook 清單與觸發規則

---

## [v2.2.0] — 採用管線 + UX 升級 + 運維工具 (2026-03-18)

v2.2.0 聚焦三大主題：降低採用門檻的 Adoption Pipeline、Portal 互動體驗全面升級、配置運維新工具。新增 2 個 CLI 工具、3 個互動工具、Portal 三大 Tab 重構、24 個 Template Gallery 模板、5-tenant 展演腳本與 Hands-on Lab。

### 採用管線（Phase A — Adoption Pipeline）

- **`da-tools init`** — 專案骨架一鍵產生：CI/CD pipeline（GitHub Actions / GitLab CI）、`conf.d/` 目錄（含 `_defaults.yaml` + tenant YAML）、Kustomize overlays、`.pre-commit-config.da.yaml`，支援 `--non-interactive` 自動模式
- **GitOps CI/CD 整合指南** (`docs/scenarios/gitops-ci-integration.md`) — 三階段管線（Validate → Generate → Apply）、ArgoCD / Flux 整合、PR Comment Bot 工作流
- **Kustomize Overlays** — `configMapGenerator` 模式產生 threshold-config ConfigMap

### UX 升級（Phase B — Portal & Templates）

**Self-Service Portal 重構（3 Tab）**
- **Tab 1 (YAML Validation)**: Rule Pack 多選 → metric autocomplete → 動態 sample YAML 產生 → 即時驗證（含 pack-aware metric key 交叉檢查）
- **Tab 2 (Alert Preview)**: Pack-grouped 滑桿、視覺化閾值條、disabled/no-threshold 狀態顯示、severity dedup 說明
- **Tab 3 (Routing Trace)**: Metric+severity 輸入 → Alert origin → Inhibit check → 四層合併 → Domain Policy check → 通知派送 → NOC 副本

**Template Gallery 擴充（6 → 24 模板）**
- 7 場景模板：ecommerce、iot-pipeline、saas-backend、analytics、enterprise-db、event-driven、search-platform
- 13 Quick Start 模板：每個可選 Rule Pack 各一
- 4 特殊模板：maintenance、routing-profile、finance-compliance、minimal
- View mode 切換（All / Scenarios / Quick Start）+ Pack filter chips + Coverage summary

**新增互動工具**
- **CI/CD Setup Wizard** (`cicd-setup-wizard.jsx`) — 5 步精靈產生 `da-tools init` 命令：CI Platform → Deploy Mode → Rule Packs → Tenants → Review & Generate（第 27 個 JSX 工具）
- **Notification Template Previewer** (`notification-previewer.jsx`) — 6 種 receiver 通知預覽（Slack / Email / PagerDuty / Webhook / Teams / Rocket.Chat）+ Dual-Perspective annotation 展示 + Severity Dedup 說明（第 28 個）
- **Platform Health Dashboard** (`platform-health.jsx`) — 平台健康儀表板：元件狀態、租戶概覽、Rule Pack 使用分佈、Reload 事件時間線（第 29 個）

**展演與教學**
- **Demo Showcase** (`scripts/demo-showcase.sh`) — 5-tenant 完整展演腳本（prod-mariadb / prod-redis / prod-kafka / staging-pg / prod-oracle），7 步驟自動執行，支援 `--quick` 模式
- **Hands-on Lab** (`docs/scenarios/hands-on-lab.md`) — 30–45 分鐘 Docker-based 實戰教程，8 個練習覆蓋 init → validate → routes → routing trace → blast radius → three-state → domain policy

### 運維工具（Phase C — Operations）

- **`da-tools config-history`** — 配置快照與歷史追蹤：`snapshot` / `log` / `show` / `diff` 子命令，`.da-history/` 存儲，SHA-256 變更偵測，git-independent 輕量級版本控制

### 漸進式遷移 Playbook

- **`docs/scenarios/incremental-migration-playbook.md`** — 四階段雙軌並行遷移法（Strangler Fig Pattern）：Phase 0 Audit（`onboard` + `blind-spot`）→ Phase 1 Pilot（單一 domain 影子部署）→ Phase 2 Dual-Run（`shadow-verify` 品質比對）→ Phase 3 Cutover（逐 domain 切換）→ Phase 4 Cleanup。每步有 CLI 指令、預期輸出、回退方式
- **`architecture-and-design.md` §2.13** — 新增效能架構說明：Pre-computed Recording Rule vs Runtime Aggregation 的 PromQL 對比，解釋為什麼 tenant 增加不會導致 Prometheus CPU/Memory 暴增

### GitOps Native Mode

- **`da-tools init --config-source git`** — 產生 git-sync sidecar Kustomize overlay，threshold-exporter 直接從 Git 倉庫讀取配置，省去 ConfigMap 中間層。支援 SSH / HTTPS 認證、自訂分支與路徑。git-sync sidecar 寫入 emptyDir shared volume，threshold-exporter 的既有 Directory Scanner + SHA-256 hot-reload 機制無縫復用
- **`da-tools gitops-check`** — GitOps Native Mode 就緒度驗證工具，三個子命令：`repo`（Git 倉庫可達性 + 分支驗證）、`local`（本地 conf.d/ 結構驗證）、`sidecar`（K8s git-sync 部署狀態檢查），支援 `--json` 和 `--ci` 模式
- **Container Image Security Hardening** — 三層防護：base pin + build-time upgrade + attack surface reduction
  - threshold-exporter：`alpine` → `distroless/static-debian12:nonroot`（零 CVE，無 shell/apk/openssl）
  - da-tools：`python:3.13-alpine` → `python:3.13.3-alpine3.22` multi-stage build（修復 CVE-2025-48174, CVE-2025-15467）
  - da-portal：`nginx:1.28-alpine` → `nginx:1.28.0-alpine3.22` + `apk del libavif gd libxml2`（移除未使用 library，消除掃描器 false positive）

### 數字

| 項目 | v2.1.0 | v2.2.0 | 變化 |
|------|--------|--------|------|
| Python 工具 | 73 | 77 | +4 |
| da-tools CLI 命令 | 27 | 36 | +9 |
| JSX 互動工具 | 26 (+1 wizard) | 29 | +3 |
| Template Gallery 模板 | 6 | 24 | +18 |
| 場景文件 | 6 | 9 | +3 |
| Makefile targets | — | +1 (`demo-showcase`) | NEW |

---

## [v2.1.0] — 運維自助 + 告警智能化 + 性能優化 + 跨域路由 (2026-03-17)

v2.1.0 自 v2.0.0 起的全量升級。涵蓋 Go Exporter 增量熱載入、告警關聯分析、跨域路由架構 (ADR-006/007)、生態整合 (Backstage Plugin)、5 個新 CLI 工具、3 個互動工具、測試 +75%（1,759 → 3,070）、文件治理與正確性全面校正。

### Go Exporter 核心

**Incremental Hot-Reload (§5.6)**
- per-file SHA-256 index + parsed config cache，WatchLoop 增量重載路徑
- `ConfigManager` 新增 `fileHashes` / `fileConfigs` / `fileMtimes` 欄位
- `scanDirFileHashes()` — mtime guard + 輕量 hash check（mtime 未變直接跳過 I/O）
- `IncrementalLoad()` — 比對 per-file hash → 只重新解析 changed/added files → `mergePartialConfigs()`
- `fullDirLoad()` — 完整載入並初始化 cache（首次載入或 fallback）
- `applyBoundaryRules()` — 提取為獨立函式供共用
- **效能優化**：logConfigStats 取代 Resolve()、mtime guard、incremental merge（tenant 檔變動直接 patch）、byte cache（scan 快取復用，免除重複 I/O）
- 15 個 Go tests + 5 個 benchmarks（含 NoChange / OneFileChanged / ScanHashes / MergePartials）

**程式碼品質**
- 4 處 error print 修正為 `stderr` 輸出
- `parsePromDuration` / `isDisabled` / `clampDuration` 新增單元測試
- Go test 增加 config_test.go（801 行）+ config_bench_test.go（268 行）+ main_test.go（97 行）

### 跨域路由架構（ADR-006 + ADR-007）

**ADR-006: Tenant Mapping Topologies (1:1, N:1, 1:N)**
- 資料面映射方案：Prometheus Recording Rules 實現 1:N 映射（exporter 零修改）
- `generate_tenant_mapping_rules.py` — 讀取 `_instance_mapping.yaml`，產出 Recording Rules（36 tests）
- `scaffold_tenant.py` 新增 `--topology=1:N`、`--mapping-instance`、`--mapping-filter` 參數（9 tests）
- 範例設定檔 `_instance_mapping.yaml`

**ADR-007: Cross-Domain Routing Profiles**
- 四層合併管線：`_routing_defaults` → `routing_profiles[ref]` → tenant `_routing` → `_routing_enforced`
- `generate_alertmanager_routes.py` 擴展：profile 解析 + `check_domain_policies()` 驗證（21 tests）
- `scaffold_tenant.py` 新增 `--routing-profile` 參數
- 重構 `_parse_config_files()` → `_parse_platform_config()` + `_parse_tenant_overrides()` 子函式
- 範例設定檔 `_routing_profiles.yaml`、`_domain_policy.yaml`

**ADR-007 工具生態**
- `explain_route.py` — 路由合併管線除錯器：四層展開、`--show-profile-expansion`、`--json`、da-tools CLI 整合（25 tests）
- `check_routing_profiles.py` — CI lint 工具：未知 profile ref、孤立 profile、格式錯誤 constraints、`--strict` 模式（28 tests + pre-commit hook）

### 新增 CLI 工具

- **`da-tools test-notification`** — 6 種 receiver 連通性測試（webhook/slack/email/teams/pagerduty/rocketchat），Dry-run / CI gate / per-tenant 批次。57 tests，97% 覆蓋率
- **`da-tools threshold-recommend`** — 基於歷史 P50/P95/P99 的閾值推薦引擎，純 Python 統計，信心等級分級。54 tests，96% 覆蓋率
- **`da-tools alert-correlate`** — 告警關聯分析：時間窗口聚類 + 關聯分數 + 根因推斷，支援線上/離線模式。95% 覆蓋率
- **`da-tools drift-detect`** — 跨叢集配置漂移偵測：SHA-256 manifest 比對，pairwise 多目錄分析 + 修復建議。99% 覆蓋率
- **`da-tools explain-route`** — 路由合併管線除錯器（ADR-007），25 tests

### 生態整合

- **Backstage Plugin**：`components/backstage-plugin/` TypeScript/React plugin
  - `DynamicAlertingPage` + `DynamicAlertingEntityContent`
  - `PrometheusClient` API 層：via Backstage proxy 查詢 threshold / silent_mode / ALERTS
  - Entity 整合：`dynamic-alerting.io/tenant` annotation → 自動對應租戶

### 互動工具

- **Multi-Tenant Comparison** (`multi-tenant-comparison.jsx`)：Heatmap 色彩矩陣 + Outlier detection + Divergence Ranking（第 25 個 JSX 工具）
- **Alert Noise Analyzer** (`alert-noise-analyzer.jsx`)：MTTR 計算、震盪偵測、去重空間分析、Top noisy alerts（第 26 個）
- **ROI Calculator** (`roi-calculator.jsx`)：Rule 維護 / Alert Storm / Time-to-Market 三模型成本分析（第 27 個）

### DX Tooling

- **`check_frontmatter_versions.py`** — frontmatter version 全域掃描 + `--fix` 自動修復（29 tests）
- **`coverage_gap_analysis.py`** — per-file 覆蓋率排行報表（22 tests）
- **`check_bilingual_content.py`** — 雙語內容 CJK 比例 lint
- **`check_doc_links.py`** — 跨語言對應檔案驗證
- **`validate_all.py`** 增強：`--notify`（桌面通知）、`--diff-report`（CI 失敗自動 diff）
- **`generate_rule_pack_stats.py --format summary`** — Badge 風格單行輸出
- **Snapshot tests v2** — alert_correlate、drift_detect、bilingual_content 快照測試

### 安全加固

- SAST 規則擴充：6 rules 自動掃描（encoding + shell + chmod + yaml.safe_load + credentials + dangerous functions），189 patterns
- NetworkPolicy 精細化、container security context 強化
- 憑證掃描 + `.env` 防護 + `os.chmod 0o600` 補齊
- **CVE 緩解**：CVE-2025-15467 (openssl CVSS 9.8 pre-auth RCE) + CVE-2025-48174 (libavif buffer overflow)
  - 所有 Dockerfile 加入 `apk --no-cache upgrade` 拉取安全修補
  - `da-tools` base image pin 從 `python:3.13-alpine` → `python:3.13.2-alpine3.21`
- **CI Image Scanning**：release workflow 三個 image 均加入 Trivy 掃描（CRITICAL + HIGH 阻斷）

### 品質閘門

- Pre-commit hooks：12 → **13** 個 auto-run（新增 `routing-profiles-check`）
- `build.sh` 修補：新增遺漏的 `alert_correlate`、`notification_tester`、`threshold_recommend` 打包

### 測試覆蓋率

Python 測試總數從 v2.0.0 的 1,759 提升至 **3,070**（+75%）。v2.1.0 新增工具均達 95%+ 覆蓋率，5 個既有工具從 41–74% 提升至 63–99%。Coverage gate 維持 `fail_under=64`，實際整體覆蓋率高於此基線。

### 數字

| 項目 | v2.0.0 | v2.1.0 | 變化 |
|------|--------|--------|------|
| Python 工具 | 62 | 73 | +11 |
| da-tools CLI 命令 | 23 | 27 | +4 |
| JSX 互動工具 | 24 | 26 (+1 wizard) | +3 |
| ADRs | 5 | 7（006/007 Accepted） | +2 |
| Python 測試 | 1,759 | 3,070 | +1,311 |
| Pre-commit hooks | 12 + 5 manual | 13 + 5 manual | +1 |
| Go tests (new files) | — | +3 files (1,166 lines) | NEW |

### Benchmark — Incremental Hot-Reload（Go, `-count=3` median）

| Benchmark | ns/op | B/op | allocs/op |
|-----------|------:|-----:|----------:|
| IncrementalLoad_NoChange_10 | 165,700 | 34,272 | 176 |
| IncrementalLoad_NoChange_1000 | 1,528,000 | 2,027,264 | 13,085 |
| IncrementalLoad_OneFileChanged_10 | 220,600 | 73,280 | 241 |
| IncrementalLoad_OneFileChanged_1000 | 6,908,000 | 6,652,880 | 22,211 |
| ScanDirFileHashes_1000 | 1,206,000 | 1,985,200 | 13,012 |

### 文件治理與正確性

**Root README (zh/en) 增強**
- 開頭改為問題導向定位（規則膨脹 + 變更瓶頸），新增「適用場景」聲明與版本 badge
- 「關鍵設計決策」表新增 ADR 連結欄 + Sentinel 三態控制、四層路由合併兩行
- Quick Start 下方新增「生產部署」指引，文件導覽新增 Day-2 Operations 路徑

**ADR 生命週期更新**
- ADR-006/007：`📋 Proposed` → `✅ Accepted (v2.1.0)`，checklist 改為實作摘要 + 後續方向
- ADR-004：「現況與後續方向」替代舊 Roadmap 段落
- ADR-001/003：新增 v2.1.0 living-doc 狀態行
- ADR-002/004：新增「相關決策」交叉引用（ADR-005/006）

**architecture-and-design.md**
- 新增 §2.12 Routing Profiles 與 Domain Policies（四層合併管線 Mermaid 圖）
- 「本文涵蓋內容」補上三態模式、Dedup、路由系統
- 拆分文件導覽表移除過時 §N 前綴
- ADR-006 工具引用、Rule Pack 數量修正、雙語 annotation 章節翻譯

**benchmarks.md 重構**
- §8（Alertmanager Idle-State）合併至 §10（Under-Load）作為 baseline 比較表
- §13（pytest-benchmark）去重：移除與 §7 重複的 route generation 行
- 傳統方案估算加註推算基礎（per-rule ~0.3ms / ~60KB）
- 自引用修正、相關資源連結格式修正

**docs/README.md (zh/en) 去重**
- 移除與 root README 重複的「工具速查」22 行表 → 精簡為摘要 + 連結
- 移除重複的「快速命令」和「版本與維護」段落

**Component README 修正**
- threshold-exporter：斷裂 §11.1 引用 → 指向 `gitops-deployment.md`
- da-tools：版號表 `v2.0.0` → `v2.1.0`，移除過時措辭
- da-portal：`24 JSX tools` → `26`，image tag `v2.0.0` → `v2.1.0`
- backstage-plugin：移除不存在的 `(§5.13)` 引用

**交叉引用修正**
- ADR-006 (zh/en)：`§2.6` → `§2.3`（Tenant-Namespace 映射模式）
- ADR README (zh/en)：ADR-006/007 badge 更新為 ✅ Accepted

### 🐛 Bug Fixes

- 修復 `entrypoint.py` help text 遺漏 `validate-config` 命令
- 4 處 Python error output 修正為 stderr
- `da-tools build.sh` TOOL_FILES 補齊遺漏工具

---

## [v2.0.0] — Alert Intelligence + Full-Stack DX Overhaul (2026-03-15)

v2.0.0 正式版。自 v1.11.0 起的全量升級：76 個 commits、346 個檔案變更（+73,057 / -12,023）。涵蓋 Go Exporter 增強、Rule Pack 擴展、告警智能化、互動工具生態、文件全面重構、測試工程化、專案結構正規化。

> **版號說明**：v1.12.0 / v1.13.0 是開發期間的內部版號，那段期間的變更都收在本版。

### 🔧 Go Exporter 增強

**Tenant Profiles（四層繼承）**
- Go schema 新增 `Profiles map[string]map[string]ScheduledValue` 欄位
- `applyProfiles()` fill-in pattern：Load 階段展開 profile 至 tenant overrides（僅填入未設定的 key）
- `_profiles.yaml` boundary enforcement：LoadDir 限制 profiles 只能從該檔載入
- `ValidateTenantKeys()` 擴展：`_profile` 引用不存在的 profile → WARN
- 繼承順序：Global Defaults → Profile → Tenant Override（tenant 永遠勝出）
- 13 個新 Go 測試案例

**Dual-Perspective Annotation**
- `platform_summary` annotation：Alert 同時攜帶 Platform 視角（NOC）和 Tenant 視角 summary
- 與 `_routing_enforced` 整合：NOC 收到 `platform_summary`，tenant 收到原始 `summary`

### 📦 Rule Pack 擴展（13 → 15）

- **JVM Rule Pack** (`rule-pack-jvm.yaml`)：GC pause rate、heap memory usage、thread pool — 7 alert rules（含 composite `JVMPerformanceDegraded`）
- **Nginx Rule Pack** (`rule-pack-nginx.yaml`)：active connections、request rate、connection backlog — 6 alert rules
- Projected Volume 13 → 15 ConfigMap sources，scaffold_tenant / metric-dictionary 同步更新

### 🚀 告警智能化（3 個新工具 + 1 個 Self-Service Portal）

**Alert Quality Scoring (`da-tools alert-quality`)**
- 4 項品質指標：Noise（震盪偵測）、Stale（閒置 14 天）、Resolution Latency（flapping 警告）、Suppression Ratio
- 三級評分（GOOD/WARN/BAD）+ per-tenant 加權分數（0–100）
- 輸出：text / `--json` / `--markdown`，CI gate：`--ci --min-score 60`
- 57 個測試，89.8% 覆蓋率

**Policy-as-Code (`da-tools evaluate-policy`)**
- 宣告式 DSL：10 種運算子（required / forbidden / gte / lte / matches / one_of ...）
- `when` 條件式、萬用字元目標（`*_cpu`）、dot-path 嵌套（`_routing.receiver.type`）
- Duration 比較、tenant 排除、error/warning 雙嚴重度
- CI gate：`--ci` 有 error 違規 exit 1
- 106 個測試，94.0% 覆蓋率

**Cardinality Forecasting (`da-tools cardinality-forecast`)**
- 純 Python 線性回歸（無 numpy）：趨勢分類（growing/stable/declining）+ 風險等級（critical/warning/safe）
- 觸頂天數預測 + 預計日期，可設基數上限（`--limit`）和預警天數（`--warn-days`）
- CI gate：`--ci` 有 critical 風險 exit 1
- 61 個測試，93.5% 覆蓋率

**Tenant Self-Service Portal (`self-service-portal.jsx`)**
- 三分頁 SPA：YAML 驗證（schema + routing guardrails）、告警預覽（滑桿模擬）、路由視覺化（樹狀圖）
- 瀏覽器端執行，零後端依賴，雙語支援（zh/en）

**Self-Hosted Portal (`da-portal` Docker image)**
- `ghcr.io/vencil/da-portal` — nginx:alpine 靜態 image，打包 24 JSX tools + Hub + Guided Flows + vendor JS
- 企業內網 / air-gapped 部署：`docker run -p 8080:80`，免 build step
- Volume mount 客製化：`platform-data.json`、`flows.json`、`nginx.conf`（含 Prometheus reverse proxy placeholder 解決 CORS）
- CI/CD：`portal/v*` tag 觸發 `release.yaml` 自動 build + push GHCR

### 🛠️ DX 自動化工具（+8 個新工具）

**Operations**
- **`shadow_verify.py`**：Shadow Monitoring 三階段驗證（preflight / runtime / convergence）
- **`byo_check.py`**：BYO Prometheus & Alertmanager 整合驗證（取代手動 curl + jq）
- **`grafana_import.py`**：Grafana Dashboard ConfigMap 匯入（sidecar 掛載 + verify + dry-run）
- **`federation_check.py`**：多叢集 Federation 整合驗證（edge / central / e2e 三模式）

**Scalable Configuration Governance**
- **`assemble_config_dir.py`**：Sharded GitOps 組裝工具 — 多來源 conf.d/ 合併、SHA-256 衝突偵測、assembly manifest
- **`da_assembler.py`**：ThresholdConfig CRD → YAML 輕量 controller（Watch / One-shot / 離線渲染 / Dry-run）
- **ThresholdConfig CRD**（`dynamicalerting.io/v1alpha1`）：namespace-scoped + RBAC + printer columns

**DX 工具迭代**
- `validate_all.py`：`--profile` + `--watch`（CSV timing trend）、`--smart`（git diff → affected-check 自動跳過）
- `bump_docs.py`：`--what-if`（全 238 rules 審計）
- `generate_cheat_sheet.py` / `generate_rule_pack_stats.py`：`--lang zh/en/all` 雙語
- `check_doc_freshness.py`：false-positive 修正 + `--fix`
- `check_translation.py`：cross-dir + lang fix
- `check_includes_sync.py`：`--fix`（自動建立缺失 .en.md stub）

### 🎯 互動工具生態（0 → 24 JSX tools）

**工具矩陣**：23 個位於 `docs/interactive/tools/` + 1 個 `docs/getting-started/wizard.jsx`
- Config：Playground、Lint、Diff、Schema Explorer、Template Gallery
- Rule Pack：Selector、Matrix、Detail、PromQL Tester
- 運維：Alert Simulator/Timeline、Health Dashboard、Capacity Planner、Threshold Calculator
- 學習：Architecture Quiz、Glossary、Dependency Graph、Runbook Viewer、Onboarding Checklist
- 展示：Platform Demo、Migration Simulator、CLI Playground、Self-Service Portal

**基礎設施**
- **tool-registry.yaml**（單一真相源）→ `sync_tool_registry.py`（`make sync-tools`）自動同步 Hub 卡片 + TOOL_META + JSX frontmatter
- **platform-data.json**（共用資料源）：從 Rule Pack YAML 萃取（15 packs, 139R + 99A），JSX 工具 fetch 共用
- **jsx-loader.html**：瀏覽器端 JSX transpiler + `TOOL_META`（related footer）+ `__PLATFORM_DATA` 預載 + Guided Flow 模式
- **tool-consistency-check**（pre-commit）：Registry ↔ Hub ↔ TOOL_META ↔ JSX ↔ MD 一致性驗證

**Guided Flows**
- `flows.json` 多步引導流程（onboarding / tenant-setup / alert-deep-dive），`?flow=onboarding` 啟動
- Cross-step data（`__FLOW_STATE` + sessionStorage）、progress persistence、completion tracking
- Conditional steps + checkpoint validation（`__checkFlowGate()` Next 按鈕閘門）
- Custom flow builder：`?flow=custom&tools=...` Hub 互動式 builder，24 工具全覆蓋
- Flow analytics：進度條、完成率、drop-off 步驟偵測

### 🌐 Bilingual Annotations (i18n)

- **Rule Pack 雙語 annotation**：`summary_zh` / `description_zh` / `platform_summary_zh` — 三個 Pilot Pack（MariaDB, PostgreSQL, Kubernetes）
- **Alertmanager template fallback**：Go `or` function 優先中文、自動 fallback 英文（所有 receiver 類型）
- **CLI i18n**：`detect_cli_lang()` 偵測 `DA_LANG`/`LANG` → argparse help 雙語切換（23 個 CLI 命令）
- **check_bilingual_annotations.py**：Rule Pack 雙語覆蓋率驗證（pre-commit manual stage）

### 📄 文件全面重構

**結構重組**
- architecture-and-design.md 拆分為 6 個專題文件（benchmarks / governance-security / troubleshooting / migration-engine / federation-integration / byo-prometheus-integration）
- 3 個角色入門指南（for-platform-engineers / for-domain-experts / for-tenants）zh/en
- 全面雙語化：33 → 46 對 `.en.md` 文件
- MkDocs Material 站點：CJK 搜尋、tags、i18n 切換、abbreviation tooltips
- Glossary（30+ 術語）+ 5 ADRs + JSON Schema（VS Code 自動補全）

**內容修訂**
- 根 README (zh/en) 重寫：角色導向痛點敘事（Platform / Tenant / Domain / Enterprise）
- architecture-and-design.en.md：補 §2.3 Tenant-Namespace Mapping、修 §3.1（15 packs + `prometheus-rules-*` 命名）、補 Bilingual Annotations
- Benchmarks 重寫：5 輪實測數據統一採集（idle + under-load + routing + alertmanager + reload）
- 6 份文件精簡（avg -23%）：移除過時內容、手動 curl 改為 da-tools CLI 引用
- Scenario CLI 修正：`tenant-lifecycle.md` (zh/en) 修正 4 個不存在的 CLI flags
- Tool-map 重生成：62 個工具完整覆蓋（之前僅 18 個）

**文件 CI 工具鏈（13 tools）**
- `validate_mermaid.py` / `check_doc_links.py` / `check_doc_freshness.py` / `doc_coverage.py`
- `add_frontmatter.py` / `doc_impact.py` / `check_translation.py` / `check_includes_sync.py`
- `sync_glossary_abbr.py` / `sync_schema.py` / `generate_cheat_sheet.py` / `inject_related_docs.py`
- `validate_all.py`：統一驗證入口

### 🔒 Security Audit & Hardening

- **程式碼安全**：ReDoS 防護（regex 長度限制）、URL 注入白名單、SSRF scheme 白名單（http/https only）、Prototype pollution 過濾（`__proto__`/`constructor`）、YAML 100KB 上限、`os.chmod` 補齊
- **文件安全加固**：HTTP→HTTPS 範例、webhook 驗證升為 error、`--web.enable-lifecycle` 安全註解、Grafana 密碼警告、新增「生產環境安全加固」章節

### 🏗️ 專案結構正規化

- **scripts/tools/ 三層子目錄化**：62 個工具分入 `ops/`（30）、`dx/`（18）、`lint/`（13）+ root（1 + 1 lib）
  * Docker flat layout 相容（dual sys.path + build.sh 自動 strip）
- **JSX 工具搬遷**：22 個工具 `docs/` → `docs/interactive/tools/`，registry/flows/loader/hub 路徑同步
- **測試歸位**：`test_assemble_config_dir.py`、`test_da_assembler.py`、`test_flows_e2e.py` 統一搬入 `tests/`
- **generate_tool_map.py 重寫**：自動掃描 ops/dx/lint/root 子目錄

### 🧪 測試工程化（14 輪系統化重構）

| 項目 | v1.11.0 | v2.0.0 | 變化 |
|------|---------|--------|------|
| 測試檔案 | 5 | 40 | +35 |
| 測試數量 | ~790 | 1,759 | +969 |
| Go 測試 | 97 | 110 | +13 |
| Coverage gate | 無 | 64%（`setup.cfg`） | NEW |
| Test markers | 無 | 5（slow/integration/benchmark/regression/snapshot） | NEW |
| Factories | 無 | 12（`factories.py` + `PipelineBuilder`） | NEW |

**關鍵里程碑**：
- Wave 5-6：pytest 遷移、SAST 掃描器（189 rules）、整合測試
- Wave 7-8：property-based tests（Hypothesis）、snapshot tests（18 JSON）、coverage gate
- Wave 9-10：factories 拆分、domain policy、deepdiff structured diff
- Wave 11-12：unittest→pytest batch migration、metric_dictionary fixture
- Wave 13：conftest re-export cleanup、duplicate removal、factory docstrings
- Wave 14-16：parametrize、scaffold snapshots、benchmark baseline、validate_all coverage
- Wave 17：coverage attack — baseline_discovery（31→55%）、backtest_threshold（32→70%）、batch_diagnose（49→71%）
- Wave 18：parametrize sweep — 合併重複測試方法

### 🛡️ 品質閘門

- **Pre-commit hooks**：0 → 12 個 auto-run + 5 個 manual-stage（schema / translation / flow E2E / jsx-babel / i18n coverage）
- **新增 hooks**：`tool-map-check`、`doc-map-check`、`rule-pack-stats-check`、`glossary-check`、`changelog-lint`、`version-consistency`、`includes-sync`、`platform-data-check`、`repo-name-check`、`tool-consistency-check`、`structure-check`、`doc-links-check`
- **Docker CI 修正**：build.sh 自動 strip sys.path hack + 觸發路徑 `**/*.py` + 3 個遺漏工具打包修正
- **Conventional Commits** + `generate_changelog.py` 自動化

### 📦 Dependency Upgrades

- **Prometheus**: v2.53.0 → v3.10.0（PromQL 相容性已驗證，15 個 Rule Pack 無影響）
- **Alertmanager**: v0.27.0 → v0.31.1
- **configmap-reload**: v0.14.0 → v0.15.0
- **Grafana**: 11.1.0 → 12.4.1
- **kube-state-metrics**: v2.10.0 → v2.18.0
- **Go**: 1.22 → 1.26.1（go.mod + Dockerfile + CI）
- **Frontend CDN**: React 18.2.0 → 18.3.1、Babel 7.23.9 → 7.26.4、Lucide 0.383.0 → 0.436.0

### 📊 Numbers

| 項目 | v1.11.0 | v2.0.0 | 變化 |
|------|---------|--------|------|
| Rule Packs | 13 | 15 | +2 |
| Python 工具 | ~20 | 62 | +42 |
| da-tools CLI 命令 | 20 | 23 | +3 |
| JSX 互動工具 | 0 | 24 | +24 |
| 文件（docs/ .md） | ~20 | 68 | +48 |
| 雙語文件對 | 0 | 46 | +46 |
| Python 測試 | ~790 | 1,759 | +969 |
| 測試檔案 | 5 | 40 | +35 |
| Pre-commit hooks | 0 | 12 + 5 manual | +17 |
| Docker images | 2 | 3 | +1 (da-portal) |

### 📈 Benchmark（v2.0.0，15 Rule Packs，Kind 叢集）

**Idle-State（2 tenant，237 rules，43 rule groups）：**

| 指標 | v1.11.0 (13 packs) | v2.0.0 (15 packs) | 變化 |
|------|-------|-------|------|
| Total Rules | 141 | 237 | +96 |
| Rule Groups | 27 | 43 | +16 |
| Eval Time / Cycle | 20.3ms | 23.2ms | +2.9ms |
| p50 per-group | 1.23ms | 0.39ms | 改善 |
| p99 per-group | 6.89ms | 4.89ms | 改善 |
| Prometheus CPU | 0.014 cores | 0.004 cores | — |
| Prometheus Memory | 142.7MB | 112.6MB | — |
| Exporter Heap (×2 HA) | 2.4MB | 2.2MB | — |
| Active Series | ~6,037 | 6,239 | +202 |

**Go Micro-Benchmark（Intel Core 7 240H，`-count=5` median）：**

| Benchmark | ns/op (median) | B/op | allocs/op |
|-----------|------:|-----:|----------:|
| Resolve_10Tenants_Scalar | 12,209 | 26,488 | 61 |
| Resolve_100Tenants_Scalar | 100,400 | 202,777 | 520 |
| Resolve_1000Tenants_Scalar | 1,951,206 | 3,848,574 | 5,039 |
| ResolveAt_10Tenants_Mixed | 34,048 | 40,052 | 271 |
| ResolveAt_100Tenants_Mixed | 405,797 | 462,636 | 2,622 |
| ResolveAt_1000Tenants_Mixed | 5,337,575 | 5,258,548 | 26,056 |
| ResolveAt_NightWindow_1000 | 5,404,213 | 5,223,925 | 25,056 |
| ResolveSilentModes_1000 | 86,700 | 186,086 | 10 |

**Route Generation Scaling（Python `generate_alertmanager_routes.py`）：**

| Tenants | Wall Time | Routes | Inhibit Rules |
|---------|-----------|--------|---------------|
| 2 | 181ms | 3 | 2 |
| 10 | 196ms | 8 | 10 |
| 50 | 248ms | 41 | 50 |
| 100 | 327ms | 80 | 100 |

---

> **歷史版本 (v0.1.0–v1.11.0)：** 詳見 [`CHANGELOG-archive.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG-archive.md)
