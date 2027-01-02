---
section: Fixed
topic: rule-packs
issues: [5420]
breaking: true
created: 2027-01-02T01:10:00+00:00
---
- **Elasticsearch 的 exporter 要加 `--es.all`，否則只監控得到一個節點（rule-packs；[#5420](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5420)）**：規則包原本只要求 `--es.uri`，這樣接上多節點叢集時，其他節點的磁碟、heap、執行緒池拒絕與 circuit breaker 都沒有資料，也不報錯。**用一個 exporter 監控多節點叢集的，請替它加上 `--es.all`，並把 `--es.uri` 指向叢集的 Service 而不是單一節點**（prometheus-community 的 Helm chart 預設已開 `es.all`）；一個叢集一個 exporter 就夠。加上之後，原本看不到的節點可能立刻開始告警，那是真的狀況。序列數會隨節點數增加。每個節點各接一個 exporter 的不用改。新增告警 `ElasticsearchNodesNotMonitored`（warning，維護期間靜音）：叢集有節點沒有資料持續 15 分鐘就提醒，該加旗標而沒加的會收到。`rule-packs/README.md` 新增一張表，列出每個 pack 的叢集要接幾個 exporter。
