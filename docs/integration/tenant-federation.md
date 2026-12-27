---
title: "租戶取回自己的指標與日誌"
tags: [integration, federation, multi-tenant, logs, tenant-api]
audience: [tenant, sre]
version: v2.9.0
lang: zh
---

# 租戶取回自己的指標與日誌

> **Language / 語言：** **中文 (Current)** | [English](./tenant-federation.en.md)

給租戶的操作人員：用一把 token 從平台讀取**自己租戶**的資料。別的租戶的資料讀不到。

| 想做的事 | token 類型 | 看哪一節 |
|---|---|---|
| 把平台上的指標拉進自己的 Prometheus 或 Grafana | `metrics` | [拉指標](#拉指標) |
| 查平台留下的、與自己有關的存取紀錄 | `logs` | [查日誌](#查日誌) |

這項功能還沒正式發布，而且平台目前只能開放指標或日誌其中一種。開始前先問平台團隊：

- 開放的是哪一種。
- 入口網址，下面寫成 `$FED_GW`。
- 限額有沒有改過，下面寫的都是預設值。

> 平台團隊要架設這項功能，看 [federation-gateway chart 的 README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/federation-gateway/README.md)。

## 拿到 token

需要這個租戶的 **admin** 權限，而且只能在 portal 操作，目前不支援用腳本簽發。v2.9.0 的 portal 映像還沒有這個畫面。<!-- image-caveat: v2.9.0 -->

1. 登入 portal，開 **Tenant Manager**，只勾選自己的租戶。
2. 按 **Federation token**，選類型 `metrics` 或 `logs`，說明填用途（例如 `grafana-prod`），按 **簽發**。
3. 複製 token 存好，再按 **我已保存**。⛔ **token 只顯示這一次。**

看不到 **Federation token** 按鈕時，先確認已登入，而且剛好只勾了一個租戶。視窗顯示「沒有啟用 federation token」時，請平台團隊開啟。

把 token 存成檔案，擁有者改成執行 Prometheus 的帳號，其他人就讀不到。以下假設帳號是 `prometheus`：

```sh
umask 077
printf '%s' '<token>' > /etc/prometheus/federation-token
chown prometheus /etc/prometheus/federation-token
```

下面的 `curl` 範例也讀這個檔，要用讀得到它的帳號執行。

token 一律放在 `Authorization: Bearer` 標頭。放在網址裡不會被讀取。

### 每 4 小時要換一次

token 預設 4 小時到期，不會自動延長。到期前在同一個視窗按 **輪替**，會簽一把同類型的新 token；按 **我已保存** 之後，再決定何時撤銷舊的。已經過期的不能輪替，直接簽發新的。把新 token 寫進同一個檔案即可，Prometheus 不必重新載入。

需要長時間無人看管地拉資料時，請平台團隊把效期調長。

### 撤銷

外洩或不再使用時按 **撤銷**。約 1 到 2 分鐘後生效，在那之前舊 token 還能用。

## 拉指標

先確認讀得到。結果裡每一筆的 `tenant` 都應該是自己：

```sh
curl -sG "$FED_GW/api/v1/query" \
  -H "Authorization: Bearer $(cat /etc/prometheus/federation-token)" \
  --data-urlencode 'query=count by (tenant) ({__name__=~"mysql_.*"})'
```

`mysql_` 換成自己的資料庫的指標開頭。

**只讀得到帶有 `tenant` 標籤的指標**：資料庫 exporter 的指標、平台算好的 `tenant:…` 指標、以及自己的閾值（`user_threshold`）。容器的原始指標（`container_*`、`kube_*`）沒有這個標籤，所以讀不到。

### 接到自己的 Prometheus

```yaml
scrape_configs:
  - job_name: platform-federation
    scheme: https
    metrics_path: /federate
    honor_labels: true        # 保留原本的 job、instance；拿掉會被改名成 exported_*
    scrape_interval: 60s
    scrape_timeout: 30s
    sample_limit: 100000      # 超過時整次抓取失敗，避免一次拉進太多資料
    params:
      'match[]':
        - '{__name__=~"mysql_.*|tenant:.*"}'
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/federation-token
    static_configs:
      - targets: ['<federation-gateway-host>:443']
```

`/federate` 只給當下的值。中斷期間的資料不會自動補回來，要用 `/api/v1/query_range` 分段查。

token 過期時抓取會失敗，所以替 `up{job="platform-federation"} == 0` 設一條告警。

### 接到 Grafana

新增 Prometheus data source：

- **URL**：`$FED_GW`
- **HTTP headers**（舊版叫 Custom HTTP Headers）：加一組 `Authorization`，值是 `Bearer <token>`

換 token 時這裡要手動更新。**Save & test** 若顯示錯誤，先到 Explore 查一次：Grafana 可能探測了沒有開放的端點，查得到資料就是正常的。

### 可用的 API

`/api/v1/query`、`/api/v1/query_range`、`/api/v1/series`、`/api/v1/labels`、`/api/v1/label/<name>/values`、`/federate`。

不支援 `remote_read`。平台後端是 VictoriaMetrics 叢集版時，`/federate` 也不能用，只能查詢。

## 查日誌

查得到的是**平台替你的租戶記下的存取紀錄**：用了哪把 token、查了什麼、結果如何。不包含自己應用程式的日誌。

查之前，先請平台團隊替你的租戶開啟（`_log_projection: enable`）。紀錄從開啟那一刻才開始累積，不會補以前的，所以剛開啟時查到空結果是正常的。

```sh
curl -s "$FED_GW/select/logsql/query" \
  -H "Authorization: Bearer $(cat /etc/prometheus/federation-token)" \
  --data-urlencode 'query=_time:1h log_type:federation_audit' \
  --data-urlencode 'limit=100'
```

查詢語言是 [LogsQL](https://docs.victoriametrics.com/victorialogs/logsql/)，不是 PromQL。每次查詢都要遵守兩件事：

- **帶時間範圍**（`_time:1h`）。沒有範圍或超過 7 天會被拒絕。
- **`/select/logsql/query` 要帶 `limit`**，1 到 1000。筆數不夠時縮小時間範圍，分批查。

### 可用的端點

| 可用 | `/select/logsql/` 下的 `query`、`hits`、`facets`、`stats_query`、`stats_query_range`、`streams`、`stream_ids`、`stream_field_names`、`stream_field_values`、`field_names`、`field_values` |
|---|---|
| **不支援** | `/select/logsql/tail`（即時串流）、所有寫入端點、任何沒列出的路徑 |

`field_values` 與 `stream_field_values` 沒帶 `limit` 時會自動補成上限，所以最多列出 1000 個值。

在 Grafana 的 VictoriaLogs data source 裡，範本變數的筆數上限與 **Query Builder** 的 field values 上限都不能超過 1000，否則會收到 `400`。

### 每一筆有哪些欄位

| 欄位 | 內容 |
|---|---|
| `_time` | 時間 |
| `_msg` | 同一筆紀錄的文字版 |
| `tenant_id`、`log_type` | 租戶、紀錄類型 |
| `log_event_id` | 這筆紀錄的編號。**回報問題時附上它**，平台團隊可以查到完整紀錄 |
| `status`、`response_flags`、`duration_ms` | 回應碼、gateway 的回應註記、花了多久 |
| `method`、`path`、`query` | 請求的內容 |
| `token_id` | 用了哪一把 token |

平台的內部資訊（後端 IP、節點與 Pod 名稱）不會出現在這裡。

不想保留 `query` 這類欄位時，tenant-api 有[對應的 API](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md#put-apiv1tenantsidfederationlog-visibility)，但 portal 還沒有設定畫面。有這個需求請告訴平台團隊。

## 限額

平台可能調整過這些值。前兩項是每個 gateway 實例各算各的。

| 項目 | 預設值 |
|---|---|
| 查詢次數 | 每把 token 每分鐘 15 次，允許連發 10 次；整個租戶合計每分鐘 60 次，允許連發 20 次 |
| 同時進行的查詢 | 每把 token 4 個；都走同一條連線時只有 2 個 |
| 有效的 token | 每個租戶 16 把 |
| 簽發 token | 每個租戶每分鐘 5 次 |

面板多的 Grafana 看板最容易撞到限額。讓 Grafana、告警評估、腳本各用一把 token。

## 收到錯誤時

| 回應 | 意思 | 處理 |
|---|---|---|
| `401` | token 過期、不完整，或不是這個平台簽的 | 重新簽發 |
| `403`，內文有 `Audiences in Jwt are not allowed` | token 類型不對：拿 `metrics` 的 token 查日誌，或相反 | 簽發正確類型的 token |
| `403`，其他 | token 已撤銷，或路徑沒有開放 | 重新簽發，或改用上面列出的 API |
| `404` | 指標的路徑沒有開放 | 改用上面列出的 API |
| `429`，內文是 `too many concurrent queries for this token` | 同時進行的查詢太多 | 等手上的查詢跑完再送 |
| `429`，其他 | 查詢太頻繁 | 等一分鐘再試，或拉長抓取間隔 |
| `422` | 指標查詢執行失敗，常見原因是一次查太多資料 | 看內文；資料太多就縮短時間範圍，分段查 |
| `400`，內文以 `federation gateway:` 開頭 | 日誌查詢的 `limit` 沒帶、重複或超過上限 | 帶一個合法的 `limit` |
| `400`，內文有 `parse error` 或 `cannot parse` | 查詢語法錯誤 | 修正查詢 |
| 內文有 `too big time range` | 日誌查詢沒帶時間範圍，或超過 7 天 | 用 `_time:` 縮小範圍 |
| `413` | 請求內容超過 1 MiB | 拆成較小的查詢 |
| `415` | 日誌查詢的 POST 不是表單格式 | 用 `application/x-www-form-urlencoded`，或把參數放在網址 |
| `503`、`504` | 平台忙碌、查詢跑太久，或入口暫時關閉 | 縮小查詢後再試；一直如此就聯絡平台團隊 |

`422` 與 `429` 不要立刻重試，那只會一直失敗。

**回 `200` 但沒有資料**：

- 指標：它可能沒有 `tenant` 標籤，或那段時間沒有資料。先用上面的 `count by (tenant)` 確認有哪些。
- 日誌：先放寬時間範圍。仍然是空的，請平台團隊確認這個租戶已開啟日誌查詢。

## 相關文件

- [租戶指標聯邦規格](../design/tenant-metrics-federation.md)、[租戶日誌隔離與投影規格](../design/tenant-log-isolation.md)：隔離怎麼做到、每個數值的來源
- [ADR-404](../adr/404-tenants-pull-their-own-metrics-back.md)、[ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.md)：為什麼這樣設計
