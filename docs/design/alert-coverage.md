---
title: "告警涵蓋範圍與覆蓋率基準"
tags: [design, rule-packs, coverage]
audience: [platform-engineer, sre, devops]
lang: zh
parent: architecture-and-design.md
---
# 告警涵蓋範圍與覆蓋率基準

> **Language / 語言：** **中文 (Current)** | [English](./alert-coverage.en.md)

> ← [返回主文件](../architecture-and-design.md)

這一頁回答兩個問題：出貨的 Rule Pack **管什麼、不管什麼**，以及在管的範圍裡**還缺哪些告警**。各 pack 的規則數與部署方式見 [Rule Packs 架構](rule-packs.md)，逐條告警的說明見 [告警參考](../rule-packs/ALERT-REFERENCE.md)。

## 1. 涵蓋範圍

Rule Pack 監控**租戶自己跑的東西**：資料庫、訊息佇列、應用執行環境，以及租戶 namespace 裡的 Kubernetes 工作負載。這些告警帶 `tenant`，依租戶的設定路由。平台自己（exporter、Prometheus、設定管線）的監控另有 platform 與 operational 兩個 pack，不在本頁的覆蓋率裡。

主機與叢集元件的健康**不在範圍內**，委派給 [kube-prometheus](https://github.com/prometheus-operator/kube-prometheus)（或它的 Helm chart kube-prometheus-stack）。這些告警的對象是平台團隊，一個節點或一個元件響一次就夠；上游已經有維護良好的規則，這裡再寫一份只會重複通知。沒有安裝 kube-prometheus 的叢集，要自己補上這一塊。

出貨的規則不讀下列前綴的指標，由 `scrape-reachability-check` 在 commit 與 CI 擋下：

<!-- ALERT_COVERAGE_SCOPE_START -->
| 範圍 | 指標前綴 |
|---|---|
| 主機：CPU、記憶體、磁碟、網路（node-exporter 的告警） | `node_*` |
| 叢集元件：API server、etcd、scheduler、controller-manager、kubelet、CoreDNS、kube-proxy（kubernetes-mixin 的告警） | `apiserver_*`, `etcd_*`, `scheduler_*`, `workqueue_*`, `rest_client_*`, `coredns_*`, `kubeproxy_*`, `kubelet_*`（`kubelet_volume_stats_*` 除外） |
| 不屬於任何 namespace 的物件：Node、PersistentVolume、StorageClass 等（kubernetes-mixin 的告警） | `kube_node_*`, `kube_persistentvolume_*`, `kube_storageclass_*`, `kube_clusterrole_*`, `kube_clusterrolebinding_*`, `kube_certificatesigningrequest_*`, `kube_mutatingwebhookconfiguration_*`, `kube_validatingwebhookconfiguration_*`, `kube_ingressclass_*`, `kube_volumeattachment_*` |

| 仍會讀的指標 | 用途 |
|---|---|
| `kube_node_status_condition` | 節點失聯或反覆進出時，通知在該節點上有執行中 Pod 的租戶 |
| `kube_node_status_allocatable` | 容器沒設 CPU limit 時，以節點可分配量當 CPU 使用率的分母 |
<!-- ALERT_COVERAGE_SCOPE_END -->

檢查比對的是指標名，不看標籤。租戶用 `_custom_alerts` 寫的告警不受這條限制，但它讀的指標要帶 `tenant` 標籤，`node_*` 這類通常沒有。

## 2. 覆蓋率怎麼算

1. 從下列社群規則集整理出每種技術常見的**失效模式**。
2. 每個失效模式歸進一個失效類型。可用性、容量耗盡、資料安全的權重是 3，其餘是 1。
3. 有告警會響的失效模式算已涵蓋。缺的不論是準備補還是暫不補，都留在分母裡。

<!-- ALERT_COVERAGE_SOURCES_START -->
- [awesome-prometheus-alerts](https://samber.github.io/awesome-prometheus-alerts/rules)
- [kubernetes-mixin](https://github.com/kubernetes-monitoring/kubernetes-mixin)
- [postgres_exporter mixin](https://github.com/prometheus-community/postgres_exporter/tree/master/postgres_mixin)
- [mysqld_exporter mixin](https://github.com/prometheus/mysqld_exporter/tree/main/mysqld-mixin)
<!-- ALERT_COVERAGE_SOURCES_END -->

只看流量大小的規則、同一件事的變體（例如「反覆上下線」）不收進分母。DB2 沒有常見的社群規則集，失效模式比照其他資料庫列出。

目標是加權總計 80%，前三類各 95%：

<!-- ALERT_COVERAGE_SCORE_START -->
| 失效類型 | 涵義 | 權重 | 已涵蓋 | 覆蓋率 | 目標 |
|---|---|---|---|---|---|
| 可用性 | 服務連不上、沒有主節點、工作負載起不來 | 3 | 46 / 49 | 93% | 95% |
| 容量耗盡 | 磁碟、記憶體、連線數、檔案描述元等上限用完 | 3 | 35 / 35 | 100% | 95% |
| 資料安全 | 複本停止或落後、備份失敗、資料遺失 | 3 | 13 / 17 | 76% | 95% |
| 效能 | 還能服務但變慢 | 1 | 17 / 28 | 60% | — |
| 錯誤與異常 | 請求失敗、異常重啟、設定不當 | 1 | 10 / 15 | 66% | — |
| **加權總計** | | | | **89%** | **80%** |
<!-- ALERT_COVERAGE_SCORE_END -->

這個分數用來排優先序，不是 CI 的門檻。它只說「這種失效有沒有告警」，不說門檻設得準不準：需要租戶自己給門檻的告警，在門檻設定之前不會響；ClickHouse、RabbitMQ 與 JVM 的「連不上」要租戶宣告 `_expected_exporters` 才會響。

## 3. 各技術的失效模式

「待補」是準備加的告警，後面是會用到的指標；「暫不補」後面是理由。`XCritical` 是 `X` 的較高級別，不另外列出。

<!-- ALERT_COVERAGE_MODES_START -->
### MariaDB / MySQL

已涵蓋 14 / 15。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `MariaDBDown`, `MariaDBClusterDown` |
| 可用性 | 沒有可寫入的主節點 | `MariaDBNoPrimary` |
| 可用性 | Galera 節點未就緒 | `MariaDBGaleraNodeNotReady`, `MariaDBGaleraClusterNotReady` |
| 容量耗盡 | 連線數接近上限 | `MariaDBHighConnections` |
| 容量耗盡 | 開啟檔案數接近上限 | `MariaDBOpenFilesNearLimit` |
| 容量耗盡 | prepared statement 數接近上限 | `MariaDBPreparedStatementsNearLimit` |
| 資料安全 | 複本的 IO／SQL 執行緒停止 | `MariaDBReplicaIOThreadDown`, `MariaDBReplicaSQLThreadDown` |
| 資料安全 | 複寫落後 | `MariaDBReplicationLag` |
| 效能 | 同時執行的查詢過多 | `MariaDBHighThreadsRunning`, `MariaDBSystemBottleneck` |
| 效能 | 慢查詢 | `MariaDBHighSlowQueries` |
| 效能 | InnoDB 等待 log buffer | `MariaDBHighInnoDBLogWaits` |
| 效能 | InnoDB history list 過長 | `MariaDBHighHistoryListLength` |
| 錯誤與異常 | 剛重啟過 | `MariaDBRecentRestart` |
| 錯誤與異常 | 開著 innodb_force_recovery | **暫不補**：只在人工救援時才會設，救援的人已經知道 |
| 可用性 | Galera 叢集裡有節點沒有監控資料 | `MariaDBGaleraNodesNotMonitored` |

另外出貨、不計入覆蓋率：`MariaDBSemiSyncDegraded`, `MariaDBSemiSyncReplicasGone`, `MariaDBHighAbortedConnections`

### PostgreSQL

已涵蓋 13 / 18。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `PostgreSQLDown`, `PostgreSQLClusterDown` |
| 可用性 | 沒有主節點 | `PostgreSQLNoPrimary` |
| 可用性 | 主從角色改變 | `PostgreSQLRoleChanged` |
| 可用性 | 交易 ID 即將用完（用完後拒絕寫入） | `PostgreSQLXIDWraparound`, `PostgreSQLXIDWraparoundCritical` |
| 容量耗盡 | 連線數接近上限 | `PostgreSQLHighConnections` |
| 容量耗盡 | 沒人用的 replication slot 讓 WAL 一直堆積 | `PostgreSQLUnusedReplicationSlot` |
| 容量耗盡 | 鎖的數量接近上限 | `PostgreSQLHighLockUsage` |
| 資料安全 | 複寫落後 | `PostgreSQLHighReplicationLag` |
| 資料安全 | 連線中的複本少於宣告的數量（要設定 `pg_connected_standbys`；斷線的複本落後量會讀成 0） | `PostgreSQLStandbyDisconnected` |
| 效能 | 交易開著太久 | `PostgreSQLLongRunningTransaction` |
| 效能 | 慢查詢 | **暫不補**：要裝 pg_stat_statements 並自訂查詢 |
| 效能 | 快取命中率低 | **暫不補**：正常值隨工作負載差很多，沒有可攜的門檻 |
| 效能 | 死亡資料列過多、autovacuum 跟不上 | **暫不補**：指標逐表一條，資料表多的租戶序列數過高 |
| 效能 | 資料表或索引膨脹、索引失效 | **暫不補**：要自訂查詢，而且查詢本身很重 |
| 效能 | 要求式 checkpoint 過多 | **暫不補**：PostgreSQL 17 把計數移到另一個 view，兩代指標名不同 |
| 錯誤與異常 | 死結 | `PostgreSQLHighDeadlocks` |
| 錯誤與異常 | 交易回滾比例高 | `PostgreSQLHighRollbackRatio` |
| 錯誤與異常 | 剛重啟過 | `PostgreSQLRecentRestart` |

### Redis

已涵蓋 9 / 10。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `RedisDown`, `RedisClusterDown` |
| 可用性 | 同時有多個主節點 | **暫不補**：一個租戶可以有好幾套獨立的 Redis，指標分不出這和腦裂的差別 |
| 可用性 | Redis Cluster 狀態不正常 | `RedisClusterNotOk`, `RedisClusterNodeNotOk` |
| 容量耗盡 | 記憶體接近或到達 maxmemory | `RedisMemoryNearMaxmemory`, `RedisHighMemory`, `RedisOOMRejectingWrites` |
| 容量耗盡 | 連線數接近上限 | `RedisConnectionSaturation`, `RedisHighConnections` |
| 資料安全 | 複本與主節點斷線（包括主節點消失、沒有人接手） | `RedisMasterLinkDown` |
| 資料安全 | 複寫落後 | `RedisReplicationLag` |
| 資料安全 | RDB／AOF 寫入失敗 | `RedisPersistenceFailing`, `RedisAOFRewriteFailing` |
| 錯誤與異常 | 連線被拒 | `RedisRejectedConnections` |
| 可用性 | Redis Cluster 裡有節點沒有監控資料 | `RedisClusterNodesNotMonitored` |

另外出貨、不計入覆蓋率：`RedisHighKeyEvictions`, `RedisLowHitRatio`

### MongoDB

已涵蓋 9 / 11。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `MongoDBDown`, `MongoDBClusterDown` |
| 可用性 | replica set 沒有 primary | `MongoDBNoPrimary` |
| 可用性 | 整個 shard 或 config server 停機 | `MongoDBReplicaSetDown` |
| 可用性 | replica set 成員不健康 | `MongoDBMemberUnhealthy` |
| 可用性 | primary 換人 | `MongoDBElection` |
| 容量耗盡 | 連線數接近上限 | `MongoDBConnectionSaturation`, `MongoDBHighConnections` |
| 資料安全 | 複寫落後 | `MongoDBReplicationLag` |
| 資料安全 | oplog 保留時間不足以讓落後的成員追上 | `MongoDBOplogWindowShort` |
| 效能 | 開著的 cursor 或逾時的 cursor 過多 | **暫不補**：正常值隨應用寫法差很多，沒有可攜的門檻 |
| 效能 | WiredTiger 讀寫 ticket 用完 | **暫不補**：MongoDB 7.0 起 ticket 數會自動調整，固定門檻會誤報 |
| 可用性 | replica set 裡有成員沒有監控資料 | `MongoDBNodesNotMonitored` |

另外出貨、不計入覆蓋率：`MongoDBHighOperations`

### Elasticsearch

已涵蓋 11 / 12。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `ElasticsearchDown`, `ElasticsearchAllDown` |
| 可用性 | 叢集狀態 red | `ElasticsearchClusterRed` |
| 可用性 | data node 少於宣告的數量（要設定 `es_data_nodes`） | `ElasticsearchDataNodeLost` |
| 容量耗盡 | heap 使用率高 | `ElasticsearchHighHeapUsage` |
| 容量耗盡 | 磁碟空間不足 | `ElasticsearchHighDiskUsage` |
| 資料安全 | 複本分片未配置（叢集狀態 yellow） | `ElasticsearchClusterYellow`, `ElasticsearchUnassignedShards` |
| 效能 | 查詢延遲高 | `ElasticsearchHighSearchLatency` |
| 效能 | 寫入延遲高 | **暫不補**：正常值隨文件大小差很多，沒有可攜的門檻 |
| 效能 | 叢集任務堆積 | `ElasticsearchPendingTasks` |
| 錯誤與異常 | thread pool 拒絕請求 | `ElasticsearchThreadPoolRejections` |
| 錯誤與異常 | circuit breaker 跳開 | `ElasticsearchCircuitBreakerTripped` |
| 可用性 | 叢集裡有節點沒有監控資料 | `ElasticsearchNodesNotMonitored` |

### Oracle Database

已涵蓋 6 / 9。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `OracleDatabaseDown` |
| 容量耗盡 | tablespace 空間不足 | `OracleTablespaceAlmostFull` |
| 容量耗盡 | session 數接近上限 | `OracleHighSessionUtilization` |
| 容量耗盡 | process 數接近上限 | `OracleHighProcessCount` |
| 資料安全 | 備份太久沒成功 | **暫不補**：要另寫查詢，而且做法隨部署而異 |
| 資料安全 | Data Guard 落後或中斷 | **暫不補**：要另寫查詢，而且做法隨部署而異 |
| 效能 | 執行中的 session 過多 | `OracleHighActiveSessions` |
| 效能 | 等待時間長 | `OracleHighWaitTime` |
| 錯誤與異常 | 交易回滾比例高 | **暫不補**：有些應用以回滾作為正常流程，沒有可攜的門檻 |

另外出貨、不計入覆蓋率：`OracleQueryStalled`, `OracleHighPGAUsage`, `OracleHighHardParseTime`

### IBM DB2

已涵蓋 7 / 9。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `DB2DatabaseDown` |
| 容量耗盡 | 連線數過高 | `DB2HighConnections` |
| 容量耗盡 | 交易日誌空間不足 | `DB2HighLogUsage` |
| 容量耗盡 | tablespace 或儲存路徑空間不足 | `DB2TablespaceAlmostFull`, `DB2StoragePathAlmostFull` |
| 資料安全 | 備份太久沒成功 | **暫不補**：要另寫查詢，而且做法隨部署而異 |
| 資料安全 | HADR 落後或中斷 | **暫不補**：要另寫查詢，而且做法隨部署而異 |
| 效能 | bufferpool 命中率低 | `DB2LowBufferpoolHitRatio` |
| 效能 | 等鎖時間長 | `DB2HighLockWaitTime` |
| 錯誤與異常 | 死結 | `DB2HighDeadlockRate` |

另外出貨、不計入覆蓋率：`DB2QueryStalled`, `DB2HighSortOverflow`

### ClickHouse

已涵蓋 10 / 10。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| 可用性 | 複本變成唯讀 | `ClickHouseReadonlyReplica` |
| 可用性 | 與 Keeper／ZooKeeper 斷線 | `ClickHouseKeeperErrors` |
| 容量耗盡 | 磁碟空間不足（只看名為 default 的磁碟） | `ClickHouseHighDiskUsage` |
| 容量耗盡 | 連線數過高 | `ClickHouseHighConnections`, `ClickHouseRejectedConnections` |
| 容量耗盡 | 分割區的 part 過多 | `ClickHouseHighPartCount` |
| 資料安全 | 複寫佇列堆積 | `ClickHouseReplicationLag` |
| 資料安全 | 複寫資料遺失 | `ClickHouseReplicatedDataLoss` |
| 效能 | 寫入被延遲 | `ClickHouseDelayedInserts` |
| 錯誤與異常 | 寫入被拒 | `ClickHouseRejectedInserts` |

另外出貨、不計入覆蓋率：`ClickHouseHighQueryRate`, `ClickHouseHighFailedQueryRate`

### Apache Kafka

已涵蓋 5 / 6。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | broker 少於期望 | `KafkaLowBrokerCount` |
| 可用性 | partition 沒有 leader | `KafkaOfflinePartitions` |
| 可用性 | 沒有作用中的 controller | **暫不補**：指標要從 broker 的 JMX 取得，本 pack 的 exporter 沒有 |
| 資料安全 | 同步複本不足 | `KafkaUnderReplicatedPartitions` |
| 效能 | 消費落後 | `KafkaHighConsumerLag` |
| 效能 | 消費落後持續增加 | `KafkaConsumerLagGrowing` |

### RabbitMQ

已涵蓋 9 / 11。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 節點連不上 | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| 可用性 | 叢集網路分裂 | `RabbitMQPeerUnreachable` |
| 容量耗盡 | 記憶體接近上限 | `RabbitMQHighMemory`, `RabbitMQMemoryAlarm` |
| 容量耗盡 | 磁碟空間不足 | `RabbitMQDiskAlarm` |
| 容量耗盡 | 檔案描述元接近上限 | `RabbitMQFileDescriptorsNearLimit` |
| 容量耗盡 | 連線數過高 | `RabbitMQHighConnections` |
| 容量耗盡 | 佇列堆積 | `RabbitMQHighQueueDepth` |
| 效能 | 未確認訊息過多 | `RabbitMQHighUnackedMessages` |
| 錯誤與異常 | 佇列沒有消費者 | **暫不補**：有些佇列本來就沒有消費者（例如 dead-letter），要由租戶用自訂告警指名佇列 |
| 錯誤與異常 | 訊息無法路由 | **暫不補**：有些發布者刻意送出沒有佇列接收的訊息，沒有可攜的門檻 |
| 可用性 | 叢集裡有節點沒有監控資料 | `RabbitMQNodesNotMonitored` |

### JVM

已涵蓋 7 / 8。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 應用連不上 | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| 可用性 | 執行緒死結（Micrometer 要註冊 JvmThreadDeadlockMetrics） | `JVMThreadsDeadlocked` |
| 容量耗盡 | heap 使用率高 | `JVMMemoryPressure` |
| 容量耗盡 | non-heap／metaspace 使用率高 | `JVMNonHeapNearLimit` |
| 容量耗盡 | 檔案描述元接近上限（Micrometer 要註冊 FileDescriptorMetrics） | `JVMFileDescriptorsNearLimit` |
| 容量耗盡 | 執行緒數過高 | `JVMThreadPoolExhaustion` |
| 效能 | GC 佔用時間高 | `JVMHighGCPause` |
| 效能 | 執行緒大量阻塞 | **暫不補**：正常值隨應用差很多，沒有可攜的門檻 |

### Nginx

已涵蓋 2 / 4。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 服務連不上 | `NginxDown`, `NginxAllDown` |
| 容量耗盡 | 連線數過高 | `NginxHighConnections`, `NginxConnectionBacklog` |
| 錯誤與異常 | 4xx／5xx 比例高 | **暫不補**：本 pack 的 exporter 讀 stub_status，沒有狀態碼與延遲；要另裝模組 |
| 效能 | 回應延遲高 | **暫不補**：本 pack 的 exporter 讀 stub_status，沒有狀態碼與延遲；要另裝模組 |

另外出貨、不計入覆蓋率：`NginxRequestRateSpike`

### Kubernetes

已涵蓋 15 / 17。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 容器反覆重啟 | `ContainerCrashLoop` |
| 可用性 | 映像拉不下來 | `ContainerImagePullFailure` |
| 可用性 | 容器卡在等待（設定錯誤等其他原因） | `ContainerStuckWaiting` |
| 可用性 | Pod 長時間未就緒 | `PodNotReady` |
| 可用性 | 多副本工作負載的就緒副本少於期望 | `TenantHAReplicasDegraded` |
| 可用性 | 單副本工作負載沒有就緒，或 Pod 建不出來 | `PodNotReady`, `WorkloadRolloutStuck` |
| 可用性 | 更新卡住 | `WorkloadRolloutStuck` |
| 可用性 | 租戶 Pod 所在的節點失聯 | `NodeNotReady`, `NodeReadinessFlapping` |
| 可用性 | PVC 一直是 Pending | `PersistentVolumeClaimPending` |
| 容量耗盡 | CPU 接近上限或被節流 | `PodContainerHighCPU`, `PodContainerCPUThrottled` |
| 容量耗盡 | 記憶體接近上限（容器要有設）或 OOM | `PodContainerHighMemory`, `ContainerOOMKilled` |
| 容量耗盡 | 磁碟區空間或 inode 不足 | `PersistentVolumeFilling`, `PersistentVolumeFillingCritical` |
| 容量耗盡 | ResourceQuota 用完 | `ResourceQuotaNearLimit` |
| 容量耗盡 | HPA 停在副本上限 | `HorizontalAutoscalerAtMax` |
| 錯誤與異常 | Job 失敗 | `TenantJobFailed` |
| 效能 | Job 跑太久 | **暫不補**：正常時間隨工作差很多，沒有可攜的門檻 |
| 可用性 | 健康 Pod 少於 PodDisruptionBudget 的要求 | **暫不補**：與就緒副本不足同時發生，另發一條只是重複通知 |

另外出貨、不計入覆蓋率：`KubernetesTenantScopeMissing`, `KubernetesTenantScopeStale`, `NamespaceTenantConflict`, `NamespaceTenantScrapeMismatch`, `VersionAwareThresholdInert`, `ContainerMetricsMissing`, `PodStateMetricsMissing`, `CustomRecipeDiskInert`, `ContainerMemoryLimitMissing`

### Blackbox

已涵蓋 4 / 4。

| 失效類型 | 失效模式 | 告警或缺口 |
|---|---|---|
| 可用性 | 探測失敗（連不上、逾時、憑證驗不過） | `BlackboxProbeFailed` |
| 可用性 | HTTP 狀態碼不正常 | `BlackboxProbeFailed` |
| 可用性 | TLS 憑證即將到期 | `BlackboxCertExpirySoon`, `BlackboxCertExpiryCritical` |
| 效能 | 探測回應慢 | `BlackboxSlowProbe`, `BlackboxSlowProbeCritical` |
<!-- ALERT_COVERAGE_MODES_END -->

表格由 [`docs/assets/alert-coverage.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/assets/alert-coverage.yaml) 產生。新增、改名或移除告警時要一起改這個檔，再跑 `make alert-coverage`。
