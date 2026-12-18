---
section: Added
topic: tools
issues: [4927]
created: 2026-12-17T23:50:00+00:00
---
- **`alert_source` 的 matcher 還照 #1273 以前的寫法時 `generate-routes` 印 WARN（tools；[#4927](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4927)）**：#1273 之後租戶告警帶 `alert_source="tenant"`，`alert_source=""` 這類匹配空值、不匹配 `tenant` 的 matcher 從此一則租戶告警都收不到，`alert_source!=""`、`=~".+"` 這類匹配 `platform` 與 `tenant`、不匹配空值的則連租戶告警一起收（enforced NOC 路由帶 `continue: true`，所以雙送；base 的 route 不帶時會搶在後面的 route 之前收走，inhibit 則連租戶告警一起抑制）。生效中的 `_routing_enforced.match[i]` 有這種 matcher 時給 finding kind `routing_enforced_match_alert_source`；`--output-configmap`／`--output-alertmanager`／`--apply` 組出的設定裡（你的 base，或叢集上的來源）route 與 inhibit rule 有這種 matcher 時給 `alert_source_matcher_stale`，Field 是它在寫出設定裡的位置。值裡寫到 `tenant` 的、`!="platform"`、`="platform"` 不算。兩者都照寫的輸出，任何模式都不擋。修法：只收租戶告警寫 `alert_source="tenant"`，平台以外全部寫 `alert_source!="platform"`。
