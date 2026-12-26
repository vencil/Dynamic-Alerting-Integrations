---
title: "ADR-304: tenant-api 的寫入只能有一個寫者，讀取可以水平擴展"
tags: [adr, tenant-api, gitops, scalability, resilience]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-304
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-05-30
updated_at: 2026-12-25
---
# ADR-304: tenant-api 的寫入只能有一個寫者，讀取可以水平擴展

> **Language / 語言：** **中文 (Current)** | [English](./304-tenant-api-has-exactly-one-writer.en.md)

## 狀態

**Accepted**（2026-06-06）

## 決策摘要

會改動租戶設定（conf.d）的寫入，同一時間只能有一個 tenant-api pod 在做，所以 `replicaCount` 固定為 1；讀取不改設定，設計上可以多副本。需要多副本時，路徑是分散式租約（Kubernetes Lease）或把讀寫拆成兩個部署，不是調大副本數。

## 背景

tenant-api 把租戶設定寫回 Git，有直接 commit 與開 PR 兩種模式（見 [ADR-301](301-tenant-api-writes-tenant-config-back-to-git.md)）。寫入路徑的協調全在一個行程裡：

- 所有寫入排隊在同一把行程內的鎖上，這把鎖不跨 pod。
- PR 模式用「每個租戶同時只有一個待審 PR」的紀錄擋重複，這份紀錄也只在記憶體裡。

所以第二個副本不是水平擴展，而是兩個互相看不見的寫者。兩個 pod 掛同一個 volume 時，會同時操作同一個 git 工作目錄，可能損毀它或遺失變更；各自一份 volume 時，直接模式的 commit 分散在兩份互不相通的 repo 裡，PR 模式則可能替同一個租戶開出重複的 PR。

## 決策

- **寫入**：所有改動 conf.d 的寫入（直接 commit、開 PR、批次）**只能有一個寫者**。
- **讀取**（例如 `GET /api/v1/tenants`、`/tenants/{id}/effective`、`/me`）不改設定，可以水平擴展。目前讀寫在同一個部署裡，所以讀取也只有一個副本；要先做讀寫拆分才能單獨擴展。

本文只管 conf.d 的寫入。群組、saved views 等執行期狀態不寫回 Git，不經過這把鎖，見 [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.md)。

PR 模式下一筆寫入的路徑：

```mermaid
flowchart TD
    R(["PUT /api/v1/tenants/{id}"]) --> ADM{"執行中＋排隊中<br/>還沒滿?"}
    ADM -->|已滿| S503["503 + Retry-After"]
    ADM -->|還有名額| Q["排隊等執行權"]
    Q -->|"client 逾時或斷線"| REL["釋放名額、不執行"]
    Q -->|輪到| LOCK["取得寫入鎖"]
    LOCK --> FETCH["git fetch 最新 base"]
    FETCH -->|逾時| S503b["釋放鎖，503 + Retry-After"]
    FETCH -->|成功| WRITE["從最新 base 開分支<br/>→ 寫檔 → 驗證 → commit → push"]
    WRITE --> PR["釋放鎖，開 PR"]
```

### 三道防線

設定裡寫單副本，不等於執行期只有一個寫者。三道防線各擋一種情況：

| 防線 | 擋什麼 | 機制 |
|---|---|---|
| 設定守衛 | 有人在 chart 裡調大副本數、拿掉 Recreate、加上 autoscaler（自動調整副本數的元件） | Helm 渲染時失敗；commit 與 CI 時的 lint |
| Recreate 部署策略 | 發版時新舊 pod 短暫並存 | `strategy: Recreate`：先停舊 pod 再起新 pod |
| 執行期偵測 | 部署之後副本數才被改掉 | 告警 `TenantApiSingleWriterBreach`；只偵測、不阻擋 |

#### 設定守衛

Helm chart 在 `replicaCount` 大於 1 時中止渲染（見「範例」）。`check_single_writer_invariant.py` 在 commit 與 CI 時檢查：

- `values.yaml` 的 `replicaCount` 等於 1。
- Deployment 模板以字面寫死 `strategy: Recreate`。刻意不做成 Helm 參數，否則有人能用 values 改回 RollingUpdate。
- 模板裡那個中止渲染的守衛還在。
- chart 的模板沒有 autoscaler：Kubernetes 原生的 HPA，或 KEDA（依事件調整副本數的元件）的 `ScaledObject`／`ScaledJob`。

#### Recreate 部署策略

Kubernetes 預設的滾動更新會先起新 pod、等它就緒才停舊的，兩個 pod 短暫並存、各持自己的鎖。Recreate 先停舊再起新，沒有這段交疊。代價是每次發版讀取與寫入都短暫不可用。

#### 執行期偵測

設定守衛看不到部署之後的改動：`kubectl scale`、KEDA 在執行期產生的 HPA、GitOps 工具把被手改的 `replicas` 同步上去。

告警 `TenantApiSingleWriterBreach`（`critical`）在 tenant-api Deployment 的宣告副本數或實際副本數大於 1、持續 2 分鐘時觸發，處置步驟寫在告警描述裡，背景見 [`tenant-api-hardening.md`](../api/tenant-api-hardening.md) §5.7。它同時是該動工做 Lease 的訊號。

### 寫入前抓最新 base

本地的 base 分支定時跟著遠端（[ADR-301](301-tenant-api-writes-tenant-config-back-to-git.md)〈讀取跟著遠端 base〉），兩次之間仍可能落後。從落後的 base 開 PR，會悄悄把別人已經合併的共用檔（例如 `_defaults.yaml`）改回舊內容。

所以 PR 模式每筆寫入在取得鎖之後先 `git fetch`，再從剛抓到的那個 commit 開分支。fetch 與開分支在同一把鎖內，排隊期間遠端的變更也會被抓到。

- **fetch 逾時**：回 503 並放掉鎖，不繼續寫。持鎖時遠端變慢，不能讓所有租戶的寫入一起等，所以這個逾時比一般 git 指令短得多。
- **其他 fetch 錯誤**（例如遠端拒絕連線）：記一筆警告，用上次抓到的遠端 base 繼續，從沒抓到過才用本地 base。這筆寫入可能基於舊的 base，下一筆會再抓一次。
- **沒有 `origin` 遠端**（本機開發）：不 fetch，本地 base 就是唯一來源。

### 過載卸載

排隊若沒有上限，突發的請求會一起卡在鎖前；client 早已逾時離開，輪到時卻照樣執行，留下沒有人在等的寫入。

所以「執行中＋排隊中」的總數有上限，超過就立刻回 503 與 `Retry-After`，不進入排隊。client 的取消分兩段處理：

- **排隊時**：client 逾時或斷線就釋放名額，那筆寫入不會執行。
- **取得執行權之後**：變更對外生效前（PR 模式是 push 前、直接模式是更新分支前）若偵測到取消，就放棄，什麼都不留下；執行中的 git 指令不會因為 client 離開而被砍掉；push 或更新分支一旦開始，client 離開也不會中斷它。

每個 git 指令都有逾時，卡住的 git 不會無限佔住鎖。

呼叫 Git 平台（GitHub／GitLab）的 API 另有熔斷器：連續 5 次失敗（5xx、連線錯誤、逾時或被限速）後暫停呼叫 60 秒。使它斷開的那次是限速、而且平台要求等更久時，就等到平台給的 `Retry-After` 為止（最長 1 小時）。

可調的設定：

| 環境變數 | Helm 鍵 | 預設 | 作用 |
|---|---|---|---|
| `TA_WRITE_QUEUE_DEPTH` | `tenantApi.writeQueueDepth` | 5 | 執行中的 1 筆之外，最多幾筆排隊；0 表示不排隊 |
| `TA_GIT_FETCH_TIMEOUT` | `tenantApi.gitFetchTimeout` | 5 秒 | 寫入前那次 fetch 的逾時 |
| `TENANT_API_GIT_TIMEOUT` | `tenantApi.gitTimeout` | 60 秒 | 其餘每個 git 指令的逾時 |

### 範例

把副本數調成 2 再渲染 chart（其餘參數只是讓渲染走得到這一步）：

```text
$ helm template t helm/tenant-api --set replicaCount=2 --set writeBack.mode=direct \
    --set writeBack.directAcknowledgeNotDelivered=true --set gitRepoUrl=https://example.com/r.git
Error: execution error at (tenant-api/templates/deployment.yaml:13:4): ADR-304 single-writer invariant violated: tenant-api replicaCount=2 but MUST be 1. The write plane has no cross-pod coordination; multi-replica writes corrupt the shared git tree. To scale writes, implement a K8s Lease (ADR-304 §Lease) — do not raise replicaCount.

Use --debug flag to render out invalid YAML
```

chart 原樣時 lint 通過（先跑 `make da-crdecode-build`，lint 用它以 Helm 的讀法讀 `values.yaml`）：

```text
$ DA_CRDECODE_BINARY=.build/da-crdecode python3 scripts/tools/lint/check_single_writer_invariant.py --ci
✅ tenant-api single-writer invariant holds across 2 chart file(s) (replicaCount=1 + strategy: Recreate + guard).
```

## 後果與已知限制

- 在 chart 裡開出第二個寫者，會在渲染、commit 或 CI 時就被擋下。
- 寫入是明確的單點故障。讀取與它同在一個部署，目前也一樣；每次發版兩者都短暫中斷。
- 寫入的吞吐量以一個 pod 為限，忙碌時多出來的寫入會收到 503，client 要依 `Retry-After` 重試。
- 執行期改副本數只偵測得到、擋不住；從改動到告警觸發之間，兩個寫者可能已經同時寫過。
- 偵測有盲區：告警讀的是 Kubernetes control plane 記錄的狀態。節點與 control plane 斷線、舊 pod 仍在上面跑時，它看不到。要封住只能靠 Lease 加上 push 端的隔離（見下）。

## 考慮過的替代方案

### 滾動更新期間的交疊

| 方案 | 發版時 | 結論 |
|---|---|---|
| `strategy: Recreate` | 短暫中斷 | 採用：一行設定，單副本本來就沒有高可用 |
| `RollingUpdate`、`maxSurge: 0` | 短暫中斷 | 效果相同，沒有額外好處 |
| Kubernetes Lease | 不中斷 | 延後，見下 |
| 讀寫拆分部署 | 只有讀取不中斷 | 延後，見下 |

### 鎖外預先 fetch

先 fetch 再排隊拿鎖，可以縮短持鎖時間。但排隊期間遠端可能又前進，開分支用的 base 仍是舊的，正是要解決的問題。不採用。

### Lease 分散式寫入鎖（延後）

讓多個副本以 Kubernetes Lease（一次只由一個 pod 持有的租約）選出唯一的寫者。寫入發版要不中斷、或寫入要跨 pod 接手，都走這條路。追蹤於 [#787](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/787)。

- **重新考慮的時機**：寫入需要不中斷發版；或執行期多寫者成了真實風險（`TenantApiSingleWriterBreach` 觸發）。
- **必要條件**：push 要帶隔離（fencing，拒絕過期持有者的寫入），例如 git 的 `--force-with-lease`。只選出寫者不夠：舊寫者暫停或斷線後恢復，仍可能把手上那筆 push 做完。

### 讀寫拆分部署（延後）

讀取部署多副本、滾動更新；寫入部署維持單副本、Recreate。tenant-api 目前沒有唯讀模式，要先做。

- **現在不做的理由**：讀取是管理介面用的低頻路徑，沒有數據顯示它需要高可用。
- **重新考慮的時機**：持續有超過兩人同時使用。告警 `TenantApiReadHANeeded`（`info`）在同時使用人數 `tenant_api_rate_limit_active_callers` 的 7 天平均大於 2 時觸發，而且這 7 天至少要有 150 個小時取樣點，避免剛部署時誤觸。量人數而不量請求量，是因為一個管理者操作 Portal 就會發出很多請求。
- **訊號的前提**：這個數字由每人請求速率的限制器算出，把限制器關掉（`TA_RATE_LIMIT_PER_MIN=0`）它就恆為 0，告警不會觸發。預設是開啟的（每人每分鐘 100 次）。
- **限制**：它只讓讀取的發版不中斷，要連寫入也不中斷，得與 Lease 一起做。

### 寫入優先級分流（延後）

讓人在 Portal 上的操作優先於機器的大量背景寫入。目前 tenant-api 沒有機器呼叫者（見 [ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)），先到先服務加上過載卸載就夠了。

- **重新考慮的時機**：第一支會自動寫入、且可能長時間佔住寫入鎖的背景程式要上線時。屆時先把寫入標記為人或機器，量人的等待時間與被擋比例，惡化才動工。

## 相關

- [ADR-301](301-tenant-api-writes-tenant-config-back-to-git.md)：寫回 Git 的兩種模式
- [ADR-300](300-runtime-state-lives-in-a-configmap-state-store.md)：不寫回 Git 的執行期狀態
- [`tenant-api-hardening.md`](../api/tenant-api-hardening.md) §5.6（Recreate 與讀取中斷）、§5.7（執行期多寫者偵測）
- 實作位置：`helm/tenant-api/templates/deployment.yaml`、`scripts/tools/lint/check_single_writer_invariant.py`、`components/tenant-api/internal/gitops/`（`admission.go` 過載卸載、`writer_base.go` 寫入前 fetch、`gitcmd.go` 逾時）、`components/tenant-api/internal/platform/circuitbreaker.go`（熔斷器）、`rule-packs/rule-pack-platform.yaml`（兩個告警）
