---
section: Changed
topic: exporter
issues: [4570]
created: 2026-12-13T12:00:00+00:00
---
- **帶標籤的 key 因標籤沒在根 `dimensions:` 宣告而沒被讀時，原因改為 `dimension_undeclared`（da-guard、validate-config；[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：平台有宣告的 base（根 `defaults:`、`optional_overrides:` 或 `dimensions:` 本身）寫了帶標籤的 key，但選擇器裡有標籤沒在根 `_defaults.yaml` 的 `dimensions:` 為該 base 宣告時，`da-guard served-values` 的 `keys[*].reason` 與 key verdict 的原因不再是與拼錯的 key 相同的 `no_row`，validate-config 的建議也直接指向根 `dimensions:`（`=~` 比對的標籤要宣告成 `<label>_re`）。宣告後仍可能因別的原因沒有列（base 被 `disable`、值讀不懂），要再跑一次。base 本身拼錯或是 `_critical` 層仍是 `no_row`。嚴重度不變（error）。讀 `reason` 的自製腳本要認得這個新值。
