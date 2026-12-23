---
section: Added
topic: tools
issues: [5089]
created: 2026-12-23T11:00:00+00:00
---
- **`federation-check` 與 `byo-check` 找出沒有租戶資料的 Prometheus（da-tools；[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：邊緣評估時，邊緣的錄製規則需要幾個只在中央才有的序列，少了告警就默默不響。`federation-check e2e` 依每台邊緣實際載入的規則，逐一比對兩邊的租戶，缺的列名並判失敗；`byo-check prometheus` 對有閾值卻沒有 `tenant_metadata_info` 的租戶判失敗；`--edge-rules` 另外以規則名稱確認 `rule-pack-split` 產出的錄製規則每台邊緣都已載入；`rule-pack-split` 多印一行可直接使用的 `match[]`。自訂告警的 `absence` 拆分後改由中央判定，不再對租戶沒在跑的叢集誤報（`compile-custom-alerts` 多一條 `custom:present:*` 錄製規則，舊的 pack 要重編再拆分，先更新全部邊緣、再更新中央）。Federation 指南補上 custom-alerts、oracle、db2 要拉的序列，並改正遷移步驟：原步驟先換中央規則，還沒遷移的叢集會沒有告警，兩種架構並存時同一條告警會響兩次；現在是邊緣逐台準備、中央一次切換。
