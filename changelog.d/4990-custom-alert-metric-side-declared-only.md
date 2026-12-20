---
section: Changed
topic: custom-alerts
issues: [4990]
created: 2026-12-20T18:51:08+00:00
---
- **custom alert 的指標端錄製規則只錄宣告了該形狀的租戶（custom-alert 編譯器；[#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990)）**：`custom:metric:<id>`、forecast 的 base（`custom:fcbase:`／`custom:fcinst:`）與 `slo_burn_rate` 的各窗比值、壞事件數，原本錄下所有送出該指標的租戶，現在以 `and on(tenant) user_threshold{…recipe_id="<id>"}` 只留下宣告了這個形狀的租戶，錄製序列數隨宣告數成長。已宣告租戶的觸發不變；forecast 的 base 保留最近 1 小時（契約的 lookback 下限）內出現過閾值列的租戶，exporter 重啟這類短於 1 小時的中斷不會讓歷史出現缺口；過濾只讀 1 小時而不是整個 lookback（最長兩天），是為了不讓每次評估都掃過那麼長的原始閾值序列。改變之處：租戶新宣告一個別人已在用的 forecast 形狀時，base 從零開始累積，與新增一個形狀時相同（cold-start gate 先保持靜默）；閾值列中斷超過 1 小時（含 `threshold: disable` 後再開）時，中斷期間不錄 base，恢復後仍在 lookback 內的舊樣本照算，predict_linear 跨過這段空白、以較少的點擬合。以 `threshold: disable` 關掉的宣告不再錄指標端。因為 forecast 的觸發時間變了，`CustomAlertSemantics` 升為 4：舊工具編出的規則包會被 `compile-custom-alerts --check` 判為過期，重新編譯才生效。
