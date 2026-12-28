---
title: "平台工程師指南"
tags: [getting-started, platform-setup]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---
# 平台工程師指南

> **Language / 語言：** **中文 (Current)** | [English](./for-platform-engineers.en.md)

給部署與維運這個平台的人：先試、再部署、接著是日常操作與上線前的安全檢查。

| 我想要 | 看這裡 |
|---|---|
| 先在自己電腦上看它運作 | [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)，只需要 Docker |
| 用命令列走一遍完整流程 | [動手實驗](hands-on-lab.md) |
| 部署到 Kubernetes | [部署](#部署) |
| 調整預設值、路由、Rule Pack | [常見操作](#常見操作) |
| 上線前確認安全設定 | [正式環境安全](#正式環境安全) |

## 先懂三件事

1. **threshold-exporter 把設定變成指標。** 它讀 `conf.d/` 的 YAML，輸出每個租戶的閾值。通常跑兩個副本。
2. **Rule Pack 是現成的告警規則。** 每種資料庫或服務一包，拿實際指標和租戶的閾值比較。規則數量不隨租戶增加。
3. **設定分層。** `_defaults.yaml` 是平台預設，`_profiles.yaml` 是共用範本，租戶檔只寫不一樣的地方；越靠近租戶的優先。

從設定到通知的完整過程見[一個閾值的旅程](../adr/threshold-journey.md)。

## 部署

依序做這四步：

| 步驟 | 做法 |
|---|---|
| 1. 選部署方式 | 已有 kube-prometheus-stack 就用 Operator，其他用 ConfigMap；不確定看[部署方式比較](decision-matrix.md) |
| 2. 部署設定與 threshold-exporter | [GitOps 部署](../integration/gitops-deployment.md)：`da-tools init` 產生整套檔案與 CI；只要指令看它的 [Helm 一節](../integration/gitops-deployment.md#helm) |
| 3. 接上監控 | [你自己的 Prometheus](../integration/byo-prometheus-integration.md)、[你自己的 Alertmanager](../integration/byo-alertmanager-integration.md)，或 [Prometheus Operator](../integration/prometheus-operator-integration.md) |
| 4. 部署管理畫面（選用） | [下一節](#部署-tenant-api--da-portaltenant-manager) |

> 💡 不確定要哪些 Rule Pack、需要多少資源？用 [Rule Pack Selector](../assets/jsx-loader.html?component=rule-pack-selector) 與 [Capacity Planner](../assets/jsx-loader.html?component=capacity-planner)。

沒有現成的監控、只想用本 repo 的參考部署時：

```bash
# 只套用 *.yaml；同目錄的 *.json 是 Grafana 儀表板，不是 K8s manifest
for f in k8s/03-monitoring/*.yaml; do kubectl apply -f "$f"; done
kubectl get configmap -n monitoring | grep prometheus-rules
```

### 部署 tenant-api + da-portal（Tenant Manager）

讓租戶在瀏覽器裡改自己的閾值、通知、自訂告警與維護模式，每次儲存都變成一個 PR。安裝前先看 [chart 說明的「安裝前要知道」](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.md)：目前要自行 build 三個映像，並先建好登入用的 OAuth app 與 `oauth2-proxy-secrets`。

⚠️ 下面的指令適用下一次發布的 chart；已發布的 2.9.8 沒有這些參數。發布前要從 repo 安裝並自行 build 映像，做法見 [chart 的 README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.md)。 <!-- image-caveat: v2.9.0 -->

```bash
kubectl create namespace tenant-api
kubectl label namespace tenant-api pod-security.kubernetes.io/enforce=restricted
# FORGE_TOKEN：可推分支、開 PR/MR 的 GitHub 或 GitLab token
kubectl -n tenant-api create secret generic tenant-api-vcs --from-literal=token="$FORGE_TOKEN"
helm install tenant-api oci://ghcr.io/vencil/charts/tenant-api --version 0.0.0-dev -n tenant-api --create-namespace \
  --set gitRepoUrl=https://github.com/your-org/your-config-repo.git \
  --set writeBack.mode=pr-github \
  --set writeBack.github.repo=your-org/your-config-repo \
  --set writeBack.token.secretName=tenant-api-vcs
```

打開它的 Ingress 就能從瀏覽器使用，畫面已經包在同一個 pod 裡。接著要決定：

| 要決定的事 | 看哪裡 |
|---|---|
| 誰能看、誰能改哪些租戶 | [RBAC](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md) |
| 寫入變成 PR 還是直接 commit | [寫入怎麼送出去](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md#寫入怎麼送出去)；正式環境用 PR 模式 |
| 允許的通知網域 | policy 檔放進你管理的 ConfigMap，用 `generator.policy.existingConfigMap` 指定 |
| 備份與還原 | [OPERATIONS](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#state-store-的備份與還原)。⛔ 不要用 `kubectl apply` 把備份蓋回去 |

⚠️ 放 conf.d 的 Git repo 不能用 git-lfs、git-crypt 這類 filter，tenant-api 會拒絕啟動（[原因](../api/tenant-api-hardening.md#git-設定有-drivergit_driver_configured)）。

只需要不用登入的離線工具時，改裝 `helm install da-portal oci://ghcr.io/vencil/charts/da-portal --version 0.0.0-dev -n monitoring`。

⚠️ v2.9.0 沒有發布這個 chart。下一次發布前請 clone 本 repo，改用 `./helm/da-portal`，並[自己 build 映像](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/README.md#自己-build)，推到叢集拉得到的映像庫，再用 `image.repository`、`image.tag` 指過去。repo 裡的 chart 不能配 v2.9.0 映像，nginx 會啟動失敗。 <!-- image-caveat: v2.9.0 -->

## 常見操作

### 設定平台預設值

```yaml
# conf.d/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 80   # 每個租戶都用 80，除非自己另外設
  mysql_replication_lag: 60            # 單位是秒

_routing_defaults:                     # 與 defaults: 同級，不要放進去
  receiver:
    type: slack
    api_url: {secret: {key: slack-api-url}}
    channel: "#{{tenant}}-team"        # {{tenant}} 會換成租戶名稱
  group_wait: "30s"
  repeat_interval: "4h"
```

- 沒寫的鍵用平台內建的值；沒有內建值的鍵，要等租戶自己填才會告警。
- 要全平台關掉某個閾值，把數字換成 `"disable"`；子目錄或租戶自己給了值，仍會開回來。
- ⚠️ `_routing` 不能放在 `defaults:` 底下。exporter 會丟掉整個 `defaults:`，所有平台閾值跟著消失；`validate-config` 會擋下這種寫法。

合併的完整規則見[繼承與合併規格](../design/conf-d-inheritance.md)。

### 讓多個租戶共用設定

| 要共用 | 寫在 | 租戶怎麼引用 |
|---|---|---|
| 閾值 | `_profiles.yaml` 的 `profiles:` | `_profile: <名稱>` |
| 通知方式 | `_routing_profiles.yaml` 的 `routing_profiles:` | `_routing_profile: <名稱>` |

```yaml
# conf.d/_profiles.yaml
profiles:
  standard-db:
    mysql_connection_usage_percent: "80"
    container_memory: "85"
```

租戶自己寫的鍵優先於 profile。

### 規定通知要送到哪裡

| 要做的事 | 怎麼做 |
|---|---|
| 讓 NOC 一定收到一份 | `_defaults.yaml` 的 `_routing_enforced`，見[平台強制通知](../integration/notification-routing.md#平台強制通知) |
| 禁止某些租戶用某種管道 | `_domain_policy.yaml`，範例見[動手實驗步驟 8](hands-on-lab.md#步驟-8擋下不合規的通知管道) |
| 限制 webhook 能送往哪些網域 | policy 檔的 `allowed_domains`，見[限制 webhook 網域](../integration/gitops-deployment.md#限制-webhook-網域)。沒設就是不限制 |

通知設定依序合併：`_routing_defaults` → routing profile → 租戶的 `_routing` → `_routing_enforced`。想知道某個租戶的結果從哪來，用 `da-tools explain-route --config-dir conf.d --tenant <租戶>`。

### 停用一個 Rule Pack

刪掉它的 ConfigMap 即可，見 [Rule Packs](../rule-packs/README.md)。`liveness`、`operational`、`platform` 不能停用。

### 檢查設定

| 想知道 | 指令 |
|---|---|
| 設定有沒有寫錯 | `da-tools validate-config --config-dir conf.d` |
| 路由能不能產生、有沒有違反規定 | `da-tools generate-routes --config-dir conf.d --validate --strict` |
| 這次修改影響誰 | `da-tools config-diff --old-dir conf.d.baseline --new-dir conf.d` |
| 哪些告警太吵或沒人理 | `da-tools alert-quality --prometheus http://localhost:9090` |
| 是否符合你訂的規則（`_policies`） | `da-tools evaluate-policy --config-dir conf.d` |
| 指標數量會不會觸頂 | `da-tools cardinality-forecast --prometheus http://localhost:9090` |

放進 CI 時，後三個加 `--ci`，不合格就回非零。`da-tools` 怎麼執行、每個命令的旗標見 [CLI 參考](../cli-reference.md)。

⚠️ `--strict` 要用比 v2.9.0 新的映像，v2.9.0 不認得它。 <!-- image-caveat: v2.9.0 -->

## 正式環境安全

完整的安全設定見[治理與安全](../governance-security.md)。平台工程師要自己做的有這些：

- **port-forward 只綁本機**：預設就是 `127.0.0.1`，不要加 `--address 0.0.0.0`。
- **換掉 Grafana 密碼**：repo 裡的 `secret-grafana.yaml` 只是開發用的佔位內容。

  ```bash
  kubectl create secret generic grafana-credentials \
    --from-literal=admin-user=admin \
    --from-literal=admin-password="$(openssl rand -base64 24)" \
    -n monitoring --dry-run=client -o yaml | kubectl apply -f -
  ```

- **用 NetworkPolicy 擋住 Prometheus 與 Alertmanager 的管理埠**：兩者的 `/-/reload` 不需要認證，Prometheus 開了 `--web.enable-lifecycle` 時還能被 `/-/quit` 關掉。Service 用 ClusterIP，不要用 NodePort 或 LoadBalancer。同一個 pod 裡的 config-reloader 走 loopback，不受影響。
- **限制誰能連 threshold-exporter**：它只講 HTTP、不需要認證，會列出租戶名稱與閾值。設 `networkPolicy.allowExternal: false`，見[限制誰能連 exporter](../integration/byo-prometheus-integration.md#限制誰能連-exporter)。
- **憑證放在 Secret**：Slack 網址、PagerDuty key 等不寫進 `conf.d/`，見[憑證放在 Secret](../integration/notification-routing.md#憑證放在-secret)。
- **Pod Security**：除了 Vector，每個 chart 都符合 `restricted`，可以在它們的 namespace 強制執行。先用 `kubectl label --dry-run=server --overwrite ns <ns> pod-security.kubernetes.io/enforce=restricted` 檢查同一個 namespace 裡的其他 workload。Vector 要讀節點上的 log，請單獨放一個 `privileged` 的 namespace。

### 要求傳輸加密時

平台元件之間都是 HTTP，請用 service mesh 的 mTLS，並設成強制（Istio 是 PeerAuthentication 的 `STRICT`；預設的 `PERMISSIVE` 仍接受明文）。注意兩件事：

- 改成 `STRICT` 後，mesh 外的 Prometheus 會抓不到 exporter，要先加入 mesh。
- chart 的 egress NetworkPolicy 只放行 DNS，sidecar 會拿不到憑證。另外加一份 NetworkPolicy 放行到控制面（Istio 是 istiod 的 TCP 15012），不必改 chart。

對外入口的 TLS 要自己在 Ingress 設，例如 tenant-api chart 的 `ingress.tls`。

## 常見問題

**怎麼新增一個 Rule Pack？** 見[領域專家指南](for-domain-experts.md#建立新的-rule-pack)。

**可以改 Rule Pack 裡的規則嗎？** 不要直接改，下次更新會被蓋掉。改路由用租戶的 `_routing.overrides`，要新的告警用[自訂告警](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#自訂告警-_custom_alerts)或[自訂規則](../custom-rule-governance.md)。

**怎麼確認新租戶不會太吵？** 先看 `config-diff`，再用 `da-tools backtest` 拿歷史資料試算；從舊系統搬過來則用[影子比對](../shadow-monitoring-sop.md)。

**webhook 網域為什麼被拒絕？** `*.example.com` 會符合 `webhook.internal.example.com`，但不符合 `example.com` 本身，要另外列一條。

設定沒生效、告警沒響等問題見[故障排查](../troubleshooting.md)。
