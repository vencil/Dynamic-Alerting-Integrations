---
section: Added
topic: rule-packs
issues: [5137]
created: 2026-12-24T17:00:00+00:00
---
- **沒設記憶體上限的容器現在有提醒可訂閱（rule-packs；[#5137](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5137)）**：這種容器沒有分母，`PodContainerHighMemory` 對它永遠不會響。新增 info 告警 `ContainerMemoryLimitMissing`，每個租戶、每個叢集一則，內文列出容器名稱。它跟 `<Pack>ThresholdNotConfigured` 共用 state filter `unset_thresholds`，預設關閉；已經訂閱的租戶升級後會開始收到。維護模式中，或把 `container_memory` 設成 `disable` 的租戶不發。只在 Pod 層級（`spec.resources`）設的上限看不到，會被列出來。
