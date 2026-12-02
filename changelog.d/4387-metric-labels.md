---
section: Fixed
topic: da-tools
issues: [4387]
created: 2026-12-01T19:30:00+00:00
---
- **平台告警帶不帶 `tenant`，改依 metric 在原始碼宣告的 label 判斷，合法的 operator base config 不再被誤拒（[#4387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4387)）**：threshold-exporter 與 tenant-api 自己的 metric family，過去一律被當成「可能帶 `tenant`」，所以只要 inhibit 規則寫了 `tenant`，就會被判定可能靜音平台告警而拒收。例如 `target_match: {severity: info, tenant: x}` 會被判定靜音 `ConfigDefaultsShadowedSurge`，但它讀的 `da_config_defaults_shadowed_total` 根本沒有 label。現在 `da-guard metric-labels` 從兩個元件的 Go 原始碼讀出每個 family 的 label 名稱，生成 `scripts/tools/metric_labels.json`，隨 da-tools image 出貨；原始碼明確宣告了 label 而且其中沒有 `tenant`，才判為不帶。label 在執行期才組出（例如 `user_threshold`）、原始碼沒宣告，或是由 Python、Vector 發出的 metric（`da_generator_*`、federation、vector），仍然當成可能帶 `tenant`。平台告警裡被判成要多探測一個帶 `tenant` identity 的，從 30 條降到 14 條。README parity test 改用同一個讀取器（`pkg/metricdecl`），repo 裡的萃取邏輯只剩一份；pre-commit 的 `metric-labels-check` 會擋下與原始碼不一致的表。
