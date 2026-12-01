---
section: Added
topic: da-tools
issues: [4264]
created: 2026-11-29T01:41:47+00:00
---
- **`da-read promql-shape` 多回兩個欄位：根節點的 `canonical`，以及每個 matcher 的 `start`／`end`（[#4264](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4264)）**：`canonical` 是 Prometheus parser 把整條運算式印回的文字，排版、註解、`by` 寫在前或後、`300s` 與 `5m` 這類差異都會消失，數值、range、offset 則保留，用來判斷兩條運算式是不是同一條 PromQL。只放在根節點，輸出量與運算式長度成正比。matcher 的 `start`／`end` 是它的值在原文的位置（字串字面值含引號，或 `x{…}` 的名稱本身），由 Prometheus 自己的 lexer 找出，改寫 matcher 的值時直接替換那一段，再重讀確認。
