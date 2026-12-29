---
title: "用 Git 管理設定並自動部署"
tags: [gitops, deployment, ci-cd]
audience: [platform-engineer, devops]
lang: zh
---
# 用 Git 管理設定並自動部署

> **Language / 語言：** **中文 (Current)** | [English](./gitops-deployment.en.md)

把租戶設定（`conf.d/`）放進 Git，PR 自動檢查，合併後部署到叢集。讀取設定、把閾值提供給 Prometheus 的程式叫 threshold-exporter，本頁簡稱 exporter。照順序做完四步即可；`da-tools init` 會產生大部分的檔案。

```text
改 conf.d/ → 開 PR → CI 檢查並貼出影響範圍 → 合併 → 部署 → exporter 換上新設定
```

⚠️ 本頁需要比 v2.9.0 新的 da-tools 映像與 threshold-exporter chart。v2.9.0 的映像不會切設定；2.9.0 的 chart 會忽略切好的設定，部署後所有租戶的閾值都會消失。 <!-- image-caveat: v2.9.0 -->

用 Prometheus Operator 時，`conf.d/` 照本頁做，告警規則與路由改看 [Prometheus Operator 整合](prometheus-operator-integration.md)。

## 開始前

- 一個放設定的 Git repo，CI 是 GitHub Actions 或 GitLab CI。
- CI 能拉到 `ghcr.io/vencil/da-tools`，也連得到叢集。
- 叢集裡已有 Prometheus 與 Alertmanager。

本頁的 `da-tools` 指令都用映像執行，寫法見下方。離線環境怎麼取得映像，見[安裝指南](../migration-toolkit-installation.md)。

--8<-- "docs/includes/docker-usage-pattern.md"

## 1. 產生檔案

在 repo 根目錄執行，照提示選擇 CI 平台、部署方式、規則包（各種資料庫的現成告警規則）與租戶：

```bash
da-tools init
```

不想互動時，把選項寫在指令上：

```bash
da-tools init --ci github --deploy kustomize \
  --tenants prod-mariadb,prod-redis --rule-packs mariadb,redis,kubernetes \
  --non-interactive
```

不確定要選什麼時，用 [CI/CD 設定精靈](../assets/jsx-loader.html?component=../interactive/tools/cicd-setup-wizard.jsx)回答幾個問題，它會組出這條指令。

`--deploy` 有兩種，差別在切好的設定放哪裡：

| `--deploy` | 切好的設定 | 適合 |
|---|---|---|
| `kustomize` | 提交進 repo，審查者看得到 | 用 Argo CD 或 Flux 同步，或已在用 Kustomize |
| `helm` | 部署時才切，不進 repo | 由 CI 直接部署 |

產生的檔案：

```text
conf.d/                                  設定：_defaults.yaml 與每個租戶一個檔
environments/prod/values.yaml            chart 的其他設定（資源、副本數），不放租戶設定
.github/workflows/dynamic-alerting.yaml  GitHub 的 pipeline
.gitlab-ci.yml、.gitlab-ci.d/            GitLab 的 pipeline
.pre-commit-config.da.yaml               commit 前檢查的片段，見第 2 步
.da-init.yaml                            init 的紀錄，不要刪

只有 --deploy kustomize 才有：
da-render.yaml                           切設定用的 namespace 與名稱前綴
kustomize/base/rendered/                 切好的設定，不要手改
kustomize/overlays/prod/                 部署時套用的目錄
```

全部參數見 [CLI 參考 `init`](../cli-reference.md#init)。

### repo 裡已經有設定或 CI

- **已有 `conf.d/`**：有同名的檔案（例如 `_defaults.yaml`）時，init 會拒絕執行，不寫任何檔案。⛔ 不要加 `--force`，它會覆蓋你的設定，而且沒有備份。改在空的 Git 目錄執行同樣的指令，再把 `conf.d/` 以外的檔案複製過來。複製來的檔案裡有 `da-render.yaml` 的話，要用你自己的 `conf.d/` [重新切一次](#kustomize)再提交。
- **`conf.d/` 不在 repo 根目錄**：加 `-o <conf.d 的上層目錄>`，並照 init 最後印出的步驟，把 workflow 搬到根目錄的 `.github/workflows/`。
- **已有 `.gitlab-ci.yml`**：GitLab 只會自動載入根目錄的這個檔，init 不會改它，會印出要加的內容。⛔ 沒有加，pipeline 一次都不會跑，也不會報錯。

### 升級版本

產生的檔案固定了 da-tools 映像（`DA_TOOLS_IMAGE`）與 chart 的版本，不會自己變。要升級就改那幾行；`.pre-commit-config.yaml` 裡的映像要改成同一版。kustomize 模式改完後再切一次並提交。

改版本之前，先做[升級平台版本前的檢查](upgrade-and-rollback.md#升級平台版本前的檢查)。不要用 `init --force` 升級，它會覆蓋你改過的檔案。

## 2. 在 PR 上檢查

產生的 pipeline 在 PR（GitLab 是 MR）上做這些事：

| 檢查 | 不通過時 |
|---|---|
| 設定檔讀得懂、鍵有人用、路由合法（`validate-config`、`generate-routes --validate --strict`） | 擋下 |
| 設定切得開；kustomize 模式另外比對提交的結果是不是最新的 | 擋下 |
| `rule-packs/custom/` 裡的自訂規則（有這個目錄才跑） | 擋下 |
| 影響範圍：哪些租戶的哪些閾值與路由會變（`config-diff`） | 只提供資訊 |

影響範圍在 GitHub 會貼成 PR 留言；在 GitLab 印在 job log，MR 頁面有「blast radius」連結。憑證欄位只會顯示「有變」，不會印出內容。

⚠️ **全部通過不代表設定合理。** 這些情況只會警告，或完全不提醒：

- 路由的時間參數超出範圍：會改用上下限。
- 閾值是負數或明顯不合理的數字。
- 某個指標沒有平台預設值，你也沒填：那個告警永遠不會響。

commit 前的檢查通過時也不會顯示警告。想看就自己跑一次：

```bash
da-tools validate-config --config-dir conf.d/
da-tools diagnose <tenant> --config-dir conf.d/ --show-inheritance    # declared 段列出沒有值的鍵
```

### 設成必過

pipeline 只負責跑檢查，要真的擋住合併，還要在 Git 平台設定兩件事：

1. 把檢查設成合併的必要條件。⚠️ GitHub 的 workflow 只在 PR 動到設定時執行。repo 裡還有別的東西時，先刪掉 workflow 裡 `pull_request` 底下的 `paths`，否則沒動到設定的 PR 會一直等這個檢查。GitLab 也一樣：開啟「Pipelines must succeed」後，沒有 pipeline 的 MR 不能合併，要先刪掉產生的工作裡的 `changes:`。
2. 用 `CODEOWNERS` 指定誰能核准哪個檔案，並要求他們核准：

```text
conf.d/_defaults.yaml   @<org>/platform-team
conf.d/db-a.yaml        @<org>/team-db-a
```

`CODEOWNERS` 裡的團隊要有 repo 的寫入權限，否則不會被指派。寫 `@<org>/<team>`，只寫 `@team-db-a` 會被當成個人帳號。

<!-- da-tools init 產出的 CI 在提示訊息裡連到這個錨點（_init_ci_common.py 的 _POLICY_DOCS_URL）；改名要一起改。 -->
<a id="deployment-policy"></a>

### 限制 webhook 網域

可以規定告警只能送到哪些網域。清單寫成 YAML，放在 CI 變數 `DA_TOOLS_POLICY`，不放在租戶能改的 repo 裡：

```yaml
allowed_domains:
  - hooks.example.com
  - "*.chat.example.com"
```

| 平台 | 怎麼設 |
|---|---|
| GitHub | Settings → Secrets and variables → Actions → **Variables**，值貼 YAML 內容，上限 48 KB |
| GitLab | Settings → CI/CD → Variables，**Type 選 File**，值貼 YAML 內容。⛔ 不要勾 Protected，否則 MR 的 pipeline 讀不到 |

- 沒設就不檢查網域，只印一行提示。
- 內容是空的、格式不對，或沒有 `allowed_domains`，檢查會失敗。`allowed_domains: []` 是「不限制」，不是「全部擋掉」。
- 加上 `min_generator_version: "X.Y.Z"`，可以要求 da-tools 至少是哪一版。
- 這只是讓 PR 提早看到結果，能改 workflow 的人就能繞過。真正的管制在 tenant-api（租戶透過 Portal 改設定時的後端），兩邊要用同一份清單。

### commit 前先檢查

把 `.pre-commit-config.da.yaml` 的內容接進你的 `.pre-commit-config.yaml`，每次 commit 就會先在本機檢查。

⛔ 只複製 `- repo: local` 那一項，放進既有的 `repos:` 底下。整份貼上會出現兩個 `repos:`，你原本的 hook 會全部失效，而且不會報錯。還沒有 `.pre-commit-config.yaml` 時，才整份採用。

`--deploy kustomize` 產生的內容如下（以你 repo 裡的檔案為準）：

<!-- mirrors-artifact: .pre-commit-config.da.yaml deploy=kustomize -->
<!-- merge-mode: merge-items -->
<!-- ⛔ 上面那一行是機器讀的。tests/ops/test_generated_ci_artifacts.py 會拿
     `da-tools init` 真的寫出來的那個檔，與下面這個區塊做整份結構比對（兩側都讀產物）。
     不要手改這裡——要改請改 scripts/tools/ops/_init_precommit.py 的
     _gen_precommit_snippet()，這一段會跟著被要求同步。 -->

```yaml
repos:
  - repo: local
    hooks:
      - id: da-validate-config
        name: Validate Dynamic Alerting config
        entry: >-
          ghcr.io/vencil/da-tools:v0.0.0-dev
          validate-config --config-dir "/src/conf.d"
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-generate-routes
        name: Check Alertmanager routes
        entry: >-
          ghcr.io/vencil/da-tools:v0.0.0-dev
          generate-routes --config-dir "/src/conf.d" --validate --strict
        language: docker_image
        files: ^conf\.d/.*\.ya?ml$
        pass_filenames: false

      - id: da-render-shards
        name: Split conf.d into the committed ConfigMap shards
        entry: >-
          ghcr.io/vencil/da-tools:v0.0.0-dev
          guard confd-split --config-dir "/src/conf.d"
          --render-config "/src/da-render.yaml"
        language: docker_image
        always_run: true
        pass_filenames: false
```

`da-render-shards` 在設定有變時會重切並讓 commit 停下，把它改好的檔案 `git add` 後再 commit 一次。

`language: docker_image` 會把 repo 掛在 `/src`，所以路徑一定要以 `/src` 開頭，兩者不要拆開改。

## 3. 部署

### 先懂切片

ConfigMap 有大小上限，所以 `conf.d/` 會切成幾個 ConfigMap，稱為切片。切片的名稱帶內容的雜湊，建立後不再修改。設定變了就產生新名稱的切片，chart 改掛新的，Pod 逐一重啟後生效。

因此每次部署都是兩步，順序固定：

1. 套用切片。
2. 用新的切片清單升級 chart。

⛔ 漏了第 2 步，exporter 會繼續用舊設定，不會報錯。

舊切片會自動清掉，不用處理。切片的規格與保留多久，見 [conf.d 切片規格](../design/conf-d-configmap-shards.md)。

### Kustomize

每次改完 `conf.d/` 都要重切，並一起提交（裝了 commit 前檢查就會自動做）：

```bash
da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml
git add conf.d kustomize/base/rendered
```

合併後由 [Argo CD](#argo-cd) 或 [Flux](#flux) 同步，或手動啟動 pipeline 的部署：GitHub 執行 `apply` 工作（`workflow_dispatch`，用 `production` environment），GitLab 按 `apply-shards`。產生的 pipeline 裡沒有叢集憑證，要自己補：

- **GitHub**：只存成 secret 不會生效。在 `apply` 工作的部署步驟之前加一步，把 kubeconfig 寫成檔案並設定 `KUBECONFIG`。
- **GitLab**：在 CI/CD 變數加 `KUBECONFIG`，Type 選 File。

⛔ `production` environment 要設定必須核准的人，並限制只能從預設分支部署。沒設的話，有寫入權限的人就能部署還沒合併的分支。

自己執行時，指令如下。⛔ `--version` 一定要比 2.9.0 新，否則會執行成功，但所有租戶的閾值都消失；還沒有更新的版本就先不要部署。

```bash
kubectl apply --server-side --force-conflicts -n monitoring -k kustomize/overlays/prod
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 0.0.0-dev \
  -f environments/prod/values.yaml \
  -f kustomize/base/rendered/values.yaml \
  -n monitoring --wait --timeout 5m
```

⛔ 一定要用 `--server-side`。切片可能超過一般 `kubectl apply` 能處理的大小。

⛔ 切片與 chart 要在同一個 namespace。kustomize 模式寫在 `da-render.yaml`，改了要重切並提交；上面指令的 `-n`、Argo CD 的 `destination.namespace`、Flux 範例裡的 `monitoring` 都要跟著改。helm 模式改 pipeline 裡的 `MONITORING_NS`。

### Helm

產生的 pipeline 部署時會自己切，手動啟動即可，方式同上一節。自己執行時，指令如下。⛔ `--version` 一樣要比 2.9.0 新。

```bash
da-tools guard confd-split --config-dir conf.d --out-dir .build/threshold-config \
  --namespace monitoring --custom-alert-rules configmap
kubectl apply --server-side --force-conflicts \
  -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml
helm upgrade --install threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 0.0.0-dev \
  -f environments/prod/values.yaml \
  -f .build/threshold-config/values.yaml \
  -n monitoring --wait --timeout 5m
```

⛔ 每一步成功才做下一步。切設定失敗時，`.build/` 裡會留著上一次的檔案，接著部署就會推上舊設定。

### Argo CD

需要兩個 Application，`--deploy` 選 `kustomize`。第一個同步切片：

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dynamic-alerting-config
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/your-org/your-repo.git
    targetRevision: main
    path: kustomize/overlays/prod
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated: {prune: true, selfHeal: true}
```

第二個部署 chart，從同一個 repo 讀切片清單：

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: threshold-exporter
  namespace: argocd
spec:
  project: default
  sources:
    - repoURL: ghcr.io/vencil/charts
      chart: threshold-exporter
      targetRevision: 0.0.0-dev        # 換成比 2.9.0 新的版本
      helm:
        valueFiles:
          - $values/environments/prod/values.yaml
          - $values/kustomize/base/rendered/values.yaml
    - repoURL: https://github.com/your-org/your-repo.git
      targetRevision: main
      ref: values
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated: {prune: true, selfHeal: true}
```

兩個 Application 不用排先後。新的 Pod 會等切片出現才啟動，這段時間由舊的 Pod 服務。切片已帶好 Argo CD 需要的註記，不用另外設定 server-side apply 或保留舊切片。

### Flux

同樣用 `--deploy kustomize`，一個 Kustomization 同步切片，一個 HelmRelease 部署 chart：

```yaml {.k8s}
apiVersion: source.toolkit.fluxcd.io/v1
kind: GitRepository
metadata:
  name: dynamic-alerting
  namespace: flux-system
spec:
  interval: 1m
  url: https://github.com/your-org/your-repo.git
  ref:
    branch: main
---
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: dynamic-alerting-config
  namespace: flux-system
spec:
  interval: 5m
  sourceRef:
    kind: GitRepository
    name: dynamic-alerting
  path: ./kustomize/overlays/prod
  prune: true
---
apiVersion: source.toolkit.fluxcd.io/v1
kind: OCIRepository
metadata:
  name: threshold-exporter
  namespace: monitoring
spec:
  interval: 10m
  url: oci://ghcr.io/vencil/charts/threshold-exporter
  layerSelector:
    mediaType: application/vnd.cncf.helm.chart.content.v1.tar+gzip
    operation: copy
  ref:
    tag: 0.0.0-dev        # 換成比 2.9.0 新的版本
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: threshold-exporter
  namespace: monitoring
spec:
  interval: 10m
  chartRef:
    kind: OCIRepository
    name: threshold-exporter
  valuesFrom:
    - kind: ConfigMap
      name: threshold-exporter-shards
  values: {}          # environments/prod/values.yaml 的內容寫在這裡
```

HelmRelease 讀不到 Git 裡的 values 檔，所以要把切片清單做成 ConfigMap。在 `kustomize/base/kustomization.yaml` 最後加上：

```yaml
configMapGenerator:
  - name: threshold-exporter-shards
    namespace: monitoring
    files:
      - values.yaml=rendered/values.yaml
    options:
      disableNameSuffixHash: true
      labels:
        reconcile.fluxcd.io/watch: Enabled    # 清單一變就升級 chart
```

### 讓自訂告警生效

租戶寫的自訂告警（`_custom_alerts`）會編成規則，放在 ConfigMap `prometheus-rules-custom-alerts`，與切片一起套用。⛔ 你要在 Prometheus 掛載它、加進 `rule_files`，並讓 Prometheus 在內容改變時重新載入（例如加一個 config-reloader sidecar）。只需設定一次。沒做的話自訂告警不會響；有載入平台規則包時，15 分鐘後會收到 `CustomAlertRulesNotLoaded`。

- **Prometheus 在別的 namespace 或叢集**：先從 `kustomize/base/kustomization.yaml` 拿掉 `rendered/custom-alert-rules.yaml`，之後每次規則改變，就把改過 namespace 的內容套用到那邊。不要改 `rendered/` 裡的檔案，CI 會擋下。helm 模式則改 pipeline 裡套用這個檔的步驟。

    ```bash
    sed 's/^  namespace: .*/  namespace: <namespace>/' kustomize/base/rendered/custom-alert-rules.yaml \
      | kubectl apply --server-side -f -
    ```

- **用 Prometheus Operator**：init 時加 `--custom-alert-rules none`，規則照 [Prometheus Operator 整合](prometheus-operator-integration.md#3-載入規則)產生。

### 部署告警路由

⚠️ 產生的 pipeline 只部署閾值，不部署 Alertmanager 的路由。租戶改了 `_routing` 之後，要另外產生並套用：

```bash
da-tools generate-routes --config-dir conf.d/ --output-configmap \
  --base-config alertmanager-base.yaml -o alertmanager-configmap.yaml
kubectl apply --server-side -f alertmanager-configmap.yaml
```

`alertmanager-base.yaml` 是你自己的完整 Alertmanager 設定，要放在 Git 裡。怎麼準備、怎麼重新載入，見 [接上你自己的 Alertmanager](byo-alertmanager-integration.md)。

## 4. 確認已生效

```bash
kubectl rollout status deployment/threshold-exporter -n monitoring
kubectl get configmap -n monitoring -l dynamic-alerting.io/config-shard
kubectl port-forward -n monitoring svc/threshold-exporter 8080    # 讓它開著，下一條在另一個終端機執行
curl -s localhost:8080/metrics | grep 'user_threshold.*tenant="<tenant>"'
```

最後一條要看到你剛改的值。

## 日常操作

### 新增租戶

1. `da-tools scaffold --tenant <name> --db <type>` 產生設定，把 `scaffold_output/.scaffold/conf.d/<name>.yaml` 複製到 `conf.d/`。不要複製旁邊的 `_defaults.yaml`。
2. 在 `CODEOWNERS` 加上負責的團隊。
3. 開 PR，合併後部署。

完整流程（含下架）見[租戶生命週期](tenant-lifecycle.md)。租戶能改哪些設定，見[租戶快速入門](../getting-started/for-tenants.md)。

### 緊急修改

事故中等不了審查時，可以跳過 PR 直接部署。用 Argo CD 或 Flux 的話，先暫停自動同步，否則改動會馬上被蓋掉。

從乾淨的 checkout 改值並 commit。helm 模式跳過 `confd-split` 那行，也不用加 `kustomize/`：

```bash
git status --porcelain        # 要沒有輸出
da-tools patch-config <tenant> <key> <value> --config-dir conf.d/
da-tools validate-config --config-dir conf.d/ &&
da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml &&
git add conf.d kustomize/base/rendered && git commit -m "break-glass: <tenant> <key>"
```

有 FAIL 就停在那裡、不會 commit，先修好再跑一次。

接著照[第 3 步](#3-部署)的指令部署。`patch-config` 只改檔案，不會連到叢集。這條路跳過了 CI，叢集裡也沒有別的檢查，所以 `validate-config` 不要省。

⛔ 處理完要把這個 commit 開 PR 合回去，否則下一次部署會蓋掉它。合併後再恢復自動同步。

## 從舊版 chart 搬到切片

適用 2.9.0 與更早的 chart。較新的 chart 不再從 values 產生設定：`thresholdConfig` 只收 `configMaps` 與 `pathEncoded`，留著 `tenants`、`defaults`、`existingConfigMap` 會被拒絕。

⛔ 等比 2.9.0 新的 chart 發布後才升級。2.9.0 會忽略切片清單，舊的鍵又已經刪掉，所有租戶的閾值都會消失。

1. 存下目前的設定值，再刪掉下面三處，其他照留：

    - `thresholdConfig` 底下的舊鍵。
    - `rules.operator` 底下的 `ruleLabels`、`receiverTemplate`、`secretRef`。新 chart 沒有這三個鍵，留著會拒絕升級。
    - 釘在舊版的 `image.tag`。舊映像不認得新 chart 的參數，新的 Pod 起不來。

    ```bash
    helm get values threshold-exporter -n monitoring -o yaml > release-values.yaml
    ```

2. 沒有 `conf.d/` 的話，從叢集倒出來，放進 Git，之後只改它：

    ```bash
    mkdir conf.d
    kubectl get configmap threshold-config -n monitoring -o json > threshold-config.json
    python3 -c 'import json, pathlib; [pathlib.Path("conf.d", k).write_text(v) for k, v in json.load(open("threshold-config.json"))["data"].items()]'
    ```

3. 檢查設定，修好每一個 FAIL。⛔ 舊的鍵有些改了名稱和單位，例如 `mysql_connections` 是連線數，新的 `mysql_connection_usage_percent` 是百分比，要換算，不能直接抄。沒修的話切設定不會報錯，但那個閾值會消失。 <!-- retired-key-mention: mysql_connections -->

    ```bash
    da-tools validate-config --config-dir conf.d/
    ```

4. 把 `release-values.yaml` 的內容移進 `environments/prod/values.yaml`，之後的部署才會沿用你的映像與資源設定。
5. 照[第 3 步](#3-部署)切設定並部署。

## 不用 init，自己切設定

`da-tools guard confd-split` 可以單獨用在任何 pipeline。它寫出三個檔案：

| 檔案 | 內容 |
|---|---|
| `configmaps.yaml` | 切片 |
| `values.yaml` | 切片清單，部署 chart 時用 `-f` 帶入 |
| `custom-alert-rules.yaml` | 自訂告警的規則，加了 `--custom-alert-rules configmap` 才有 |

結束碼 0 是成功。失敗時不會寫出新的設定，並會點名有問題的檔案。被擋下的常見原因：

| 原因 | 結束碼 | 怎麼處理 |
|---|---|---|
| 檔案讀不了：YAML 語法錯、壞掉的連結 | 2 | 修好它。跳過會讓那個租戶沒有告警 |
| 同一個租戶寫在兩個檔案 | 1 | 留一個。exporter 遇到重複會整份拒收 |
| 檔名不能當 ConfigMap 的鍵，例如含空格 | 1 | 改名 |
| 單一檔案超過 512 KiB | 1 | 拆開，或把重複的部分移進 `_defaults.yaml` |
| 設定互相衝突，例如同一個鍵同時寫 `70:critical` 與 `_critical` | 1 | 只留一種寫法。只有同時產生自訂告警規則時才檢查 |
| 自訂告警規則超過 1 MiB | 1 | 合併只差閾值的告警 |
| 目錄裡沒有設定檔 | 1 | 通常是路徑指錯 |
| 參數錯誤 | 2 | 照訊息修正 |

`conf.d/` 可以有子目錄，切的時候會保留路徑，chart 預設能讀。全部參數與路徑規則見 [conf.d 切片規格](../design/conf-d-configmap-shards.md)。

有本專案的 checkout 時，也可以用 `make configmap-assemble CONFDIR=<你的 conf.d>`。⛔ 一定要給 `CONFDIR`，預設值是本專案的範例設定，會被擋下。經過 `make` 時所有失敗的結束碼都是 2，要區分原因就直接呼叫 `confd-split`。

## 疑難排解

| 狀況 | 處理 |
|---|---|
| `da-tools: command not found` | `da-tools` 是映像裡的程式，不是安裝在本機的指令，見[開始前](#開始前)的寫法 |
| 檢查失敗 | 本機跑 `da-tools validate-config --config-dir conf.d/`，每一項都附建議的處理方式 |
| 說某個鍵沒有人讀（`unread`） | 先檢查拼字。標示 `retired` 的，改用訊息裡的新名稱並換算單位。你自己的指標，要在 `_defaults.yaml` 的 `defaults:` 或 `optional_overrides:` 宣告 |
| `kustomize/base/rendered is not the split of conf.d` | 改了設定沒重切，或手改了 `rendered/`。照[這裡](#kustomize)重切並提交 |
| 部署前失敗，說 chart 沒有掛載切片 | pipeline 固定的 chart 太舊，改用比 2.9.0 新的版本 |
| Pod 卡在 `ContainerCreating` | 切片還沒套用，或套用到別的 namespace |
| 部署成功，值卻沒變 | 確認 `helm upgrade` 帶了**這一次**的 `values.yaml` |
| 檢查全部通過，告警卻不響 | 用 `da-tools diagnose` 看那個鍵有沒有值，見[第 2 步](#2-在-pr-上檢查) |
| 通知送錯地方 | `da-tools explain-route --tenant <name> --config-dir conf.d/` 列出路由怎麼合併出來的 |
| 通知全部送不出去 | 產生路由時漏了 `--base-config`，內建的範例 `global:` 蓋掉你的。路徑錯就修路徑，不要拿掉這個參數 |
| 刪掉 Deployment 後切片也不見了 | 切片會跟著清掉。重新套用切片並部署 |
| GitLab 的 `apply-shards` 說找不到 artifacts | 切好的設定只留一週。在預設分支重跑 pipeline，再從新的那次啟動 |
| GitLab 從自己的 registry 拉不到 kubectl 或 helm 映像 | 映像以 digest 固定。用 `skopeo copy --all --preserve-digests` 搬，digest 才不會變 |

用 v2.9.0 映像的 init 產生的 pipeline 有幾個已知問題：映像寫 `:latest`、chart 沒有固定版本、GitLab 的部署不等檢查通過。建議用新版映像在空目錄重新產生，再合併你的修改。GitHub 的部署工作另外要在 checkout 之後加上 `- uses: azure/setup-helm@v5` 與 `with: {version: v3.22.1}`，以免 runner 換版時 helm 跟著變。 <!-- image-caveat: v2.9.0 -->

## 相關文件

- [CLI 參考](../cli-reference.md)：`init`、`validate-config`、`config-diff` 的全部參數
- [conf.d 切片規格](../design/conf-d-configmap-shards.md)：切法、保留時間與手動清理
- [把 conf.d 分成目錄](conf-d-directories.md)：不同團隊或地區用不同的預設值
