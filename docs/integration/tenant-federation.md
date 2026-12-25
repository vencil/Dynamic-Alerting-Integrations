---
title: "Tenant Federation Integration Guide"
tags: [integration, federation, multi-tenant, tenant-api]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
---

# Tenant Federation Integration Guide

> 租戶把**屬於自己**的 metrics 子集，從平台拉回租戶側自管的 Prometheus / VictoriaMetrics / Grafana。
>
> **本指南寫給租戶端的操作者（SRE / NOC）** —— 你要拿 token、設定自己的 Prometheus / Grafana 拉取。你若是**平台工程師**要部署 federation（gateway / proxy / storage cap、策展 whitelist），看 `helm/federation-gateway` 與 `helm/federation-proxy` 的 chart README + [ADR-404](../adr/404-tenants-pull-their-own-metrics-back.md)，不是這篇。

## 0. 快速開始

趕時間？三步把自己的 metrics 拉出來（細節見後續各節）：

1. **取得 token** —— 由對你的租戶有 admin 權限者在 portal 操作：Tenant Manager 選取你的租戶 → **Federation tokens** → 類型選 `metrics` → **簽發**，複製畫面上的 token（只顯示這一次）。
2. **設定拉取** —— 把回傳的 JWT 放進租戶側 Prometheus 的 `/federate` scrape 或 Grafana data source（一律走 `Authorization: Bearer` header；範例見 §4）。
3. **驗證**：
   ```sh
   curl -H "Authorization: Bearer <jwt>" "$FED_GW/api/v1/query?query=process_open_fds"
   ```
   回 `200`、且 result 內每個 series 的 `tenant` label 都是你自己 = 成功。

撞到錯誤碼看 §6、其他症狀看 §8；**上線後**的兩個行為（撤銷有延遲、斷線後別狂補資料）務必先讀 §7。

## 1. 概覽

### 1.1 這是什麼

Tenant federation 讓一個租戶用短效 token，向平台的 federation gateway 拉取**它自己** tenant 的 metrics，整合進租戶側既有的：

- 長期保存（租戶側合規 retention 需求超過平台預設）
- 既有 Grafana dashboard / oncall workflow
- 自管告警 evaluation（不依賴平台 Alertmanager）

平台**不自寫** federation endpoint —— 用既有開源 proxy（`prom-label-proxy`）強制把 `{tenant="<你>"}` 注入每一個查詢。跨租戶隔離 100% 來自這個 label 注入。

### 1.2 與平台內部 federation（ADR-401）的區別

本文件**不是** [`federation-integration.md`](federation-integration.md)（ADR-401）。兩者方向相反、信任邊界不同：

| | ADR-401 平台內部 federation | **ADR-404 tenant federation（本文件）** |
|---|---|---|
| 資料流向 | 邊緣叢集 → 平台中央（inbound）| 平台 → 租戶側（outbound）|
| 場景 | 平台聚合自己 N 個叢集 | 客戶把自己的資料拉出平台邊界 |
| 信任邊界 | 同組織內部 | 跨組織（cross-org）|
| 隔離需求 | 較寬鬆 | 嚴格 —— multi-tenant + audit |

資料離開平台控制邊界後可能被租戶再轉、再存，所以 tenant federation 的隔離與稽核要求更嚴。

## 2. 架構：請求怎麼走

```mermaid
flowchart LR
    G["你的 Grafana / 自管 Prometheus"]
    API["tenant-api（簽發 federation token）"]
    GW["federation-gateway · Envoy（驗章 / 撤銷 / 限流）"]
    PX["federation-proxy · prom-label-proxy（注入 tenant 標籤）"]
    ST[("平台 Storage")]

    API -. "簽發 4h RS256 JWT" .-> G
    G -- "查詢 + Bearer JWT" --> GW
    GW -- "已驗證請求" --> PX
    PX -- "強制注入 {tenant=你}" --> ST
```

你的請求穿過三層，每層做一件事：

| 層 | 元件 | 對你的請求做什麼 |
|---|---|---|
| Gateway | Envoy | 驗 RS256 簽章、查撤銷集、per-token / per-IP 限流 |
| Proxy | prom-label-proxy | 強制把 `{tenant="<你>"}` 注入每個 selector —— 你只查得到自己的資料 |
| Storage | Prometheus / VictoriaMetrics | 執行查詢，受查詢資源上限保護 |

三層任一層擋下，請求就回對應的錯誤碼（見 §6）。

## 3. Onboarding：取得 federation token

### 3.1 簽發

federation token 由 **tenant-api** 簽發 —— 對目標租戶具 **admin** 權限者才能簽（資料域外持出，門檻高於一般 config write）。簽發是人的操作，經 portal 進行（[ADR-305 §4](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）：tenant-api 的 API 只接受經登入進來的請求，沒有可以直接用 curl 打的入口。

1. 登入 portal，開 **Tenant Manager**，勾選你的租戶（只選一個）。
2. 按 **Federation tokens**，類型選 `metrics`，說明填用途（例如 `grafana-prod`，選填、最多 256 字元），按 **簽發**。
3. 畫面顯示簽好的 JWT（compact 字串）：**只顯示這一次**，關閉對話框後無法再取得，當下複製保存。

token：

- **RS256 簽章**，claim 帶 `tenant_id`（proxy 注入 label 用）、`token_id`（gateway 限流 key）、`iss=tenant-api`、`aud=tenant-federation`。
- **TTL 預設 4h**（平台可調）。**無 sliding refresh** —— 過期前自行重新簽發。
- 每租戶最多 **16 個**有效 token（超出回 `409`）；每分鐘簽發有上限（超出回 `429`，`Retry-After` 標頭與 body 的 `retry_after_s` 是到下一次可簽發的秒數）。

### 3.2 列出 / 撤銷

同一個 **Federation tokens** 對話框列出本租戶尚未過期的 token（`token_id`、類型、說明、簽發者、到期時間；只有 metadata，不含 JWT 本身），每列有 **撤銷**（再按一次 **確認撤銷** 才送出）。找不到 token 與沒有權限撤銷它，畫面上是同一句話——伺服器刻意不區分兩者，免得 token id 洩漏它屬於哪個租戶。

撤銷是**最終一致**的 —— 見 §7.1。

### 3.3 換發（目前只能手動）

token TTL 4h、**無 sliding refresh** —— 持續性的拉取要在過期前換一把新的，否則每 4h 斷一次。

⚠️ **目前沒有自動換發的方式。** 定期自動簽發的程式是「機器呼叫端」，tenant-api 目前不接受機器身分；在出現第一個需要它、且能實際執行的機器呼叫端之前，不提供非瀏覽器的簽發方式（[ADR-305 §4](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）。所以現在的換發是在 portal 重新簽發一把、更新你的 Prometheus / Grafana 設定後 reload：Prometheus 送 `SIGHUP`（`kill -HUP <pid>`），或在啟用 `--web.enable-lifecycle` 時以 `POST /-/reload`（預設不開放）。設定 reload 之前，拉取仍用舊 token。需要長時間無人值守的拉取，請平台把 TTL 調長，並告訴平台你需要自動換發——這正是 ADR-305 §4 等待的觸發條件。

注意每租戶同時最多 **16 把**有效 token —— 換發時把上一把撤銷掉、或讓它自然過期（4h），別讓舊 token 累積撞 16 上限（簽發會被拒，回 `409`）。

## 4. 設定你的 Prometheus / Grafana 拉取

平台會給你一個 **federation gateway URL**（記為 `$FED_GW`）。token 一律放 `Authorization: Bearer <jwt>` header —— **不要**放 URL query string（gateway 只從 header 取 token，URL 裡的 token 一律不讀：只放在 URL 就等於沒帶，回 401；header 已帶時 URL 另帶的也照樣放行。gateway 的 access log 只記不含 query string 的 path，所以 URL 裡的 token 不會進 log）。

### 4.1 Prometheus federation（持續拉取）

租戶側 Prometheus 用一個 `scrape_config` 持續聯邦平台的 `/federate`：

```yaml
# 租戶側 prometheus.yml
scrape_configs:
  - job_name: platform-federation
    metrics_path: /federate
    scheme: https
    # honor_labels: true 不可移除 —— federate 來的 metric 自帶 tenant / instance /
    # job 等 label；honor_labels: false（Prometheus 預設）會在 label 衝突時把它們
    # 改寫成 exported_*，你的 dashboard 會壞圖。
    honor_labels: true
    # 防爆量：單次 federate scrape 的 sample 上限（見 §7.2）
    sample_limit: 100000
    params:
      'match[]':
        - '{__name__=~"http_requests_total|node_cpu_seconds_total"}'
    authorization:
      type: Bearer
      credentials: '<federation JWT>'
    static_configs:
      - targets: ['<FED_GW host:port>']
```

### 4.2 Grafana data source（儀表板查詢）

在租戶側 Grafana 新增一個 Prometheus data source：

- **URL**：`$FED_GW`
- **Custom HTTP Header**：`Authorization` = `Bearer <federation JWT>`

之後 dashboard 的 `/api/v1/query` / `/query_range` 都會走 gateway。

### 4.3 支援的 read API

`prom-label-proxy` 只能對**文字查詢 API** 強制注入 tenant label，所以 gateway 只放行這些：

| 可用 | `/api/v1/query`、`/api/v1/query_range`、`/api/v1/series`、`/api/v1/labels`、`/api/v1/label/<name>/values`、`/federate` |
|---|---|
| **不支援** | Prometheus `remote_read`（`/api/v1/read`）—— 它的 Snappy-framed protobuf body 無法被 label-scope，gateway 直接回 `403`。請改用 `/api/v1/query[_range]` 或 `/federate` |

## 5. 你能拉什麼：2-tier policy

可 federate 的 metric 由兩層政策決定：

```
Platform whitelist（平台 maintainer 策展）
        ↓ 取交集
Tenant subset（你自選的子集，經 API 自助管理）
```

- **Platform whitelist**（tenant-api state store 的 `_federation_policy.yaml` 紀錄）：平台決定「哪些 metric 開放給 federation」的目錄。
- **Tenant subset**（state store 的 `_federation.<你>.yaml` 紀錄）：你從 whitelist 中挑自己要的子集，經 `PUT /api/v1/tenants/{id}/federation` 自助管理（需該租戶 admin；租戶 id 不是 DNS-1123 label 時回 `400`、不寫入，見 [ADR-202](../adr/202-single-source-for-the-legal-tenant-id-character-set.md)，`GET` 不受影響）。沒有紀錄時 `GET` 回空子集。

兩者都是 tenant-api 自己的紀錄，存在 state store（Kubernetes 上是 `tenant-api-state` ConfigMap），不在 conf.d git 樹，也不走 PR review（[ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.md)）。

範例 subset：

```yaml
# state store 的 _federation.<你的 tenant>.yaml 紀錄內容
metrics:
  - http_requests_total
  - node_cpu_seconds_total
  - process_open_fds
```

> **重要 —— whitelist 是治理機制，不是查詢期安全邊界。** 跨租戶隔離 100% 來自 proxy 的 `{tenant="<你>"}` 注入：你查 whitelist 以外的 metric，proxy 一樣只回你自己 tenant 的資料（查你自己的 custom metric 因此是 feature）。whitelist 決定 UI catalogue 與策展，**不在查詢路徑硬擋**。

要新增 whitelist 外的 metric，聯絡平台團隊 —— 平台會跑 admission validator 確認該 metric 真的帶 `tenant` label（否則 federate 後對所有租戶都是空集）。

## 6. 配額與限制：你會撞到的回應碼

| 碼 | 意義 | 怎麼辦 |
|---|---|---|
| `429` | 撞到 per-token 速率上限（chart 預設 15 req/min，平台可調 15–60）| **走 `/federate` scrape**：Prometheus **不讀** rate-limit header，會照 `scrape_interval` 繼續撞牆 —— 調大 `scrape_interval`（15s → 30s/60s）、或別讓多個 scrape job 共用一把 token。**走 script / Grafana**：照回應的 `x-ratelimit-reset` header 退避。兩種情況都可多簽 token 分流 |
| `429`（body 為 `too many concurrent queries for this token`）| 撞到 per-token **並發**上限。chart 預設是每個 gateway 實例 4 個，但計數在 gateway 的每個 worker 各自進行（預設 2 個 worker、各 2 個），所以實際能同時跑幾個，看你的連線落在哪些 worker：**同一條連線上（例如 HTTP/2 client 把所有查詢多工在一條連線上）在預設設定下只有 2 個**，分散在多條連線最多 4 個（平台調整 worker 數時，這兩個數字也會變）。一個多面板的 Grafana 看板同時發出的查詢，超過的部分會收到這個 `429`。這個回應帶的 `x-ratelimit-*` header 是速率限流的剩餘配額，與並發無關（`remaining` 通常大於 0），**不要**拿 `x-ratelimit-reset` 退避；以 body 區分兩種 `429` | 等手上的查詢跑完再送，或讓並行的查詢來源（Grafana、告警評估、腳本）各用一把 token。Grafana 剛取消一批查詢後短暫收到這個碼是正常的：被取消的查詢最多佔用名額 35 秒 |
| `422` | 查詢觸發 storage 的查詢資源上限（`--query.max-samples`）| 你的查詢掃了太多 series / sample。縮小時間範圍、加細 label selector、或分段查詢（見 §7.2）|
| `413` | 請求 body 超過 1 MiB | PromQL 選擇器太長。拆成多個較小的查詢 |
| `403` | token 已撤銷、`aud` 不符（例如拿日誌查詢的 token 來拉指標）、或打到 `remote_read` | 重新簽發對應用途的 token；remote_read 改用 query API |
| `401` | token 已過期、或簽章 / `iss` 驗證失敗 | token 過期、壞了或不是這個平台簽的 —— 重新簽發 |

per-token 與 per-tenant 雙層限流是**軟性**上限（per-gateway-instance）。真正的硬上限是 storage 層的查詢資源 cap。

## 7. Day-2 行為（務必理解）

### 7.1 撤銷是最終一致的（~1–2 分鐘）

`DELETE` 一個 token 後，**不是即時生效**。撤銷 id 寫進平台的撤銷集，再經 kubelet projected-volume 同步（~1 分鐘）+ gateway 30s 重讀閘 —— 合計**最長約 1–2 分鐘**舊 token 仍可能通過。

這是**最終一致（eventual consistency）**，分散式系統的標準取捨（平台放棄 server-side revocation list，對價是 gateway 限流 + 4h TTL），非缺陷。若你的合規流程要求「撤銷即時生效」，請知悉這個窗口。

### 7.2 斷線後不要「報復性 catch-up 查詢」

租戶側 Prometheus / Grafana 斷線一段時間後，常見的陷阱是「想一次補齊」—— 發一個超大時間範圍的 `query_range` 把缺口填回來。這會：

1. 掃過大量 series × sample → 撞 storage 的 `--query.max-samples` → `422`。
2. 若你的工具對 `422` 無腦重試 → retry loop 永遠卡死，never recovers。

**正確做法**：

- **`/federate` scrape**：在租戶側 scrape job 設 `sample_limit`（見 §4.1）—— 單次 federate 的攝入量有上限，一次抓爆不會發生。federation scrape 是時間點快照，漏掉的 scrape 就是資料缺口，**不會也不該自動 backfill**。
- **要補歷史資料**：**手動分段（chunking）** —— 不要一個 `query_range` 拉 30 天，改成逐日 / 逐小時多次查詢，每段都遠在 `--query.max-samples` 之下。
- 對 `422` / `429` 一律**退避**重試，不要 tight loop。

## 8. 驗證 / Troubleshooting

| 症狀 | 可能原因 |
|---|---|
| 查詢回 200 但 result 為空 | 該 metric 在平台 data-layer 沒帶 `tenant` label（federate 後即空集）—— 聯絡平台團隊；或該 metric 不在你的時間範圍內有資料 |
| 全部請求 `401` | token 過期 / 壞了 / 不是本平台簽的 —— 重新簽發 |
| 撤銷後舊 token 仍可用 | 正常 —— 最終一致，等 ~1–2 分鐘（§7.1）|
| `query_range` 一直 `422` | catch-up 查詢撞 storage cap —— 分段查詢（§7.2）|
| Grafana "Save & Test" 顯示錯誤 / 紅字 | Grafana 會探測 `/api/v1/status/buildinfo` 做後端版本偵測，但 prom-label-proxy 不提供該 endpoint（回 `404`）—— "Save & Test" 可能因此報錯。**這不代表連線壞了**：只要實際 dashboard query 有資料就是通的，可忽略該按鈕的錯誤。若 query 也沒資料，才檢查 data source URL 是 `$FED_GW`、`Authorization: Bearer` header 是否設對 |

驗證 onboarding 成功：

```sh
curl -H "Authorization: Bearer <jwt>" \
  "$FED_GW/api/v1/query?query=process_open_fds"
# 預期 200，且 result 內每個 series 的 tenant label 都是你自己
```

## 相關資源

| 資源 | 相關性 |
|------|--------|
| [ADR-404 — Tenant Federation](../adr/404-tenants-pull-their-own-metrics-back.md) | ⭐⭐⭐ 架構決策與取捨 |
| `helm/federation-gateway` chart README | ⭐⭐ 平台端 gateway 部署 |
| `helm/federation-proxy` chart README | ⭐⭐ 平台端 proxy 部署 |
| [Federation Integration Guide (ADR-401)](federation-integration.md) | ⭐ 平台內部多叢集 federation（方向相反，勿混淆）|
