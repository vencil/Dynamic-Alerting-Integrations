---
section: Changed
topic: rule-packs
issues: [5358]
breaking: true
created: 2026-12-29T22:40:00+00:00
---
- **⚠️ breaking：Elasticsearch data node 與 PostgreSQL standby 變少的告警，改比租戶宣告的數量（規則包；[#5358](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5358)）**：`ElasticsearchDataNodeLost` 讀新鍵 `es_data_nodes`（每套叢集最少的 data node 數，比最小的一套），`PostgreSQLStandbyDisconnected` 讀新鍵 `pg_connected_standbys`（每個有 primary 的叢集最少連著幾個 standby；Aurora reader 與靠 WAL 封存的 standby 不算）。**沒寫就不會響，要收到這兩條告警的租戶必須填**；刻意減少節點時把數字調低。原本的寫法拿過去的平均當應有的數量，節點沒回來也會自己解除。內建預設值表換新（摘要 `c02693024b7e`）：threshold-exporter、tenant-api 與 platform 規則包要一起升級，否則 `BuiltinDefaultsDigestMismatch` 會響。
