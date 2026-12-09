---
title: "Platform Log Aggregation Runbook"
tags: [internal, runbook, observability, federation, logs]
audience: [platform-engineer, sre]
version: v2.10.0
lang: zh
---

# Platform Log Aggregation Runbook

\#539 Phase 1。federation-gateway 把 audit log 用 JSON 寫到 stdout
（ADR-020 §稽核日誌與指標）；本 pipeline 把它搬進中央 log store，讓「過去 6h 這
顆 token 碰過什麼」這種 incident query 有得問。

```
federation-gateway (stdout JSON + stderr operational)
    │
    ▼
node DaemonSet (Vector)   ── helm/vector chart
    │  VRL: parse_json on success → log_type=federation_audit
    │       parse_json on fail   → log_type=gateway_operational
    │
    ▼
VictoriaLogs (single pod) ── helm/victorialogs chart
    │
    ▼
Grafana datasource / LogsQL
```

**Hard rule**：producer 永遠不直接 HTTP push 到 log store。gateway →
stdout、delivery → shipper。log-store 掛掉時 federation gateway 不能
被連累。

## 1. Deploy 順序

> ⚠️ **#1018 起 Vector 裝進專屬 `vector` namespace**（PSS privileged
> carve-out：DaemonSet 的 3 個 hostPath 連 PSS baseline 都禁，不能與
> restricted-tier 的 `monitoring` 同住）。既有 monitoring-ns 安裝的遷移
> 步驟見 §1.1。

```sh
# 0) Vector 專屬 namespace（帶 PSS privileged labels；scripts/setup.sh
#    會整包 apply k8s/00-namespaces/，手動裝就單獨 apply 這支）。
kubectl apply -f k8s/00-namespaces/namespace-vector.yaml

# 1) Store first — Vector 啟動時會嘗試握手 sink。victorialogs 續留
#    monitoring；netpol 放行 vector ns 裡帶 Vector pod label 的 pod（ingest）。
#    chart 0.5.0 起預設 auth.mode=enforce：先建每個消費端的 Secret 並在
#    auth.existingSecrets 指名（chart 0.7.0 起；<consumer>: <Secret>），
#    否則 render 失敗（§1.2）。只寫這個 map，不必重寫 auth.consumers；
#    不跑的消費端才要把 auth.consumers 整份照抄、拿掉它。
for c in vector grafana chargeback-aggregator federation-gateway federation-reconciler; do
  kubectl -n monitoring create secret generic "victorialogs-$c" \
    --from-literal=password="$(openssl rand -hex 32)"
done
helm install victorialogs ./helm/victorialogs -n monitoring \
  --set persistence.size=20Gi \
  --set retentionPeriod=30d \
  --set auth.existingSecrets.vector=victorialogs-vector \
  --set auth.existingSecrets.grafana=victorialogs-grafana \
  --set auth.existingSecrets.chargeback-aggregator=victorialogs-chargeback-aggregator \
  --set auth.existingSecrets.federation-gateway=victorialogs-federation-gateway \
  --set auth.existingSecrets.federation-reconciler=victorialogs-federation-reconciler

# 2) Shipper second — 裝進 vector ns；sink host 本來就是 FQDN，跨 ns 不用改。
#    vector 在自己的 namespace，要把 store 側同一個密碼複製一份過來。
kubectl -n monitoring get secret victorialogs-vector -o jsonpath='{.data.password}' \
  | base64 -d | xargs -I{} kubectl -n vector create secret generic victorialogs-vector \
      --from-literal=password={}
helm install vector ./helm/vector -n vector \
  --set victorialogs.host=victorialogs.monitoring.svc \
  --set victorialogs.auth.existingSecret=victorialogs-vector

#    多租戶（logProjection.enabled，需 metrics.enabled）：log-projection 產生器
#    （Deployment <vector>-log-projection）經 Kubernetes API 跨 namespace 讀
#    tenant-api 的 `tenant-api-state` 與 conf.d 的 ConfigMap，不掛載、不複製；
#    設 logProjection.state.namespace 後，chart 在那個 ns 建一個只 `get`
#    該 ConfigMap 的 Role；conf.d 則由 threshold-exporter chart 授權（同一次
#    安裝開它的 logProjectionReader.enabled、設 .namespace 為本 release 的
#    ns），它只對自己的索引與所掛的 ConfigMap 授予 `get`。兩者都綁給產生器
#    自己的 service account（§8.2）。Vector 的 service account 不讀任何 ConfigMap。
#    全新安裝時，產生器第一次寫入前 Vector Pod 會退出重啟，屬預期。
#
#    ⛔ chart 0.10.0（#1288）起 origin split 同時綁「producer 的 namespace」：
#    預設 evidenceChannel.podNamespace=tenant-api、.gatewayNamespace=monitoring。
#    ⚠️ 兩個 producer 若不裝在這兩個 ns，**必須**一併設，否則該分支比對不到、
#    整條流靜下來。兩半的失效可見度不同，升級前先知道你靠的是哪一個：
#      - evidence：有界且大聲。heartbeat 停 → FederationRevocationEvidenceChannelDown
#        在最後一次正常心跳後約 **45-50 分鐘**觸發。推導（免得下次又用猜的）：
#        心跳要老於 1800s lookback 才離開 canary 窗，所以 channel_up 到 +30 分
#        才翻 0，再加最多一個 300s reconcile 週期取到下次評估（＝+30~35 分），
#        然後才開始跑 alert 的 for:15m。⛔ 60s settle **不**延長這條尾巴——
#        它管的是「新心跳多久才可見」，不是「舊心跳多久才消失」，別加進去。
#      - gateway ：**靜默**。FederationAuditPipelineSilent 盯的是 audit-metrics sidecar
#        自己的 counter，那是另一條路徑，Vector 這側斷掉它照樣綠。
#    設成 "" 可停用該分支的綁定（回到 0.9.x 的 label-only 比對）。
#    ⛔ 下面兩個變數請換成你自己的 namespace；範例值僅供示意。
#    （別把 `<...>` 這種佔位符直接貼進命令列——shell 會把 `<` 當重導向。）
TENANT_API_NS=tenant-api-prod
GATEWAY_NS=platform
helm install vector ./helm/vector -n vector \
  --set "evidenceChannel.podNamespace=${TENANT_API_NS}" \
  --set "evidenceChannel.gatewayNamespace=${GATEWAY_NS}"

# 3) Grafana datasource：plugin 用 GF_PLUGINS_PREINSTALL_SYNC 以固定版本自動裝
#    （k8s/03-monitoring/deployment-grafana.yaml 已加好，格式 <plugin id>@<版本>；
#    升版走 Renovate 的 grafana plugins PR，不要手動拿掉版本）；
#    datasource provisioning 已寫進 configmap-grafana.yaml。
kubectl rollout restart -n monitoring deploy/grafana
```

### 1.1 既有部署遷移：Vector monitoring → vector ns（#1018）

**先拆後裝、不雙跑**。兩個硬理由：(a) checkpoint 存 hostPath
`/var/lib/vector`——雙跑會兩個 DaemonSet instance 搶同一 checkpoint dir
＋重複 ingest；(b) chart 的 ClusterRole / ClusterRoleBinding 名稱固定
（`vector`，cluster-scoped）——第二個 release 直接撞 Helm ownership
error 裝不起來。

```sh
# 1) 前置 wiring（都先於搬遷，否則新 Vector 起來就斷線）：
kubectl apply -f k8s/00-namespaces/namespace-vector.yaml       # ns + PSS labels
helm upgrade victorialogs ./helm/victorialogs -n monitoring \
  -f my-values.yaml                                            # 含 auth.existingSecrets；netpol 放行 vector ns 的 Vector
kubectl apply -f k8s/03-monitoring/configmap-prometheus.yaml   # SD 加 vector ns
kubectl rollout restart -n monitoring deploy/prometheus        # 讓 SD 生效

# 2) 搬遷（低峰窗執行）：
helm uninstall vector -n monitoring
helm install vector ./helm/vector -n vector \
  --set victorialogs.host=victorialogs.monitoring.svc \
  <原本的 values/-f overlay 全部帶上>

# 3) 驗證：
kubectl get pods -n vector -l app.kubernetes.io/name=vector -o wide  # 每 node 一顆
#    victorialogs row count 持續成長（§2 的 stats query）；
#    Prometheus targets 頁看得到 vector-metrics（namespace=vector）；
#    （多租戶）da_log_projection_last_success_timestamp_seconds 持續前進。
```

**誠實成本（不假裝零成本）**：uninstall → install 之間有 log 缺口
（秒～分鐘級，取決於 image pull）。缺口的實際遺失量通常近零——
checkpoint 在 hostPath 上跨 install 存活，新 DaemonSet 從斷點續讀
`/var/log/pods`；真正丟的是「缺口期間被 kubelet rotate 掉的檔案尾巴」
（高流量 node 才會發生）。接受不了就排低峰窗；**不要**用雙跑來消缺口
（見上方兩個硬理由）。舊 ns 殘留檢查：`helm list -n monitoring` 不應
再有 vector；`kubectl get all -n monitoring -l app.kubernetes.io/name=vector`
應為空。

驗 datasource 載入完成：

```sh
kubectl logs -n monitoring deploy/grafana | grep -i 'victoriametrics-logs-datasource'
# 期待看到 "Plugin successfully installed" 且 version= 是 deployment 釘的版本；
# CrashLoopBackOff 通常是 Grafana 連不上 grafana.com 抓 plugin（sync 安裝失敗
# Grafana 就不啟動）—— air-gapped cluster 必須 pre-bake 一個含同版本 plugin
# 的 image，把 GF_PLUGINS_PREINSTALL_SYNC 拿掉。
```

### 1.2 消費端認證：vmauth（#1295）

chart 0.4.0 起（0.5.0 起預設 enforce），VictoriaLogs 只監聽 pod 內的 loopback，Service 的 :9428
由 vmauth sidecar 接手，依 `auth.consumers` 把每個消費端限制在自己的路徑：
`vector` 只能 `/insert`，Grafana、chargeback、federation-gateway、
federation-reconciler 只能 `/select`。威脅模型：任何能直接 `POST /insert` 的
人都能寫入任意 `log_type`，包括 ADR-028 用來偵測 un-revoke 的證據列。

**模式**

| `auth.mode` | 沒帶帳密的請求 | 用途 |
|---|---|---|
| `enforce`（chart 0.5.0 起為預設） | 只有 `/health`、`/ping`、`/metrics` | 正式狀態 |
| `observe` | 所有路徑照常通過 | 遷移期：逐一接上消費端，期間不斷線。⚠️ 不是安全邊界 |

⛔ 預設是 enforce，所以沒有替每個消費端指定 Secret 時，chart **拒絕
render**，錯誤訊息會一次列出缺 Secret 的消費端。不跑的消費端請從
`auth.consumers` 移除。

⚠️ **render 只檢查 store 這一側**：它看得到 `auth.existingSecrets`
有沒有填，看不到消費端那一側有沒有帶帳密。store 側都指名了、而某個消費端
沒接上，render 照樣通過，該消費端從此收到 401。對 Vector 這代表資料**當下
遺失**：elasticsearch sink 遇到 4xx 不重試，整批丟掉（下面「注意」）。所以
切到 enforce 之前，一定要先做步驟 2 的確認。

- **新裝**：先做步驟 1 的 Secret，store 與消費端兩側都指名，裝好後照步驟 2
  確認每個消費端都有帶帳密進來。
- **從 0.4.0（預設 observe）升級**：在 values 明寫 `auth.mode: observe` 再
  升級，照步驟 1–2 接上並確認，最後拿掉這個覆寫，回到預設 enforce。
  - 一個 Secret 都沒指名就升級：render 失敗、升級中止。
  - 已照 0.4.0 的步驟 1 在 store 側指名了 Secret：那是寫在
    `auth.consumers[].existingSecret`，0.7.0 起 render 會失敗並指出要搬去
    `auth.existingSecrets.<消費端>`。搬過去之後 render 會**通過並直接進
    enforce**，沒接上的消費端立刻 401。
  - 用 `helm upgrade --reuse-values` 升到 0.6.0 以上會 render 失敗：
    上一版的 values 帶著已移除的 `networkPolicy.allowedPodSelectors`／
    `allowedNamespaces`，0.7.0 以上還會帶著 `auth.consumers[].existingSecret`。
    改用 `--reset-then-reuse-values`（Helm ≥3.14）或明寫的 values 檔：
    Secret 搬到 `auth.existingSecrets`，`auth.consumers` 不重寫就不必補
    `from`。

**遷移步驟**

1. 每個消費端在 VictoriaLogs 的 namespace 建一個 Secret（key `password`），
   填進 `auth.existingSecrets.<consumer>`。chart 不產生密碼：`helm template`
   與 Argo CD 底下產生的值每次渲染都會變。消費端那一側用同一個密碼，建在它
   自己的 namespace。
   ⛔ 密碼只用十六進位、不帶換行：
   `kubectl create secret generic <name> --from-literal=password="$(openssl rand -hex 32)"`。
   vmauth 先把密碼以原文代入設定再解析：含 `"` 會讓 vmauth 起不來（整個
   store 停擺）、`\t` 這類跳脫會被悄悄改寫、`--from-file` 常見的結尾換行
   會變成密碼的一部分。
   ⚠️ Secret 名稱填錯，連 observe 也會停擺：容器起不來
   （CreateContainerConfigError），而 Recreate 策略已先刪掉舊 pod。
   因此 `helm upgrade` 在這個 release 的 Deployment 已存在時，會先查每個
   指名的 Secret：不存在、或沒有非空的 `password` key，就拒絕升級並列出
   全部。`helm template`、client 端 dry-run 與 Argo CD 查不到叢集，不做這項
   檢查；首次安裝也不做（沒有舊 pod 可丟，新 pod 起不來會直接看到）。
   ⚠️ 這項檢查要讀 Secret：部署身分沒有這個 namespace 的 `get secrets`
   （例如 `HELM_DRIVER=configmap` 配上不含 Secret 的 Role），每次升級都會以
   `forbidden` 失敗。這種部署者設 `auth.checkSecretsOnUpgrade: false`，
   升級前自己確認 Secret 都在。

   消費端那一側（使用者名稱就是 `auth.consumers[].name`；消費端與
   VictoriaLogs 同在 `monitoring` 時，兩側可以指向同一個 Secret）：

   | 消費端 | 設定 | 密碼怎麼進去 | 換密碼後 |
   |---|---|---|---|
   | `vector` | vector chart `victorialogs.auth.existingSecret` | env，代入兩種寫入 sink 的 basic auth | rollout restart DaemonSet |
   | `grafana` | Secret `victorialogs-grafana`（`k8s/03-monitoring/deployment-grafana.yaml`） | env，datasource provisioning 以 `${VICTORIALOGS_PASSWORD}` 讀入 | rollout restart Deployment |
   | `chargeback-aggregator` | chart `victorialogs.auth.existingSecret` | env，每次 Job 啟動讀入 | 下一次 Job 自動生效 |
   | `federation-gateway` | chart `victorialogs.auth.existingSecret`（只在 `mode: victorialogs`） | 掛成檔案，Lua 依 `revokedSet.reloadIntervalSeconds` 重讀 | 不用重啟（kubelet 同步 Secret 後下一個重讀週期） |
   | `federation-reconciler` | chart `victorialogs.auth.existingSecret` | env | rollout restart Deployment |

   ⚠️ reconciler 的程式在 da-tools 映像裡，不在 chart 裡：映像早於帶有 #1295
   的版本時，它會忽略這組 env、繼續不帶帳密查詢。切 enforce 前要確認
   `image.tag` 已升到該版本。
   各 chart 的 `victorialogs.auth.username` 預設就是登錄裡的名稱；
   `tests/shared/test_victorialogs_consumers.py` 要求登錄與五個消費端一一
   對應，並逐一追蹤密碼從 Secret 到使用它的設定：chargeback 與 reconciler
   實際發出請求、讀到送出的 header；Vector、gateway、Grafana 是靜態比對。
   gateway 在 runtime 真的帶上帳密，由 federation E2E 對 enforce 的 vmauth
   驗證（VL1／VL7）；Grafana 的 plugin 是否送出 basic auth 沒有自動驗證。
2. 在 `observe` 下確認每個消費端都已用帳密進來：

   ```bash
   kubectl -n monitoring port-forward deploy/victorialogs 8426:8426 &
   curl -s localhost:8426/metrics | grep '^vmauth_user_request_backend_requests_total'
   # 每個 consumer 都要大於 0 且持續增加：這個計數只算真的轉到 VictoriaLogs 的
   # 請求。⛔ 不要看 vmauth_user_requests_total：它在 vmauth 啟動時就以 0 出現，
   # 而且連路徑不符被擋下（400）的請求也算。
   ```

   ⚠️ `vmauth_unauthorized_user_requests_total` 永遠不會歸零（probe 與
   Prometheus 抓取也算在內），不能拿來判斷。要找沒接上的呼叫端，比對
   VictoriaLogs 自己的分路徑計數與上面的總和：

   ```bash
   kubectl -n monitoring port-forward deploy/victorialogs 9428:9428 &
   curl -s localhost:9428/metrics | grep -E '^vl_http_requests_total\{path="/(insert|select)/'
   ```

3. 拿掉 `auth.mode: observe` 覆寫（回到預設 enforce）。沒帶帳密、或帳密錯誤
   的請求會收到 401；帳密對但路徑不在允許範圍的，收到 400。

**注意**：

- observe 下帳密**錯誤**的請求會落到「未認證」那一支、照樣通過，切
  enforce 才會被拒。
- **輪替密碼不會自動生效**：密碼以 env 在容器啟動時讀入，換 Secret 後要
  `kubectl rollout restart deploy/victorialogs`（Recreate 策略，會短暫斷線），
  並同步更新消費端那份（各消費端何時生效見步驟 1 的表）。enforce 下兩側
  換密碼之間的空窗，該消費端會收到 401。
- vmauth 的內部 port（`auth.internalPort`）不經認證提供 `/debug/pprof`、
  `/flags`；只靠 NetworkPolicy 只放行 Service port 擋住，`networkPolicy` 要
  保持開啟。
- 打 :9428 的請求在 enforce 下都要帶帳密。本 runbook 的查詢指令改成 exec 進
  pod、經 vmauth 容器打 loopback 上的 VictoriaLogs 本體（`127.0.0.1:9429`），
  不需帳密（見 §2）。
- **federation-gateway 的憑證讀取**：每個 Envoy worker 各自快取，讀取失敗時
  **沿用上一次讀到的值**。只有從未讀到過的 worker 會回 503（`federation:
  log store credential unavailable`），不轉送沒帶帳密的請求；gateway log 有
  `log-store credential unreadable`。換了 Secret 之後的生效時間由三段組成：
  kubelet 把 Secret 同步進掛載（sync 週期加上快取，約一到兩分鐘）、每個
  worker 的重讀時間閘（`revokedSet.reloadIntervalSeconds`），以及該 worker
  收到下一個查詢（重讀只在請求進來時觸發）。低流量時會晚於前兩段之和。
- 消費端拿到 401 時各自的症狀：
  - **Vector**：寫入 store 的 sink 是 elasticsearch sink，遇到 4xx 不重試，
    整批事件當下丟掉（Vector log：`Not retriable; dropping the request`），
    計入 `vector_component_discarded_events_total{intentional="false"}`。
    buffer 是空的，所以 `VectorBufferEventsDropped` **不會**響；會響的是
    `VectorStoreSinkDroppingEvents`（critical，沒有等待時間，只被拒一批也會
    響，最後一次丟失後約 10 分鐘自行解除）。判斷方式：計數器現值與 10 分鐘
    以前（往回看一小時）最後一次看到的值不同——涵蓋 Vector 重啟後又丟、
    Prometheus 看不到 Vector 期間丟的。這個計數器在第一次丟資料時才出現且
    已非零，所以「之前沒有值」也算，前提是 Prometheus 之前有在抓這個 Vector
    （`up`）：Prometheus 沒有歷史（新裝、或像 `k8s/03-monitoring` 那樣用
    emptyDir 重啟）不會對舊的丟失重響。盲點（單次丟失、之後沒再丟才算）：
    Prometheus 第一次抓到這個 Vector 之前就丟的、藏在超過一小時中斷裡的、
    以及 Vector 原地重啟後丟的數量剛好等於重啟前計數器的值（例如 1 → 重啟
    → 1，低流量的 sink 最可能）。評估這條規則的 Prometheus 必須
    同時有該 Vector target 的 `up`：只轉送 `vector_*` 的 federation 或
    remote-write 會讓「之前沒有值」那一段永遠不成立。
    additionalSinks 裡寫入其他 VictoriaLogs 的 sink 命名成 `victorialogs_<x>`
    才在監看範圍內。稍晚
    `FederationRevocationEvidenceChannelDown` 也會響：tenant-api 的心跳寫不進
    store，reconciler 讀不到（前提是 reconciler 有部署、且自己帶了帳密）。
  - **reconciler**：觸發 `FederationRevocationReconcileStale`。
  - **chargeback**：Job 以 exit 1 結束。
  - **Grafana**：查詢顯示錯誤。

## 2. Smoke-test LogsQL（#539 §4 AC5）

從 Grafana **Explore → VictoriaLogs** 跑這幾條。每條都應該有結果；
0 結果代表 pipeline 中間斷掉，往下看 §4 troubleshooting。

| 用途 | LogsQL |
|---|---|
| 「現在有 log 進來」 | `*` |
| 「每個 tenant 的 audit 量」 | `log_type:federation_audit \| stats by (tenant_id) count()` |
| 「過去 6h 5xx 是誰」 | `log_type:federation_audit AND status:~"5.."` （時間範圍：6h） |
| 「JWT 拒絕的攻擊掃描」 | `log_type:federation_audit AND status:401 \| stats by (token_id) count()` |
| 「Envoy 操作層異常」 | `log_type:gateway_operational AND ("error" OR "warning")` |

**注意**：JWT-fail request 在 audit JSON 裡 **沒有 tenant_id**（jwt_authn
在 claim injection 之前就拒了），所以 `stats by (tenant_id)` 不會把它
們算進去。要找它們改用 `token_id` 或 `path`。

從 CLI 跑同樣的 query：

```sh
# 經 vmauth 容器（帶 busybox wget）打 pod 內 loopback 上的 VictoriaLogs 本體
# （127.0.0.1:<auth.backendPort>，預設 9429）：不經 vmauth、不需帳密，能 exec
# 進 pod 才碰得到。victorialogs 容器的映像沒有 shell 也沒有 wget。
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/select/logsql/query?query=log_type:federation_audit&limit=10'
```

## 3. Stream-field schema（#539 §3 load-bearing table）

VictoriaLogs 把 fields 分兩類：**stream fields**（定義 logical stream，
基數爆炸會炸索引）vs **data fields**（per-line、可查、不入 stream
index）。本 pipeline 的選擇凍結在 `helm/vector/values.yaml` 的
`streamFields`：

| field | 類 | 為什麼 |
|---|---|---|
| `app` | stream | container_name，bounded |
| `k8s_namespace` | stream | bounded |
| `log_type` | stream | 5 值（`federation_audit` / `gateway_operational` / `prometheus_query_log` / `suspicious_audit` / `federation_evidence`）——完整定義與租戶可見性見 [log-visibility-2tier-catalogue.md §Tier-1](log-visibility-2tier-catalogue.md) |
| `tenant_id` | stream | bounded（百量級 MVP） |
| `status` | stream | enum，~7 個 HTTP code |
| `pod_name` | **data** | HPA churn 會炸 stream index |
| `token_id` | data | 高基數、短命 |
| `query` (PromQL) | data | 每個 request 都不同 |
| `path` / `method` / `ts` / `duration_ms` | data | per-request payload |

**改 `streamFields` 是破壞性變更**：已 ingest 的資料的 stream 樹會
被切，需要 re-index。改之前先評估保留 vs 重灌。

## 4. Troubleshooting

### 4.1 「Grafana 查不到 log」

```sh
# a) Vector 在每個 node 都跑？（#1018 起 Vector 在專屬 vector ns）
kubectl get pods -n vector -l app.kubernetes.io/name=vector -o wide

# b) Vector 有沒有看到 gateway 的 pod？
kubectl logs -n vector -l app.kubernetes.io/name=vector --tail=50 \
  | grep -i 'federation-gateway\|added file\|matched'

# c) Vector → VictoriaLogs 連得到嗎？
#    （查法同 §2：經 vmauth 容器打 loopback 上的本體）
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/metrics' | grep -E 'vl_(rows_ingested|free_disk)'
```

### 4.2 「VictoriaLogs pod 起不來」

```sh
# 99% 是 PVC 沒 bind。
kubectl get pvc -n monitoring victorialogs-data
kubectl describe pvc -n monitoring victorialogs-data
```

storageClass 不對 → `--set persistence.storageClass=<your-class>` 重裝。
測試環境可以 `--set persistence.enabled=false`（資料隨 pod 蒸發，
NOTES.txt 會印警告）。

### 4.3 「Vector pod 在 read 失敗」

`kubernetes_logs` 讀 `/var/log/pods/...` 需要能讀 root-owned file。
本 chart 預設 `runAsUser: 0` + `DAC_READ_SEARCH` cap（其他 cap 全掉）。
平台拓樸已內建解法：**Vector 裝在專屬 `vector` ns，該 ns 是 #1018 PSS
enforce=privileged carve-out**（見 `k8s/00-namespaces/namespace-vector.yaml`
與 `docs/internal/pss-enforcement-runbook.md`）——root + hostPath 在這裡
是設計內。若你的環境另有 admission 政策仍擋 root：

- 切到 `--set containerSecurityContext.runAsUser=472` 並讓 host 把
  `/var/log/pods` group-readable，或
- 換 image 到與 `helm/vector/values.yaml` 的 `image.tag` **同版本**的
  `-distroless-static` 變體（例如 tag 是 `X.Y.Z-distroless-libc` 就用
  `X.Y.Z-distroless-static`；有 `nobody` user），同上需 host 端配合。
  ⚠️ 只換 image 不會換 UID：chart 預設的 `containerSecurityContext.runAsUser: 0`
  會蓋過 image 的 `USER`，要一併把 `runAsUser` 設成該 image `nobody` 的 UID，
  否則 Vector 仍以 root + `DAC_READ_SEARCH` 跑。
  ⚠️ 該 chart 的 `image.digest` 是權威值，只改 `image.tag` 不會換 image——
  要一併設成新 tag 的 digest。不要清空它：清空後只以 tag 拉 image，失去
  digest pin（§7.6 T5）。不要照抄舊文件裡寫死的版本號，那會把 Vector 降版。

### 4.4 升 Vector 版本時的 VRL 編譯爆炸

Vector ≥ 0.55 把 `unnecessary error coalescing operation` 從 warning
升成編譯錯，pod 直接 crashloop（首跑 #539 smoke-test 中招）。VRL
的 infallible 運算（例如 `merge(object!, object!, deep:true)`、
`to_string(string)`）後面**不要**接 `??` fallback —— 編譯器會說
「this expression can't fail」。升版前先 `helm template vector
./helm/vector | yq '... | .data."vector.yaml"' | vector validate
--config-yaml /dev/stdin` 本地驗一次。

### 4.5 Vector `data_dir` vs `readOnlyRootFilesystem`

Vector 預設 `data_dir: /var/lib/vector`（容器 root 下）；本 chart 開
`containerSecurityContext.readOnlyRootFilesystem: true`，兩者直接撞
「Could not create subdirectory ... Read-only file system」。所以
configmap.yaml 顯式設 `data_dir: /vector-data-dir`，對齊 daemonset.yaml
hostPath 掛載點。**改掛載路徑時兩處要同步**，否則 pod 起不來。

## 5. Capacity / Retention

預設 `retentionPeriod=30d` + `persistence.size=10Gi`，依 federation
audit 預估流量（~50 RPS × 1KB/line × 30d ≈ 130GB）**不夠長期跑**——
應該按環境調整 size。Re-estimate 規則：

```
size ≈ (audit_RPS × 1 KB × retention_seconds × 1.3 overhead) / compression_ratio
```

VictoriaLogs 平均壓縮比 ~10x，所以實務上 130GB raw ≈ 13GB on disk。
保守起見 `size = 30 GiB` 給 30d。

\#552 chargeback query log 進來時（consumer #2）流量會翻倍以上，
那時要重新估。

## 6. Phase 2 — chargeback（#552 consumer #2）

Phase 2 的啟用步驟 / tenant attribution / failure modes / capacity 等內容單獨拆給 [`chargeback-aggregator-runbook.md`](chargeback-aggregator-runbook.md) —— 上線 chargeback 時看那一份就好，本 runbook 保留 Phase 1 + Phase 3 的 cross-cutting 內容。

重點摘要：
- Prometheus `query_log_file: /dev/stderr`（k8s/03-monitoring/configmap-prometheus.yaml）→ Vector `additionalSources[0]` tail prometheus pod → VictoriaLogs `log_type=prometheus_query_log` stream → daily 02:00 UTC CronJob 算 per-tenant CSV
- `tenant` label（不是 `tenant_id`）—— federation-proxy 注入的就是 `tenant`
- 平台自身 rule / alert eval 帶 `ruleGroup` field、VRL 強制砍 tenant，bucket 成 `tenant=platform`（不可計費）
- `exec_time_s` 單位是秒（不是 ms）

## 7. Phase 3 — SIEM fan-out（compliance branch）

VictoriaLogs 跟 Loki 一樣**不是 tamper-evident / WORM**。strict
compliance（legal hold, immutable retention）來了，**不要**換掉
VictoriaLogs —— 在 `helm/vector` values 的 `additionalSinks` 加一條
sink 指向 SIEM 就好，pipeline 上游不變（Phase 2 加的 `prometheus_query_log`
stream 也跟著一起 fan-out，不需要二次配線）。

### 7.1 啟用步驟

> Smoke-test fixture（mock-siem + Vector values overlay）見 [`docs/internal/examples/log-aggregation-smoketest/`](examples/log-aggregation-smoketest/) —— 不在 prod cluster 跑，但本機 kind 重現紅隊 T2-2 / §2 isolation 走它。

```sh
# Splunk HEC 範例（其他 SIEM 改 sink type 與 endpoint 即可）
helm upgrade vector ./helm/vector -n vector --reuse-values \
  -f - <<EOF
additionalSinks:
  - name: splunk_compliance
    type: splunk_hec_logs
    # ⛔ 兩條都要（ADR-028 / #1234）：demux＝gateway 面，
    # federation_evidence＝聯邦 token 撤銷 audit trail。只寫 [demux]
    # 的 SIEM 收不到任何撤銷紀錄——而 SIEM 正是 ADR-028 指定的
    # chain-of-custody 承載者，漏掉它等於這條 fan-out 白做。
    inputs: [demux, federation_evidence]
    endpoint: https://splunk.example.com:8088
    default_token: \${SPLUNK_TOKEN}  # 由下方 extraEnv 提供
    _buffer_when_full: drop_newest   # 鐵則：不可設 block
    _buffer_max_events: 10000
extraEnv:
  - name: SPLUNK_TOKEN
    valueFrom: {secretKeyRef: {name: splunk-hec, key: token}}
EOF
```

驗 fan-out 兩條都收到：

```sh
# 看 VictoriaLogs（既有 query 一樣；經 vmauth 容器打 loopback 上的本體，見 §2）
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/select/logsql/query?query=*&limit=1'

# 看 SIEM 端是否到貨（依 SIEM 操作；若是 mock HTTP 就 kubectl logs）
```

驗 back-pressure isolation（SIEM 掛了 VictoriaLogs 不能被連累）：

```sh
# 模擬 SIEM 不可達：把 endpoint 改成擋住的 IP，或 scale SIEM 到 0
helm upgrade vector ./helm/vector -n vector --reuse-values \
  --set 'additionalSinks[0].endpoint=https://10.0.0.1:8088'  # blackhole
sleep 60
# 期望：vector pod 仍 Running、VictoriaLogs 仍持續收 row。
# Vector internal_metrics 會記 dropped-events 對應指標（精確 metric
# 名稱依 Vector 版本不同，0.55 之後是 `buffer_*_events_total` 系列；
# 從 :9598/metrics 撈；metrics.enabled 自 chart 0.11.0 起預設 on）。
kubectl get pod -n vector -l app.kubernetes.io/name=vector  # Running
```

### 7.2 鐵則 + 失敗模式

| 規則 | 為什麼 |
|---|---|
| `_buffer_when_full: drop_newest`（預設） | SIEM 慢/掛時，新事件對該 sink **被丟**，但 VictoriaLogs **絕不**被 back-pressure（#539 §2）。chart 自動 inject 這個 buffer block 除非 entry 自己有 `buffer:` |
| **絕對不要** `_buffer_when_full: block` 在 fan-out sink | block 會 back-pressure 上游，VictoriaLogs 也卡。**只有**當 SIEM 是 system of record（compliance-only mode、VictoriaLogs disabled）才合理 |
| `inputs: [demux, federation_evidence]` 不要寫 `[kubernetes_logs]`，也不要只寫 `[demux]` | demux 是 VRL-tagged stream（有 `log_type`/`tenant_id`），raw 是 Envoy 原始行 —— compliance 通常要前者。⛔ 但 chart 有**兩條** VRL-tagged stream：`federation_evidence`（ADR-028 / #1234）走獨立 pre-demux 分支，載的是 federation token 撤銷的 audit trail。只寫 `[demux]` 的 SIEM **整條撤銷 chain-of-custody 都收不到**，而 SIEM 正是 ADR-028 指定的 tamper-evident 承載者 |
| `${VAR}` 引用的變數一定要接好（`extraEnv` / `extraEnvFrom`） | Vector 0.57.0 預設**不**展開設定檔裡的環境變數：`${VAR}` 會原樣當成 token 送出、不報錯。chart 在 vector container 設了 `VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION=true` 才會展開（理由見 `helm/vector/templates/daemonset.yaml`）。代價：引用了卻沒提供的變數會讓設定載入失敗、pod 起不來；替換是解析前的文字替換，值含 `"` 會跳出所在字串、含換行會被拒；字串裡的裸 `$NAME` 也會被換，字面 `$` 要寫 `$$`。細節見 [`helm/vector/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/vector/README.md) |
| 不要叫 `name: victorialogs` | 跟內建 primary sink 撞名 → helm lint 抓得到（duplicate YAML key），fail-loud |

### 7.3 「Compliance 的責任落在哪」

加 SIEM fan-out **不會**把 VictoriaLogs 變 tamper-evident —— 平台這
端的責任就是把同一份 demuxed stream **餵給** SIEM；以下三件事**完全
在 SIEM 端**：

| 屬性 | VictoriaLogs | SIEM |
|---|---|---|
| Tamper-evidence（hash chain / signed ts） | ❌ | ✅（Splunk / Sumo / Elastic + immutable storage） |
| Legal hold（operator 用 kubectl 也無法刪） | ❌（`wget DELETE` 砍得掉） | ✅（SIEM RBAC + retention policy） |
| Immutable retention window | ❌（`-retentionPeriod` operator 設） | ✅（compliance 規範） |

SIEM owner（通常是 SecOps 團隊）扛 chain-of-custody；平台只負責
delivery 不漏 row（buffer.events_dropped metric 是該被告警的）。

### 7.3.1 §2 vs compliance — 真實 trade-off（#566 T3-1）

§2 hard rule（`drop_newest`，SIEM 掛時丟新事件 / 不阻 VictoriaLogs）
跟 compliance（**不可漏任何 row**）**根本衝突**。SIEM down window 內
時機性 attacker 動手，VictoriaLogs 仍有 row 但 SIEM 沒收到 → SIEM
端的 forensic timeline 真空、operator 砍 VictoriaLogs row 後沒
evidence chain。

三條設計路徑、各自的取捨：

| 模式 | `_buffer_type` | `_buffer_when_full` | 取捨 |
|---|---|---|---|
| **availability-first（預設）** | `memory` | `drop_newest` | SIEM 掛 → 丟 row 不阻流。VictoriaLogs 仍正常。**Vector pod 重啟也丟 in-memory buffer 的 row**（X-3 timeline gap） |
| **compliance-degraded（多數合規場景）** | `disk` | `drop_newest` | SIEM 掛 → 寫 disk buffer。pod 重啟不丟（hostPath 持久）→ SIEM 恢復後 drain。max_size 滿才開始 drop。**§2 仍守**（VictoriaLogs 不被影響） |
| **compliance-strict（SIEM 是 SoR）** | `disk` | `block`（自帶 `buffer:` block override 才能設） | SIEM 掛 → Vector 整個 back-pressure，VictoriaLogs 也卡。**§2 被打破**，但只在 VictoriaLogs *沒部署*的 compliance-only 拓樸下合理（log primary path 走 SIEM、不需要 VictoriaLogs） |

**chart 預設走 availability-first**（同 Phase 3 行為）。compliance 客戶
進來時：第一步切 `_buffer_type: disk`（X-3 修了 OOM-kill timeline 洞），
看 disk buffer 容量夠不夠 cover 該客戶 SLA-定義的 SIEM downtime
window。第二步才考慮 strict mode（disable VictoriaLogs）—— 那是
產品定位變更等級。

### 7.4 Failure modes

| 症狀 | 原因 | 救法 |
|---|---|---|
| Vector pod CrashLoop after adding additionalSinks | sink type 拼錯 / 必填欄位漏（splunk_hec_logs 漏 default_token 等） | `kubectl logs vector-XXX`；Vector 啟動時印 config validation error；改 values 後 `helm upgrade` |
| VictoriaLogs 突然慢下來 | 不小心把 fan-out sink 設 `block` | `helm get values vector -n vector` 查 `_buffer_when_full`；改回 `drop_newest` |
| SIEM 端只收到 raw Envoy 行不是 JSON | `inputs:` 設成 `[kubernetes_logs]` 而非 `[demux, federation_evidence]` | 改 inputs，`helm upgrade` |
| SIEM 收得到 gateway audit，但**完全沒有** federation token 撤銷紀錄 | `inputs:` 只寫了 `[demux]`，漏掉 `federation_evidence`（ADR-028 / #1234 新增的第二條 VRL-tagged stream） | 改成 `inputs: [demux, federation_evidence]`，`helm upgrade`。⚠️ 這是**靜默**失效：VictoriaLogs 那邊照常有資料，只有 SIEM 缺，靠人工比對才看得出來 |
| dropped-events metric 一直爆高 | SIEM 處理慢於進入速度 | 調大 `_buffer_max_events`；或 SIEM 端擴容 |

#### 7.4.1 `VectorBufferEventsDropped`（warning，SIEM-bound row 正在無聲丟失）

告警讀 `rate(vector_buffer_discarded_events_total[5m]) > 0`，`for: 5m`。
`drop_newest` 是 §2 強制的 fan-out 預設，所以**丟 row 是設計行為、不是故障**——
這條告警要回答的是「丟到什麼程度該處理」。

⚠️ **先確認它有沒有可能開火**：這條依賴 Vector 自身 telemetry（`metrics.enabled`，
`helm/vector/values.yaml`）。chart 0.11.0 起預設 **on**（[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)；
之前預設 off）；但若部署明確設了 `metrics.enabled: false`，`vector_*` 連
series 都不存在，告警**恆不開火**，看起來跟「沒有丟 row」完全一樣。
`helm get values vector -n vector --all | grep -A2 '^metrics:'` 先驗這件事（加 `--all`
才看得到預設值，不加只列使用者覆寫）。
開著之後 Prometheus 還要連得到 Vector 的 9598：repo 的 `allow-prometheus-egress`
（`k8s/03-monitoring/network-policies.yaml`）已放行 9598 與 9599（[#1291](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1291)）；
自帶 Prometheus NetworkPolicy 的叢集要比照放行，否則一樣零 series。
`up{job="vector-metrics"} == 1` 才代表 scrape 真的接上：值是 0 表示 target 找到了但抓不到
（netpol 擋住也是這樣），完全沒有 series 表示 target 根本沒被發現（Service 沒渲染或 label 不對）。
`platform-components` 走 `role: endpointslice`，每個 Vector pod 各是一個 target、帶 `pod` label
（[#3483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3483)），所以每個節點丟的 row 都看得到；告警依 sink 聚合，N 個 pod 只發一則。

處置：

1. **哪個 sink 在丟** —— 告警的 `component_id` label 就是 Vector sink id。
   `_buffer_*` 是 chart 專屬 knob（不是 Vector 原生 sink key），所以要查
   `helm get values vector -n vector`，不是讀 rendered Vector config。
2. **判斷是持續落後還是突發** —— 持續 = 下游吞吐不足；突發尖峰 = buffer 太小。
   兩者救法不同，別一律調大 buffer。
3. **下游太慢** → SIEM 端擴容；或依 §7.3.1 的取捨表把 `_buffer_type` 切
   `disk`（pod 重啟不丟、SIEM 恢復後 drain），這是多數合規場景的落點。
4. **上游突發** → 調大 `_buffer_max_events`（預設值見 §7.3 的 values 區塊）。
5. ⛔ **不要為了「不丟」直接切 `_buffer_when_full: block`** —— 那會讓 SIEM 故障
   反壓整條管線、連 VictoriaLogs 一起卡，違反 §2 鐵則。只有在
   compliance-strict（VictoriaLogs 根本不部署、SIEM 是唯一 SoR）拓樸下才成立，
   屬產品定位變更等級的決定。

**這條丟的是 SIEM-bound 副本，不是 VictoriaLogs 主路徑**——查 VictoriaLogs 仍看得到
完整 row（§2 的保證）。要判斷 SIEM 缺了哪些，用 §7.4 表格最後兩列的方式比對兩端。

## 7.5 Egress / tamper hardening（#566 batch D）

紅隊 T4-1/T4-2（惡意 `additionalSinks` 把 audit row 外洩）+ T3-2/T3-3
（`kubectl edit cm` 篡改 VRL / aggregator script 無 Git 軌跡）是
**兩條不同攻擊路徑**，要兩種不同防線。

### 7.5.1 GitOps 路徑：egress allowlist gate（已實作）

`scripts/tools/lint/check_log_egress_policy.py`（`make lint-egress`）在
**PR / pre-deploy 階段**渲染 log-aggregation charts，擋三件事：

1. `additionalSinks[].{endpoints,uri}` 的 host 不在 allowlist
2. 覆寫 `VECTOR_*` 保留 env（非 downward-API fieldRef 形式）
3. sensitive-named env（`*TOKEN*`/`*KEY*`/`*SECRET*`…）用字面 `value:`
   而非 `valueFrom.secretKeyRef`

```sh
# 對 committed env-values 跑（CI 已在 Python Tests job 跑同邏輯的 pytest）
make lint-egress ARGS="--values helm/values-prod-vector.yaml --allow-host splunk.example.com"
```

政策也以 illustrative rego 鏡像在 `policies/examples/log-egress.rego`
（repo 路徑、不入 mkdocs 站台；同其他 rego examples），core rules 寫成解耦形式 —— 未來真要上
**OPA Gatekeeper runtime admission** 時只需薄 wrapper 接 `AdmissionReview`，
規則不必重寫。

### 7.5.2 Runtime 路徑：GitOps-only write boundary（production checklist）

egress gate **只擋 GitOps PR 路徑**。有 `kubectl` / `helm --set` 權限的
operator 直接改叢集，gate 不會被觸發。Production 真正的防線是 RBAC +
GitOps self-heal，**不在 chart 內、是部署叢集的責任**：

| 控制 | 做法 | 效果 |
|---|---|---|
| **人類無寫權** | Production 的人類 RoleBinding **不得**有 `update`/`patch`/`delete` on `deployments`/`configmaps`/`secrets`；只有 ArgoCD / Flux 的 ServiceAccount 能寫 cluster | 直接 `kubectl edit cm` 改 VRL → 被 RBAC 拒（T3-2/3-3 真正 fix） |
| **GitOps self-heal** | 把平台自身的 Helm release 也納入 ArgoCD `selfHeal: true` / Flux `interval` 自動同步（**注意**：目前 `gitops-deployment.md` 的 GitOps scope 只到 `conf.d/` 租戶配置，**尚未**涵蓋平台 Helm chart —— 要擴 scope） | 即使有人手動篡改 ConfigMap，GitOps controller 數分鐘內覆寫回 Git 版本，把 window-of-compromise 壓到 sync interval |

> ⚠️ kind reference cluster 裡大家都 cluster-admin，上述 RBAC 邊界是
> **production 部署 checklist**，不在 demo 環境 enforce。但這是把 T3
> 從「偵測」升級到「預防 + 自癒」的唯一正解 —— 比自建 drift-detector
> CronJob 更省、更可靠（借力既有 GitOps controller，不增元件）。

## 7.6 殘餘風險 / 未強化項（deferred — 追蹤於 #566）

紅隊 9 項已交付 5 項 + X-2 schema seam（見 §7.3.1 / §7.5）。以下 4 項
為**已知、被接受、暫不強化**的殘餘攻擊面 —— 依「不超前需求建設」原則，
待 compliance 客戶 / 威脅模型需求浮現再 pick off。incident triage 時要
知道這條邊界**目前不被偵測 / 不被擋**：

| # | 殘餘風險 | 目前邊界 |
|---|---|---|
| **T2-3** | Vector DaemonSet 以 root + `DAC_READ_SEARCH` 讀整個 node 的 `/var/log/pods` —— 被 RCE 後可讀同 node 上**所有** pod stdout，非僅 gateway | 未縮限;預設 `runAsUser: 0`，裝在 #1018 PSS privileged carve-out 的 `vector` ns，root + hostPath 是設計內。縮限的兩條路見 §4.3：改非 root UID，或換成與 `image.tag` 同版本的 `-distroless-static` 變體並把 `containerSecurityContext.runAsUser` 設成其 `nobody` UID（只換 image 仍以 root 跑）;兩條都要 host 端把 `/var/log/pods` 設成 group-readable，換 image 時 `image.digest` 要一併設成新 tag 的 digest |
| **T3-2/3** | `kubectl edit cm` 篡改 chargeback script / Vector VRL（改演算法 under-bill、改路由）**不留 GitOps commit trace** | §7.5.2 的 RBAC + GitOps self-heal 是正解;但在該邊界**未 enforce** 的環境（kind demo、或 GitOps scope 尚未涵蓋平台 Helm chart 者）**無 in-cluster drift detector** —— 疑似竄改須手動 diff live ConfigMap vs chart baseline |
| **X-2** | 被 RCE 的 Vector 可偽造與真實**無異**的 audit row（timestamp / tenant_id / query 皆可填），SIEM 無法 attest「此 row 真的來自 gateway」 | 無 producer-side 簽章;#568 已預留 schema seam，full chain-of-custody 是 gateway-side 架構改動，待真實 compliance 客戶觸發（屆時開 ADR） |
| **T5** | upstream registry 被攻陷時，沒釘 digest 的 image 或 plugin 會拉到惡意 binary | chart 內的第三方 image 都已釘 `@sha256:` digest（#902 L2;digest 優先於 tag），Renovate 追蹤 digest（#902 L3）。**有規則擋**：`tests/ops/test_thirdparty_images_are_digest_pinned.py` 斷言 `scripts/ops/check_image_refs_resolve.py` 列出的每個第三方 ref（`helm/*/values*.yaml` 與 `k8s/**`）都帶 `@sha256:`，新增只帶 tag 的第三方 image 會紅，就算連 scan matrix 一起加也一樣（#2594）。first-party image（`ghcr.io/vencil/`）不釘 digest 是刻意的。Grafana plugin 也已釘版本（TRK-2605）：`victoriametrics-logs-datasource` 以 `GF_PLUGINS_PREINSTALL_SYNC=<id>@<版本>` 安裝，不會自動升版，Renovate 追 grafana.com catalog；Grafana 12.4 預設會背景安裝、且不釘版本的 4 個 app plugin 以 `GF_PLUGINS_DISABLE_PLUGINS` 關掉。**有規則擋**：`tests/ops/test_grafana_plugins_are_version_pinned.py` 斷言 `k8s/**` 與 try-local 每個 plugin 安裝項都帶 `@<X.Y.Z>` 且 Renovate 有追，`k8s/**` 的 Grafana 已關掉預設 plugin。完全不帶 tag 的第三方 ref（例如 `image: nginx`，等於 `:latest`）、`tag: ""` 與被 YAML 讀成數字的 tag 也會紅：同一支測試以 `discover_dropped_refs()` 斷言沒有第三方 ref 因缺 tag 被略過（#2605 R）。**不再有未指定版本的元件。剩下的邊界**：plugin 仍在開機時從 grafana.com 下載，Grafana 拿 grafana.com 公布的 sha256 與 Grafana 簽章驗內容，這兩者都不是 repo 內釘的值，所以 grafana.com 對**同一版本**換內容時，擋不擋得住取決於簽章；要連這個也擋，得 pre-bake image |

> 狀態與 fix shape 以 [#566](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/566) 為 SSOT，T5 除外：T5 已由 [#902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/902) 取代（第三方 image 的 digest pin 與 Renovate 追蹤;first-party image 不釘 digest 寫在該 issue 的 out of scope），Grafana plugin 釘版本由 [#2605](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2605) 處理;本表只列「operator 該知道的殘餘邊界」，不重複 issue 內的 severity / rollout 細節。

## 8. (b) 租戶淨化投影（ADR-021 §平台副本與租戶副本 / #609）

讓租戶在平台上**就地查自己的**營運 log（federation audit），又**看不到**基礎設施拓樸或他租戶的列。資料平面（本 PR）鋪好後，查詢授權平面（gateway `victorialogs` mode + tenant-api AccountID 配發）才把租戶接上。完整設計見 [ADR-021](../adr/021-tenant-log-query-federation.md)；本節是 operator 的 how-to。

> **可見度治理 / 租戶端視角（#609 PR-5）**：本節講投影**怎麼運作**；「哪些 stream / field
> 對租戶可見」的策展邊界見 [2-Tier 日誌可見度 Catalogue](log-visibility-2tier-catalogue.md)，
> 租戶端操作（取 logs token、查詢、cold-start）見
> [租戶日誌查詢 onboarding 指南](../integration/tenant-log-query.md)。

### 8.1 Fan-out（雙寫，非搬移）拓樸

```
demux (VRL，注入 log_event_id)
   │
   ├─▶ victorialogs sink ─────────▶ VictoriaLogs (0:0)   平台完整副本（全欄位，#539 現狀不變）
   │
   └─▶ tenant_project (remap)      eligibility gate + tenant_id→AccountID 富集 + allowlist 淨化（重建）
          │                        （drop_on_abort/error + reroute_dropped:false = fail-closed）
          └─▶ tenant_valid (filter)   只放行整數且 ≥ 1000 的 account_id
                 └─▶ tenant_fair (throttle, key = account_id + quota_class)   每租戶的放行列與被擋列各自可突發 tenantProjectionRatePerTenant 列，平均每分鐘同數（GCRA）
                        └─▶ vl_tenant (http sink, AccountID header = "0" + 每筆的 account_id)
                               ─▶ VictoriaLogs jsonline (AccountID:X, ProjectID:0)
```

- **一個 sink 服務所有租戶**：`http` sink 依渲染後的（URI, headers）分組成批，一個請求只含一個租戶的列（`tests/shared/test_vector_tenant_sink_headers.py` 以 vector binary 抓包驗證）。`account_id` 不存成列的欄位。

- **平台完整副本續留 `0:0`**——平台 ops 的跨租戶查詢面**不變**；`gateway_operational`／JWT-fail／`suspicious_audit`／`prometheus_query_log` 列**永遠只在 `0:0`**，不進任何租戶分區。
- ⚠️ **上圖只畫 demux 這一條路**：ADR-028 / #1234 之後 `0:0` 有**兩條**進料——`demux`（本圖）與 `federation_evidence`（tenant-api 的撤銷 audit trail，走 `origin_split` 在 demux **之前**的獨立分支）。後者**不經過 demux**，因此連本圖裡 `tenant_project` 的入口都到不了——這正是它對租戶分區「結構性不可達」的原因，而非靠 eligibility gate 擋。拓樸全圖見 `helm/vector/README.md` §Pipeline（不加連結：`helm/` 不在 mkdocs 的文件樹內，相對連結會被 strict mode 判為死鏈——本檔其餘 `helm/vector` 引用同樣只用 code span）。
- **租戶淨化投影是疊加層**——只有「`log_type=federation_audit` 且帶有效 `tenant_id`」的列會被投影。租戶只有 Day-0 起的歷史（新 feature，無需 backfill）。

### 8.2 啟用：`logProjection` 與 conf.d 的 `_log_projection`

投影對象 = tenant-api 帳本（state store 的 `_account_registry.yaml`，Kubernetes 上是 `tenant-api-state` ConfigMap 的同名 key，[#2856](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2856)）有 AccountID **且** conf.d 設定寫了 `_log_projection: enable` 的租戶。帳本替每個租戶配號、退租也不收回，所以「有號碼」不等於「要投影」；開不開由 conf.d 旗標決定。號碼與對象都不寫在 chart values 裡。

```yaml
# helm/vector values
logProjection:
  enabled: true
  state:
    namespace: tenant-api        # tenant-api 與 tenant-api-state ConfigMap 所在
    # configMapName: tenant-api-state（預設）
  confd:
    namespace: monitoring        # threshold-exporter release 所在
    # indexName: threshold-config-index（預設；須等於 exporter chart 的 logProjectionReader.indexName）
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

**運作**：chart 把 Vector 設定 render 成**樣板**（ConfigMap key `vector-template.yaml`），租戶相關的部分是佔位符：`__DA_ACCOUNT_MAP__`（租戶 → AccountID）、`__DA_VISIBLE_MAP__`（租戶 → 自選欄位），加上 `__DA_CONFIG_HASH__`（設定的雜湊）。元件不隨租戶增減。chart 0.16.0 以前的樣板帶 `__DA_ACCOUNT_ID__`（每租戶一個 sink），產生器一律拒收（`log-projection render` rc 1、`run` 沿用上一份設定），chart 與產生器映像要一起升。產生器是 Vector release namespace 裡的單副本 Deployment `<vector>-log-projection`（strategy `Recreate`），跑 tenant-api 的 `log-projection run`，樣板以 `<vector>-config` 掛進它的 Pod：

1. 每 `logProjection.generator.interval`（預設 30s）經 Kubernetes API **唯讀**讀帳本、可見度紀錄（state ConfigMap）與 conf.d。權限都是 `get`、`resourceNames` 綁定名字的 Role，以跨 namespace 的 RoleBinding 給**產生器自己的** service account（`<vector>-log-projection`）：state 那一份由 vector chart 建；conf.d 那一份由 threshold-exporter chart 建（`logProjectionReader`），因為 ADR-042 的切片名字隨內容變、只有掛載它們的那張 chart 寫得出來。產生器先讀 exporter 的索引 ConfigMap（`logProjection.confd.indexName`，鍵 `configmaps.json`，所掛名字的 JSON 陣列），再逐一讀清單上的 ConfigMap、合併後依 exporter 的路徑編碼還原成 conf.d 樹；同一個 key 出現在兩份 ConfigMap 裡時拒絕。三份輸入各由唯一的讀者判讀：帳本 `account.Parse`、可見度 `logvis.Parse`／`logvis.Validate`、conf.d 用 exporter 的載入器。
2. 填佔位符（只填資料；VRL 與路由條件全在 chart 裡），寫進本 namespace 的輸出 ConfigMap `<vector>-projection`：data key `vector.yaml`（設定）、`accounts.json`（號碼紀錄，見下）與註記 `dynamic-alerting.io/log-projection-config-hash`，一次 Update。Update 帶著讀到的 resourceVersion（compare-and-swap）：讀取後有別人改過，API server 拒絕這次寫入（`da_log_projection_write_failures_total`）。結果與已存的相同就不寫。產生器對這個 ConfigMap 只有 `get`／`update`，沒有 list、watch、create、delete。chart render 這個 ConfigMap 時**不帶 data**（只有 metadata），所以 `helm upgrade`／GitOps sync 不會蓋掉產生器的內容。
3. 每個 Vector Pod 把 `<vector>-projection` 整個掛成 `/etc/vector` 目錄（⛔ 不用 subPath：subPath 掛的檔永遠不更新），以 `--config /etc/vector/vector.yaml --watch-config --watch-config-method=poll --watch-config-poll-interval-seconds=<logProjection.watchPollIntervalSeconds>`（預設 15）跑。kubelet 換 ConfigMap 掛載時是切換 `..data` 符號連結，inotify（Vector 預設的監看方式）看不到，poll 看得到（Vector 0.62.0 實測）。生效時間 ≈ 產生器間隔 + kubelet 同步 ConfigMap（約 1 分鐘）+ 一次 poll。
4. 確認載入靠雜湊：產生器把設定的 SHA-256 前 16 個 hex 填進 `__DA_CONFIG_HASH__`；每個 Vector Pod 以 `static_metrics` source 輸出 `vector_projection_config_info{config_hash}`，產生器輸出 `da_log_projection_config_info{config_hash}`。新設定無效時 Vector `reload aborted`、**繼續跑舊設定**，那個 Pod 就一直回報舊的雜湊（§8.9.4）。所以 `logProjection.enabled` 需要 `metrics.enabled`，沒開 render 失敗。

Vector 的 service account 只讀 `kubernetes_logs` 需要的 pods／namespaces／nodes，不讀任何 ConfigMap。全新安裝時，產生器第一次寫入之前輸出 ConfigMap 沒有 `vector.yaml`，Vector 會退出重啟到它出現為止（只在第一次安裝）。之後產生器停擺時，Vector 照舊跑最後一份設定（存在 API server，所有 Pod 共用）。新租戶開旗標或退租刪設定檔，下一次讀取就生效，不需要 `helm upgrade`、也不滾動 DaemonSet。

> ⛔ **fail-closed 的幾條規則**（產生器端，`components/tenant-api/internal/federation/logprojection`）：
> - 讀不到或不能用的輸入（API 錯誤、帳本或可見度紀錄損壞、帳本 schema 比釘的 tenant-api 新、可見度紀錄有不認得的 key、conf.d 有檔解析不了）→ **不寫**，上一份照舊生效。
> - 寫過的每一組「租戶 → AccountID」記在輸出 ConfigMap 的 `accounts.json`（只增不減、與設定同一次寫入、存在 API server，產生器重啟後仍在）。結果裡某租戶換了號，或某號換了租戶 → **整次拒收**：帳本從不改號也不重發，出現這兩種情形代表讀到的不是帳本，寫下去就會把一個租戶的列送進另一個租戶的分區。
> - 輸出 ConfigMap 還沒有任何設定、而且沒有可用輸入 → 寫出**不含任何租戶**的設定（只有平台 `0:0` 副本）。已經有設定時，讀不到輸入一律沿用它。
> - 租戶 id 不符租戶 id 規則（conf.d 的載入器不擋）的不投影：Vector 會在解析設定前展開 `$NAME`（`VECTOR_DANGEROUSLY_ALLOW_ENV_VAR_INTERPOLATION`），id 不得進到設定檔。
>
> 預設 `logProjection.enabled: false` → 投影**整個關閉**，ConfigMap 的 `vector.yaml` 照常 render、Vector 直接載入（不 render 任何 `tenant_project`／`tenant_valid`／`tenant_fair`／`vl_tenant`，沒有產生器、沒有輸出 ConfigMap）。

> ⚠️ **權限的實際範圍**：Role 只能限到 ConfigMap、限不到 key，所以產生器讀得到整份 `tenant-api-state` 與 exporter 所掛的每一份 conf.d ConfigMap（conf.d 可能含 SMTP 密碼與 webhook URL）。這正是產生器獨立成 Deployment、用自己 service account 的原因：這份讀取權限只在產生器的 Pod 上，Vector DaemonSet 的 Pod 沒有。

> **版號**：產生器用 tenant-api 的映像（`logProjection.generator.image`），讓帳本與可見度紀錄由 tenant-api 自己的解析函式讀。開 `logProjection.enabled` 時 `tag`（或 `digest`）**必填**：chart 從 repo 安裝、預設值就是會被拉的映像，所以在含 `log-projection` 的 tenant-api 版本發布前 chart 不給預設 tag，沒設就 render 失敗（[#4483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4483)）。tag 不必跟著每次 tenant-api 發版走，只有產生器或紀錄格式改變時才需要動；版本落差時產生器拒收（上面第一條），並由 `LogProjectionInputUnreadable` 告警。

### 8.3 敏感欄位淨化（allowlist，fail-closed）

`tenant_project` 在寫租戶分區**前從零重建** event，只保留 `tenantProjectionKeepFields` 列舉的安全欄位（`tenant_id`/`status`/`method`/`path`/`query`/`token_id`/`duration_ms`/`response_flags` + 結構性注入的 `account_id`/`log_event_id`/`timestamp`），**其餘一律結構性排除**。租戶分區的 `_msg` 由這些安全欄位 **re-serialize**，原始 audit 行（內含 `upstream`=後端 IP:port）直接丟棄。

> ⛔ **為何 allowlist 而非 denylist**（對抗 review 修正——曾為 denylist 而漏）：demux 把整包 gateway audit JSON `merge(deep)` 進 event root，所以 denylist（`del()` 固定清單）是 **fail-open**——它接不到原始 `.message` 字串（內嵌 `upstream` 後端 IP），也接不到 gateway／未來 producer 新增或巢狀的任何欄位。allowlist **fail-closed**：未列舉者一律不進租戶分區。**新增要給租戶看的欄位＝改 `tenantProjectionKeepFields`**——這是資安相關變更，須確認該欄位不洩漏平台基礎設施或他租戶資訊（把「記得 drop」的負擔反轉成「明確 opt-in」）。

> **租戶自選子集**（ADR-021 §租戶自選的可見度子集）：租戶經 tenant-api `PUT /api/v1/tenants/<id>/federation/log-visibility` 存的選擇，由產生器填進 `visible_map`，該租戶的副本只保留選中的欄位加上固定的 `tenantProjectionAlwaysVisibleFields`（`tenant_id`/`log_type`/`log_event_id`/`timestamp`，覆寫會讓渲染失敗）。只會縮小：複製迴圈仍只走 `tenantProjectionKeepFields`；紀錄列了可選清單外的欄位，產生器整次拒收、沿用上一份。

> ingest-time 重建不可逆（改清單只影響改後新進的列；舊資料等 retention 自然汰換）。動態 read-time strip 留 Future Work。`projection_tests.yaml` 的 allowlist 案例以 gateway **真實 json_format**（含 `upstream`）+ 注入值 seed，斷言租戶副本只剩安全欄位、`upstream`/raw-message/注入 id 皆無。

### 8.4 `log_event_id` 跨分區 join SOP（淨化不拉長 MTTR）

值班拿到租戶報修（其畫面只有淨化過的列、無 node 資訊）時：

1. 從租戶提供的列取 `log_event_id`（time-sortable UUIDv7，`0:0` 與租戶副本**同值**）。
2. 在 `0:0`（平台完整副本）反查它，拿回完整 node/pod 拓樸：

```sh
# 經 vmauth 容器打 loopback 上的 VictoriaLogs 本體（不需帳密；見 §2）
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/select/logsql/query?query=log_event_id:"<那個 id>"&limit=5'
# 不帶 AccountID header = 查 0:0（平台分區），可見 pod_node / pod_name / 完整 audit
```

> `log_event_id` 在共用 `demux` 階段**無條件**注入（平台所有、**覆寫** producer 自帶值——防 producer 經 deep-merge 控制 join key、污染值班的 `0:0` 反查），故必在兩副本且為平台產生的 UUIDv7；它在 `tenantProjectionKeepFields` 內（移除它會斷 join 鏈）。用 UUIDv7 而非隨機 v4：VictoriaLogs 時序優化，k-sortable id 讓 `0:0` 全域檢索 join 便宜（Gemini fold-in）。audit-signing seam 落地後可改回「verified-origin 才 idempotent 保留 producer 值」。

### 8.5 VictoriaLogs Layer-1 查詢護欄

租戶查詢是疊在 single-pod store 上的**新讀負載**（#539 容量只估 ingestion）。LogsQL 無 Prometheus 式 sample cap，主護欄是 time-range + 執行時間上限（`helm/victorialogs` values 的 `search:`）：

| flag | 值 | 防護 |
|---|---|---|
| `-search.maxQueryTimeRange` | `7d` | 擋無時間過濾／過寬查詢（log 世界主要 blast-radius）。≤ `retentionPeriod` |
| `-search.maxQueryDuration` | `25s` | ⛔ 單查詢執行上限，**必須 < gateway route 30s**——cascade 讓 VictoriaLogs **先** abort、不留 zombie query 佔並發槽（Gemini fold-in） |
| `-search.maxConcurrentRequests` | `6` | 並發上限（RAM/CPU backstop；亦兜 multi-replica gateway 限流非對稱——不論幾個 replica 放行，實際並發執行封頂） |
| `-search.maxQueueDuration` | `10s` | 並發滿時排隊等待上限 |

調整走 `--set search.maxConcurrentRequests=N`；或用 `extraArgs`（render 在 search flags **之後**，last-flag-wins 可覆寫）。**改 `maxQueryDuration` 勿觸及/超過 gateway 30s**，否則 cascading-timeout 失效。

### 8.6 驗證 / fail-closed 自證（`vector test` 入 CI）

語法 + 行為都進 CI（`tests/shared/test_vector_projection_vrl.py`，本機重現）：

```sh
# 0) 產生器的輸出：chart 的樣板，用 tenant-api 對固定測試資料填一次（即產生器寫進輸出 ConfigMap 的 `vector.yaml`）
helm template vector ./helm/vector -n vector \
  --set logProjection.enabled=true \
  --set logProjection.state.namespace=tenant-api \
  --set logProjection.confd.namespace=monitoring \
  | yq '.[] | select(.kind=="ConfigMap" and (.metadata.name|test("vector-config"))) | .data."vector-template.yaml"' \
  > /tmp/vector-template.yaml
tenant-api log-projection render \
  --config-dir helm/vector/tests/projection-fixture/conf.d \
  --state-from helm/vector/tests/projection-fixture/state \
  --template /tmp/vector-template.yaml --out /tmp/rendered-vector.yaml

# 1) 語法（codify 本 runbook §4.4 手動步驟）
vector validate --no-environment /tmp/rendered-vector.yaml

# 2) 行為（餵極端 payload 斷言確定行為）
vector test /tmp/rendered-vector.yaml helm/vector/tests/projection_tests.yaml
```

測試資料（`helm/vector/tests/projection-fixture/`）投影 tenant-alpha→1000、tenant-beta→1001（後者選了 `[status, path]`）；tenant-gamma 在帳本有 1002 但旗標關著，**不得**被投影。CI 的 `test_vector_projection_vrl.py` 以本 repo 建的 tenant-api 跑同一條路徑，所以 `vector test` 驗的是產生器真正寫出的設定，不是手抄的值。

`projection_tests.yaml` 守的不變式：**negative assertion**（餵帶全部敏感欄位的 mock，斷言租戶副本中 `pod_node`/`pod_name`/`node_name`/`pod_ip`/`host` **確實不存在**——測「移除了」非「有產出」）／空與未知與 parse-error `tenant_id` → 僅 `0:0`（`no_outputs_from: [tenant_fair]`，tenant sink 唯一的輸入）／`log_event_id` 兩副本同在／`gateway_operational`+query-log 僅 `0:0`／每列的 `account_id` 是自己租戶的號碼／`tenant_valid` 擋下非帳本形狀的 `account_id`。`vector test` 讀不到 sink 送出的請求，header 與「不混批」由 `tests/shared/test_vector_tenant_sink_headers.py` 抓包驗證。

> ⚠️ **CI 前置**：這兩步要 `vector` binary 在 PATH。`helm` 已在 `python-tests` job（`azure/setup-helm`）；`vector` **本 PR 已補裝**（`ci.yml` 的 `Install Vector` step，checksum-pinned，照 promtool 先例）——`vector validate` + `vector test` 現為 CI **真 gate**（非 SKIP；否則安全關鍵的 allowlist/fail-closed 行為在 CI 零覆蓋）。

### 8.7 Fan-out 韌性 / 資源隔離（Gemini #894）

- **Tenant sink 不阻塞 shared pipeline**：`vl_tenant` 配 `buffer: {type: memory, when_full: drop_newest}`，`max_events` 是**所有租戶合計**（`tenantProjectionBufferTotalEvents`，預設 10,000。chart 0.16.0 以前的 `tenantProjectionBufferMaxEvents` 是每個租戶 sink 各自的量，已移除：投影開啟時它若仍有值，render 直接失敗，因為 `--reuse-values` 會把舊值原樣帶進來，要用 `--set tenantProjectionBufferMaxEvents=null` 清掉。用 `--reuse-values` 升級還要一起 `--set` `tenantProjectionBufferTotalEvents` 與 `tenantProjectionRatePerTenant`，舊 release 的 values 兩者都沒有；或改用不帶 `--reuse-values` 的升級）。VictoriaLogs 背壓時租戶面**本地丟最新**，不會反壓到 `demux` 卡住 `0:0` 寫入（head-of-line blocking）。`0:0` 是 source of truth、投影為 best-effort。
- **吵鬧鄰居**：gateway 為每個請求寫一列稽核，被 429 擋下的也算，單一租戶灌量就能塞滿共用 buffer。`tenant_fair`（throttle，key = `account_id` 加列的類別，Vector 的 throttle 是 GCRA 令牌桶）每份額度：可突發 `tenantProjectionRatePerTenant` 列，之後每 60 秒 ÷ 該值（預設約 93.75 毫秒）補回一列，平均每分鐘該值列（預設 640 = gateway 每租戶最多放行的量：(perTenant.maxTokens 20 + tokensPerFill 60 × 60 / fillInterval 60s) × autoscaling.maxReplicas 8，以**一個** gateway release 計；指標與日誌各裝一個 release 時兩個都寫 `federation_audit`，要乘上 release 數，例如 1280）。額度分兩份：gateway 標記為 `admitted`（通過了每租戶限流）的列一份、其餘被擋下的列一份，所以被擋的洪水不會擠掉放行請求的列（限即時流量：額度以 Vector 處理的時間計，停機後從 checkpoint 一次讀回的積壓仍可能超過）；每租戶最壞情況為兩倍。超過的列只從租戶副本丟掉（計在 `vector_component_discarded_events_total{component_id="tenant_fair", intentional="true"}`，只反映流量、不設告警）；`0:0` 不受限流。調高 gateway 的 `rateLimit.perTenant` 或 `autoscaling.maxReplicas` 時要一起調高這個值，`tests/helm/test_vector_tenant_throttle_parity.py` 比對兩個 chart 的預設值。
- **容量**：2,500 個租戶、事件隨機分布持續送入時全數送達，RSS 峰值約 115 MB（每秒 1,000 筆）與 127 MB（每秒 3,000 筆）；每租戶一個 sink 時每個 sink 約 2.1 MB，512Mi 約在 230 個租戶 OOM。量測條件與數據見 [#4489 的設計留言](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489#issuecomment-7438617926)（Vector 0.62.0）。每個租戶各自成批，請求數隨同時活躍的租戶數成長。
- **query 長度上限**：`tenantProjectionMaxQueryBytes`（預設 8 KiB）`truncate` 租戶副本的 `query`——防 500 KB 超長 query 撐爆 `encode_json` 或 VictoriaLogs 單行限制。
- **Stream-field 高基數**：`tenantProjectionStreamFields` 僅低基數維度（`tenant_id`/`log_type`/`status`）；⛔ **絕不**放 `query`/`token_id`/`path` 等動態值（每個 distinct 值建一條 stream → RAM 爆）。
- **K8s 資源 / 排程**（ops）：fan-out 增加 Vector CPU。確保 `resources.requests/limits` 對 N 租戶有餘裕，並考慮給 ingestion DaemonSet 一個 `PriorityClass`（node 資源枯竭時優先驅逐低優先 batch job、保 ingestion 存活）。⛔ **Phase 2 (a) 觸發時這從「考慮」升為硬不變式**（Gemini #905）：成千上萬 pod 應用 log 湧入時，Vector CPU 因大量 `uuid_v7()` 配發 + `encode_json` 階躍式暴增；若不綁高 `PriorityClass`，Kubelet 在 node starvation 時可能誤殺 shipper → **全叢集日誌斷流**。Phase 2 排程時 ingestion DaemonSet 的高 PriorityClass 列為生產 hard requirement。
- **無聲丟棄的可觀測性（PR-4 落地，[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595) 重做）**：fail-closed 的 `abort`+`drop_on_abort` 讓異常列**無聲消失**——平台監控的是 Vector 原生 `vector_component_discarded_events_total{component_id="tenant_project"}`，讓 registry 未同步或惡意 payload 造成的丟棄有能見度，不必等租戶報修。⚠️ **標籤是 `component_id` 非 `component`**（Vector internal_metrics 原生標籤，與 sibling `VectorBufferEventsDropped` 一致）；需 `helm/vector` `metrics.enabled`（chart 0.11.0 起預設 on）+ Prometheus scrape。
  - **為何先加 `tenant_eligible` filter**：原本 `tenant_project` 直接吃 `demux`，對**每條** non-audit 列（`gateway_operational`／`prometheus_query_log`／JWT-fail／`suspicious_audit`）都 `abort`，於是它的 discard counter 量到的是 gateway 流量，任何固定門檻（舊的 `> 5/s`）都分不出「沒事」與「列在流失」。現在 `demux → tenant_eligible（filter，只放 log_type == federation_audit）→ tenant_project`：non-audit 列在 filter 被丟（計在 `component_id="tenant_eligible"`，只反映流量，**刻意不設告警**），`tenant_project` 的 counter 只剩兩種意思，由 Vector 原生 `intentional` label 分開（remap 的 `abort` 記 `intentional="true"`、`drop_on_error` 的 runtime 錯誤記 `intentional="false"`，見 Vector `src/internal_events/remap.rs`）。`tenant_project` 自己的 non-audit `abort` **保留**作縱深防禦：它是租戶隔離邊界，filter 若被改線或放寬，它仍必須自行 fail-closed。
  - **`TenantProjectionMappingErrors`（warning）**：`increase(...{intentional="false"}[10m])` 或「10 分鐘前還不存在的 series」大於 0、`for: 0m`。投影 VRL 的每個 fallible 呼叫都有 coalesce，所以任何一筆 unintentional drop 都是 bug（某種 payload 形狀 VRL 沒處理、或 chart 改壞了）——該列不會進租戶分區，`0:0` 仍有。處置：看 Vector pod log 的 remap 錯誤，再對 `configmap.yaml` 的 `tenant_project`。⚠️ 為什麼多一支 `unless … offset 10m`：Vector 在第一次出錯時才建這條 series，起始值就非零，單靠 `increase` 沒有更早的樣本可比，**只發生一次**的錯誤會漏接；所以 10 分鐘前不存在的 series 以其整個值計入。殘餘：Prometheus 在 t-10m 前後抓取中斷超過 5 分鐘時，舊 series 會被當成新的，重報一次其累計值。
  - **`TenantProjectionFanoutDiscardSpike`（warning）**：只讀 `intentional="true"`，也就是 tenant_id 空白／缺漏／未投影的 audit 列。條件是「目前 rate > 3 × 自己的 1 日時間平均」**且** `> 0.1/s` 絕對下限、持續 `15m`。⛔ **它是粗粒度的 surge tripwire，不是 registry desync 偵測器**：unknown tenant_id 混了兩群分不開的列——該投影卻沒投影（旗標沒開、帳本還沒號碼）與**合法沒有投影**的租戶——兩者的穩態量依部署而異，所以不用常數門檻，改跟自己的 baseline 比。抓得到：新出現的未投影租戶流量、偽造／畸形 payload 洪流。抓不到：哪個 account、相對 baseline 很小的缺口、以及**階梯式永久位移**——位移後約一天就被吸收進 baseline，告警會在列仍在流失時 resolve。baseline 用 `sum_over_time(...[1d:10m]) / 144`（缺點位算 0）而非 `avg_over_time`：後者只平均存在的點，一條「之前從沒有未投影列」而剛出現的 series 會等於自己的 baseline、永遠不開火。代價是新 series 若持續高於下限會開火一次，之後隨歷史填滿而消失。⛔ 兩個會讓「新 series」與流量無關的來源已在式子裡排除：(1) Vector 的 `internal_metrics` 預設給每個 metric 蓋 `host=<pod hostname>`，每次 rollout 都會換，所以聚合是 `sum without (instance, pod, host)`；(2) baseline 全空的起點——剛開啟 metrics（0.11.0 升級就會把既有部署的 metrics 打開）、Prometheus 以空 TSDB 重啟（raw stack 是 emptyDir）、全新安裝——都用「1 天前已抓得到 Vector heartbeat」閘住：`and on () count(vector_uptime_seconds offset 1d) > 0`，`vector_uptime_seconds` 是 Vector 一直在送的 heartbeat，它一天前就在，代表整個 baseline 窗口都量得到。`TenantProjectionMappingErrors` 的新 series 支線同理，TSDB 不足 20 分鐘時靜音。⚠️ 這兩個靜音窗的代價：Spike 在 Vector telemetry 可見的第一天完全不響，那一天開始的持續突增會被吸收進 baseline、之後也不會報；Prometheus 保留期不到一天時 Spike 永遠不響。`demux` 判為 `suspicious_audit`（pod_owner 不符）的列在 `tenant_eligible` 就被丟掉、不在 Spike 的計數內；其中帶合法 `account_id` 且被 gateway 轉給日誌庫的，由下一則的 `TenantProjectionStampMissing`（`reason="origin_rejected"`）告警，其餘（沒有 `account_id`，或 gateway 自己回掉）沒有告警，見 log-visibility catalogue；真正 federation_audit 列裡偽造或畸形的 tenant_id 仍會被計入。MappingErrors 在 TSDB 前 ~20 分鐘內**只出現一次**的錯誤會漏報（持續性錯誤仍由 `increase` 抓到）。VictoriaMetrics 後端（vmalert）上行為相反：MetricsQL 的 `increase` 會把窗內才出現的 series 從 0 算起，延遲建立的 series 原生就抓得到，但在空 storage 上會把既有 counter 的累計值重報一次（已登記於 `tests/rulepacks/vm_deviation_catalog.yaml`）。要分辨「重啟前就存在的舊 counter」與「重啟後才出現的新 series」得逐 series 比對首次出現時間，複雜度不划算，故列為已知限制。
  - **`TenantProjectionStampMissing`（warning）——「該蓋章卻落進 `0:0`」的結構性告警（ADR-021 §日誌進入端的契約）**：不比 baseline，任何一列都算。訊號來源是 `helm/vector`（chart 0.13.1 起，`metrics.enabled` 時）自己加的 counter `vector_tenant_projection_stamp_missed_events_total{reason}`：`demux` 後面多掛一個唯讀的旁支 `tenant_stamp_check`（remap）→ `tenant_stamp_missed`（`log_to_metric`），與 internal_metrics 一起從 9598 輸出。一列 audit 列被計入的條件是：它帶**合法的 `account_id`**（gateway 的 Envoy 從 logs token 已驗章的 claim 寫進 audit JSON，tenant-api 只為配發過 AccountID 的租戶簽這個 claim；只接受 `[1000, 2³²−1]` 的整數，寫成 JSON 數字或純十進位字串——比 gateway Lua 的 `tonumber` 嚴：`"1000.0"`、`"0x3E8"`、`" 1000"` 這些 tenant-api 不會簽出的寫法不算），而且被 gateway **轉給了日誌庫**（`upstream` 有值），卻沒有進任何租戶分區。gateway 自己回掉的請求（撤銷 token 的 403、限流的 429、白名單外端點）沒讀到日誌，不算——所以退租租戶拿已撤銷、還沒到期的 token 繼續打，不會讓它響。`reason="not_projected"`：`federation_audit` 列的 `tenant_id` 空白或未投影（`logProjection` 關著時每一列都算）；`reason="origin_rejected"`：`demux` 因 `pod_owner` 不符 `audit.gatewayPodOwnerPrefix` 把它改判為 `suspicious_audit`——偽造列，或 prefix 設錯、把真 gateway 也擋掉（後者會讓所有租戶分區變空）。指標 token 的列沒有 `account_id`，永遠不計——這正是它能做成結構性、而 Spike 只能比 baseline 的原因：Spike 分不出「漏了投影」與「本來就沒有 AccountID 的租戶」。式子是兩支取聯集再 `sum without (instance, pod, host) (...) > 0`、`for: 0m`（與另兩條 Vector 投影告警同樣只收斂 per-pod 維度，`job`／`namespace`／cluster 保留）。第一支是 `increase(...[1h])`：chart 另有一個 `static_metrics` source `tenant_stamp_zero`，開機就對每個 reason 送 0 進同一個 exporter，series 從 0 起、常駐不過期，第一次抓取之後的漏蓋章是一步遞增，`increase` 看得到；同一個 pod 重啟時計數回 0，`increase` 當成 counter reset，不會誤響。第二支是「一小時前不存在、現在 > 0」的新 series（`x unless x offset 1h`，寫法同 `TenantProjectionMappingErrors`）：DaemonSet rollout 或 pod 重建後，`kubernetes_logs` 從 hostPath 的 checkpoint 接著讀，停機期間 gateway 寫的列在第一次抓取前就被計入，新 series 的第一個樣本已經 > 0，`increase` 看不到這一步；series 一律從 0 起，所以新 series 一出現就 > 0 本身就是漏蓋章，告警帶整個值維持一小時。這一支只在 Prometheus 一小時前已有 Vector 資料時生效（`count(vector_uptime_seconds offset 1h) > 0`）：空 TSDB 或剛開始收集時每條 series 都像新的，不擋會把收集前的舊計數報出來。**仍看不到的**：剛開始收集的第一小時內、在第一次抓取前就計入的漏蓋章；活不到一次抓取的 series。抓取間隔 I 時一筆漏蓋章讓告警維持約 1h − I（窗口內要有兩個樣本），所以 I 要遠小於 30m。VictoriaMetrics（vmalert）上 `increase` 會把窗口內才出現的 series 從 0 起算，儲存剛清空時已有計數的 series 會被報一次（見 `tests/rulepacks/vm_deviation_catalog.yaml`）。⚠️ 只升級 rule pack、`helm/vector` 還在 0.14.1 以前時，第一筆看不到（0.13.1 以前 counter 不存在、告警永遠不響）。1 小時窗口＝一筆漏蓋章讓告警維持多久，少查日誌的租戶不會在兩次查詢之間 flap。**處置**：`not_projected` → 多半是租戶先拿到 logs token、conf.d 還沒開 `_log_projection: enable`：開了之後產生器下一次讀取就生效（§8.2；`da_log_projection_unprojected_tenants{reason}` 列出旗標開著卻沒投影的租戶）。若該租戶剛退租：它的 token 沒撤銷，或撤銷還沒傳到 gateway（最長約 1–2 分鐘）——照 [`tenant-offboarding-runbook.md`](tenant-offboarding-runbook.md) 先撤銷，再刪它的 conf.d 設定；`origin_rejected` → 先看 `audit.gatewayPodOwnerPrefix` 是否仍符合真 gateway 的 workload 名，符合的話就是偽造列，查來源 pod。兩者都在 `0:0` 用 `log_type:federation_audit OR log_type:suspicious_audit` 加非空 `account_id` 與 `upstream` 找出那些列，依 `tenant_id`／`pod_name` 分組。**不自動切斷**任何租戶的查詢。**看不到的**：從不查日誌的租戶（沒有列可數）；只用指標 token 的流量；租戶 audit 列被投影到**錯的**分區（map 的號碼與 claim 不符時照 map 蓋章；map 直接取自帳本，且產生器拒收與先前寫過的號碼矛盾的讀取，見 §8.2）；VRL 執行錯誤、產生器沿用舊設定、租戶 sink 丟 batch——各有自己的告警（`TenantProjectionMappingErrors`、§8.9、`VectorStoreSinkDroppingEvents`／`VectorBufferEventsDropped`）。Spike 保留：沒有已驗證身分的列（偽造或畸形 payload 洪流、指標 token 流量）的突增只有它看得到。
  - 投影由產生器直接從帳本與 conf.d 產生（§8.2），沒有手抄的副本，所以「抄錯號碼」這類 drift 不存在；剩下的落差是產生器沿用舊設定、或某個 Vector Pod 沒載入新設定的時候，由 §8.9 的告警盯。需 audit-metrics / metric 對照見下 §8.8。
- **⛔ `federation_evidence` 是一條「設計上就近乎全丟、而且沒人監看」的丟棄路徑（ADR-028 / #1234）**：evidence 分支收的是 tenant-api **整個 pod 的 stderr**，而 PII allowlist 只放行 `evidenceChannel.events` 那兩個事件，所以 `vector_component_discarded_events_total{component_id="federation_evidence"}` 在**完全健康**時就長期高檔——**那是設計行為、不是故障訊號**，別照 `tenant_project` 的直覺去讀它。⚠️ **沒有任何 alert 選得到它**：上一則的 `TenantProjectionFanoutDiscardSpike` 與 `TenantProjectionMappingErrors` matcher 都是 `component_id="tenant_project"` **精確比對**（不是 regex、不是 `=~`），而 `VectorBufferEventsDropped` 用的是**另一個 metric**（`vector_buffer_discarded_events_total`，sink buffer 面，與 transform 的 abort 丟棄無關）。⛔ 盲區的具體長相：producer 改掉 `event` key（slog 重構、欄位改叫 `event_type`、事件名改字）→ 兩個 allowlist 值全部 miss → 丟棄率變成 **100%**、evidence channel **永久空**，而這條 counter 只是從「長期高檔」變成「長期更高檔」——人與機器都分不出來，reconciler 則對著一個可達的 store 回報 all-clear。⛔ **刻意不加 rate-based alert（#1234 第二輪重新評估後**維持**此決定）**：baseline 本就≈100% 丟棄，任何 `rate >` 門檻量到的是 tenant-api 的**請求量**、量不到「allowlist 失配」，加了只是噪音（`tenant_project` 舊版 `> 5/s` 常數門檻的教訓——見 §8.7 上一則與 §8.8——在這裡更嚴重，而且這裡沒有 filter 能把流量從 counter 裡拆出去）。**具體為何量不到**：失配前後這條 counter 都在爬，差別只是「請求量−2 條事件」變成「請求量」——兩者的差值是**每 5 分鐘 1 筆心跳 + 偶發撤銷**，遠小於請求量自身的日夜波動，任何能容忍波動的 floor 都必然蓋過這個差值；反之能量出差值的 floor 一天要 flap 數次。**dynamic threshold（`avg_over_time` + stddev）也不行**：失配是**階梯式永久位移**、不是 spike，位移量又落在 stddev 內，模型會在幾個窗之後把新 baseline 吸收掉。**正確的偵測器是心跳 canary，且已落地**：`FederationRevocationEvidenceChannelDown`（critical，`federation_revocation_channel_up == 0 for 15m`，見 `k8s/03-monitoring/configmap-rules-platform.yaml`）——它量的是**通道有沒有東西出來**（store 裡有無心跳），而非**丟棄面有沒有異常**，所以 100% 丟棄的 baseline 對它完全無害。這條 counter 因此**維持為無告警的診斷指標**：triage 時用它區分「Vector 沒收到」（counter 也停）與「收到但全被 allowlist 丟掉」（counter 照爬而 channel_up=0）。⚠️ **告警觸發後的手動確認步驟仍然有效**：對 store 下 `log_type:federation_evidence` 看最近一筆的時間戳（心跳週期內應恆有新列），空集合或明顯過期＝allowlist 與 producer 已失配，先比對 tenant-api 目前實際輸出的 `event` 值再改 `evidenceChannel.events`（改它是 security-reviewed 動作，見 values.yaml）。

### 8.8 租戶日誌查詢可觀測層（ADR-021 #609 PR-4）

把 victorialogs-mode 的**查詢平面**做可觀測（與 §8.7 的 **ingestion 平面**互補：§8.7 盯「投影斷掉」，本節盯「誰在查、查得順不順」）。三件交付（皆與 ADR-020 metrics-plane 對稱）：

- **audit-metrics metric**（`helm/federation-gateway/files/audit-metrics.vector.yaml`，與 `tenant_federation_requests_total` 同檔同 sidecar；#1278 D1 前是 mtail 程式 `federation-audit.mtail`，metric 名稱、label、bucket 不變）：
  - `tenant_log_query_requests_total{account_id, project_id, status}`（counter）——從**同一條** Envoy audit access log 累計租戶日誌查詢請求。
  - `tenant_log_query_duration_ms{account_id, project_id}`（histogram，buckets 5…25000ms）——查詢延遲分布（Gemini fold-in a），來源 access log `duration_ms`(=`%DURATION%`，整數 ms)。counter 不帶延遲，故延遲必為獨立 metric。
  - **log-query vs metrics-pull 判別**：用「`account_id` 為非空正整數」（VRL `match(acct, r'^\d+$')`）——metrics-pull token 無 account_id claim → Envoy render 空字串 → 不 match → 自然排除（**不**靠 path allowlist，免與 envoy.yaml 同步漂移）。
  - **`project_id` 來源 = 常數 `"0"`**：access log **無** project_id 欄位，Phase 1 (b) 平台營運 log 固定 ProjectID=0（對齊 Vector `tenantProjectionProjectId=0`）。Phase 2 (a) 引入 ProjectID=1（租戶**應用** log）時，需在 `&audit_json` 補 `project_id` 欄位、把 audit-metrics 程式從常數改成擷取值——metric 標籤集已預留此維度，dashboard/alert 不必重塑。
  - ✅ **行為已由 CI 實跑驗證**：`tests/shared/test_federation_audit_metrics.py` 以與 chart 同版的 Vector 執行出貨的程式，餵 Envoy 形狀的 audit 行後比對全部 series（含 histogram bucket），並驗 logrotate 的 rename + reopen 不漏不重；CI Python Tests 設 `VIBE_REQUIRE_VECTOR=1`，缺 binary 會失敗而非 skip。（#1278 D1 前是 mtail `--compile_only` 編譯閘，只驗語法、不驗語意。）
- **Grafana dashboard**：`k8s/03-monitoring/tenant-log-query-dashboard.json`（uid `tenant-log-query`，獨立 dashboard、非塞進 federation-audit）——per-account 查詢量／status 分布／**延遲 heatmap + P95**（platform-wide 與 per-tenant）。⚠️ **PromQL topology-label 陷阱**：所有 `histogram_quantile` 的聚合**保留 `le`**（`sum by(account_id, le)`／`sum by(le)`），缺 `le` 會靜默回 NaN——drift-proof golden（`tests/dx/test_tenant_log_query_dashboard.py`，從 JSON 讀 query、promtool 驗、含 `le`-present shape lint）釘住。檔案部署沿用 sibling（`federation-audit-dashboard.json` 同樣為 standalone、非 configmap-grafana 內聯）。
- **alert `TenantLogQueryRejectionRateAnomaly`**（`configmap-rules-platform.yaml` `federation-audit` group，warning）：>50% 某 account 的查詢被拒（rate_limited／auth_failed／bad_request）持續 15m + floor ~1 拒/min。key 為 `account_id`（audit line 帶數值 account_id 非 conf.d tenant 名，故**無** `tenant_metadata_info` join，改用 min-rate floor 當 idle 守門）。`sum by(account_id)` 同時套分子分母（ratio 對齊；裸 `sum` 會 strip account_id 致 mis-pair——topology 陷阱）。

promtool fire/no-fire 與上述 §8.7 spike alert 同放 `tests/rulepacks/tenant-log-query-platform_test.yaml`（直接讀平台 pack 來源 `rule-packs/rule-pack-platform.yaml`；`configmap-rules-platform.yaml` 自 #1595 D1a 起由它生成，改規則後跑 `make rulepack-configmaps`）。

**⚠️ 觀測層的限制與調校（對抗 review #900 + Gemini fold-ins）**：

- **兩邊的預設啟用已對齊（[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)）**：`TenantLogQueryRejectionRateAnomaly` 靠 audit-metrics sidecar（`auditLog.enabled` 預設 **on**）；`TenantProjectionFanoutDiscardSpike`／`TenantProjectionMappingErrors`（§8.7）靠 Vector `internal_metrics`，`helm/vector` `metrics.enabled` 自 chart 0.11.0 起也預設 **on**（之前預設 off，這兩條在預設安裝下恆不開火）。⚠️ 部署若明確設 `metrics.enabled: false`，這兩條與 `VectorBufferEventsDropped` 的 series 都不存在、恆不開火——那是刻意放棄這組告警，不是中性設定；開著時 Prometheus 還要連得到 9598（§7.4.1）。
- **FanoutDiscardSpike 不再用常數門檻（#1595）**：舊版 `> 5/s` 是猜測值——`tenant_project` 當時對**每條** non-audit 列都 `abort`，counter 量到的是 gateway 流量，忙的部署很容易恆高於 5/s 而 false-fire，閒的部署則可能永遠到不了。現在 non-audit 列先在 `tenant_eligible` filter 被丟，告警只讀 `intentional="true"`，並改成跟自己的 1 日 baseline 比（`> 3×` 且 `> 0.1/s`，`for: 15m`），不需要每個部署量 baseline 再手調 floor。仍然的限制：階梯式永久位移約一天後被吸收；量不出 account；量不出相對 baseline 很小的 desync（詳見 §8.7）。曾考慮的 `avg_over_time` + stddev 版本沒有採用：它同樣會吸收永久位移，而 stddev 對這種低頻、爆發型的 counter 不穩定，多出的複雜度換不到更好的偵測力。
- **audit-metrics sidecar 在 log flood 下的殘留丟失**：logrotate 用 **rename + Envoy `/reopen_logs`**（非 copytruncate，rotation 當下**不丟行**），但極端洪流（瞬間海量 401/403）下 sidecar（CPU limit `100m`）parse 落後到 >`keep` 次 rotation 時，最舊的 renamed 檔會在讀完前被刪 → 靜默丟數 → rejection alert 分子採樣不足而延後/漏 fire。**load-test 50MB/10s 洪流、量 sidecar CPU + 丟失率**，必要時放寬 `auditLog.metrics.resources` 的 CPU limit。（#1278 D1 前是 mtail，原建議監控 `mtail_progs_processing_errors_total`；Vector sidecar 目前未開 `internal_metrics`，若要同等能見度需在程式加一個 internal_metrics source。）
- **metric 能見度邊界**：counter 只計**通過 JWT 後**的拒絕；過期/壞簽/錯 audience token 由 `jwt_authn` 在 account_id 注入**前** 401、**不計入**（攻擊噪音，由 jwt_authn 自身 stats 觀測，與 ADR-020 一致）。`account_id`<1000 的誤發 token 若被 Lua 403 仍會計入並標成該低 id（實務 tenant-api 不發 <1000，latent）。3xx/1xx status 不落任何 bucket（VictoriaLogs read API 幾乎不回，刻意不計）。

### 8.9 log-projection 產生器的觀測與復原

§8.7 盯「投影被 abort 丟棄」，本節盯**更上游**的「產生器讀不到、寫不出，或 Vector Pod 沒載入新設定」。這些情形都**不會**把列寫進錯的分區（輸出 ConfigMap 保留最後一份站得住的設定，Vector 照舊跑它），代價是租戶分區落後於帳本與 conf.d：剛開旗標的租戶沒有副本、剛關的仍有。

**觀測管線**：產生器在 `logProjection.generator.metricsPort`（預設 9599）serve `da_log_projection_*`，經獨立 headless Service `<vector>-log-projection-metrics` 由 Prometheus `platform-components`（role: endpointslice、每個 pod 一個 target、依 `dynamic-alerting.io/scrape: platform` 探索、不限 namespace）抓取；Operator 安裝用 ServiceMonitor 的 `proj-metrics` endpoint。產生器只有一個副本，告警仍以 `without (instance, pod, tenant)` 收斂，換 Pod 後 series 不分家，也證明不帶 `tenant`（平台告警的 tenant 契約，#4447）。Vector 端的 `vector_projection_config_info` 走 Vector 自己的 metrics Service（`metrics.enabled`，啟用投影時必開）。

| metric | 意思 |
|---|---|
| `da_log_projection_last_success_timestamp_seconds` | 上一次結果生效的時間（0：還沒有） |
| `da_log_projection_projected_tenants` | 生效中的投影租戶數 |
| `da_log_projection_unprojected_tenants{reason}` | 旗標要求投影卻沒投影的租戶：`flag_unread`（旗標寫法不認得）、`no_account`（帳本還沒號碼）、`tenant_id_invalid` |
| `da_log_projection_read_failures_total{source}` | 讀不到或不能用的輸入：`state`、`confd`、`output`（輸出 ConfigMap 讀不到，或其中的 `accounts.json` 損壞、或有 `vector.yaml` 卻沒有 `accounts.json`） |
| `da_log_projection_refused_total{reason}` | 拒收的結果：`account_changed`、`render`、`too_large`（結果超過輸出 ConfigMap 的上限，沒有送出） |
| `da_log_projection_output_bytes`、`da_log_projection_output_limit_bytes` | 最近一次結果放進輸出 ConfigMap 後的大小（以 API server 的算法計：`data` 與 `binaryData` 所有值的總和，不含 key）與上限（1 MiB；還沒量過時兩者為 0） |
| `da_log_projection_writes_total` | 輸出 ConfigMap 被改寫的次數 |
| `da_log_projection_write_failures_total` | 輸出 ConfigMap 寫入失敗（API 錯誤，或 compare-and-swap 衝突：讀取後有別人改過） |
| `da_log_projection_empty_fallback` | 1：生效中的是不含租戶的設定（輸出原本沒有設定、又沒有可用輸入時寫的），且輸入仍不可用；產生器重啟後依內容判定，不會歸零 |
| `da_log_projection_config_info{config_hash}` | 輸出 ConfigMap 裡那份設定的雜湊；每個 Vector Pod 的 `vector_projection_config_info` 應該相同 |

對應以下 alert（`rule-packs/rule-pack-platform.yaml` `federation-audit` group，部署副本 `configmap-rules-platform.yaml`；promtool 契約 `tests/rulepacks/platform-log-projection_test.yaml`）：

#### 8.9.1 `LogProjectionInputUnreadable`（warning）

某個 `source` 的讀取失敗持續 15 分鐘（10 分鐘窗口內有失敗、`for: 15m`；單次 API 抖動不會響）。

```bash
kubectl logs deploy/<vector>-log-projection -n <ns>     # 失敗原因原文照錄
# state：tenant-api-state 存在嗎？namespace／名稱與 logProjection.state 一致嗎？
kubectl get configmap tenant-api-state -n <tenant-api-ns>
# RBAC：Role 與 RoleBinding 在對的 namespace、綁到產生器的 service account
kubectl auth can-i get configmap/tenant-api-state -n <tenant-api-ns> \
  --as=system:serviceaccount:<vector-ns>:<vector>-log-projection
# confd：索引在嗎？它列的每個 ConfigMap 都在嗎？（exporter 的 logProjectionReader 要開）
kubectl get configmap threshold-config-index -n <exporter-ns> -o jsonpath='{.data.configmaps\.json}'
kubectl auth can-i get configmap/threshold-config-index -n <exporter-ns> \
  --as=system:serviceaccount:<vector-ns>:<vector>-log-projection
#   conf.d 有檔解析不了時，exporter 的 ConfigParseFailure 也會響
# output：輸出 ConfigMap <vector>-projection 由 chart 建立，不存在代表名稱或 namespace 錯；
#   存在但 accounts.json 損壞或不見時，先查誰改過它（kubectl get configmap <vector>-projection -n <ns> -o yaml）
```

**`accounts.json` 不見了（有 `vector.yaml` 卻沒有它）**：產生器拒寫，因為它是 AccountID 保護的記憶，空白的紀錄會讓下一份帳本（包括還原的舊備份）被無條件信任。chart 以 `helm.sh/resource-policy: keep` 保住這個 ConfigMap，所以 uninstall 或關掉再開都不會遺失；`helm upgrade --force`、`kubectl replace` 或手動刪 key 會。復原：確認帳本正確後，從生效中的設定重建紀錄，產生器下一輪就恢復。

```bash
# vector.yaml 的 account_map 就是已寫過的 租戶 → AccountID
kubectl get configmap <vector>-projection -n <ns> -o jsonpath='{.data.vector\.yaml}' | grep -A2 account_map
# 依上面的對映寫回（JSON 物件，值為整數），例如：
kubectl patch configmap <vector>-projection -n <ns> --type merge \
  -p '{"data":{"accounts.json":"{\"t1\":1000,\"t2\":1001}\n"}}'
```

帳本 schema 比產生器釘的 tenant-api 新、或可見度紀錄有它不認得的 key，也在這裡（`source="state"`）：把 `logProjection.generator.image.tag` 升到認得新格式的 tenant-api 版本。

#### 8.9.2 `LogProjectionResultRefused`（critical）

- `account_changed`：帳本讀到的號碼與 `accounts.json` 記錄的矛盾（某租戶換了號，或某號換了租戶）。帳本從不這樣做，所以**先查這份帳本為什麼不是產生器寫過的那份**：還原了舊備份？手動改過？`logProjection.state` 指到別的 ConfigMap？產生器 log 會列出租戶與新舊號碼。⛔ 不要用改 `accounts.json` 繞過：那份紀錄就是這道保護；確認帳本正確後才動它。
- `render`：chart 的樣板填不進去，是 chart 的 bug（`vector test` 與 render 測試應先抓到）。
- `too_large`：結果超過輸出 ConfigMap 的上限，產生器沒有送出。見 §8.9.3 的容量上限。

#### 8.9.3 `LogProjectionWriteFailing`、`LogProjectionOutputNearLimit`（warning）

產生器寫輸出 ConfigMap 失敗持續 15 分鐘，上一份設定照舊生效。衝突代表有別的寫入者（第二個產生器、手動編輯）；API 錯誤的原因在產生器 log。

⚠️ **容量上限**：ConfigMap 的 data 上限是 1 MiB。量測（chart 預設樣板）：基本約 50 KB，每多一個投影租戶，`vector.yaml` 只多對照表一項：租戶 ID 8 個字元約 32 B、63 個字元約 142 B。同一個 ConfigMap 的 `accounts.json` 記著每個**曾經**投影過的租戶的 AccountID，下架後也不刪，每個再約 16 B／71 B（四位數 AccountID）。最長的 ID、沒有下架過的租戶時約 **4,600 個投影租戶**就會超過；每個已下架的租戶仍佔約 71 B（有可見度選擇的租戶另加所選欄位名稱）。產生器在寫入前以 API server 的算法量大小（`da_log_projection_output_bytes`）：超過上限的 85% 持續 30 分鐘發 `LogProjectionOutputNearLimit`（warning）；超過上限則拒收、不送出（`LogProjectionResultRefused`，`reason=too_large`）：新開旗標的租戶不再得到副本、剛關的仍保留。收到 warning 就要處理：先查是否有異常輸入（例如極長的可見度選擇），再考慮減少投影租戶。

```bash
kubectl logs deploy/<vector>-log-projection -n <ns>
kubectl auth can-i update configmap/<vector>-projection -n <ns> \
  --as=system:serviceaccount:<ns>:<vector>-log-projection
```

#### 8.9.4 `LogProjectionConfigNotLoaded`（warning）

某個 Vector Pod 連續 10 分鐘沒有回報產生器那份設定的雜湊：它還在跑舊設定（Vector 拒絕載入不了的設定、繼續跑舊的，且不記失敗 metric）。10 分鐘涵蓋 kubelet 同步 ConfigMap 與 Vector 的 poll。產生器沒有回報雜湊時不評估（那是 §8.9.6 與 §8.9.8 的事）。

```bash
kubectl logs <vector-pod> -n <ns> -c vector | grep -i "reload"   # 找 reload aborted 與原因
```

Vector 拒絕的設定是 chart 或產生器的 bug。

#### 8.9.5 `LogProjectionEmptyFallback`（critical）

輸出 ConfigMap 還沒有設定、又沒有可用輸入，產生器寫了不含任何租戶的設定（只有平台 `0:0` 副本）。通常與 §8.9.1 同時出現（新安裝 RBAC、namespace 或 ConfigMap 設錯；tenant-api 的 state ConfigMap 還沒建）。第一次讀到可用輸入就自己恢復，**不必重啟**。

#### 8.9.6 `LogProjectionGeneratorStuck`（critical）

kube-state-metrics 看到產生器 Deployment 的 `log-projection` 容器（`kube_pod_container_status_waiting_reason{container="log-projection"}`）卡在 `CrashLoopBackOff`／`ImagePullBackOff`／`ErrImagePull`／`InvalidImageName`／`CreateContainerConfigError`。Vector Pod 照舊跑最後一份設定、照常送 log，但租戶分區不再跟著帳本與 conf.d 變動。

```bash
kubectl describe pod -n <ns> -l app.kubernetes.io/name=<vector>-log-projection | grep -A3 "State:\|Reason:"
# ImagePullBackOff：logProjection.generator.image 拉不到（tag 打錯、該版不存在，或節點沒有憑證）
# CrashLoopBackOff：kubectl logs deploy/<vector>-log-projection -n <ns> --previous
```

⚠️ 全新安裝時產生器起不來，還會讓 Vector Pod 一直退出重啟（輸出 ConfigMap 沒有 `vector.yaml`）。chart 自己的預設 tag 由 `check_git_only_first_party_pins.py` 擋在已發布的 `tenant-api/v*`（[#4483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4483)）；operator 自己設的 tag 沒有人替你查。

#### 8.9.7 `VectorNotStarting`（critical）

kube-state-metrics 看到 Vector DaemonSet 的 `vector` 容器卡在 `CrashLoopBackOff` 等等待原因。跑著的 Pod 遇到載入不了的新設定會保留舊的（§8.9.4 負責）；但**剛啟動或重啟**的 Pod（新節點、OOM、rollout）讀到載入不了的設定、或輸出 ConfigMap 還沒有 `vector.yaml`，就會退出重啟，而且不會回報任何雜湊，§8.9.4 看不到它。這條告警與是否開投影無關：Vector 起不來，那個節點的 log 就沒有收。

```bash
kubectl logs <vector-pod> -n <ns> -c vector --previous   # 找 Configuration error 與原因
```

#### 8.9.8 `LogProjectionGeneratorAbsent`（critical）

產生器 Deployment 存在（kube-state-metrics 的 `kube_deployment_spec_replicas{deployment="vector-log-projection"} > 0`），但連續 15 分鐘**沒有可用副本**，或**它的 metrics 沒被抓到**（`up{job="vector-log-projection-metrics"}` 不是 1）。§8.9.1–8.9.5 讀的都是產生器自己的 series，這兩種情況下它們全部失明；§8.9.6 只看得到已有容器的等待原因，Pending 的 Pod 沒有容器狀態。`logProjection` 沒開時沒有這個 Deployment，不會誤報。

⚠️ 「沒被抓到」只依 `namespace` 判：平台 job 的 `up` 在與 kube-state-metrics 匯合處不一定帶 `da_cluster`（ADR-006），所以多叢集時，只要任一叢集同名 namespace 的產生器有被抓到，其他叢集這一項就不響；「沒有可用副本」兩邊都是 kube-state-metrics，仍逐叢集判。

```bash
kubectl get deploy,pod -n <ns> -l app.kubernetes.io/name=<vector>-log-projection
kubectl describe pod -n <ns> -l app.kubernetes.io/name=<vector>-log-projection | grep -A5 "Events:"
# Pending：nodeSelector／taint／quota；Running 但沒被抓：Service <vector>-log-projection-metrics、
# ServiceMonitor（Operator 模式）、NetworkPolicy 是否放行 Prometheus 到 9599
```

`up` 依 `namespace` 對到產生器，raw 與 Operator 兩條 scrape 路徑都寫這個 label（scrape 閘門的 PLATFORM-NAMESPACE，[#4488](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4488)）。

## Refs

- 源 issue：[#539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/539)
- 產生 audit JSON 的 Envoy access_log：`helm/federation-gateway/files/envoy.yaml`
- ADR-020 §稽核日誌與指標
- ADR-021 §稽核（#609 PR-4 觀測層）
- ADR-021 §平台副本與租戶副本 投影由帳本產生（log-projection 產生器，§8.2／§8.9）：[#4212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4212)
- Consumer #2：[#552](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/552)
