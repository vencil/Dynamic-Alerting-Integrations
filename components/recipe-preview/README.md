# recipe-preview

> 回答「這條自訂告警在某個測試值下會不會觸發」。它是 tenant-api pod 裡的一個小服務，用平台同一套編譯器與 `promtool` 判定。

這頁給**部署與維運**的人。租戶用的是 portal 的自訂告警表單，呼叫的是 tenant-api 的 `POST /api/v1/tenants/{id}/recipe-preview`。設計見 [recipe 觸發預覽](../../docs/design/recipe-would-fire-preview.md)。

## 部署

[`tenant-api` chart](../../helm/tenant-api/README.md) 預設就帶它，`recipePreview.enabled: false` 可關掉。try-local 也包含它。

⚠️ 沒有 v2.9.0 映像：映像從 da-tools 的下一個版本起一併發布，在那之前自行 build [`Dockerfile`](Dockerfile) 並設 `recipePreview.image`，或先關掉它。 <!-- image-caveat: v2.9.0 -->

它沒有網路埠，只在 pod 內的 Unix socket 上服務，而且只接受同一個使用者（uid）的程序。權限由 tenant-api 先檢查，它自己不看身分。

## 它回答什麼、不回答什麼

- **支援** `threshold`（`>`、`>=`、`<`、`<=`、`==`）與 `absence`。其他類型回 `supported: false`。
- **輸入是合成的**：`threshold` 用 `scenario.value` 當固定數值；`absence` 不看這個值，一律模擬指標不存在。它不看真實資料，也不模擬 Alertmanager 的靜默與路由，所以「會觸發」不等於「會收到通知」。

## 端點

| 方法與路徑 | 說明 |
|---|---|
| `POST /v1/preview` | 輸入 `{recipe, tenant, scenario, deadline_ms}`，回 `{alertname, supported, states, warnings}`。`states` 是物件陣列，每項的 `state` 是 `firing`、`inactive` 或 `error`；不支援或無法評估時是空的 |
| `GET /v1/status` | 回 `promtool` 版本與映像的 git SHA |

```json
{ "recipe": { "...": "同 portal 表單產出" }, "tenant": "shop-a", "scenario": { "value": 1500 }, "deadline_ms": 25000 }
```

`deadline_ms` 必填，1 到 600000，是呼叫端還願意等的時間。

| 回應 | 意思 |
|---|---|
| `503` `busy` | 同時評估的數量已滿，稍後再試 |
| `503` `deadline` | 時間到了還沒有結論，不代表不會觸發 |
| `429` | 這個租戶超過每分鐘上限 |
| `413` | 請求內容過大 |

## 設定（env）

只有環境變數。預設欄是沒設時的實際值，`(空)` 代表空字串或未設。

| 變數 | 預設 | 說明 |
|---|---|---|
| `PREVIEW_SOCKET` | (空) | 監聽的 Unix socket 路徑（與 tenant-api 共用的 volume 裡）。必填：空則拒絕啟動 |
| `PREVIEW_MAX_CONCURRENCY` | `4` | 同時評估上限（每次評估開一個 `promtool` 子程序）|
| `PREVIEW_QUEUE_TIMEOUT` | `10` | 評估併發 slot 的排隊上限秒數（與呼叫端期限取小）；超時→`503` `busy` |
| `PREVIEW_RATE_LIMIT_PER_MIN` | `30` | 每租戶每分鐘上限（`0`=關閉）|
| `PREVIEW_MAX_BODY_BYTES` | `65536` | request body 上限（讀進記憶體前擋；超過回 `413`）|
| `PREVIEW_REQUEST_TIMEOUT` | `60` | 每連線 socket 讀取 timeout 秒數（防 idle／慢速連線占住 thread）|
| `PREVIEW_CORE_DIR` | (空) | eval core（`_recipe_preview.py` 所在目錄）。image 設成 `/opt/recipe-preview/core/dx`；空或不是目錄就依序試 `app.py` 旁的 `core/dx`、repo 的 `scripts/tools/dx` |
| `GIT_SHA` | `unknown` | 由 image build 的 `GIT_SHA` build arg 寫入、`/v1/status` 回報，不必手設 |

## 開發

評估邏輯在 [`scripts/tools/dx/_recipe_preview.py`](../../scripts/tools/dx/_recipe_preview.py)，測試在 `tests/preview/`。
