---
title: "接上你自己的 Alertmanager"
tags: [integration, alertmanager]
audience: [platform-engineer, sre]
lang: zh
---
# 接上你自己的 Alertmanager

> **Language / 語言：** **中文 (Current)** | [English](./byo-alertmanager-integration.en.md)

你已經有一套 Alertmanager，想讓平台的告警經由它通知各租戶。做完這頁，租戶在 `conf.d/` 寫的通知設定會合併進你的 `alertmanager.yml`，你原本的路由與收件者都保留。

- 用 Prometheus Operator 管理 Alertmanager：改看 [Prometheus Operator 整合](prometheus-operator-integration.md#4-設定告警路由)。
- 還沒接 Prometheus：先做 [BYO Prometheus](byo-prometheus-integration.md)。
- 想知道租戶的通知設定怎麼寫：看[通知路由與收件者](notification-routing.md)。

## 運作方式

```mermaid
graph LR
    BASE["你的設定<br/>alertmanager.base.yml"] --> GEN["da-tools<br/>generate-routes"]
    CONF["租戶設定<br/>conf.d/"] --> GEN
    GEN --> OUT["合併後的<br/>alertmanager.yml"] --> AM["Alertmanager"]
```

`alertmanager.base.yml` 是你維護的來源，`alertmanager.yml` 是產物。要改設定就改來源或 `conf.d/`，再重新產生；不要改產物，也不要拿產物當來源。

## 1. 準備你的設定

把現有設定另存成 `alertmanager.base.yml`：

```bash
cp /etc/alertmanager/alertmanager.yml alertmanager.base.yml
```

它必須是一份完整的設定，至少要有 `route:` 與它用到的 `receivers:`。

**先把憑證移走，再放進 Git。** 產生器不會擋你自己設定裡的明文憑證，會原樣寫進產物。

- 把 `api_url`、`auth_password` 這類欄位改成讀檔的寫法（`api_url_file`、`auth_password_file`），檔案由 Secret 掛載。
- `global:` 不能放 `smtp_auth_*`，也不能在 `http_config` 放憑證，否則整份會被拒收：租戶的收件者會沿用它們，把你的憑證送到租戶指定的位址。請改寫到你自己的各個收件者。

接著補上兩樣東西。

**心跳的收件者**。平台有一條永遠在響的 `Watchdog` 告警，用來發現監控本身掛掉。定義名為 `watchdog-heartbeat` 的收件者，把它送到平台外部的監測服務，做法見[平台自己的告警](alerting-plane-self-liveness.md#1-設定外部心跳)。

**靜音模式的抑制規則**。租戶的靜音模式靠下面三條規則攔住通知，產生器不會替你加。缺了它們，租戶開了靜音還是會收到通知：

```yaml
inhibit_rules:
  - source_matchers: ['alertname="TenantSilentWarning"', 'tenant=~".+"', 'da_migrated=""']
    target_matchers: ['severity="warning"', 'tenant=~".+"', 'alert_source!="platform"']
    equal: ["tenant"]
  - source_matchers: ['alertname="TenantSilentCritical"', 'tenant=~".+"', 'da_migrated=""']
    target_matchers: ['severity="critical"', 'tenant=~".+"', 'alert_source!="platform"']
    equal: ["tenant"]
  - source_matchers: ['alertname="CustomRecipeSilent"', 'tenant=~".+"', 'name=~".+"', 'da_migrated=""']
    target_matchers: ['component="custom"', 'tenant=~".+"', 'name=~".+"', 'alert_source!="platform"']
    equal: ["tenant", "name"]
```

你自己寫的抑制規則也一樣：來源條件要求有 `tenant` 的，目標一定要排除平台告警（寫 `alert_source!="platform"`），否則產生器會拒收整份設定。租戶的告警不能讓平台自己的告警消音。

平台告警與租戶告警的「critical 響了就不再送同一件事的 warning」由產生器負責，不要自己寫。你原本就有、來源是任何告警的通用規則，要限定在你自己的告警：在 `target_matchers` 加上 `alert_source=""`。沒加的話，一個租戶的 critical 會讓平台與別的租戶的 warning 都不通知；產生器會警告，加了 `--strict` 就拒收：

```yaml
  - source_matchers: ['severity="critical"', 'da_migrated=""']
    target_matchers: ['severity="warning"', 'cluster=~".+"', 'alert_source=""']
    equal: ["cluster"]
```

來源用 `alertname` 指定告警的規則（例如 `NodeDown`），在目標排除平台告警（`alert_source!="platform"`）即可，沒寫只會警告。完整的判斷規則見 [ADR-103](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md#嚴重度去重)。

## 2. 產生合併後的設定

先檢查租戶設定，再產生：

```bash
da-tools generate-routes --config-dir conf.d --validate --strict

da-tools generate-routes --config-dir conf.d --output-alertmanager --strict \
  --base-config alertmanager.base.yml -o alertmanager.yml \
  --secret-mounts-out secret-mounts.json
```

- ⛔ 第一條沒過就不要跑第二條。租戶的收件者寫錯時，第二條只會略過那個租戶。
- 限制 webhook 網域或使用共用 Secret 時，兩條指令都加 `--policy <policy 檔>`。
- 印出的 `WARN` 要逐條處理，那是可能漏送或誤靜音的設定。
- 只想預覽就把 `-o` 換成 `--dry-run`，並拿掉 `--secret-mounts-out`。

依部署方式選輸出模式：

| 你的 Alertmanager | 模式 | 說明 |
|---|---|---|
| 不在 Kubernetes，或設定檔由別的工具部署 | `--output-alertmanager` | 產出 `alertmanager.yml` |
| 在 Kubernetes，設定走 Git | `--output-configmap` | 產出 ConfigMap，流程見[用 Git 管理設定](gitops-deployment.md) |
| 在 Kubernetes，要立刻生效 | `--apply` | 直接改叢集上的 ConfigMap 並重新載入 |

`--apply` 不讀 `--base-config`。它把來源存在 ConfigMap 的 `alertmanager.base.yml` 裡，第一次執行時採用叢集上現有的 `alertmanager.yml`。使用時注意：

- 它會停下來等你確認，自動化時加 `--yes`。
- ConfigMap 不是 `monitoring` 裡的 `alertmanager-config` 時，加 `--namespace` 與 `--configmap`。
- 它透過 `alertmanager.<namespace>.svc.cluster.local:9093` 重新載入。連不到時結束碼是 2，但 ConfigMap **已經改了**，要自己重新載入。

合併後的路由順序是：平台路由 → 你的路由 → 租戶路由。所以你的路由如果攔下租戶告警又沒寫 `continue: true`，租戶就收不到。完整的合併規則見 [CLI 參考](../cli-reference.md#generate-routes)。

## 3. 部署並重新載入

1. 收件者的憑證放在 Kubernetes Secret 時，先照 `secret-mounts.json` 把每個 Secret 掛到 Alertmanager 的 `/etc/alertmanager/secrets/<Secret 名稱>/`，寫法見[憑證的設定步驟](notification-routing.md#設定步驟)。
2. 部署 `alertmanager.yml`。
3. 重新載入：

```bash
curl -sf -X POST http://localhost:9093/-/reload && echo "reload OK"
```

⛔ Alertmanager 的 `/-/reload` 一直開著，而且沒有認證，請用 NetworkPolicy 限制誰能連到 9093。不要加 `--web.enable-lifecycle`：那是 Prometheus 的參數，Alertmanager 會因此無法啟動。

**確認記憶體上限夠用**。大量租戶同時出事時，Alertmanager 的用量會是平常的好幾倍；不夠的話它會在那時被終止，通知會晚到並重送。照租戶數設多少見[容量表](../benchmarks.md#alertmanager-記憶體)；那是平台告警的用量，你原本的告警要另外加。Alertmanager 0.35 以上請加 `--auto-gomemlimit`，較舊的版本（0.28 起）用 `--enable-feature=auto-gomemlimit`。

最後確認 Prometheus 會把告警送過來：

```yaml
# prometheus.yml
alerting:
  alertmanagers:
    - static_configs:
        - targets: ["alertmanager.monitoring.svc.cluster.local:9093"]
```

## 4. 確認已生效

```bash
da-tools byo-check alertmanager --alertmanager http://localhost:9093
```

它檢查 Alertmanager 是否就緒、租戶路由有沒有載入。最好在有告警響著的時候跑，才能用實際的告警檢查抑制規則會不會誤傷。

它**不會**發現步驟 1 的靜音規則漏了。自己查一次，三個名稱都要出現：

```bash
grep -oE 'TenantSilentWarning|TenantSilentCritical|CustomRecipeSilent' alertmanager.yml
```

再查一條告警會送到誰手上：

```bash
amtool config routes test --config.file=alertmanager.yml \
  alertname=MariaDBHighConnections tenant=db-a severity=warning alert_source=tenant
```

回 `tenant-db-a` 就對了。要連收件端一起測，用 [`da-tools test-notification`](../cli-reference.md#test-notification)。

## 出問題時

| 症狀 | 原因與處理 |
|---|---|
| 產生時說 base 看起來是本工具的輸出 | 你給的是產物。改給 `alertmanager.base.yml`；找不到來源時，從產物刪掉開頭的標記、平台與租戶的路由、`tenant-*` 與 `platform-enforced*` 收件者，以及 severity dedup 的抑制規則 |
| 結束碼 1，說 `global section sets …` | 你的 `global:` 裡有憑證，見步驟 1 |
| 說 Alertmanager 的設定載入器拒收 | 加 `--show-loader-reason` 看原因。輸出可能包含設定值，不要在公開的 CI 記錄裡用 |
| 結束碼 1，說 `Platform-alert silencing invariant violated` | 訊息點名的抑制規則沒有排除平台告警。在它的 `target_matchers` 加上 `alert_source!="platform"`，見步驟 1 |
| 結束碼 1，說 `Any-alert inhibit invariant violated` | 訊息點名的抑制規則來源是任何告警。照訊息改：通常是在它的 `target_matchers` 加上 `alert_source=""`，見步驟 1 |
| 收到 `watchdog_undelivered` 警告 | 還沒設定心跳收件者，見步驟 1 |
| 租戶收不到通知 | 用步驟 4 的 `amtool` 查它落在哪個收件者。常見原因是你自己的路由先攔走，或租戶的收件者有錯被略過（跑 `--validate` 看） |
| 開了靜音還是收到通知 | 缺步驟 1 的抑制規則，或規則寫的是舊的 `alert_source=""`，要改成 `alert_source!="platform"` |
| 平台自己的告警沒有人收到 | 大部分預設不送，見[平台自己的告警](alerting-plane-self-liveness.md#3-接收平台的其他告警) |

## 相關

- [通知路由與收件者](notification-routing.md)：六種收件者、憑證、分流、強制通知
- [平台自己的告警](alerting-plane-self-liveness.md)：心跳與平台監控
- [generate-routes 完整參數](../cli-reference.md#generate-routes)
