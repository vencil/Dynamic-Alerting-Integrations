---
title: "Prometheus Operator 整合"
tags: [operator, integration, kube-prometheus-stack]
audience: [platform-engineer]
lang: zh
---
# Prometheus Operator 整合

> **Language / 語言：** **中文 (Current)** | [English](./prometheus-operator-integration.en.md)

給用 Prometheus Operator（多半是 kube-prometheus-stack）的平台工程師。照順序做完五步，Prometheus 會抓到租戶指標、載入規則，Alertmanager 會照租戶設定送通知。

還沒決定用 ConfigMap 還是 Operator，先看[部署決策](../getting-started/decision-matrix.md)。

| 要交給 Operator 的東西 | 由誰產生 | 形式 |
|---|---|---|
| 抓取設定 | threshold-exporter chart ＋你自己寫的一份 | `ServiceMonitor` |
| 規則包 | `da-tools operator-generate` | `PrometheusRule` |
| 告警路由 | `da-tools generate-routes` | 一個 Secret，由 Alertmanager CR 的 `spec.configSecret` 載入 |

路由不用 `AlertmanagerConfig`，原因見 [ADR-403](../adr/403-operator-native-integration-path.md)。

## 開始前

- Prometheus ≥ 2.42，Prometheus Operator ≥ 0.66.0。`helm upgrade` 不會更新 CRD，從舊版升上來的要[另外更新](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack#upgrading-chart)。下面兩個 CRD 都要查得到：

  ```bash
  kubectl get crd prometheusrules.monitoring.coreos.com servicemonitors.monitoring.coreos.com
  ```

- 手上有 `da-tools`，以及與它同版本的 [`rule-packs/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/rule-packs) 目錄。
- 已寫好租戶設定目錄 `conf.d/`，見[平台工程師入門](../getting-started/for-platform-engineers.md)。

範例都假設東西裝在 `monitoring` namespace、Helm release 叫 `kube-prometheus-stack`。

## 1. 設定 Prometheus

在 kube-prometheus-stack 的 values 加上：

```yaml
prometheus:
  prometheusSpec:
    externalLabels:
      da_cluster: cluster-a                  # 這個叢集的 ID；單一叢集也要設
    ruleSelectorNilUsesHelmValues: false     # 收下所有 PrometheusRule
    ruleSelector: {}
    serviceMonitorSelectorNilUsesHelmValues: false
    serviceMonitorSelector: {}
    probeSelectorNilUsesHelmValues: false    # 做端點探測才需要
    probeSelector: {}
```

- `da_cluster` 讓告警分得出來自哪個叢集。自己管理 Prometheus CR 時，寫在 `spec.externalLabels`。
- 不想放寬 selector 也可以，改讓產生的物件帶上它要的 label，見[規則沒有載入](#規則沒有載入)。

## 2. 抓取指標

### threshold-exporter

安裝 chart 時設 `rules.mode: operator`，chart 會一併建立 ServiceMonitor：

```yaml
rules:
  mode: operator
  operator:
    serviceMonitor:
      labels:
        release: kube-prometheus-stack       # 改成你的 Helm release 名稱
```

租戶設定（`conf.d/`）一樣放在 ConfigMap，見 [GitOps 部署](gitops-deployment.md#不用-init自己切設定)。⚠️ 那一頁產生的規則與路由 ConfigMap，Operator 不會讀；規則與路由請照下面的第 3、4 步。

### 租戶的資料庫 exporter

一個 namespace 一個租戶時，第 3 步的 chart 會產生這一份，可以跳過。其他情況自己寫：`namespaceSelector` 填租戶的 namespace，`selector` 填 exporter Service 上的 label，`port` 填 Service 上的 port 名稱：

```yaml
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: tenant-exporters
  namespace: monitoring
  labels:
    release: kube-prometheus-stack
spec:
  namespaceSelector:
    matchNames:
      - db-a
      - db-b
  selector:
    matchLabels:
      prometheus.io/scrape: "true"        # 要是 label，不是 annotation；對不上時不會報錯
  endpoints:
    - port: metrics
      interval: 10s
      relabelings:
        # namespace 名稱就是租戶名稱
        - sourceLabels: [__meta_kubernetes_namespace]
          targetLabel: tenant
        # ⛔ 規則只認這個 job 名稱；少了它，正常的租戶會被當成失聯
        - targetLabel: job
          replacement: tenant-exporters
      metricRelabelings:
        # ⛔ 照抄：丟掉與平台同名的指標
        - sourceLabels: [__name__]
          action: drop
          regex: "(custom|namespace_job|namespace_pod|rule_pack_kubernetes|tenant|tenant_consumergroup|tenant_consumergroup_topic|tenant_instance|tenant_version):.*|(alertmanager_|container_|da_|federation_revocation_|kube_|kubelet_|prometheus_|tenant_api_|vector_).*|custom_recipe_info|federation_gateway_revocation_load_errors|federation_gateway_revoked_set_missing|federation_gateway_revoked_set_reload_rejected|rule_pack_builtin_defaults_info|tenant_expected_exporter|tenant_federation_requests_total|tenant_log_query_requests_total|tenant_metadata_info|threshold_exporter_config_info|up|user_severity_dedup|user_silent_mode|user_slo_objective|user_state_filter|user_threshold|user_threshold_unset"
```

每個抓租戶 exporter 的 ServiceMonitor 或 PodMonitor 都要有這段 `metricRelabelings`。少了它，一個租戶送出的重複指標就可能讓某條告警對所有租戶都不響。

### 平台元件

平台自己的告警要讀這些元件的指標。有裝的 chart 就打開它的 ServiceMonitor（預設關閉）：

| Chart | 打開的 values | 放行 Prometheus 的 values |
|---|---|---|
| `threshold-exporter` | `rules.mode: operator` | 預設不限來源 |
| `tenant-api` | `serviceMonitor.enabled: true` | `networkPolicy.prometheusNamespace`、`networkPolicy.internalPortAllow.prometheusOperator` |
| `vector` | `serviceMonitor.enabled: true` | `networkPolicy.scrapeNamespaceLabel` |
| `federation-gateway` | `serviceMonitor.enabled: true`（要開 `auditLog.enabled`，預設開） | `networkPolicy.scrapeNamespaceLabel` |
| `federation-reconciler` | `serviceMonitor.enabled: true` | `networkPolicy.scrapeNamespaceLabel` |

- 這些 chart 的 NetworkPolicy 預設只放行 `monitoring` namespace 的 Prometheus。你的 Prometheus 在別處，就要改右欄的值。
- ServiceMonitor 預設帶 `release: kube-prometheus-stack`，其他名稱用 `serviceMonitor.labels` 改。
- ⚠️ 裝了 federation 卻沒打開它們的 ServiceMonitor，會收到 `FederationRevocationReconcileStale` 與 `FederationAuditPipelineSilent`。那是正確的訊號，打開即可。

### 端點探測（選用）

用 blackbox_exporter 探測租戶的網址時，每個租戶建一個 `Probe`。模組與門檻的設定見 [BYO Prometheus 的端點探測](infrastructure-and-endpoint-alerts.md#端點探測)。

```yaml
apiVersion: monitoring.coreos.com/v1
kind: Probe
metadata:
  name: tenant-probes-db-a
  namespace: monitoring
  labels:
    release: kube-prometheus-stack
spec:
  jobName: tenant-exporters           # ⛔ 規則只認這個 job 名稱
  module: http_2xx
  interval: 30s
  prober:
    url: blackbox-exporter.monitoring:9115
  targets:
    staticConfig:
      static: ["https://shop.example.com/healthz"]
      labels:
        tenant: db-a
```

## 3. 載入規則

**平台的規則包**用 chart 安裝，每個規則包是一個 `PrometheusRule`：

```bash
helm install rule-packs oci://ghcr.io/vencil/charts/rule-packs --version 0.0.0-dev -n monitoring \
  --set mode=operator --set 'scrape.tenantNamespaces={db-a,db-b}'
```

- `scrape.tenantNamespaces` 會一併產生第 2 步的租戶 ServiceMonitor。你已經自己寫了，就不要帶。exporter 的 Service 要有 label `prometheus.io/scrape: "true"`，port 要叫 `metrics`；不同時改 `scrape.serviceMonitor`；`matchLabels` 會和預設的 label 合併，要換掉預設的，另加 `--set 'scrape.serviceMonitor.matchLabels.prometheus\.io/scrape=null'`。
- 你的 kube-prometheus-stack release 不叫 `kube-prometheus-stack` 時，加 `--set operator.labels.release=<名稱>`。
- `--version` 填 [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 上比 v2.9.0 新的版號，更早的版本沒有這個 chart。也可以 clone 這個 repo，改用 `./helm/rule-packs`、不帶 `--version`。
- 以前用 `kubectl apply` 套用過 `operator-generate` 的輸出，加 `--take-ownership`（Helm 3.17 以上）交給 chart 管。

**租戶自訂的告警**（`_custom_alerts`）另外編譯：

```bash
da-tools compile-custom-alerts --config-dir conf.d \
  --out custom-rules/rule-pack-custom-alerts.yaml
da-tools operator-generate --components rules --gitops \
  --rule-packs-dir custom-rules/ --output-dir deploy/custom-rules/
kubectl apply -f deploy/custom-rules/
```

⛔ 少了這一段，自訂告警不會響，也沒有任何錯誤；租戶改了自訂告警就要重跑。刪掉最後一筆自訂告警時，第一條會拒絕清空、結束碼 1，舊規則繼續生效；確認是刻意移除，再加 `--allow-empty` 重跑。release 名稱不同時，`operator-generate` 也要加 `--selector-label release=<名稱>`。

不想用 chart，見[放進 Argo CD 或 Flux](#放進-argo-cd-或-flux)：那裡由 `operator-generate` 產生全部規則包。兩種擇一，不要都用。

平台規則包 `da-rule-pack-platform` 會少掉 Operator 環境用不到的規則：

<!-- operator-excluded-rules:begin -->
| 沒有輸出的告警 | 原因 |
|---|---|
| `PrometheusConfigReloadFailed` | kube-prometheus-stack 自帶的 `PrometheusBadConfig` 涵蓋同一件事 |
<!-- operator-excluded-rules:end -->

⚠️ `ConfigReloaderHighRestarts`、`ConfigReloaderNotStarting` 只看名為 `monitoring` 的 namespace。`CronJobLastRunFailed` 看 `monitoring` 裡的全部 CronJob，以及本專案 chart 附的 CronJob（不論裝在哪個 namespace）。

## 4. 設定告警路由

### 準備你自己的 Alertmanager 設定

把你原本的設定存成 `alertmanager.base.yaml` 並納入版本控制。用 kube-prometheus-stack 的話，就是 values 裡 `alertmanager.config` 那一段。

- 它必須是完整的設定，至少有 `route.receiver` 與對應的 receiver。
- ⛔ 不要拿 `alertmanager-<CR 名稱>-generated` 這個 Secret 的內容來用，那是 Operator 的輸出。
- 有用自訂模板（`templateFiles`）的話，把每個 `.tmpl` 存成檔，下一步一起放進 Secret。
- 要把 `Watchdog` 心跳接到外部監測，就在這裡定義名為 `watchdog-heartbeat` 的 receiver，見[平台自己的告警](alerting-plane-self-liveness.md)。平台的心跳路由排在最前面，kube-prometheus-stack 把 `Watchdog` 送往 `null` 的那條不會再收到它。

### 產生並寫入 Secret

```bash
da-tools generate-routes --config-dir conf.d --validate --strict

da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager.base.yaml -o alertmanager.yaml \
  --secret-mounts-out secret-mounts.json

kubectl create secret generic da-alertmanager-config -n monitoring \
  --from-file=alertmanager.yaml --dry-run=client -o yaml \
  | kubectl apply --server-side --force-conflicts -f -
```

- 有自訂模板就多加 `--from-file=<檔名>.tmpl`，每個檔一個。它們會掛在 `/etc/alertmanager/config/`。
- 產生時印出的 `WARN` 要逐條處理，那是可能漏送或誤靜音的設定。
- `conf.d` 改了就用**同一份** `alertmanager.base.yaml` 重跑，不要拿上次的輸出當輸入。
- ⛔ Secret 裡的 key 必須叫 `alertmanager.yaml`。名稱或 key 不對時 Operator 不會報錯，而是換上一份空的設定，**所有通知都會被丟掉**。

### 讓 Alertmanager 使用它

```yaml
alertmanager:
  alertmanagerSpec:
    useExistingSecret: true           # chart 不再讀 alertmanager.config 與 templateFiles
    configSecret: da-alertmanager-config
    minReadySeconds: 120              # 重啟後先等 2 分鐘再送通知，原因見下方
    secrets:                          # secret-mounts.json 裡每個 mounts[].name
      - da-db-a
```

⛔ 先確認 `secrets` 列的每個 Secret 都存在（`kubectl get secret -n monitoring`）。列了不存在的，Alertmanager Pod 起不來。

`minReadySeconds` 讓靜音在 Alertmanager 重啟時也有效：少了它，重啟後靜音中的租戶會收到通知。120 秒適合 kube-prometheus-stack 預設的 30 秒評估間隔；原因、代價與其他間隔怎麼設，見 [BYO Alertmanager](byo-alertmanager-integration.md#3-部署並重新載入)。需要 Operator 0.88 與 Alertmanager 0.30 以上；較舊的 Operator（0.82 起）改在 `additionalArgs` 加 `name: dispatch.start-delay`、`value: 2m`。

自己管理 Alertmanager CR 時，把 `configSecret`、`minReadySeconds` 與 `secrets` 寫在它的 `spec`，而且不要設 `spec.alertmanagerConfiguration`，它會蓋過 `configSecret`。

`secrets` 列的是 receiver 的憑證，包含你自己設定裡用到的（例如 `watchdog-heartbeat`），要與 Alertmanager 在同一個 namespace。漏列一個，用到它的通知就送不出去。憑證怎麼寫見 [receiver 憑證](notification-routing.md#憑證放在-secret)。路徑不用改：Operator 掛載的位置就是 `generate-routes` 的預設值。

### 其他團隊的 AlertmanagerConfig

kube-prometheus-stack 預設會收下所有 namespace 的 `AlertmanagerConfig`，並把它們的路由排在最前面。告警仍會走到平台的路由，但符合條件的告警**也會**由它們再送一份。不想要的話，讓 selector 選不到任何東西：

```yaml
alertmanager:
  alertmanagerSpec:
    alertmanagerConfigSelector:
      matchLabels:
        dynamic-alerting.io/no-alertmanagerconfig: "true"   # 沒有任何物件帶這個 label
```

## 5. 確認已生效

```bash
da-tools operator-check --namespace monitoring --secret-mounts secret-mounts.json

kubectl port-forward -n monitoring svc/prometheus-operated 9090 &
da-tools byo-check prometheus --prometheus http://localhost:9090

kubectl port-forward -n monitoring svc/alertmanager-operated 9093 &
curl -s localhost:9093/api/v2/status | jq -r '.config.original' | grep -A40 '^route:'
```

- `operator-check` 看物件在不在、Secret 有沒有掛上。它看不出 selector 對不上。放進 CI 要加 `--ci`，失敗時結束碼才會非零。
- `byo-check` 看 Prometheus 實際載入的設定、指標與規則。
- 最後一條看 Alertmanager 實際使用的設定，`route.routes` 開頭應是平台的路由。

## 放進 Argo CD 或 Flux

把產生的檔案放在同一個目錄 `deploy/`，規則與 Secret 才會一起同步：

```text
monitoring-config/
├── conf.d/                              # 租戶設定
├── rule-packs/
├── alertmanager/alertmanager.base.yaml  # 你自己的 Alertmanager 設定
└── deploy/                              # Argo CD／Flux 只同步這裡
    ├── rules/                           # operator-generate 的輸出
    └── secrets/                         # 加密後的 Secret
        ├── da-alertmanager-config.yaml
        └── da-db-a.yaml
```

⛔ `alertmanager.yaml` 可能含明文憑證，不要直接進 Git。用 [Sealed Secrets](https://github.com/bitnami-labs/sealed-secrets) 加密，或用 [External Secrets Operator](https://external-secrets.io/) 從外部取得。

CI 在 `conf.d/`、`rule-packs/` 或 `alertmanager/` 改動時重新產生。以 Sealed Secrets 為例：

```bash
da-tools generate-routes --config-dir conf.d --validate --strict
da-tools compile-custom-alerts --config-dir conf.d \
  --out rule-packs/rule-pack-custom-alerts.yaml
da-tools operator-generate --components rules --gitops \
  --rule-packs-dir rule-packs/ --output-dir deploy/rules/
da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager/alertmanager.base.yaml -o alertmanager.yaml \
  --secret-mounts-out secret-mounts.json
kubectl create secret generic da-alertmanager-config -n monitoring \
  --from-file=alertmanager.yaml --dry-run=client -o yaml \
  | kubeseal --cert sealed-secrets.pem --format yaml > deploy/secrets/da-alertmanager-config.yaml
rm alertmanager.yaml
```

- 有自訂模板就在 `kubectl create secret` 多加 `--from-file=<檔名>.tmpl`，每個檔一個，與第 4 步相同。少了它，用到模板的通知會送不出去。
- 第一行不能省：它會擋下寫成明文的憑證。
- `secret-mounts.json` 的清單變了，就要同步改 `alertmanagerSpec.secrets`，否則新的 receiver 送不出通知。
- 前面若已手動建過同名的 Secret，先執行下面這行交給 Sealed Secrets 管理，否則之後的更新不會生效。每個手動建過的 Secret 都要做：

  ```bash
  kubectl annotate secret da-alertmanager-config -n monitoring sealedsecrets.bitnami.com/managed=true
  ```

執行環境要裝 `kubectl` 與 `kubeseal`；要讓 CI 自動 commit，還得給它寫入 repo 的權限。

**Argo CD**

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dynamic-alerting-operator
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/your-org/monitoring-config
    targetRevision: main
    path: deploy
    directory:
      recurse: true               # 少了這行，子目錄不會同步
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```

**Flux**

```yaml
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: dynamic-alerting-operator
  namespace: flux-system
spec:
  targetNamespace: monitoring
  sourceRef:
    kind: GitRepository
    name: monitoring-config
  path: ./deploy
  prune: true
  interval: 5m
```

## 從 ConfigMap 模式搬過來

1. 照上面的步驟 1–3 準備好，先不要改路由。確認新的 Prometheus 載入規則、沒有評估錯誤。
2. 取出原本的 Alertmanager 設定當來源：

   ```bash
   kubectl get configmap alertmanager-config -n monitoring \
     -o jsonpath='{.data.alertmanager\.base\.yml}' > alertmanager.base.yaml
   ```

   檔案是空的，就把指令裡的 `alertmanager\.base\.yml` 換成 `alertmanager\.yml` 再取一次。第一行若是 `# GENERATED by`，那是產物，改用你 Git 裡的原稿。kube-prometheus-stack 的 `alertmanager.config` 若已有你自己的 receiver 或路由，也要合併進來。

3. 選一個維護時段做步驟 4，再用步驟 5 的最後一條指令，確認 Alertmanager 已經換成新的路由。
4. 確認後才讓舊的 Prometheus 停止送告警：從舊的 `prometheus.yml` 移除 `alerting:` 區塊，再重新載入。⛔ 順序不能反，新路由還沒生效就停掉舊的，這段期間的告警沒有人收到。先不要刪除舊的 Prometheus。

   ⚠️ 兩邊同時送的期間，同一件事可能收到兩份通知。

5. 觀察幾天沒問題，再刪除舊的規則 ConfigMap。

[`da-tools migrate-to-operator`](../cli-reference.md#migrate-to-operator) 可以把你自己寫的規則 ConfigMap 轉成 `PrometheusRule`，並附一份檢核清單。

### 退回 ConfigMap 模式

1. 從 Git 重新套用舊的規則 ConfigMap 與 Alertmanager 設定。
2. 把 chart 的 `rules.mode` 改回 `configmap`，並讓舊的 Prometheus 恢復送告警。
3. 還原 Alertmanager CR 的 `configSecret`，再刪除新的規則：用 chart 裝的執行 `helm uninstall rule-packs -n monitoring`，自訂告警執行 `kubectl delete -f deploy/custom-rules/`；全部由 `operator-generate` 產生的執行 `kubectl delete -f deploy/rules/`。用 Argo CD 或 Flux 時，改成從 Git 移除 `deploy/rules/`，直接刪會被同步回來。

⚠️ 不要用 `kubectl get -o yaml` 的輸出當備份：裡面帶著 `resourceVersion`，物件刪掉後就套用不回去。

### 清掉舊版留下的 AlertmanagerConfig

舊版 da-tools 會替每個租戶產生 `AlertmanagerConfig`。先做完步驟 4，再刪除它們；順序反過來會有一段時間沒有租戶路由。

```bash
kubectl delete alertmanagerconfig -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting
```

## 疑難排解

### 規則沒有載入

比對 Prometheus 要的 label 與物件上的 label：

```bash
kubectl get prometheus -n monitoring -o jsonpath='{.items[0].spec.ruleSelector}'
kubectl get prometheusrule -n monitoring --show-labels
```

產生的物件預設帶 `release: kube-prometheus-stack` 與 `prometheus: kube-prometheus`。對不上就用 `--selector-label` 重新產生。ServiceMonitor 沒被選到時，同樣比對 `serviceMonitorSelector`。

### 抓不到其他 namespace 的指標

Prometheus 的 ServiceAccount 要有讀取那些 namespace 的權限，chart 的 NetworkPolicy 也要放行（見[平台元件](#平台元件)）。

### 通知全部不見

```bash
kubectl get alertmanager -n monitoring -o jsonpath='{.items[0].spec.configSecret}'
kubectl get secret da-alertmanager-config -n monitoring -o jsonpath='{.data}' | jq 'keys'
```

第一條要印出 `da-alertmanager-config`，第二條要有 `alertmanager.yaml`。

### generate-routes 拒收來源設定

結束碼 1 表示 `alertmanager.base.yaml` 是先前的輸出，或裡面有 `tenant-*`、`platform-enforced*` 這類平台產生的 receiver。改用你自己原本的設定，刪掉貼進去的部分。結束碼 2 表示檔案是空的，或不是完整的 Alertmanager 設定。

### AlertmanagerNotificationsFailing

某一種通知（例如 Slack 或 email）15 分鐘內失敗超過 1%。

1. 看 Alertmanager 的 log，失敗的那一行會寫出 receiver 名稱與原因：

   ```bash
   kubectl logs -n monitoring -l app.kubernetes.io/name=alertmanager -c alertmanager --tail=200
   ```

   不是用 Prometheus Operator 部署的，label 改成 `app=alertmanager`。

2. 依原因處理：

   | log 寫的原因 | 處理 |
   |---|---|
   | 讀不到 `/etc/alertmanager/secrets/…` | 憑證沒有掛上。把那個 Secret 加進 Alertmanager CR 的 `spec.secrets`，並確認它存在、裡面有那個 key |
   | 401、403 | 憑證失效或權限不足，換新的憑證 |
   | 連不上或逾時 | 對方服務異常，或出站流量被擋 |

3. 用 Prometheus Operator 時，再跑一次 `da-tools operator-check --namespace monitoring --secret-mounts secret-mounts.json`，它會列出漏掛的 Secret。

⚠️ 這條告警把同一種通知的所有租戶合在一起算。租戶很多時，單一租戶失敗可能不到 1% 而不響，要靠 log 確認。Webhook 失敗由另一條 `AlertmanagerWebhookNotificationsFailing` 負責。

## 相關文件

- [ADR-403：Operator 整合方式](../adr/403-operator-native-integration-path.md)：為什麼這樣設計
- [`operator-generate`](../cli-reference.md#operator-generate)、[`generate-routes`](../cli-reference.md#generate-routes)、[`operator-check`](../cli-reference.md#operator-check)：所有選項與結束碼
