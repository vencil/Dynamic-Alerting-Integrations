---
section: Added
topic: helm
issues: [4477, 5207]
created: 2026-12-09T23:50:00+00:00
---
- **conf.d 舊切片由 Kubernetes 垃圾回收移除（threshold-exporter chart `shardOwner`；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：設了 `thresholdConfig.configMaps` 時，exporter pod 多一個 init container（用 exporter 自己的映像，旗標 `-own-shards`，不需要另外的 kubectl 映像），以 server-side apply 把 pod 所屬的 ReplicaSet 加進它掛載的每個切片的 `ownerReferences`；最後一個掛過某切片的 ReplicaSet 被 `revisionHistoryLimit` 清掉時切片跟著被回收，保留以 ReplicaSet 的版數計（`helm rollback` 的 release 歷史可能更長，回到更早的版本前要先重新套用它的切片）。chart 另建 ServiceAccount `threshold-exporter` 與 Role（只能 `get` ReplicaSet、對清單上的切片 `patch` 與 `delete`；後者是 `OwnerReferencesPermissionEnforcement` 寫 `ownerReferences` 的要求）；token 只掛進 init container；egress NetworkPolicy 對 API server 埠（`shardOwner.apiServerEgress`，預設 443、6443）放行。init container 出錯只記日誌、不擋 pod。`shardOwner.enabled: false` 關閉。限制與手動清理見 ADR-207 §決策 第 7 點與「後果與已知限制」。
