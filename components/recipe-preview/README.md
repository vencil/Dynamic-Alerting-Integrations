# recipe-preview

> 回答「這條自訂告警在某個測試值下會不會觸發」。它是 tenant-api pod 裡的一個小服務，用平台同一套編譯器與 `promtool` 判定。

這頁給**部署與維運**的人。租戶用的是 portal 的自訂告警表單，呼叫的是 tenant-api 的 `POST /api/v1/tenants/{id}/recipe-preview`。它對使用者答什麼、不答什麼，見[自訂告警規格](../../docs/design/custom-alerts.md#試算會不會觸發)。

## 部署

[`tenant-api` chart](../../helm/tenant-api/README.md) 預設就帶它，`recipePreview.enabled: false` 可關掉。try-local 也包含它。

⚠️ 沒有 v2.9.0 映像：映像從 da-tools 的下一個版本起一併發布，在那之前自行 build [`Dockerfile`](Dockerfile) 並設 `recipePreview.image`，或先關掉它。 <!-- image-caveat: v2.9.0 -->

它沒有網路埠，只在 pod 內的 Unix socket 上服務，而且只接受同一個使用者（uid）的程序。權限由 tenant-api 先檢查，它自己不看身分。

## 它回答什麼、不回答什麼

- **支援** `threshold`（`>`、`>=`、`<`、`<=`、`==`）與 `absence`。其他類型，以及用了 `selectors_re` 的條目，回 `supported: false`，不會嘗試編譯。portal 會照實顯示還不支援。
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

## 怎麼判定

不自己比大小：閾值的降級、維護期、多副本的處理都在編譯出的規則裡，另寫一份一定會算錯。每次請求做四步：

1. 把這條 recipe 寫成只有一個租戶的暫存 conf.d，由 `da-guard served-values` 判斷 exporter 收不收、會送出什麼閾值。拒收就回 `error` 並附原因。
2. `da-guard compile-custom-alerts` 編出規則，`promtool check rules` 先檢查。
3. 同一份假資料寫成兩組相反的斷言，用 `promtool test rules --junit` 執行：`fires` 斷言會觸發；`quiet` 斷言不會觸發，而且規則檔真的有載入。
4. 看哪一組成立：

| `fires` | `quiet` | 結果 |
|---|---|---|
| 成立 | 不成立 | `firing` |
| 不成立 | 成立 | `inactive` |
| 其他情形 | | `error` |

要兩組，是因為 promtool 把「沒跑成」也記成斷言失敗；只有一組時，壞掉會被讀成有答案。評估時間一定晚於 `for`（`absence` 還要晚於 `window`），否則越過閾值的告警仍在等待，會被誤判成 `inactive`。

它是獨立的容器，不放進 tenant-api 的映像：評估會開 promtool 子程序，卡住時不影響寫入設定。

## 要多支援一種 recipe

在 `_recipe_preview.py` 的 `SUPPORTED_RECIPES_MVP` 加上它，並在 `build_preview_test` 寫出它需要的假資料：`rate` 要有斜率、比例類要有分子與分母、`forecast` 要有趨勢。造不出可靠的假資料就維持不支援；錯的答案比沒有答案更糟。

## 開發

評估邏輯在 [`scripts/tools/dx/_recipe_preview.py`](../../scripts/tools/dx/_recipe_preview.py)，測試在 `tests/preview/`。
