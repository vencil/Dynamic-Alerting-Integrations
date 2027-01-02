# exporter_capture 測試資料

`tests/lint/test_check_exporter_capture.py` 用的 `/metrics` 抓取結果，讓檢查器的邏輯在沒有 docker 的地方也能測。

⚠️ 這些檔案**不能證明釘住的 exporter 版本真的輸出這些指標**，那由 CI 的 `Exporter Capture` 逐一抓真的映像來確認。exporter 升版時不必重抓，除非測試失敗。

## 檔名

`<pack>.<狀態>.prom` 用 [`threshold-registry.yaml`](../../../../rule-packs/threshold-registry.yaml) 宣告的旗標與設定。下列是刻意缺一項設定的對照，用來測檢查器抓得到：

| 檔名含 | 少了什麼 |
|---|---|
| `postgresql.*.no-flags` | 所有旗標 |
| `elasticsearch.serving.no-all` | `--es.all`，只剩連到的那個節點 |
| `mongodb.*.no-compat` | `--compatible-mode`，較舊的指標名稱全部不存在 |
| `rabbitmq.serving.no-config` | `prometheus.return_per_object_metrics`，佇列指標只剩節點合計 |

## 怎麼更新

```bash
scripts/ops/exporter_capture_runtime.sh <pack>
```

它與 CI 走同一條路徑，但結束時會刪掉抓取結果。要留下來，先把腳本 `cleanup` 裡的 `rm -rf "$WORK" || true` 暫時改成 `echo "$WORK"`，它會印出存放的目錄。

從抓取結果只留 rule pack 會讀的指標、辨識狀態的指標與 `*_build_info`，**留下的行不要改**。

## 來源

「釘住的映像」指 registry 釘的版本，經上面的指令抓取。

| 檔案 | exporter | 對象 |
|---|---|---|
| `postgresql.*` | postgres_exporter v0.21.1 上游 binary，使用者只有 `pg_monitor` | PostgreSQL 16.15，primary 與 hot standby |
| `mariadb.<狀態>` | mysqld_exporter v0.21.0 上游 binary | MariaDB 11.4.14，primary 與半同步 replica |
| `mariadb.galera` | 釘住的映像 | MariaDB 11.4.14，單節點 Galera 叢集 |
| `mariadb.mysql84-<狀態>` | 釘住的映像 | Percona Server 8.4.13-13，primary 與半同步 replica |
| `redis.<狀態>` | 釘住的映像 | Redis 7.4.11，master 與 replica；master 先以 OOM 拒絕過一次寫入 |
| `redis.cluster` | 釘住的映像 | 單節點 Redis Cluster，服務全部 slot |
| `redis.sentinel` | redis_exporter v1.97.0，`go install` 編出 | Redis 7.0.15 Sentinel，監看一台 master |
| `mongodb.*` | 釘住的映像 | MongoDB 9.0.8，兩成員 replica set |
| `elasticsearch.*` | 釘住的映像 | Elasticsearch 8.19.23 兩節點叢集 |
| `clickhouse.serving` | ClickHouse 25.8.33.6 內建 endpoint | 單一 server，沒有任何表 |
| `kafka.serving` | kafka_exporter v1.11.0 上游 binary | Kafka 4.4.0 單節點，topic `capture-probe`；`kafka_topic_*` 只留它的序列 |
| `rabbitmq.*` | 釘住的映像 | RabbitMQ 4.4.1，一個空佇列 `capture-probe`，連著另一個 Erlang 節點 `capture-peer` |
| `nginx.serving` | nginx-prometheus-exporter 1.5.3 上游 binary | nginx 1.24.0，開啟 `stub_status` |
| `blackbox.serving` | 釘住的映像，抓 `/probe` | nginx 的 HTTPS，憑證自簽。沒有驗證憑證，所以 `probe_ssl_last_chain_expiry_timestamp_seconds` 早於 1970 年 |
| `jvm.client_java.serving` | prometheus/client_java 1.10.0 | `scripts/ops/exporter_capture/jvm/` 的程式 |
| `jvm.micrometer.serving` | Micrometer 1.17.2 | 同上 |

後來為新告警補的指標（例如鎖、replication slot、`redis_aof_*`）都取自釘住的映像，所以同一個檔案裡可能混有兩種來源。確切的時間與內容見 git 歷史。
