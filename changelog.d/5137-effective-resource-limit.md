---
section: Fixed
topic: rule-packs
issues: [5137]
created: 2026-12-24T17:01:00+00:00
---
- **容器上限寫成 0 不再誤報，init 容器與原生 sidecar 的上限納入計算（rule-packs、da-tools；[#5137](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5137)）**：Kubernetes 把 0 當成沒設上限，規則包卻拿它當分母，`PodContainerHighMemory`、`PodContainerHighCPU` 因此一直響；現在比照沒設上限處理（CPU 改看佔節點的比例，記憶體沒有值）。init 容器（含原生 sidecar）的上限在另一個指標，過去記憶體用到上限也不響、CPU 被當成沒有上限；現在兩者都依它自己的上限計算，CPU 節流告警也涵蓋它，所以升級後可能出現先前看不到的告警，例如跑很久的還原或遷移 init 容器。有兩份 kube-state-metrics 時，上限也不再被加總成兩倍。`da-tools baseline` 的 `cpu`、`memory` 用同一算法。
