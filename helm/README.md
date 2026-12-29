# Helm charts

> English: [README.en.md](README.en.md)

先裝 `threshold-exporter`，要讓租戶在畫面上改告警再加 `tenant-api`。其他 chart 都是選用的。

| 我要… | 裝哪個 | 還需要 |
|---|---|---|
| 送出每個租戶的閾值 | [`threshold-exporter`](threshold-exporter/README.md) | 一個 conf.d 目錄 |
| 把告警規則裝進你的 Prometheus | [`rule-packs`](rule-packs/README.md) | 你自己的 Prometheus |
| 讓租戶用畫面或 API 改設定 | [`tenant-api`](tenant-api/README.md) | 登入用的 OAuth app、放 conf.d 的 Git repo |
| 只要離線工具，不登入 | [`da-portal`](da-portal/README.md) | — |
| 讓租戶拉回自己的指標 | [`federation-gateway`](federation-gateway/README.md)＋[`federation-proxy`](federation-proxy/README.md) | `tenant-api` |
| 偵測被偷偷取消的 token 撤銷 | [`federation-reconciler`](federation-reconciler/README.md) | gateway、`victorialogs`、`vector` |
| 集中存平台日誌 | [`victorialogs`](victorialogs/README.md)＋[`vector`](vector/README.md) | — |
| 算每個租戶查了多少資料 | [`chargeback-aggregator`](chargeback-aggregator/README.md) | `victorialogs`、`vector`、Prometheus query log |

[`mariadb-instance`](mariadb-instance/README.md) 是本機示範用的資料庫，不要裝到正式環境。

## 共通的事

- **參數**：每個 chart 目錄的 `VALUES.md` 列出全部參數與預設值，由 `values.yaml` 產生。
- **來源**：`threshold-exporter`、`rule-packs`、`tenant-api`、`da-portal` 隨版本發布到 `oci://ghcr.io/vencil/charts`，能不能拉到以各自的安裝說明為準；其他 chart 從這個 repo 安裝。
- **namespace**：文件的範例把 `tenant-api` 裝在 `tenant-api`、`vector` 裝在 `vector`，其餘裝在 `monitoring`。裝到別處時，各 chart 的 NetworkPolicy 要跟著改。
- **Pod Security**：除了 `vector`（要以 root 讀節點日誌），所有 chart 的 pod 都符合 `restricted`。
- **固定映像**：第三方映像以 digest 釘住。只改 `image.tag` 不會換版，要同時改 `image.digest`。

改 chart 時：說明寫在 `values.yaml` 的註解，第一句會進參數表，改完跑 `make chart-values`。
