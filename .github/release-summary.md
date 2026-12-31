這是改用日期版號後的第一版，累積了 v2.9.0 之後的全部變更。從 v2.9.x 升級一定要改設定，請先看〈升級前要做的事〉，在測試環境走過一次再上正式環境。

## 這一版的重點

- **平台自帶預設閾值。** 新租戶不必先抄一份預設值，沒寫的鍵就用平台值，不要的再關掉；需要你自己決定數字的鍵，預設是關的。
- **涵蓋更多故障。** 資料庫、訊息佇列、JVM 與 Kubernetes 工作負載新增超過 100 條告警，另有新的規則包檢查端點從外面連不連得到。規則包也有自己的 chart，一次裝好。全部告警見[告警參考](rule-packs/ALERT-REFERENCE.md)。
- **管理介面的變更可以走 PR。** 閾值、自訂告警、維護與靜默都能在頁面上改，由 GitHub 或 GitLab 的 PR／MR 審核後生效。
- **維護期間該響的照樣響。** 每條租戶告警都標明維護時要不要擋，固定的每週維護窗由平台自己判斷。
- **登入身分只在 tenant-api 的 pod 裡建立。** 叢集裡其他程式不能再自稱是某個群組。
- **既有規則可以原樣搬進來。** `da-tools migrate` 保留原本的運算式並加上租戶隔離，`da-tools validate` 比對新舊兩邊的告警；分不出租戶的規則（例如節點）留在原處。見[遷移指南](docs/migration-guide.md)。
- **設定量變大也放得下。** `conf.d/` 可以分目錄，並切成多個 ConfigMap 部署。規模與資源的實測見[性能基準](docs/benchmarks.md)。
- **安裝到的就是掃描過的。** 5 個映像與 4 個 chart 用同一個版號一起發布、全部簽章，chart 預設以 digest 拉映像。

## 升級前要做的事

先照[升級平台版本前的檢查](docs/integration/upgrade-and-rollback.md#升級平台版本前的檢查)，用新版 da-tools 檢查自己的 `conf.d/`。再跑一次 `da-tools validate-config --config-dir conf.d/`，修好每一個 FAIL。這些檢查只看 `conf.d/`，其他地方依你用到的部分處理：

| 你用到 | 要做的事 |
|---|---|
| **threshold-exporter** | 平台預設閾值會開始生效，映像、規則包與設定要一起換，照[升級順序](docs/integration/upgrade-and-rollback.md#內建閾值的升級順序)做；拆開做的話，不要的告警會先響，或所有預設閾值一起消失。chart 不再從 values 產生設定，照[從舊版 chart 搬到切片](docs/integration/gitops-deployment.md#從舊版-chart-搬到切片)搬 |
| **`conf.d/` 的租戶檔** | 租戶 id 只能用小寫英數與 `-`，檔名要等於 id。`_metadata.db_type` 改成頂層的 `_expected_exporters`。每週維護窗的 `cron` 與 `duration` 改成 `weekdays` 加 `window`（UTC），沒改的話維護不會開啟 |
| **閾值鍵** | MariaDB 連線數、Oracle process 與 PGA、DB2 deadlock、JVM GC 換了名稱和單位，舊值不能照抄：前三個換算成佔上限的百分比，DB2 deadlock 與 JVM GC 依平時的數值重訂。沒改的話告警不會響 |
| **原本寫死門檻的 7 條告警** | 慢查詢、連線中斷、PostgreSQL deadlock 與 rollback、Redis 命中率、DB2 排序溢位、ClickHouse 查詢失敗，要自己寫閾值才會響。原本的數字見附檔 `CHANGES.md` |
| **Kubernetes 規則包** | 只看 `conf.d/` 宣告過的租戶；沒宣告的 namespace 不再有告警。有多個叢集、在邊緣算規則的話，每個邊緣要從中央拉租戶清單，照[把 Kubernetes 規則包拆到邊緣](docs/integration/federation-integration.md#步驟-4把-kubernetes-規則包拆到邊緣)的第 3 步做，否則那個叢集的 Kubernetes 告警都不會響 |
| **通知的憑證** | 密碼、token 與 Slack、Teams、Rocket.Chat 的 webhook 網址不能再直接寫在 `conf.d/`，改成[引用 Secret](docs/integration/notification-routing.md#憑證放在-secret)並掛進 Alertmanager，漏掛通常要到送通知時才會失敗；曾經寫進 Git 的要換新 |
| **Prometheus 設定** | 每台都要設 `external_labels.da_cluster`，只有一個叢集也要。抓租戶 exporter 的 job 名稱改成 `tenant-exporters`，照[抓租戶的 exporter](docs/integration/byo-prometheus-integration.md#步驟-1抓租戶的-exporter)設定 |
| **Oracle、DB2、RabbitMQ、MongoDB、JVM 規則包** | Oracle 與 DB2 改用 query-exporter 加規則包附的查詢設定；RabbitMQ 改用內建的 `rabbitmq_prometheus` plugin，並開啟 `prometheus.return_per_object_metrics = true`。MongoDB exporter 要加三個啟動參數（見[告警參考](rule-packs/ALERT-REFERENCE.md)），jmx_exporter 要 1.0 以上。沒改的話告警會讀不到資料 |
| **Alertmanager 的路由與靜音** | MariaDB、PostgreSQL、Kafka、RabbitMQ 的 `*ExporterAbsent` 與 `ClickHouseDown` 由 `TenantExporterAbsent` 取代：租戶宣告了 `_expected_exporters` 才會響，路由用 `pack` 分辨種類。MariaDB、PostgreSQL、Redis、MongoDB 單台停機降為 warning，整套停機（`*ClusterDown`）才是 critical；Oracle 與 DB2 不變。告警的 label 也變了：升級當下正在響的告警會重新通知一次，既有靜音要重新核對 |
| **Prometheus Operator** | 路由不再產生 AlertmanagerConfig，改由 Alertmanager 的 `configSecret` 載入，照[設定告警路由](docs/integration/prometheus-operator-integration.md#4-設定告警路由)做，換好後再[刪掉舊的 AlertmanagerConfig](docs/integration/prometheus-operator-integration.md#清掉舊版留下的-alertmanagerconfig) |
| **tenant-api 與管理介面** | 先備份 tenant-api pod 裡的 `/conf.d`，舊版的修改可能只存在那裡。`writeBack.mode`、`oauth2Proxy.clientID` 與 Git repo 必填，刪掉 `oauth2Proxy.enabled`，`cookieSameSite` 改小寫；不要用 `--reuse-values` 升級。所有呼叫都要經過登入，覆蓋既有租戶檔要帶 `X-DA-Base-Hash`。da-portal chart 只剩靜態頁面，登入與 Ingress 的設定要刪掉，要登入的介面改由 tenant-api chart 提供。見[接上 Git 平台](docs/integration/tenant-api-git-platform.md) |
| **VictoriaLogs 與租戶日誌查詢** | 每個使用端都要帶帳密，Vector 沒帶會丟掉日誌。升級時先設 `auth.mode: observe`，確認每個使用端都接上了，再拿掉這個設定，步驟見[日誌管線手冊](docs/internal/platform-log-aggregation-runbook.md#12-消費端認證vmauth)；租戶查詢要帶 `limit` |
| **呼叫 da-tools 的腳本與 CI** | 旗標要寫全名。結束碼多半是 `1` 檢查出問題、`2` 沒能完成檢查，`guard` 另有 `3`、`4`。`batch-pr` 已移除。驗證下載檔要用新的[簽章指令](docs/migration-toolkit-installation.md#signature-verification) |

`threshold-exporter`、`tenant-api`、`da-portal`、`rule-packs` 四個 chart 只支援從 `oci://ghcr.io/vencil/charts/` 安裝，不再支援從 git checkout 安裝。
