---
section: Changed
topic: rule-packs
issues: [5327]
breaking: false
created: 2026-12-28T15:20:00+00:00
---
- **Kubernetes 規則包依宣告決定 namespace 屬於哪個租戶（rule-pack-kubernetes）**：錄製規則改從 `da_tenant_namespace` 取得租戶，所以租戶 ID 不必與 namespace 同名，一個租戶也可以有好幾個 namespace；沒宣告的租戶照舊用同名。Prometheus 裡沒有這個指標時（exporter 還沒更新）退回同名判定。⚠️ 多叢集部署把 Kubernetes 規則包拆到邊緣的，邊緣從中央拉的序列要加上 `da_tenant_namespace`，否則宣告在那個叢集不生效；中央從邊緣拉或收資料時也要排除它（多叢集整合指南的步驟 3 與 4）。
