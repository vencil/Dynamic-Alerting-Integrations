---
title: "Federation 撤銷 reconciler — 運維 / IR runbook"
tags: [internal, runbook, federation, security]
audience: [platform-engineer, sre]
lang: zh
---

# Federation 撤銷 reconciler — 運維 / IR runbook

聯邦 token 的撤銷出問題時（被偷偷撤回、gateway 沒載入、偵測端失明），on-call 從這頁找處置。設計理由在 [ADR-406](../adr/406-detecting-a-silently-undone-federation-token-revocation.md)。

## 收到告警：跳到哪一節

| 告警 | 嚴重度 | 一句話 |
|---|---|---|
| [`FederationRevocationTamperSuspected`](#federationrevocationtampersuspectedcritical) | critical | 已撤銷的 token 不在撤銷集裡，疑似被撤回 |
| [`FederationRevokedTokenAccepted`](#federationrevokedtokenacceptedcritical) | critical | 已撤銷的 token 之後還被 gateway 放行過 |
| [`FederationGatewayRevokedSetMissing`](#federationgatewayrevokedsetmissingcritical) | critical | gateway 的撤銷清單檔案不見了 |
| [`FederationRevocationLiveSetRejected`](#federationrevocationlivesetrejectedfederationgatewayrevokedsetreloadrejected皆-critical) | critical | 撤銷清單有壞行（reconciler 讀檔看到） |
| [`FederationGatewayRevokedSetReloadRejected`](#federationrevocationlivesetrejectedfederationgatewayrevokedsetreloadrejected皆-critical) | critical | gateway 拒載撤銷清單（gateway 自己說的） |
| [`FederationRevocationReconcileStale`](#federationrevocationreconcilestalecritical) | critical | 偵測端超過 30 分鐘沒有成功對帳 |
| [`FederationRevocationEvidenceChannelDown`](#federationrevocationevidencechanneldowncritical) | critical | 撤銷事件送不到日誌庫，偵測端對著空資料說沒事 |
| [`FederationGatewayRevocationLoadFailure`](#federationgatewayrevocationloadfailurewarning) | warning | gateway 讀不到撤銷清單 |

三件適用於整頁的事：

- **絕不要自動移除撤銷清單裡的任何一筆**，包括看起來壞掉的那筆。移除它就等於替攻擊者完成撤回。
- **「告警已 resolve」不等於「修好了」**。部分告警看的是過去一小時或單發訊號，細節在各節。
- 真的來不及查清楚時，[緊急汰換簽章金鑰](federation-key-rotation-runbook.md#3-緊急汰換私鑰疑似外洩)會讓所有現存 token 立刻失效。

## 它怎麼運作

`helm/federation-reconciler` 部署一支常駐 Deployment，每 300 秒比對兩邊：

- **撤銷事件日誌**：VictoriaLogs 裡的 `log_type:"federation_evidence" AND event:"federation_token_revoked"`。
- **現存撤銷集**：`tenant-federation-store` ConfigMap 的 `revoked.txt`，以唯讀 volume 掛載。

日誌說撤銷了、清單裡卻沒有，就是疑似被撤回（un-revoke）。

同一輪也查 gateway 的存取日誌（`log_type:"federation_audit"`）：撤銷該生效之後，帶著那個 token 的請求還有沒有被轉送到後端。寬限是 `projectionGraceSeconds` 加 `skewMarginSeconds`，預設共 300 秒。

查詢或讀檔失敗時，這一輪不更新結果，也不回報「沒問題」。

### 指標（`/metrics`，port 9099）

| 指標 | 型別 | 意義 |
|---|---|---|
| `federation_revocation_tamper_suspected` | gauge | 上一輪疑似被撤回的 token 數 |
| `federation_revocation_last_reconcile_timestamp_seconds` | gauge | 最後一次**成功**對帳的時間 |
| `federation_revocation_reconcile_errors_total` | counter | 失敗的對帳次數 |
| `federation_revocation_events_checked` | gauge | 上一輪比對的事件數 |
| `federation_revocation_events_dropped` | gauge | 上一輪解析不了的撤銷事件數。**非零就要查**：tenant-api 的事件格式變了，對帳正在漏看；目前沒有專屬告警 |
| `federation_revocation_channel_up` | gauge | 近 30 分鐘看得到 tenant-api 的心跳為 1，否則 0。查詢失敗時保留前值，不會寫 0；新部署在首次成功對帳前為 0 |
| `federation_revocation_heartbeats_seen` | gauge | 近 30 分鐘的心跳筆數，健康時約 5–6。只供除錯，告警看的是 `channel_up` |
| `federation_revocation_live_set_rejected_lines` | gauge | reconciler 讀到的 `revoked.txt` 裡有幾行壞掉。只計數，不回報內容 |
| `federation_revocation_token_accepted` | gauge | 近 24 小時內，撤銷該生效之後還被放行過的 token 數 |
| `federation_gateway_revoked_set_reload_rejected` | gauge | 近 10 分鐘 gateway 自報「拒載」的次數 |
| `federation_gateway_revoked_set_missing` | gauge | 近 10 分鐘 gateway 自報「檔案不存在」的次數 |
| `federation_gateway_revocation_load_errors` | gauge | 近 10 分鐘 gateway 自報「讀取失敗」的次數 |

## gateway 沒有新撤銷集時，擋得住什麼

處置前先弄清楚 gateway 此刻的狀態。每個 Envoy worker 各自載入撤銷集，所以同一個 pod 裡也可能不一致。

| 狀態 | 誰會落在這裡 | 後果 |
|---|---|---|
| **凍結在舊集合** | 曾成功載入過的 worker | 舊集合裡的 token 仍回 403；那次載入**之後**發出的撤銷都不生效 |
| **冷啟動，手上是空的** | 從沒成功載入過的 worker（pod 剛起來就遇到壞檔、缺檔） | **每個已撤銷的 token 都放行**，直到 token 自己到期（最長 4 小時）。chart 設 `revokedSet.onMissing: deny` 時改為所有請求回 503 |

只要檔案還沒修好，任何重啟、擴容、節點驅逐都會製造冷啟動。所以順序永遠是**先修檔案，再重啟 pod**。

**怎麼判斷有沒有冷啟動**：列出 pod 啟動時間，比對 gateway 日誌裡第一次出現該警告的時間。

```bash
kubectl -n <ns> get pod -l app.kubernetes.io/name=federation-gateway \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,NODE:.spec.nodeName
```

只要有任一 pod 在第一次警告**之後**才啟動，或兩者相距在一個 `reloadIntervalSeconds`（預設 30 秒）內，就當成冷啟動處理。

## 告警處置

### `FederationRevocationTamperSuspected`（critical）

日誌說某個 token 已撤銷、還沒過期，但它不在現存撤銷集裡。

**先知道這條告警的四個性質**：

1. 它說的是「過去 1 小時內偵測到過」。你接手時原始指標可能已經是 0，那不代表誤報，也不代表修好了。
2. 修好之後它最多再響 1 小時。
3. **響著的期間，再發生一次撤回不會有新的通知**：它是全平台單一一條告警，預設 12 小時才重發一次。所以處置期間要盯原始指標 `federation_revocation_tamper_suspected`，不要用「沒有新通知」判斷情況穩定。
4. 對帳每 300 秒取樣一次，短於一輪的撤回可能完全沒看到，沒響不代表沒發生。那段時間 token 有被拿來用的話，[`FederationRevokedTokenAccepted`](#federationrevokedtokenacceptedcritical) 會響。

**處置**：

1. **拿到 token_id**：查 VictoriaLogs 近 24 小時的 `log_type:"federation_evidence" AND event:"federation_token_revoked"`；reconciler 的 pod 日誌也會印 `TAMPER SUSPECTED: ...`。
2. **對照現存撤銷集**：

   ```bash
   kubectl -n <ns> get cm tenant-federation-store -o jsonpath='{.data.revoked\.txt}'
   ```

   - **token 都在，而且是剛剛才合法撤銷的** ⇒ 誤報，跳到下方〈投影延遲造成的誤報〉。
   - **真的不見了** ⇒ 當成資安事件處理，繼續。
3. **把撤銷補回去**：
   - 這份 ConfigMap 是執行期狀態，不在 git 裡。撤銷時 token 的簽發紀錄已被移除，所以 portal 找不到它、不能再撤銷一次。
   - 第 1 步的事件帶有 `token_id` 與 `expires_at`，用下面的指令補回。它把這筆加進 `store.json`，並重建 gateway 讀的 `revoked.txt`：

   ```bash
   kubectl -n <ns> get cm tenant-federation-store -o json \
     | jq --arg id "<token_id>" --arg exp "<expires_at>" '
         .data["store.json"] |= (fromjson
           | .revoked = ((.revoked // []) + [{token_id: $id, expires_at: $exp}])
           | tojson)
         | .data["revoked.txt"] = ([.data["store.json"] | fromjson | .revoked[].token_id + "\n"] | add)' \
     | kubectl replace -f -
   ```

   - 用 `replace`，不要用 `edit` 或 `patch`：中途有人撤銷別的 token 時，`replace` 會回 Conflict（重跑即可），另外兩種可能把那筆新撤銷蓋掉。
   - 被撤回的 token 太多、或無法確定範圍時，改走[緊急汰換簽章金鑰](federation-key-rotation-runbook.md#3-緊急汰換私鑰疑似外洩)。
4. **找寫入者**：查 Kubernetes 稽核日誌看誰寫過 `tenant-federation-store`（[怎麼設定與查詢](../cross-tenant-configmap-hardening.md)）。本告警防的是**拿著 tenant-api 合法身分**的寫入，「非平台身分寫入」類的告警可能看不到；要一併檢查 tenant-api 本身是否被入侵。
5. **需要聯絡租戶時**：事件只有 token_id。`tenant-federation-history` ConfigMap 的 `history.json` 可用 token_id 查出租戶（預設保留 7 天，盡力保存，查不到屬正常）。
   - 它跟撤銷集是同一個寫入者，**不是證據**：不能用它判定有沒有被撤回。
   - 不要把租戶識別碼寫進工單。
6. **收工條件**：原始指標維持 0 至少兩個對帳週期（10 分鐘以上）。

**投影延遲造成的誤報**：合法撤銷的事件已經可以比對了，但 reconciler 自己掛載的那份檔案還沒更新，看起來就像被撤回。

- 特徵：緊跟著一次合法撤銷，而且下一輪對帳就自己消失。
- 處置：把 `reconcile.projectionGraceSeconds`（預設 180 秒）調到確定大於該叢集 ConfigMap 傳播的最壞時間。先看 kubelet 的 `syncFrequency`；`configMapAndSecretChangeDetectionStrategy` 若不是預設值，還要多算一個 TTL。

### `FederationRevokedTokenAccepted`（critical）

gateway 的存取日誌顯示，某個 token 在撤銷該生效之後還被放行過。**當作資料已經送出去了**：這條告警只發現，不阻擋。

可能是撤銷被移除過（也許已經放回去，此時 `FederationRevocationTamperSuspected` 完全不響），也可能是某個 gateway pod 沒有在用現在的撤銷集。

1. **拿到 token_id**：reconciler 的 pod 日誌印 `REVOKED TOKEN ACCEPTED: ...`。
2. **看它被用在哪**：查 VictoriaLogs 的 `log_type:"federation_audit" AND token_id:"<token_id>" AND upstream:*`，時間從撤銷事件的 `_time` 起算（更早的是撤銷前的正常使用）。每筆有時間、查詢內容、`status` 與 `pod_name`；`status` 是 200 的就是外洩範圍。
3. **對照現存撤銷集**（上一節第 2 步）：
   - 先看撤銷事件的 `expires_at`。**已經過期的**，tenant-api 會正常清掉，不在清單裡不代表被撤回，也不用補；直接看下面 `pod_name` 那一點。
   - 還沒過期卻不在 ⇒ 照上一節第 3 步補回去，再照第 4 步找寫入者。
   - 還在 ⇒ 看放行的是不是集中在同一個 `pod_name`。是的話，那個 pod 沒載入現在的清單，對照 `FederationGateway*` 告警處理；不是的話，當成「移除過又放回去」，照上一節第 4 步找寫入者。
4. **誤報的樣子**：放行時間都落在撤銷後幾分鐘內。這代表該叢集的 ConfigMap 傳播比寬限慢，或 gateway 的 `revokedSet.reloadIntervalSeconds` 調大過；把 `reconcile.projectionGraceSeconds` 調大。

**什麼時候會停**：撤銷滿 24 小時的時候，修好了也一樣。這段期間又多一個 token 不會再通知，所以先確認範圍再靜音，並盯著原始指標 `federation_revocation_token_accepted`。

### `FederationGatewayRevokedSetMissing`（critical）

gateway 自報撤銷清單檔案不存在。可能是裝錯 namespace，也可能是攻擊者刪掉或卸載了它，兩者長得一樣。

**1. 看警告的後半句，判斷現在擋不擋得住**：

| 警告後半句 | 狀態 |
|---|---|
| `keeping the last loaded set (onMissing=keep) — …`（`deny` 時括號內是 `onMissing=deny`） | 凍結在舊集合 |
| `no set was ever loaded, so enforcing an EMPTY set (onMissing=keep) — …` | 冷啟動：已撤銷的 token 全部放行 |
| `no set was ever loaded, so every request is refused with 503 (onMissing=deny)` | 冷啟動：所有聯邦請求回 503 |
| `enforcing an EMPTY set (onMissing=allow) — …` | 撤銷集被清空：已撤銷的 token 全部放行 |

手查：`log_type:"gateway_operational" AND (app:"envoy" OR app:"federation-store-preflight") AND "federation: revoked-set missing"`

**2. 看是誰發的警告**：

| 來源 | 什麼時候發 | 代表 |
|---|---|---|
| `app:"envoy"` | 有請求進來時才發；沒有流量就永遠不發 | 執行中看到檔案不在 |
| `app:"federation-store-preflight"` | 每次 pod 啟動時發**一次** | 開機當下掛載點就是空的 |

preflight 只發一次，所以一小時後告警會自己 resolve，**問題可能還在**。要確認修好，重跑上面的手查，或看 `kubectl logs <pod> -c federation-store-preflight`：掛載正常、且 store 已由 2.9.20 以上的 tenant-api chart 寫過時，它完全沒有輸出。

**3. 分辨成因**：

```bash
kubectl -n <gateway 的 ns> get cm tenant-federation-store
```

| 看到 | 成因 | 處置 |
|---|---|---|
| 不存在 | namespace 裝錯。pod 只掛得到自己 namespace 的 ConfigMap；新裝或剛改過拓撲就響，幾乎都是這個 | tenant-api 的 `federation.store.namespace` 改成 gateway 與 reconciler 所在的 namespace，三者必須相同。⛔ **已經簽發過 token 時這是搬資料，不是改設定**：先照 `helm/tenant-api/values.yaml` 該欄位註解的步驟複製舊 ConfigMap 再改，否則新 namespace 是空的，所有既有撤銷失效。用 `helm template` 或 Argo CD 部署時不會有任何東西擋你 |
| 存在但沒有任何 key | tenant-api chart 早於 2.9.20，而且還沒寫過 | 無害，升級 chart 後消失 |
| 只有 `.chart-managed` 一個 key | 還沒有任何 token 寫入過 | 正常，第一次簽發後就有 `revoked.txt` |
| 有 `store.json`，但 `revoked.txt` 這個 key 不見 | **有人繞過 tenant-api 動過它**：tenant-api 每次寫入都會重生這個 key，不可能刪掉它 | 當成資安事件。先恢復：從 `store.json` 的 `revoked[].token_id` 重建 `revoked.txt`，並用撤銷事件日誌核對 `store.json` 沒有少。再查 Kubernetes 稽核日誌看誰寫過 |
| 兩個 key 都在 | 掛載被改或 pod 沒掛到 | 查 gateway pod 的 volume 設定，也要查是誰改了 Deployment |

只有 Envoy 的警告、沒有 preflight 的，代表啟動時是好的、後來才變空，比較像被人刪掉。

preflight 若印的是 `sentinel … is absent but … carries data`，那不是本告警：不是 tenant-api chart 還沒升到 2.9.20，就是掛到舊拓撲留下的孤兒 ConfigMap（`helm uninstall` 不會刪它）。孤兒會讓撤銷集凍結，要看 `FederationRevocationTamperSuspected`。

**4. 評估曝險**：從第一筆警告到修好為止，冷啟動 worker 上所有已撤銷、未過期的 token 都能用。修好後 gateway 在下一個 `reloadIntervalSeconds`（預設 30 秒）內重新載入。必要時[輪替簽章金鑰](federation-key-rotation-runbook.md#3-緊急汰換私鑰疑似外洩)強制失效。

不要用 `FederationRevocationTamperSuspected` 有沒有響來判斷嚴重度：近 4 小時沒有撤銷時它不會響，但曝險一樣存在。

### `FederationRevocationLiveSetRejected`、`FederationGatewayRevokedSetReloadRejected`（皆 critical）

`revoked.txt` 裡有一行不符合 token-id 格式。gateway 遇到壞行會**整份拒載**、沿用前一份，所以壞行出現之後發出的撤銷全部不生效。

| 告警 | 誰看到的 | 注意 |
|---|---|---|
| `FederationRevocationLiveSetRejected` | reconciler 讀自己掛載的檔案 | 壞行不修就一直響 |
| `FederationGatewayRevokedSetReloadRejected` | gateway 自己的日誌 | 看過去 1 小時；gateway 有流量才會重載，所以會斷斷續續 |

兩邊掛載的是同一份 ConfigMap 的不同副本，更新時間不同，**任一條都可能單獨響**。看到一條就把另一條一起查。

日誌長相：gateway 印 `federation: revoked-set rejected: line does not match the token-id contract; keeping the previously loaded set`；reconciler 印 `revoked.txt: N line(s) rejected by the token-id contract`。

手查：`log_type:"gateway_operational" AND app:"envoy" AND "federation: revoked-set rejected"`

**處置**：

1. **先排除冷啟動**（[怎麼判斷](#gateway-沒有新撤銷集時擋得住什麼)）。是冷啟動就優先把 `revoked.txt` 恢復成合法內容（先確認壞行原本是哪個 token，不要直接刪掉它；改法見第 4 步），**再**重啟 pod；先重啟只會再撞一次同一份壞檔。
2. **看 `FederationRevocationTamperSuspected` 有沒有同時響**：有，代表壞行原本是一個真的被撤銷過的 token，以那一節為主線。沒響**不代表沒事**：它比對日誌與檔案，而新撤銷確實在檔案裡，只是 gateway 沒載入。
3. **找誰寫壞的**：tenant-api 寫入前會檢查格式，不會產生壞行。來源只可能是直接改 ConfigMap 的人或自動化、檢查上線前留下的舊資料，或有寫入權的攻擊者。查 Kubernetes 稽核日誌。
4. **清理**：必須由人確認該 token 已過期、或本來就不該在清單裡，才**同時**改 `store.json` 與 `revoked.txt`（一樣用[上面的 `kubectl replace` 方式](#federationrevocationtampersuspectedcritical)）。只改 `revoked.txt`，下一次寫入會從 `store.json` 重生而蓋回來；只改 `store.json`，gateway 要等到下一次寫入才恢復。

⛔ 不要寫任何「順手清掉壞行」的自動化。壞行留著才是安全的一邊：它持續被偵測端看到，gateway 也持續擋著舊集合。

### `FederationRevocationReconcileStale`（critical）

reconciler 超過 30 分鐘沒有成功對帳，或指標整個消失。偵測端瞎了，這段時間的撤回不會被發現。

1. `kubectl -n monitoring get deploy federation-reconciler`：pod 還在嗎？
2. 看 pod 日誌有沒有 `reconcile pass failed (fail-closed...)`，它會帶失敗原因。
3. 確認 VictoriaLogs 連得到，而且帳密正確（[平台日誌 runbook §1.3](platform-log-aggregation-runbook.md#13-消費端收到-401-時的症狀與處置)）。
4. pod 反覆 OOMKilled：每輪會把 24 小時的事件整包讀進記憶體。查是不是有人大量灌撤銷，再考慮調高 `resources.limits.memory`。

新部署在首次成功對帳前指標為 0，告警有 10 分鐘寬限。

### `FederationRevocationEvidenceChannelDown`（critical）

日誌庫連得到，但看不到 tenant-api 的心跳。撤銷事件走同一條路，所以偵測端正對著空資料說「沒事」：其他告警都不會響，因為「沒有事件」本來也是正常狀態。

依序查，任一步都可能直接結案：

1. **`FederationRevocationReconcileStale` 也在響嗎？** 是就先修它。日誌庫短暫連不上不會觸發本告警，只會保留前值。
2. **tenant-api 還在發心跳嗎？**

   ```bash
   kubectl -n tenant-api logs deploy/tenant-api | grep federation_revocation_channel_heartbeat
   ```

   沒有的話檢查：日誌等級要是 Info 或更低（Warn 會把心跳與撤銷事件一起濾掉）；federation 有沒有啟用（`--federation-key`，沒啟用就不發）；`--federation-heartbeat-interval` 有沒有被調到接近或超過 30 分鐘。
3. **Vector 還收得到嗎？** `helm/vector` 的 `source.extraLabelSelector` 要涵蓋 tenant-api 的 `app.kubernetes.io/name`；`evidenceChannel.events` 要列出 tenant-api **實際輸出**的事件名。tenant-api 改了事件名或欄位名，症狀跟本告警一模一樣，所以先比對實際輸出再改 values。
4. **日誌庫裡有沒有？** 查 `log_type:federation_evidence`。空的 ⇒ 通道斷了，回第 2、3 步。有資料 ⇒ 問題在 reconciler 的查詢（`--heartbeat-lookback`、`--settle`，或 `log_type` 的值變了）。
5. **看 `federation_revocation_heartbeats_seen` 的形狀**：從 6 慢慢降 ⇒ 偶爾掉列或心跳週期變長；瞬間歸零 ⇒ 改名、selector 不符，或 pod 不在。

`evidenceChannel.events` 若只留心跳、拿掉 `federation_token_revoked`，通道會顯示健康而撤銷事件全被丟掉。改那份清單要做安全審查。

### `FederationGatewayRevocationLoadFailure`（warning）

gateway 讀 `revoked.txt` 失敗（檔案存在但讀不到）。

| | 本告警（`reload failed`） | 拒載（`rejected`） |
|---|---|---|
| 發生什麼 | 清單**讀不到** | 清單讀到了，但**內容被拒** |
| gateway 狀態 | 凍結；冷啟動則是空的 | 相同 |
| 第一步 | 修掛載或 ConfigMap | 查誰寫壞了內容 |

1. 查 gateway 的 `revoked.txt` 掛載與 `tenant-federation-store` ConfigMap。
2. 只在 pod 啟動或重新掛載時出現一下，多半是瞬態。**持續**失敗要懷疑掛載被動了手腳。
3. 排除冷啟動（[怎麼判斷](#gateway-沒有新撤銷集時擋得住什麼)）。

手查：`log_type:"gateway_operational" AND app:"envoy" AND "federation: revoked-set reload failed"`

## 它保證不了什麼

- **只能發現，不能證明或阻止**。它防的是 tenant-api 被入侵；日誌庫或整個叢集被攻破就失效。
- **剛啟用的前 4 小時有盲區**：啟用前的撤銷沒有事件，被撤回也看不到。
- **極小的丟事件窗**：撤銷寫入後、事件送出前 pod 剛好硬死，那個 token 就沒有對照依據。已接受的風險。
- **`FederationRevokedTokenAccepted` 要看得到 gateway 的存取日誌**：那份日誌沒進 VictoriaLogs 時（例如 `source.extraLabelSelector` 沒選到 gateway），它永遠是 0，而且沒有別的訊號會說。
- **心跳只證明通道是通的**，不證明撤銷事件一定送得到。

完整清單見 [ADR-406 §後果與已知限制](../adr/406-detecting-a-silently-undone-federation-token-revocation.md)。

## 上線前 chaos 驗證

推正式環境前在實驗叢集跑一輪。Grafana 看板見 [`grafana-dashboards.md`](../grafana-dashboards.md)。

| 場景 | 怎麼注入 | 應該看到 |
|---|---|---|
| **1. 檔案不見** | 刪掉或卸載 gateway 的 `revoked.txt` key | `federation_gateway_revoked_set_missing` 上升，5 分鐘後 critical，復原後回落。刪之前已撤銷的 token 仍回 403；刪之後才重啟的 pod 依 `onMissing` 放行（`keep`）或回 503（`deny`） |
| **1b. 讀取失敗** | 在讀取途中抽換 volume 很難構造；只驗告警鏈路時直接對指標灌值 | `FederationGatewayRevocationLoadFailure` |
| **2. 日誌庫連不上** | 停 VictoriaLogs Service，或用 NetworkPolicy 擋 egress | `reconcile_errors_total` 上升、`last_reconcile_timestamp_seconds` 停住、`ReconcileStale` 觸發。**反向**：`channel_up` 維持前值，`EvidenceChannelDown` 不因此觸發 |
| **3. 事件格式變了** | 注入缺欄位的 `federation_token_revoked` 測試事件 | `events_dropped` 上升 |
| **4. 告警抖動** | 確認 300 秒對帳與 Prometheus 抓取間隔 | 告警不在 `for:` 邊界忽響忽停；必要時調整間隔 |
| **4b. 短暫撤回** | 從撤銷集移除一個未過期 token，再放回。要穩定重現就讓間隔超過一輪（例如 360 秒以上）；短於 300 秒時有沒有取樣到看運氣，單次沒響不算壞掉 | 原始指標單輪非零，`TamperSuspected` 觸發並持續約 1 小時。**反向**：完全不動撤銷集時不得觸發 |
| **4c. 合法撤銷** | 正常撤銷一個 token，不做任何竄改 | `tamper_suspected` 全程為 0。非零就照〈投影延遲造成的誤報〉調整 |
| **4d. 撤回後使用** | 撤銷一個未過期 token 並等 6 分鐘；從撤銷集移除它，等 gateway 放行一次，再放回去 | 一到兩輪對帳內 `federation_revocation_token_accepted` 變 1、`FederationRevokedTokenAccepted` 觸發。**反向**：撤銷後只拿到 403 的 token 不得計入 |
| **5. 通道斷掉（必跑）** | 任選其一：停 tenant-api（`kubectl -n tenant-api scale deploy/tenant-api --replicas=0`）；把 `source.extraLabelSelector` 改回只選 gateway；把 `evidenceChannel.events` 的心跳改成不存在的名字（最像真實故障） | `heartbeats_seen` 在 30 分鐘內降到 0、`channel_up` 變 0，再 15 分鐘後告警。復原後一輪對帳內（300 秒）回到 1 |

場景 5 的第三種注入在 `vector_component_discarded_events_total` 上看不出來，因為該元件平常就幾乎全丟（[平台日誌 runbook §8.7.5](platform-log-aggregation-runbook.md#875-federation_evidence-的丟棄數本來就很高)）。
