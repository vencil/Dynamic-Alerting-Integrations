---
title: "故障排查"
tags: [troubleshooting, operations]
audience: [platform-engineer, sre, tenant]
lang: zh
---

# 故障排查

> **Language / 語言：** **中文 (Current)** | [English](./troubleshooting.en.md)

平台上線後的常見狀況。遷移期間的問題看[影子比對與切換](shadow-monitoring-sop.md)。

**手上有平台告警時，先讀告警自己的說明**（`description`）：原因、影響與修法都寫在裡面，全部列在 [告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)。這頁幫你從「看到的現象」找到方向。

| 現象 | 看哪裡 |
|---|---|
| 改了閾值，告警還是照舊 | [設定改了沒生效](#設定改了沒生效) |
| 改了規則，告警還是照舊 | [規則改了沒生效](#規則改了沒生效) |
| 某個租戶的閾值從 `/metrics` 消失 | [租戶的閾值不見了](#租戶的閾值不見了) |
| 某個租戶的告警該響沒響 | [告警該響沒響](#告警該響沒響) |
| 自己寫的查詢，閾值是兩倍 | [閾值變成兩倍](#閾值變成兩倍) |
| 平台告警在 Prometheus 有響，沒人收到 | [平台告警沒有收到通知](#平台告警沒有收到通知) |
| 用 Prometheus Operator，規則沒載入 | [Prometheus Operator 沒載入規則](#prometheus-operator-沒載入規則) |
| `CronJobLastRunFailed` 在響 | [CronJobLastRunFailed](#cronjoblastrunfailed) |
| `ChargebackQueryLogOff` 在響 | [ChargebackQueryLogOff](#chargebackquerylogoff) |
| `MassExporterOutage` 在響 | [MassExporterOutage](#massexporteroutage) |
| `PrometheusRuleEvaluationsMissed` 在響，或告警普遍晚到 | [PrometheusRuleEvaluationsMissed](#prometheusruleevaluationsmissed) |
| `PrometheusNotificationsDropped` 在響 | [PrometheusNotificationsDropped](#prometheusnotificationsdropped) |
| 從頁面或 API 存設定失敗 | [tenant-api 拒絕寫入](#tenant-api-拒絕寫入) |
| PR 合併了，頁面還是舊值 | [合併後頁面仍是舊值](#合併後頁面仍是舊值) |

## 設定改了沒生效

用設定的指紋判斷 exporter 在服務哪一版，不用猜：

```bash
for p in $(kubectl -n monitoring get pods -l app=threshold-exporter -o name); do
  kubectl get --raw "/api/v1/namespaces/monitoring/pods/${p#pod/}:8080/proxy/metrics" | grep '^da_config_info'
done
da-tools guard effective --config-dir conf.d/ > effective.json; echo "exit code: $?"
jq '{config_hash, parse_failed, unreadable}' effective.json
```

**結束碼不是 0**：先不要比指紋。`parse_failed` 與 `unreadable` 列出的檔案 exporter 讀不了，會被略過，指紋相同也沒有生效。先用 `da-tools validate-config` 修好。

**每個 Pod 的值都和本機相同**：新設定已經生效，問題在後面的規則或路由，跳到[告警該響沒響](#告警該響沒響)。

**有 Pod 的值不同**：新設定還沒進到那個 Pod。

1. Helm 部署的設定不會自己更新。改完 conf.d 要重新產生 ConfigMap 並執行 `helm upgrade`，pod 會跟著換一批；步驟見 [GitOps 部署](integration/gitops-deployment.md)。用 `kubectl -n monitoring rollout status deployment/threshold-exporter` 看是否換完。
2. 換不完，多半是新 pod 讀不了設定、起不來，舊 pod 還在服務。看沒有 Ready 的那個 pod 說了什麼：

   ```bash
   kubectl -n monitoring get pods -l app=threshold-exporter
   kubectl -n monitoring logs <沒有 Ready 的 pod>
   ```

3. conf.d 不經過 Helm、直接掛進 pod（例如 git-sync）時，看有沒有 `ConfigScanFailing` 或 `ConfigReloadFailing`。最常見的原因是**同一個租戶寫在兩個檔案裡**：所有租戶的修改都會停住，不只那一個。log 裡的 `duplicate tenant ID` 會點名兩個檔案。

## 規則改了沒生效

Prometheus 不會自己發現規則檔變了，要有人通知它重新載入。平台的部署由同一個 pod 裡的 `config-reloader` 負責。先看是哪一段停住：

```bash
kubectl -n monitoring exec deploy/prometheus -c prometheus -- grep -r '<改過的內容>' /etc/prometheus/rules
kubectl -n monitoring get pods -l app=prometheus
kubectl -n monitoring logs deploy/prometheus -c config-reloader --tail=20
kubectl -n monitoring logs deploy/prometheus -c prometheus | grep 'loading groups failed'
```

| 看到什麼 | 怎麼辦 |
|---|---|
| 容器裡還是舊內容 | 新的 ConfigMap 還沒到。剛套用過就等一兩分鐘；用 GitOps 就看它有沒有同步成功 |
| `config-reloader` 沒在跑或一直重啟 | 沒啟動就 `kubectl -n monitoring describe pod <pod>`，看是不是拉不到映像；一直重啟就看它的 log。修好前改規則都不會生效 |
| log 有 `loading groups failed` | 規則檔有錯，Prometheus 退回舊規則繼續跑。那一行會點名檔案與位置，修好後重新套用。`PrometheusConfigReloadFailed` 也會響 |
| `config-reloader` 在跑，但最近沒有重新載入的紀錄 | 它可能卡住了，這種情況**沒有告警會響**。執行 `kubectl -n monitoring rollout restart deployment/prometheus` |

`ConfigReloaderHighRestarts`、`ConfigReloaderNotStarting` 在響時，先看告警的 `pod`：Alertmanager 的 pod 也有 `config-reloader`，壞的若是那一個，沒更新的是通知路由，指令改看那個 pod。

改的是 `prometheus.yml` 本身時，一定要重啟 Prometheus 的 pod：`config-reloader` 只看規則目錄。

自己架的 Prometheus 沒有 `config-reloader` 時，做法見 [BYO Prometheus 整合](integration/byo-prometheus-integration.md)。

## 租戶的閾值不見了

其他租戶正常、只少了一部分，通常是有檔案讀不了，exporter 跳過它、繼續服務其餘的。

```bash
da-tools validate-config --config-dir conf.d/
```

它會點名壞掉的檔案。對照響起的告警：

| 告警 | 壞的是 | 影響 |
|---|---|---|
| `ConfigParseFailure` | 租戶檔語法錯誤 | 該檔的租戶 |
| `ConfigFilesUnreadable` | 檔案或目錄讀不到（權限、斷掉的連結） | 裡面的租戶 |
| `ConfigDefaultsUnusable` | `_defaults.yaml` | 從它繼承的所有租戶 |
| `ConfigPlatformFilesUnusable` | 根目錄的 `_profiles.yaml` 等 | 使用該 profile 的租戶 |

修好檔案、重新部署即可，不需要另外重啟。

檔案讀得進來、但某個值沒有照寫的生效時，響的是另外兩條：

| 告警 | 問題是 | 影響 |
|---|---|---|
| `ConfigValuesNotServed` | 值不是數字、嚴重度打錯、排程時段寫錯，或同一個帶維度的鍵用兩種寫法各寫一次（標籤順序或空白不同） | 那個值不生效：改用上層的預設值，沒有預設值就沒有閾值。時段寫錯只影響那個時段；兩種寫法只用其中一個。一字不差的重複鍵不在這裡：那是整個檔讀不進來，見上表 |
| `ConfigRetiredThresholdKey` | 升級後還在寫已退役的閾值鍵 | 那個值不會觸發任何平台告警。改寫成哪個鍵、單位有沒有變，看 exporter 的 log |

找是哪個檔：前者用 `da-tools guard effective --config-dir conf.d/`（看 `not_served`），後者用 `grep -rn <鍵> conf.d/`。

## 告警該響沒響

告警是「資料」和「閾值」兩邊比出來的，缺一邊就不會響，也不會報錯。先在 Prometheus 各查一次，看缺的是哪一邊：

```promql
user_threshold{tenant="<租戶>"}
{__name__=~"tenant:.+", tenant="<租戶>"}
```

第一條是閾值，第二條是規則包算出來的資料。兩邊都有，再看告警目前的狀態：

```bash
da-tools check-alert <告警名稱> <租戶> --prometheus http://localhost:9090
```

`inactive` 只代表沒有在響。告警名稱打錯、規則沒載入，也會是 `inactive`；到 Prometheus 的 Rules 頁確認規則存在。

常見原因：

- **沒有資料**：這個租戶沒有對應的 exporter，或 exporter 停了。沒有裝的資料庫不響是正常的。
- **沒有閾值**：值是 `"disable"`，或鍵名打錯。用 `da-tools explain-keys --config-dir conf.d/ --tenant <租戶>` 看每個鍵由誰讀。
- **正在靜音或維護**：檢查 `_silent_mode` 與 `_state_maintenance`。靜音時告警仍在 Prometheus 看得到，只是不通知。維護時多數告警連 Prometheus 都不會有；規則標了 `maintenance: page` 的（整座叢集停擺這一類）照樣響。
- **有響但送到別處**：用 `da-tools explain-route --config-dir conf.d/ --tenant <租戶>` 看會送給誰。

## 閾值變成兩倍

exporter 有多個副本，每個副本都送出同一份 `user_threshold`。閾值是設定值，幾個副本都一樣，所以要取 `max`，不能 `sum`：

```promql
max by(tenant) (user_threshold{component="mysql", metric="connection_usage_percent", severity="warning"})
```

平台附的規則都這樣寫；只有自己寫的規則與查詢需要注意。

## 平台告警沒有收到通知

平台監控自己的告警**出貨時不送給任何人**，因為平台不知道該送去哪裡。先確認是不是這個原因：

```bash
kubectl exec -n monitoring deploy/alertmanager -- \
  amtool config routes test --config.file=/etc/alertmanager/alertmanager.yml \
  alertname=ThresholdExporterAbsent severity=critical alert_source=platform
```

- 回 `default`：還沒接。照 [平台自己的告警](integration/alerting-plane-self-liveness.md#3-接收平台的其他告警) 設定收件者。
- 回 `platform-enforced`：已經接上，再查下面兩項。

接上了還是收不到：

1. **收件者被略過**。設定有錯或網域不在允許清單時，產生器會跳過它、只印警告。驗證時一定要帶 `--policy`，否則不會檢查網域：`da-tools validate-config --config-dir conf.d/ --policy <部署用的 policy 檔>`。
2. **Alertmanager 沒有重新載入**，見[接上你自己的 Alertmanager](integration/byo-alertmanager-integration.md#3-部署並重新載入)。

`Watchdog` 心跳是另一條線，見[平台自己的告警](integration/alerting-plane-self-liveness.md)。

## Prometheus Operator 沒載入規則

```bash
kubectl get prometheus -A -o jsonpath='{.items[0].spec.ruleSelector}{"\n"}{.items[0].spec.ruleNamespaceSelector}{"\n"}'
kubectl get prometheusrules -n monitoring --show-labels
```

| 對照結果 | 修法 |
|---|---|
| `PrometheusRule` 缺少 `ruleSelector` 要的 label | 重新產生並指定：`da-tools operator-generate --rule-packs-dir rule-packs/ --selector-label release=<你的 release> --output-dir ./crds/`，再套用 `kubectl apply -f ./crds/`（用 GitOps 就 commit） |
| 規則所在的 namespace 不在 `ruleNamespaceSelector` 內 | 產生時用 `--namespace` 放到有被選到的 namespace |
| `kubectl api-versions` 沒有 `monitoring.coreos.com/v1` | 安裝或升級 Prometheus Operator 的 CRD |

`da-tools operator-check` 查得到 CRD 與規則數量，**查不到 label 對不上**，要靠上面兩條指令對照。要退回 ConfigMap 模式，見 [退回 ConfigMap 模式](integration/prometheus-operator-integration.md#退回-configmap-模式)。

## CronJobLastRunFailed

`monitoring` 裡的某個 CronJob，或本專案 chart 附的 CronJob，最近一次執行失敗。告警的 `owner_name` 是它的名稱，`namespace` 是它所在的 namespace。**不急**，上班時間處理即可。

```bash
kubectl get jobs -n <namespace> --sort-by=.status.startTime | grep <owner_name>   # 最新的在最下面
kubectl logs -n <namespace> job/<失敗的 Job> --tail=50
kubectl get cronjob <owner_name> -n <namespace> \
  -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[*].image}{"\n"}'
```

| log 說什麼 | 怎麼辦 |
|---|---|
| `No such file or directory`，或不認得的指令 | 映像太舊，裡面沒有 Job 要跑的程式。換成較新的映像 |
| 連不上某個服務 | 看那個服務是否正常、NetworkPolicy 有沒有放行 |
| 這個 CronJob 暫時不需要 | `kubectl patch cronjob <owner_name> -n <namespace> -p '{"spec":{"suspend":true}}'`，暫停後告警會解除 |

修好後手動跑一次確認。成功一次，告警就會自己解除，不用刪掉失敗的 Job：

```bash
kubectl create job --from=cronjob/<owner_name> <owner_name>-manual-$(date +%s) -n <namespace>
```

## MassExporterOutage

超過 5 個租戶、而且超過 10% 的 exporter 同時沒有回應。這幾乎一定是**共用的東西**壞了，例如節點、網路或映像倉庫。

⛔ **不要一個一個租戶修。** 重啟個別的 exporter 不會解決問題，只會拖延。

```bash
kubectl get nodes                                             # 有沒有 NotReady、SchedulingDisabled
kubectl get events -A --sort-by=.lastTimestamp | tail -30     # 最近的 drain、滾動更新、拉不到映像
# 先把 Prometheus port-forward 到 localhost:9090；通常會有一種錯誤特別多
curl -s localhost:9090/api/v1/targets | jq -r '.data.activeTargets[]
  | select(.labels.job=="tenant-exporters" and .health!="up") | .lastError' \
  | sort | uniq -c | sort -rn | head
```

找到共同原因後修它：恢復節點、修好網路或 NetworkPolicy、修好映像倉庫。exporter 通常會自己恢復，告警跟著解除。

不是上面這些時：

- **其他監控目標也同時異常**：先看 Prometheus 自己是否正常。
- **剛移除一批租戶**：conf.d 裡的 `_expected_exporters` 沒有一起刪，刪掉就會解除。
- **想知道是哪個叢集**：這條告警不分叢集，看同時響的 `TenantExporterAbsent` 帶的 `da_cluster`。前提是你的指標本身帶有 `da_cluster`；沒帶時，只缺一個叢集不會被發現。

## ChargebackQueryLogOff

計費工作 `chargeback-aggregator` 開著，但 Prometheus 沒有寫查詢日誌，所以租戶現在的查詢用量**沒有被記下來，事後也補不回來**。查詢日誌預設關閉；從舊版升級、原本就在用計費時最容易遇到。

- **要計費**：在 Prometheus 設定的 `global` 加上 `query_log_file: /dev/stderr`，再對 Prometheus 送 `POST /-/reload`，不用重啟。`prometheus_engine_query_log_enabled` 變成 1 就會解除。
- **不計費**：移除 `chargeback-aggregator`，或暫停它：`kubectl patch cronjob chargeback-aggregator -n <namespace> -p '{"spec":{"suspend":true}}'`。

Prometheus 沒有抓自己的指標時，這條不會響。那時要等每天的計費工作失敗，由 [`CronJobLastRunFailed`](#cronjoblastrunfailed) 通知。

## PrometheusRuleEvaluationsMissed

過去 25 分鐘內，有規則群組算一輪的時間超過評估間隔，下一輪被跳過，而且持續超過 5 分鐘或反覆發生。這個群組的告警會晚響、晚解除。零星漏一次不會觸發這條。

**響的時候可能已經恢復**。看最近 5 分鐘還有沒有在漏，用 `increase(prometheus_rule_group_iterations_missed_total[5m]) > 0`，沒有結果就是恢復了。

先看哪些群組太慢、Prometheus 的 CPU 夠不夠。把 Prometheus port-forward 到 `localhost:9090`，查：

```promql
# 算一輪的時間佔間隔的比例；接近或超過 1 就會漏
topk(5, prometheus_rule_group_last_duration_seconds / prometheus_rule_group_interval_seconds)
# 用了幾顆 CPU；貼著 limit 就是不夠
rate(process_cpu_seconds_total{job="prometheus"}[5m])
```

| 看到什麼 | 怎麼辦 |
|---|---|
| 很多群組都慢，CPU 貼著 limit | 調高 Prometheus 的 CPU。租戶數對應的用量見[效能](benchmarks.md#3-容量怎麼-sizing) |
| 同時有大量租戶停機 | 停機時要算的告警變多，每輪都會變慢。先處理停機；恢復後仍在響，再加 CPU |
| 只有你自己加的規則慢 | 簡化那條規則，或把它的群組 `interval` 調長 |

## PrometheusNotificationsDropped

過去 25 分鐘內，Prometheus 有告警送不到 Alertmanager 而放棄，而且持續超過 5 分鐘或反覆發生。告警的 `alertmanager` 標籤是哪一台（較舊的 Prometheus 沒有這個標籤；2.42 要每一台都送不到才會響）。

**收到時 Alertmanager 可能已經恢復**：只有一台時，要等它恢復，這條告警才送得出來。看最近 5 分鐘還有沒有在丟，用 `increase(prometheus_notifications_dropped_total[5m]) > 0`，沒有結果就是恢復了。

還有別台 Alertmanager 收得到時，通知不受影響；只有一台時，這段時間的告警**沒有人收到**，先到 Prometheus 的 `/alerts` 頁面看有什麼在響。

```bash
kubectl -n monitoring logs deploy/prometheus -c prometheus | grep -iE 'Error sending alert|dropping alerts' | tail
kubectl -n monitoring get pods -l app=alertmanager
kubectl -n monitoring describe pod -l app=alertmanager | grep -A5 'Last State'
```

| 看到什麼 | 怎麼辦 |
|---|---|
| Alertmanager 的 `Last State` 是 `OOMKilled` | 調高 Alertmanager 的記憶體。大量租戶同時停機時用量會暴增，要給多少見[容量表](benchmarks.md#alertmanager-記憶體) |
| `connection refused`、逾時、找不到主機 | 看 Alertmanager 的 Pod 是否 Ready、NetworkPolicy 有沒有放行 |
| 回應 4xx 或 5xx | 看 Alertmanager 的 log |
| `Alert notification queue full` | Alertmanager 收得太慢，先看它的 CPU 與記憶體 |

所有 Alertmanager 都連不上時，這條告警自己也送不出去，要靠 [`Watchdog` 心跳](integration/alerting-plane-self-liveness.md)發現。

## tenant-api 拒絕寫入

看回應裡的 `code`。被拒絕時什麼都沒有寫入。

| `code` | 意思 | 怎麼辦 |
|---|---|---|
| `GENERATOR_FINDINGS` | 寫進去之後整份設定會不合格 | 照 `findings[]` 修。`related: true` 是這次寫入造成的；`pre_existing: true` 是原本就壞的，要先修好 |
| `BAD_REQUEST`，訊息以 `key verdict:` 開頭 | 有沒人讀的鍵，多半是拼錯 | 照訊息改名或刪掉 |
| `GENERATOR_BUSY` | 這次來不及判斷 | 依 `Retry-After` 重送；一直發生就看 `GeneratorJudgement*` 告警 |
| `GENERATOR_REJECTED` | 判斷不出來，重送也一樣 | 看 `reason`；批次太大就拆小 |
| `VALIDATOR_UNAVAILABLE`、`POLICY_UNAVAILABLE` | 負責檢查的容器或 policy 檔不可用 | 看 `reason` 與 `TenantApiPolicyUnavailable` 告警 |
| `TENANT_TREE_UNREADABLE` | conf.d 裡有斷掉的連結，**所有**寫入都被擋；沒有告警會響 | 到 Git 修好或移除那個連結 |
| `TENANT_STORE_FAULT` | tenant-api 那份 conf.d 有讀不了的檔案，**所有**寫入都被擋 | 看 `TenantApiStoreUnreadable` 告警；log 會點名檔案 |
| `TENANT_FILE_DIRTY` | 有人在 tenant-api 以外改了這個檔、沒有 commit | 見下方 |
| `CONFLICT` | 別人先改了 | 重新整理再存。一直發生見[下一節](#合併後頁面仍是舊值) |

`TENANT_FILE_DIRTY` 重試不會好。到 tenant-api 掛載的那個 repo 看改了什麼，再決定要留要丟。租戶檔沒問題時，看 conf.d 根目錄 `_` 開頭的檔，它們也會擋：

```bash
git status -- <租戶檔> '<conf.d>/_*'
git restore --staged --worktree -- <租戶檔>   # 丟棄修改；要保留就改成 commit
```

`git status` 列為未追蹤（`??`）的檔，`git restore` 沒有作用，要 commit 或刪掉。`git status` 乾淨卻仍被擋，見 [檔案改了沒提交](api/tenant-api-hardening.md#檔案改了沒提交tenant_file_dirty)。

其他錯誤碼見 [Tenant API：收到錯誤時](api/tenant-api-hardening.md#收到錯誤時)。

## 合併後頁面仍是舊值

PR 模式下 tenant-api 會定期從遠端更新。更新停住約 20 分鐘後 `TenantApiBaseSyncStale` 會響；停住期間，改到那些租戶的寫入可能一直回 `CONFLICT`。

```bash
kubectl -n <namespace> logs deployment/tenant-api | grep 'not brought up to the remote base'
```

| `error` 裡有 | 處理 |
|---|---|
| 連不上、逾時、認證失敗 | 檢查網路與 `writeBack.token`。換過 token 要重啟 pod |
| `origin has no branch` | `writeBack.baseBranch` 寫的分支不存在 |
| `holds commits the remote does not have` | 本地有遠端沒有的 commit。先用 `git log` 查明來源；⚠️ 不要直接推上去，裡面可能有刻意清掉的憑證。要留的用 `git format-patch` 匯出、從另一份 clone 合併，再用訊息裡的 `git reset` 指令丟掉本地的 |
| `prepare the changed files` | 通常是磁碟滿 |
| `bring the serving tree up to the base` | 有檔案換不掉（唯讀掛載、權限），訊息會點名 |
| `filter`、`diff`、`merge` driver | 見 [Git 設定有 driver](api/tenant-api-hardening.md#git-設定有-drivergit_driver_configured) |
