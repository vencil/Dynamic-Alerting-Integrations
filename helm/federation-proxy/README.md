# federation-proxy chart

> English: [README.en.md](README.en.md)

在租戶的每個 PromQL 查詢裡強制加上 `tenant="<自己>"`，讓租戶只看得到自己的指標。它放在 [`federation-gateway`](../federation-gateway/README.md) 與 Prometheus 之間，本體是 [prom-label-proxy](https://github.com/prometheus-community/prom-label-proxy)。

- **什麼時候需要**：後端是 Prometheus、Thanos Query 或單機版 VictoriaMetrics，而且要讓租戶拉回自己的指標。
- **什麼時候不需要**：後端是 VictoriaMetrics cluster。gateway 會直接改寫路徑到該租戶的帳號。
- **全部參數**：[VALUES.md](VALUES.md)；**為什麼這樣設計**：[ADR-404](../../docs/adr/404-tenants-pull-their-own-metrics-back.md)

## 安裝

需要 Kubernetes 1.29 以上。和 gateway 裝在同一個 namespace：

```sh
helm install federation-proxy ./helm/federation-proxy -n monitoring \
  --set upstream.url=http://prometheus.monitoring.svc:9090
```

## 安全前提

它相信 gateway 帶來的租戶 header（`tenant.headerName`），所以只能讓 gateway 連進來：

- **不要關 `networkPolicy.enabled`**。關掉後，叢集裡任何 pod 都能自己寫 header、冒充任何租戶。
- 叢集的 CNI 要真的執行 NetworkPolicy。

## 最常改的參數

| 參數 | 什麼時候改 |
|---|---|
| `upstream.url` | 指到你的 Prometheus、Thanos 或 VictoriaMetrics |
| `tenant.label` | 你的指標用別的 label 名稱標租戶時 |
| `networkPolicy.gatewayNamespace` | gateway 裝在別的 namespace 時 |
| `networkPolicy.upstreamPort` | 後端 Service 的 port 和 pod 的 port 不同時 |
| `networkPolicy.restrictEgress` | 後端在叢集外時設 `false`，並自己補一條 egress 規則 |
| `resources.limits.memory`、`goMemLimit` | 一起調；`goMemLimit` 保持比上限低約 10% |

## 行為與限制

- 查詢裡已經寫了別的 `tenant` 時，會被改成自己的，不會報錯。從平台儀表板複製的查詢可以直接用。
- `/api/v1/labels` 等列出 label 的 API 也會過濾，這個行為不能關。
- 這一層不寫稽核紀錄，由 gateway 記。
- `/federate` 會加上租戶條件；`remote_read` 不支援，gateway 會擋下。
