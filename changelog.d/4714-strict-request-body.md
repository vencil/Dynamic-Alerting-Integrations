---
section: Changed
topic: tenant-api
issues: [4714, 4722]
breaking: true
created: 2026-12-12T08:07:17+00:00
---
- **⚠️ breaking：tenant-api 與 exporter `/simulate` 的 JSON 請求本文只有一種讀法（tenant-api、threshold-exporter；[#4714](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4714)、[#4722](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4722)）**：兩邊共用 exporter 的 `pkg/strictjson`。任一層物件裡同名鍵出現兩次、不是該請求欄位的鍵（包括只差大小寫的鍵）、JSON 值後面還有資料，一律回 400，訊息點名路徑（例如 `invalid JSON: $.custom_alerts: name given twice`）。以前這些寫法不報錯：重複鍵取最後一個值，大小寫不同的鍵照樣對上欄位，不認得的鍵直接略過，例如 `{"custom_alerts":[…],"CUSTOM_ALERTS":[]}` 會被當成刪光全部 recipe。`PUT /api/v1/groups/{id}` 與 `PUT /api/v1/views/{id}` 照 Kubernetes 的做法，收下 GET 回應裡的 `id`：與 URL 上的 id 不同就回 400。view 另外收下 `created_by`，但不採用，所以 GET 拿到的內容可以原樣 PUT 回去。本文文字在判讀前先檢查：含有不是 UTF-8 的位元組、或 `\uD800`–`\uDFFF` 跳脫沒有組成合法代理對時，也回 400，訊息點名 byte 位置；以前 `encoding/json` 把這兩種靜默換成 U+FFFD（RFC 8259 §8.1）。da-guard 的 `write --input` 與 `key-spellings` 改用同一份檢查。會受影響的是多送欄位、或鍵名大小寫不符的自寫客戶端；portal 只有在送出的字串本身不是合法 UTF-16 時（例如在代理對中間被截斷）才會收到 400。
