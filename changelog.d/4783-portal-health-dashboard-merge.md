---
section: Changed
topic: portal
issues: [4783]
created: 2026-12-13T08:30:00+00:00
---
- **Platform Health 併入 Health Dashboard 的「平台檢視」分頁，租戶檢視改用平台真實的閾值鍵（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：Health Dashboard 分成「租戶檢視」與「平台檢視」兩個分頁，舊連結 `?component=platform-health` 導到 `health-dashboard?tab=platform`，Hub 的 Quick Access「Platform Health」也指向該分頁。租戶檢視的閾值儀表原本自帶一份鍵與數值，其中 `pg_cache_hit_ratio`、`redis_memory`、`redis_evictions` 與告警 `PostgreSQLLowCacheHit`、`RedisHighEvictions` 平台上不存在，MariaDB 連線使用率的閾值寫成 70（平台預設 80）；現在每個儀表的鍵、閾值與單位都讀自平台目錄（`platform-data.json`），只有平台宣告但不給值的鍵標為「參考值」，告警名稱都是已出貨 Rule Pack 裡定義的。
