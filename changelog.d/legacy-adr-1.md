---
section: Added
topic: adr
issues: [870, 1092, 1396, 1430, 1432, 1439, 1559, 1560]
created: 2026-09-26T17:00:00+00:00
---
- **新增 ADR-107、ADR-105 §11、ADR-502 與 dev-rules §14（adr）**：ADR-107（accepted）決定 node／叢集維護與計畫性運維作業期間的告警以 HA exporter 與既有機制處理，不建 cordon-aware 子系統，也不建給運維執行系統呼叫的即時靜音入口；ADR-105 §11 定案 `slo_burn_rate` recipe 的宣告式 burn-rate 編譯設計（[#1092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1092)）；ADR-502（accepted）把夜跑效能監測改為同一 runner 內成對交錯量測，取代跨夜滑動錨點（實作追蹤 [#1439](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1439)）；dev-rules §14 規定列舉型、且決定某道檢查是否執行的設定，其合法值不得兼作無法辨識時的 fallback（實例 [#1559](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1559)）。
