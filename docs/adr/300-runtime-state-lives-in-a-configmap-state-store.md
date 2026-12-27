---
title: "ADR-300: 執行期狀態放在 ConfigMap state store，不寫回 Git"
tags: [adr]
audience: [platform-engineers]
version: v2.9.0
lang: zh
id: ADR-300
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-12-22
updated_at: 2026-12-25
---

# ADR-300: 執行期狀態放在 ConfigMap state store，不寫回 Git

> **Language / 語言：** **中文 (Current)** | [English](./300-runtime-state-lives-in-a-configmap-state-store.en.md)

## 狀態

**Accepted**（2026-12-22）

## 決策摘要

群組、saved view、聯邦白名單、AccountID 帳本這類由 tenant-api 自己維護的紀錄，全部存在一個 ConfigMap（`tenant-api-state`，下稱 **state store**），寫入立即生效，不產生 git commit、也不開 PR。租戶設定仍在 Git（`conf.d/`，平台存放租戶設定的目錄）。代價是這些紀錄沒有 git 歷史與 PR 審核，改靠每次寫入的一筆稽核日誌，還原備份也要走專用指令。

## 背景

tenant-api 把租戶設定寫回 Git：直接 commit，或開 PR 等人審核（見 [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md)）。但它還有另一類資料：使用者在畫面上建的群組與 saved view、平台允許租戶拉走的指標白名單、發給每個租戶的日誌分區編號。這些不是誰寫好交給平台執行的設定，而是 tenant-api 運作時累積的狀態。

把這類資料也放進 `conf.d/` 的 git 樹有三個問題：

1. **會遺失。** PR 模式只推送租戶設定的 PR 分支，這類紀錄只能 commit 在 pod 本機的分支上，沒有任何東西把它推出去。工作目錄預設是 emptyDir（隨 pod 刪除的暫存目錄），pod 一重啟就沒了。
2. **會與遠端分岔。** 改用持久磁碟保住這些 commit，本機分支就有了遠端沒有的內容，與遠端的 base 分支越走越遠。
3. **等不起審核。** 簽發日誌 token 時要當場配出 AccountID，不能等一個 PR 被合併。

## 決策

### 什麼放 state store，什麼留在 Git

判準是「這筆資料是不是要平台照著執行的設定」：

| | 留在 Git（`conf.d/`） | 放 state store |
|---|---|---|
| 性質 | 有人寫下的期望狀態：閾值、告警路由、租戶 metadata、租戶與組織的對映 | tenant-api 的 API 操作留下的紀錄 |
| 誰讀 | threshold-exporter、路由產生器等，照它產生指標與告警 | tenant-api 自己；少數紀錄另有唯讀的消費者 |
| 生效 | 經驗證、（PR 模式下）審核、部署流程 | API 回成功就已經存好 |
| 改錯了怎麼辦 | `git revert` | 再呼叫一次 API，或從備份還原 |

會改變「哪些告警會響、送給誰」的資料一律留在 Git。以租戶日誌為例：要不要投影是租戶設定（`conf.d` 的 `_log_projection`），租戶經 API 選了哪些欄位則是紀錄，在 state store。

state store 裡的紀錄，每一筆是 ConfigMap 的一個 key，內容是 YAML：

| key | 內容 | 規則在哪 |
|---|---|---|
| `_groups.yaml` | 自訂租戶群組 | [ADR-302](./302-multi-tenant-grouping-architecture.md) |
| `_views.yaml` | saved view（存下來的篩選條件） | — |
| `_federation_policy.yaml` | 平台允許租戶拉走的指標白名單 | [ADR-404](./404-tenants-pull-their-own-metrics-back.md) |
| `_federation.<tenant>.yaml` | 每個租戶從白名單挑的子集 | [ADR-404](./404-tenants-pull-their-own-metrics-back.md) |
| `_log_visibility.<tenant>.yaml` | 每個租戶選擇保留的日誌欄位 | [ADR-405](./405-tenants-query-their-own-logs-on-the-platform.md) |
| `_account_registry.yaml` | AccountID 帳本：每個租戶的日誌分區編號，與下一個要發的號碼 | [ADR-405](./405-tenants-query-their-own-logs-on-the-platform.md) |

聯邦 token 的紀錄用同一套做法（chart 預建的 ConfigMap、比對版本後寫入），但放在另外兩個 ConfigMap：

- `tenant-federation-store`：有效 token 與撤銷集。gateway 要掛載它，所以不和其他紀錄放在一起。
- `tenant-federation-history`：已結束的 token。分開放，歷史再長也不會把 token 紀錄推向 ConfigMap 的大小上限。

沒有 Kubernetes 的開發環境（try-local）改用一個目錄，每筆紀錄一個檔（`--state-store=dir`）。`--state-store` 沒有預設值，不設就拒絕啟動；目錄也不准在 `conf.d/` 裡面。這是為了不讓紀錄在沒人注意時又落回 git 樹或暫存目錄。

### 寫入一致性

**並行寫入不會互相蓋掉。** 每次寫入都是「讀出整個 ConfigMap → 改其中一筆 → 帶著讀到的 `resourceVersion`（Kubernetes 每次修改就會變的版本號）寫回」。版本已經被別人改過時 API server 拒收，tenant-api 重讀最新內容、重新套用這次修改再試。這種先比對版本、相同才寫入的做法叫 compare-and-swap。重試用盡時回 409，什麼都沒寫。內容沒變就不寫。

這個保證不靠行程內的鎖，所以同時有別的行程在寫（例如 `state restore`）也不會掉資料。`conf.d` 的寫入則仍然只能有一個寫者（見 [ADR-304](./304-tenant-api-has-exactly-one-writer.md)），所以部署維持單副本。

**寫入成功後，同一個 tenant-api 立刻讀得到。** 群組、saved view、白名單由記憶體裡的快照供讀，寫入後先重載快照才回應；其餘紀錄每次都直接讀 store。寫入已存好、快照卻重載失敗時回 503 `STATE_RELOAD_FAILED`（帶 `committed: true`），呼叫端才不會以為沒寫進去。繞過 tenant-api 的修改要等週期重載（預設 30 秒）才反映到快照。

**讀不懂的紀錄不會被當成空的。** 群組與 saved view 的寫入會用讀到的內容重建整筆紀錄；內容解析不了、或缺少預期的頂層 key 時拒絕寫入（500），否則一次手誤就會讓下一筆無關的寫入清空所有群組。內容解析不了時，執行中的 tenant-api 讀取仍用上一份好的快照。只缺頂層 key（例如打成 `grops:`）時解析會成功，讀到的是空集合：群組在修好之前查不到，但 store 裡的內容還在。

| 寫入失敗 | 回應 |
|---|---|
| 一直輸給並行的寫入 | 409，可重試 |
| Kubernetes API 連不上 | 503 加 `Retry-After`；這次寫入**可能**已經生效 |
| ConfigMap 的內容將超過 900 KiB（Kubernetes 的上限是 1 MiB） | 507，沒有寫入 |

**compare-and-swap 保證不掉寫入，不保證使用者之間不互相覆蓋，也不保證數值只增不減**，這兩件事由各紀錄自己處理：

- 群組的修改與刪除可帶 `X-DA-Base-Hash`（讀取時拿到的雜湊），名稱、說明或 `filters` 已被別人改過就回 409；雜湊不含成員，別人剛增刪過成員時，修改與刪除群組照樣通過。成員逐一增刪。saved view、白名單、租戶子集、可見度選擇的 `PUT` 是整份取代，後寫的蓋掉先寫的。
- AccountID 帳本只能往前。把舊備份蓋回去是一次合法的寫入，store 擋不住，所以另有一個記在 `tenant-federation-store` 的高水位來比對（見 [ADR-405 §單調性靠什麼守](./405-tenants-query-their-own-logs-on-the-platform.md)）。

### 控制面寫、資料面讀

tenant-api 是控制面，也是這些紀錄唯一的寫者。真正處理查詢與日誌的元件（資料面）不呼叫 tenant-api，各自拿自己的唯讀副本，所以 tenant-api 停機時它們照最後拿到的內容繼續運作：

| 消費者 | 讀什麼 | 怎麼拿 |
|---|---|---|
| federation-gateway、federation-reconciler | token 的撤銷集 | 掛載 `tenant-federation-store` |
| 日誌投影產生器（`helm/vector`） | AccountID 帳本與可見度選擇 | 經 Kubernetes API 唯讀 `tenant-api-state`，結果寫進**自己的**輸出 ConfigMap，Vector 只讀那一份 |

資料面需要別種格式的設定時，由讀取端自己的產生器去轉，**tenant-api 不替別人寫衍生設定**：那會變成兩次寫入，中間失敗就不一致，還要把 tenant-api 的寫入權限擴大到別的物件。

白名單與租戶子集沒有資料面的讀者，它們只用於治理，不在查詢路徑上擋任何東西（見 [ADR-404 §隔離與治理的分界](./404-tenants-pull-their-own-metrics-back.md)）。

### RBAC 邊界

ConfigMap 由 Helm chart 預先建立，tenant-api 因此只需要對叫得出名字的物件 `get` 與 `update`，不需要 `create`（Kubernetes 的 RBAC 無法把 `create` 限定在某個物件名稱上）：

```yaml {.quote src="helm/tenant-api/templates/rbac-state.yaml"}
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    resourceNames: ["{{ .Values.state.configMapName }}"]
    # ...
    verbs: ["get", "update"]
```

- 啟用聯邦時，另一個 Role 以同樣方式給 `tenant-federation-store` 與 `tenant-federation-history`。
- 日誌投影產生器有自己的 service account，對 `tenant-api-state` 只有 `get`。
- 其他能讀寫這些 ConfigMap 的人，由叢集自己的 RBAC 決定，chart 管不到。
- RBAC 只能限到整個 ConfigMap，限不到其中一個 key。讀得到帳本的人也讀得到群組與 saved view，所以**不要把密碼放進 state store**。
- chart 只放一個自己的標記 key，不帶任何紀錄，所以 `helm upgrade` 不會蓋掉紀錄；`helm.sh/resource-policy: keep` 讓 `helm uninstall` 也不刪它。

### 稽核

沒有 commit 可查，改由 tenant-api 在每次實際寫入後記一行結構化日誌，`event` 是 `state_write`，欄位有 `store`、`key`（哪一筆紀錄）、`entity`（改了什麼）、`author`（經 API 寫入時是驗證過的呼叫者 email），需要時加 `notes`（例如白名單強制通過的理由）。

它與 git 歷史的差別：

- 記的是「誰在什麼時候改了哪一筆」，**不含改前改後的內容**。要看內容差異，只能比對備份。
- 保留多久取決於 tenant-api 的日誌保留多久。
- 只記 tenant-api 確知成功的寫入。沒有改到內容的請求、失敗的請求都不記；API server 已經寫入、回應卻遺失的那種 503 也沒有這一行。
- 直接用 `kubectl` 改 ConfigMap 不經過 tenant-api，也不會留下紀錄，只能查 Kubernetes 自己的稽核日誌。

### 備份與還原

**備份**就是匯出那一個 ConfigMap。一次匯出就是同一個版本的完整快照：

```bash
kubectl -n tenant-api get configmap tenant-api-state -o yaml > tenant-api-state-backup.yaml
```

這一份不含聯邦的 token、撤銷集與 AccountID 高水位：它們在 `tenant-federation-store`，啟用聯邦時要另外備份。chart 不含定期備份，要由運維自己排程。

**還原**一律用 `tenant-api state restore`，不要用 `kubectl apply` 蓋回去：備份之後配發過的 AccountID 不在備份裡，蓋回去會讓同一個號碼有機會發給另一個租戶，新租戶就讀得到前一個租戶的日誌。

- **AccountID 帳本永遠是合併，不是覆蓋**，號碼只往前跳；來源之間互相矛盾時整次拒絕，什麼都不寫。合併規則見 [ADR-405 §單調性靠什麼守](./405-tenants-query-their-own-logs-on-the-platform.md)。
- **其他紀錄只有列在 `--keys` 的才還原，而且是整筆取代**：備份之後對那一筆的修改會消失。
- `--dry-run` 只印會改什麼。

操作步驟（包括 pod 起不來時怎麼做）見 [tenant-api 維運操作](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md)。

### 範例

**寫入。** 建立一個群組，再帶著讀到的雜湊改名（`dir` 模式的 tenant-api，實際執行的結果）：

```text
PUT /api/v1/groups/prod-dba          {"label": "Production DBA", "members": ["db-demo"]}
GET /api/v1/groups/prod-dba          → "source_hash": "5b37f6c2e109ee5b"

PUT /api/v1/groups/prod-dba          X-DA-Base-Hash: 5b37f6c2e109ee5b
{"label": "DBA prod"}                → 200，"source_hash": "9b5b87f197c0bb08"

PUT /api/v1/groups/prod-dba          X-DA-Base-Hash: 5b37f6c2e109ee5b   （另一個人拿著舊雜湊）
{"label": "DBA team"}                → 409 CONFLICT
```

之後 `_groups.yaml` 這筆紀錄是：

```yaml
groups:
    prod-dba:
        label: DBA prod
        description: ""
        filters: {}
        members:
            - db-demo
```

tenant-api 的日誌有兩行 `state_write`（建立與改名各一；409 那次沒寫入，所以沒有），`conf.d` 的 git 樹沒有新 commit：

```json
{"level":"INFO","msg":"tenant-api state written","event":"state_write","key":"_groups.yaml","entity":"groups","author":"dev@local"}
```

（省略了 `time` 與 `store` 兩個欄位。）

**還原。** 現行的帳本有三個租戶：

```yaml {.quote src="helm/vector/tests/projection-fixture/state/_account_registry.yaml"}
schema_version: v1
next_account_id: 1003
allocations:
  tenant-alpha: 1000
  tenant-beta: 1001
  tenant-gamma: 1002
```

備份較舊：只有 `tenant-alpha` 與 `tenant-beta`、`next_account_id: 1002`，而且 `tenant-beta` 的可見度選擇當時只有 `status`（現在是 `status` 與 `path`）。在 `dir` 模式執行 `tenant-api state restore --from backup.yaml --keys _log_visibility.tenant-beta.yaml`，輸出（`state_write` 日誌行除外）：

```text
restore into dir <state 目錄>
_account_registry.yaml: next_account_id at least 10000 above the backup's (#2928: ids allocated after the backup may be recorded nowhere)
_account_registry.yaml: merge — next_account_id 1003 → 11002
_log_visibility.tenant-beta.yaml: replace
  -   - path
```

帳本仍保有備份裡沒有的 `tenant-gamma: 1002`，下一個號碼跳到 11002；可見度選擇則整筆換回舊的。

### 實作位置

- `components/tenant-api/internal/statestore/`：store 的介面，ConfigMap 與目錄兩種實作，`state_write` 日誌。
- `components/tenant-api/internal/staterestore/`、`cmd/server/state_cmd.go`：`state show` 與 `state restore`。
- `components/tenant-api/cmd/server/wire_state.go`：依設定選 store。
- `helm/tenant-api/templates/configmap-state.yaml`、`rbac-state.yaml`：預建的 ConfigMap 與 Role。

## 後果與已知限制

**得到的**

- pod 重啟、重新部署都不會遺失紀錄。
- 寫入同步完成，不等 PR。PR 模式下 pod 本機的 git 樹也不再有推不出去的 commit。
- 不引入新的儲存元件；權限可以限到單一物件。

**代價與限制**

- **沒有 PR 審核。** 任何寫回模式下，改群組或白名單都不經第二個人；把關只剩 API 的權限檢查與各紀錄自己的驗證。
- **沒有內容歷史。** 改前是什麼只能從備份找，沒有備份就找不回來。
- **所有紀錄共用一個物件的 900 KiB。** 每個租戶可能各有一筆子集與一筆可見度選擇，帳本也隨租戶數成長而且不刪；滿了之後，不論哪一種紀錄要再加內容都回 507。
- **不同紀錄的寫入會互相衝突。** 版本號屬於整個 ConfigMap，所以改的是不同紀錄也會撞上。同一個 tenant-api 內的寫入先排隊，衝突只來自別的行程，由自動重試吸收；排隊也代表寫入一次只能處理一筆，這個設計只適合低頻的寫入。
- **租戶退租後紀錄還在。** API 沒有刪除「一個租戶的子集」或「可見度選擇」的操作，要直接從 ConfigMap 移除 key，步驟見 [offboarding runbook](../internal/tenant-offboarding-runbook.md)。
- **能直接改這個 ConfigMap 的人不受上面任何檢查約束。** 誰有這個權限由叢集自己的 RBAC 決定。
- **還原不是一個交易。** 帳本先寫，其他紀錄再一筆一筆寫；中途失敗時，前面的已經生效，修好後重跑同一個指令即可。
- **用 `kubectl exec` 跑的還原，稽核日誌不在 pod 的日誌裡。** `state restore` 是另一個行程，它的 `state_write` 印到執行指令的人的終端機；要留紀錄就把輸出存下來。
- **`dir` 模式只供開發。** 它靠檔案鎖，不拿鎖的程式同時改檔會被靜默蓋掉；沒有 API server 替它比對版本。

## 考慮過的替代方案

### 留在 conf.d，直接 commit

和租戶設定同一套機制，有 git 歷史。但這些 commit 沒有路徑推到遠端（見〈背景〉），歷史只存在 pod 本機，正好在最需要它的時候（pod 重建）消失。不採用。

### 留在 conf.d，和租戶設定一樣走 PR

有歷史也有審核。但配發 AccountID 是簽 token 的一個步驟，不能停下來等合併；使用者存一個 saved view 就開一個 PR，審核者也沒有東西可審。而且同類紀錄同在一個檔，同時待審的 PR 容易互相衝突。不採用。

### 存在 tenant-api 自己的磁碟上

不受 1 MiB 限制。但普通檔案沒有「版本相同才寫入」，跨 pod 要自己做鎖；日誌投影產生器這類在別處執行的消費者也讀不到。這正是 `dir` 模式的樣子，所以它只給單機開發用。不採用。

### 外部資料庫

有交易、有歷史、沒有 1 MiB 上限。但要多部署、備份、升級一個有狀態的服務，而這裡的資料量小、寫入少，Kubernetes 已經提供需要的版本比對。不採用。

### 每筆紀錄一個 ConfigMap

不同紀錄不再互相衝突，也各有自己的 1 MiB。但租戶的紀錄是執行期才出現的，tenant-api 就需要整個 namespace 的 `create` 權限；一次匯出也不再是同一個版本的快照。不採用。

## 相關

- [ADR-302](./302-multi-tenant-grouping-architecture.md)：群組的模型與 API。
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md)：租戶設定寫回 Git 的兩種模式，不涵蓋本文的紀錄。
- [ADR-404](./404-tenants-pull-their-own-metrics-back.md)：聯邦白名單、租戶子集與 token。
- [ADR-405](./405-tenants-query-their-own-logs-on-the-platform.md)：AccountID 帳本的單調性、日誌可見度、投影產生器。
- [ADR-304](./304-tenant-api-has-exactly-one-writer.md)：`conf.d` 寫入的單一寫者限制。
- [ADR-406](./406-detecting-a-silently-undone-federation-token-revocation.md)：撤銷紀錄被竄改時怎麼發現。
