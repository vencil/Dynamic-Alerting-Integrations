---
section: Added
topic: exporter
issues: [4570, 5110]
created: 2026-12-13T14:00:00+00:00
---
- **shard-owner 沒掛上擁有者時有 metric 與告警（threshold-exporter chart、exporter、平台 rule pack；[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：shard-owner init container 每次 API 呼叫最多試三次（有一次三次都失敗後其餘只試一次，全程最多兩分鐘），仍失敗時照舊記日誌、以 0 結束，另把沒掛上擁有者的切片數與 ReplicaSet 寫進與 exporter 共用的 emptyDir。exporter 新旗標 `-shard-owner-status` 在啟動時讀它，送出 `da_shard_owner_unowned_shards{replicaset}`（讀不到為 -1）；chart 開了 `shardOwner` 時自動帶上。新告警 `ConfigShardsNotOwned`（warning）在同一 ReplicaSet 沒有任何 pod 為 0 時觸發：那些切片可能在這一版仍保留時被回收，之後回滾到它會找不到。`kubectl rollout undo` 之後可能誤報，告警說明寫有處置：先讓 Role 換回（`helm rollback` 或 `helm upgrade`），再重啟 Deployment。
