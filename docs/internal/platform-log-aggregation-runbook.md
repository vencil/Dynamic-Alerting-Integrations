---
title: "Platform Log Aggregation Runbook"
tags: [internal, runbook, observability, federation, logs]
audience: [platform-engineer, sre]
lang: zh
---

# Platform Log Aggregation Runbook

平台日誌管線（Vector → VictoriaLogs）的部署、升級、排障與告警處置。收到告警的人先看下一節的表；要裝或改設定的人看〈我要做什麼〉。

## 收到告警：跳到哪一節

| 告警 | 嚴重度 | 一句話 | 處置 |
|---|---|---|---|
| `VectorStoreSinkDroppingEvents` | critical | 日誌庫拒收，整批事件**已經遺失** | [§1.3](#13-消費端收到-401-時的症狀與處置) |
| `VectorNotStarting` | critical | 某節點的 Vector 起不來，該節點的日誌沒有收 | [§8.9.7](#897-vectornotstartingcritical) |
| `VectorBufferEventsDropped` | warning | 某個 sink 的 buffer 滿了，正在丟事件 | [§7.4.1](#741-vectorbuffereventsdroppedwarning) |
| `LogProjectionResultRefused` | critical | 產生器拒收結果；`account_changed` 要先查帳本 | [§8.9.2](#892-logprojectionresultrefusedcritical) |
| `LogProjectionEmptyFallback` | critical | 沒有任何租戶被投影 | [§8.9.5](#895-logprojectionemptyfallbackcritical) |
| `LogProjectionGeneratorStuck` | critical | 產生器容器卡在 CrashLoop／拉不到映像 | [§8.9.6](#896-logprojectiongeneratorstuckcritical) |
| `LogProjectionGeneratorAbsent` | critical | 產生器沒有可用副本，或沒被抓到指標 | [§8.9.8](#898-logprojectiongeneratorabsentcritical) |
| `LogProjectionInputUnreadable` | warning | 產生器讀不到帳本、conf.d 或自己的輸出 | [§8.9.1](#891-logprojectioninputunreadablewarning) |
| `LogProjectionWriteFailing` | warning | 產生器寫不進輸出 ConfigMap | [§8.9.3](#893-logprojectionwritefailinglogprojectionoutputnearlimitwarning) |
| `LogProjectionOutputNearLimit` | warning | 輸出 ConfigMap 快到 1 MiB | [§8.9.3](#893-logprojectionwritefailinglogprojectionoutputnearlimitwarning) |
| `LogProjectionConfigNotLoaded` | warning | 某個 Vector Pod 還在跑舊設定 | [§8.9.4](#894-logprojectionconfignotloadedwarning) |
| `TenantProjectionMappingErrors` | warning | 淨化程式執行錯誤，租戶副本缺列 | [§8.7.1](#871-tenantprojectionmappingerrorswarning) |
| `TenantProjectionInvalidAccountId` | warning | 淨化後的 `account_id` 不是帳本的號碼 | [§8.7.2](#872-tenantprojectioninvalidaccountidwarning) |
| `TenantProjectionStampMissing` | warning | 該進租戶分區的列只落在 `0:0` | [§8.7.3](#873-tenantprojectionstampmissingwarning) |
| `TenantProjectionFanoutDiscardSpike` | warning | 未投影租戶的稽核列突增 | [§8.7.4](#874-tenantprojectionfanoutdiscardspikewarning) |
| `TenantLogQueryRejectionRateAnomaly` | warning | 某租戶的日誌查詢大多被拒 | [§8.8.1](#881-tenantlogqueryrejectionrateanomalywarning) |

`LogProjection*` 與 `TenantProjection*` 告警都**不代表列寫進了錯的租戶分區**，平台副本 `0:0` 也仍然完整；代價是租戶副本缺列或落後。

⚠️ 這張表的告警大多靠 Vector 自己的指標（`helm/vector` 的 `metrics.enabled`，預設開）。部署若明確設成 `false`，那些 series 根本不存在、告警永遠不響，看起來跟「沒事」一樣。怎麼確認見 [§7.4.1](#741-vectorbuffereventsdroppedwarning)。

## 我要做什麼

| 工作 | 章節 |
|---|---|
| 全新安裝 | [§1](#1-deploy-順序) |
| 把舊的 `monitoring` 裡的 Vector 搬到 `vector` namespace | [§1.1](#11-既有部署遷移vector-monitoring--vector-ns) |
| 替消費端接上帳密、升級到強制認證、輪替密碼 | [§1.2](#12-消費端認證vmauth) |
| 查日誌 | [§2](#2-用-logsql-確認管線) |
| 查不到日誌、pod 起不來 | [§4](#4-troubleshooting) |
| 估容量與保留期 | [§5](#5-capacity--retention) |
| 接 SIEM | [§7](#7-接-siemcompliance-fan-out) |
| 讓租戶查自己的日誌 | [§8.2](#82-啟用logprojection-與-confd-的-_log_projection) |
| 租戶拿一列日誌來問，要找到完整那一列 | [§8.4](#84-log_event_id-跨分區-join-sop淨化不拉長-mttr) |

## 管線長這樣

```
federation-gateway（stdout：稽核 JSON＋操作訊息）
    │
    ▼
Vector，每節點一個（helm/vector）
    │  解析得出 JSON → log_type=federation_audit
    │  解析不出     → log_type=gateway_operational
    ▼
VictoriaLogs，單 pod（helm/victorialogs）
    ▼
Grafana datasource／LogsQL
```

**鐵則**：產生日誌的元件只寫 stdout，由 Vector 負責送。日誌庫掛掉時，gateway 不能被連累，所以任何元件都不直接 HTTP push 到日誌庫。

VictoriaLogs 以 `(AccountID, ProjectID)` 分區。`0:0` 是平台分區，存所有類別、全部欄位；租戶分區只有淨化過的副本（§8）。

## 1. Deploy 順序

Vector 要掛 3 個 hostPath，連 Pod Security 的 baseline 都不允許，所以住在專屬的 `vector` namespace（privileged），不能裝進 `monitoring`。

```sh
# 0) Vector 專屬 namespace（帶 PSS privileged labels；scripts/setup.sh
#    會整包 apply k8s/00-namespaces/，手動裝就單獨 apply 這支）。
kubectl apply -f k8s/00-namespaces/namespace-vector.yaml

# 1) 先裝日誌庫：Vector 啟動時會嘗試連 sink。
#    預設 auth.mode=enforce：先建每個消費端的 Secret，並在
#    auth.existingSecrets 指名（<consumer>: <Secret>），否則 render 失敗（§1.2）。
#    只寫這個 map，不必重寫 auth.consumers；不跑的消費端才要把
#    auth.consumers 整份照抄、拿掉它。大小與保留期見 §5。
for c in vector grafana chargeback-aggregator federation-gateway federation-reconciler; do
  kubectl -n monitoring create secret generic "victorialogs-$c" \
    --from-literal=password="$(openssl rand -hex 32)"
done
helm install victorialogs ./helm/victorialogs -n monitoring \
  --set auth.existingSecrets.vector=victorialogs-vector \
  --set auth.existingSecrets.grafana=victorialogs-grafana \
  --set auth.existingSecrets.chargeback-aggregator=victorialogs-chargeback-aggregator \
  --set auth.existingSecrets.federation-gateway=victorialogs-federation-gateway \
  --set auth.existingSecrets.federation-reconciler=victorialogs-federation-reconciler

# 2) 再裝 Vector。它在自己的 namespace，要把同一個密碼複製一份過來。
kubectl -n monitoring get secret victorialogs-vector -o jsonpath='{.data.password}' \
  | base64 -d | xargs -I{} kubectl -n vector create secret generic victorialogs-vector \
      --from-literal=password={}
helm install vector ./helm/vector -n vector \
  --set victorialogs.host=victorialogs.monitoring.svc \
  --set victorialogs.auth.existingSecret=victorialogs-vector

# 3) Grafana datasource：plugin 以 GF_PLUGINS_PREINSTALL_SYNC 固定版本自動裝
#    （k8s/03-monitoring/deployment-grafana.yaml），provisioning 在 configmap-grafana.yaml。
kubectl rollout restart -n monitoring deploy/grafana
```

要讓租戶查自己的日誌，再照 §8.2 開 `logProjection`。

**tenant-api 或 federation-gateway 不在預設 namespace 時**，步驟 2 要多帶兩個值。Vector 依「pod label＋namespace」認日誌來源，預設 `evidenceChannel.podNamespace=tenant-api`、`evidenceChannel.gatewayNamespace=monitoring`；對不上，那條日誌流就靜下來：

```sh
# 換成你自己的 namespace
TENANT_API_NS=tenant-api-prod
GATEWAY_NS=platform
helm upgrade vector ./helm/vector -n vector --reuse-values \
  --set "evidenceChannel.podNamespace=${TENANT_API_NS}" \
  --set "evidenceChannel.gatewayNamespace=${GATEWAY_NS}"
```

| 哪一個設錯 | 你會看到什麼 |
|---|---|
| `podNamespace`（撤銷證據） | `FederationRevocationEvidenceChannelDown` 在最後一次正常心跳後約 45–50 分鐘觸發 |
| `gatewayNamespace`（gateway 稽核） | **沒有任何告警**。`FederationAuditPipelineSilent` 看的是 gateway 自己的 sidecar，照樣綠。裝完用 §2 的查詢確認 `federation_audit` 有列 |

設成 `""` 會停用該分支的 namespace 比對，只看 label。

驗 datasource 載入完成：

```sh
kubectl logs -n monitoring deploy/grafana | grep -i 'victoriametrics-logs-datasource'
# 期待看到 "Plugin successfully installed" 且 version= 是 deployment 釘的版本
```

Grafana CrashLoopBackOff 通常是連不上 grafana.com 抓 plugin（同步安裝失敗就不啟動）。air-gapped 叢集必須預先把同版本 plugin 烤進 image，並拿掉 `GF_PLUGINS_PREINSTALL_SYNC`。

### 1.1 既有部署遷移：Vector monitoring → vector ns

給 Vector 還裝在 `monitoring` 的舊部署。**先拆後裝，不雙跑**：

- 讀取進度存在 hostPath `/var/lib/vector`，兩個 DaemonSet 會搶同一個目錄並重複收資料。
- chart 的 ClusterRole／ClusterRoleBinding 名稱固定（`vector`），第二個 release 會撞 Helm ownership error。

```sh
# 1) 前置（都先於搬遷，否則新 Vector 起來就斷線）：
kubectl apply -f k8s/00-namespaces/namespace-vector.yaml       # ns + PSS labels
helm upgrade victorialogs ./helm/victorialogs -n monitoring \
  -f my-values.yaml                                            # 含 auth.existingSecrets；netpol 放行 vector ns 的 Vector
kubectl apply -f k8s/03-monitoring/configmap-prometheus.yaml   # SD 加 vector ns
kubectl rollout restart -n monitoring deploy/prometheus        # 讓 SD 生效

# 2) 搬遷（低峰窗執行；密碼 Secret 先照 §1 步驟 2 複製到 vector ns）：
helm uninstall vector -n monitoring
helm install vector ./helm/vector -n vector \
  --set victorialogs.host=victorialogs.monitoring.svc \
  <原本的 values/-f overlay 全部帶上>

# 3) 驗證：
kubectl get pods -n vector -l app.kubernetes.io/name=vector -o wide  # 每 node 一顆
helm list -n monitoring                                              # 不應再有 vector
kubectl get all -n monitoring -l app.kubernetes.io/name=vector       # 應為空
#    VictoriaLogs 筆數持續成長（§2）；Prometheus targets 頁看得到
#    vector-metrics（namespace=vector）；開了投影的，
#    da_log_projection_last_success_timestamp_seconds 持續前進。
```

uninstall 到 install 之間會停收幾秒到幾分鐘。進度檔還在 hostPath 上，新的 DaemonSet 會接著讀；真正會丟的只有這段期間被 kubelet 輪替掉的檔案尾巴（高流量節點才會發生）。不要用雙跑來消這個缺口。

### 1.2 消費端認證：vmauth

VictoriaLogs 只監聽 pod 內的 loopback，Service 的 :9428 由 vmauth sidecar 接手，依 `auth.consumers` 限制每個消費端的路徑：`vector` 只能 `/insert`，Grafana、chargeback、federation-gateway、federation-reconciler 只能 `/select`。這道牆擋的是：任何能直接 `POST /insert` 的人都能偽造任意 `log_type`，包括用來偵測撤銷被還原的證據列（[ADR-406](../adr/406-detecting-a-silently-undone-federation-token-revocation.md)）。

| `auth.mode` | 沒帶帳密的請求 | 用途 |
|---|---|---|
| `enforce`（預設） | 只有 `/health`、`/ping`、`/metrics` 能過 | 正式狀態 |
| `observe` | 所有路徑照常通過 | 遷移期逐一接上消費端。⚠️ 不是安全邊界 |

⚠️ **render 只檢查日誌庫這一側**有沒有指名 Secret。消費端那一側沒帶帳密，render 照樣通過，該消費端從此收到 401；對 Vector 這代表資料**當下遺失**。所以切到 enforce 之前，一定要先做步驟 2 的確認。

**從哪裡開始**

| 你的狀況 | 做法 |
|---|---|
| 新裝 | 先做步驟 1，兩側都指名 Secret；裝好後照步驟 2 確認 |
| 從預設 observe 的舊 chart（0.4.0）升級 | values 先明寫 `auth.mode: observe` 再升級，照步驟 1–2 接上並確認，最後拿掉覆寫 |
| 用 `--reuse-values` 升級失敗 | 舊 values 帶著已移除的 `networkPolicy.allowedPodSelectors`／`allowedNamespaces` 或 `auth.consumers[].existingSecret`。改用 `--reset-then-reuse-values`（Helm ≥3.14）或明寫的 values 檔，Secret 搬到 `auth.existingSecrets.<消費端>` |

⚠️ 把舊的 `auth.consumers[].existingSecret` 搬到 `auth.existingSecrets` 之後，render 會通過並**直接進 enforce**，沒接上的消費端立刻 401。沒確認過就先明寫 `observe`。

**步驟 1：建 Secret 並指名。** 每個消費端在 VictoriaLogs 的 namespace 建一個 Secret（key `password`），填進 `auth.existingSecrets.<consumer>`；消費端那一側用同一個密碼，建在它自己的 namespace（同在 `monitoring` 的可以共用同一個 Secret）。chart 不產生密碼。

```sh
kubectl create secret generic <name> --from-literal=password="$(openssl rand -hex 32)"
```

⛔ 密碼只用十六進位、不帶換行。vmauth 把密碼原文代入設定再解析：含 `"` 會讓 vmauth 起不來（整個日誌庫停擺），`\t` 這類跳脫會被悄悄改寫，`--from-file` 常見的結尾換行會變成密碼的一部分。

⚠️ Secret 名稱填錯，連 observe 也會停擺：容器起不來（CreateContainerConfigError），而 Recreate 策略已先刪掉舊 pod。`helm upgrade` 因此會先查每個指名的 Secret 存不存在、`password` 是否非空，不對就拒絕升級。兩個例外：

- `helm template`、client 端 dry-run、Argo CD 與首次安裝不做這項檢查。
- 部署身分沒有這個 namespace 的 `get secrets` 時，每次升級都會以 `forbidden` 失敗。這種部署者設 `auth.checkSecretsOnUpgrade: false`，升級前自己確認 Secret 都在。

消費端那一側的設定（使用者名稱就是 `auth.consumers[].name`）：

| 消費端 | 設定 | 換密碼後 |
|---|---|---|
| `vector` | vector chart `victorialogs.auth.existingSecret` | rollout restart DaemonSet |
| `grafana` | Secret `victorialogs-grafana`（`k8s/03-monitoring/deployment-grafana.yaml`） | rollout restart Deployment |
| `chargeback-aggregator` | chart `victorialogs.auth.existingSecret` | 下一次 Job 自動生效 |
| `federation-gateway` | chart `victorialogs.auth.existingSecret`（只在 `mode: victorialogs`） | 不用重啟；kubelet 同步 Secret（約一到兩分鐘）後，各 worker 在 `revokedSet.reloadIntervalSeconds` 到期後的下一個查詢才重讀，低流量時更晚 |
| `federation-reconciler` | chart `victorialogs.auth.existingSecret` | rollout restart Deployment |

⚠️ reconciler 讀帳密的程式在 da-tools 映像裡，不在 chart 裡。映像太舊時它會忽略帳密設定、繼續不帶帳密查詢，切 enforce 前先用步驟 2 確認它有進來。

**步驟 2：在 observe 下確認每個消費端都已用帳密進來。**

```bash
kubectl -n monitoring port-forward deploy/victorialogs 8426:8426 &
curl -s localhost:8426/metrics | grep '^vmauth_user_request_backend_requests_total'
# 每個 consumer 都要大於 0 且持續增加
```

- 不要看 `vmauth_user_requests_total`：它在啟動時就以 0 出現，而且連路徑不符被擋下（400）的請求也算。
- 不要等 `vmauth_unauthorized_user_requests_total` 歸零：probe 與 Prometheus 抓取也算在內，它永遠不會歸零。

要找沒接上的呼叫端，拿 VictoriaLogs 自己的分路徑計數與上面的總和比對：

```bash
kubectl -n monitoring port-forward deploy/victorialogs 9428:9428 &
curl -s localhost:9428/metrics | grep -E '^vl_http_requests_total\{path="/(insert|select)/'
```

Grafana 的 plugin 是否真的送出 basic auth 沒有自動驗證，要在這一步親眼確認。

**步驟 3：拿掉 `auth.mode: observe` 覆寫**，回到預設 enforce。沒帶帳密或帳密錯誤的請求收到 401；帳密對但路徑不在允許範圍的收到 400。observe 下帳密**錯誤**的請求照樣通過，切 enforce 才會被拒。

**輪替密碼**：日誌庫側在容器啟動時才讀密碼，換 Secret 後要 `kubectl rollout restart deploy/victorialogs`（Recreate，會短暫斷線），並同步更新消費端那份，生效時機見上表。兩側不一致的空窗裡，該消費端會收到 401，對 Vector 就是丟資料。

**不要關掉 `networkPolicy`**：vmauth 的內部 port（`auth.internalPort`）不經認證就提供 `/debug/pprof`、`/flags`，只靠 NetworkPolicy 擋住。

### 1.3 消費端收到 401 時的症狀與處置

| 消費端 | 症狀 |
|---|---|
| Vector | `VectorStoreSinkDroppingEvents`（critical）；log 有 `Not retriable; dropping the request`。心跳也寫不進去，稍晚 `FederationRevocationEvidenceChannelDown` 會響 |
| federation-reconciler | `FederationRevocationReconcileStale` |
| federation-gateway | 從未讀到帳密的 worker 回 503（`federation: log store credential unavailable`），log 有 `log-store credential unreadable`；讀到過的沿用上一次的值 |
| chargeback | Job 以 exit 1 結束 |
| Grafana | 查詢顯示錯誤 |

#### `VectorStoreSinkDroppingEvents`（critical）

日誌庫以 4xx 拒收，Vector 不重試、整批丟掉，**那些事件已經遺失**，包括稽核列與撤銷證據。只被拒一批也會響，最後一次丟失後約 10 分鐘自行解除。這不是 buffer 滿，`VectorBufferEventsDropped` 不會跟著響。

1. 看回應碼與原因：`kubectl logs -n vector -l app.kubernetes.io/name=vector --tail=200 | grep -i 'dropping the request'`。
2. 401：Vector 沒帶帳密或帳密不對。比對 `helm get values vector -n vector` 的 `victorialogs.auth.existingSecret`、該 Secret 的內容，與日誌庫側消費端 `vector` 的 Secret；修好後 rollout restart DaemonSet。
3. 不能馬上修好時，把日誌庫暫時切回 `auth.mode: observe` 止血，修好再切回來。
4. 告警的 `component_id` 是 `vl_tenant` 時，丟的是租戶副本，`0:0` 不受影響。

看不到的情況（單次丟失、之後沒再丟才算）：Prometheus 第一次抓到這個 Vector 之前就丟的；藏在超過一小時抓取中斷裡的；Vector 原地重啟後丟的數量剛好等於重啟前的計數。評估這條規則的 Prometheus 必須同時有該 Vector target 的 `up`，只轉送 `vector_*` 會讓第一次丟失永遠看不到。寫入其他 VictoriaLogs 的 additionalSinks 要命名成 `victorialogs_<x>` 才在監看範圍內。

## 2. 用 LogsQL 確認管線

在 Grafana **Explore → VictoriaLogs** 跑。每條都應該有結果；0 筆代表管線中間斷掉，看 §4。

| 用途 | LogsQL |
|---|---|
| 現在有 log 進來嗎 | `*` |
| 每個 tenant 的稽核量 | `log_type:federation_audit \| stats by (tenant_id) count()` |
| 每個 gateway 都有送到嗎（同時裝指標與日誌兩份時，先各送一個請求；兩份的 `pod_name` 都要出現） | `log_type:federation_audit \| stats by (pod_name) count()`（時間範圍 5m） |
| 過去 6h 5xx 是誰 | `log_type:federation_audit AND status:~"5.."`（時間範圍 6h） |
| JWT 拒絕的攻擊掃描 | `log_type:federation_audit AND status:401 \| stats by (token_id) count()` |
| Envoy 操作層異常 | `log_type:gateway_operational AND ("error" OR "warning")` |

JWT 驗證失敗的請求**沒有 tenant_id**（還沒讀 claim 就被拒），`stats by (tenant_id)` 不會算到它們，要用 `token_id` 或 `path` 找。

從 CLI 跑同樣的 query。要自己帶時間範圍（`_time:1h`）：沒帶或超過 7 天，日誌庫回 400（Grafana 會自動帶）：

```sh
# 經 vmauth 容器打 pod 內 loopback 上的 VictoriaLogs 本體
# （127.0.0.1:<auth.backendPort>，預設 9429）：不經 vmauth、不需帳密，能 exec
# 進 pod 才碰得到。victorialogs 容器的映像沒有 shell 也沒有 wget。
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/select/logsql/query?query=_time:1h%20log_type:federation_audit&limit=10'
```

## 3. Stream field 與 data field

VictoriaLogs 依 **stream field** 的每一種值組合建一條 stream，所以只能放低基數欄位；其餘是 **data field**，一樣能查。清單的正本是 `helm/vector/values.yaml` 的 `streamFields`。

- 不要把 `pod_name`、`token_id`、`query`、`path` 這類欄位加進去：值無上限，會撐爆索引。
- **改 `streamFields` 是破壞性變更**：已收進來的資料要重建索引。改之前先決定保留舊資料還是重灌。

有哪些 `log_type`、哪些對租戶可見，見 [日誌可見度目錄](log-visibility-2tier-catalogue.md)。

## 4. Troubleshooting

### 4.1 Grafana 查不到 log

```sh
# a) Vector 在每個 node 都跑？
kubectl get pods -n vector -l app.kubernetes.io/name=vector -o wide

# b) Vector 有沒有看到 gateway 的 pod？
kubectl logs -n vector -l app.kubernetes.io/name=vector --tail=50 \
  | grep -i 'federation-gateway\|added file\|matched'

# c) 日誌庫有沒有收到列？
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/metrics' | grep -E 'vl_(rows_ingested|free_disk)'
```

a、b 都正常而 c 沒有成長：多半是 401（§1.3），或來源 namespace 對不上（§1 的表）。

### 4.2 VictoriaLogs pod 起不來

幾乎都是 PVC 沒 bind，其次是 Secret 名稱填錯（CreateContainerConfigError，§1.2）。

```sh
kubectl get pvc -n monitoring victorialogs-data
kubectl describe pvc -n monitoring victorialogs-data
```

storageClass 不對 → `--set persistence.storageClass=<your-class>` 重裝。測試環境可以 `--set persistence.enabled=false`（資料隨 pod 消失）。

### 4.3 Vector 讀不到 `/var/log/pods`

`kubernetes_logs` 要讀 root 擁有的檔案，所以 chart 預設 `runAsUser: 0` 加 `DAC_READ_SEARCH`（其他 capability 全掉），配上 `vector` namespace 的 privileged 等級（[PSS runbook](pss-enforcement-runbook.md)）。你的環境另有 admission 政策擋 root 時，兩條路都要 host 端先把 `/var/log/pods` 設成 group-readable：

- `--set containerSecurityContext.runAsUser=472`；或
- 換成與 `image.tag` **同版本**的 `-distroless-static` 變體（`X.Y.Z-distroless-libc` → `X.Y.Z-distroless-static`）。只換 image 不會換 UID，要一併把 `containerSecurityContext.runAsUser` 設成該 image `nobody` 的 UID；`image.digest` 是權威值，也要改成新 tag 的 digest。不要清空 digest，那會失去釘版。

### 4.4 升 Vector 版本時的 VRL 編譯錯誤

症狀：pod crashloop，訊息是 `unnecessary error coalescing operation` 或「this expression can't fail」。Vector 0.55 起把它從警告升成錯誤。

做法：VRL 裡不會失敗的運算（例如 `merge(object!, object!, deep:true)`、`to_string(string)`）後面不要接 `??`。升版前先在本地驗一次：

```sh
helm template vector ./helm/vector -s templates/configmap.yaml \
  | yq -r '.data["vector.yaml"]' > /tmp/vector.yaml
vector validate --no-environment /tmp/vector.yaml
```

### 4.5 Vector 報 `Read-only file system`

chart 開 `readOnlyRootFilesystem: true`，所以設定裡的 `data_dir: /vector-data-dir` 必須等於 daemonset.yaml 的 hostPath 掛載點。改掛載路徑時兩處一起改。

## 5. Capacity / Retention

預設 `retentionPeriod=30d`、`persistence.size=30Gi`。流量不同就重估：

```
size ≈ (audit_RPS × 1 KB × retention_seconds × 1.3 overhead) / compression_ratio
```

VictoriaLogs 平均壓縮比約 10 倍。以 50 RPS、每列 1 KB、30 天為例：原始約 130 GB，套上式約 17 GB，預設 30 GiB 夠用。

開了 chargeback（§6）之後多了 Prometheus query log，要重估：每條規則每次評估都寫一行，沒有租戶時原始量就約每天 2.6 GB，租戶越多越大。

## 6. Chargeback

把 Prometheus query log 收進同一個日誌庫、每日算出每租戶用量，步驟與排障都在 [`chargeback-aggregator-runbook.md`](chargeback-aggregator-runbook.md)。

## 7. 接 SIEM（compliance fan-out）

VictoriaLogs **不能防竄改**：能 exec 進 pod 的人就刪得掉資料。需要防竄改、法律保全或不可變保留期時，不要換掉它，在 `helm/vector` 的 `additionalSinks` 加一條 sink 指向 SIEM 就好。

### 7.1 啟用步驟

```sh
# Splunk HEC 範例（其他 SIEM 改 sink type 與 endpoint 即可）
helm upgrade vector ./helm/vector -n vector --reuse-values \
  -f - <<EOF
additionalSinks:
  - name: splunk_compliance
    type: splunk_hec_logs
    inputs: [demux, federation_evidence]   # 兩條都要，見 §7.2
    endpoint: https://splunk.example.com:8088
    default_token: \${SPLUNK_TOKEN}        # 由下方 extraEnv 提供
    _buffer_when_full: drop_newest
    _buffer_max_events: 10000
extraEnv:
  - name: SPLUNK_TOKEN
    valueFrom: {secretKeyRef: {name: splunk-hec, key: token}}
EOF
```

1. 確認兩邊都收到：VictoriaLogs 用 §2 的 CLI 查詢，SIEM 端看是否到貨。
2. 確認 SIEM 掛了不會連累 VictoriaLogs：

```sh
helm upgrade vector ./helm/vector -n vector --reuse-values \
  --set 'additionalSinks[0].endpoint=https://10.0.0.1:8088'  # blackhole
sleep 60
# 期望：Vector 仍 Running、VictoriaLogs 仍持續收列；丟掉的事件計在
# Vector :9598/metrics 的 vector_buffer_discarded_events_total。
kubectl get pod -n vector -l app.kubernetes.io/name=vector
```

本機要一個假的 SIEM 來練習，用 [`examples/log-aggregation-smoketest/`](examples/log-aggregation-smoketest/README.md)。

### 7.2 設定規則

| 規則 | 為什麼 |
|---|---|
| `inputs` 寫 `[demux, federation_evidence]` | `demux` 是 gateway 的稽核列；`federation_evidence` 是 token 撤銷的稽核軌跡，走另一條分支。⛔ 只寫 `[demux]` 會**靜默**漏掉所有撤銷紀錄，而 SIEM 正是負責保存它的地方。也不要寫 `[kubernetes_logs]`，那是未解析的原始行 |
| `_buffer_when_full` 用 `drop_newest`（預設） | SIEM 慢或掛掉時，只丟往 SIEM 的事件，不會反壓 VictoriaLogs。chart 拒絕 render `block` |
| `${VAR}` 引用的變數一定要用 `extraEnv`／`extraEnvFrom` 接好 | 沒提供的變數會讓設定載入失敗、pod 起不來。替換是解析前的文字替換：值含 `"` 會跳出字串、含換行會被拒；字串裡的裸 `$NAME` 也會被換，字面 `$` 要寫 `$$`。細節見 [`helm/vector/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/vector/README.md) |
| `name` 不要用 `victorialogs`、`vl_tenant` | 前者與內建 sink 撞名；兩者（以及 `victorialogs_` 開頭）都在 `VectorStoreSinkDroppingEvents` 的監看範圍，別的 sink 用了會誤報成日誌庫故障 |

### 7.3 責任分界與 buffer 取捨

平台只負責把同一份日誌**餵給** SIEM，防竄改、法律保全、不可變保留期都由 SIEM 端與它的 owner（通常是 SecOps）負責。

「SIEM 不可漏列」與「SIEM 不可拖垮 VictoriaLogs」互相衝突，chart 選後者。能調的是 SIEM 掛掉時撐多久：

| `_buffer_type` | SIEM 掛掉時 | 什麼時候用 |
|---|---|---|
| `memory`（預設） | buffer 滿就丟；Vector pod 重啟也丟 buffer 裡的列 | 一般情況 |
| `disk` | 寫進節點磁碟，重啟不丟，SIEM 恢復後補送；超過 `_buffer_max_size`（預設 1 GiB）才丟，節點壞掉仍會丟 | 合規客戶。先估這個容量撐不撐得過約定的 SIEM 停機時間 |

「寧可整條管線停下來也不漏列」的模式（以 SIEM 為唯一正本、不部署 VictoriaLogs）chart 不支援。

### 7.4 排障

| 症狀 | 原因 | 做法 |
|---|---|---|
| 加了 `additionalSinks` 後 Vector CrashLoop | sink type 拼錯、必填欄位漏、或 `${VAR}` 沒提供 | `kubectl logs <vector-pod>` 看設定錯誤，改 values 後 `helm upgrade` |
| SIEM 收到的是原始 Envoy 行，不是 JSON | `inputs` 寫成 `[kubernetes_logs]` | 改 `inputs` |
| SIEM 有 gateway 稽核，但沒有 token 撤銷紀錄 | `inputs` 只寫了 `[demux]` | 改成 `[demux, federation_evidence]`。這是靜默失效，只能靠人工比對發現 |
| 丟棄數一直升高 | SIEM 處理不過來 | §7.4.1 |

#### 7.4.1 `VectorBufferEventsDropped`（warning）

某個 sink 的 buffer 滿了，正在丟新事件。會丟的只有設成 `drop_newest` 的 sink：往 SIEM 的 `additionalSinks`，以及租戶副本 `vl_tenant`（調整見 §8.7）。VictoriaLogs 的平台副本 `0:0` 仍完整。

1. **哪個 sink**：看告警的 `component_id`。
2. **持續還是突發**：持續落後是下游太慢，突發尖峰是 buffer 太小，救法不同，別一律調大 buffer。
3. **下游太慢** → SIEM 端擴容，或把 `_buffer_type` 切成 `disk`（§7.3）。
4. **上游突發** → 調大該 sink 的 `_buffer_max_events`。
5. **SIEM 缺了哪些** → 以同一時間範圍比對 VictoriaLogs 與 SIEM 兩端。合規用的日誌流要當成稽核完整性事件立即處理。

`_buffer_*` 是 chart 自己的設定，要用 `helm get values vector -n vector` 查，不在 render 後的 Vector 設定裡。

**怎麼確認這組告警有可能響**（懷疑「太安靜」時）：

```sh
helm get values vector -n vector --all | grep -A2 '^metrics:'   # 要是 true；--all 才看得到預設值
```

再看 Prometheus 的 `up{job="vector-metrics"}`：1 是正常；0 是找到了但抓不到（多半是 NetworkPolicy）；沒有 series 是沒被發現（Service 沒 render 或 label 不對）。自帶 Prometheus NetworkPolicy 的叢集要放行 9598（Vector）與 9599（產生器），比照 `k8s/03-monitoring/network-policies.yaml` 的 `allow-prometheus-egress`。

## 7.5 出口與竄改防護

### 7.5.1 PR 路徑：出口白名單檢查

`make lint-egress`（`scripts/tools/lint/check_log_egress_policy.py`）在合併或部署前 render 日誌相關 chart，擋三件事：

1. `additionalSinks[].{endpoints,uri}` 的 host 不在白名單。
2. 覆寫 `VECTOR_*` 保留 env。
3. 名稱像機密的 env（`*TOKEN*`、`*KEY*`、`*SECRET*`…）用字面 `value:` 而不是 `secretKeyRef`。

```sh
make lint-egress ARGS="--values <你的 vector values 檔> --allow-host splunk.example.com"
```

### 7.5.2 叢集路徑：只有 GitOps 能寫（production 檢查項）

上面的檢查只擋 PR。有 `kubectl` 或 `helm --set` 權限的人直接改叢集，檢查不會觸發。production 的防線由部署叢集的一方負責，chart 內沒有：

| 控制 | 做法 |
|---|---|
| 人沒有寫權 | 人的 RoleBinding 不得有 `deployments`／`configmaps`／`secrets` 的 `update`／`patch`／`delete`，只有 Argo CD／Flux 的 service account 能寫 |
| 自動改回來 | 平台自己的 Helm release 也納入 Argo CD `selfHeal: true` 或 Flux `interval`。`gitops-deployment.md` 目前只涵蓋 `conf.d/`，要自己擴大範圍 |

## 7.6 已知且接受的殘餘風險

處理事故時要知道，以下情形目前**不會被偵測、也不會被擋**：

| # | 風險 | 目前的邊界 |
|---|---|---|
| **T2-3** | Vector 以 root 加 `DAC_READ_SEARCH` 讀整個節點的 `/var/log/pods`；被入侵後可讀同節點所有 pod 的 stdout | 未縮限。能縮限的兩條路見 §4.3 |
| **T3-2/3** | `kubectl edit cm` 改掉 chargeback script 或 Vector 的 VRL，不留 Git 紀錄 | 靠 §7.5.2。沒做到 §7.5.2 的環境沒有偵測，懷疑竄改時手動比對叢集裡的 ConfigMap 與 chart 的 render 結果 |
| **X-2** | 被入侵的 Vector 可以偽造與真實無異的稽核列 | 沒有來源端簽章，SIEM 無法證明某列真的來自 gateway |
| **T5** | 上游 registry 或 grafana.com 被攻陷 | 第三方 image 都釘 `@sha256:`、Grafana plugin 都釘版本，由 `tests/ops/test_thirdparty_images_are_digest_pinned.py` 與 `tests/ops/test_grafana_plugins_are_version_pinned.py` 擋；第一方 image 刻意不釘 digest。剩下的缺口：plugin 在開機時從 grafana.com 下載，同一版本被換內容時只靠 Grafana 的簽章檢查；要連這個也擋，得預先烤進 image |

## 8. 租戶日誌投影

讓租戶在平台上查**自己的**營運日誌（federation 稽核列），又看不到基礎設施拓樸或別的租戶。為什麼這樣設計、隔離靠什麼，見 [ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.md)；哪些類別與欄位可見，見 [日誌可見度目錄](log-visibility-2tier-catalogue.md)；租戶端用法見 [租戶取回自己的指標與日誌](../integration/tenant-federation.md)。本節只講操作。

### 8.1 Fan-out（雙寫，非搬移）拓樸

```
demux（替每列加上 log_event_id）
   │
   ├─▶ victorialogs ──────▶ VictoriaLogs 0:0           平台副本，全部欄位
   │
   ├─▶ tenant_stamp_check   只計數：該進分區卻沒進的列（§8.7.3）
   │
   └─▶ tenant_eligible      只留 log_type=federation_audit
          └─▶ tenant_project   對照租戶 → AccountID，照白名單重建整列；對不到就丟
                 └─▶ tenant_valid   只放行整數且 ≥ 1000 的 account_id
                        └─▶ tenant_fair   每租戶限流
                               └─▶ vl_tenant ─▶ VictoriaLogs AccountID:X   租戶副本
```

- 租戶副本是**疊加**的，丟掉的列都還在 `0:0`，平台的跨租戶查詢不變。
- 撤銷證據（`federation_evidence`）在 demux 之前就分出去，結構上到不了任何租戶分區。各類日誌的去向見 `helm/vector/README.md`「收哪些日誌」。

### 8.2 啟用：`logProjection` 與 conf.d 的 `_log_projection`

一個租戶會被投影，要**同時**滿足：tenant-api 帳本裡有它的 AccountID，**且** conf.d 寫了 `_log_projection: enable`。兩者都不寫在 chart values 裡。

```yaml
# helm/vector values
logProjection:
  enabled: true                  # 需要 metrics.enabled（預設開），否則 render 失敗
  state:
    namespace: tenant-api        # tenant-api 與 tenant-api-state ConfigMap 所在
    # configMapName: tenant-api-state（預設）
  confd:
    namespace: monitoring        # threshold-exporter release 所在
    # indexName: threshold-config-index（預設；須等於 exporter chart 的 logProjectionReader.indexName）
  generator:
    image:
      tag: "<含 log-projection 的 tenant-api 版本>"   # tag 或 digest 必填，沒有預設
```

```yaml
# helm/threshold-exporter values（同一次安裝）
logProjectionReader:
  enabled: true
  namespace: vector              # helm/vector release 所在
```

```yaml
# conf.d/tenant-alpha.yaml（也可寫在根目錄平台檔的 tenants: 或租戶引用的 profile；租戶檔優先）
tenants:
  tenant-alpha:
    _log_projection: enable
```

**AccountID 怎麼來**：租戶第一次簽發 `logs` token 時自動配發。要一次補齊既有租戶，由平台管理員呼叫 [`POST /api/v1/federation/accounts/backfill`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md#post-apiv1federationaccountsbackfill)，可以重跑。已有租戶的平台第一次啟用時，要先[建立帳本](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#已有租戶的平台第一次啟用-federation)。

**旗標只認 `enable` 與 `disable`**：`Enable`、`true` 這類寫法不會投影，計入 `da_log_projection_unprojected_tenants{reason="flag_unread"}`。

**怎麼生效**：產生器（Deployment `<vector>-log-projection`）每 `logProjection.generator.interval`（預設 30s）讀帳本、租戶的可見度選擇與 conf.d，把 Vector 設定寫進 ConfigMap `<vector>-projection`；每個 Vector Pod 掛載它並自動重載。所以開關一個租戶不需要 `helm upgrade`，約需「產生器間隔＋kubelet 同步（約 1 分鐘）＋ `logProjection.watchPollIntervalSeconds`（預設 15 秒）」。

**不會出事的部分**（產生器寧可不動，也不寫錯）：

- 讀不到或讀不懂任何輸入 → 不寫，上一份設定照舊生效。
- 某租戶換了 AccountID，或某個號碼換了租戶 → 整次拒收。已寫過的對照記在同一個 ConfigMap 的 `accounts.json`，只增不減。
- 產生器停擺 → Vector 照舊跑最後一份設定。

**要知道的副作用**：

- 全新安裝時，產生器第一次寫入前 Vector Pod 會退出重啟，屬預期。
- 租戶 id 不符命名規則的不投影（計入 `da_log_projection_unprojected_tenants{reason="tenant_id_invalid"}`）。
- 產生器讀得到整份 `tenant-api-state` 與 exporter 掛的每一份 conf.d ConfigMap（conf.d 可能含 SMTP 密碼與 webhook URL），因為 Role 限不到 key。Vector 的 service account 不讀任何 ConfigMap。
- 產生器的映像只有在它自己或紀錄格式改變時才需要升。比帳本格式舊時它會拒收，`LogProjectionInputUnreadable` 會響。

**從 chart 0.16.0 以前升級**：chart 與產生器映像要一起升（舊樣板會被拒收）。`tenantProjectionBufferMaxEvents`（每租戶一個 buffer）已移除，仍有值就 render 失敗；用不帶 `--reuse-values` 的升級，或一起帶：

```sh
--set tenantProjectionBufferMaxEvents=null \
--set tenantProjectionBufferTotalEvents=<所有租戶合計> \
--set tenantProjectionRatePerTenant=<rate>
```

### 8.3 敏感欄位淨化（白名單）

租戶副本是照 `helm/vector/values.yaml` 的 `tenantProjectionKeepFields` 從零重建的，沒列的欄位（後端 IP、pod、節點、將來新增的欄位）一律不在。要讓租戶多看一個欄位，就是改這份清單：**這是資安審查事項**，要先確認它不洩漏平台基礎設施或別的租戶。步驟見 [日誌可見度目錄](log-visibility-2tier-catalogue.md)。

淨化發生在寫入時，改清單只影響之後的列；舊資料等保留期自然汰換，事後補不回來。

租戶可以自己再縮小欄位（`PUT /api/v1/tenants/<id>/federation/log-visibility`），平台不需要動作。

### 8.4 `log_event_id` 跨分區 join SOP（淨化不拉長 MTTR）

租戶報修時手上只有淨化過的列，沒有節點資訊。同一列在兩份副本的 `log_event_id` 相同：

1. 從租戶提供的列取 `log_event_id`。
2. 在 `0:0` 反查，拿回完整的節點與 pod：

```sh
# 時間範圍必填，最多 7 天；更早的列用 start、end 參數指定那一段
# 不帶 AccountID header 就是查 0:0；可見 pod_node / pod_name / 完整稽核列
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/select/logsql/query?query=_time:7d%20log_event_id:"<那個 id>"&limit=5'
```

`log_event_id` 由平台產生並覆寫來源自帶的值，不能從 `tenantProjectionKeepFields` 拿掉，否則就反查不了。

### 8.5 VictoriaLogs Layer-1 查詢護欄

租戶的查詢全部落在單一 pod 上，上限在 `helm/victorialogs` values 的 `search:`（預設值與各自擋什麼寫在那裡）。調整用 `--set search.maxConcurrentRequests=N`，或用 `extraArgs`（排在後面，會覆寫前面的旗標）。

⛔ `search.maxQueryDuration` 必須**小於 gateway 的 30 秒逾時**，讓日誌庫先放棄；否則逾時的查詢會留在日誌庫裡繼續佔並發名額。

### 8.6 驗證 / fail-closed 自證（`vector test` 入 CI）

CI 的 `tests/shared/test_vector_projection_vrl.py` 跑同一條路徑。本機重現（需要 `helm`、`yq`、`vector` 與 tenant-api 執行檔）：

```sh
# 0) 用固定測試資料填 chart 的樣板，得到產生器真正會寫出的設定
helm template vector ./helm/vector -n vector -s templates/configmap.yaml \
  --set logProjection.enabled=true \
  --set logProjection.generator.image.tag=v0.0.0 \
  --set logProjection.state.namespace=tenant-api \
  --set logProjection.confd.namespace=monitoring \
  | yq -r '.data["vector-template.yaml"]' > /tmp/vector-template.yaml
tenant-api log-projection render \
  --config-dir helm/vector/tests/projection-fixture/conf.d \
  --state-from helm/vector/tests/projection-fixture/state \
  --template /tmp/vector-template.yaml --out /tmp/rendered-vector.yaml

# 1) 語法
vector validate --no-environment /tmp/rendered-vector.yaml

# 2) 行為：敏感欄位確實不在、未知租戶只進 0:0、log_event_id 兩份都有……
vector test /tmp/rendered-vector.yaml helm/vector/tests/projection_tests.yaml
```

`vector test` 看不到 sink 實際送出的請求，「一個請求只含一個租戶」由 `tests/shared/test_vector_tenant_sink_headers.py` 抓包驗證。

### 8.7 Fan-out 韌性 / 資源隔離（Gemini #894）

租戶副本**盡力而為**：日誌庫變慢、或單一租戶灌量時，先犧牲租戶副本，不影響 `0:0`。三個調整點（預設值與推算寫在 `helm/vector/values.yaml` 各自的註解）：

| 設定 | 作用 | 什麼時候調 |
|---|---|---|
| `tenantProjectionBufferTotalEvents` | 所有租戶**合計**的記憶體 buffer，滿了丟最新的列 | `VectorBufferEventsDropped` 的 `component_id` 是 `vl_tenant` |
| `tenantProjectionRatePerTenant` | 每租戶每分鐘的列數上限；通過限流的列與被擋的列各有一份額度 | 調高 gateway 的 `rateLimit.perTenant` 或 `autoscaling.maxReplicas` 時一起調高；指標與日誌各裝一個 gateway release 時乘上 release 數（例如 1280） |
| `tenantProjectionMaxQueryBytes` | 租戶副本裡 `query` 的長度上限，超過就截斷 | 很少需要 |

- 被限流丟掉的列計在 `vector_component_discarded_events_total{component_id="tenant_fair"}`，只反映流量，沒有告警。
- `tenantProjectionStreamFields` 絕不放 `query`、`token_id`、`path` 等高基數欄位，會把日誌庫的 RAM 吃光。
- 容量：2,500 個租戶、每秒 3,000 筆時全數送達，Vector RSS 峰值約 127 MB（預設上限 512Mi）。
- 將來開放租戶**應用**日誌之前，Vector DaemonSet 必須先有高 `PriorityClass`（chart 目前沒有這個設定），否則節點資源不足時 Kubelet 可能先驅逐它，那個節點的日誌就斷了。

以下告警在 Vector telemetry 剛開始收集的一段時間內會刻意安靜；規則與每個取捨寫在 `rule-packs/rule-pack-platform.yaml` 的註解。後端是 VictoriaMetrics（vmalert）時，儲存剛清空後的第一個窗口會把既有計數重報一次（登記在 `tests/rulepacks/vm_deviation_catalog.yaml`）。

#### 8.7.1 `TenantProjectionMappingErrors`（warning）

`tenant_project` 的 VRL 執行錯誤而丟列。列沒有進租戶分區，`0:0` 仍有。**這一定是 bug**：出現了 VRL 沒處理的稽核列形狀，或 chart 改壞了投影。

1. 看 Vector pod log 的 remap 錯誤：`kubectl logs -n vector -l app.kubernetes.io/name=vector --tail=500 | grep -i tenant_project`。
2. 對照 `helm/vector/templates/configmap.yaml` 的 `tenant_project`；剛升過 chart 就先回退。

盲點：Prometheus 資料不足 20 分鐘時，只發生一次的錯誤會漏報。

#### 8.7.2 `TenantProjectionInvalidAccountId`（warning）

`tenant_valid` 擋下了 `account_id` 不是「整數且 ≥ 1000」的列。它是送出前的最後一道防線：擋住了就沒有寫錯分區，但那些列不在租戶副本裡（`0:0` 仍有）。`account_id` 只由 `tenant_project` 依帳本填入，所以**這一定是 bug**。

1. 最近升過 vector chart 或改過 `tenant_project`／`tenant_valid`：拿 `helm/vector/templates/configmap.yaml` 與叢集裡實際的設定比對，不一致或剛升級就回退。
2. 看產生器寫出的對照表有沒有異常號碼：

```bash
kubectl get configmap <vector>-projection -n <ns> -o jsonpath='{.data.vector\.yaml}' | grep -A2 account_map
```

#### 8.7.3 `TenantProjectionStampMissing`（warning）

有租戶用日誌 token 成功查了日誌，但它的稽核列沒進任何租戶分區，只在 `0:0`。判準見 [ADR-405 §日誌進入端的契約](../adr/405-tenants-query-their-own-logs-on-the-platform.md)。一列就會響，維持約一小時；不會自動切斷任何租戶的查詢。

先在 `0:0` 找出那些列：查 `log_type:federation_audit OR log_type:suspicious_audit`，加上非空的 `account_id` 與 `upstream`，依 `tenant_id`／`pod_name` 分組。再看告警的 `reason`：

| `reason` | 常見原因 | 處置 |
|---|---|---|
| `not_projected` | 租戶拿到日誌 token，但 conf.d 沒開 `_log_projection: enable`（或整個 `logProjection` 沒開） | 開旗標，產生器下一次讀取就生效。`da_log_projection_unprojected_tenants{reason}` 列出旗標開著卻沒投影的租戶 |
| `not_projected`，且該租戶剛退租 | token 沒撤銷，或撤銷還沒傳到 gateway（最長約 1–2 分鐘） | 照 [`tenant-offboarding-runbook.md`](tenant-offboarding-runbook.md) **先撤銷**，再刪 conf.d 設定 |
| `origin_rejected` | `audit.gatewayPodOwnerPrefix` 不再符合真 gateway 的 workload 名，**所有**租戶分區都會變空 | 修正前綴（只寫名稱前綴，不含 `ReplicaSet/`） |
| `origin_rejected`，前綴是對的 | 別的 pod 掛著 gateway 的 label 在偽造稽核列 | 當資安事件處理，從 `pod_name`／`k8s_namespace` 查來源 pod |

看不到的情況：從不查日誌的租戶；只用指標 token 的流量；剛開始收集指標的第一小時內、第一次抓取前就計入的列；沒有合法 `account_id` 的偽造列（沒有任何告警，見 [日誌可見度目錄](log-visibility-2tier-catalogue.md)）。

#### 8.7.4 `TenantProjectionFanoutDiscardSpike`（warning）

`tenant_id` 空白或未投影的稽核列，速率超過自己一天平均的 3 倍且大於 0.1/s，持續 15 分鐘。它只是粗略的突增訊號，**說不出是哪個租戶，也不偵測小量或長期存在的落差**；帶日誌 token 的列由 §8.7.3 精確涵蓋。

1. 在 `0:0` 查最近的 `log_type:federation_audit`，依 `tenant_id` 分組，與產生器 log、`da_log_projection_projected_tenants` 比對。
2. 是正常的未投影租戶（只用指標 token）流量變大：不用處理。該投影的照 §8.2 開。
3. 是大量不認得或畸形的 `tenant_id`：當成偽造流量查來源。

永久性的位移約一天後會被吸收進平均值而自行解除，**解除不代表列不再流失**。Vector 指標開始收集的第一天、或 Prometheus 保留期不到一天時不會響。

#### 8.7.5 `federation_evidence` 的丟棄數本來就很高

撤銷證據那條分支收 tenant-api 的整個 stderr，只留兩種事件，其餘全丟。所以 `vector_component_discarded_events_total{component_id="federation_evidence"}` 在完全健康時就長期偏高，不是故障，也刻意沒有告警。

偵測這條通道斷掉的是 `FederationRevocationEvidenceChannelDown`（處置見 [撤銷 reconciler runbook](federation-revocation-reconciler-runbook.md)）。那則告警響了之後，這個計數可以分辨：計數也停了 → Vector 沒收到；計數照爬 → 收到了但全被名單丟掉，先比對 tenant-api 實際輸出的 `event` 值與 `evidenceChannel.events`。改 `evidenceChannel.events` 是資安審查事項。

### 8.8 租戶日誌查詢可觀測層（ADR-405 #609 PR-4）

看「誰在查、查得順不順」。

- **Dashboard**：`k8s/03-monitoring/tenant-log-query-dashboard.json`（uid `tenant-log-query`），每個 AccountID 的查詢量、狀態分布、延遲 heatmap 與 P95。改 `histogram_quantile` 的查詢時，聚合要保留 `le`，否則會靜默變成 NaN。
- **指標**：`tenant_log_query_requests_total{account_id, project_id, status}` 與 `tenant_log_query_duration_ms`，由 federation-gateway 的 audit-metrics sidecar 從稽核日誌算出。

#### 8.8.1 `TenantLogQueryRejectionRateAnomaly`（warning）

某個 AccountID 超過一半的查詢被拒，持續 15 分鐘。告警只有號碼沒有租戶名稱，到帳本（`tenant-api-state` ConfigMap 的 `_account_registry.yaml`）對照。看 dashboard 的狀態分布：

| 狀態 | 多半是 |
|---|---|
| `auth_failed` | token 已撤銷，或打了白名單以外的端點 |
| `rate_limited` | 租戶超過自己的限流 |
| `bad_request` | `/select/logsql/query` 沒帶合法的 `limit`、筆數超過上限，或 POST body 不是表單格式（剛升級 gateway 後最常見） |

租戶端的正確寫法見 [租戶取回自己的指標與日誌](../integration/tenant-federation.md)。

#### 8.8.2 這組數字看不到什麼

- 過期、簽章錯誤或 audience 不對的 token 在讀到 `account_id` 之前就被拒，**不計入**。
- 極端洪流下，sidecar 可能來不及讀完就被輪替刪檔，計數偏低、告警延後或漏響。懷疑時放寬 `auditLog.metrics.resources` 的 CPU limit。

### 8.9 log-projection 產生器的觀測與復原

產生器讀不到、寫不出，或 Vector Pod 沒載入新設定時看這裡。這些情形**都不會**把列寫進錯的分區：最後一份好的設定照舊生效，代價是剛開旗標的租戶沒有副本、剛關的仍有。

產生器在 `logProjection.generator.metricsPort`（預設 9599）輸出：

| metric | 意思 |
|---|---|
| `da_log_projection_last_success_timestamp_seconds` | 上一次結果生效的時間（0：還沒有） |
| `da_log_projection_projected_tenants` | 生效中的投影租戶數 |
| `da_log_projection_unprojected_tenants{reason}` | 旗標要求投影卻沒投影的租戶：`flag_unread`（旗標寫法不認得）、`no_account`（帳本還沒號碼）、`tenant_id_invalid` |
| `da_log_projection_read_failures_total{source}` | 讀不到或不能用的輸入：`state`、`confd`、`output` |
| `da_log_projection_refused_total{reason}` | 拒收的結果：`account_changed`、`render`、`too_large` |
| `da_log_projection_output_bytes`、`da_log_projection_output_limit_bytes` | 輸出 ConfigMap 的大小與上限（1 MiB；還沒量過時兩者為 0） |
| `da_log_projection_writes_total`、`da_log_projection_write_failures_total` | 輸出 ConfigMap 改寫次數、寫入失敗次數（API 錯誤，或讀取後有別人改過） |
| `da_log_projection_empty_fallback` | 1：生效中的是不含租戶的設定，且輸入仍不可用 |
| `da_log_projection_config_info{config_hash}` | 產生器寫出的設定雜湊；每個 Vector Pod 的 `vector_projection_config_info` 應該相同 |

以下指令的 `<vector>` 是 release 名、`<ns>` 是它的 namespace（預設都是 `vector`）。

#### 8.9.1 `LogProjectionInputUnreadable`（warning）

告警的 `source` 指出哪個輸入連續 15 分鐘讀不到。

```bash
kubectl logs deploy/<vector>-log-projection -n <ns>     # 失敗原因原文照錄

# source=state：tenant-api-state 存在嗎？namespace／名稱與 logProjection.state 一致嗎？
kubectl get configmap tenant-api-state -n <tenant-api-ns>
kubectl auth can-i get configmap/tenant-api-state -n <tenant-api-ns> \
  --as=system:serviceaccount:<vector-ns>:<vector>-log-projection

# source=confd：索引在嗎？它列的每個 ConfigMap 都在嗎？（exporter 的 logProjectionReader 要開）
kubectl get configmap threshold-config-index -n <exporter-ns> -o jsonpath='{.data.configmaps\.json}'
kubectl auth can-i get configmap/threshold-config-index -n <exporter-ns> \
  --as=system:serviceaccount:<vector-ns>:<vector>-log-projection
#   conf.d 有檔解析不了時，exporter 的 ConfigParseFailure 也會響

# source=output：輸出 ConfigMap 由 chart 建立，不存在代表名稱或 namespace 錯；
#   存在但 accounts.json 損壞或不見時，先查誰改過它
kubectl get configmap <vector>-projection -n <ns> -o yaml
```

`source=state` 且 log 說帳本 schema 較新，或可見度紀錄有不認得的 key：把 `logProjection.generator.image.tag` 升到認得新格式的 tenant-api 版本。

**`accounts.json` 不見了（有 `vector.yaml` 卻沒有它）**：產生器拒寫，因為這份紀錄就是「號碼不會換人」的保護；空白的紀錄會讓下一份帳本（包括還原的舊備份）被無條件信任。`helm upgrade --force`、`kubectl replace` 或手動刪 key 會造成這種情形；uninstall 不會。**先確認帳本正確**，再從生效中的設定重建，產生器下一輪就恢復：

```bash
# vector.yaml 的 account_map 就是已寫過的 租戶 → AccountID
kubectl get configmap <vector>-projection -n <ns> -o jsonpath='{.data.vector\.yaml}' | grep -A2 account_map
# 依上面的對映寫回（JSON 物件，值為整數），例如：
kubectl patch configmap <vector>-projection -n <ns> --type merge \
  -p '{"data":{"accounts.json":"{\"t1\":1000,\"t2\":1001}\n"}}'
```

#### 8.9.2 `LogProjectionResultRefused`（critical）

| `reason` | 意思與處置 |
|---|---|
| `account_changed` | 帳本的號碼與 `accounts.json` 的紀錄矛盾。帳本從不這樣變，所以**先查這份帳本為什麼不是原來那份**：還原了舊備份？手動改過？`logProjection.state` 指到別的 ConfigMap？產生器 log 會列出租戶與新舊號碼。⛔ 不要用改 `accounts.json` 繞過，那會把一個租戶的列送進另一個租戶的分區；確認帳本正確後才動它 |
| `render` | chart 的樣板填不進去，是 chart 的 bug，回退 chart |
| `too_large` | 結果超過 1 MiB，見 §8.9.3 |

#### 8.9.3 `LogProjectionWriteFailing`、`LogProjectionOutputNearLimit`（warning）

**`LogProjectionWriteFailing`**：寫輸出 ConfigMap 連續 15 分鐘失敗。衝突代表有別的寫入者（第二個產生器、手動編輯）；API 錯誤的原因在產生器 log。

```bash
kubectl logs deploy/<vector>-log-projection -n <ns>
kubectl auth can-i update configmap/<vector>-projection -n <ns> \
  --as=system:serviceaccount:<ns>:<vector>-log-projection
```

**`LogProjectionOutputNearLimit`**：輸出超過 ConfigMap 上限（1 MiB）的 85%。超過上限後每次結果都會被拒收，新開旗標的租戶拿不到副本、剛關的仍保留，所以收到 warning 就要處理：

1. 先查有沒有異常輸入，例如極長的可見度選擇。
2. 再減少投影中的租戶。已下架的租戶仍在 `accounts.json` 佔一點空間，不會歸還。

估算：基本約 50 KB；每個投影租戶約 32 B（ID 8 個字元）到 142 B（63 個字元），`accounts.json` 再加約 16 B 到 71 B。全用最長的 ID 時，上限約 4,600 個租戶。

#### 8.9.4 `LogProjectionConfigNotLoaded`（warning）

某個 Vector Pod 連續 10 分鐘還在跑舊設定。Vector 會拒絕無效的設定、繼續跑舊的；這種設定是 chart 或產生器的 bug。

```bash
kubectl logs <vector-pod> -n <ns> -c vector | grep -i "reload"   # 找 reload aborted 與原因
```

#### 8.9.5 `LogProjectionEmptyFallback`（critical）

輸出 ConfigMap 還沒有設定、又沒有可用輸入，產生器寫了不含任何租戶的設定，所有列只進 `0:0`。通常是新安裝的 RBAC、namespace 或 ConfigMap 設錯，或 tenant-api 的 state ConfigMap 還沒建。照 §8.9.1 查輸入；第一次讀到可用輸入就自己恢復，**不必重啟**。

#### 8.9.6 `LogProjectionGeneratorStuck`（critical）

產生器容器卡在 CrashLoopBackOff、拉不到映像或容器設定錯誤。Vector 照常送日誌，但租戶分區不再跟著帳本與 conf.d 變動。

```bash
kubectl describe pod -n <ns> -l app.kubernetes.io/name=<vector>-log-projection | grep -A3 "State:\|Reason:"
# ImagePullBackOff：logProjection.generator.image 拉不到（tag 打錯、該版不存在，或節點沒有憑證）
# CrashLoopBackOff：kubectl logs deploy/<vector>-log-projection -n <ns> --previous
```

⚠️ 全新安裝時產生器起不來，Vector Pod 也會一直退出重啟，因為還沒有設定可讀。

#### 8.9.7 `VectorNotStarting`（critical）

某個 Vector pod 起不來，**那個節點的日誌完全沒有收**，不論有沒有開投影。跑著的 Pod 遇到無效設定會保留舊的（§8.9.4），但剛啟動或重啟的 Pod（新節點、OOM、rollout）沒有舊的可用，就會一直退出。

```bash
kubectl logs <vector-pod> -n <ns> -c vector --previous   # 找 Configuration error 與原因
```

常見原因：設定錯誤（剛改過 values 就先回退）、`${VAR}` 引用的變數沒提供（§7.2）、VRL 編譯錯誤（§4.4）、輸出 ConfigMap 還沒有 `vector.yaml`（看 §8.9.6）。

#### 8.9.8 `LogProjectionGeneratorAbsent`（critical）

產生器 Deployment 存在，但連續 15 分鐘沒有可用副本，或指標沒被抓到。這兩種情況下其他 `LogProjection*` 告警都看不見它。

```bash
kubectl get deploy,pod -n <ns> -l app.kubernetes.io/name=<vector>-log-projection
kubectl describe pod -n <ns> -l app.kubernetes.io/name=<vector>-log-projection | grep -A5 "Events:"
# Pending：nodeSelector／taint／quota
# Running 但沒被抓：Service <vector>-log-projection-metrics、ServiceMonitor（Operator 模式）、
#   NetworkPolicy 是否放行 Prometheus 到 9599
```

多叢集時，「沒被抓到」這一半只看 namespace：任一叢集同名 namespace 的產生器有被抓到，其他叢集就不響。
