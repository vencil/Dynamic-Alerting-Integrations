---
section: Added
topic: helm
issues: [4477]
created: 2026-12-09T23:50:00+00:00
---
- **conf.d 舊切片由 Kubernetes 垃圾回收移除（threshold-exporter chart `shardOwner`；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：設了 `thresholdConfig.configMaps` 時，exporter pod 多一個 init container（`alpine/kubectl`，與 `da-tools init` 產生的 GitLab 管線同一個映像），以 server-side apply 把 pod 所屬的 ReplicaSet 加進它掛載的每個切片的 `ownerReferences`；最後一個掛過某切片的 ReplicaSet 被 `revisionHistoryLimit` 清掉時切片跟著被回收，保留範圍等於 `helm rollback`／`kubectl rollout undo` 做得到的範圍。chart 另建 ServiceAccount `threshold-exporter` 與 Role（只能 `get` ReplicaSet、`patch` 清單上的切片）；token 只掛進 init container；egress NetworkPolicy 對 API server 埠（`shardOwner.apiServerEgress`，預設 443、6443）放行。init container 出錯只記日誌、不擋 pod。`shardOwner.enabled: false` 關閉。沒被任何 pod 掛過的切片不會被回收；刪除或重建 Deployment 會帶走所有切片。
