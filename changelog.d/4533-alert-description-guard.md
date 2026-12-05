---
section: Fixed
topic: rule-packs
issues: [4533]
created: 2026-12-05T13:10:40+00:00
---
- **ALERT-REFERENCE 的「觸發條件」不再被截成半句（rule-packs；[#4533](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4533)）**：參考表顯示 `platform_summary`（沒有時用 `description`）第一句的前 100 字元，14 條告警的第一句超過上限，on-call 只看得到半個條件。這 14 條補上或改短了 `platform_summary` / `platform_summary_zh`（DB2/Oracle query 停擺、PGA 上限、Pod 狀態指標缺席、版本感知閾值失效、liveness 三條、MariaDB semi-sync 兩條、operational 四條），平台視角的通知也一併帶上這段文字；原本整格空白的 `RedisDown` 補上 description 與 platform_summary（中英）。新增守衛：產生器的截斷邏輯抽成 `trigger_condition_cut`，測試以它檢查所有告警，第一句會被截斷或整格空白就紅。守衛不涵蓋語意：寫在 `—` 之後的觸發條件（例如「資料庫仍有回應」這類前提）抓不到，要寫在第一句。
