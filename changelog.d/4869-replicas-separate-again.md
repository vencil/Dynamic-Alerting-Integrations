---
section: Fixed
topic: helm
issues: [4869]
created: 2026-12-28T16:28:00+00:00
---
- **兩個副本擠在同一個節點後，下一次更新會重新分開（threshold-exporter、federation-proxy、federation-gateway chart；[#4869](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4869)）**：節點故障時，兩個副本會一起搬到剩下的節點。原本的分散規則把正要換掉的舊 Pod 也算進去，之後每次滾動更新，兩個新 Pod 都一起搬到另一個節點，不會再分開；那個節點再壞，全部副本同時停擺。現在只計算同一版的 Pod。升級到這版的那一次還是可能排在一起（舊 Pod 帶著舊規則），再下一次更新才會分開；要馬上分開就執行 `kubectl rollout restart`。仍然是偏好，節點不夠時照樣排在同一台。需要 Kubernetes 1.27 以上；更舊的叢集不認得 `matchLabelKeys`。
