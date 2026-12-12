---
section: Changed
topic: tenant-api
issues: [4722]
created: 2026-12-12T09:43:47+00:00
---
- **⚠️ breaking：tenant-api 與 exporter `/simulate` 拒收不是 UTF-8 的位元組與孤立代理跳脫（tenant-api、threshold-exporter；[#4722](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4722)）**：`pkg/strictjson` 在判讀前先檢查本文文字。含有不是 UTF-8 的位元組、或有 `\uD800`–`\uDFFF` 跳脫沒有組成合法代理對時，回 400，訊息點名 byte 位置（例如 `invalid JSON: $: an unpaired surrogate escape \uDC00 at byte 28`）。以前 `encoding/json` 把這兩種靜默換成 U+FFFD 存下去，兩份不同的本文會讀出同一個值。依據是 RFC 8259 §8.1 與 RFC 7493 §2.1。da-guard 的 `write --input` 與 `key-spellings` 原本就拒收這兩種，現在改用同一份檢查（`strictjson.CheckText`），不再各自留一份。portal 只有在送出的字串本身不是合法 UTF-16 時（例如貼上壞掉的文字，或在代理對中間被截斷）才會收到這個 400。
