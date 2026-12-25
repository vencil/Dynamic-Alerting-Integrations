---
title: "ADR-404: 租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點"
tags: [adr, federation, multi-tenant, security]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-404
tracking_kind: adr
status: accepted
domain: tenant-api
created_at: 2026-05-11
updated_at: 2026-12-25
---

# ADR-404: 租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點

> **Language / 語言：** **中文 (Current)** | [English](./404-tenants-pull-their-own-metrics-back.en.md)

## 狀態

**Accepted**（2026-05-11）

## 決策摘要

租戶要把**自己**的指標從平台拉回自家的 Prometheus／VictoriaMetrics（下稱 federation，聯邦查詢）。平台**不自寫查詢端點**，而是在儲存後端前面放開源的 [prom-label-proxy](https://github.com/prometheus-community/prom-label-proxy)：它解析每個 PromQL（Prometheus 的查詢語言）查詢，把 `{tenant="<租戶>"}` 強制加進每個 selector（查詢裡挑選時間序列的條件），租戶因此只查得到帶自己 `tenant` 標籤的 series（時間序列）。

proxy 前面再放一個 Envoy gateway，負責驗 JWT（JSON Web Token，tenant-api 簽過章的短效憑證）、查撤銷清單、限流；儲存後端自己設單次查詢的資源上限。三層各做自己擅長的事，沒有一層是自寫的查詢引擎。

欄位、數值、判定表、告警門檻與實作位置在[〈租戶指標聯邦規格〉](../design/tenant-metrics-federation.md)。

本 ADR 與 [ADR-401](./401-multi-cluster-deployment.md) 是兩件事：ADR-401 是**平台內部**的多叢集 federation（中央 exporter 服務邊緣叢集）；本 ADR 是**跨出平台邊界**，租戶把資料拉走。

## 背景

### 租戶要什麼

已有自建 Prometheus／VictoriaMetrics 的租戶，想把屬於自己的指標子集拉回去，用來：

- 由自己的 SRE 團隊做長期保留（平台的預設保留期可能不符合合規要求）；
- 接進既有的 Grafana 看板與值班流程；
- 自己評估告警，不依賴平台的 Alertmanager。

被拉走的資料離開平台的控制範圍後，可能被租戶再轉送、再保存，所以租戶隔離與稽核要求比平台內部更嚴。

### 難在哪裡

「給租戶開一個讀取端點」表面簡單，實際有四個交叉約束：

1. **租戶隔離**（強制）：租戶 A 絕不能讀到租戶 B 的資料。儲存後端本身沒有強制的標籤過濾；自寫端點很容易在某個維度上漏掉過濾（有些指標以 cluster、node、namespace 為鍵，不帶租戶），變成跨租戶外洩。
2. **爆炸半徑**（強制）：一個沒有上限的查詢可以拖垮儲存後端，波及其他租戶與平台自己的告警評估。
3. **Token 的生命週期**（強制）：簽發、到期、撤銷都要有明確的做法。
4. **工程成本**（限制）：自寫端點加上多租戶的查詢改寫引擎，是數個月的工作量。

## 決策

### 請求路徑

```mermaid
flowchart LR
    API["tenant-api（簽發 federation JWT）"]
    G["租戶自管的 Grafana / Prometheus"]
    GW["federation-gateway · Envoy（驗章 / 撤銷 / 限流）"]
    PX["federation-proxy · prom-label-proxy"]
    ST[("平台儲存 · Prometheus / VictoriaMetrics")]

    API -. "4h RS256 JWT" .-> G
    G -- "federation 查詢 + Bearer JWT" --> GW
    GW -- "已驗證的請求" --> PX
    PX -- "注入 tenant 標籤後轉送" --> ST
```

平台負責四件事：

1. **部署 proxy 與 gateway**：`helm/federation-proxy`（prom-label-proxy，可放在 Prometheus、Thanos 或單機 VictoriaMetrics 前面）與 `helm/federation-gateway`（Envoy）。
2. **tenant-api 的 token 端點**：`POST`／`GET`／`DELETE /api/v1/federation/tokens`，簽發、列舉、撤銷租戶的 federation token。
3. **白名單**：平台維護可被拉走的指標白名單，租戶從中選自己的子集。
4. **稽核日誌與指標**：誰拉了什麼、多少、有沒有被拒。

VictoriaMetrics **叢集版**不經 prom-label-proxy：它本身以 URL 路徑上的 `accountID` 分租戶，gateway 的 `vm-cluster` 模式直接把路徑改寫到該租戶的帳號底下（`tenant_id` 取自已驗證的 JWT）。這個模式有兩項限制：`tenant_id` 必須本身就是該租戶的 `accountID`（十進位整數，沒有名稱對照），像 `db-a` 這樣的租戶 ID 會收到 403；只轉送 `/api/v1/` 底下的路徑，而且不是全部（[細節](../design/tenant-metrics-federation.md#請求路徑)）。

### 隔離與治理的分界

- **安全邊界（資料面）**：跨租戶隔離完全來自 proxy 注入的 `{tenant="<X>"}`。租戶查得到的，恆等於帶它自己 `tenant` 標籤的 series。某個指標在資料層沒帶 `tenant` 標籤時，結果是空的，不是外洩。
- **治理邊界（控制面）**：白名單與租戶子集是目錄、收錄檢查的對象、子集挑選的依據，**不在查詢路徑上擋任何東西**。

```
平台白名單（平台維護）：允許租戶拉的指標
            ↓ 取交集
租戶子集（租戶經 API 自管）：從白名單中挑自己要的
            ↓ 僅供參考，不強制
prom-label-proxy：對每個查詢強制注入 tenant="<X>"
```

白名單無法在查詢路徑上強制：prom-label-proxy 只做標籤注入，沒有指標名稱的允許清單；gateway 也無法可靠地從 PromQL 裡辨認指標名稱。租戶查白名單外的指標，proxy 一樣注入它自己的 `tenant`，它只拿得到自己的資料，所以「查自己的自訂指標」是功能，不是漏洞。「租戶子集 ⊆ 白名單」只是治理上的一致性：白名單移除了某個指標而租戶子集還留著時，讀取端取交集修正（read-repair），不回頭改租戶的紀錄。

白名單（`_federation_policy.yaml`）與每個租戶的子集（`_federation.<tenant>.yaml`）存在 tenant-api 的 state store，不在 git 裡；為什麼這樣放、寫入一致性與備份還原見 [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)。

> ⚠️ **從白名單移除指標，擋不住對它的查詢。** 知道名稱的租戶仍可直接送那個 PromQL，拿到自己的資料。要緊急阻斷某個指標被拉走（例如發現它夾帶個資），必須在**寫入階段**處理：抓取 job 的 `metric_relabel_configs`（或 remote write 的 `write_relabel_configs`）以 `action: drop` 丟掉該指標。`relabel_configs` 不行，它在抓取之前作用於抓取目標，那時還沒有指標名稱。丟棄只影響之後寫入的資料，已經存進後端的仍查得到，要另外從後端刪除。

### 資料層的租戶標籤

平台資料層的租戶標籤名是 **`tenant`**，proxy 注入的就是這個標籤。

白名單裡的每個指標，平台**必須**確保存進後端的序列已帶 `tenant` 標籤。否則 proxy 注入 `{tenant="<X>"}` 後查詢結果是空的：租戶看到看板一片空白、回報「federation 壞了」，SRE 得從 token 一路查到 scrape 設定才找得到原因。基礎設施指標在抓取時不補 `tenant`（[ADR-402](./402-tenant-mapping-topologies.md)），所以原始的 `container_*`、`kube_*` 不收進白名單，改收規則包算好、已帶 `tenant` 的 recording rule 輸出，例如 `tenant:container_*`（[容易踩到的指標](../design/tenant-metrics-federation.md#資料層的租戶標籤)）。

### 白名單收錄檢查

平台把新指標加進白名單時（`PUT` 白名單），tenant-api 對每個**新加入**的指標問後端：過去 24 小時有沒有帶 `tenant` 標籤的 series。

- **有 series、但「沒有任何 series 帶 `tenant`」才擋下，而且不可強制。** 這代表 scrape 設定沒打標籤，federate 之後對每個租戶都是空的。判準不是「有 series 缺 `tenant`」：共享的 Kubernetes 叢集裡，`up` 這類指標在租戶的抓取目標上帶 `tenant`、在平台的目標（kube-system、API server）上不帶；proxy 注入後每個租戶只看得到自己的 series，那些沒標籤的平台 series 無害。若以「任一 series 缺標籤」為準，所有 Kubernetes 原生指標都會永遠進不了白名單。
- **其他疑慮只警告，帶 `force` 加理由就能通過**：過去 24 小時完全沒有 series、後端查不到、標籤名稱像個資。剛上線的服務與稀疏指標都是合法情況，查不到不能證明指標壞了，名稱推測也必然不精準。全部硬擋會讓誤判鎖死合法操作；區分「結構性錯誤（擋下）」與「資料時序上的缺漏（警告、人工確認）」是平台防護的一貫做法，例如 [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.md) 的基數防護。
- **只用 series metadata API（`GET /api/v1/series`），不用 range query。** 後者會把 24 小時的原始樣本載進記憶體，高基數指標可能讓 Prometheus 記憶體耗盡。

判定表、呼叫上限、強制通過留下的紀錄與實際輸出見[規格](../design/tenant-metrics-federation.md#白名單收錄檢查)。

### Token

- **效期預設 4 小時，到期前由租戶自己重新簽發，不做滑動續期。** 短到撤銷不再那麼關鍵，長到重簽不擾人；不做滑動續期讓實作簡單。
- **gateway 只信驗證過的 claim。** 租戶由 JWT 內的 `tenant_id` claim 決定，不信請求裡帶的值：查詢字串或 header 裡的租戶 id 都可以偽造。
- **由 tenant-api 簽發，而且只替 conf.d（平台存放租戶設定的 git 目錄）恰好一個檔宣告的租戶簽發。** 沿用既有的 tenant-api 認證流程，不另起服務；呼叫者要有該租戶的 admin 權限。要求租戶存在，是因為 gateway 的每租戶限流以 token 的 `tenant_id` 為鍵：前綴授權（`team-a-*`）的管理員若能替任意名字簽發，就能換一個名字換一份額度。
- **每租戶同時有效的 token 最多 16 個**，讓「輪流用多個 token 放大配額」有上限。
- **撤銷要經 ConfigMap 同步與重讀，不是即時生效。** 撤銷紀錄被竄改的偵測見 [ADR-406](406-detecting-a-silently-undone-federation-token-revocation.md)。
- **簽章用 RS256，gateway 按 `kid`（公鑰的指紋）直接選鑰。** 輪替期間可以有多把鑰，偽造簽章的洪水也不會放大 RSA 驗章成本。

**gateway 的限流是撤銷之外必備的補償控制**：撤銷生效前、或撤銷機制失效時，外洩的 token 在剩餘效期內仍可使用，限流保證它即使被並發濫用，也打不滿後端的 CPU。缺了限流，4 小時的曝險就變成 4 小時的阻斷服務窗口。

端點的錯誤碼、簽發速率、撤銷集的位置與金鑰的產生見[規格](../design/tenant-metrics-federation.md#token)。

### 三層資源防護

prom-label-proxy 是很輕的中介層：解析 PromQL、注入標籤、把請求原樣轉給後端。它不解析回應、不追蹤每個 token 的狀態，扛不了 series 上限或並發控制。所以資源防護分在三層，請求依序經過：

- **gateway（Envoy）**：每個 IP、每個 token、每個租戶的限流，加上每個 token 同時進行的查詢數上限，防止 token 層級的濫用。
- **proxy（prom-label-proxy）**：強制注入 `{tenant="<X>"}`，租戶隔離的核心。
- **儲存後端**：單次查詢的資源上限，防止一個查詢耗盡記憶體。

三層缺一不可，職責也不能錯放：指望 proxy 擋 series 上限，最後還是得自寫中介層，違背不自寫端點的初衷。

#### 儲存後端的查詢上限

儲存後端自己限制單次查詢能讀的樣本數或 series 數，以及查詢時間。平台自帶的 Prometheus 已設好（單次查詢最多 5M 個樣本、25 秒）；VictoriaMetrics 不是平台部署的元件，由使用它的人照[規格的參數表](../design/tenant-metrics-federation.md#儲存後端的查詢上限)設定。

**逾時要內短外長，不能相等**：儲存後端 25 秒、gateway 路由 30 秒。內層先逾時，才能砍掉查詢、釋放記憶體，並把精確的錯誤碼回給 gateway 記錄。兩層相等會互搶：gateway 的計時從請求抵達就開始，會先回 504，而 Prometheus 還在跑，乾淨的錯誤無處可回。

#### Gateway 驗章、撤銷與限流

gateway 是 Envoy（distroless 映像：只含執行檔與必要函式庫、沒有 shell 與套件管理器），交付為 `helm/federation-gateway`。選 Envoy 的關鍵：最不能錯的 RS256 驗章交給原生的 `jwt_authn` filter，純設定、不必自己寫驗章邏輯。

- **便宜的檢查先做。** 每 IP 限流在驗章之前，偽造 token 的洪水在花掉任何 RSA 運算之前就被丟掉；驗章之後才查撤銷集，再做每 token、每租戶限流。
- **限流以驗證過的 `token_id`、`tenant_id` 為鍵，不以 IP 為鍵**：否則同一個公司 NAT 後面的租戶會互相影響。每 token 限流擋單一外洩 token 的濫用；每租戶限流擋「輪流使用最多 16 個 token 來放大配額」。
- **每 token 的目標是持續約每分鐘 30 次，可調範圍每分鐘 15 到 60 次。** 刻意不用一般 Web API 的量級（例如每秒 10 次）：PromQL 查詢很耗 CPU 與記憶體，一個外洩 token 以每秒 10 次打 4 小時是十四萬多次查詢，足以打滿後端。
- **另外限制每個 token 同時進行的查詢數**，超過回 429。限流管的是每分鐘「開始」幾個查詢，管不到一個外洩 token 同時掛著好幾個慢查詢。
- **限流與並發上限都是每個 Envoy 實例各算各的**：N 個副本時實際上限是 N 倍。它們是軟性、近似的控制，硬上限在儲存後端。
- **`prom-label-proxy` 模式下，Prometheus 的 `remote_read`（`/api/v1/read`）回 403**：prom-label-proxy 無法對它注入標籤。

filter 的完整順序、各項數值與並發名額怎麼計算、何時釋放，見[規格](../design/tenant-metrics-federation.md#gateway-驗章撤銷與限流)。

#### 代理注入租戶標籤

prom-label-proxy 在這一層只做一件事：把 `{tenant="<X>"}` 強制注入每個 selector。`<X>` 來自 gateway 設定的 `X-Tenant-Id` header，不來自租戶。

注入必須同時涵蓋**查詢 API** 與 **metadata API**。Grafana 的變數下拉選單（例如 `label_values(pod)`）走的是 `/api/v1/series`、`/api/v1/labels`、`/api/v1/label/<name>/values`；沒擋住，租戶 A 會在自家 Grafana 的下拉選單裡看到租戶 B 的 pod 名稱、instance、主機名。chart 寫死 `-enable-label-apis`，把注入延伸到 `/api/v1/labels` 與 `/api/v1/label/<name>/values`（`/api/v1/series` 不論這個旗標都會注入），而且不開放覆寫。

上面三個是最常用的，不是全部；完整的 HTTP API 面由 federation E2E 守住（[各類端點的預期結果](../design/tenant-metrics-federation.md#代理注入租戶標籤)）。

### 稽核日誌與指標

稽核分兩個維度，存放的地方也不同。

**資料面：誰查了什麼。** 由 gateway 產出，因為只有 gateway 持有 `jwt_authn` 驗證過的 claim（proxy 看不到 token）。每個請求一行 JSON，包含租戶、`token_id`、查詢與狀態碼；同 pod 的 sidecar 再由它產生每租戶的指標 `tenant_federation_requests_total`。正式紀錄寫到 stdout，保留到節點的容器日誌輪替為止（給 sidecar 讀的那份是暫存，隨 pod 刪除）；裝了平台的 Vector 與 VictoriaLogs 才能查更久以前的。

- 刻意不記「回傳了幾條 series」：那要 Envoy 緩衝並解析回應本文，成本太高；資源上限靠儲存後端執行，不靠日誌統計。也沒有「命中哪條白名單規則」：白名單不在查詢路徑上執行。
- 指標只計有 `tenant_id` 的請求：偽造或過期的 JWT 在 claim 注入前就被擋下（401），不計入；被撤銷的 token 是合法 JWT，回 403，計入。

**控制面：誰授權了什麼。** 不另建儲存，用既有的兩處：token 的簽發與撤銷看 `tenant-federation-store` ConfigMap，白名單與子集的變更看 state store 的 `state_write` 稽核事件（見 [ADR-300 §稽核](./300-runtime-state-lives-in-a-configmap-state-store.md)）。撤銷或過期的 token 會從前者移除，只在 `tenant-federation-history` 盡力保留一段時間（預設 7 天），不保證完整。

這兩處加上 tenant-api 的請求日誌，都只是日誌層級的紀錄，**不能當計費依據**：稽核日誌記的是請求**次數**，不是查詢**成本**（掃了幾條 series、花了多少 CPU）。

日誌欄位與存放位置、`status` 分桶、告警門檻與 token 紀錄的保留見[規格](../design/tenant-metrics-federation.md#稽核日誌與指標)。

### 範例

**proxy 注入的標籤。** 用 chart 釘的那一版 prom-label-proxy 的 `injectproxy.NewPromQLEnforcer` 跑注入（chart 沒設 `-error-on-replace`，所以租戶自帶的 `tenant` 條件被覆寫而不是報錯）：

```text
rate(http_requests_total[5m])
  -> rate(http_requests_total{tenant="tenant-a"}[5m]) err=<nil>
count by (tenant) (up{tenant="tenant-b"})
  -> count by (tenant) (up{tenant="tenant-a"}) err=<nil>
```

第二個查詢是試探別的租戶：要求 `tenant-b` 的條件被換成自己的 `tenant-a`。

chart 傳給 proxy 的參數與收錄檢查的實際輸出，見規格的[〈代理注入租戶標籤〉](../design/tenant-metrics-federation.md#代理注入租戶標籤)與[〈白名單收錄檢查〉](../design/tenant-metrics-federation.md#白名單收錄檢查)。

## 後果與已知限制

**得到的**

- 租戶拿到標準的 Prometheus 查詢介面，接進既有的 Grafana 與值班流程沒有摩擦。
- 標籤層級的隔離由長期在正式環境使用的開源 proxy 保證；資源隔離由儲存後端執行；限流由 gateway 執行。三層用的都是成熟的元件，不是自寫。
- proxy 抽象掉了後端，儲存後端換成 Prometheus、Thanos 或 VictoriaMetrics 都不影響 federation 介面。

**代價**

- 三個元件要一起協調：每次上游升級都要跨層回歸測試，任一層設錯都可能造成靜默失效或安全破口。prom-label-proxy 上游有不相容變更時，chart 要跟著改。
- VictoriaMetrics 叢集版的隔離不走 proxy，而是 gateway 的路徑改寫，架構上多一條分支。
- metadata API 的覆蓋是不顯眼的風險：容易只想到 `/api/v1/query` 而漏掉 `/series`、`/labels`；E2E 的 metadata 情境是這個風險的安全網。
- 收錄檢查的強制通過留了人為判斷的空間：理由只留在 tenant-api 的日誌（稽核事件與警告；白名單沒有 git 歷史，見 [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)），只能事後追蹤，誤用仍可能埋雷。
- 每個請求都寫一行稽核日誌，高頻拉取的租戶會產生不小的日誌量。

**已知限制**

- **限流按每個實例各自計算，並發上限更細，按每個 worker 各自計算。** 每 token 限流在預設 2 個副本時合計約每分鐘 30 次，自動擴展到上限 8 個副本時約每分鐘 120 次，超出 15 到 60 的範圍；並發上限則是 Grafana 這類只開一條連線的 client 在預設設定下第 3 個查詢就會被拒。要叢集層級的精確上限，得有跨實例共用的計數（例如以 Redis 為後端的全域限流），目前沒有。
- **client 中途斷線的查詢，名額最多 35 秒後才釋放。** Grafana 一次取消滿額的查詢，這個 token 會被誤拒到名額釋放為止；方向是多拒，不是漏擋。只有系統時間跳動時，才會短暫多放行。
- **稽核日誌沒有中央、可長期查詢的合規儲存。** stdout 那份的保留等同節點的容器日誌輪替；裝了平台的 Vector 與 VictoriaLogs 才收進中央日誌庫，但它的保留期與合規查詢需求沒有在本 ADR 定義。不寫每個 pod 自己的 PVC：ReadWriteOnce 的 PVC 在 gateway 多副本時無法同時掛載，ReadWriteMany 又引入 NFS／EFS 依賴。
- **租戶內不再細分。** 白名單與子集只有兩層，沒有「租戶內的子團隊範圍」。需要時 schema 要從 `{平台白名單, 租戶子集}` 擴成三層，等有租戶提出再做。
- **沒有合規角色分離。** 合規、稽核、操作者的權限沒有分開，等有合規客戶（SOX、ISO 27001、SOC 2）要求時再做。
- **series 上限一刀切。** 每個租戶套同樣的上限，沒有依歷史流量自動調整。
- **不能依 federation 流量計費。** 稽核日誌只有請求次數，分不出一次拉 10 條 series 還是 10 萬條。要計費得另外用儲存後端的查詢日誌算（[做法](../design/tenant-metrics-federation.md#稽核日誌與指標)）。
- **新租戶的冷啟動。** 剛上線、還沒有資料的租戶查到的是空結果，不是錯誤；租戶指南要說明。

## 考慮過的替代方案

### 自寫聯邦端點

在 tenant-api 加一個端點直接轉給儲存後端，自己改寫查詢。不採用：

1. 標籤過濾是地雷：不同指標的標籤組合不一致（有的帶 `tenant`，有的只帶 `cluster_id` 再反查），自寫的過濾漏一個維度就是跨租戶外洩。prom-label-proxy 已在大量正式環境處理過這類邊角情況。
2. 工程成本：花數個月寫一個比現成開源 proxy 還弱的東西，沒有附加價值。
3. 維護成本：自寫元件的安全修補要自己追。

### 只靠儲存端的權限控管

給租戶開後端的唯讀帳號，靠儲存層的權限做隔離。不採用：

1. VictoriaMetrics 沒有原生的多租戶權限控管；Prometheus 本身也沒有，要靠 Cortex／Mimir 這類第三方層，而平台不強制客戶用特定後端（見 [`byo-prometheus-integration.md`](../integration/byo-prometheus-integration.md)）。
2. 擋不住查詢層的資訊外洩：租戶可以寫 `count by (tenant) (up)` 探測其他租戶是否存在；檔案權限或 basic auth 擋不住這種查詢。要在查詢路徑上注入 `{tenant="<X>"}` 才擋得住，這正是 proxy 存在的原因。
3. 稽核缺口：權限控管只記「誰連線」，不記「誰查了什麼」。

### 平台主動推送

平台用 `remote_write` 主動把租戶的指標推到租戶端。不採用：

1. 信任方向反過來：平台要主動連進租戶內網，網路與防火牆規則複雜度暴增。
2. 租戶失去控制權：拉什麼、何時拉、拉多少都只能照平台的排程。
3. 背壓：租戶端儲存滿了或變慢，會反壓回平台的 `remote_write` 佇列。
4. N 個租戶就要維護 N 條外送 `remote_write`，維運極差。

拉取是 Prometheus 生態的基本模式，不要違背它。

### 代理選型：prom-label-proxy 而非 vmauth

曾考慮「VictoriaMetrics 客戶走 vmauth、Prometheus 客戶走 prom-label-proxy」。不可行：

1. vmauth 是認證路由器，不解析 PromQL、不注入標籤；它的多租戶只靠把使用者路由到 VictoriaMetrics 叢集版的 `accountID` 路徑，對單機版沒有隔離能力。
2. vmauth 依靠**靜態** `auth.yml` 的帳號或 bearer token 路由，消化不了 tenant-api 動態簽發、4 小時到期的 RS256 JWT；每次簽發都重寫 `auth.yml` 不可行。

所以統一採 prom-label-proxy；VictoriaMetrics 叢集版由 gateway 改寫路徑處理。

## 相關

- [〈租戶指標聯邦規格〉](../design/tenant-metrics-federation.md)：本 ADR 的欄位、數值、判定表、告警門檻與實作位置。
- [ADR-401](./401-multi-cluster-deployment.md)：平台內部的多叢集 federation，與本 ADR 互補，不是取代。
- [ADR-301](./301-tenant-api-writes-tenant-config-back-to-git.md)：簽發 token 的 tenant-api 是什麼、怎麼寫設定。
- [ADR-405](405-tenants-query-their-own-logs-on-the-platform.md)：租戶在平台上查自己的日誌，沿用本 ADR 的 gateway 與 token。
- [ADR-406](406-detecting-a-silently-undone-federation-token-revocation.md)：撤銷紀錄被竄改的偵測。
- [ADR-300](./300-runtime-state-lives-in-a-configmap-state-store.md)：白名單與子集為什麼放 ConfigMap、怎麼寫入與還原；token 紀錄放在另外的 ConfigMap，不在那份備份裡。
- [`tenant-federation.md`](../integration/tenant-federation.md)：租戶上手指南；[`victoriametrics-integration.md`](../integration/victoriametrics-integration.md)：VictoriaMetrics 整合。
- [`tenant-offboarding-runbook.md`](../internal/tenant-offboarding-runbook.md)：退租時清掉 federation token 與子集紀錄。
