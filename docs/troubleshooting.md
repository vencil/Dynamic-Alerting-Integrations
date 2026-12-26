---
title: "故障排查"
tags: [troubleshooting, operations]
audience: [platform-engineer, sre, tenant]
version: v2.9.0
lang: zh
---

# 故障排查

> **Language / 語言：** **中文 (Current)** | [English](./troubleshooting.en.md)

平台上線後的常見狀況。遷移期間（影子監控、切換）的問題看 [遷移故障排查](integration/troubleshooting-checklist.md)。

**手上有平台告警時，先讀告警自己的說明**（`description`）：原因、影響與修法都寫在裡面，全部列在 [告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)。這頁幫你從「看到的現象」找到方向。

| 現象 | 看哪裡 |
|---|---|
| 改了閾值，告警還是照舊 | [設定改了沒生效](#設定改了沒生效) |
| 某個租戶的閾值從 `/metrics` 消失 | [租戶的閾值不見了](#租戶的閾值不見了) |
| 某個租戶的告警該響沒響 | [告警該響沒響](#告警該響沒響) |
| 自己寫的查詢，閾值是兩倍 | [閾值變成兩倍](#閾值變成兩倍) |
| 平台告警在 Prometheus 有響，沒人收到 | [平台告警沒有收到通知](#平台告警沒有收到通知) |
| 用 Prometheus Operator，規則沒載入 | [Prometheus Operator 沒載入規則](#prometheus-operator-沒載入規則) |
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

1. Helm 部署的設定不會自己更新。改完 conf.d 要重新產生 ConfigMap 並執行 `helm upgrade`，pod 會跟著換一批；步驟見 [GitOps 部署指南](integration/gitops-deployment.md)。用 `kubectl -n monitoring rollout status deployment/threshold-exporter` 看是否換完。
2. 換不完，多半是新 pod 讀不了設定、起不來，舊 pod 還在服務。看沒有 Ready 的那個 pod 說了什麼：

   ```bash
   kubectl -n monitoring get pods -l app=threshold-exporter
   kubectl -n monitoring logs <沒有 Ready 的 pod>
   ```

3. conf.d 不經過 Helm、直接掛進 pod（例如 git-sync）時，看有沒有 `ConfigScanFailing` 或 `ConfigReloadFailing`。最常見的原因是**同一個租戶寫在兩個檔案裡**：所有租戶的修改都會停住，不只那一個。log 裡的 `duplicate tenant ID` 會點名兩個檔案。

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

- 回 `default`：還沒接。照 [BYO Alertmanager 整合指南 §11](integration/byo-alertmanager-integration.md#11-平台自監控告警的投遞) 設定收件者。
- 回 `platform-enforced`：已經接上，再查下面兩項。

接上了還是收不到：

1. **收件者被略過**。設定有錯或網域不在允許清單時，產生器會跳過它、只印警告。驗證時一定要帶 `--policy`，否則不會檢查網域：`da-tools validate-config --config-dir conf.d/ --policy <部署用的 policy 檔>`。
2. **Alertmanager 沒有重新載入**，見[整合指南 Step 6](integration/byo-alertmanager-integration.md#step-6-reload-alertmanager)。

`Watchdog` 心跳是另一條線，見[告警平面自我存活性](integration/alerting-plane-self-liveness.md)。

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

`da-tools operator-check` 查得到 CRD 與規則數量，**查不到 label 對不上**，要靠上面兩條指令對照。要退回 ConfigMap 模式，見 [Operator GitOps 部署的 Rollback](integration/operator-gitops-deployment.md#rollback)。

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

`git status` 列為未追蹤（`??`）的檔，`git restore` 沒有作用，要 commit 或刪掉。`git status` 乾淨卻仍被擋，見 [Tenant API 行為參考 §3.10](api/tenant-api-hardening.md)。

每個碼的完整條件見 [Tenant API 行為參考](api/tenant-api-hardening.md)。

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
| `filter`、`diff`、`merge` driver | 見 [Tenant API 行為參考 §3.11](api/tenant-api-hardening.md) |
