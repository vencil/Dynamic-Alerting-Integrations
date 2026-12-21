---
section: Added
topic: custom-alerts
issues: [4990]
created: 2026-12-21T00:00:00+00:00
---
- **新 recipe `change`：gauge 在一段時間內的變化量（custom alert；[ADR-101](docs/adr/101-change-recipe.md)；[#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990)）**：現在的值對比 `window` 前的值（`offset`），與帶正負號的閾值比較——下降用 `op: "<"` 配負閾值，上升用 `op: ">"` 配正閾值。`measure: delta`（預設）比差值；`measure: percent` 比比例，閾值寫分數（`-0.3` 是掉 30%），`window` 前的值為 0 或以下時不產生值，選填 `min_base`（帶引號的小數）再擋掉過小的基數。`window` 只收 `15m`／`30m`／`1h`／`6h`／`24h`，`for` 必須短於 `window`。`instances` 預設 `tenant_total`（先加總再相減，擴縮容會被讀成變化），`per_instance_any` 逐序列與自己的過去相比、依 op 取 max／min（`window` 內改名的序列看不到）。指標剛出現的前 `window` 沒有值、不會觸發。`window`、`measure`、`instances` 一定進 recipe_id，`min_base` 有寫才進（`minb<值>`）。名稱以 `_total`／`_bucket`／`_created` 結尾的 counter 會被拒收，改用 `rate`；`reduce` 暫不支援。`measure`、`min_base` 寫在其他 recipe 上會被拒收。recipe-builder 的 `window` 改為下拉選單並檢查 `for` 短於 `window`；would-fire 預覽對 `change` 回 `supported: false`。
