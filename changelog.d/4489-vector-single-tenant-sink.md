---
section: Changed
topic: vector
issues: [4489]
breaking: true
created: 2026-12-06T13:00:00+08:00
---
- **⚠️ breaking：租戶日誌投影改為單一 sink，header 逐筆渲染（helm/vector 0.16.0、rule-packs；[#4489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4489)）**：每租戶一個 `vl_tenant_<id>`（elasticsearch）改為一個 `vl_tenant`（http，jsonline 端點），`AccountID` 由每筆事件渲染，Vector 依 header 分批、一個請求只含一個租戶；前面加 `tenant_valid`（只放行 ≥ 1000 的整數帳號）與每租戶限流 `tenant_fair`。租戶的列不再帶 `account_id` 欄位。
  遷移：`tenantProjectionBufferMaxEvents`（每 sink）移除，改設 `tenantProjectionBufferTotalEvents`（所有租戶合計，預設 10000），舊 key 有值時 render 失敗；新增 `tenantProjectionRatePerTenant`（每租戶令牌桶，可突發 640 列、平均每分鐘 640 列＝一個 gateway release 的放行上限，兩個 release 時乘 2；放行列與被擋列各一份額度，見 #4592）；投影開啟時兩者必填。用 `--reuse-values` 升級時舊 release 的 values 不含這兩個新 key，要一起帶 `--set tenantProjectionBufferMaxEvents=null --set tenantProjectionBufferTotalEvents=10000 --set tenantProjectionRatePerTenant=640`（依規模調整），或不用 `--reuse-values`。外部 Alertmanager／dashboard 以 `component_id=~"vl_tenant_.+"` 比對的要改成 `vl_tenant`。chart 與產生器映像一起升：產生器拒收帶 `__DA_ACCOUNT_ID__` 的舊樣板。
