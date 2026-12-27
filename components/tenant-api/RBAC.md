# tenant-api 的權限設定

> 給設定權限的平台工程師：`_rbac.yaml` 怎麼寫、登入身分從哪裡來、怎麼只開放某個組織或環境的租戶。端點各要什麼權限見 [REFERENCE](REFERENCE.md#http-端點)。

## 先寫一份能用的

```yaml
# _rbac.yaml
groups:
  - name: platform-admins          # 登入服務（IdP）裡的群組名稱
    tenants: ["*"]                 # 全部租戶
    permissions: [read, write, admin]

  - name: db-operators
    tenants: ["db-a-*", "db-b-*"]  # 前綴
    permissions: [read, write]

  - name: viewers
    tenants: ["*"]
    permissions: [read]
```

- 一個人同時符合多條規則時，取得這些規則的**聯集**。
- `permissions` 至少一個，只能是 `read`、`write`、`admin`；聯邦與存取稽核要 `admin`。
- **沒有 `_rbac.yaml`，或檔案裡沒有規則，就拒絕所有存取**；沒有「先全部開放」的模式。
- 未知欄位、缺少或寫錯的 `permissions` 都是載入錯誤：啟動時拒絕啟動，執行中則繼續用上一份正確的設定並記警告。執行中的修改預設 30 秒內生效。
- 改之前先檢查：`tenant-api config check --kind rbac _rbac.yaml`（見 [OPERATIONS](OPERATIONS.md#讀出-state-與檢查管理設定state-showconfig-check)）。

列表類端點只要對**任一**租戶有讀取權就能呼叫，內容只列看得到的租戶。saved view、修改聯邦白名單、補發 AccountID 與存取稽核，要規則寫了 `tenants: ["*"]`、而且沒有 `org-scope`。

## 只開放部分環境或 domain

規則可以加 `environments: [...]` 與 `domains: [...]`，對照租戶設定裡 `_metadata` 的 `environment`、`domain`。

- 限制同時管列表與寫入；以租戶 id 直接讀取**不受**這兩個欄位限制。
- **沒有標記的租戶，在限制該欄位的規則下看不到也寫不了。**
- 寫入前與寫入後的標記都要在範圍內，所以不能把租戶改標到自己的範圍外。
- 只有平台管理員能改租戶的 `environment` 與 `domain`（含經由 `_profile` 改到，或新增帶標記的租戶）。平台管理員指 `tenants: ["*"]`、授予 `admin`、而且不帶任何範圍限制的規則。

## 用身分裡的其他資訊比對：`match`

規則沒有 `match` 時，`name` 就是要比對的群組。加了 `match`，`name` 只是標籤：

```yaml
groups:
  - name: org-4821-operators
    match:
      groups: [operators]      # 屬於其中一個群組
      claims:
        org: [ORG-4821]        # 登入 token 裡 org 的值是其中之一
    tenants: ["*"]
    permissions: [read, write]
```

- 不同條件都要成立；同一份清單裡符合一個就算。值要完全相同，不支援萬用字元。
- `groups` 與 `claims` 可以只寫一種。身分裡沒有該 claim，規則就不成立。
- 空的 `match:`、`match: {}`，以及引用了 oauth2-proxy 沒有注入的 claim，都是載入錯誤。
- 把既有規則改成 `match` 會**立刻收窄**權限。先並行新增、確認有人命中，再拿掉舊的。
- 不要把兩個不同來源的資訊對到同一個 claim 名稱，平台分不出來源。

## 依組織限制：`org-scope`

一條規則就能讓每個組織的人只碰到自己組織的租戶：

```yaml
# _rbac.yaml
groups:
  - name: 組織維運
    match:
      groups: [operators]
    org-scope: org-code        # 使用者 org-code 的值，須在該租戶的組織清單裡
    permissions: [read, write]

# _tenant_orgs.yaml（平台管理員維護；沒有 API 可以改）
tenant_orgs:
  team-alpha-01: [ORG-4821]
  team-alpha-02: [ORG-4821, ORG-5533]
  team-beta-01: []             # 還沒指派
```

- 列表、寫入、以 id 讀取都套用同一個判定。使用者沒有該 claim，或租戶沒有指派組織，就看不到也寫不了；讀別的組織的租戶與讀不存在的租戶，回應相同。
- 組織只從 `_tenant_orgs.yaml` 讀，不看租戶自己的 `_metadata`。
- 順序：**先補齊 `_tenant_orgs.yaml`，再上引用 `org-scope` 的規則**，否則中間那段時間會全部被拒。指派組織前，先確認 claim 真的送到了 tenant-api（`GET /api/v1/me` 的 `claims`）。
- 被範圍限制擋下的次數在指標 [`tenant_api_scope_denied_total`](REFERENCE.md#tenant_api_scope_denied_total)。升級前用 `tenant-api config check --kind scope` 列出會被擋掉的租戶。

## 身分從哪裡來

tenant-api 不做登入。同一個 pod 的 oauth2-proxy 完成登入後，把身分寫進 header，經 Unix socket 送進來；兩個容器讀**同一份** oauth2-proxy 設定檔（`TA_OAUTH2_PROXY_CONFIG`），所以不必另外告訴 tenant-api 要信任哪些 header（[ADR-305](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）。

- `injectRequestHeaders` 裡取自 `email` 的 header 是使用者、取自 `groups` 的是群組，其餘每個 header 是一個同名的 claim，供 `match.claims` 與 `org-scope` 引用。
- 使用者自己帶來的同名 header 會先被 oauth2-proxy 清掉，無法偽造。
- 一個 claim 有多個值時會接成一個字串，不會符合單一值的條件；群組則會拆開逐一比對。
- **GitHub 登入沒有額外的 claim**，只能用群組授權；`match.claims` 與 `org-scope` 要用 OIDC 類的登入服務（含 GitLab）。

設定檔有歧義就拒絕啟動。用 `tenant-api config check --kind oauth2-proxy FILE` 先檢查，它會印出讀到的 header 或拒絕的理由。規則：

- `email` 與 `groups` 各由一個 header 注入，其他 claim 至多一個 header。
- 每個 header 恰好一個值，直接取自登入 session：不能有前綴、basic auth、固定值（`secretSource`）、`preserveRequestValue: true` 或 `InsecureSkipHeaderNormalization: true`。
- 不能注入 token 或時間戳（`access_token`、`id_token`、`refresh_token`、`created_at`、`expires_on`）。
- header 名只用英數與單個 `-`，不能是 `Host`、`Connection` 這類轉送時會移除的 header、`User-Agent`、`Accept`、`Accept-Encoding`、`Content-Length`、`Content-Type`、`Cookie` 或 `Authorization`。
- 檔案不能含 `$`、YAML anchor／alias／merge key 或多份文件，欄位名稱要用 oauth2-proxy 的拼法。
