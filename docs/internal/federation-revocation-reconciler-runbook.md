# Federation 撤銷 reconciler — 運維 / IR runbook

> ADR-406 §偵測主體（#924）的偵測端。搭配 [ADR-406](../adr/406-detecting-a-silently-undone-federation-token-revocation.md) 讀。

## 這是什麼

一支長駐 **Deployment**（`helm/federation-reconciler`，跑 da-tools image 內的 `_federation_revocation_reconciler.py`），週期性把**撤銷事件日誌**（VictoriaLogs，`log_type:"federation_evidence" AND event:"federation_token_revoked"`——#1237 起限定串流，與 heartbeat canary 同類別）跟 **live 撤銷集**（`tenant-federation-store` ConfigMap 的 `revoked.txt`，以唯讀 volume mount）對帳，偵測 **un-revoke**（有寫入權的攻擊者把未過期的撤銷偷偷刪掉），並用 `/metrics` 暴露給 Prometheus。

- **為何 Deployment 非 CronJob**：平台無 Pushgateway/textfile/vmalert，短命 CronJob 無法被 scrape；exporter + `up` liveness 才是 Prometheus-native。
- **為何 mount 讀而非 API**：kubelet projection＝真·source-of-truth 直讀、不經可能被 compromise 的 tenant-api、且免 RBAC（ADR-406 §偵測主體）。
- **fail-closed**：VictoriaLogs 查詢或 `revoked.txt` 讀失敗 → 增 error counter、**不刷 `last_reconcile_ts`**（讓 staleness 告警觸發），**絕不誤報 all-clear**。

## 指標（`/metrics`，port 9099）

| metric | 型別 | 意義 |
|---|---|---|
| `federation_revocation_tamper_suspected` | gauge | 目前疑似 un-revoke 的 token 數 |
| `federation_revocation_last_reconcile_timestamp_seconds` | gauge | 最後一次**成功**對帳的 unix 時間（fail-closed 不刷新）|
| `federation_revocation_reconcile_errors_total` | counter | 失敗的對帳次數 |
| `federation_revocation_events_checked` | gauge | 上輪對帳的事件數 |
| `federation_revocation_events_dropped` | gauge | 上輪有 `federation_token_revoked` 標記卻解析失敗的 row 數（**非零＝tenant-api 事件 schema drift**，對帳覆蓋被侵蝕）|
| `federation_gateway_revocation_load_errors` | gauge | 近窗（~10m）gateway 撤銷清單讀取失敗數（讀取失敗＝沿用前一份；冷啟動 worker 為 fail-open）|
| `federation_revocation_channel_up` | gauge | **證據通道 liveness**（ADR-406 §證據通道 / #1234）：窗內（30m）看到 tenant-api 心跳 canary＝1，否則 0。⛔ 查詢失敗**不會**把它寫 0（fail-closed，保留前值）——「問不到」不等於「通道死了」。fresh deploy 首次成功對帳前為 0（告警 `for:15m` 即寬限窗）|
| `federation_revocation_heartbeats_seen` | gauge | 窗內心跳筆數（除錯 / chaos 驗證用；健康時約 5-6＝5m 週期落進 30m 窗）。**告警訊號是 `channel_up`，不是這個**；這個用來看「衰減中」vs「已斷」|
| `federation_revocation_live_set_rejected_lines` | gauge | **執行面凍結——成因側**（#1235 / TRK-349）：掛載的 `revoked.txt` 中違反 token-id 行契約的行數，以**本行程讀到的檔案**為準。非零＝gateway 正在**拒載整份**撤銷集。只計數，**永不**回報行內容（ADR-406 §事件不帶租戶識別碼）|
| `federation_gateway_revoked_set_reload_rejected` | gauge | **執行面凍結——gateway 自述**（#1235 / TRK-349）：近窗（~10m）從 **gateway 自己的 log stream** 讀回的拒載 warn 數（查詢以 `log_type:"gateway_operational"` 限定串流）。與上一列**觀測不同平面**（兩端讀的是同一份 ConfigMap 的不同 kubelet 投影、時間點也不同），故**兩者皆需要**、任一可單獨非零 |
| `federation_gateway_revoked_set_missing` | gauge | **撤銷清單檔案不見了**（#1236 / TRK-350）：近窗（~10m）gateway 自報「撤銷清單檔案不存在」的 warn 數。**兩個產生者**（#1316）：Envoy 容器（請求路徑觸發，無流量就不發）與 `federation-store-preflight` init container（**每次 pod 啟動發一次**，訊息帶要修的 namespace）。⚠️ 後者是單發訊號 ⇒ 鎖存窗過後告警會**自行 resolve 而問題仍在**。⛔ 預設（`revokedSet.onMissing: keep`，#996）下曾載入過的 worker 沿用最後一份撤銷集，與上面兩列同屬「凍結在舊集合」；從沒載入過的 worker 或 `onMissing: allow` 則手上什麼都沒有——每個已撤銷 token 都被放行至 TTL。分辨看 warn 後半句（見 `FederationGatewayRevokedSetMissing` 一節）。這是 ADR-406 §相鄰破口 點名的攻擊形態（刪／卸載 projected key），也是 namespace 錯配的長相（#1313）|

## 告警與 IR

### `FederationRevocationTamperSuspected`（critical）
**意義**：log 說某 token 已撤銷且未過期，但它不在 live 撤銷集 → 疑似 un-revoke。
⛔ **本告警自 #1238 起為鎖存式**（`max_over_time(...[1h]) > 0`）。三件事必須先知道，否則會誤判現場：
1. **它說的是「過去 1 小時內曾經偵測到」，不是「此刻仍然成立」。** 你接手時 gauge 很可能已經是 0——那是正常的，不代表誤報，也不代表已修復。要看當下狀態請直接查 `federation_revocation_tamper_suspected`（未鎖存的原值）。
2. **修好之後告警不會立刻消**，最多續燒 1 小時（鎖存窗＝最短復歸時間，刻意如此：一條 critical 安全訊號不該在有人確認之前自己消失）。**不要因為它還在燒就以為沒修好。**
3. **它不保證偵測到了每一次 un-revoke。** 對帳每 300s 一輪，短於一輪的竄改窗可能完全沒被取樣。看到這條＝至少有一次被抓到；沒看到 ≠ 沒發生過。詳 ADR-406 §鎖存告警與取樣盲區。
4. ⛔⛔ **鎖存期間，後續的 un-revoke 不會產生新的 page——這是本告警最容易害死人的性質，處置時務必照下面做。** 這個指標是**平台全域、零 label** 的，所以無論偵測到幾次、涉及哪些 token，Alertmanager 看到的永遠是**同一個** alert instance。它已經在 firing，於是第二次攻擊既不會觸發 `group_interval` 的新通知，也要等到 `repeat_interval`（預設路由為 **12h**）才會再響一次。
   - ⚠️ **但這不等於「瞎了」**：偵測本身照常運作，`federation_revocation_tamper_suspected` 的**原始序列**與 Grafana 看板會如實反映每一輪的結果。失去的是**通知**，不是偵測。
   - ⇒ **IR 規則**：本告警 firing 期間，**以原始 gauge（未鎖存）為現場訊號**，不要用「沒有新的 page」判斷情況已穩定。處置完成後**繼續盯著原始序列至少兩個對帳週期（≥10 分鐘）**，確認它維持在 0 之後再收工。
   - **為什麼不用「加 `token_id` label 讓每個 token 成為獨立 alert」解決**（外審建議、已評估否決）：`reconcile()` 回報的是**所有**未過期且不在 live set 的 token，所以在撤銷集被清空這個**本告警的主場景**（#1236 / #1313）下，label 基數等於當時全部有效撤銷數——偏偏在最需要它的時候爆炸。加上 `render()` 是手寫平面文字（無 client library）、promtool fixture 與看板兩份副本全用 bare selector（加 label 後測試仍全綠＝假保護），以及改 alert identity 會位移既有的 Alertmanager grouping／silence。真正的解在 #1322 的事件驅動偵測。

**IR**：
1. 查 VictoriaLogs 拿 opaque token_id：用 `log_type:"federation_evidence" AND event:"federation_token_revoked"` 過濾近 24h（與 reconciler 同一支查詢；#1237 起加 `log_type` 限定，避免比對到非權威來源灌入的同名事件）（reconciler pod log 也會印 `TAMPER SUSPECTED: ...`）。
2. **租戶去識別化**：log 只有 token_id（ADR-406 §事件不帶租戶識別碼）；撤銷時 tenant-api 會把該 token 的簽發紀錄從 store 移除，所以 store 查不回租戶。保留期內（預設 7 天）可從 `tenant-federation-history` ConfigMap（`history.json`，以 token_id 找）**輔助**查出租戶以便聯絡；⛔ 那份歷史與撤銷集同一個寫入者，**不是證據：不得以它有沒有某筆撤銷來判定是否發生 un-revoke**，判定只看第 1 步的日誌與第 3 步的 diff；查不到也是預期內（盡力保存、有上限）。直接讀 `history.json` 可能看到超過保留期、還沒被下一次寫入清掉的紀錄；API 不回傳這些，但拿來查租戶一樣可用。**別**把租戶識別碼寫回工單。
3. diff live store vs git 歷史；若確為惡意刪除，從 git 還原該撤銷（break-glass 見 governance-security.md）。
4. 併查 #926 audit（是否有非平台身份寫 ConfigMap）——但本告警的威脅是**帶合法 SA 身份**的寫入，#926 可能看不到。
5. ⚠️ **若 diff 顯示那些 token 其實都在 store 裡、而且是剛剛才合法撤銷的 → 這是投影延遲造成的假陽性，不是攻擊。** 成因：撤銷事件已可對帳，但 reconciler 自己那份 kubelet ConfigMap 投影還沒更新，於是合法撤銷讀起來像 un-revoke。**判別**：該 token 在**下一輪**對帳就會消失（不需要任何人動手），且時間點緊跟著一次合法撤銷。**處置**：查目標叢集 kubelet 的 `syncFrequency` 與 `configMapAndSecretChangeDetectionStrategy`（後者若為非預設的 `Cache`，傳播上界要再加一個 TTL），把 `reconcile.projectionGraceSeconds` 調到**確定大於該叢集的最壞傳播時間**並留餘裕；預設 180s 是照 Kubernetes 預設行為（sync 週期 60s 一級）取的，**叢集若把 sync 週期調大到分鐘級就會被擊穿**。⛔ 這件事在 #1238 之前不會發生：當時 `for: 5m` 順帶吸收掉了這種單輪假陽性，鎖存把那層免費保護拿掉了，所以它現在會直接 page。上線前請跑 §chaos 場景 4c 確認本叢集不會誤報。

### `FederationRevocationReconcileStale`（critical）
**意義**：reconciler 逾 30min 未成功對帳，或指標消失（pod down / 從未 scrape）→ **偵測本身瞎了**。
**IR**：`kubectl -n monitoring get deploy federation-reconciler` + 看 pod log 有無 fail-closed 訊息（`reconcile pass failed (fail-closed...)`）+ 確認 VictoriaLogs 可達。fresh deploy 時 `last_reconcile_ts` 初始為 0（stale-by-default），首次成功對帳前有 `for:10m` 寬限。

### `FederationRevocationEvidenceChannelDown`（critical）

**意義**：reconciler 在**可達的** VictoriaLogs 裡看不到 tenant-api 心跳 canary → 證據通道（tenant-api log → Vector `origin_split` → `federation_evidence` transform → VictoriaLogs）**斷了**，un-revoke 偵測正在對著**空 feed** 報 all-clear。

⛔ **這是「偵測本身瞎了」，不是 log 管線的小毛病**。少了這條告警，空通道與「這段時間沒發生撤銷」**觀測上完全相同**：`TamperSuspected` 永遠不會觸發（沒有事件可比對）、`ReconcileStale` 也保持綠（對帳每輪都「成功」、`last_reconcile_ts` 照刷）。證據通道接通之前就是這個狀態（#1234）。

**IR**（依序，每步都能單獨結案）：

1. **producer 還在發嗎**：`kubectl -n tenant-api logs deploy/tenant-api | grep federation_revocation_channel_heartbeat`。沒有 → 檢查 (a) log level 是否 ≤ Info（Warn+ 會靜默濾掉，與撤銷事件同一約束）；(b) federation 是否啟用（canary 與 orphan detector 同綁 `--federation-key`，關掉 federation 就不發——這是刻意的：沒有 producer 時不該報「通道健康」）；(c) `--federation-heartbeat-interval` 是否被調到接近/超過 reconciler 的 30m 查詢窗。
2. **Vector 還選得到這個 pod 嗎**：`helm/vector` 的 `source.extraLabelSelector` 必須涵蓋 tenant-api 的 `app.kubernetes.io/name`，且 `evidenceChannel.events` 必須仍列 tenant-api **實際輸出**的事件名。⚠️ **producer 端改名（slog 重構 / 欄位改叫 `event_type` / 事件名改字）的長相與本告警一模一樣**——先比對實際輸出再改 values。
3. **store 裡到底有沒有**：對 VictoriaLogs 下 `log_type:federation_evidence`。空集合＝確認通道斷（回到步驟 1-2）；**有資料卻仍告警**＝問題在 reconciler 的查詢面（`--heartbeat-lookback` / `--settle` 窗、`log_type` 值漂移），不在通道。
4. **看 `federation_revocation_heartbeats_seen` 的形狀**（dashboard「Heartbeat canary」panel）：從 6 緩降＝偶發丟列或 producer 週期被拉長；**斷崖式歸零**＝改名 / selector / pod 不在了。
5. **併發 `ReconcileStale`？** 那多半是 VictoriaLogs 不可達，而**不是**通道斷——查詢失敗走 fail-closed，`channel_up` 保留前值，所以本告警若同時響，是「前一輪就已經 0」而非本輪失敗造成。先修可達性再回頭看本條。

⚠️ **本告警不會因 VictoriaLogs 短暫不可用而誤報**：心跳查詢在 `reconcile_once` 既有的 fail-closed try 區塊內，失敗即 early-return、不碰 `channel_up`。

### `FederationGatewayRevocationLoadFailure`（warning）
**意義**：gateway 讀不到 `revoked.txt`。讀取失敗**不會清空**撤銷集：每個 worker 沿用**上一次成功載入**的那份，其中的 token 仍被擋，但**那次載入之後發出的撤銷在讀取恢復前都不生效**（reload 掛在請求路徑上，安靜的 worker 上一次成功載入可能遠早於失敗發生的時間）。⛔ **冷啟動**：首次載入就失敗的 worker 沒有前一份可沿用、**不執行任何撤銷**，撤銷 token 在該 worker 上被放行至 ≤4h TTL——這是 ADR-406 具名 Risk Acceptance（fail-open）被觸發、變可見。
**IR**：查 gateway 的 `revoked.txt` projected-volume mount + `tenant-federation-store` ConfigMap；**持續**失敗（非 pod 啟動 / remount 瞬態）可能是 mount 遭竄改（DoS 防禦本身，見 [#996](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/996)）。真正的 fail-closed 降級是 #996 的 defer-with-trigger。

⛔ **本告警只吃「讀不到」那一句 warn**（`federation: revoked-set reload failed`）。gateway 另有**兩句**語意不同的 warn，各有自己的 gauge 與告警，見下（`revoked-set rejected` 與 `revoked-set missing`）。三句在 reconciler 端以「兩兩互不為子字串」的機械斷言釘住，所以不會互相吃到對方的 row。
手查 VictoriaLogs（與 reconciler 同一支查詢）：`log_type:"gateway_operational" AND app:"envoy" AND "federation: revoked-set reload failed"`（#1237 起限定串流類別＋Envoy 容器，排除同 pod 的 audit-metrics／logrotate sidecar 噪音；⚠️ 此限定只排除**合法** sidecar，非來源身分驗證——見 ADR-406 §偵測查詢只認平台標記的串流）。

### `FederationGatewayRevokedSetMissing`（critical；#1236 / TRK-350）

**意義**：gateway 自報撤銷清單檔案**不存在**——ADR-406 §相鄰破口 點名的攻擊形態（刪／卸載 projected key），也是 namespace 錯配的長相（#1313），因此是 critical。gateway 當下擋什麼取決於 chart 的 `revokedSet.onMissing`（#996），**看 warn 的後半句**分辨：

| warn 後半句 | 狀態 |
|---|---|
| `keeping the last loaded set (onMissing=keep) — revocations made after that load are NOT in force`（`deny` 時括號內是 `onMissing=deny`） | 預設。這個 worker 沿用最後一份撤銷集，仍在擋；之後發出的撤銷在檔案回來前不生效（stale but enforcing） |
| `no set was ever loaded, so enforcing an EMPTY set (onMissing=keep) — …` | worker 啟動時檔案就不在，沒有東西可沿用：**每個已撤銷 token 都被放行至 TTL（≤4h）** |
| `no set was ever loaded, so every request is refused with 503 (onMissing=deny)` | 同上但 fail-closed：這個 worker 對所有聯邦請求回 503 |
| `enforcing an EMPTY set (onMissing=allow) — …` | 相容模式：撤銷集被清空，**每個已撤銷 token 都被放行至 TTL** |

⛔ 檔案不見期間若有 pod 重啟或擴容，新起的 worker 落在第二（或第三）列——即使舊 worker 還在第一列。

**長相**：這句 warn 有**兩個產生者**（#1316 起），先分清是哪一個，因為它們的時間語意完全不同：

- **Envoy 容器**（`app:"envoy"`）：`federation: revoked-set missing: /etc/revoked/revoked.txt is absent; <後半句見上表>`。由 Lua 在**請求路徑**上發出（reload 掛在 `envoy_on_request` 內）⇒ **沒有流量就永遠不會出現**。
- **`federation-store-preflight` init container**（`app:"federation-store-preflight"`）：同一句 phrase 開頭，接的是 `… resolved to an EMPTY directory at startup, so this workload would enforce an EMPTY revoked set …`（`onMissing=deny` 的 gateway 實際是拒絕請求，這句訊息不分模式），後面**列出兩種它無法區分的成因（a) CM 不在該 namespace／(b) CM 在但還沒被寫過**）並附上分辨用的 `kubectl`。它在 **pod 啟動時發一次**，補的正是「錯配但閒置的 gateway 一句話都不發」那個洞。⛔ 它**刻意不宣告是哪一種**——從 pod 內部看不出來（見下方警語）。

手查：`log_type:"gateway_operational" AND (app:"envoy" OR app:"federation-store-preflight") AND "federation: revoked-set missing"`（來源限定的誠實邊界同 §fail-open 那條）。

⚠️ **本告警會在問題還在的情況下自行 resolve。** preflight 那一列是 per-pod-start 的**單發**訊號，鎖存窗（`max_over_time(...[1h])`）過去之後 gauge 回 0、告警 resolve——**「已 resolve」不等於「掛載已修好」**。要確認修好，回頭跑上面那條手查、或直接 `kubectl logs <pod> -c federation-store-preflight`（**掛載到、且該 store 已由 ≥2.9.20 的 tenant-api chart 寫過 sentinel** 時完全沒有輸出）。

⚠️ **反過來也要小心：preflight 那一列不保證錯配。** 它看得到的只有「掛載點是空的」，而 **kubelet 對「ConfigMap 不存在」與「ConfigMap 在但一把 key 都沒有」投影出來的目錄逐字相同**（真叢集實測）。後者是合法狀態——2.9.20 以前的 tenant-api chart 建的 store 完全沒有 `data`，而 `store.json` / `revoked.txt` 要到第一次寫入才出現。所以**收到這一列時先跑 `kubectl -n <ns> get cm tenant-federation-store`**：不存在＝錯配；存在但 `data` 為空＝生產端 chart 落後，無害，升上去就會消失。

**IR**：

1. **先分辨錯配 vs 攻擊**——這兩者長得一模一樣，但處置完全不同。**第一步：看有沒有 preflight 那一列**（`kubectl logs <gateway-pod> -c federation-store-preflight`）。有 ⇒ 掛載點在**開機當下**就是空的，把可能性縮到兩種（真的沒有那個 ConfigMap／有但還沒被寫過），**用 `kubectl -n <ns> get cm tenant-federation-store` 分辨，不要直接照訊息下結論**——preflight 從 pod 內部看不出差別。沒有那一列而只有 Envoy 那一列 ⇒ 掛載在**啟動時是好的**、之後才變空，那比較像帶外刪除，走第 2 步。接著查 store ConfigMap 是否存在於 **gateway 自己的 namespace**：ConfigMap 是 namespace-scoped，projected volume 只解析得到掛載 pod 自身 namespace 的那一個。tenant-api 的 `federation.store.namespace` 必須指向 gateway 與 reconciler 所在的 namespace（三方相等，見 [#1313](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1313)）。**新裝或剛改過拓撲就響 ⇒ 幾乎必然是錯配。**
   - ⛔ 還有第三種長相：preflight 印的是 `federation: store mount preflight: sentinel … is absent but … carries data`。那**不是**本告警（它不含 missing phrase、不進任何 gauge），意思是「掛載到的 store 沒有 chart 的 sentinel 但有資料」＝要嘛 tenant-api chart 還沒升到 2.9.20、要嘛掛到的是舊拓撲留下的**孤兒 ConfigMap**（`helm.sh/resource-policy: keep` 不會刪它）。孤兒的執行面是**凍結**而非空，該看的是 `FederationRevocationTamperSuspected`。
2. **ConfigMap 在、但 `revoked.txt` key 不見了** ⇒ 這是帶外寫入。合法路徑（tenant-api `revoke()`／任何 store 寫入）每次都會重生該 key，不可能刪掉它。併查 [#926](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/926) audit 看誰寫過 `tenant-federation-store`，並視為 incident 處理——ADR-406 §相鄰破口 正是把「刪／卸載 projected key」列為攻擊者在寫入路徑被封死後的下一步。
3. **確認曝險窗**：從第一筆這句 warn 到修復之間，**所有**已撤銷但未過期的 token 都可用。撤銷集復原後，gateway 於下一個 `reloadIntervalSeconds`（預設 30s）內重新載入。必要時縮短 token TTL 或輪替簽章金鑰以強制失效。
4. ⚠️ **不要**用 `FederationRevocationTamperSuspected` 是否同時響來判斷嚴重度：那條比對的是 audit log 與**檔案**，而檔案不見時它讀到空集，只有在窗內仍有未過期撤銷事件時才會響。近 4h 無撤銷 ⇒ 它保持綠，但本告警描述的曝險依然成立。

### `FederationRevocationLiveSetRejected` ／ `FederationGatewayRevokedSetReloadRejected`（皆 critical；#1235 / TRK-349）

**長相**：gateway 容器 log 出現 `federation: revoked-set rejected: line does not match the token-id contract; keeping the previously loaded set`；reconciler pod log 出現 `revoked.txt: N line(s) rejected by the token-id contract`。

**兩條告警分別是什麼**：

- **`FederationRevocationLiveSetRejected`**（`federation_revocation_live_set_rejected_lines > 0`, `for:10m`, critical）——**成因側**。本 reconciler 從掛載的 `revoked.txt` 讀到違反行契約的行。它看得到成因，但讀的是**自己那份 kubelet 投影**，未必等於 gateway 當下載到的那份。
- **`FederationGatewayRevokedSetReloadRejected`**（`max_over_time(federation_gateway_revoked_set_reload_rejected[1h]) > 0`, `for:10m`, critical）——**執行面自述**。直接從 gateway 自己的 log stream 讀回牠拒載了幾次。它不受上述投影／時間差影響，但對「沒產生那句 warn 的成因」是啞的。手查：`log_type:"gateway_operational" AND app:"envoy" AND "federation: revoked-set rejected"`（#1237 起限定，同上一段的誠實邊界）。
- ⛔ **兩者刻意不是冗餘**：各自在對方看不見的地方看得見，**任一可單獨非零**。看到其中一條就把另一條一起調出來看。
- **`for:10m` 的來由（#1238 更正）**：原本寫的是「reconcile 週期 300s，10m ＝一個完整週期再加等量餘裕；此條件是**持久性**的，窗開長不花任何成本」。⛔ **那個持久性論證只對 `LiveSetRejected` 成立**——它讀的是**檔案**，壞行不修就一直在。`ReloadRejected` 讀的是 ~600s 窗內的 log 列數、每 300s 重算，所以**單次拒載最多非零 600s，恰好等於 `for:10m`，實測永不觸發**（promtool：9m/10m/11m/14m 皆不響）。而且流量會讓它更糟不是更好：gateway 的 reload 掛在請求路徑上，安靜的 gateway 帶著中毒檔案只會零星產生 warn，窗與窗之間 gauge 就衰減回 0。故 `ReloadRejected` **改為鎖存**（`max_over_time(...[1h])`），`LiveSetRejected` 維持裸 `> 0`（它的持久性是真的）。兩者的 `for:10m` 皆保留，但**鎖存那條的 `for:` 已不再過濾任何東西**，只是延遲——與 `FederationGatewayRevocationLoadFailure` 的 `for:2m`（去抖真正瞬態的 I/O，且其 gauge 本來就撐得過 2m）不同。

⛔ **不要與 `FederationGatewayRevocationLoadFailure` 混為一談——姿態相同、成因與處置不同**：

| | `revoked-set reload failed` | `revoked-set rejected` |
|---|---|---|
| 發生了什麼 | 清單**讀不到** | 清單讀到了、但**被拒絕** |
| 目前的放行姿態 | 沿用上一次成功載入的撤銷集：之後的撤銷不生效；冷啟動 worker 不執行任何撤銷 | 沿用前一份（竄改前）的撤銷集：此後的撤銷不生效；冷啟動 worker 不執行任何撤銷 |
| 對應訊號 | `federation_gateway_revocation_load_errors` ↑、`FederationGatewayRevocationLoadFailure`（warning, `for:2m`）| `federation_revocation_live_set_rejected_lines` ／ `federation_gateway_revoked_set_reload_rejected` ↑、上面兩條 critical 告警（`for:10m`）|
| 首要動作 | 修 mount / ConfigMap 可達性 | 查**誰寫壞了 `revoked.txt`** |

⛔ **這兩條告警在講「執行面凍結」，不是「有東西被放行」。判讀時務必分開以下三點**：

1. **FREEZE（穩態，最常見）**：gateway 沿用前一份 set，該 set 裡的 token 仍被 403。但**壞行出現之後才發出的每一筆撤銷都沒有載入、沒有生效**，而且會一直如此直到壞行被清掉。
   ⛔ **`FederationRevocationTamperSuspected` 對這些新撤銷不會響**——它比對的是 audit log **vs 檔案**，而檔案裡**確實有**那些新撤銷；壞掉的是 gateway **載到的**東西。`revoked.txt` **不見**一直是大聲的（偵測端讀到空集合、全部 token 都「缺席」），**被拒**卻曾經是無聲的——這兩條告警就是在補這個不對稱。
2. **COLD START（更糟，優先排除）**：pod **剛起來、第一次載入**就撞到壞行 → **沒有前值可留**，該 worker 的撤銷集為空 → 與 missing-file 同姿態、**fail OPEN**，該 worker 對任何撤銷 token 都放行。
   **怎麼查**：`kubectl -n <ns> get pod -l app=federation-gateway -o wide` 取各 pod 的 `startTime`，比對 gateway log 中**首見**該 warn 的時間戳；只要有任一 pod 的啟動時間落在首見 warn **之後**（或兩者相距在一個 `reloadIntervalSeconds` 內），就當作冷啟動處理：**先讓 `revoked.txt` 回到合法內容再重啟該 pod**，不要先重啟——重啟到同一份壞檔只會再冷啟動一次。滾動更新／節點驅逐/擴容都會製造新 pod，所以只要壞行還在，冷啟動風險就一直存在。
3. **姿態與 `LoadFailure` 相同、成因不同**：兩者都凍結在前一份 set，沿用中的那份沒有多放行任何東西；差別在處置——`LoadFailure` 修 mount／ConfigMap 可達性，這兩條要查誰寫了壞行。把這兩條讀成 `LoadFailure` 會讓 IR 去修錯的東西。

**為什麼是「整份作廢」而非「跳過那一行」**：`revoked.txt` 由 gateway（執行端）與本 reconciler（偵測端）兩個獨立實作讀取，兩端必須接受完全相同的行；跳過單行會讓兩端集合再度分岔。作廢整輪＝沿用竄改前的 set＝**攻擊被擋**（ADR-406 §逐位元組契約）。

**IR**：

1. **確認執行面沒有破口**：這行 warn 出現時 gateway 仍在用前一份 set，撤銷仍生效。**冷啟動例外**：若 pod 是**剛起來、第一次載入**就撞到這行，就沒有前值可留 → 該 worker 的撤銷集為空（與 missing-file 同姿態，fail-open）。查 pod 啟動時間 vs 首見這行 warn 的時間；若吻合，優先重啟／回滾 `revoked.txt` 內容而不是慢慢查（先回滾內容、再重啟，見上面 COLD START）。
2. **查偵測面有沒有同時響**：reconciler pod log 會印 `revoked.txt: N line(s) rejected by the token-id contract`。若該行本來承載的是一個**真的被撤銷過**的 token_id，`FederationRevocationTamperSuspected` 會跟著觸發——那才是 IR 的主線，走上面 TamperSuspected 的步驟。⚠️ 反過來**不成立**：`TamperSuspected` 保持綠**不代表**沒問題，壞行之後的新撤銷不會讓它響（見上面 FREEZE）。
3. **回溯寫入者**：合法路徑（tenant-api `revoke()`）已在寫入端驗 charset，不可能產生這種行。所以來源是 (a) 直接對 ConfigMap 的手改／自動化，(b) 早於該防線寫入的殘留 entry，或 (c) 有寫入權的攻擊者。併查 #926 audit 看誰寫過 `tenant-federation-store`。
4. **清理**：tenant-api **不會**在載入時把不合法 entry 剔除——那等於替攻擊者完成 un-revoke（`revokedText()` 每次寫入都從 store 逐字重生）。要移除必須是人為、確認過該 token 已過期或本就不該在集合裡之後，直接改 `store.json`。

⛔ **絕不要自動移除那筆 entry**（含任何「順手清一下」的腳本／自動化）：`revoked.txt` 每次寫入都從 store 文件逐字重生，移除它＝**由平台親手完成攻擊者要做的 un-revoke**。壞 entry 留著才是安全的一邊——它會持續被寫出、持續對偵測端可見、持續被 gateway 的整份檢查擋下。

**為什麼是兩個 gauge 而不是一個**：見上面「兩條告警分別是什麼」。早先版本刻意**不加** metric，理由是「被拒的行意味該 id 不在 live set，若它真的被撤銷過 `TamperSuspected` 就會響」——那個推理只涵蓋**壞行上的那個 id**，對**其他** id 一句話都沒說；而 gateway 的處置是作廢**整輪**，於是壞行之後的所有撤銷都未執行，同時 audit log 與檔案對它們的認知完全一致、`tamper_suspected` 維持 0。**不要拿當初用來否決它的那個論證去移除這兩個 gauge。**

## 誠實邊界（ADR-406）

tamper-**evident** 非 proof。錨定 tenant-api 範圍威脅（偷 SA / RCE），被更大的（VictoriaLogs / 全叢集）compromise 打穿。覆蓋只到「已成功發事件的撤銷」；**部署後 ≤4h ramp**（事件發射上線前的既有撤銷無 log、其 un-revoke 要到自然過期才不再是盲點）。**tenant-api 須跑 log level ≤ Info**——撤銷事件是 Info 級，跑 Warn+ 會靜默過濾掉、令 tamper-evidence 失效。**dual-write gap（accepted risk）**：事件在 ConfigMap commit 後才發，pod 若在該奈秒間隙硬死（OOM/node crash）則撤銷生效但事件丟失、該 token 失錨——Outbox pattern 可封但對 4h-TTL 過度工程，接受此雙巧合風險。**large-payload / OOM**：每輪把 24h 窗事件整包讀入記憶體，攻擊者狂灌撤銷（或極大量）可撐破 `resources.limits.memory` → OOMKill；因 fail-closed，反覆 OOM 令 `ReconcileStale` 觸發（被攻擊致瞎＝告警，非靜默），streaming／調記憶體為 defer-with-trigger。**schema-drift 盲點**：若 tenant-api 事件格式漂移使全部 row 解析失敗，對帳出 0 事件但 `last_reconcile_ts` 照刷（看似健康），真 un-revoke 會漏報——用 `federation_revocation_events_dropped` gauge 讓漂移可見（非零即查），專屬告警為 defer-with-trigger。**空通道盲點（#1234，已封）**：證據通道接通之前，設計假設撤銷事件「走既有 Vector 管線」進 VictoriaLogs，該前提**當時不成立**（source selector 只 tail federation-gateway），於是查詢**永遠回零筆**、對帳「成功」、`last_reconcile_ts` 照刷——整個控制是**看起來接好的 no-op**。⛔ 這個盲點的關鍵性質是「零筆」同時是**健康狀態的合法觀測**，所以任何純偵測端的推論都封不住它；封法只能是**在來源端注入已知訊號**——tenant-api 每 5m 發 canary、`channel_up` 斷言它到得了，缺席即 `EvidenceChannelDown`。**殘餘邊界**：canary 只證明**通道**活著，不證明**撤銷事件**也走同一條路——兩者共用同一個 transform 與 sink（`vector test` 的 `projection_tests.yaml` 機械釘住同路徑），但若 `evidenceChannel.events` 只留 canary 而移除 `federation_token_revoked`，通道會顯示健康而撤銷證據全被丟棄。改那份 allowlist 是 security-reviewed 動作，正因如此。

## 上線前 chaos 驗證（推薦，外審 Gemini 補）

promtool 是理論契約；推正式前在 `vibe-k8s-lab` 實驗叢集實地驗一輪，確認真實 scrape interval 下的收斂時間與有無拍頻（beat frequency）：

1. **檔案 missing（`GatewayRevokedSetMissing`，#1236）**：手動刪 / 卸載 gateway 的 `revoked.txt` projected key → 觀察 **`federation_gateway_revoked_set_missing`** 在近窗上升、告警於 `for:5m` 後觸發 critical、復原後回落；同時確認刪 key 前已撤銷的 token 仍回 403（預設 `keep`），而刪 key 後才重啟的 pod 依 `onMissing` 放行（`keep`）或回 503（`deny`）。⚠️ **這一步在 #1236 之前是一份跑不通的驗收程序**：原文要求觀察 `federation_gateway_revocation_load_errors`，但刪 key 走的是 Lua 的 missing 分支——它在 pcall 內正常 return，兩個既有 warn 都不發射，所以那個 gauge 恆 0、告警永不觸發。對應本注入的是這條新 gauge。
1b. **fail-open（`GatewayRevocationLoadFailure`）**：這條要用**讀取中途失敗**（而非檔案不存在）才觸發，例如在 gateway 讀取期間抽換 projected volume 的 inode。若只是要驗告警鏈路本身，直接對該 gauge 灌值比構造真實 I/O 失敗實際得多。
2. **fail-closed（`ReconcileStale`）**：暫停 VictoriaLogs Service（或 NetworkPolicy 擋 egress）→ 觀察 `reconcile_errors_total` 上升、`last_reconcile_ts` 停滯、`ReconcileStale` 於 `for:10m` 後觸發（絕不誤報 all-clear）。
3. **schema-drift（`events_dropped`）**：注入缺欄位的 `federation_token_revoked` 測試事件 → 觀察 `events_dropped` 上升而非靜默。
4. **拍頻**：確認 reconcile interval（300s）與 Prometheus scrape interval 不會在 `for:` 邊界產生 flap；必要時調 `for:` 或 interval。
4b. **短窗 un-revoke（`TamperSuspected`，#1238）**——驗的是**鎖存**，也是本 runbook 唯一會暴露取樣盲區的場景。從 live 撤銷集移除一個未過期的 token_id，**在下一輪對帳前**放回（≲300s）→ 期望：若這一輪剛好取樣到，`federation_revocation_tamper_suspected` 只會有**單輪**非零，而 `FederationRevocationTamperSuspected` **仍應觸發並續燒約 1 小時**；#1238 之前它一次都不會觸發。⛔ **這一場景本質是機率性的，別把單次沒響當成迴歸**：竄改窗短於 300s 時，是否被取樣取決於它與對帳排程的相對位置。要穩定重現就把窗拉長到跨越一個對帳時點（例如 ≥360s），或直接看 `federation_revocation_tamper_suspected` 的原始序列確認那一輪確實非零。反向也要驗：全程不動撤銷集 → 告警**不得**觸發（鎖存讓任何一次假陽性都會 page 一小時，這是它的代價）。
4c. **合法撤銷不得被讀成竄改（`projectionGraceSeconds`，#1238）**：正常撤銷一個 token（走 tenant-api），**不做任何竄改** → `tamper_suspected` 全程必須維持 0。這一步在驗 4b 之後才有意義：kind 上實測 ConfigMap→volume 投影延遲為 11–68s（預設 kubelet，一個 ~60s 同步迴圈的均勻分布），**其中兩次超過 `settleSeconds: 60`**，所以少了投影 grace 時，合法撤銷本身就足以產生單輪假陽性、而鎖存會把它變成一小時的 critical。若此步驟見到非零，先看該叢集的 kubelet `syncFrequency` 與 `configMapAndSecretChangeDetectionStrategy`，再調 `reconcile.projectionGraceSeconds`（設 0 可還原 #1238 之前的行為）。
5. **證據通道斷裂（`EvidenceChannelDown`，#1234）**——本 runbook 唯一驗「偵測面有沒有輸入」的場景，**務必實跑**（其餘四場景驗的是「有輸入時判斷對不對」）。三種等價注入，任一即可，建議依序遞增可信度：
   - **停 producer**：`kubectl -n tenant-api scale deploy/tenant-api --replicas=0` → 觀察 `federation_revocation_heartbeats_seen` 在一個 30m 窗內衰減至 0、`federation_revocation_channel_up` 落 0、告警於 `for:15m` 後觸發；復原後心跳應在**一個 reconcile 週期內**（≤300s）把 `channel_up` 拉回 1（producer 啟動即刻發一次，不等第一個 tick）。
   - **拔掉 Vector source**：把 `source.extraLabelSelector` 改回只選 federation-gateway → 驗**同一個** metric 反應。這條同時驗證了 §D 的 selector 是真的載重路徑，而非只是 values 上的裝飾。
   - **模擬 producer 改名**（最貼近真實失效）：把 `evidenceChannel.events` 的心跳項改成一個 tenant-api 不會發的名字 → 驗「allowlist 與 producer 失配」這個**最可能的真實成因**確實被抓到，而 `vector_component_discarded_events_total{component_id="federation_evidence"}` 這條 counter 對它**沒有可讀反應**（設計上就近乎 100% 丟棄；見 [platform-log-aggregation-runbook §8.7](platform-log-aggregation-runbook.md)）。
   ⛔ **必須一併驗反向（fail-closed 不誤報）**：擋掉 reconciler → VictoriaLogs 的 egress（NetworkPolicy 或停 Service）→ 應觸發 `ReconcileStale`、而 `channel_up` **維持前值不落 0**、`EvidenceChannelDown` **不**因此新觸發。少了這一步就無法區分「通道斷」與「查不到」，而兩者的 IR 路徑完全不同。
