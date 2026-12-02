# exporter_capture 測試夾具

`check_exporter_capture.py` 的邏輯測試用的 `/metrics` 抓取結果（`tests/lint/test_check_exporter_capture.py`）。

- PostgreSQL 的來源：postgres_exporter v0.21.1 的上游 release binary（`postgres_exporter-0.21.1.linux-amd64.tar.gz`，sha256 與上游 `sha256sums.txt` 相符）對本機 PostgreSQL 16.15 的一組 streaming replication（primary＋hot standby），以只持有 `pg_monitor` 的 `monitor` 使用者連線。
- `postgresql.<state>.prom`：帶 registry 宣告的旗標（`--collector.postmaster`）。
- `postgresql.<state>.no-flags.prom`：同一支 exporter 不帶任何旗標。
- 只留 pack 讀的 family，加上 `pg_replication_*` 與 `postgres_exporter_build_info`；其餘行刪掉了，留下的行沒有改。
- `elasticsearch.serving.prom`：elasticsearch_exporter v1.11.0 的上游 release binary（`elasticsearch_exporter-1.11.0.linux-amd64.tar.gz`，sha256 與上游 `sha256sums.txt` 相符），不帶任何旗標，對本機 Elasticsearch 8.19.23 官方 tarball（sha512 與上游相符）的單節點叢集（security 關閉、狀態 green、有一個 index 並做過一次搜尋）。只留 pack 讀的 family 與 `elasticsearch_exporter_build_info`。例外：`elasticsearch_filesystem_data_free_bytes`（metric-dictionary 的鍵，#4451）三行取自 2026-12-02 以 `exporter_capture_runtime.sh elasticsearch` 在本機 docker 跑 registry 釘住映像的抓取，原樣貼上。
- `nginx.serving.prom`：nginx-prometheus-exporter 1.5.3 的上游 release binary（`nginx-prometheus-exporter_1.5.3_linux_amd64.tar.gz`，sha256 與上游 checksums 相符），不帶任何旗標，對本機 nginx 1.24.0 開了 `stub_status` 的 server。只留 pack 讀的 family 與 `nginx_exporter_build_info`。
- `redis.<state>.prom`：redis_exporter v1.97.0 的上游 release binary（`redis_exporter-v1.97.0.linux-amd64.tar.gz`，sha256 與上游 `sha256sums.txt` 相符），不帶任何旗標，對本機 redis-server 7.0.15 的一組 master／replica（replica 的 `master_link_status:up`、master 上 `slave0` 為 `online`）。只留 pack 讀的 family、兩個狀態的識別值（`redis_connected_slaves`、`redis_master_link_up`）與 `redis_exporter_build_info`。
- `clickhouse.serving.prom`：ClickHouse 25.8.33.6 的上游 release binary（`clickhouse-common-static-25.8.33.6-amd64.tgz`，sha512 與上游 `.sha512` 相符），沒有任何表的單一 server，以 registry 宣告的命令列覆寫（`-- --prometheus.endpoint=/metrics --prometheus.port=…`）打開內建 endpoint。只留 pack 讀的 family。
- `mariadb.<state>.prom`：mysqld_exporter v0.21.0 的上游 release binary（`mysqld_exporter-0.21.0.linux-amd64.tar.gz`，sha256 與上游 `sha256sums.txt` 相符），不帶任何旗標，只以 `.my.cnf` 連線，對本機 MariaDB 11.4.14 官方 bintar（sha256 相符）的一組 primary／半同步 replica（primary 的 `Rpl_semi_sync_master_clients` 為 1；replica 的 IO／SQL thread 皆在跑）。只留 pack 讀的 family、兩個狀態的識別值與 `mysqld_exporter_build_info`。
- `kafka.serving.prom`：kafka_exporter v1.11.0 的上游 release binary（`kafka_exporter-1.11.0.linux-amd64.tar.gz`；上游沒有附 checksum，改以 registry 釘住的映像 `danielqsj/kafka-exporter:v1.11.0` 裡的 `/bin/kafka_exporter` 比對，sha256 相同），只帶 `--kafka.server`，對本機 Kafka 4.4.0 官方 tarball（sha512 相符）的單節點 KRaft，topic `capture-probe`（2 個 partition）寫入一筆、由 group `capture-group` 讀過一次。只留 pack 讀的 family 與 `kafka_exporter_build_info`；`kafka_topic_partition_under_replicated_partition` 只留 `capture-probe` 的序列。例外：`kafka_consumergroup_lag`（metric-dictionary 的鍵，#4451）四行取自 2026-12-02 以 `exporter_capture_runtime.sh kafka` 在本機 docker 跑 registry 釘住映像的抓取，原樣貼上。

這不是 registry 釘住的映像的輸出：映像只有 CI 的 `Exporter Capture` matrix 會跑（`scripts/ops/exporter_capture_runtime.sh postgresql`）。這裡的檔案只用來在沒有 docker 的地方測檢查器本身，exporter 升版時不必跟著重抓，除非測試因此轉紅。
