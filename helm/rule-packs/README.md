# rule-packs chart

> English: [README.en.md](README.en.md)

把平台的告警規則裝進你自己的 Prometheus，也可以一併產生抓取租戶 exporter 的設定。它只建立設定物件，不執行任何程式。

- **接上你自己設定的 Prometheus**：[步驟](../../docs/integration/byo-prometheus-integration.md#步驟-3載入規則包)
- **用 Prometheus Operator**：[步驟](../../docs/integration/prometheus-operator-integration.md#3-載入規則)
- **全部參數**：[VALUES.md](VALUES.md)

## 安裝

```bash
helm install rule-packs oci://ghcr.io/vencil/charts/rule-packs --version 0.0.0-dev -n monitoring \
  --set 'scrape.tenantNamespaces={db-a,db-b}'
```

`--version` 填 [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 上的版號；結尾是 `-dev` 的是原始碼裡的佔位，裝不了。

⚠️ 版號要比 v2.9.0 新，更早的版本沒有這個 chart。也可以 clone 這個 repo，改用 `./helm/rule-packs`、不帶 `--version`。

## 安裝前要知道

- **裝在 Prometheus 所在的 namespace。** Pod 只能掛同一個 namespace 的 ConfigMap。
- **`mode: configmap` 不會自動生效。** 掛載與 `rule_files` 要自己加到 Prometheus；安裝後會印出要貼的內容，`helm get notes` 可以再看一次。
- **規則一載入就會送告警。** 先把[靜音規則與心跳收件者](../../docs/integration/byo-alertmanager-integration.md)準備好。
- **租戶自訂的告警不在裡面**，要從你的 conf.d 編譯，做法見上面兩份步驟。

## 最常改的參數

| 參數 | 什麼時候改 |
|---|---|
| `mode` | 用 Prometheus Operator 時設 `operator`，會建立 PrometheusRule |
| `scrape.tenantNamespaces` | 一個 namespace 一個租戶時，列出它們，chart 就產生抓取設定。只收名稱，不收 regex |
| `disabledPacks` | 要拿掉某些規則包，例如 `{oracle,db2}`。`platform`、`liveness`、`operational` 不能拿掉 |
| `operator.labels.release` | kube-prometheus-stack 的 release 不叫 `kube-prometheus-stack` 時 |
| `scrape.serviceMonitor` | Operator 模式下，exporter 的 Service 用別的 label 或 port 名稱時。`matchLabels` 會和預設的 label 合併，要拿掉預設的，把 `prometheus.io/scrape` 設成 `null` |

`configmap` 模式的抓取設定要 Prometheus 2.43 以上（`scrape_config_files`）。多個 namespace 屬於同一個租戶，或多個租戶共用 namespace 時，不要設 `scrape.tenantNamespaces`，照[其他對應方式](../../docs/integration/byo-prometheus-integration.md#其他對應方式)自己寫。

## 改由 chart 管理既有的物件

以前用 `kubectl apply` 套用過規則包，安裝會因為同名物件已存在而失敗。加 `--take-ownership`（Helm 3.17 以上），物件就交給 chart 管，內容與名稱不變。

## 修改規則

`files/` 是產生物，不要手改。改 `rule-packs/` 後執行 `make rulepack-regen`。
