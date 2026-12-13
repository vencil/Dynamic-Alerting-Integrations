---
section: Changed
topic: portal
issues: [4783]
created: 2026-12-13T08:05:00+00:00
---
- **Migration ROI Calculator 併入 ROI Calculator 的「遷移效益」分頁，年度節省不再把 Onboard 算成每年（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：ROI Calculator 分成「採用效益」與「遷移效益」兩個分頁，舊連結 `?component=migration-roi-calculator` 導到 `roi-calculator?tab=migration`。年度節省只含會每年發生的兩項：規則維護與告警分流（每則被壓制的告警省下每位 On-call 人員 12 分鐘）；Onboard 現有租戶只發生一次，改為另列「一次性 Onboard 節省」，不再計入年度總額。快速估算的「月度時間節省」原本把每月時數再除以 12，現在顯示每月時數本身。
