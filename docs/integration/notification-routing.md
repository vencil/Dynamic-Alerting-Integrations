---
title: "通知路由與收件者"
tags: [integration, alertmanager, routing]
audience: [platform-engineer, sre, tenant]
version: v2.9.0
lang: zh
---
# 通知路由與收件者

> **Language / 語言：** **中文 (Current)** | [English](./notification-routing.en.md)

告警要送給誰、多久送一次，寫在 `conf.d/` 的 `_routing`。這頁說明怎麼寫；怎麼把它部署到 Alertmanager，見[接上你自己的 Alertmanager](byo-alertmanager-integration.md)。

| 我想要 | 看這節 |
|---|---|
| 讓一個租戶收到通知 | [最小範例](#最小範例) |
| 選收件者類型、放憑證 | [收件者](#收件者)、[憑證](#憑證放在-secret) |
| 某些告警送到別處 | [分流](#分流特定告警) |
| 改通知內容 | [訊息模板](#訊息模板) |
| NOC 也收到租戶的告警 | [平台強制通知](#平台強制通知) |
| NOC 與租戶看到不同的說明 | [讓 NOC 看到不同的說明](#讓-noc-看到不同的說明) |
| 租戶跑在多個叢集 | [多叢集](#一個租戶跑在多個叢集) |

## 最小範例

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    _routing:
      receiver:
        type: webhook
        url: https://webhook.example.com/alerts
```

送出前檢查：

```bash
da-tools generate-routes --config-dir conf.d --validate --strict
```

用到共用 Secret、`http_config` 或 SMTP 的憑證時，檢查與產生都要加 `--policy <policy 檔>`，否則這些收件者會被當成錯誤而略過。

可以調整的時間與分組。全部租戶共用的值寫在 `_defaults.yaml` 的 `_routing_defaults`，租戶自己寫的優先。⚠️ 兩邊都沒寫時，沿用你的 Alertmanager 最上層 `route` 的值，所以建議在 `_routing_defaults` 寫清楚：

| 欄位 | 意思 | 建議值 | 允許範圍 |
|---|---|---|---|
| `group_by` | 哪些 label 相同的告警併成一則 | `[alertname, tenant]` | — |
| `group_wait` | 第一則送出前等多久 | 30s | 5s–5m |
| `group_interval` | 同一組有新告警時，隔多久再送 | 5m | 5s–5m |
| `repeat_interval` | 沒恢復時，隔多久再提醒 | 4h | 1m–72h |

超出範圍會自動調到上下限並印警告。時間寫成 `30s`、`1h30m`、`1d` 這種形式，不能有小數。

## 收件者

| `type` | 必填 | 沒寫 `send_resolved` 時會送恢復通知嗎 |
|---|---|---|
| `webhook` | `url` | 會 |
| `slack` | `api_url`（通常也寫 `channel`） | 不會 |
| `email` | `to`、`smarthost`、`from` | 不會 |
| `teams` | `webhook_url` | 會 |
| `rocketchat` | `url` | 會 |
| `pagerduty` | `routing_key` 或 `service_key` 擇一 | 會 |

- 恢復通知的預設依類型不同，在意的話就明寫 `send_resolved: true` 或 `false`。不要留空值，空值等於 `false`。
- 布林值只能寫 `true`／`false`，不加引號，也不能寫 `yes`／`no`。
- 選填欄位與格式以 [`tenant-config.schema.json`](../schemas/tenant-config.schema.json) 為準。

⚠️ 收件者寫錯時，產生器通常會略過那個租戶的通知、照樣產出其他人的，只印警告。少數錯誤（例如布林值寫成字串）則會讓所有租戶都產不出來。所以 CI 一定要跑 `--validate`，兩種情況它都會回非零。

## 憑證放在 Secret

Slack 網址、PagerDuty key、SMTP 密碼這類憑證不能直接寫在 `conf.d/`，要指向 Kubernetes Secret：

```yaml
_routing:
  receiver:
    type: slack
    api_url: {secret: {key: slack-url}}
    channel: "#db-alerts"
```

這會讀 Secret `da-<租戶>` 裡的 `slack-url`。Secret 名稱固定由租戶 id 決定，所以租戶引用不到別人的 Secret。

### 設定步驟

1. 在 Alertmanager 的 namespace 建立 Secret，例如：

   ```bash
   kubectl create secret generic da-db-a -n monitoring \
     --from-literal=slack-url="$SLACK_WEBHOOK_URL"
   ```

2. 產生設定時加 `--secret-mounts-out secret-mounts.json`，它列出要掛載的 Secret 與 key。
3. 把清單上的每個 Secret 掛到 `/etc/alertmanager/secrets/<Secret 名稱>/`：

   ```yaml
   # Alertmanager Pod 的 spec
   containers:
     - name: alertmanager
       volumeMounts:
         - name: da-db-a
           mountPath: /etc/alertmanager/secrets/da-db-a
           readOnly: true
   volumes:
     - name: da-db-a
       secret:
         secretName: da-db-a
         optional: true      # 少了這行，Secret 不存在時 Alertmanager 起不來
   ```

   要換位置，用 `--secret-mount-root`；你自己設定裡寫死的路徑（例如心跳的 `url_file`）要一起改。

⚠️ 產生器看不到 Secret 是否存在。漏掛時設定會正常載入，直到要送通知才失敗；TLS 用的 `tls_config.key` 例外，漏掛會讓整次重新載入失敗。

### 哪些欄位要用 Secret

| 類型 | 欄位 |
|---|---|
| Slack、Teams、Rocket.Chat | `api_url`、`webhook_url`、`url` |
| PagerDuty | `routing_key`、`service_key` |
| Email | `auth_password` |
| Webhook 的 `http_config` | `basic_auth.password`、`authorization.credentials`、`bearer_token`、`tls_config.key`、`http_headers.<名稱>.secrets` 的每一項、`oauth2` 的 `client_secret`／`client_certificate_key`／`tls_config.key` |

- Webhook 的 `url` 可以直接寫，也可以用 Secret；直接寫時不能帶帳號密碼（`user:pass@`）。
- 不能寫 `*_file` 結尾的欄位，那會讓租戶讀到 Alertmanager 容器裡的檔案。
- 代理需要認證時，由平台在 Alertmanager Pod 設定 `HTTPS_PROXY`，收件者寫 `http_config.proxy_from_environment: true`。

### 憑證會送往收件者自填的位址時

`auth_password` 與 `http_config` 裡的憑證，會送到寫設定的人自己填的位址。為了避免憑證外流，要同時滿足：

- 部署用的 policy 檔有設 `allowed_domains`，而且目的地在裡面。目的地要直接寫，不能也放在 Secret。
- `http_config` 的憑證（`tls_config.key` 除外）要寫 `follow_redirects: false`。
- 不能設 `proxy_url`。
- 租戶的收件者只能用自己的 Secret，不能用共用 Secret。

⛔ 使用 `oauth2` 時，Alertmanager 取 token 的請求會跟隨重新導向，而且關不掉。`token_url` 只能指向你信任的服務，`allowed_domains` 對它寫完整主機名，不要用萬用字元。

### 多個租戶共用一個 Secret

在部署用的 policy 檔（`generate-routes --policy` 讀的那份）列出別名、實際的 Secret 名稱，以及它能用在哪些欄位：

```yaml
allowed_domains: ["*.example.com"]
shared_secrets:
  corp-alerting: {secret: corp-alerting, fields: [api_url, webhook_url]}
  corp-smtp: {secret: corp-smtp, fields: [auth_password]}
```

收件者這樣引用：

```yaml
api_url: {secret: {shared: corp-alerting, key: url}}
```

- `fields` 要寫完整路徑，例如 `http_config.basic_auth.password`；自訂 header 寫 `http_config.http_headers.*.secrets[]`。
- Secret 名稱不能以 `da-` 開頭。
- [平台強制通知](#平台強制通知)沒有所屬租戶，只能用共用 Secret（收件者寫了 `{{tenant}}` 的除外）。

### 把既有的明文憑證換掉

```bash
# 先看會改什麼
da-tools migrate-credentials --config-dir conf.d

# 改寫，並產生 Secret 檔
da-tools migrate-credentials --config-dir conf.d --manifests-out ../da-secrets --write
```

`--manifests-out` 要指到 repo 以外的目錄，裡面是憑證原文。有用 policy 檔的話，兩條都加 `--policy`。

- 改寫成功後結束碼**仍是 1**，因為還有憑證等你換新。看到 `--write wrote nothing` 才是沒有寫入。
- 部署新設定**之前**，先把 Secret 套用到叢集，並照[設定步驟](#設定步驟)掛載，否則通知會送不出去：

  ```bash
  kubectl apply -n monitoring -f ../da-secrets/
  ```

- 平台檔裡的明文要自己改成共用 Secret。

⛔ 曾經進過 Git 的憑證都要換新，只從檔案刪掉沒有用。

⚠️ v2.9.0 映像沒有 `migrate-credentials`，請用更新的映像。<!-- image-caveat: v2.9.0 -->

## 分流特定告警

用 `overrides` 把某條告警或某一類指標送到別處；用 `routes` 依其他 label 分流：

```yaml
_routing:
  receiver: {type: slack, api_url: {secret: {key: slack-url}}, channel: "#db-alerts"}
  overrides:
    - alertname: MariaDBHighConnections
      receiver: {type: pagerduty, routing_key: {secret: {key: pagerduty}}}
    - metric_group: mysql_replication_lag
      receiver: {type: email, to: ["dba@example.com"], smarthost: "smtp.example.com:587", from: "alert@example.com"}
  routes:
    - match: {severity: critical}
      receiver: {type: webhook, url: https://oncall.example.com/alerts}
```

- `overrides` 的每一項只能寫 `alertname` 或 `metric_group` 其中一個。
- 先比對 `overrides` 再比對 `routes`，各自由上往下，**第一個符合的生效**，不會再送到預設收件者。比較特定的寫前面。
- 沒寫的時間與分組沿用租戶 `_routing` 的值。

## 訊息模板

Slack 與 Teams 的 `title`、`text`，以及 Email 的 `text`、`html`，可以用 [Alertmanager 的模板語法](https://prometheus.io/docs/alerting/latest/notifications/)：

```yaml
title: '{{ .Status | toUpper }}: {{ .CommonLabels.alertname }} ({{ .CommonLabels.tenant }})'
text: |-
  {{ range .Alerts -}}
  {{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }} {{ .Labels.severity }}: {{ or .Annotations.summary_zh .Annotations.summary }}
  {{ or .Annotations.description_zh .Annotations.description }}
  {{ end }}
```

兩個叢集同時觸發時會送出：

```text
FIRING: MariaDBHighConnections (t1)
[east] FIRING warning: MariaDB high connections on t1
91% of max_connections
[west] FIRING warning: MariaDB high connections on t1
82% of max_connections
```

- 一則通知可能裝好幾條告警，所以要用 `{{ range .Alerts }}` 逐條列出。`.CommonAnnotations` 只有每條都相同的值，內容不同時會印出空白。
- Slack 沒寫 `text` 時只有標題，建議一定要寫。
- Email 只寫 `text` 時，仍會附上內建的 HTML 版，多數郵件軟體顯示的是那一份。要完全控制就寫 `html`。

## 平台強制通知

平台團隊可以要求某些告警一定要送一份到指定位置，租戶關不掉，也不影響租戶自己的通知。

⛔ 租戶的自訂告警（`_custom_alerts`）**不會**進到強制通知，只送給租戶自己。租戶沒設 `_routing` 時，沒有人會收到它們。

寫在 `conf.d/` 根目錄的 `_defaults.yaml`：

```yaml
_routing_enforced:
  enabled: true
  receiver:
    type: webhook
    url: https://noc.example.com/alerts
  match:
    - 'severity="critical"'
    - 'alert_source="tenant"'
```

- `match` 必須是字串清單，全部符合才送。寫成其他形式時，這條通知**不會產生**，只印警告。省略 `match` 會收到租戶與平台的告警（自訂告警除外）。
- 一份設定只能有一條強制通知。需要第二條時，寫在你自己的 Alertmanager 設定裡，並加上 `continue: true`。
- 要收平台自己的告警，見[平台自己的告警](alerting-plane-self-liveness.md#3-接收平台的其他告警)。

想給每個租戶一條專用通道，在收件者裡寫 `{{tenant}}`：

```yaml
  receiver:
    type: slack
    api_url: {secret: {shared: noc-slack, key: url}}   # policy 的 shared_secrets 要列出 noc-slack
    channel: "#alerts-{{tenant}}"
```

它會為**每一個**租戶產生一條路由，包含沒有設定 `_routing` 的。請同時寫 `match: ['alert_source="tenant"']`，否則有幾條平台告警也會進到租戶通道。

### 讓 NOC 看到不同的說明

規則包的多數告警帶兩份摘要：`summary` 寫給租戶，`platform_summary` 寫給平台值班，多半附上租戶的等級（`_metadata` 的 `tier`）。強制通知的收件者改讀後者，租戶那邊不用改：

```yaml
  receiver:
    type: slack
    api_url: {secret: {shared: noc-slack, key: url}}
    channel: "#noc-alerts"
    title: '{{ .Status | toUpper }}: {{ .CommonLabels.alertname }}'
    text: |-
      {{ range .Alerts -}}
      {{ with .Labels.da_cluster }}[{{ . }}] {{ end }}{{ .Status | toUpper }} {{ .Labels.severity }}: {{ or .Annotations.platform_summary_zh .Annotations.platform_summary .Annotations.summary_zh .Annotations.summary }}
      {{ end }}
```

- 有些告警沒有 `platform_summary`（例如 `MariaDBDown`），所以用 `or` 依序取第一個有值的。
- 收件者是 webhook 時這裡不用設定，兩份摘要都在送出的 JSON 裡；由接收端照上面範本的順序取第一個有值的：`platform_summary_zh`、`platform_summary`、`summary_zh`、`summary`。
- 這些文字寫在規則包裡，要換措辭就用自己的規則，見[自訂規則治理](../custom-rule-governance.md)。

## 一個租戶跑在多個叢集

預設情況下，同一條告警在兩個叢集同時觸發時是**一則**通知，裡面有兩條告警，各自帶 `da_cluster`。要看出是哪個叢集，用[上面的模板](#訊息模板)。

要每個叢集各收一則，把 `da_cluster` 加進分組：

```yaml
_routing_defaults:
  group_by: ["alertname", "tenant", "da_cluster"]
```

改之前先知道兩件事：

1. 「租戶沒設定閾值」這類針對整個租戶的告警，會變成每台 Prometheus 各送一則。
2. 改 `group_by` 會讓當下還在響的告警全部重送一次。PagerDuty 會開新的 incident，舊的要手動關閉。

租戶的自訂告警（`_custom_alerts`）固定依租戶與告警名分組，不受這個設定影響。

## 相關

- [generate-routes 完整參數與錯誤訊息](../cli-reference.md#generate-routes)
- [路由設定的合併順序與 routing profile](../adr/104-cross-domain-routing-profiles-and-domain-policies.md)
- [告警設計入門](../alerting-design-fundamentals.md)
