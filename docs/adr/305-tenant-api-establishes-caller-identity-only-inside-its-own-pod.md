---
title: "ADR-305: tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分"
tags: [adr, security, tenant-api, identity, rbac, GHSA-3g2h-rf85-5rrv]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-305
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-07-03
updated_at: 2026-12-25
---

# ADR-305: tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分

> **Language / 語言：** **中文 (Current)** | [English](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md)

## 狀態

**Accepted**（2026-11-13）

## 決策摘要

**呼叫端身分只在 tenant-api 自己的 pod 內建立。** 唯一的來源是同一個 pod 裡的 oauth2-proxy 完成登入後，經 pod 內 Unix domain socket（UDS，同一台主機上行程之間的 socket，不經網路）送進來的 header。tenant-api 的 TCP 埠不帶身分，只提供探測與 metrics；任何元件都不跨網路轉送人類身分。

## 背景

tenant-api 的 RBAC、`/me`、federation token 簽發、git 寫入的 author，都依呼叫者身分決定，而身分來自 `X-Forwarded-Email`／`X-Forwarded-Groups` 與 claim header。這些 header 沒有簽章，tenant-api 無法自行驗證；它們可信的前提只有一個：送 header 的一定是負責登入的 oauth2-proxy。

身分若能從網路進來，這個前提就不成立：在 TCP 埠上讀身分 header 時，tenant-api 分不出同 pod 的 oauth2-proxy 與網路上的呼叫者；經 da-portal 這類元件轉送時，能連到該元件就能帶上別人的 header。於是能連到這些埠的人就能主張任何身分，包括平台管理員，唯一的防線是 NetworkPolicy，而 CNI 不執行它時就沒有防線。這是 [GHSA-3g2h-rf85-5rrv](https://github.com/vencil/Dynamic-Alerting-Integrations/security/advisories/GHSA-3g2h-rf85-5rrv) 的根因。

替每個轉送元件加上 token，只能證明「轉送的元件是真的」，證明不了「它轉送的使用者是真的」。所以這個 ADR 不補強轉送，而是取消轉送。

## 決策

呼叫端身分只在 tenant-api 自己的 pod 內建立。這個決定由 §1–§7 展開，§8 是仍保留的縱深防禦，§9 把每個子句對應到測試或 lint，§10 是 oauth2-proxy 的分流設定。

### 範例：同一個請求，進來的 listener 決定結果

本機試用環境的 oauth2-proxy 設定檔（tenant-api 掛載同一份）宣告 email 與 group 由哪個 header 帶來，並把 `/api/` 導到 tenant-api 的 socket：

```yaml {.quote src="try-local/oauth2-proxy/oauth2-proxy.yaml"}
injectRequestHeaders:
- name: X-Forwarded-Email
  values:
  - claimSource:
      claim: email
- name: X-Forwarded-Groups
  values:
  - claimSource:
      claim: groups
# ...
upstreamConfig:
  upstreams:
  - id: api
    path: /api/
    uri: unix:///run/ta-human/human.sock
```

同樣的請求，經 oauth2-proxy 進 UDS 與直接打 tenant-api 的 TCP 埠，結果不同：

| 請求 | 進來的 listener | 結果 |
|---|---|---|
| `GET /api/v1/me`，經 oauth2-proxy | UDS | 身分取自 oauth2-proxy 注入的 `X-Forwarded-Email`／`X-Forwarded-Groups`，照 `_rbac.yaml` 授權 |
| `GET /api/v1/me` | TCP | 404：TCP 上沒有 API |
| `GET /health`，帶 `X-Forwarded-Email: someone@example.com` | TCP | 400：TCP 上帶身分 header 一律拒絕，不論路徑 |
| `GET /health` | TCP | 200 |

TCP 的三列由 `components/tenant-api/cmd/server/tcp_router_test.go` 斷言。第一列是 chart 部署的行為；本機試用環境免登入、oauth2-proxy 不注入身分，示範身分由驗證旁路提供（§3）。

### 1. 身分只在 tenant-api 的 pod 內建立

不在 pod 內的元件，不論是否也在 oauth2-proxy 後面，都不能替使用者主張身分。目前沒有機器身分（§4）。

**取捨**：oauth2-proxy 成為唯一的人類身分驗證者，它被攻陷就等於身分被攻陷；換到的是「身分可信」不再取決於叢集的網路設定。

### 2. listener 決定身分來源

- UDS listener 從 header 建立身分；TCP listener 沒有身分，只服務 §3 的端點。連線來自哪個 listener，由伺服器在接受連線時標記，request 無法改寫。
- TCP request 帶了任何身分 header（`X-Forwarded-Email`、`X-Forwarded-Groups`、oauth2-proxy 設定檔中注入的 header），不論路徑一律回 400，讓仍在轉送身分的舊設定立即失敗，而不是被默默忽略。
- 所有需要呼叫者身分的地方（含 rate limit 與 request log）都讀身分物件，不直接讀 header；開發模式的驗證旁路也只注入身分物件。
- UDS 不是選項：沒有 socket 路徑或 oauth2-proxy 設定檔時，tenant-api 不啟動。pod 內只有 tenant-api 與 oauth2-proxy 兩個容器掛載這個 socket。
- 信任哪些 header，由 oauth2-proxy 實際使用的設定檔決定，不另設名單：同一份檔案掛進兩個容器，tenant-api 啟動時讀其中的 `injectRequestHeaders`。oauth2-proxy 對每個注入的 header 預設先清除 client 帶來的同名值。
- 設定檔的意義必須不含糊，否則 tenant-api 拒絕啟動：
  - 每個身分 header 恰好取自一個 session claim，email 與 group 都要有；不加前綴、不轉成 basic auth、不用固定值、不保留 client 值、不關閉 header 名稱正規化。
  - oauth2-proxy 會展開環境變數參照、且不分大小寫比對欄位名稱。為了讓兩邊的解讀相同，檔案含 `$`、欄位名稱不是 oauth2-proxy 的拼法、用了 YAML alias 或 merge key、或有多份文件時，一律拒絕。
- 免登入路由不得涵蓋 `/api/`：符合免登入條件的請求（`--skip-auth-route`、`--trusted-ip`、preflight 放行）若帶著有效 session，oauth2-proxy 仍會注入身分 header，而且略過 email 網域與 group 的限制。這類旗標不在設定檔裡，由 chart 的 render 測試守住（§9 第 3 項）。

**取捨**：多一個必須存在的 socket，且 tenant-api 要解析設定檔的一小段；換到的是「proxy 注入什麼」與「tenant-api 信什麼」永遠是同一份檔案。

### 3. TCP 平面

- TCP 只註冊根路徑的 `/health`、`/ready`、`/metrics`，精確比對（結尾多一個 `/`、或 API 底下同名的路徑都不算）；其餘路徑一律 404。API 不在 TCP 上。
- 驗證旁路受 [ADR-303](./303-dev-auth-bypass.md) 的五層防線約束，且只掛在 UDS 平面。
- 本機試用與契約測試沿用同一拓撲：oauth2-proxy 在前、經共享的 socket 進 tenant-api。差別只在 oauth2-proxy 對所有請求免登入、不注入身分 header，身分由 UDS 平面的驗證旁路注入。

### 4. 機器呼叫端：目前沒有

- threshold-govern 只產生唯讀報告，不呼叫 tenant-api、不開 PR；它沒有寫入路徑，因為那需要機器身分。
- **觸發條件**：出現第一個需要呼叫 tenant-api 的機器呼叫端，且它的 image 確實帶有它要執行的指令。
- **屆時的做法**（已選定，觸發前不實作）：TCP 上加 API 路由，只接受 audience 為 tenant-api 的 ServiceAccount token，以 `k8s.io/apiserver` 現成的 TokenReview（請 Kubernetes API 驗證 token）驗證器驗證；只採用 username、丟棄 TokenReview 附帶的 group；權限寫在 `_rbac.yaml` 的機器 subject 欄位，以完整 username 精確比對，人類 group 不得以 `system:` 開頭。任何 Pod 都能為自己申請這種 token，所以安全性來自「subject 有沒有被授權」，不是「有沒有 token」。
- 觸發前不做，因為那會多出沒有消費者的權限、快取、schema 與檢查。
- **federation token**：簽發、列出、撤銷是租戶管理員的人類操作，在 portal 的 Tenant Manager 進行（§5）。需要定期自動重新簽發的部署是機器呼叫端，適用上面的觸發條件；在那之前專案不提供瀏覽器以外的簽發工具。

### 5. 不在網路上轉送人類身分

整個部署只有一個 oauth2-proxy，位在 tenant-api 的 pod 裡，依路徑分流（§10）：

- `/api/` 前綴 → tenant-api 的 UDS。portal 對後端的每一個呼叫都在這個前綴下。
- 其餘路徑 → 同一個 pod 裡的 portal 靜態檔容器。它只聽 pod 的 loopback，不讀身分 header，也不把請求轉送到任何地方。
- `/api/` 下未登入或 session 過期的請求回 401（oauth2-proxy 的 `--api-route`），不轉址到 IdP；portal 收到 401 時導去登入，不改顯示離線或示範資料。
- 本部署不提供 simulate 預覽：tenant-api 對那條路徑回 501，`code` 與 `error` 文字與純靜態 da-portal 的 nginx 回的相同，portal 不必分辨是誰回的。

連帶的部署形狀：

- **da-portal** chart 只有不經登入的純靜態部署（Tier-1），沒有 oauth2-proxy、Ingress 與反向代理。
- **recipe-preview** 是 tenant-api pod 裡的容器（可關閉），只在 pod 內的 UDS 上提供純計算，沒有網路埠，比照 [ADR-203](./203-conf-d-is-parsed-once.md) 的 generator。瀏覽器呼叫 tenant-api 的 `POST /api/v1/tenants/{id}/recipe-preview`，tenant-api 確認呼叫者對該租戶有讀取權限後才問 recipe-preview；recipe-preview 不接收、不轉送任何身分。
- 沒有「轉送者」這種身分類別或清單，兩個 chart 之間也沒有需要同步的登入設定。

**取捨**：tenant-api 的 pod 多兩個容器、共用資源，portal 的 image 版本要釘在 tenant-api chart 裡；換到的是使用者身分永遠只經過 oauth2-proxy → UDS 這一跳，且「誰能登入」只有一個判定點。

### 6. 一次生效，不設觀察期

- 會拒絕舊設定的變更（TCP 不提供 API、取消轉送、範圍軸強制）在同一個 breaking release 一起生效，受影響的元件一起升級，不先稽核再強制。
- 稽核、轉送、「UDS 是否啟用」、「是否啟用 oauth2-proxy」、範圍軸 shadow、open mode 都沒有開關。values 仍設定這些 chart key 時拒絕 render；仍帶著對應環境變數時，「未知 `TA_*` 變數拒絕啟動」的檢查讓 tenant-api 不啟動。
- 理由：採用者極少；稽核與 shadow 階段證明不了沒有偽造、也證明不了沒有人受影響。

### 7. 授權範圍（scope）模型

角色來自 IdP group，範圍（哪些租戶、環境、domain、組織）來自已驗證的身分屬性。

- **哪些屬性可以當授權依據**：只有 oauth2-proxy 從簽章 token 取出、使用者改不了的 claim。`_rbac.yaml` 引用 oauth2-proxy 設定檔沒注入的 claim 即載入失敗（§2；tenant-api 沒有獨立的 claim header 設定）。oauth2-proxy 只有 OIDC 類的 provider（含 GitLab）會取出額外 claim，GitHub provider 不會，所以 GitHub 部署只能用 group 決定範圍。
- **claim 以名稱區分來源**：tenant-api 分不出兩個來源寫進同一個 claim 名稱的值，所以部署不得把不同來源對到同一個 claim 名稱。
- **決定範圍的資料由平台控管**：
  - 組織與租戶的對應寫在 conf.d 的 `_tenant_orgs.yaml`，沒有寫入 API，經 git 修改。
  - 環境與 domain 標記寫在 `_metadata`，只有不受任何範圍限制的平台管理員能經 API 變更：有一條規則對 `tenants: ["*"]` 授予 admin，且不帶組織、環境或 domain 範圍。其他人的寫入若新增、修改或刪除標記，回 403。
  - 理由：標記決定哪些規則涵蓋這個租戶，改標記等於修改 `_rbac.yaml`，而 API 不提供修改它的途徑。只限部分環境的管理員若能改標記，就能把租戶在自己管的環境之間搬動，交給目的環境的每條規則；寫入前後的範圍檢查擋不住，因為兩個狀態都在它的範圍內。
  - 判定比的是寫入前後的標記，適用於整檔寫入（PUT），以及改 `_profile` 的 batch（選到帶不同標記的 profile 也算改標記）。其他部分寫入照原樣保留 `_metadata`，不受此限。
  - 租戶檔的 `_metadata` 解不開時，整檔寫入無法證明保留了原本的標記，所以只放行上述管理員，或經 git 修復。整個檔不是合法的 YAML、或頂層與 `tenants` 的形狀不對時，任何人（含管理員）都不能經 API 覆寫，回 409 `TENANT_GIT_MANAGED`，只能經 git 修復。能解析但沒有宣告這個租戶的檔、或指不到檔案的 symlink，視同尚無檔案。
  - **標記讀自哪個檔，各個面用同一套順序**（租戶清單、依設定推算的狀態、寫入範圍判定、離線檢查）：
    1. 根目錄的 platform 檔讀不到：所有租戶的標記都視為讀不到，不會只讀租戶自己的 `_metadata`。
    2. 根目錄以租戶命名的檔有宣告它：讀那個檔。
    3. 沒有這個檔，或它能解析但沒宣告這個租戶：讀 exporter 認定宣告它的那個檔裡它自己的區塊，與 `/metrics` 相同。
    4. 以它命名的檔讀不到或無法解析：視為讀不到，**不**改讀別的檔。exporter 會略過這種檔；若改讀另一個也宣告了這個 id 的檔，那個檔的作者就能替不屬於他的租戶決定範圍。
  - 標記讀不到的租戶，清單不對有環境或 domain 限制的規則列出它，寫入範圍判定視為未標記。
  - PUT 與 batch 的寫入範圍與標記，在寫入鎖內對實際落地的那棵樹再判定一次（直接寫入模式是服務中的設定樹，PR 模式是最新的 base）：排在前面的寫入可能已改了這個租戶檔，鎖外的判定只能提早拒絕。自訂告警的寫入不會改到標記，只重判寫入範圍。
- **一律強制**，沒有 shadow 或「只記錄不擋」的選項：
  - 環境與 domain 軸約束租戶清單（含搜尋）與寫入：未標記的租戶在限制該軸的規則下不列出、不可寫。
  - 組織軸另外約束以 id 讀取單一租戶，以及群組成員與 PR 清單：沒有對應組織的租戶在有組織範圍的規則下不可見、不可寫。
  - ⚠️ 以 id 讀取**不**受環境與 domain 軸約束：規則的 `tenants` 涵蓋某個租戶時，呼叫者能直接讀它，即使清單沒列出。要限制讀取，用 `tenants` 或組織範圍。
- **升級前以離線檢查列出受影響的租戶**：`tenant-api config check --kind scope` 用 server 的讀取與判定函式，對每條範圍軸列出「有範圍限制的規則 × 該規則因此不授予的租戶」：未標記的要補標記，標記讀不到的要修租戶檔。有 finding 即非零退出。它只讀設定，結果不依賴流量。
- **沒有 open mode**：未設定 `_rbac.yaml`、或檔內沒有任何規則時，拒絕所有存取；`/api/v1/me` 仍回答已登入的呼叫者，但只說他沒有任何授權。
- **逆向查詢**：輸入租戶，列出哪些規則能碰它、在什麼條件下，供稽核使用；它不參與授權判定。

group 以 IdP 給的字串原樣比對（GitLab 是 full path，例如 `org/subteam`），不加 provider 前綴。

### 8. 仍然保留的縱深防禦

- NetworkPolicy 保留，chart 不允許關閉它；但本 ADR 的安全性不依賴 CNI（叢集的網路外掛）是否執行它。
- oauth2-proxy 在登入時取得 group 並存在 session 裡；使用者被移出 group 後，權限要到 session 重新整理或到期才更新（各 provider 在重新整理時是否重抓 group 不同）。chart 的 `oauth2Proxy.cookieExpire`／`oauth2Proxy.cookieRefresh` 可縮短這段時間。

### 9. 決定以測試與 lint 表達

下列檢查是這些決定的單一來源。每個子句有固定編號；實作它的測試或 CI 步驟在上一行標記 `adr-check: ADR-305/9.3b`，「實作位置」由這些標記產生。

1. TCP 平面（§2、§3）：
   - **1a** TCP 只註冊 §3 列舉的路徑（精確比對）。
   - **1b** 其餘路徑回 404。
   - **1c** TCP 上帶任何身分 header 回 400。
2. 身分只在 UDS 平面建立，以架構測試表達（§2）：
   - **2a** 從 header 建立身分只發生在 UDS listener 的路徑上。
   - **2b** rate limit、request log 與驗證旁路都不讀身分 header。
3. chart render（§2、§5）：
   - **3a** 整個部署只有一個 oauth2-proxy。
   - **3b** `/api/` 未登入回 401。
   - **3c** 只有 tenant-api 與 oauth2-proxy 掛載 human socket。
   - **3d** UDS 必定存在。
   - **3e** oauth2-proxy 與 tenant-api 掛載同一份設定檔。
   - **3f** 正式部署的 oauth2-proxy 沒有任何涵蓋 `/api/` 的免登入條件（§3 的開發拓撲依 ADR-303 隔離，不在此限）。
   - **3g** portal 容器實際載入的 nginx 設定（不論來自 chart 或 image）沒有任何轉送。
4. portal（§5）：
   - **4a** portal 原始碼呼叫的每個後端路徑都在 `/api/` 前綴下。
   - **4b** simulate 路徑回 501，`code` 與 `error` 文字與 da-portal nginx 回的相同。
5. 不轉送身分、刪除的設定不存在（§4、§5、§6）：
   - **5a** 掃描 helm、k8s manifest 與 rule-pack：沒有任何設定把身分 header 跨網路轉送給任何元件。
   - **5b** §6 所列開關的 chart key 不存在，設定它即拒絕 render。
   - **5c** 沒有 threshold-govern 的 CronJob、它在 NetworkPolicy 的放行與它的告警。
   - **5d** §6 所列開關的環境變數不在 tenant-api 的已知清單裡。
6. 授權範圍（§7）：
   - **6a** oauth2-proxy 設定檔不符合 §2 的形狀時，tenant-api 拒絕啟動。
   - **6b** 解析時拒絕不符的形狀，fixture 至少涵蓋：保留 client 值、固定值、前綴、claim 對錯、缺 email 或 group、環境變數參照、非標準拼法的欄位名稱。
   - **6c** 沒有規則的 `_rbac.yaml` 拒絕所有存取。
   - **6d** 不存在恢復 open mode 的開關。
   - **6e** 非平台管理員的寫入若變更租戶的環境或 domain 標記、或覆寫標記讀不到的租戶檔，即被拒絕。
   - **6f** 6e 的判定與寫入範圍都在寫入鎖內、對寫入落地的那棵樹進行。
7. 離線檢查（§7）：
   - **7a** `tenant-api config check` 對每條範圍軸列出未標記與標記讀不到的租戶並非零退出，以固定 fixture 測試。
   - **7b** 它與 server 租戶清單的判定逐條規則一致。
   - **7c** CI 對 repo 內的範例設定執行它。
8. 引用檢查（本 ADR 與 [#1667](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1667)）：
   - **8a** repo 內寫成 `ADR-NNN §小節` 的引用（含連結形式、跨行、同一行接著列出的小節）都對應到該 ADR 存在的小節；後面緊接引號裡的名稱或項目編號時，它也要在那個小節裡。
   - **8b** 寫了 `ADR-NNN` 而沒有那份 ADR，一律失敗（`CHANGELOG.md` 已發布的段落除外）。
9. oauth2-proxy 設定檢查（§10）：
   - **9a** CI 以 chart 釘住的 oauth2-proxy image（同一個 digest）對 chart 產生的設定檔執行設定檢查（`--config-test`）。
   - **9b** CI 以同版本的 oauth2-proxy 程式庫斷言分流結果與 §10 的範例一致。

### 10. oauth2-proxy 的分流設定

oauth2-proxy 以結構化設定檔（`--alpha-config`）執行，每條 upstream 的路徑與目的地分開設定。chart 產生的設定檔就是下面這兩條 upstream（另有 header 注入、provider 與 listener 位址）；這段設定與下表由 §9 第 9 項的測試直接從本文讀出，以 chart 釘住的同版 oauth2-proxy 程式庫驗證：

```yaml
upstreamConfig:
  upstreams:
  - id: api
    path: /api/
    uri: unix:///run/ta-human/human.sock
  - id: portal
    path: /
    uri: http://127.0.0.1:8081
```

分流結果：

| 請求路徑 | 送到 |
|---|---|
| `/api/v1/me?x=1` | UDS，路徑與 query 原樣 |
| `/api/` | UDS |
| `/api`、`/apix` | portal |
| `/`、`/index.html` | portal |

- **命令列旗標做不到**：`--upstream=unix://…` 的路由路徑固定為 `/`，與 portal 的 `/` 衝突，設定驗證失敗（`multiple upstreams found with path "/"`）。
- 用結構化設定檔時，provider、header 注入與 listener 位址都寫在檔案裡，對應的旗標不能再並用；session、cookie、`--api-route` 等其他旗標照舊。
- oauth2-proxy 標示這個檔案的結構可能在 minor 版之間變動。它以嚴格模式解析，出現不認得的欄位即拒絕啟動，所以結構變動會立即失敗；§9 第 9 項讓它在 CI 就失敗。

## 後果與已知限制

- **對既有部署是 breaking**，受影響的元件要一起升級（§6）：
  - 經 da-portal 或 recipe-preview 轉送身分、或在 TCP 上呼叫 API 的請求會被拒絕；需要登入的 portal 改由 tenant-api 的部署提供。
  - 沒有規則的 `_rbac.yaml` 不允許讀取，範圍軸一律強制（§7）；升級前以離線檢查列出並補齊標記。
  - 管理員都帶環境或 domain 限制的部署，標記與標記讀不到的租戶檔只能經 git 修改。
- oauth2-proxy 是唯一的人類身分驗證者，image 以 digest 釘住；升級它時可能要同步修改 chart 產生的設定檔與 tenant-api 解析的那一段（§10）。
- 授權範圍的限制（§7）：GitHub 部署只能用 group 決定範圍；兩個來源寫進同一個 claim 名稱時分不出來；環境與 domain 軸不約束以 id 讀取。
- 被移出 group 的使用者，權限在 session 更新前仍有效（§8）。
- tenant-api 的 pod 同時承載 API、portal 與 recipe-preview，三者一起擴縮。

## 考慮過的替代方案

- **逐跳認證**（每個轉送元件加上自己的 workload token，先稽核再強制），或繼續信任 da-portal 與 recipe-preview 的轉送：token 只證明元件，不證明它轉送的使用者；問題縮小成「能連到轉送元件的 Pod」，沒有消除；稽核階段也證明不了沒有人偽造。
- **兩個 oauth2-proxy 共用 session cookie**：仍在網路上轉送人類憑證，且「誰能登入」有兩個判定點。
- **轉送使用者 token（RFC 8693 token exchange）**：GitHub 與 GitLab CE 的 access token 是不透明的，沒有可驗證的 token 可轉送。
- **HMAC 簽章 header**：金鑰的分發與輪替要自己做，等於實作一個較弱的 ServiceAccount token。
- **相信 loopback 來源 IP**：同 pod 的其他容器也是 loopback。
- **Ingress 依路徑分流、portal 不經登入**：Ingress 不能指向別的 namespace 的 Service，兩個 Ingress 的 host、redirect URL、TLS 要跨 chart 人工配對。
- **由 portal nginx 把 `/api/` 轉給 oauth2-proxy，或由 tenant-api 提供靜態檔**：前者讓 portal 容器重新出現轉送；後者要在 Go 裡重做 CSP、快取與 SPA fallback。
- **recipe-preview 留在 pod 外、以 TokenReview 驗證 tenant-api**：多一個網路埠與一組驗證設定。
- **另設 tenant-api 的 claim header 設定**：多一份要同步的設定，設錯時 tenant-api 無從察覺。
- **現在就建機器身分**：沒有消費者（§4）。屆時也不採用 oauth2-proxy 的 `--extra-jwt-issuers`（本地驗簽沒有撤銷），以及 kube-rbac-proxy 或 SubjectAccessReview（權限寫在 Kubernetes RBAC，逆向查詢看不到）。
- **範圍軸先以 shadow 模式上線**：「會被拒絕」的計數只在有流量時才動；租戶可列舉，離線檢查較可靠。
- **以 OIDC ID token 當 API 憑證**：ID token 的 audience 是 OAuth client 而非 API，可跨服務重放（[oauth.net](https://oauth.net/id-tokens-vs-access-tokens/)）。

延後，各有觸發條件：

- **驗證使用者的 JWT access token**：客戶的 IdP 能發 audience 為 tenant-api、且含 group 的 JWT access token（[RFC 9068](https://datatracker.ietf.org/doc/html/rfc9068)）時，以新的身分來源加在 UDS 平面，不改 §1–§5；claim 也才有真正的發行者命名空間。
- **SPIFFE/SPIRE、service mesh**：出現跨叢集或非 Kubernetes 的機器呼叫端時。
- **身分代理（Dex、Keycloak）與 group 加 provider 前綴**：同一部署需要第二個登入來源時；單一 provider 沒有碰撞。

## 實作位置

由 `scripts/tools/dx/gen_adr_checks.py --write` 依原始碼中的 `adr-check:` 標記產生，不要手改。括號內是標記下方的測試或 CI 步驟。

<!-- BEGIN GENERATED: adr-checks section=9 -->
- **1a**：`components/tenant-api/cmd/server/tcp_router_test.go`（`TestTCPRouter_RegistersOnlyTheProbeRoutes`）
- **1b**：`components/tenant-api/cmd/server/tcp_router_test.go`（`TestTCPRouter_EverythingElseIs404`）
- **1c**：`components/tenant-api/cmd/server/tcp_router_test.go`（`TestTCPRouter_IdentityHeaderIs400`）
- **2a**：`components/tenant-api/internal/rbac/devbypass_test.go`（`TestResolveIdentity_IgnoresHeadersOnTCP`）；`components/tenant-api/internal/rbac/identity_arch_test.go`（`TestHeaderResolutionOnlyInResolveIdentity`、`TestIdentityHeaderNamesOnlyInTheirOwners`）
- **2b**：`components/tenant-api/internal/rbac/identity_arch_test.go`（`TestRateLimitLogAndBypassReadNoRequestHeader`）
- **3a**：`tests/helm/test_identity_single_hop.py`（`test_no_raw_manifest_runs_an_oauth2_proxy`、`test_the_only_oauth2_proxy_is_in_the_tenant_api_pod`）
- **3b**：`tests/oauth2-proxy/chart_test.go`（`TestChartAPIRouteIsTheSameInEveryVariant`）；`tests/oauth2-proxy/image_config_test.sh`
- **3c**：`tests/helm/test_human_socket_guard.py`（`test_render_default_points_upstream_at_socket`）；`tests/helm/test_tenant_api_portal_container.py`（`test_portal_container_mounts_no_identity_or_secret`）
- **3d**：`components/tenant-api/cmd/server/tcp_router_test.go`（`TestCheckIdentityPlaneFlags`）；`tests/helm/test_human_socket_guard.py`（`test_deployment_wires_the_socket`、`test_render_default_points_upstream_at_socket`、`test_render_without_proxy_fails`、`test_socket_path_is_a_chart_constant`）
- **3e**：`tests/helm/test_oauth2_proxy_alpha_config.py`（`test_both_containers_read_the_same_file`）
- **3f**：`tests/oauth2-proxy/chart_test.go`（`TestChartConfig`、`TestChartOAuth2ProxyEnvIsAllowlisted`）
- **3g**：`tests/helm/test_tenant_api_portal_container.py`（`test_portal_runs_the_charts_config_and_it_forwards_nothing`）
- **4a**：`tools/portal/tests/api-fetch.test.ts`（`apiFetch: the path`）；`tools/portal/tests/network-calls-only-in-api-fetch.test.ts`（`network calls only in apiFetch`）
- **4b**：`components/tenant-api/cmd/server/simulate_route_test.go`（`TestSimulateNotProvided`）；`tests/shared/test_portal_simulate_not_provided.py`（`test_tenant_api_answers_the_same_body`、`test_tenant_api_answers_the_same_code`）
- **5a**：`tests/helm/test_identity_single_hop.py`（`test_no_raw_manifest_or_rule_pack_names_an_identity_header`、`test_no_rendered_object_but_the_oauth2_proxy_config_names_an_identity_header`）
- **5b**：`tests/helm/test_tenant_api_machine_identity_removed.py`（`test_a_removed_key_fails_the_render`、`test_values_yaml_carries_no_removed_key`）；`tests/helm/test_tenant_api_scope_switches_removed.py`（`test_a_removed_key_fails_the_render`、`test_values_yaml_carries_no_removed_key`）
- **5c**：`tests/shared/test_threshold_govern_write_path_removed.py`（`test_no_chart_mentions_threshold_govern`、`test_no_network_policy_admits_the_threshold_govern_pod`、`test_no_threshold_govern_cronjob`、`test_no_threshold_governance_stale_alert`、`test_tenant_api_chart_has_no_threshold_govern_allowance`）
- **5d**：`components/tenant-api/cmd/server/env_check_test.go`（`TestCheckTAEnv_RefusesSettingsADR305Removed`）
- **6a**：`components/tenant-api/cmd/server/identity_config_startup_test.go`（`TestMainRefusesAnAmbiguousOAuth2ProxyConfig`）
- **6b**：`components/tenant-api/internal/proxyconfig/proxyconfig_test.go`（`TestLoad_RefusesAmbiguousShapes`、`TestParse_Refusals`）
- **6c**：`components/tenant-api/internal/rbac/empty_config_mode_test.go`（`TestEmptyRuleSet_EveryEntryPointDenies`、`TestEmptyRuleSet_LegacyShimsDeny`）
- **6d**：`components/tenant-api/cmd/server/env_check_test.go`（`TestCheckTAEnv_RefusesSettingsADR305Removed`）；`tests/helm/test_tenant_api_scope_switches_removed.py`（`test_a_removed_key_fails_the_render`、`test_the_default_render_sets_no_removed_variable`、`test_values_yaml_carries_no_removed_key`）
- **6e**：`components/tenant-api/internal/handler/label_guard_test.go`（`TestLabelGuardBatchDirect`、`TestLabelGuardPutDirect`、`TestLabelGuardPutNewTenant`、`TestLabelGuardPutPRModeUnreadableBase`、`TestLabelGuardUnreadableLabelsBefore`）
- **6f**：`components/tenant-api/internal/handler/fresh_base_scope_test.go`（`TestPRModeOrgScopeJudgedOnFreshBase`、`TestPRModeScopeAuthoritativeOnFreshBase`、`TestPRModeScopeJudgedEvenWhenTheTreeMovedMidRequest`）；`components/tenant-api/internal/handler/label_guard_test.go`（`TestLabelGuardBatchDirectRelabelLandsFirst`、`TestLabelGuardBatchPRModeBaseDrift`、`TestLabelGuardPutDirectRelabelLandsFirst`、`TestLabelGuardPutPRModeBaseDrift`、`TestLabelGuardPutPRModeUnreadableBase`、`TestScopeGateDirectNoopFirstOpStillJudged`、`TestScopeGateDirectRelabelLandsFirst`）
- **7a**：`components/tenant-api/cmd/server/scope_check_test.go`（`TestConfigCheckScope_Fixture`）
- **7b**：`components/tenant-api/internal/handler/scope_gap_planes_test.go`（`TestScopeGapsMatchEveryPlane`）
- **7c**：`.github/workflows/ci.yml`（`Scope check on the try-local sample config (ADR-305 §7)`）
- **8a**：`tests/lint/test_check_adr_section_refs.py`（`test_a_broken_reference_is_reported_on_the_line_with_the_adr`、`test_a_quote_wrapped_onto_the_next_line_is_one_quote`、`test_a_section_named_in_one_language_holds_the_other_files_text`、`test_a_section_not_continuing_the_reference_is_not_its_section`、`test_existing_sections_pass`、`test_link_and_line_break_references_are_checked`、`test_missing_sections_fail`、`test_names_inside_the_section_pass`、`test_names_not_inside_the_section_fail`、`test_the_repository_is_clean`）
- **8b**：`tests/lint/test_check_adr_section_refs.py`（`test_a_number_with_no_adr_fails`）
- **9a**：`.github/workflows/ci.yml`（`Run --config-test in the chart's oauth2-proxy image (by digest)`）；`tests/oauth2-proxy/image_config_test.sh`
- **9b**：`tests/oauth2-proxy/chart_test.go`（`TestChartConfig`）；`tests/oauth2-proxy/routing_test.go`（`TestADRSection10Routing`）；`tests/oauth2-proxy/version_test.go`（`TestLibraryVersionIsTheChartImage`）
<!-- END GENERATED: adr-checks -->

## 相關

- [GHSA-3g2h-rf85-5rrv](https://github.com/vencil/Dynamic-Alerting-Integrations/security/advisories/GHSA-3g2h-rf85-5rrv)
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md)：tenant-api 把設定寫回 git，身分由本 ADR 決定
- [ADR-303](./303-dev-auth-bypass.md)：開發模式驗證旁路的隔離
- [ADR-203](./203-conf-d-is-parsed-once.md)：以 pod 內 UDS 提供計算的先例
- [`governance-security.md`](../governance-security.md)：NetworkPolicy 與 8080 的現況
