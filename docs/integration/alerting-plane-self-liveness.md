---
title: "平台自己的告警 — 心跳與平台監控"
tags: [operator, alerting, observability, prometheus, alertmanager, watchdog]
audience: [platform-engineer, sre]
version: v2.9.0
lang: zh
---

# 平台自己的告警

> **Language / 語言：** **中文 (Current)** | [English](./alerting-plane-self-liveness.en.md)

監控平台自己也會壞。這頁讓你在它壞掉時收到通知，分成兩條線，**出貨時都要你自己接**：

| 要發現的事 | 靠什麼 | 做哪一步 |
|---|---|---|
| Prometheus 或 Alertmanager 整個掛掉 | 心跳停了，由**平台外部**的服務通知你 | [1](#1-設定外部心跳)、[2](#2-確認心跳停了會通知你) |
| exporter、管理 API、聯邦等元件故障 | 平台監控告警，送到你指定的位置 | [3](#3-接收平台的其他告警) |

先做心跳再接其他告警。順序反過來，接上後很快就會收到一則「webhook 送不出去」。

為什麼這樣設計，見 [ADR-106](../adr/106-alerting-plane-self-liveness.md)。

## 1. 設定外部心跳

平台有一條永遠在響的告警 `Watchdog`，Alertmanager 每 3 分鐘把它送出去一次。外部服務一段時間沒收到，就通知你。

1. 在**不會跟這個叢集一起掛掉的地方**準備一個心跳監測，例如 Healthchecks.io、Better Stack、PagerDuty heartbeat，或另一座叢集上的服務。
2. 把它的逾時設成 **5 分鐘**，並開啟首次心跳的寬限期。5 分鐘是送出間隔加上 2 分鐘緩衝，用來吸收網路抖動與 Prometheus 重啟。
3. 把它給你的網址放進 Secret。網址裡有 token，不要寫進 ConfigMap 或 Git：

   ```bash
   kubectl create secret generic watchdog-heartbeat -n monitoring \
     --from-literal=watchdog-heartbeat-url="$HEARTBEAT_URL" \
     --dry-run=client -o yaml | kubectl apply -f -
   ```

用平台附的 `k8s/03-monitoring/` 部署時，這樣就完成了。之後換網址只要重做第 3 步，不用重新載入 Alertmanager，但新值要 1 到 2 分鐘才會生效。

⚠️ 重新套用整個 `k8s/03-monitoring/` 目錄時，裡面的 `secret-watchdog-heartbeat.yaml` 會把網址蓋回佔位值，之後要再做一次第 3 步。

**用你自己的 Alertmanager 時**，還要把 Secret 掛到 `/etc/alertmanager/secrets/watchdog-heartbeat/`，並在你的設定加上收件者，然後[重新產生設定](byo-alertmanager-integration.md#2-產生合併後的設定)：

```yaml
receivers:
  - name: watchdog-heartbeat
    webhook_configs:
      - url_file: /etc/alertmanager/secrets/watchdog-heartbeat/watchdog-heartbeat-url
        send_resolved: false
```

心跳的路由由產生器加上，而且永遠排在最前面，不用自己寫。

### 叢集不能連外

心跳送不出去時反過來做：讓叢集**外部**的監控系統定期查 Prometheus 與 Alertmanager 的 `/-/ready`。Kubernetes 自己的探測代替不了，它只會重啟 Pod 或停止轉送流量，不會通知人。

## 2. 確認心跳停了會通知你

在測試環境做一次：

1. 確認外部服務有收到心跳。
2. 停掉 Prometheus：`kubectl scale deploy/prometheus --replicas=0 -n monitoring`
3. 等超過 5 分鐘，外部服務應該通知你。
4. 還原：`kubectl scale deploy/prometheus --replicas=1 -n monitoring`，確認心跳恢復。

⛔ **不要把心跳靜音**。對所有告警下靜音時，多加一個條件 `alertname!="Watchdog"`，否則外部服務會誤報平台掛了。

⛔ 不要寫以 `Watchdog` 為來源的抑制規則。它永遠在響，會把符合條件的告警永久壓掉，而且產生器不一定擋得到。

## 3. 接收平台的其他告警

平台監控告警都帶 `alert_source="platform"`（`Watchdog` 除外）。在 `conf.d/` 根目錄的 `_defaults.yaml` 指定收件者：

```yaml
_routing_enforced:
  enabled: true
  receiver:
    type: webhook
    url: https://noc.example.com/platform-alerts
  match:
    - 'alert_source="platform"'
  group_by: ["alertname"]
```

[重新產生並載入設定](byo-alertmanager-integration.md#2-產生合併後的設定)後，查一條平台告警會送到哪裡：

```bash
kubectl exec -n monitoring deploy/alertmanager -- \
  amtool config routes test --config.file=/etc/alertmanager/alertmanager.yml \
  alertname=ThresholdExporterAbsent severity=critical alert_source=platform
```

結果裡有 `platform-enforced` 就是接上了；只有其他名稱（平台附的設定是 `default`）表示還沒。

- 一份設定只有一條強制通知。已經用它收租戶的 critical 時，把平台告警的路由寫在你自己的 Alertmanager 設定裡，條件寫 `alert_source="platform"`。
- 收件者不要寫 `{{tenant}}`。大部分平台告警沒有租戶，會送不出去。
- 有四條平台告警帶租戶（`TenantMetricsOverLimit`、`CustomAlertReplicasDisagree`、`FederationRejectionRateAnomaly`、`FederationGatewayBackendErrors`），它們本來就會送到該租戶；接上後 NOC 也會收到一份。
- 建議先接到不會叫醒人的頻道觀察一週。

### 條件怎麼寫

| 想收 | 寫 | 不要寫 |
|---|---|---|
| 平台告警 | `alert_source="platform"` | `tenant=""`：有幾條平台告警帶租戶，會漏掉 |
| 平台附的租戶告警 | `alert_source="tenant"` | `tenant=~".*"`：沒有租戶的告警也算符合 |
| 平台以外的全部，含你自己寫的規則 | `alert_source!="platform"` | `alert_source=""`：收不到平台附的租戶告警 |

手動對租戶下靜音時也一樣，加上 `alert_source!="platform"`，才不會連平台告警一起蓋掉。

### 剛接上時會響的告警

- `ThresholdExporterAbsent`、`TenantExporterJobAbsent`：元件還沒部署就會一直響。
- `ThresholdExporterDown` 與 `ThresholdExporterAbsent` 會在 exporter 全掛時各送一則。平台告警不套用「critical 壓掉 warning」。

## 4. 用你的合成探測驗證通知管線

已經有 blackbox_exporter 或自己的探測程式時，可以送一條測試告警走過 Alertmanager。帶 `component="synthetic-probe"` 的告警只會進 `synthetic-receiver`，不會通知任何人：

```bash
curl -sS -X POST http://localhost:9093/api/v2/alerts -H 'Content-Type: application/json' \
  -d '[{"labels": {"alertname": "SyntheticProbe", "component": "synthetic-probe", "severity": "none"}}]'

amtool alert query --alertmanager.url=http://localhost:9093 --receiver=synthetic-receiver
```

看得到 `SyntheticProbe`，表示 Alertmanager 收得到也分得對。`synthetic-receiver` 預設不送到任何地方；要驗證真的送得出去，在你的設定裡把它指向探測程式的接收端。平台自己不會送這種測試告警。

## 出問題時

下表前三列要 Prometheus 有抓 Alertmanager 的 `/metrics` 才判斷得準。沒有抓的話，`AlertmanagerWebhookNotificationsFailing` 永遠不會響。

| 症狀 | 原因與處理 |
|---|---|
| `AlertmanagerWebhookNotificationsFailing` 在響 | 有 webhook 送不出去。最常見是心跳的 Secret 還沒填；也可能是網址失效或防火牆擋住。平台附的 `k8s/03-monitoring/network-policies.yaml` 只放行 443 與 DNS，SMTP 或其他連接埠要自己加。這個告警分不出是哪個收件者，任何租戶的 webhook 壞掉也會響，要看 Alertmanager 的 log |
| 外部服務說沒收到心跳，而上面那條**在響** | 心跳送不出去，平台還活著。查 Secret 與對外網路 |
| 外部服務說沒收到心跳，而上面那條**沒響** | Prometheus 或 Alertmanager 可能真的掛了。從叢集外查 `/-/ready`；都正常的話，檢查外部逾時是不是短於 5 分鐘 |
| 接上了還是收不到平台告警 | 見[疑難排解](../troubleshooting.md#平台告警沒有收到通知) |

## 相關

- [通知路由與收件者](notification-routing.md#平台強制通知)
- [高可用性設計](../design/high-availability.md)
