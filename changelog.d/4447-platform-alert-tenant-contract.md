---
section: Fixed
topic: da-tools
issues: [4447]
created: 2026-12-03T18:30:00+00:00
---
- **平台告警一律是「證明不帶 `tenant`」或「宣告帶 `tenant`」兩種之一，inhibit 檢查不再為猜不準的告警多探測一個 `tenant` identity（[#4447](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4447)）**：`da-read promql-label-flow` 的每個運算式多一個 `presence` 欄位，`never` 表示能證明產生的序列都不帶該 label，其餘為 `maybe`。它和既有的 `result: dropped`（「有些序列不帶」）不同：`<帶 tenant> or vector(0)` 是 dropped，但仍可能帶 tenant。inhibit 與 silence 的探測改讀 `presence`。新增的契約測試要求每條 `alert_source: platform` 告警滿足其中一種：運算式 `presence: never` 且 `labels:` 不寫 tenant，或 `labels:` 宣告 `tenant: "{{ $labels.tenant }}"` 且運算式 `result: kept`。為此，平台 rule pack 有 16 條告警加上丟掉 tenant 的聚合（`== 0` 用 `min without (tenant)`、`> 0` 用 `max without (tenant)`；Vector 的三條與 log-projection 產生器的四條，把 tenant 加進既有的 `sum／max without (…)`），3 條補上 tenant 宣告（`CustomAlertReplicasDisagree`、`FederationRejectionRateAnomaly`、`FederationGatewayBackendErrors`）。這些 metric 本來就不帶 tenant，告警的 label 與觸發條件不變。
