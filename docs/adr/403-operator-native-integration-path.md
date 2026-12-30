---
title: "ADR-403: Operator-Native 整合路徑"
tags: [adr, architecture, operator]
audience: [platform-engineers]
lang: zh
id: ADR-403
tracking_kind: adr
status: accepted
domain: k8s
created_at: 2026-04-04
updated_at: 2026-12-29
---
# ADR-403: Operator-Native 整合路徑

> **Language / 語言：** **中文 (Current)** | [English](./403-operator-native-integration-path.en.md)

## 狀態

**Accepted**（2026-04-04）

## 決策摘要

**核心平台（threshold-exporter + Rule Pack）不分路徑；工具鏈處理兩種部署方式的差異。**

## 背景

Prometheus Operator（kube-prometheus-stack）是 Kubernetes 上部署 Prometheus 的主流方式。它用 CRD（`PrometheusRule`、`ServiceMonitor`、`AlertmanagerConfig`）取代 ConfigMap，以 label selector 載入設定。平台要讓 ConfigMap 使用者與 Operator 使用者都能用，而不改 threshold-exporter。

要處理的問題：

1. **Rule Pack 要能逐個拿掉、逐個更新，兩種掛載方式都要支援**。平台隨附多個 Rule Pack（Kubernetes、JVM、Nginx、各種資料庫等）。部署者要能拿掉不需要的 pack（例如改用自己的規則體系），各 pack 也要能各自更新；少掉一個選用的 pack 不能讓 Prometheus 起不來。ConfigMap 使用者以 projected volume（Kubernetes 把多個 ConfigMap 合併掛到同一個目錄的 volume）掛 Rule Pack；Operator 使用者需要 PrometheusRule。
2. **Operator 只載入 label 對得上的 CRD**：PrometheusRule／ServiceMonitor 的 label 要符合 Prometheus 的 `ruleSelector`／`serviceMonitorSelector`，各安裝方式不同。
3. **GitOps 要可重現的輸出**：帶 `resourceVersion`、`creationTimestamp` 這類伺服器端欄位的 YAML，會讓 ArgoCD／Flux 一直報 OutOfSync。
4. **平台路由必須排在最前面**。Watchdog 心跳要送到外部 dead-man's switch（告警管線本身死掉時，靠「心跳停了」被發現）；租戶的 custom 告警要隔離在自己的子樹，不能流進叢集的 NOC 路由。這兩件事都靠路由順序：Alertmanager 由上往下比對，先命中、又沒有 `continue: true` 的路由就收走告警。

第 4 點是路由不產生成 `AlertmanagerConfig` 的原因。Operator 合併 `AlertmanagerConfig` 的方式（Prometheus Operator v0.95.0，`pkg/alertmanager/amcfg.go`）：

- CR 的路由一律插在全域路由**之前**，頂層路由強制 `continue: true`（比對成功後繼續往下比）；
- 預設的 `alertmanagerConfigMatcherStrategy: OnNamespace` 會在 CR 的路由與 inhibit rule 加上 `namespace="<CR 所在 namespace>"`。

所以每個租戶一份 CR 的做法下：平台路由排不到最前面；租戶路由只命中帶 `namespace="monitoring"`（CR 所在處）的告警；命中了也會因 `continue: true` 再流進全域路由，custom 隔離不成立。kube-prometheus-stack 預設還把 Watchdog 送往 `null`。

## 決策

- **Rule Pack 以 `rule-packs/rule-pack-<pack>.yaml` 為唯一來源，每個 pack 各自交付一份。** Rule Pack 是平台隨附的一組 Prometheus 規則（recording rule 與告警規則），一個檔案對應一種資料庫或用途。
  - **ConfigMap 路徑**：每個 pack 一個 ConfigMap `prometheus-rules-<pack>`（由 `make rulepack-configmaps` 從來源產生），以 projected volume 一起掛進 Prometheus 的規則目錄。選用的 pack 設 `optional: true`：它的 ConfigMap 不存在時 Pod 照常啟動，所以刪掉 ConfigMap 就是卸載這個 pack。必載的 pack（`rule-packs/pack-catalog.yaml` 標 `required: true`）不設 `optional`：少了它們，Silent Mode 與租戶 exporter 存活這類告警會無聲消失，所以 ConfigMap 不在時 Pod 起不來，而不是靜默少掉規則。
  - **Operator 路徑**：`da-tools operator-generate` 為每個 pack 產一份 PrometheusRule，另產 threshold-exporter 的 ServiceMonitor；`da-tools operator-check` 驗證它們有沒有被 Operator 載入。
  - **兩條路徑共用一個 Helm chart `rule-packs`**：`mode` 選 ConfigMap 或 PrometheusRule，仍是每個 pack 一個物件，名稱與內容和上面兩種相同。`disabledPacks` 拿掉個別 pack，列到必載的 pack 就拒絕安裝。給了租戶的 namespace，它也產生抓取租戶 exporter 的設定（ConfigMap 路徑還有抓平台元件的）。chart 裡的規則與抓取設定由 `make rulepack-configmaps` 從同一個來源寫入，不手寫。
- **Alertmanager 路由只有一個產生器：`da-tools generate-routes`。** 輸出＝合併（你自己的 Alertmanager 設定, conf.d 租戶設定目錄），順序固定是：平台路由（Watchdog 心跳、`component="custom"` 隔離子樹、合成探測、平台內部用的 sentinel 告警、遷移期間與舊規則並行的告警 `migrated-alerts-shadow`）→ 你自己的路由（原順序）→ 租戶路由。ConfigMap 路徑把結果放進 Alertmanager 的 ConfigMap（或 `--apply`）；Operator 路徑把同一份結果放進 Secret，再讓 Alertmanager CR 的 `spec.configSecret` 指向它。兩條路徑套用的是**同一份**設定檔，不是兩個各自產生、要保持一致的版本。

### 範例：Rule Pack 掛載

`k8s/03-monitoring/deployment-prometheus.yaml` 的 `rules` volume（節錄）：選用的 MariaDB pack 設了 `optional: true`，必載的 platform pack 沒有。

```yaml {.quote src="k8s/03-monitoring/deployment-prometheus.yaml"}
- name: rules
  projected:
    sources:
      - configMap:
          name: prometheus-rules-mariadb
          optional: true
          items:
            - key: mariadb-recording.yml
              path: mariadb-recording.yml
            - key: mariadb-alert.yml
              path: mariadb-alert.yml
      # ...
      - configMap:
          name: prometheus-rules-platform
          items:
            - key: platform-alert.yml
              path: platform-alert.yml
```

這個 volume 掛在 `/etc/prometheus/rules`，Prometheus 以 `rule_files: ["/etc/prometheus/rules/*.yml"]` 讀取。執行 `kubectl delete cm prometheus-rules-mariadb -n monitoring` 後，`mariadb-recording.yml` 與 `mariadb-alert.yml` 從規則目錄消失，其他 pack 照常運作；`prometheus-rules-platform` 不在時 Pod 則起不來。

Operator 路徑的同一批 pack：`da-tools operator-generate --components rules` 輸出每個 pack 一份 PrometheusRule，名稱是 `da-rule-pack-<pack>`。

檔案對應、ConfigMap 的 key 怎麼分、卸載與恢復的步驟，見 [`rule-packs/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/README.md) §交付到 Prometheus。

### 範例：Alertmanager 路由

conf.d 一個租戶、你自己的設定一條 critical 路由：

```yaml
# conf.d/team-a.yaml
tenants:
  team-a:
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/team-a"
```

```yaml
# alertmanager.yaml（你自己的設定，來源）
route:
  receiver: ops-default
  routes:
  - matchers: ['severity="critical"']
    receiver: ops-pager
receivers:
- name: ops-default
- name: ops-pager
  webhook_configs: [{url: 'https://pager.example.com/hook'}]
```

```bash
da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager.yaml -o out.yaml
# Operator 路徑：放進 configSecret（key 必須是 alertmanager.yaml）
kubectl create secret generic alertmanager-routing -n monitoring \
  --from-file=alertmanager.yaml=out.yaml --dry-run=client -o yaml | kubectl apply --server-side --force-conflicts -f -
```

`out.yaml` 的 `route.routes` 依序送往：`watchdog-heartbeat`、`custom-alerts-firehose`、`synthetic-receiver`、`sentinel-sinkhole`、`migrated-alerts-shadow`、`ops-pager`、`tenant-team-a`。用 `amtool config routes test --config.file=out.yaml` 測去向：

| 告警標籤 | 送往 |
|---|---|
| `alertname=Watchdog` | `watchdog-heartbeat` |
| `alertname=HighCPU tenant=team-a severity=warning` | `tenant-team-a` |
| `alertname=MyRule component=custom tenant=team-a severity=critical` | `tenant-team-a`（custom 子樹的租戶子路由，不經 `ops-pager`） |
| `alertname=NodeDown severity=critical` | `ops-pager` |

這份範例裡 `ops-default` 與 `watchdog-heartbeat` 都沒有接任何通知管道，`generate-routes` 會各印一行 WARN（不影響結束碼）；實際部署時要把它們接上。

kube-prometheus-stack 用 `alertmanager.alertmanagerSpec.configSecret: alertmanager-routing` 指過去；Operator 讀這個 Secret 的 `alertmanager.yaml` key。

## 後果與已知限制

- **ConfigMap 路徑的 manifest 要逐一列出每個 pack**：新增 pack 要在 projected volume 加一個來源。`check_configmap_mount_completeness.py`（pre-commit）擋下沒掛上的 rule ConfigMap、沒投影的 key、投影了不存在的 key，以及設了 `optional: true` 的必載 pack。
- **卸載作用在整個 Prometheus**：刪掉一個 pack 的 ConfigMap，所有租戶一起少掉這個 pack，不是逐租戶的開關。參考部署預設全部載入：沒部署對應 exporter 的 pack 沒有指標可算，不會觸發告警。例外是必載的 `platform` pack：它的 `ThresholdExporterAbsent`（`absent(up{job="threshold-exporter"} == 1)`）在 threshold-exporter 不在時就觸發，這是它的用途。
- **chart 不改你的 Prometheus**：ConfigMap 路徑的掛載與 `rule_files` 仍要自己加，安裝後會印出要貼的內容。租戶自訂的告警不在 chart 裡。
- **`optional` 只涵蓋「ConfigMap 不存在」**：任何一個 pack 的規則檔有語法錯誤時，Prometheus 啟動會失敗；執行中的 reload 則整批拒絕，所有 pack 都停在上一次成功載入的版本。
- **Rule Pack 改了自動生效，主設定不會**：Prometheus 本身不監看規則檔；同一個 Pod 裡的 config-reloader sidecar 監看規則目錄，內容一變就呼叫 Prometheus 的 `/-/reload`，調整 Rule Pack 不必重啟。主設定 `prometheus.yml` 以 `subPath` 掛載，Kubernetes 不會把 ConfigMap 的更新傳進以 `subPath` 掛載的檔案，改它仍要重啟 Pod。
- **租戶自訂告警的規則由部署者的 conf.d 編譯，本 repo 不出貨**：ConfigMap 路徑由 `make configmap-assemble` 產出 `prometheus-rules-custom-alerts`，參考部署已掛載（`optional: true`，還沒產出時 Prometheus 照常啟動）；Operator 路徑把 `da-tools compile-custom-alerts` 編出的規則包放進 `operator-generate` 讀的目錄，產出 PrometheusRule `da-rule-pack-custom-alerts`。
- **Operator 路徑多一步**：conf.d 改了，要重跑 `generate-routes` 並更新 Secret（GitOps 時把產出放進 pipeline）。換到的是兩條路徑同一份路由、同一組測試。
- **Alertmanager CR 若同時選取 `AlertmanagerConfig`**（設了 `alertmanagerConfigSelector`；kube-prometheus-stack 預設把 `alertmanagerConfigSelector` 與 `alertmanagerConfigNamespaceSelector` 都設成 `{}`，選取所有 namespace 的全部 AlertmanagerConfig），那些 CR 的路由仍會被插在 configSecret 的路由之前。平台自己不產 CR；帶 `app.kubernetes.io/part-of=dynamic-alerting` 的 AlertmanagerConfig 是早期 `operator-generate` 留下的，要刪掉，`operator-check` 會對它們報 WARN。別的團隊的 CR 因為 `continue: true` 攔不走告警，但會多送一份；要讓平台路由之前什麼都沒有，就把 selector 設成不選任何 `AlertmanagerConfig`。
- **被拒絕的參數**：`operator-generate --components alertmanager` 與只給 `AlertmanagerConfig` 用的旗標（`--config-dir`、`--api-version`、`--receiver-template`、`--secret-name`、`--secret-key`）結束碼 2，訊息附上 `generate-routes` 與 configSecret 的做法；`migrate-to-operator` 也不產 `AlertmanagerConfig`。
- **PrometheusRule 的 label 要對上 selector**：`operator-generate` 預設帶 `release=kube-prometheus-stack`，Helm release 名稱不同時用 `--selector-label` 改；`operator-check` 會報出沒被載入的情況。
- **平台 Rule Pack 在 Operator 路徑少幾條規則**：讀取 kube-prometheus-stack 沒有的指標來源的規則（例如 `PrometheusConfigReloadFailed`）不會放進 PrometheusRule；`operator-generate` 在 stderr 逐條列出，並寫進該 PrometheusRule 的 `dynamic-alerting.io/operator-excluded-rules` annotation。
- **`--gitops`** 輸出排序過的鍵、不帶時間戳與伺服器端欄位，同一輸入產出相同 YAML；`--kustomize` 另產 `kustomization.yaml`；`drift_detect.py --mode operator` 比對叢集裡的 PrometheusRule 與本機目錄是否一致。
- **判斷叢集有沒有 Operator**：`operator-check` 的第一項檢查 `prometheusrules.monitoring.coreos.com` CRD 是否已安裝。
- **還沒做的**：多叢集 Federation 下以 ArgoCD ApplicationSet 部署 CRD 的自動化。

### 架構邊界

- **threshold-exporter 不 watch 任何 CRD**，只讀 `conf.d/`（SHA-256 比對內容變更後重載）。這讓 exporter 在非 Kubernetes 環境也能跑。threshold-exporter 的 Helm chart 在兩條路徑都不出貨 Rule Pack，`rules.mode` 只決定要不要為 exporter 建 ServiceMonitor（`operator` 時才建）。
- **工具只做「讀取 → 轉換 → 輸出」**。`operator-generate` 讀 `rule-packs/`，產出 CRD YAML；不連叢集、不 `kubectl apply`。`generate-routes` 的 `--apply` 是它唯一會改叢集的模式，屬於 ConfigMap 路徑。
- 新增 Operator 相關工具前，問三件事：會不會改 threshold-exporter 的輸入介面？會不會要 exporter 連 Kubernetes API？是不是只是讀取、轉換、輸出？前兩個是「是」就不做；第三個是「是」才屬於工具鏈。
- **CRD 原生的自助介面不另立 operator。** `da_assembler`（把 `ThresholdConfig` CR 渲染成 conf.d 檔案的程式）不列為部署路徑，只留本機除錯用，因為它繞過 CI：CR 宣告的告警會送出指標，CI 卻沒有編譯對應的規則。它只做一次性渲染：`--render-cr` 渲染一個 CR 檔（`make assembler-render`），`--once` 列出叢集裡的 CR、各渲染一次後結束（用 `--kubeconfig` 或預設 kubeconfig 的身分；在 pod 內執行時用該 pod 的身分）；沒有監聽模式，也不刪已從叢集消失之 CR 的檔——那些檔要手動移除。`ThresholdConfig` CRD 不在 Helm chart 裡，預設不安裝（要手動 `make assembler-install-crd`）；沒裝時套用 `ThresholdConfig` 會被 `kubectl apply` 當場拒絕，不會被靜默接受卻沒人處理。日後客戶明確需要 kubectl 原生介面時，做成 tenant-api 內嵌、可開關的監聽模式，沿用它既有的單一寫入機制（[ADR-304](304-tenant-api-has-exactly-one-writer.md)），不另開元件與發版線；目前沒有實作。這個監聽模式要滿足三個條件，否則 conf.d 會和叢集裡的 CR 悄悄不一致：
  - **哪些檔可以刪，由一份明確記下的擁有清單決定**（例如記在叢集裡的一個物件上），不由檔頭推定。複製了檔頭的手寫檔、單次渲染的產物、另一個 namespace 同名 CR 的檔，看起來都和自己寫的一樣；只靠檔頭判斷會誤刪它們。kubectl 的 ApplySet 就是為此改成明確的清單。
  - **定期重新對帳**：每隔一段時間列出全部 CR、把 conf.d 整個對一次，而不只回應事件。只回應事件時，停機期間刪掉的 CR、因 conf.d 當時被拒寫而略過的事件，都不會再被處理。
  - **watch 收到 410 Gone（記住的 resourceVersion 已過期）時清掉它、重新 list**。410 可能出現在開 watch 的回應，也可能是串流裡的一個 ERROR 事件，兩種都要處理；拿過期的 resourceVersion 重連只會一直失敗。

## 考慮過的替代方案

- **所有 Rule Pack 放進單一 ConfigMap**：設定簡單，但無法只拿掉其中一個，各 pack 的更新週期不同也很難一起管理版本。不採用。
- **自訂 controller 在執行時注入規則**：可以在執行時調整 Rule Pack 組合，但要引入並維護一個自訂 controller，複雜度高。不採用。
- **每個 Rule Pack 一個 Helm subchart**：每個 pack 可以各自安裝，但 Helm release 會變得零碎，chart 之間的依賴也難管理。不採用。
- **把 Rule Pack 併進 threshold-exporter 的 chart**：少裝一個 chart，但規則的 ConfigMap 必須和 Prometheus 在同一個 namespace，exporter 不必；兩者綁在一起就只能一起搬、一起升級。不採用。
- **把 threshold-exporter 改成 Kubernetes Operator**（監聽 `DynamicAlertTenant` CRD）：核心要引入 controller 與 CRD，複雜度大增，也綁死 Kubernetes；現有的檔案熱重載已驗證可用。不採用。
- **只寫文件、不做工具**：使用者回報手工把每個 Rule Pack 轉成 PrometheusRule 費時易錯，GitOps 也需要可重現的輸出。不採用。
- **Operator 路徑每個租戶產一份 `AlertmanagerConfig`**：因上方「背景」第 4 點的合併方式，平台路由排不到最前面、租戶路由受 namespace matcher 限制、custom 告警會流進全域路由。改為 configSecret。
- **一份平台專用的 `AlertmanagerConfig` 放平台路由**：CR 一樣被強制 `continue: true` 並加上 namespace matcher，Watchdog 與 sentinel 告警的 namespace 不一定是 CR 所在處，排序也無法保證在別的 CR 之前。不採用。
- **文件化 `alertmanagerConfigMatcherStrategy: None` 繼續用 per-tenant CR**：解決 namespace matcher，但 `continue: true` 與排序問題仍在；而且要維護第二個路由產生器，與 `generate-routes` 保持一致。不採用。

## 相關

| 文件 | 關係 |
|-----|------|
| [ADR-103](103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) | severity 去重的 inhibit rule，由 `generate-routes` 產生 |
| [ADR-401](401-multi-cluster-deployment.md) | Federation 場景的 CRD 部署要考慮 edge／central 分層 |
| [ADR-104](104-cross-domain-routing-profiles-and-domain-policies.md) | 路由 profile，由 `generate-routes` 展開 |
| [Rule Packs](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/README.md) | Rule Pack 清單、ConfigMap 的檔案對應、卸載與恢復步驟 |
| [Prometheus Operator 整合](../integration/prometheus-operator-integration.md) | 操作步驟：selector、規則、configSecret、GitOps |
| [CLI 參考 §generate-routes](../cli-reference.md#generate-routes) | 合併規則與結束碼 |
| [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack) | 上游 Helm chart |
| [Prometheus Operator API](https://prometheus-operator.dev/docs/api-reference/api/) | CRD API 文件 |
| [Kubernetes Projected Volume](https://kubernetes.io/docs/concepts/storage/projected-volumes/) | projected volume 與 `optional` 的上游說明 |
