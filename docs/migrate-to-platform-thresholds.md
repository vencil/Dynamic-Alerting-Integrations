---
title: "改用平台閾值：步驟"
tags: [migration, thresholds, rule-packs]
audience: [platform-engineer, sre]
version: v2.9.0
lang: zh
---

# 改用平台閾值：步驟

> **Language / 語言：** **中文 (Current)** | [English](./migrate-to-platform-thresholds.en.md)

給在[遷移指南](migration-guide.md)選了「改用平台閾值」的平台工程師。一次換一個服務：接上平台的規則，新舊並行一段時間，確認後切換，再換下一個。每一步都能退回，也不影響還沒換的服務。

範例的租戶叫 `shop-cache`，用 Redis。

## 哪個階段誰會收到通知

| 階段 | 舊管道 | 租戶的新管道 |
|---|---|---|
| 1. 接上平台 | 舊告警，**加上新告警** | 還沒有 |
| 2. 新舊並行 | 新舊告警都收到 | 新舊告警都收到 |
| 3. 切換後 | 收不到這個租戶的告警 | 只有新告警 |

⚠️ 新舊並行時，同一件事會通知兩次。告警有接自動化動作的，先處理好再開始，見[告警接上自動化動作](alerting-best-practices.md)。

## 1. 接上平台

第一個服務，挑[規則包](rule-packs/README.md)已經涵蓋、團隊願意配合、出錯影響小的。

1. 照 [GitOps 部署](integration/gitops-deployment.md)部署 threshold-exporter，照[接上你自己的 Prometheus](integration/byo-prometheus-integration.md)載入規則包，並讓這個服務的指標帶上 `tenant` label。沒有這個 label，平台的告警不會響。
2. 把舊規則裡的數字寫成租戶的閾值。單位可能不同，先對照[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)：

    ```yaml
    # conf.d/shop-cache.yaml
    tenants:
      shop-cache:
        redis_memory_used_bytes: "8589934592"
        redis_connected_clients: "200"
    ```

3. 部署後，在 Prometheus 確認指標與閾值都在。兩個查詢都要有 `tenant="shop-cache"` 的結果：

    ```promql
    tenant:redis_memory_used_bytes:max
    tenant:alert_threshold:redis_memory_used_bytes
    ```

⚠️ **從這時起平台的告警就會響。** 租戶還沒有自己的通知路由，所以會送到舊設定裡第一條符合的路由，通常是預設收件者。

## 2. 新舊並行

**設定租戶的新管道。** 其他收件者類型見[通知路由](integration/notification-routing.md#收件者)：

```yaml
# conf.d/shop-cache.yaml
tenants:
  shop-cache:
    redis_memory_used_bytes: "8589934592"
    redis_connected_clients: "200"
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
        channel: "#shop-cache-alerts"
```

**改舊的 Alertmanager 設定，讓兩邊都收得到。** 產生的租戶路由排在你原有的路由後面，不改的話，告警被舊路由接走就停了。把原有的子路由整組包進一條帶 `continue: true` 的路由：

```yaml
# alertmanager.yaml
route:
  receiver: legacy-default
  routes:
  - receiver: legacy-default             # 新增：和最上層的 receiver 相同
    continue: true                       # 新增：送完後繼續往下比對
    routes:
    - matchers: ['severity="critical"']  # 你原有的子路由，照舊
      receiver: legacy-pager
```

**合併並檢查**：

```bash
da-tools generate-routes --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yaml -o alertmanager.merged.yaml
amtool config routes test --config.file=alertmanager.merged.yaml \
  alertname=RedisHighMemory tenant=shop-cache severity=warning
```

第二個指令要印出 `legacy-default,tenant-shop-cache`。沒問題就部署 `alertmanager.merged.yaml`，方法見[接上你自己的 Alertmanager](integration/byo-alertmanager-integration.md)；用 Prometheus Operator 時見[設定告警路由](integration/prometheus-operator-integration.md#4-設定告警路由)。

- 之後要改路由，都改 `alertmanager.yaml` 再重新產生。`alertmanager.merged.yaml` 是產物，不要手動改，也不能拿來當 `--base-config`。
- ⚠️ v2.9.0 映像沒有 `--output-alertmanager`，而且合併時會丟掉你原有的子路由，不能用在這一步。 <!-- image-caveat: v2.9.0 -->

**並行一到兩週**，要包含業務高峰、週末與備份時段。期間看平台告警的品質：

```bash
da-tools alert-quality --prometheus http://localhost:9090 --tenant shop-cache --period 7d
```

這三件事都成立才切換：

- 舊管道裡每一次真的需要處理的告警，新管道都有對應的**平台告警**。新管道也會收到舊告警，那一則不算；平台告警的名稱見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)。工具不會替你比對，要逐次對照。
- `alert-quality` 沒有 `bad`，或每個 `bad` 都已找到原因並調整閾值。
- 值班的人確認，只看新告警的內容就能處理。

## 3. 切換

順序很重要：先改路由，再刪舊規則，中間不會有收不到通知的空窗。

1. 在 `alertmanager.yaml` 那條包起來的路由加一行，讓這個租戶不再進舊路由：

    ```yaml
      - receiver: legacy-default
        matchers: ['tenant!="shop-cache"']   # 新增
        continue: true
    ```

2. 用上面的指令重新合併並檢查。這次要只印出 `tenant-shop-cache`，再部署。
3. 從你原本放舊規則的地方，刪除這個服務的舊規則。整條刪除，再用 `promtool check rules` 檢查。先留一份在 Git，退回時要用。
4. 確認這個租戶的告警只剩平台的，而且只送到新管道：

    ```bash
    curl -sG http://localhost:9093/api/v2/alerts --data-urlencode 'filter=tenant="shop-cache"' \
      | jq -r '.[] | "\(.labels.alertname) → \([.receivers[].name] | join(","))"'
    ```

`da-tools cutover` 用不到，它只切換原樣搬過來的規則。

## 退回

順序與切換相反：先把舊規則加回去並確認已載入，再讓它回到舊路由，重新合併並部署。這樣就回到新舊並行：

- 那一行只排除這個租戶（`tenant!="shop-cache"`）：整行刪掉。
- 那一行還排除別的租戶（`tenant!~"shop-cache|shop-mysql"`）：只刪掉要退回的名稱，其他留著。

想完全退出，照[租戶下架](integration/tenant-lifecycle.md#下架)做，但舊規則還要用的 exporter 留著。規則包是所有租戶共用的，確定沒有別的租戶在用才移除。

## 4. 換下一個服務

重複 1 到 3。切換時把新租戶加進同一行，例如 `tenant!~"shop-cache|shop-mysql"`。

規則包沒涵蓋的條件，不必硬搬：

- 留在舊規則裡，兩邊可以一直並存。
- 由平台團隊[加進規則包](getting-started/for-domain-experts.md)，或由租戶寫成[自訂告警](getting-started/for-tenants.md)。

全部換完後，用 `da-tools validate-config --config-dir conf.d/` 檢查整份設定，並確認舊規則檔只剩你刻意保留的規則。
