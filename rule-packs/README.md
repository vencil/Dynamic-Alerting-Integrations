---
title: "Rule Packs — 預先寫好的 Prometheus 規則"
tags: [overview, introduction]
audience: [all]
lang: zh
---
# Rule Packs — 預先寫好的 Prometheus 規則

> 一個 Rule Pack 是一種服務（MariaDB、Kafka、Kubernetes…）的整套告警規則。租戶只填閾值，不用寫 PromQL。

| 你想要 | 看這裡 |
|---|---|
| 查每條告警的意思與處理方式 | [告警參考](ALERT-REFERENCE.md) |
| 設定閾值 | [租戶入門](../docs/getting-started/for-tenants.md) |
| 填表自訂告警 | [recipe 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md) |
| 知道這些規則怎麼運作 | [Rule Pack 設計](../docs/design/rule-packs.md) |

## 有哪些 Rule Pack

| Rule Pack | 資料來源 | 規則檔 | Recording | Alert |
|---|---|---|---|---|
| MariaDB / MySQL | [mysqld_exporter](https://github.com/prometheus/mysqld_exporter) | `rule-pack-mariadb.yaml` | 19 | 25 |
| PostgreSQL | [postgres_exporter](https://github.com/prometheus-community/postgres_exporter) | `rule-pack-postgresql.yaml` | 16 | 18 |
| Redis | [redis_exporter](https://github.com/oliver006/redis_exporter) | `rule-pack-redis.yaml` | 18 | 21 |
| MongoDB | [mongodb_exporter](https://github.com/percona/mongodb_exporter) | `rule-pack-mongodb.yaml` | 11 | 15 |
| Elasticsearch | [elasticsearch_exporter](https://github.com/prometheus-community/elasticsearch_exporter) | `rule-pack-elasticsearch.yaml` | 18 | 18 |
| Oracle Database | [query-exporter](https://github.com/albertodonato/query-exporter) | `rule-pack-oracle.yaml` | 15 | 13 |
| IBM DB2 | [query-exporter](https://github.com/albertodonato/query-exporter) | `rule-pack-db2.yaml` | 18 | 13 |
| ClickHouse | [built-in /metrics](https://clickhouse.com/docs/operations/server-configuration-parameters/settings#prometheus) | `rule-pack-clickhouse.yaml` | 20 | 15 |
| Apache Kafka | [kafka_exporter](https://github.com/danielqsj/kafka_exporter) | `rule-pack-kafka.yaml` | 12 | 8 |
| RabbitMQ | [built-in rabbitmq_prometheus](https://www.rabbitmq.com/docs/prometheus) | `rule-pack-rabbitmq.yaml` | 16 | 14 |
| JVM | [Micrometer](https://github.com/micrometer-metrics/micrometer)、[client_java](https://github.com/prometheus/client_java)、[jmx_exporter](https://github.com/prometheus/jmx_exporter) | `rule-pack-jvm.yaml` | 12 | 10 |
| Nginx | [nginx-prometheus-exporter](https://github.com/nginx/nginx-prometheus-exporter) | `rule-pack-nginx.yaml` | 9 | 9 |
| Blackbox | [blackbox_exporter](https://github.com/prometheus/blackbox_exporter) | `rule-pack-blackbox.yaml` | 8 | 6 |
| Kubernetes | [cAdvisor](https://github.com/google/cadvisor)、[kubelet](https://kubernetes.io/docs/concepts/cluster-administration/system-metrics/)、[kube-state-metrics](https://github.com/kubernetes/kube-state-metrics) | `rule-pack-kubernetes.yaml` | 58 | 31 |
| Exporter Liveness | threshold-exporter | `rule-pack-liveness.yaml` | 4 | 7 |
| Operational | threshold-exporter | `rule-pack-operational.yaml` | 0 | 3 |
| Platform Self-Monitoring | threshold-exporter | `rule-pack-platform.yaml` | 2 | 76 |
| **合計** | | | **256** | **302** |

- **Oracle、DB2**：query-exporter 要跑的查詢在 `exporters/oracle.yaml`、`exporters/db2.yaml`。
- **ClickHouse**：用內建的 `/metrics`，不是 clickhouse_exporter（指標名不同）。
- **RabbitMQ**：用內建 plugin，需開 `prometheus.return_per_object_metrics = true`；不支援已停止維護的 kbudde/rabbitmq_exporter。

### 一個叢集要接幾個 exporter

接少了，沒接到的節點沒有資料，多半也不報錯。「實測」欄是「有」的，量過少接時會漏掉什麼；「—」的是依 exporter 的設計寫的，沒有量過。少接時會告警的那幾種，同租戶有資料庫連不上時可能暫時不響，恢復後才響。

| Rule Pack | 要幾個 | 注意 | 實測 |
|---|---|---|---|
| MariaDB / MySQL | 每台一個 | 主庫與每個副本、Galera 的每個節點都要，並指向節點本身，不要指向共用的 Service 或 VIP。Galera 少接 2 台以上會告警；只少一台時不會，因為分不出是不是 garbd 仲裁節點；exporter 指向 Service 或 VIP 時也不一定會響。同租戶另有用它的資料複製出來的 Galera（兩者叢集 ID 相同）時，少接可能不響。主從少接時沒有量過，也不告警 | 有 |
| PostgreSQL | 每台一個 | 主庫與每個 standby 都要 | — |
| Redis | 每台一個 | 主從與 Cluster 的每個節點都要。接 Cluster 的其中一台只看得到它自己的記憶體與連線數，加 `--is-cluster` 也一樣。Sentinel 另外各接一個。Cluster 少接時會告警，但同租戶有多個 Cluster、漏接的比例加起來剛好是（或接近）整數時不會，例如三個 3 節點的各漏一台；節點和它的 exporter 一起停機時也會告警，先確認再處理；換掉節點後要執行 `CLUSTER FORGET`，否則會一直告警，跨多個 K8s 叢集的 Cluster 也會。主從少接不告警 | 有 |
| MongoDB | 每台一個 | replica set 的每個成員都要，連線字串只寫一台並加 `directConnection=true`；列出多台時 `mongodb_up` 是 0。arbiter 不用接。少接時會告警，但所有 exporter 的帳號都缺 `clusterMonitor` 時看不出來。sharded cluster 的每個 shard 與 config server 都照 replica set 接；mongos 也各接一個，沒接時 mongos 停機沒有告警。同時停兩個以上的 mongos 會被當成整個 shard 停機 | 有 |
| Elasticsearch | 整個叢集一個 | 要加 `--es.all`，少了它只看得到回應的那一台。`--es.uri` 指向叢集的 Service，不要指單一節點，否則那台停掉時整個叢集都沒資料 | 有 |
| Oracle Database | 每個 instance、每個 PDB 各一個 | RAC 要在 DSN 加 `&instance_name=` 固定到 instance，只寫 `service_name` 時 listener 會任選一台；用兩個單機資料庫模擬量過，真的 RAC 沒有。要看全機上限再加一個連 CDB root 的，但它看不到 PDB 的 tablespace，不能取代 PDB 的。做法見 `exporters/oracle.yaml` 開頭 | 有 |
| IBM DB2 | 每個 member 一個 | DPF（分區資料庫）用環境變數 `DB2NODE` 指定 member，只改連線字串無效；pureScale 沒有量過。做法見 `exporters/db2.yaml` 開頭 | 有 |
| ClickHouse | 不用裝，每台都要抓 | 每台的 `/metrics` 只有它自己的資料 | — |
| Apache Kafka | 整個叢集一個 | 每個 broker 各寫一個 `--kafka.server`；只寫一台也看得到整個叢集，但那台停掉時 exporter 重啟會起不來 | 有 |
| RabbitMQ | 不用裝，每台都要抓 | queue 的資料只在它的 leader 所在的那台，漏抓一台就看不到那台上的 queue。漏抓時會告警 | 有 |
| JVM | 不用裝，每個程序都要抓 | 每個 JVM 程序的 `/metrics` 只有它自己的資料 | — |
| Nginx | 每台一個 | `stub_status` 只有那一台的資料 | — |
| Blackbox | 一個就夠 | 一個 exporter 可以探測多個網址，每個網址是一個抓取目標 | — |

參考部署會載入全部的 pack。沒有對應 exporter 的 pack 算不出資料，所以不會觸發；之後裝上 exporter、設好閾值就生效，不必改 Prometheus 設定。

## 部署

本目錄的 `rule-pack-<pack>.yaml` 是唯一的來源，部署用的檔案都由它產生，不要手改。

| 部署方式 | 交付物 | 怎麼產生 |
|---|---|---|
| Helm chart [`rule-packs`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/rule-packs/README.md)（接上你自己的 Prometheus） | 同下面兩種物件，由 `mode` 選；chart 帶的是 ConfigMap 檔的副本 | `make rulepack-configmaps` |
| ConfigMap（`k8s/03-monitoring/` 的參考部署） | 每個 pack 一個 ConfigMap `prometheus-rules-<pack>`，檔案是 `k8s/03-monitoring/configmap-rules-<pack>.yaml` | `make rulepack-configmaps` |
| Prometheus Operator | 每個 pack 一份 PrometheusRule `da-rule-pack-<pack>` | `da-tools operator-generate` |

為什麼分兩條路徑、每個 pack 各自一份，見 [ADR-403](../docs/adr/403-operator-native-integration-path.md)。

用 ConfigMap 時要知道：

- **檔案怎麼分**：不含告警的 group 進 `<pack>-recording.yml`，含告警的進 `<pack>-alert.yml`，都掛在 `/etc/prometheus/rules/`。
- **更新不必重啟**：參考部署的 config-reloader 看到檔案變了就重新載入；你的 Prometheus 沒有 reloader 時，照[整合指南](../docs/integration/byo-prometheus-integration.md)步驟 3 的最後一步手動重新載入。主設定 `prometheus.yml` 以 `subPath` 掛載，改它才要重啟 Pod。
- **語法錯誤會影響全部**：任何一個規則檔有錯時，Prometheus 起不來；已在執行的則拒絕整批更新，所有 pack 停在上一次成功載入的版本。
- **新增 pack**：在 `deployment-prometheus.yaml` 的 `rules` volume 加一個來源；漏掛由 `check_configmap_mount_completeness.py` 擋下。
- **租戶自訂告警**：不在本 repo 出貨，由 `make configmap-assemble` 從你的 conf.d 編成 ConfigMap `prometheus-rules-custom-alerts`。

## 停用一個 pack

用 chart 安裝的，把它列進 `disabledPacks`，見 [chart 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/rule-packs/README.md)；直接刪物件，下次升級又會裝回來。用參考部署的，刪掉它的 ConfigMap 即可，Prometheus 照常執行。

兩種都會影響**所有租戶**；只想關某個租戶的告警，改那個租戶的閾值設定。參考部署的指令：

```bash
kubectl delete cm prometheus-rules-mongodb -n monitoring               # 停用
kubectl apply -f k8s/03-monitoring/configmap-rules-mongodb.yaml        # 恢復
```

⛔ `liveness`、`operational`、`platform` 不能停用：少了它們，靜默模式與 exporter 失聯這類告警會無聲消失，所以缺了其中任何一個，Prometheus 的 Pod 就起不來。

## 自己寫一個 Rule Pack

先看 [recipe](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md) 能不能滿足；不行再照這個結構寫。三段依序是：把原始指標整理成每租戶一個值、取出閾值、比較兩者。不讀租戶閾值的 pack 沒有第二段。

```yaml
groups:
  - name: <db>-normalization
    rules:
      - record: tenant:<metric>:<function>   # sum/max/rate5m
        expr: ...

  - name: <db>-threshold-normalization
    rules:
      - record: tenant:alert_threshold:<metric>
        expr: max by(tenant) (user_threshold{component="<component>", metric="<metric>", severity="warning"})

  - name: <db>-alerts
    rules:
      - alert: <AlertName>
        expr: |
          (
            tenant:<metric>:<function> > on(tenant) group_left tenant:alert_threshold:<metric>
          )
          unless on(tenant)
          (user_state_filter{filter="maintenance"} == 1)
        labels:
          severity: warning
          maintenance: mute   # 必填：mute｜page；上面的維護條件由 generate_rulepack_derived.py 依它寫入
        annotations:
          runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
          owner: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.owner }}{{ end }}{{ end }}"
          tier: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}"
```

- **`annotations` 照抄**：它在告警觸發時查出租戶的 runbook、負責人與等級。租戶沒填 `_metadata` 時是空字串，告警照常觸發。不要改成 `{{ $labels.runbook_url }}` 之類的寫法，告警上沒有這些 label；路由請依 `tenant`，不要依這三項。
- **不要把 `tenant_metadata_info` join 進 `expr`**：那會讓它們變成告警身分的一部分，改一次 metadata 就會讓 `for:` 重新計時（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)）。
- **`absent()` 只用在一定存在的目標**：指標不存在時它就會觸發。要監看租戶的 exporter，用 `liveness` pack 的 `TenantExporterAbsent`，它只看在 `_expected_exporters` 宣告過的租戶。
