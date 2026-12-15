---
section: Changed
topic: tools
issues: [4765]
created: 2026-12-14T17:30:00+00:00
---
- **閾值的非有限數改為型別層 fail-closed：served-values 不再有 NaN／±Inf 的字串寫法，policy 規則拿非有限數比閾值時拒收（tools；[#4765](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4765)）**：exporter 在每條發出路徑都拒收 NaN／±Inf，`da-guard served-values` 的閾值值（`values`、`--schedules` 各時段、`_custom_alerts` 各列）因此一律寫成有限的 JSON 數字；原本為非有限數保留的字串寫法 `"NaN"`／`"+Inf"`／`"-Inf"` 移除，萬一出現非有限值，da-guard 無法寫出文件、結束碼 2。讀取端（`_lib_tenant_values`）只收有限數字：字串、以及 Python `json` 讀成 float 的 `NaN`／`Infinity` 一律當成讀不了的文件。`evaluate-policy`（含 `validate-config` 的政策列）對可能指到閾值鍵的 `target`／`when.target`，`equals`／`not_equals`／`one_of` 的值不可為非有限數（判定沿用比對時的同一個讀法），⚠️ 原本照評估、`equals` 永不成立／`not_equals` 永遠成立的這類規則，現在結束碼 2、訊息點名規則。對有限的樹，served-values 的輸出逐位元組不變，schema 維持 `v7`；policy_engine 與 backtest 裡讀非有限閾值的分支隨之刪除。
