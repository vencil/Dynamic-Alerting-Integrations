---
title: "threshold-exporter Helm Chart"
tags: [helm, chart, threshold-exporter]
audience: [platform-engineer, operator]
version: v2.7.0
lang: zh
---

# threshold-exporter Helm Chart

Dynamic threshold exporter for the Multi-Tenant Alerting platform — ships tenant `user_threshold` metrics via Directory Scanner + SHA-256 hot-reload.

## 快速安裝

```bash
# OCI registry (推薦)
helm install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter \
  -n monitoring --create-namespace \
  -f values-override.yaml

# 或指向本地 chart
helm install threshold-exporter ./helm/threshold-exporter \
  -n monitoring --create-namespace \
  -f values-override.yaml
```

## Chart 內容

建立 Deployment (2 replicas + PDB) · Service (含 Prometheus scrape annotation 與 `dynamic-alerting.io/scrape: platform` label) · ConfigMap (`threshold-config`；設 `thresholdConfig.existingConfigMap` 或 `thresholdConfig.configMaps` 時不建) · ServiceMonitor (optional) · 設定驗證 CronJob (optional，`configValidation.enabled`)。有切片清單（`thresholdConfig.configMaps`）且 `shardOwner.enabled` 時，另建 ServiceAccount `threshold-exporter`、Role 與 RoleBinding `threshold-exporter-shard-owner`。所有資源都落在 release 的 namespace（`-n`）；平台的 Prometheus 依 Service 上的 `dynamic-alerting.io/scrape: platform` label 在任何 namespace 探索它（`platform-components` job），裝到別的 namespace 不必改 SD 清單（#1425）。

⚠️ chart 帶 `values.schema.json`：schema 不允許的 key（拼錯、或已移除的舊 key）會讓 `helm install`／`upgrade`／`template` 直接失敗，不再被靜默忽略（#1425）。`thresholdConfig.tenants`／`defaults`／`state_filters`、`service.annotations`、`resources`、各 probe、`rules.operator.serviceMonitor.labels`、`networkPolicy.prometheusPodLabels` 是開放欄位，不受此限；根層另放行 helm 自己的 `global`，以及 umbrella chart 以 `condition` 帶進來的 `enabled`。

## 完整文件

- Go 應用 + 三種 config 注入方式（Helm / kubectl / GitOps）：[`components/threshold-exporter/README.md`](../../components/threshold-exporter/README.md)
- 架構與設計：[`docs/architecture-and-design.md`](../../docs/architecture-and-design.md)
- 部署整合：[`docs/byo-prometheus-integration.md`](../../docs/integration/byo-prometheus-integration.md) · [`docs/gitops-deployment.md`](../../docs/integration/gitops-deployment.md)
- 版本歷程：[`CHANGELOG.md`](../../CHANGELOG.md)

## values.yaml 參數

完整參數對照請見本目錄 [`values.yaml`](values.yaml)。常用覆寫：

| 參數 | 預設 | 說明 |
|------|------|------|
| `replicaCount` | `2` | HA 副本數；`> 1` 時自動建立 PDB（`minAvailable: 1`），沒有另外的開關 |
| `image.tag` | `""`（＝`v<Chart appVersion>`） | 留空由 chart appVersion 推導；需要釘版本才設 |
| `rules.mode` | `configmap` | `configmap` 或 `operator`。`operator` 時依 `rules.operator.serviceMonitor.*` 建立 ServiceMonitor；兩種模式都把設定掛到 `/etc/threshold-exporter/conf.d`（固定路徑，不可設定）：`thresholdConfig.configMaps` 為空時掛同一個 `threshold-config`，有清單時掛清單的 projected volume。⚠️ 本 chart 不出貨 Rule Pack——Rule Pack 是 `k8s/03-monitoring/configmap-rules-*.yaml`，需自行掛進 Prometheus |
| `rules.operator.serviceMonitor.labels` | `{release: kube-prometheus-stack}` | `operator` 模式下加在 ServiceMonitor 上的 label，讓 Prometheus 的 `serviceMonitorSelector` 對得上（kube-prometheus-stack 預設比對 `release: <Helm release 名稱>`）；預設與 `da-tools operator-generate` 一致，stack 的 release 名稱不同就改 `release`，設 `release: null` 可拿掉；不可覆寫 `app`／`app.kubernetes.io/part-of`（#2075） |
| `thresholdConfig.existingConfigMap` | `""` | 設了名字時 chart 不建 `threshold-config`，改掛這個 ConfigMap；其餘 `thresholdConfig.*` 不再渲染。`da-tools init --deploy kustomize` 的樹自建 `threshold-config`，搭配它安裝時設 `threshold-config`、`-n` 與樹相同，否則兩份同名 ConfigMap 互相覆蓋（#1425） |
| `thresholdConfig.configMaps` | `[]` | ADR-042 的切片清單：`da-guard confd-split --config-dir <conf.d> --out-dir DIR`（`make configmap-assemble` 跑的就是它）寫出 `DIR/configmaps.yaml` 與 `DIR/values.yaml`，先以 server-side apply 套用前者，再 `helm upgrade -f DIR/values.yaml`。設了之後 Deployment 與設定驗證 CronJob 以同一個 projected volume 掛載清單上的每個 ConfigMap、每個來源都必須存在（缺一片 pod 不啟動，而不是帶著半棵樹啟動）；chart 不建自己的 ConfigMap、不加 `checksum/config`（名字本身帶內容雜湊，換清單就是換 pod 模板，設定變更走滾動重啟）；解碼用 emptyDir 的 `sizeLimit` 依清單長度算（每片 1Mi 再加 1Mi，不低於單一 ConfigMap 時的 16Mi）；除 `pathEncoded` 外的其餘 `thresholdConfig.*` 不再渲染。與 `existingConfigMap` 同設、非清單、空字串或重複的名字一律拒絕。留空就是上面單一 ConfigMap 的路徑，行為不變（#4477） |
| `logProjectionReader.enabled` / `.namespace` / `.serviceAccount` / `.indexName` | `false` / `""` / `vector-log-projection` / `threshold-config-index` | 讓 `helm/vector` 的 log-projection generator 讀得到 conf.d。切片的名字隨內容變，對方 chart 的 Role 無法事先寫出，所以由本 chart 建：一個固定名字的索引 ConfigMap（`indexName`；鍵 `configmaps.json`，內容是本 chart 掛載的 ConfigMap 名字的 JSON 陣列、依掛載順序），一個只對索引與那幾個名字有 `get` 的 Role，以及把它綁給 `namespace` 裡的 `serviceAccount` 的 RoleBinding（跨 namespace）。單一 ConfigMap 與切片清單兩種模式都適用。開啟時 `namespace` 必填（vector release 的 namespace）；`indexName` 要等於 vector chart 的 `logProjection.confd.indexName`，與掛載的名字撞名時拒絕渲染（#4477） |
| `shardOwner.enabled` | `true` | 舊切片的回收（ADR-042 第 7 點），只在有 `thresholdConfig.configMaps` 時生效。exporter pod 多一個 init container，以 server-side apply 把 pod 所屬的 ReplicaSet 加進它掛載的每個切片的 `ownerReferences`（每個 ReplicaSet 一個 field manager，擁有者累加）；Kubernetes 的垃圾回收在最後一個掛過某切片的 ReplicaSet 被 Deployment 的 `revisionHistoryLimit` 清掉時刪掉該切片。保留以 ReplicaSet 的版數計：`kubectl rollout undo` 都在範圍內，`helm rollback` 依 helm 自己的 release 歷史、可能回到更早，那時要先重新套用該版本的切片。ServiceAccount 的 Role 只能 `get` ReplicaSet（名字帶雜湊無法事先列出，所以涵蓋該 namespace 的全部 ReplicaSet），以及對清單上的名字 `patch` 與 `delete`（`delete` 是 `OwnerReferencesPermissionEnforcement` 准入控制寫 `ownerReferences` 的要求）；token 只掛進 init container。`networkPolicy.enabled` 時 egress policy 對 `shardOwner.apiServerEgress.ports`（預設 443、6443）放行，`.cidrs` 留空就是任何位址、填 API server endpoint 的 CIDR 可收窄。init container 出錯只記日誌、以 0 結束，不擋 pod。刪除或重建 Deployment、從未被掛載的切片、手動清理的步驟見 ADR-042 第 7 點與「後果與已知限制」（#4477） |
| `shardOwner.image.repository` / `.tag` / `.digest` | `alpine/kubectl` / `1.37.3` / `sha256:b35b0e25edaaa9ca3c2d2bd08a19a26983d82dfb82ab9e287f3c9610d0b5eb3d` | 上面那個 init container 的映像，以 digest 釘住（與其他 chart 部署的第三方映像相同，夜間第三方掃描帶同一個 ref），與 `da-tools init` 產生的 GitLab 管線套用時用的 kubectl 是同一個（測試釘住兩者相等，升一個就要升另一個）。資源用量在 `shardOwner.resources`（requests 10m／32Mi，記憶體上限 64Mi） |
| `networkPolicy.enabled` / `.allowExternal` / `.prometheusNamespace` / `.prometheusPodLabels` | `true` / `true` / `""` / `{}` | 在 release namespace 建 exporter 的 NetworkPolicy：入站只開 metrics port、出站只有 DNS。`allowExternal: true`（預設）只限 port、不限來源——chart 無從得知你的 scraper 帶什麼 pod label（kube-prometheus-stack 是 `app.kubernetes.io/name: prometheus`，vmagent、blackbox probe 又各不同），猜錯會讓 scrape 靜默斷掉。要隔離就設 `allowExternal: false` 並填你 scraper 的 namespace 與 pod label；此時兩者都不可為空（空的 selector 會放行該 namespace 所有 pod，chart 直接拒絕）（#1425） |
| `configValidation.enabled` / `.schedule` / `.memoryFactor` / `.image.tag` | `false` / `*/15 * * * *` / `4` / `v2.9.0` | 開啟後建一個 CronJob，定期在 exporter 讀的那份 ConfigMap 上跑 CI 用的同一支 `da-tools validate-config`；有 FAIL 時 Job 失敗，由平台規則 `CronJobLastRunFailed` 告警，細節看 `kubectl logs job/<名稱>`。判的是沒經過 CI 就進了這份 ConfigMap 的樹（直接 commit 到 git、ConfigMap 同步）；tenant-api 的 `direct` 寫入只留在它的 pod 裡、不會進這份 ConfigMap，這裡不判（也不會被送出）。記憶體不另設數字，而是 `resources.limits.memory` × `memoryFactor`：為了更多租戶調高 exporter 時一併調高；倍數不夠時 Job 被 OOM 而失敗，同一條告警會響。⚠️ 那條告警只看 `monitoring` namespace，裝在別處要自己補；判到的範圍是 `image.tag` 那一版 `validate-config` 的範圍，`v2.9.0` 的還沒有 `yaml_quoting`、`guard_errors`、`json_schema` 這些列與共用鍵判決，要等下一版 tools（#3353） |
| `thresholdConfig.defaults.*` | `{}` | 寫進 ConfigMap 根層的閾值。規則包的閾值都內建在 exporter 裡，chart 一個都不寫（[#3924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3924)）：預設啟用的鍵送平台值，其餘的鍵由租戶給值才送；有哪些鍵與平台值看 `da-tools validate-config` 的 `platform_defaults` 列。chart 與 exporter 映像要一起升級：沒有內建層的舊映像讀到空的 defaults 就不送平台值。這裡設一個數字＝每個租戶都用這個數字。整個平台關掉一個鍵用 `--set thresholdConfig.defaults.<鍵>=disable`（只收 `disable`；`false`／`off` 被拒收、照送平台值）；exporter 映像要帶內建層，舊版讀到根層 `disable` 會丟掉整份根檔，所以和換映像放在同一次 `helm upgrade`（見漸進遷移 playbook 的升級順序）。⚠️ 設成 `null` 不是關掉：Helm 把它從 values 刪掉，ConfigMap 沒有這個鍵，exporter 就送內建的平台值 |
| `thresholdConfig.max_metrics_per_tenant` | `null`（＝內建 500） | 每租戶 threshold series 上限；只寫進根目錄 `_defaults.yaml`，負值＝不截斷（#2028） |
| `startupProbe.failureThreshold` / `.periodSeconds` | `60` / `10`（＝最多等 10 分鐘） | 冷載入的等待上限。exporter 把 conf.d 載入完才啟動 HTTP server，載入期間 `/health` 連不上；startupProbe 成功前 liveness 不會執行，所以冷載入不會被重啟。載入超過 10 分鐘就調高 `failureThreshold`（實際載入秒數見 `da_config_initial_load_duration_seconds`）；設 `startupProbe: null` 可拿掉（#2153） |
