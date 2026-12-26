---
title: "ADR-111: 端點探測——由 blackbox_exporter 探測租戶端點，出貨的規則包判定"
tags: [adr, rule-pack, alerting]
audience: [platform-engineers, sre]
version: v2.9.0
lang: zh
id: ADR-111
tracking_kind: adr
status: accepted
domain: rule-packs
created_at: 2026-12-23
updated_at: 2026-12-25
---

# ADR-111: 端點探測——由 blackbox_exporter 探測租戶端點，出貨的規則包判定

> **Language / 語言：** **中文 (Current)** | [English](./111-endpoint-probes.en.md)

## 狀態

**Accepted**（2026-12-23）

## 決策摘要

**平台出貨一個 blackbox 規則包，判定「租戶的端點從外面連不連得到」：blackbox_exporter（Prometheus 官方的探測程式，對指定的位址實際發一次請求並回報結果）負責探測，部署它、維護端點清單由管理 Prometheus 的人負責。** blackbox 因此是一種新的 exporter 種類，租戶可以寫進 `_expected_exporters`，探測整個停掉時由既有的 `TenantExporterAbsent` 告警。

## 背景

其他規則包看的都是服務自己回報的指標。DNS 指錯、負載平衡器沒有健康的後端、憑證過期時，服務自己的指標可能全部正常，使用者卻連不上。這些狀況只有從外面實際連一次才看得到。

[ADR-106](./106-alerting-plane-self-liveness.md) 的 `component="synthetic-probe"` 路由是另一件事：它讓測試告警走一遍通知管線，驗證告警送得到人；本篇看的是租戶的端點。

## 決策

端點以固定的標籤交給規則包，規則包逐端點判定。先看範例。

### 範例

Prometheus 的探測 job（完整設定見 [BYO Prometheus 整合](../integration/byo-prometheus-integration.md)的「端點探測」一節）：

```yaml
static_configs:
  - targets: ["https://shop.example.com/healthz"]
    labels:
      tenant: db-a                # ★ 這個端點屬於哪個租戶
relabel_configs:
  # ...
  - target_label: __address__
    replacement: "blackbox-exporter.monitoring:9115"
  - target_label: job
    replacement: tenant-exporters
```

判定規則：

```yaml {.quote src="rule-packs/rule-pack-blackbox.yaml"}
      - record: tenant_instance:probe_success:avg5m
        expr: |
          min by(tenant, da_cluster, instance) (
            avg_over_time(probe_success{job="tenant-exporters"}[5m])
          )
          and on(tenant, da_cluster, instance)
          probe_success{job="tenant-exporters"}
# ...
      - alert: BlackboxProbeFailed
        expr: |
          tenant_instance:probe_success:avg5m < 0.6
        for: 2m
```

端點從 200 變成一直回 503，約 4 分鐘後送出的告警：

```yaml {.quote src="tests/rulepacks/rule-pack-blackbox_test.yaml"}
          - exp_labels: {tenant: db-a, instance: "https://down", severity: critical, maintenance: page, alert_source: tenant}
# ...
              description_zh: "最近 5 分鐘的探測只有 0% 成功；最近一次 HTTP 狀態碼 503（0 表示沒有收到 HTTP 回應）"
```

### 1. 端點用固定的三個標籤交給規則

| 標籤 | 值 | 用途 |
|---|---|---|
| `job` | `tenant-exporters` | 規則只讀這個 job，與其他租戶 exporter 相同 |
| `tenant` | 端點所屬的租戶 | 決定告警發給誰、用誰的閾值 |
| `instance` | 被探測的端點 | 告警指名哪一個端點 |

已經在用 blackbox_exporter 的人，原有的 job 不叫這個名字，裝上規則包後不會突然多出告警；要納入判定，再加上這三個標籤。

### 2. 四種狀況，每個端點各自告警

| 狀況 | 告警 | 條件 | 閾值 |
|---|---|---|---|
| 探測失敗 | `BlackboxProbeFailed`（critical） | 最近 5 分鐘超過 40% 的探測失敗 | 固定 |
| 憑證快到期 | `BlackboxCertExpirySoon`（warning） | 剩餘天數低於閾值、且還有 3 天以上 | `blackbox_cert_expiry_days`，預設 14 |
| 憑證即將失效 | `BlackboxCertExpiryCritical`（critical） | 剩餘天數低於閾值 | 3 天；`blackbox_cert_expiry_days` 設得更低時跟著它 |
| 回應慢 | `BlackboxSlowProbe`、`BlackboxSlowProbeCritical` | 5 分鐘平均耗時超過閾值 | warning 讀 `blackbox_probe_duration_seconds`，critical 讀 `blackbox_probe_duration_seconds_critical`；都沒有預設值，各自設定才啟用 |

- **連不上與狀態碼不正常是同一條告警。** 什麼算成功由探測模組（blackbox_exporter 設定檔裡的一組檢查條件）決定，狀態碼不符時 `probe_success` 就是 0。拆成兩條的話，一個時而回 503、時而逾時的端點會讓兩邊的計時輪流歸零，可能都不響。告警的描述會寫出失敗那次的狀態碼。
- **看失敗的比例，不要求每次都失敗。** 掉一次探測不會響；三次壞兩次的端點會響。
- **每個端點一條告警。** 端點是各自獨立的服務；若每個租戶只有一條，第一個端點還沒修好時，第二個端點壞掉不會有新的通知。
- **憑證到期日讀驗證過的憑證鏈。** 伺服器常會多送一張用戶端已經不需要的舊根憑證，直接取最早到期的那張會誤報。模組設定成不驗證憑證時沒有驗證過的鏈，才退回最早到期的那張。取最近 1 小時的最小值：負載平衡後面有一台漏換憑證時，探測只是偶爾連到它。代價是憑證更新後，告警要多等約 1 小時才解除。
- **14 天與 3 天**：自動更新的 90 天憑證通常在剩約 30 天時就換掉，45 天的約剩 15 天，剩 14 天還沒換代表更新壞了。3 天這一級不需要租戶設定，因為憑證一過期用戶端就會拒絕連線；把 `blackbox_cert_expiry_days` 設成 `disable` 也只關掉 warning。
- **慢探測只平均成功的那幾次。** 失敗的探測耗時就是逾時設定，算進來會把「連不上」誤報成「慢」。
- **慢探測沒有預設值**：正常的耗時取決於端點做什麼與網路距離，沒有一個值適用所有端點。

## 後果與已知限制

- **探測器自己的網路壞掉時，它探測的每個端點會一起告警。** 規則分不出「端點壞了」與「探測器連不出去」。每個租戶各一個通知群組，不會合併成一則。
- **沒有被探測的端點不會有告警。** 從清單移除一個端點，或整個探測 job 沒有某個端點，都沒有訊號；`TenantExporterAbsent` 只在租戶的所有端點都沒有探測結果時才響，而且租戶要先宣告 `blackbox`。
- **間歇失敗不到四成時不會響**，例如三個後端壞一個。
- **效期只有幾天的憑證要先調低閾值。** 更新時剩餘天數本來就少於 3 天的憑證（例如效期 24 小時），不調整會一直觸發 critical。把 `blackbox_cert_expiry_days` 設成比更新時的剩餘天數更小的值，低於 3 時 critical 也跟著它，這時不會再有 warning。
- **一個租戶的所有端點共用一組閾值。** 為短效憑證調低後，該租戶的其他憑證也會一起變。
- **同租戶有一個端點慢到 critical 時，其他端點的慢探測 warning 不會送出。** 嚴重度去重以租戶為單位；其他端點也到 critical 時會照常通知。
- **憑證已經無效時，看到的是 `BlackboxProbeFailed`。** 會驗證憑證的模組在交握時就失敗，不再回報到期日。
- **探測間隔不要超過 60 秒**，否則 5 分鐘內的樣本太少，一次失敗的權重過大。
- **維護期間**：`BlackboxProbeFailed` 與 `BlackboxCertExpiryCritical` 照常通知，憑證快到期與慢探測不會，與其他規則包相同（[ADR-107](./107-alerts-during-planned-maintenance-and-operations.md)）。
- **blackbox_exporter 會連任何交給它的位址。** 端點清單因此不開放租戶自己填，`/probe` 也不要對外公開。

## 考慮過的替代方案

| 方案 | 為什麼不採用 |
|---|---|
| 由平台部署並管理 blackbox_exporter | 從哪個網路位置探測，決定了結果的意義，平台不知道；其他 exporter 也都由使用方部署 |
| 租戶在自己的設定檔列端點 | 租戶可以讓探測器去連叢集內部的任何服務；還要另外做一條從租戶設定到 Prometheus 抓取設定的產生流程 |
| 以 Service annotation 自動發現端點 | 只探測得到叢集內的位址，繞過了 DNS、負載平衡器與憑證，正好是這個規則包要看的部分 |
| 沿用使用者原有的 job 名稱，不要求 `tenant-exporters` | 沒有 `tenant` 標籤的既有探測會產生沒有租戶的告警 |
| 狀態碼另立一條告警 | 與探測失敗同時發生；模組接受 401 這類狀態碼時會誤報 |

## 相關

- [ADR-103: 通知層抑制](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) — 嚴重度去重以租戶為單位，所以憑證的兩條告警不加入去重
- [告警覆蓋率基準](../design/alert-coverage.md) — 各技術的失效模式與對應告警
- [Prometheus Operator 整合](../integration/prometheus-operator-integration.md) — 用 `Probe` 資源設定同一件事
