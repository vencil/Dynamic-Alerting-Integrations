---
section: Added
topic: rule-packs
issues: [5327]
breaking: false
created: 2026-12-28T18:00:00+00:00
---
- **namespace 對照出錯時會告警（rule-pack-kubernetes、federation-check）**：新增三條平台告警。`NamespaceTenantScrapeMismatch`：抓取設定寫的租戶與 conf.d 宣告的不同，資料庫告警與 Kubernetes 告警會送給不同的人。`NamespaceTenantConflict`：不同設定的 threshold-exporter 把同一個 namespace 說成兩個租戶的。`KubernetesTenantScopeStale`：某個邊緣叢集的對照與中央不同，多半是沒從中央拉 `da_tenant_namespace`。`federation-check e2e` 也檢查邊緣有沒有這個序列；中央一條都沒有時是警告，代表 threshold-exporter 還沒更新。
