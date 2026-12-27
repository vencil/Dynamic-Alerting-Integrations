---
title: "Rule Packs — 模組化 Prometheus 規則"
tags: [overview, introduction]
audience: [all]
version: v2.9.0
lang: zh
---
# Rule Packs — 模組化 Prometheus 規則

> 讀租戶閾值的 Rule Pack 由三件套組成：Normalization Recording Rules + Threshold Normalization + Alert Rules；不讀租戶閾值的 pack 沒有 Threshold Normalization。
> **所有 17 個 Rule Pack 已透過 Projected Volume 架構預載入 Prometheus 中** (分散於 `configmap-rules-*.yaml`)。
> 未部署 exporter 的 pack 不會產生 metrics，因此 alert 不會誤觸發 (near-zero cost)。
>
> **其他文件：** [Home](../docs/index.md) (概覽) · [Migration Guide](../docs/migration-guide.md) (遷移指南) · [Architecture & Design](../docs/architecture-and-design.md) (技術深度)

## 支援的整合 (Supported Integrations)

| Rule Pack | File | Recording Rules | Alert Rules | Total |
|-----------|------|-----------------|-------------|-------|
| Blackbox | rule-pack-blackbox.yaml | 8 | 6 | 14 |
| Clickhouse | rule-pack-clickhouse.yaml | 20 | 15 | 35 |
| DB2 | rule-pack-db2.yaml | 18 | 13 | 31 |
| Elasticsearch | rule-pack-elasticsearch.yaml | 16 | 17 | 33 |
| JVM | rule-pack-jvm.yaml | 12 | 10 | 22 |
| Kafka | rule-pack-kafka.yaml | 12 | 8 | 20 |
| Kubernetes | rule-pack-kubernetes.yaml | 58 | 28 | 86 |
| Liveness | rule-pack-liveness.yaml | 1 | 7 | 8 |
| Mariadb | rule-pack-mariadb.yaml | 19 | 24 | 43 |
| Mongodb | rule-pack-mongodb.yaml | 11 | 13 | 24 |
| Nginx | rule-pack-nginx.yaml | 9 | 9 | 18 |
| Operational | rule-pack-operational.yaml | 0 | 3 | 3 |
| Oracle | rule-pack-oracle.yaml | 15 | 13 | 28 |
| Platform | rule-pack-platform.yaml | 1 | 68 | 69 |
| Postgresql | rule-pack-postgresql.yaml | 15 | 18 | 33 |
| Rabbitmq | rule-pack-rabbitmq.yaml | 16 | 13 | 29 |
| Redis | rule-pack-redis.yaml | 17 | 20 | 37 |
| **TOTAL** | | **248** | **285** | **533** |

## 交付到 Prometheus

此目錄的 `rule-pack-<pack>.yaml` 是各 pack 唯一的來源，部署用的檔案都由它產生、不要手改。為什麼分兩條路徑、為什麼每個 pack 各自一份，見 [ADR-403](../docs/adr/403-operator-native-integration-path.md)。

| 部署方式 | 交付物 | 怎麼產生 |
|---|---|---|
| ConfigMap 路徑（`k8s/03-monitoring/` 的參考部署） | 每個 pack 一個 ConfigMap `prometheus-rules-<pack>`，檔案是 `k8s/03-monitoring/configmap-rules-<pack>.yaml` | `make rulepack-configmaps`（`make rulepack-regen` 也會跑） |
| Prometheus Operator 路徑 | 每個 pack 一份 PrometheusRule `da-rule-pack-<pack>` | `da-tools operator-generate` |

### ConfigMap 路徑：檔案對應與掛載

產生器把一個 pack 的 group 分進 ConfigMap 的兩個 key：不含告警的 group 進 `<pack>-recording.yml`，含告警的 group 進 `<pack>-alert.yml`。每個 group 都含告警的 pack（例如 `platform`）只有 `<pack>-alert.yml`。

`k8s/03-monitoring/deployment-prometheus.yaml` 用一個名為 `rules` 的 projected volume（Kubernetes 把多個 ConfigMap 合併掛到同一個目錄的 volume）逐一列出這些 ConfigMap 與它們的 key，掛在 `/etc/prometheus/rules/`；Prometheus 以 `rule_files: ["/etc/prometheus/rules/*.yml"]` 讀取。新增 pack 時要在這個 volume 裡加一個來源。`check_configmap_mount_completeness.py`（pre-commit）守住：每個 `configmap-rules-*.yaml` 都在 volume 裡、volume 裡沒有多的來源、它的每個 key 都有投影、投影的 key 都存在、必載的 pack 沒設 `optional: true`。

同一個 Pod 裡的 config-reloader sidecar 監看規則目錄，檔案內容一變就呼叫 Prometheus 的 `/-/reload`，所以套用或刪除 rule ConfigMap 不必重啟 Prometheus。主設定 `prometheus.yml` 以 `subPath` 掛載，Kubernetes 不會把 ConfigMap 的更新傳進以 `subPath` 掛載的檔案，改它仍要重啟 Pod。

租戶自訂告警的規則不在本 repo 出貨：`make configmap-assemble` 從部署的 conf.d 編譯出 ConfigMap `prometheus-rules-custom-alerts`（`custom-alert-rules.yaml`），這個 volume 以 `optional: true` 掛載它。

### 為什麼全部預載？

- **成本**: 沒有對應 metric 的 recording rule 會回傳空結果集，告警也就不會觸發。
- **簡化**: 新增 exporter 後只需配置 `_defaults.yaml` + tenant YAML，不需修改 Prometheus 設定。
- **安全**: 唯一的風險是 `absent()`：它在 metric 不存在時就觸發，所以只適合監看一定會被 scrape 的目標（例如 platform pack 監看 threshold-exporter 自己）。租戶 exporter 的存活不用 `absent()`，改由 `TenantExporterAbsent` 逐租戶判斷，只納管在 `_expected_exporters` 宣告了 exporter kind 的租戶；條目寫成 `kind@cluster` 時逐叢集判斷——只在 exporter 的存在序列帶 `da_cluster` 的地方成立；序列沒有 `da_cluster` 時，該租戶這一種只要有一個 exporter 在回應，它宣告的每個叢集都算存在（見 liveness pack 的檔頭）。

### 動態卸載 (optional: true)

必載以外的 pack 在 projected volume 裡設 `optional: true`：ConfigMap 不存在時 Pod 照常啟動，規則目錄只是少了那幾個檔。

- **卸載不崩潰**: 刪除這些 Rule Pack 的 ConfigMap（`kubectl delete cm prometheus-rules-<type> -n monitoring`）後，Prometheus **不會 Crash**，只是對應的規則消失。卸載作用在整個 Prometheus，所有租戶一起少掉這個 pack。
- **必載的不能卸載**: `liveness`、`operational`、`platform` 在 `pack-catalog.yaml` 標為 `required`，掛載時**不設** `optional`：少了它們，Silent Mode 與租戶 exporter 存活這類告警會無聲消失，所以 ConfigMap 不在時 Pod 起不來，而不是靜默缺規則。
- **只管 ConfigMap 在不在**: 任何一個 pack 的規則檔有語法錯誤時，Prometheus 啟動會失敗；執行中的 reload 則整批拒絕，所有 pack 都停在上一次成功載入的版本。
- **適用場景**: 大型客戶可能有自己的規則體系，需要關閉平台的黃金標準 Rule Pack，改用 `custom_` 前綴的遷移規則或完全自訂的規則。
- **重新載入**: 重新 `kubectl apply` 對應的 ConfigMap YAML 即可恢復，config-reloader 會觸發重載。

```bash
# 卸載 MongoDB Rule Pack（不影響其他 pack 和 Prometheus 運行）
kubectl delete cm prometheus-rules-mongodb -n monitoring

# 驗證 Prometheus 正常
kubectl logs -n monitoring deploy/prometheus -c prometheus --tail=5

# 恢復
kubectl apply -f k8s/03-monitoring/configmap-rules-mongodb.yaml
```

## 自訂 Rule Pack

每個 Rule Pack 遵循統一結構：

```yaml
groups:
  # 1. Normalization Recording Rules
  - name: <db>-normalization
    rules:
      - record: tenant:<metric>:<function>   # sum/max/rate5m
        expr: ...

  # 2. Threshold Normalization
  - name: <db>-threshold-normalization
    rules:
      - record: tenant:alert_threshold:<metric>
        expr: max by(tenant) (user_threshold{component="<component>", metric="<metric>", severity="warning"})

  # 3. Alert Rules (使用 group_left + unless maintenance；metadata 只在 annotations)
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
          maintenance: mute   # 必填：mute｜page；上面兩行維護條件由 generate_rulepack_derived.py 依它寫入
        annotations:
          runbook_url: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.runbook_url }}{{ end }}{{ end }}"
          owner: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.owner }}{{ end }}{{ end }}"
          tier: "{{ with query (printf `topk(1, tenant_metadata_info{tenant=%q})` $labels.tenant) }}{{ with index . 0 }}{{ .Labels.tier }}{{ end }}{{ end }}"
```

### Dynamic Runbook Injection

租戶 metadata（runbook_url、owner、tier）來自 threshold-exporter 依租戶 `_metadata` 輸出的 `tenant_metadata_info`（值永遠為 1）。告警**不 join** 這個指標，而是在 annotations 裡用上面那個查詢樣板讀出來（`check_metadata_annotations.py` 鎖定唯一寫法，並擋下任何 metadata join）。租戶沒有 `_metadata` 時樣板輸出空字串，告警照常觸發。

為什麼不 join（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)）：join 會把 metadata 變成告警 label、也就是告警身分的一部分。threshold-exporter 跑多個副本、各自 reload（每隔 reloadInterval 檢查、ConfigMap 由各節點 kubelet 各自同步），改 metadata 後一兩分鐘內兩個副本會送出不同的值；join 每次評估可能挑到不同的那筆（VictoriaMetrics 的 `topk` 平手時就會），label 一變告警身分就變、`for:` 重來，該租戶在空窗內不觸發。放在 annotation 裡，空窗內頂多顯示其中一個副本的值，告警身分與觸發都不受影響。

內建 Rule Pack 帶 metadata 的告警都用這個樣板；**自訂 Rule Pack 也請照用**，不要用 `{{ $labels.runbook_url }}` 之類的 label 參照——告警上已沒有這些 label。依 runbook_url／owner／tier label 路由的 Alertmanager 設定要改成依 tenant 路由。

## Exporter 文件連結

| Rule Pack | Exporter |
|-----------|----------|
| MariaDB / MySQL | [mysqld_exporter](https://github.com/prometheus/mysqld_exporter) |
| PostgreSQL | [postgres_exporter](https://github.com/prometheus-community/postgres_exporter) |
| Redis | [redis_exporter](https://github.com/oliver006/redis_exporter) |
| MongoDB | [mongodb_exporter](https://github.com/percona/mongodb_exporter) |
| Elasticsearch | [elasticsearch_exporter](https://github.com/prometheus-community/elasticsearch_exporter) |
| Oracle Database | [query-exporter](https://github.com/albertodonato/query-exporter) |
| IBM DB2 | [query-exporter](https://github.com/albertodonato/query-exporter) |
| ClickHouse | [built-in /metrics](https://clickhouse.com/docs/operations/server-configuration-parameters/settings#prometheus) |
| Apache Kafka | [kafka_exporter](https://github.com/danielqsj/kafka_exporter) |
| RabbitMQ | [built-in rabbitmq_prometheus](https://www.rabbitmq.com/docs/prometheus) |
| JVM | [Micrometer](https://github.com/micrometer-metrics/micrometer)、[client_java](https://github.com/prometheus/client_java)、[jmx_exporter](https://github.com/prometheus/jmx_exporter) |
| Nginx | [nginx-prometheus-exporter](https://github.com/nginx/nginx-prometheus-exporter) |
| Blackbox | [blackbox_exporter](https://github.com/prometheus/blackbox_exporter) |
| Kubernetes | [cAdvisor](https://github.com/google/cadvisor)、[kubelet](https://kubernetes.io/docs/concepts/cluster-administration/system-metrics/)、[kube-state-metrics](https://github.com/kubernetes/kube-state-metrics) |

- **Oracle、DB2**：query-exporter 要跑的查詢在 `exporters/oracle.yaml`、`exporters/db2.yaml`。
- **ClickHouse**：內建 /metrics，沒有獨立 exporter（本 pack 讀的指標名不是 clickhouse_exporter 的）。
- **RabbitMQ**：內建 plugin，沒有獨立 exporter，需開 `prometheus.return_per_object_metrics = true`（kbudde/rabbitmq_exporter 已 EOL，不支援）。
