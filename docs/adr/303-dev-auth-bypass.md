---
title: "ADR-303: 開發用驗證旁路的五層防線"
tags: [adr, tenant-api, security, developer-experience, try-local]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-303
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-05-25
updated_at: 2026-12-25
---
# ADR-303: 開發用驗證旁路的五層防線

> **Language / 語言：** **中文 (Current)** | [English](./303-dev-auth-bypass.en.md)

## 狀態

**Accepted**（2026-05-25）

## 決策摘要

tenant-api 帶一個預設關閉的開發用旁路 `--dev-bypass-auth`。開啟後，沒有身分的本機請求會得到一個開發身分，讓本機試用（`try-local/`）不必登入就能用 Tenant Manager。它只補身分，授權照走。這個旗標也在正式發布的 binary 裡，所以用五層防線圍住：預設關閉、開著時看得見、在 Kubernetes 內拒絕啟動、部署檔裡出現就擋下、只服務 `Host` 是本機的請求。

## 背景

tenant-api 自己不做登入。正式部署時，同一個 pod 裡的 oauth2-proxy（負責登入的反向代理）先要求登入，再經 Unix socket 把使用者的 email 與群組交給 tenant-api；沒有身分的請求回 `401`。誰能提供身分、為什麼只從 socket 收，見 [ADR-305](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)。

本機試用與契約測試（`tests/contract/`）用同一個拓撲，但沒有身分提供者可以登入：oauth2-proxy 對所有請求免登入，也就不注入任何身分。沒有替身的話，每個 API 請求都是 `401`，Tenant Manager 開不出來。

所以需要一個本機用的身分替身，而它有兩種風險：

- **在正式環境被開啟。** 正式映像檔與本機建出來的是同一份程式，沒有用編譯條件把旁路拿掉。
- **在開發者的電腦上被別的網站利用。** 旁路不需要 cookie。一般的跨站網頁讀不到本機 API 的回應，跨站的寫入也會被 tenant-api 回 `403`；但 DNS rebinding 能繞過這兩道。攻擊者讓自己的網域先解析到自己的伺服器、送出網頁，再改成解析到 `127.0.0.1`。對瀏覽器來說，網頁與本機 API 從此是同一個來源，讀寫都通。這時還指向攻擊者的只剩請求的 `Host`：瀏覽器照網址填它，網頁改不了。

## 決策

開啟 `--dev-bypass-auth`（環境變數 `TA_DEV_BYPASS_AUTH`）後，送到 Unix socket 的請求若沒有身分，而且 `Host` 是本機，tenant-api 就替它補上開發身分。預設是 email `dev@local`、群組 `demo-admins`，可用 `--dev-bypass-email` 與 `--dev-bypass-groups` 改。

### 請求怎麼走

```mermaid
flowchart TD
    R(["沒有身分的請求進入 Unix socket"]) --> F{"旁路開著？"}
    F -->|"否（預設）"| E401["401"]
    F -->|是| H{"Host 是本機？"}
    H -->|否| E401
    H -->|是| INJ["補上開發身分"]
    INJ --> OK["依 _rbac.yaml 授權"]
```

已經帶著身分的請求不經過這些判斷：旁路不覆蓋它，也不看它的 `Host`。

本機試用這樣開啟旁路：

```yaml {.quote src="try-local/docker-compose.yaml"}
      TA_DEV_BYPASS_AUTH: "true"
      TA_DEV_BYPASS_EMAIL: dev@local
      TA_DEV_BYPASS_GROUPS: demo-admins
```

它的 `_rbac.yaml`（群組對權限的規則檔）讓這個群組當平台管理員：

```yaml {.quote src="try-local/seed/conf.d/_rbac.yaml"}
groups:
  - name: demo-admins
    tenants: ["*"]
    permissions: [read, write, admin]
```

用這兩份設定，直接對 tenant-api 的 socket 發兩個沒有身分的請求（本機試用裡，這是 oauth2-proxy 轉進來的那一跳；curl 從網址取 `Host`）：

```console
$ curl -si --unix-socket "$SOCK" http://localhost/api/v1/me
HTTP/1.1 200 OK
X-Dev-Auth-Bypass: active
...
{"email":"dev@local","user":"dev","groups":["demo-admins"],"accessible_tenants":["*"],"accessible_environments":["*"],"accessible_domains":["*"],"permissions":{"demo-admins":["admin","read","write"]}}

$ curl -si --unix-socket "$SOCK" http://rebind.attacker.example/api/v1/me
HTTP/1.1 401 Unauthorized
X-Dev-Auth-Bypass: active
...
{"error":"missing identity: the request carries no authenticated caller (oauth2-proxy injected no email header)","code":"UNAUTHORIZED","request_id":"..."}
```

第二個請求就是 DNS rebinding 後的網頁會送出的樣子。

### 五層防線

| 層 | 做法 | 擋什麼 |
|---|---|---|
| 第 1 層：預設關閉 | 沒有明確開啟，旁路就不掛上路由。`TA_DEV_BYPASS_AUTH` 的值不是合法布林值（例如 `yes`）時拒絕啟動，不會默默當成關閉（[開發規範 §14](../internal/dev-rules.md)） | 不小心開啟 |
| 第 2 層：開著就看得見 | socket 上的每個回應帶 `X-Dev-Auth-Bypass: active`；`/metrics` 的 `tenant_api_dev_auth_bypass_active` 是 `1`；啟動時印一行 WARN；租戶存取報告標出旁路開著 | 不擋請求，讓人在任何環境都能發現旁路開著，包括第 3 層認不出的環境 |
| 第 3 層：在 Kubernetes 內拒絕啟動 | 旁路開著，而且環境變數 `KUBERNETES_SERVICE_HOST` 非空，或 `/var/run/secrets/kubernetes.io` 存在，程序就直接中止 | 在 Kubernetes 叢集裡跑旁路，包括不經本 repo 部署檔的手動設定 |
| 第 4 層：部署前的靜態檢查 | 掃本 repo `helm/` 與 `k8s/` 底下除了 `README.md` 以外的所有檔案，出現旁路的旗標或環境變數就失敗，沒有豁免標記；pre-commit 與每個 PR 的 CI 都跑 | 把旁路寫進本 repo 部署檔的 PR |
| 第 5 層：只服務本機的 `Host` | 只在 `Host` 是 `localhost`、`localhost` 底下的名稱（例如 `app.localhost`）或 loopback 位址（`127.0.0.0/8`、`::1`）時補身分。不看 `X-Forwarded-Host` 或 `Forwarded`，那是呼叫者能自己填的。其他 `Host` 回 `401`，並在日誌記下那個 `Host` | 旁路正常開著時，別的網站用 DNS rebinding 操作它 |

前四層處理「旁路不該開卻開了」，第 5 層處理「旁路該開，但請求不是使用者自己發的」。程式碼註解、hook 名稱與 lint 訊息裡的 `Layer 1`–`Layer 5`（或 `L4`）就是這幾層。

### 只補身分，不是繞過授權

- **補上的身分照常受 `_rbac.yaml` 管。** 開發身分的群組在 `_rbac.yaml` 沒有規則，或檔案裡沒有任何規則，就看不到任何租戶。旗標繞過的是登入，不是授權。
- **真實身分不會被覆蓋。** oauth2-proxy 已經注入身分時，就用那個身分。
- **只作用在 Unix socket。** TCP port 不提供 API，也沒有身分，旁路不掛在那裡（[ADR-305](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §3）。
- **一定有 email。** 旁路開著而 email 是空的，就拒絕啟動，否則請求紀錄與 commit 裡會有一個認不出是誰的呼叫者。

## 後果與已知限制

- **正式發布的 binary 帶著這個旗標。** 五層把它圍住，但它仍是一塊要持續審視的攻擊面。
- **第 3 層只認兩個訊號。** VM 或 bare-metal 上的正式環境不會觸發它；在 Kubernetes 裡刻意把 `KUBERNETES_SERVICE_HOST` 設成空字串、又不掛 service account token 的 pod 也不會。這些情況只剩第 2 層能讓人發現。
- **第 4 層只看本 repo 的 `helm/` 與 `k8s/`。** 部署方自己的部署檔不經過它；`try-local/` 刻意不掃，因為旁路就在那裡開啟。
- **第 2 層要有人看才有用。** 平台沒有隨附對應的告警規則。要在旁路被開啟時收到通知，部署方得自己對 `tenant_api_dev_auth_bypass_active` 等於 `1` 設告警。
- **第 5 層只防瀏覽器。** 瀏覽器以外的程式可以自己填 `Host`，例如 `curl -H 'Host: localhost'`。所以本機試用的對外 port 只綁 `127.0.0.1`，⚠️ 不要改成對外開放：`demo-admins` 是平台管理員，開放等於把讀寫權限交給同網段的任何人。
- **第 5 層的前提是沒有別的服務替網頁轉送自選的 `Host`。** 例如 Grafana 的管理員可以建一個帶自訂 `Host` 標頭的資料來源，讓 Grafana 代發請求。本機試用因此做三件事；加入會轉送請求的服務時，要先確認它守得住同樣的條件：
  - Grafana 的匿名使用者只有 Viewer 角色，不能建資料來源；`Host` 不是 `localhost` 的請求會被轉址到 `localhost`。這一項不能省、只靠網路隔離：容器連不連得到宿主綁在 `127.0.0.1` 的 port，依 Docker 環境而定。
  - 只有 portal 與 oauth2-proxy 在同一個 Docker 網路。
  - 只有 tenant-api 與 oauth2-proxy 掛載 API 的 socket。
- **只能用本機名稱開本機試用。** 用區網 IP、自訂的 hosts 名稱或 `0.0.0.0` 開 portal，API 會回 `401`。改用 `localhost`、`127.0.0.1` 或 `localhost` 底下的名稱。

## 考慮過的替代方案

- **由 portal 的 nginx 注入身分。** 要在 portal 容器多掛一份設定檔，而 WSL2 的單檔掛載容易出錯；本機試用的 API port 也不經過 nginx。基於後一個原因，第 5 層同樣不能放在 nginx。
- **本機試用改用真的登入（例如起一個 dex）。** 能根除旁路，但要多跑一套身分服務，也失去免登入就能試用的體驗。
- **旁路直接給全部權限。** 省掉 `_rbac.yaml` 的設定，但旁路一旦誤開就是全權；只補身分時，影響限於那個群組的權限。
- **第 2 層改成只綁 loopback。** API 在 Unix socket 上，TCP port 只有健康檢查與指標，綁哪個位址都圍不住旁路。
- **第 5 層改成所有部署都要設的 `Host` 允許清單。** 正式部署靠 oauth2-proxy 的 session cookie，rebinding 後的網頁在攻擊者的網域上，瀏覽器不會替它帶這個 cookie。為了開發旁路讓每個部署多一個必須設對的設定，不划算。
- **第 5 層改靠瀏覽器在網頁連本機前詢問使用者。** 防護就取決於使用者用哪個瀏覽器、當下按了什麼。

## 實作位置與守住它的測試

Go 路徑相對於 `components/tenant-api/`。

| 部分 | 位置 | 測試 |
|---|---|---|
| 補身分、不覆蓋真實身分 | `internal/rbac/devbypass.go` | `internal/rbac/devbypass_test.go` |
| 第 1 層 | `cmd/server/routes.go`、`cmd/server/settings.go` | `cmd/server/me_authn_test.go`（旁路關著時沒有身分就是 `401`）、`cmd/server/envbool_test.go`（不合法的值拒絕啟動） |
| 第 2 層 | `internal/rbac/devbypass.go`（header）、`internal/handler/metrics.go`、`cmd/server/main.go`（WARN）、`internal/rbac/reverse.go`（存取報告） | `internal/rbac/devbypass_test.go`、`cmd/server/dev_bypass_startup_test.go`（WARN）、`internal/handler/audit_reverse_test.go` |
| 第 3 層 | `internal/rbac/devbypass.go`，由 `cmd/server/main.go` 在啟動時呼叫 | `internal/rbac/devbypass_test.go`、`cmd/server/dev_bypass_startup_test.go`（執行 `main`，確認它真的中止） |
| 第 4 層 | `scripts/tools/lint/check_dev_bypass_manifest.py` | `tests/lint/test_check_dev_bypass_manifest.py` |
| 第 5 層 | `internal/rbac/devbypass.go` | `internal/rbac/devbypass_test.go`、`cmd/server/dev_bypass_host_test.go`（走訪每條 API 路由） |
| 本機試用的設定 | `try-local/docker-compose.yaml` | `tests/ops/test_trylocal_rebinding.py`、`tests/ops/test_trylocal_rbac_bypass_groups.py`、`try-local/smoke.sh`（對跑起來的服務檢查） |

## 相關

- [ADR-305](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)：呼叫者身分從哪裡來
- [開發規範 §14](../internal/dev-rules.md)：開關的值不合法時拒絕啟動
- [本機試用說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)
