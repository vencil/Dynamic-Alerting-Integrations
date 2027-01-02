---
section: Added
topic: rule-packs
issues: [5440]
created: 2027-01-02T09:00:00+00:00
---
- **叢集有節點沒接 exporter 時會告警：RabbitMQ、MongoDB、Galera、Redis Cluster（rule-packs；[#5440](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5440)）**：這些叢集每個節點都要接（或抓）一份，少接的那台沒有資料，原本也沒有任何提醒。新增 `RabbitMQNodesNotMonitored`、`MongoDBNodesNotMonitored`、`MariaDBGaleraNodesNotMonitored`、`RedisClusterNodesNotMonitored`（warning，持續 15 分鐘，維護期間靜音），應有的節點數取自叢集自己回報的數字。升級後，少接節點的叢集會開始收到告警，補上 exporter 就會停。Galera 少 2 台以上才響，因為 garbd 仲裁節點也算在叢集大小裡。Redis Cluster 換掉節點後要執行 `CLUSTER FORGET`，否則會一直響；跨多個 K8s 叢集的 Redis Cluster 也會一直響。各 pack 要接幾個見 `rule-packs/README.md`。
