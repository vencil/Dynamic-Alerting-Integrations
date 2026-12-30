# tenant-api

> 管理租戶告警設定的 API：依權限讀寫 conf.d，每次寫入都變成一個 Git commit，或一個待審的 PR／MR。沒有資料庫。

**只想在畫面上改告警？** 不需要這個 API，用 Tenant Manager 介面，見[租戶指南](../../docs/getting-started/for-tenants.md)。

| 我要… | 看哪裡 |
|---|---|
| 在本機跑起來試 | [QUICKSTART](QUICKSTART.md) |
| 裝到 Kubernetes | [平台工程師指南：部署 tenant-api](../../docs/getting-started/for-platform-engineers.md#部署-tenant-api--da-portaltenant-manager) |
| 設定誰能看、誰能改 | [RBAC](RBAC.md) |
| 用程式呼叫 | 本頁[讀寫租戶設定](#讀寫租戶設定)，全部端點見 [REFERENCE](REFERENCE.md#http-端點) |
| 查設定、環境變數、指標 | [REFERENCE](REFERENCE.md) |
| 備份還原、升級前檢查、啟用聯邦 | [OPERATIONS](OPERATIONS.md) |

## 它做什麼

- **讀寫租戶設定**：閾值、自訂告警、通知路由，單一或批次；也能查繼承合併後的結果。
- **寫入前先檢查**：每筆寫入都由同一個 pod 的產生器容器對整棵 conf.d 跑一次驗證，不通過就不寫。
- **逐人過濾**：列表、群組、PR、批次結果都只給呼叫者有權看的租戶。
- **保管自己的紀錄**：群組、saved view、聯邦設定與 AccountID 帳本存在 state store（Kubernetes 是一個 ConfigMap），不進 conf.d、不產生 commit。
- **聯邦**：簽發短效 token，讓租戶拉取自己的指標子集。

**不做的事**：不做登入（交給同一個 pod 的 oauth2-proxy）；不合併 PR／MR，只追蹤狀態；非同步批次的進度只在記憶體裡，重啟就沒有了。

## 寫入怎麼送出去

`TA_WRITE_MODE`（chart 是 `writeBack.mode`）決定寫入變成什麼：

| 模式 | 一次寫入會 | 用在 |
|---|---|---|
| `pr-github`、`pr-gitlab` | 開分支並建立 PR／MR，合併後由你的 GitOps 流程送到 exporter | 正式環境 |
| `direct` | 直接 commit 到本地的 repo，**不 push** | 與 exporter 共用同一份目錄的環境，例如 try-local。Helm 部署下送不到 exporter |

```bash
# GitHub；自架的另設 TA_GITHUB_API_URL
export TA_WRITE_MODE=pr-github
export TA_GITHUB_TOKEN=...          # 要能寫 contents 與 pull requests
export TA_GITHUB_REPO=org/config-repo

# GitLab；自架的另設 TA_GITLAB_API_URL
export TA_WRITE_MODE=pr-gitlab
export TA_GITLAB_TOKEN=...          # 要有 api scope
export TA_GITLAB_PROJECT=infra/alerting-config
```

設定 repo 不能使用 git 的 filter、diff 或 merge driver（git-lfs、git-crypt 都是），否則 tenant-api 拒絕啟動，原因見 [Git 設定有 driver](../../docs/api/tenant-api-hardening.md#git-設定有-drivergit_driver_configured)。

## 讀寫租戶設定

`PUT` 會**整份取代**租戶的檔案，所以先讀、改完再送，並帶上讀到的雜湊值；別人在這之間改過時回 409，不會互相蓋掉。

```bash
API=http://localhost:8080/api/v1

# 1. 讀，記下 source_hash（檔案原文在 raw_yaml）
HASH=$(curl -s $API/tenants/db-a | jq -r .source_hash)

# 2. 試寫：檢查但不寫入（要看差異用 /diff）
curl -s -X POST $API/tenants/db-a/validate -H "X-DA-Base-Hash: $HASH" --data-binary @db-a.yaml

# 3. 寫入。PR 模式的回應帶 pr_url
curl -s -X PUT $API/tenants/db-a -H "X-DA-Base-Hash: $HASH" --data-binary @db-a.yaml
```

- **新增租戶**不帶 `X-DA-Base-Hash`。租戶 id 只能用小寫英數與 `-`。
- **只改幾個值**用 `POST /tenants/batch`，不必送整份檔案；一批全部通過才寫，任何一筆不行就整批不寫（422）。
- **自訂告警與通知路由**各有端點：`PUT /tenants/{id}/custom-alerts`、`/tenants/{id}/routing`。
- **先看自訂告警會不會觸發**用 `POST /tenants/{id}/recipe-preview`，由同一個 pod 的 [recipe-preview](../recipe-preview/README.md) 容器試算；沒有裝就回 503。
- **叢集要先由平台列出**：根目錄 `_defaults.yaml` 有寫 `clusters:` 時，`_expected_exporters` 新加的 `種類@叢集` 只能用清單裡的叢集，否則回 400；原本就在檔案裡的不擋，只在 `warnings` 提醒。PR 模式看的是基底分支上的清單，而且 `/validate` 不檢查這一項，送出 `PUT` 時才會擋。
- **有些租戶只能在 Git 裡改**（回應的 `managed_by` 是 `git`）：與別的租戶共用一個檔、檔名與 id 不同，或用了 YAML anchor。寫入回 409 `TENANT_GIT_MANAGED`。
- **看不到憑證**：沒有寫入權限的人，webhook、密碼這類值會換成 `<masked: write permission required>`。

`GET /tenants/{id}/effective` 回傳繼承合併後的設定，以及 exporter 不會採用的鍵與原因。列表裡的 `config_derived`（是否靜音、維護中）是依 tenant-api 手上的 conf.d 推算，不是從 Alertmanager 或 exporter 讀來的現況。

### 錯誤回應

錯誤一律是 JSON，帶 `error`、`code` 與 `request_id`；程式請判斷 `code`，不要比對文字。全部的 `code` 見[收到錯誤時](../../docs/api/tenant-api-hardening.md#收到錯誤時)。`X-Request-ID` 也在回應 header，查 log 時用它。

| 狀態碼 | 意思 | 怎麼辦 |
|---|---|---|
| 400、422 | 內容不合格，或驗證不通過 | 依回應列出的項目修正 |
| 401、403 | 沒有登入，或沒有權限 | 見 [RBAC](RBAC.md) |
| 409 | 檔案已被改過，或這個租戶不能經 API 寫 | 看 `code`；`CONFLICT` 重新讀取再改 |
| 500 | 伺服器端的問題 | 用 `request_id` 查 log |
| 429、503 | 太頻繁、忙碌，或 GitHub／GitLab、產生器暫時不能用 | 依 `Retry-After` 重試；`WRITE_OUTCOME_UNKNOWN` 先重新讀取，確認有沒有寫進去 |

## 設定與網路

常用的幾項，全部見 [REFERENCE](REFERENCE.md#旗標與環境變數)。用 Helm 安裝時由 chart 設定，不必自己寫。

| 環境變數 | 用途 |
|---|---|
| `TA_CONFIG_DIR` | conf.d 目錄 |
| `TA_RBAC_PATH` | 權限檔；不設就拒絕所有存取 |
| `TA_STATE_STORE` | 必填。自己的紀錄存哪裡：`configmap`，或單機開發用的 `dir` |
| `TA_HUMAN_SOCKET` | 必填。提供 API 的 Unix socket |
| `TA_GENERATOR_SOCKET` | 必填。產生器容器的 Unix socket，兩邊要用同一個 uid |
| `TA_OAUTH2_PROXY_CONFIG` | 必填。oauth2-proxy 的設定檔，決定身分從哪些 header 來 |
| `TA_FEDERATION_KEY` | 簽發聯邦 token 的私鑰；不設就沒有 token 端點 |
| `TA_FEDERATION_PROMETHEUS_URL` | 要查指標名稱、版本對帳或聯邦檢查時設 |

**API 只在 Unix socket 上**，由 oauth2-proxy 登入後轉進來。TCP port（預設 8080）只有 `/health`、`/ready`、`/metrics`，帶身分 header 的請求一律回 400。chart 的 Ingress 只接到 oauth2-proxy。

本機開發可以用 `--dev-bypass-auth` 免登入（[ADR-303](../../docs/adr/303-dev-auth-bypass.md)）；在 Kubernetes 裡啟動會直接失敗。

## 監看 tenant-api

指標在 `/metrics`，全部見 [REFERENCE](REFERENCE.md#指標)。先看這幾個：

| 指標 | 什麼時候要處理 |
|---|---|
| [`tenant_api_policy_available`](REFERENCE.md#tenant_api_policy_available) | 是 0：產生器不能用，所有寫入都回 503 |
| [`tenant_api_store_unreadable_entries`](REFERENCE.md#tenant_api_store_unreadable_entries) | 大於 0：conf.d 有讀不了的檔案，所有寫入都回 500 |
| [`tenant_api_writes_total`](REFERENCE.md#tenant_api_writes_total) | `result="error"` 持續增加：寫不進 Git |
| [`tenant_api_config_last_reload_successful`](REFERENCE.md#tenant_api_config_last_reload_successful) | 是 0：最近一次改的設定沒有生效，還在用舊的 |
| [`tenant_api_base_sync_last_success_timestamp_seconds`](REFERENCE.md#tenant_api_base_sync_last_success_timestamp_seconds) | PR 模式下久未前進：讀到的可能是舊內容 |

## 開發

```bash
cd components/tenant-api
go test ./...
go build -o tenant-api ./cmd/server
```

- 映像從 repo 根目錄建：`docker build -t tenant-api -f components/tenant-api/Dockerfile .`
- 改了 handler 標註跑 `make api-docs`；改了端點、設定或指標的說明跑 `make tenant-api-reference`。沒有同步時測試會失敗。
- 每個錯誤碼要怎麼處理見[寫入規則與錯誤處理](../../docs/api/tenant-api-hardening.md)，增減錯誤碼時要一起改（有測試比對）；為什麼寫回 Git 見 [ADR-301](../../docs/adr/301-tenant-api-writes-tenant-config-back-to-git.md)。
