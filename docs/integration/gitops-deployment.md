---
title: "GitOps 部署指南"
tags: [gitops, deployment, ci-cd]
audience: [platform-engineer, devops]
version: v2.9.0
lang: zh
---
# GitOps 部署指南

> **Language / 語言：** **中文 (Current)** | [English](./gitops-deployment.en.md)

> **版本**：v2.9.0
> **受眾**：Platform Engineers、DevOps、SREs
> **前置文件**：[BYO Prometheus 整合指南](byo-prometheus-integration.md)

---

## 概述

本指南說明如何透過 GitOps 工作流（ArgoCD / Flux）管理 Dynamic Alerting 平台的租戶配置。核心原則：

- **Git 是唯一的真相來源**——所有配置變更經 PR → review → merge → GitOps sync
- **CODEOWNERS 實現檔案級 RBAC**——租戶只能改自己的 YAML，平台設定需 Platform Team 批准
- **CI 自動驗證**——PR 觸發 schema validation + routing validation + deny-list linting

## 1. 目錄結構

```
conf.d/
├── _defaults.yaml          # Platform Team 擁有（全域預設 + routing defaults）
├── db-a.yaml               # Tenant Team A 擁有
├── db-b.yaml               # Tenant Team B 擁有
└── <new-tenant>.yaml       # 新增租戶：建立檔案 + 更新 CODEOWNERS
```

權限邊界由 `.github/CODEOWNERS` 控制：

```
# Platform-level（需 Platform Team approve）
conf.d/_defaults.yaml   @<org>/platform-team

# Tenant-level（各團隊自行 approve）
conf.d/db-a.yaml        @<org>/team-db-a
conf.d/db-b.yaml        @<org>/team-db-b
```

> ⚠️ 上面是**有 organization 的環境**下的樣子。本 repo 的 owner 是個人帳號，`@org/team` 語法不適用、裸寫的 `@xxx-team` 會被當成使用者帳號解析——實際 `.github/CODEOWNERS` 的 active 指派全部是 `@vencil`，團隊切分只留在註解（#1277）。導入時把 `@<org>/team-<tenant>` 換成你的真實 team，並確認它對 repo 有 **write** 權限；沒有 write 的對象不會被指派，可用 `GET /repos/{owner}/{repo}/codeowners/errors` 逐行查出。

## 2. CI 自動驗證

conf.d 所在的 repo 要自己接上 CI，平台不會自動幫你檢查。用 `da-tools init` 產生檢查用的 workflow：

```bash
da-tools init --ci github    # 或 gitlab
```

conf.d 不在 repo 根目錄時，加 `-o <conf.d 的上層目錄>`，並照它最後印出的步驟，把 workflow 搬到根目錄的 `.github/workflows/`。

conf.d 裡已經有同名的檔案（例如 `_defaults.yaml`）時，`init` 會拒絕執行，以免蓋掉你的設定。改用這個做法：

1. 在一個空的 Git 目錄用同樣的參數執行 `init`。
2. 把 `conf.d/` 以外的檔案複製過來。
3. 複製來的檔案裡有 `da-render.yaml` 的話，用你自己的 conf.d 重新產生部署檔，再一起 commit；否則 CI 會因為兩者不一致而失敗。用了 `-o` 時，指令以 `init` 印出的為準：

```bash
da-tools guard confd-split --config-dir conf.d --render-config da-render.yaml
```

產生的 workflow 在 PR 上跑設定檢查，並貼出影響範圍。各階段的內容與參數見 [GitOps CI/CD 整合指南](../scenarios/gitops-ci-integration.md)。

要擋住合併，還要在 Git 平台把這些檢查設成必過，並要求 CODEOWNERS 指定的人核准。

⚠️ GitHub 的 workflow 只在 PR 動到設定時執行。repo 裡還有別的東西時，先拿掉產生檔 `pull_request` 底下的 `paths`，再設成必過；否則沒動到設定的 PR 會一直等這個檢查，無法合併。

### PR Review 變更影響分析

當 PR／MR 修改 `conf.d/` 下的 tenant 配置時，CI 會自動執行 `config-diff` 產出 blast radius 報告，讓 reviewer 一眼看出變更影響範圍。

**CI 範本**：

| 平台 | 取得方式 | blast radius | 觸發條件 |
|------|---------|-------------|---------|
| GitHub Actions | 由 `da-tools init --ci github` 產生 `.github/workflows/dynamic-alerting.yaml` | ✅ 自動貼成 PR comment | PR 修改 `conf.d/**` |
| GitLab CI | 由 `da-tools init --ci gitlab` 產生 `.gitlab-ci.d/dynamic-alerting.yml`，並以根目錄 `.gitlab-ci.yml` 的 `include: local` 接進 pipeline | ✅ job log＋MR 頁面上的 artifact 連結（見下） | MR 修改 `conf.d/**` |

GitHub Actions 範本會自動將 blast radius 報告貼為 PR comment（冪等更新，不重複建立）。

GitLab 那一份的 blast radius 只在 merge request pipeline 跑，報告印在 job log 並以 artifact 上傳，MR 頁面會出現「blast radius」連結；它需要映像裡有 `git`，da-tools 映像從 issue 1444 起才有。細節見 [GitOps CI 整合 §1「GitLab 腿的 blast-radius」](../scenarios/gitops-ci-integration.md)。

**Exit codes**（供 CI pipeline 判斷）：

| Exit Code | 含義 | CI 行為 |
|-----------|------|---------|
| 0 | 無配置變更 | 報告內容為「無變更」，留言仍然更新 |
| 1 | 偵測到變更，或報告未比對的檔案（`_` 開頭的檔、子目錄裡的檔）有變 | 張貼 blast radius 報告 |
| 2 | 錯誤（目錄不存在等） | pipeline 報錯，不張貼 |

> ℹ️ 第 0 列以前寫的是「跳過 comment」，**但這個 repo 裡沒有任何實作者**——實測
> `config-diff` 在無變更時仍輸出一份**非空**的報告（含 `No changes detected.`），
> 所以任何以「報告檔非空」當閘門的寫法在 `0` 時也會貼。這樣其實比較好：留言是
> sticky 的，跳過只會讓**上一輪**的報告留在原地、看起來像是這一輪的結論。
>
> ⚠️ 由此得到的規則：**判斷有沒有變更要看結束碼，不要看報告檔空不空。** 後者在
> `0` 與 `1` 都非空，只有在工具根本沒跑完時才是空的——那是「失敗」不是「無變更」。

**Data-Driven Threshold Review 雙引擎**：`config-diff`（blast radius 靜態分析）搭配 `backtest`（Prometheus 歷史回測），形成變更前預覽 + 歷史驗證的完整審查流程。

報告內容包括：每個變更與它影響的 tenant（同一個平台變更只列一次，寫出租戶數與前幾個名字）、變更分類（tighter / looser / added / removed / toggled）、租戶 `_` 開頭設定的變更（維護模式、靜音、路由、profile 等，列出前後值；receiver 的憑證欄位如 webhook URL、PagerDuty key、token、密碼只報「有變」，前後值一律以 `<redacted>` 取代，同一個值出現在其他欄位時也遮，因為報告會貼成 PR comment）、讀這個 key 的告警名（從 rule pack 反查；沒有告警讀它時寫 `—`，找不到 rule pack 時寫 `unknown`）。詳見 [`cli-reference.md` config-diff](../cli-reference.md#config-diff)。

## 3. ConfigMap Assembly

GitOps sync 需要將 `conf.d/` 目錄轉為 K8s ConfigMap。

### 方式 A：Makefile target（threshold-config）

```bash
make configmap-assemble CONFDIR=/path/to/your/conf.d DA_GUARD_BINARY=/path/to/da-guard
# 產出: .build/threshold-config/configmaps.yaml（不可變的 ConfigMap 切片）
#       .build/threshold-config/values.yaml   （列出那些切片的 helm values）
#       .build/threshold-config/custom-alert-rules.yaml（自訂告警的規則 ConfigMap）
```

這個 target 跑的是 `da-guard confd-split`（[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)）：用 exporter 自己的讀法讀整棵樹，寫成多個 `immutable: true`、每個不超過 512 KiB 的 ConfigMap，另寫一份列出這些名稱的 helm values（`thresholdConfig.configMaps`）。一棵只有下面這個 `t1.yaml` 的樹：

```yaml
# tenants/conf.d/t1.yaml
tenants:
  t1:
    mysql_connection_usage_percent: "80"
```

輸出是：

```text
$ make configmap-assemble CONFDIR=tenants/conf.d
{"configmaps":["threshold-config-dad84ec911"],"files":1,"manifest":".build/threshold-config/configmaps.yaml","values":".build/threshold-config/values.yaml","rules":".build/threshold-config/custom-alert-rules.yaml"}
```

```yaml
# .build/threshold-config/values.yaml
thresholdConfig:
  configMaps:
    - "threshold-config-dad84ec911"
```

`custom-alert-rules.yaml` 是同一棵樹的 `_custom_alerts` 編譯出的規則（[ADR-105](../adr/105-custom-alert-engine.md)），裝在 ConfigMap `prometheus-rules-custom-alerts` 裡。exporter 只送閾值，Prometheus 載入這些規則後自訂告警才會響，所以兩者由同一次讀取產出、一起套用。這個 ConfigMap 名稱固定、可以更新；樹裡沒有自訂告警時內容是空的規則，套用後會清掉先前的規則。exporter 不送出的條目不產生規則，在 stderr 點名，不擋下這次輸出；規則超過 1 MiB 時拒絕（結束碼 1）。`k8s/03-monitoring/deployment-prometheus.yaml` 已掛載它；自己的 Prometheus 要自行掛載。直接呼叫 `da-guard confd-split` 時要帶 `--custom-alert-rules configmap`，預設不產出。

每個切片的名稱是 `threshold-config-<內容雜湊>`，帶 label `dynamic-alerting.io/config-shard: threshold-config` 與下列 annotation：

| annotation | 值 | 作用 |
|---|---|---|
| `argocd.argoproj.io/sync-options` | `ServerSideApply=true,Prune=false` | Argo CD 以 server-side apply 套用（見下方注意事項）；舊切片離開 git 時不刪，留給垃圾回收 |
| `argocd.argoproj.io/compare-options` | `IgnoreExtraneous` | 舊切片還在叢集裡的期間，應用不因它顯示未同步 |
| `argocd.argoproj.io/sync-wave` | `"-1"` | 切片與 Deployment 在同一個 Application 時，在 Deployment 所在的 wave 之前同步並就緒 |
| `kustomize.toolkit.fluxcd.io/prune` | `disabled` | Flux 的 prune 不刪舊切片 |

先後順序不是必要條件：Pod 會等到它掛載的 ConfigMap 存在才啟動，舊的 Pod 照常服務，所以 Flux 沒有 wave 也不需要另加 `dependsOn`（它只能指向同種資源：Kustomization 等 Kustomization、HelmRelease 等 HelmRelease）。舊切片由 Kubernetes 的垃圾回收隨最後一個掛載它的 ReplicaSet 移除（[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md) §決策 第 7 點）。內容沒變的切片名稱不變，所以重跑寫出相同的位元組；改一個檔通常只換掉它所在那一片的名稱；只有那組 key 因為超過 512 KiB 被對半切過、這次修改又改變了切法時，同組的其他片也會換名，別組的切片不受影響。

不經 make 也能直接呼叫（da-tools 映像內建 `/usr/local/bin/da-guard`）：`da-tools guard confd-split --config-dir <conf.d> --out-dir <dir> [--name threshold-config] [--namespace monitoring]`，或 `--config-dir <conf.d> --render-config <file>`：從一個 YAML 檔（恰好 `namespace`、`name` 兩個字串鍵）取得這兩個值，輸出目錄則是固定慣例：該檔所在目錄下的 `kustomize/base/rendered`（寫 `out_dir` 鍵會被拒絕），與 `--out-dir`／`--namespace`／`--name` 互斥；`--render-config <file> --print <key>` 只印出其中一個值（`out_dir` 印的是那個固定位置）、不寫檔（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）。`--out-dir` 不能在 `--config-dir` 裡面（下一次會把 `configmaps.yaml` 當設定檔讀；放在 `.` 開頭的子目錄下則可以）。⚠️ v2.9.0 映像的 da-guard 沒有 `confd-split` <!-- image-caveat: v2.9.0 -->，要用下一版的映像，或從本 checkout 建。

⚠️ **需要 da-guard**：在本 repo 的 checkout 裡跑時，`make` 會在 `DA_GUARD_BINARY` 沒設時先建一份到 `.build/da-guard`（需要 Go）；也可以先 `make da-guard-build` 再帶 `DA_GUARD_BINARY=`，或讓 `da-guard` 在 `$PATH` 上。

⛔ **`CONFDIR` 一定要明示。** 它的內建預設值是 `components/threshold-exporter/config/conf.d`——**本 repo 自帶的開發範例樹**，裡面的 `db-a` / `db-b` 是參考範本，既不包含在發布的 chart 也不在 image 裡，幾乎不可能是你的租戶。不帶 `CONFDIR=` 直接跑會被**硬擋**，因為照著組出來的產物部署上去會把線上的設定**換成示範內容**。那棵樹**底下的子目錄**（`examples/` 之類）一樣擋——同一批示範租戶，換個路徑不會變成你的。這道擋在 make 呼叫的 `scripts/ops/configmap_assemble.sh` 裡，`da-tools guard confd-split` 沒有它（它不知道你的 checkout 在哪）。

真的要組那棵範例樹時（寫文件、跑 demo、本 repo 自己的測試），明示放行：

```bash
ALLOW_SAMPLE_CONFDIR=1 make configmap-assemble
```

⚠️ 這個放行只解掉**範例樹這一道擋**。整棵範例樹底下有 `examples/` 這個帶租戶的子目錄，所以組出來的 ConfigMap 是路徑編碼的（見下方「子目錄的檔以路徑編碼的 key 出貨」）。

⚠️ **這道擋的射程是 per-checkout，不是 per-repo**——寫在這裡是因為拒絕訊息給的補救是「指向你自己的樹」，而照字面去指**另一個 checkout／worktree 裡同一棵範例樹**就是綠燈。範例樹的位置由 script 自己的位置推導，所以它守的是「跑這一份 script 的這一棵樹」。⛔ 這是**已知邊界不是疏漏**：它要擋的缺陷是「照內建預設值跑」，而預設值一定落在本 checkout；要碰到另一個 checkout 的那棵樹，得自己把完整路徑打出來。

在 CI pipeline 中使用：

```yaml
steps:
  # 先備好 da-guard：從本 checkout 建（需要 Go），或改在內建
  # /usr/local/bin/da-guard 的 da-tools 映像裡跑這一步。
  - run: make da-guard-build
  # ⛔ CONFDIR 指向你自己 config repo 的 conf.d/，不是預設那棵範例樹
  - run: make configmap-assemble CONFDIR=tenants/conf.d DA_GUARD_BINARY=$PWD/.build/da-guard
  - run: kubectl apply --server-side --force-conflicts -f .build/threshold-config/configmaps.yaml -f .build/threshold-config/custom-alert-rules.yaml
  - run: helm get values threshold-exporter -n monitoring -o yaml > current.yaml
  - run: >-
      helm upgrade threshold-exporter helm/threshold-exporter -n monitoring
      -f current.yaml -f .build/threshold-config/values.yaml
```

先套用切片、再升級 chart：values 列出的 ConfigMap 不存在時 pod 會一直等它。`current.yaml` 帶著 release 收過的所有值，不論當初用了幾個檔或 `--set`；只給產生的那一份，升級會把它們丟掉。chart 自己不渲染任何 ConfigMap，`thresholdConfig.configMaps` 是必填：清單空著時渲染失敗，訊息點名上面這幾步。`current.yaml` 若還帶著舊版 chart 的 `thresholdConfig` 鍵（`tenants`、`defaults`、`existingConfigMap` 等），schema 會拒收（`additional properties ... not allowed`），先照[從舊版 chart 搬到切片](#從舊版-chart-搬到切片)把它們搬進 conf.d，再從 `current.yaml` 刪掉這些鍵、其餘的值照留。exporter 與 config-validation CronJob 以一個 projected volume 掛載清單上的每個 ConfigMap；切片換了名稱就是新的 pod 模板，所以設定變更以 rolling restart 生效，不是就地熱重載。切片的 namespace 是 `--namespace`（預設 `monitoring`），要與 release 的一致。

這一步會在寫出任何東西**之前**擋下下列問題，並具名到檔：

| 擋什麼 | 結束碼 | 為什麼不是警告 |
|---|---|---|
| 樹沒有整棵讀到：讀不了的檔、exporter 解不開的檔（YAML 語法錯、多文件）、取了 config 名字卻不是檔的路徑（`db-x.yaml/` 目錄、斷鏈 symlink、FIFO） | 2 | 照樣組出來就是少了租戶或 defaults 的 ConfigMap，而那個租戶在叢集上沒有告警。**全部列出、不截斷** |
| 同一個租戶 id 出現在兩個檔 | 1 | exporter 對整棵 dir 是 hard reject，**每一個**租戶都會失去告警。判定用的就是 exporter 自己的讀樹結果 |
| 檔名或路徑做不成 ConfigMap key | 1 | 子目錄的檔以「相對路徑、`/` 寫成 `..`」當 key 出貨（見下方），exporter 再把 key 解碼回路徑；解不回唯一路徑的 key 會讓線上讀到另一棵樹。`db b.yaml` 這種**永遠**不可能成為合法 key（k8s `IsConfigMapKey`），只能改名 |
| 單一檔案超過 512 KiB | 1 | 一個切片最多 512 KiB，沒有任何切法能裝下它；把檔拆開，或把重複的部分移進 `_defaults.yaml` |
| `/metrics` 收集不了的樹（例如同一個鍵同時寫 `70:critical` 與 `_critical`） | 1 | exporter 對這棵樹回 500，誰的閾值都送不出去。只在產出自訂告警規則時判定；判定含 `expires:`，所以同一棵樹到期後可能轉為可出貨 |
| 自訂告警規則超過 1 MiB | 1 | 一個 ConfigMap 裝不下。規則依「形狀」（recipe、指標、選擇器、`window`、`for`）計，不依租戶計，每個約 3 KB，約 340 個形狀到頂。合併只差參數的告警；仍放不下時以 `CUSTOM_ALERT_RULES=none make configmap-assemble` 只產出切片，規則改用 `da-tools compile-custom-alerts` 寫成檔案載入 |
| 目錄裡沒有任何設定檔 | 1 | 「組出零個租戶」與「平台真的沒有租戶」無法區分，通常是 `CONFDIR` 指錯（只有 `_defaults.yaml` 的樹可以） |

⛔ **退出碼要看你呼叫的是哪一層。** `da-guard confd-split` 回 `0 = 寫出`、`1 = 這棵樹不能出貨`、`2 = 呼叫端錯誤或樹沒有整棵讀到`；make 呼叫的 script 另外對範例樹回 1。但 **`make` 對任何 recipe 失敗一律 exit 2**，所以經由 `make configmap-assemble` 跑時這個區分**在 make 這一層整個塌掉**——CI 要那個區分就直接呼叫 `da-tools guard confd-split`（或 `bash scripts/ops/configmap_assemble.sh <conf.d> <out-dir>`）。

⚠️ 其他要知道的事：

- **子目錄的檔以路徑編碼的 key 出貨**（[#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)）：ConfigMap 的 key 是平的、不能含 `/`，所以 `CONFDIR` 子目錄裡 exporter 會讀的檔（子目錄租戶、子目錄 `_defaults.yaml`，以及只有路由產生器讀的子目錄檔）以相對路徑當 key，`/` 寫成 `..`：`finance/us/_defaults.yaml` 的 key 是 `finance..us.._defaults.yaml`，另加標記 key `.da-confd-encoding`（內容 `path-v1`，在第一個切片裡）。**這樣的 ConfigMap 由 exporter 解碼**：chart 值 `thresholdConfig.pathEncoded` 預設開啟（exporter 帶 `-config-decode-dir`，把掛載點複製進 emptyDir——帶標記就解碼、沒有就原樣——再載入，繼承與熱重載和直接讀那棵樹相同）。⚠️ 把它關掉的 exporter 遇到帶標記的掛載會具名拒收、繼續服務上一份設定（告警 `ConfigScanFailing`，`reason="encoded_mount"`；解碼本身失敗則是 `reason="mount_decode"`）；chart 的 config-validation CronJob 也會先解碼再驗證。平的 `CONFDIR` 組出來的切片沒有標記。`.` 開頭的目錄 exporter 不讀，也不出貨。`make sharded-assemble` 的輸出是一個目錄（不是 ConfigMap）：來源的子目錄檔放在相同的相對路徑，要部署成 ConfigMap 時再對它跑 `make configmap-assemble`。`da-tools init --deploy kustomize` 產生的 kustomize base 提交的就是這一步的輸出（`kustomize/base/rendered/`），子目錄檔照樣以它的 key 進切片。
- **副檔名大小寫與 exporter 一致**：`DB-A.YAML`、`db-b.YML` 這類載體**會**出貨。⚠️ 連帶效果：如果你同時有 `db-a.yaml` 與 `DB-A.YAML` 且兩者宣告同一個租戶，這一步會擋下來。
- **這一步失敗時不會刪掉舊產物**：`.build/threshold-config/` 裡若是前一次跑出來的檔案，它們會**原封不動留著**。⛔ 所以套用那一步一定要接在 assemble **成功**之後——非 fail-fast 的 pipeline 會把**舊**設定推上去。每個檔都以暫存檔加改名原子取代，寫出來是 `0600`；`configmaps.yaml` 先寫，所以成功的一次不會留下列出 manifest 裡沒有的名稱的 `values.yaml`。⚠️ `values.yaml` 寫入失敗時（結束碼 2，訊息列出已寫入的檔：切片，以及自訂告警規則），舊的 `values.yaml` 還在、列的是舊名稱，不要拿它部署。
- **⛔ 切片只支援 server-side apply**（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）：`kubectl apply --server-side --force-conflicts`，不是 `kubectl apply -f`。client-side apply 會把**整個物件**寫進 `kubectl.kubernetes.io/last-applied-configuration` 這個 annotation，而 k8s 對一個物件的 annotation 總量上限是 **256 KiB**——切片上限的一半，超過時回 `metadata.annotations: Too long`、**不點名任何檔**。為此每個切片的 `argocd.argoproj.io/sync-options` annotation 含 `ServerSideApply=true`，Argo CD 對這些物件就走 server-side，不必改 Application 的 sync options。`da-tools init` 產生的 pipeline 不論 `--deploy helm` 或 `--deploy kustomize` 都以同一條指令套用（kustomize 是 `kustomize build kustomize/overlays/prod` 的輸出）。`--force-conflicts` 讓 git 照舊蓋過其他管理者改的欄位。
- **`da-tools init` 產生的管線都以切片部署**（與 portal 精靈的 GitHub 預覽）：`--deploy helm` 在 apply 階段跑 `confd-split`（見 [GitOps CI 整合 §3.2](../scenarios/gitops-ci-integration.md#32-helm)）；`--deploy kustomize` 把切好的結果提交進 `kustomize/base/rendered/`，CI 重切比對、apply 套用提交的那份（同一頁 §3.1），GitOps 控制器同步的就是 review 看過的內容；namespace、名稱前綴與要不要產出自訂告警規則寫在 init 輸出目錄的 `da-render.yaml`，hook、CI 與 apply 都以 `--render-config` 讀它，輸出目錄是 da-guard 定義的固定慣例 `kustomize/base/rendered/`；apply 以 `-n` 帶該 namespace，並先對全部物件做 server-side dry-run，namespace 不符就什麼都不套用（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）。Vector 的 log-projection 經 exporter chart 的索引讀切片：在 `helm/threshold-exporter` 開 `logProjectionReader.enabled` 並設 `logProjectionReader.namespace`（vector release 的 namespace）。
- **舊切片由垃圾回收移除**：exporter chart（`shardOwner.enabled`，預設開）把每片掛在掛載它的 ReplicaSet 下，最後一個這樣的 ReplicaSet 被 Deployment 的 `revisionHistoryLimit` 清掉時切片跟著消失。保留多久（與 `helm rollback` 的 release 歷史不同）、刪除或重建 Deployment 時怎麼處理切片、哪些切片不會被回收，以及怎麼安全地手動清理，見 [conf.d 切片規格](../design/conf-d-configmap-shards.md) §7 與 [ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)「後果與已知限制」。

### 從舊版 chart 搬到切片

2.9.0 之後的 chart 不再從 values 產生 ConfigMap（[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)）。`thresholdConfig` 只收 `configMaps` 與 `pathEncoded`，`tenants`、`defaults`、`existingConfigMap` 等舊鍵會被拒收，設定改由 conf.d 組成切片。

⛔ **2.9.0 之後的 chart 發布前，不要執行下面的升級。** 已發布的 2.9.0 會忽略切片清單，舊鍵又已經刪掉，結果是所有租戶的閾值都消失。

升級前先搬好：

- **release 收過的其他值**：`helm upgrade` 只帶這一次給的檔，release 原有的值（image、resources 等）不會沿用。先把它們存下來，刪掉 `thresholdConfig` 底下除 `configMaps`、`pathEncoded` 以外的鍵（schema 會拒收），其餘照留，升級時放在最前面：

    ```bash
    helm get values threshold-exporter -n monitoring -o yaml > release-values.yaml
    # 編輯 release-values.yaml：刪掉 thresholdConfig 的舊鍵
    CHART_VERSION=...   # 2.9.0 之後的版本
    helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version "$CHART_VERSION" -n monitoring -f release-values.yaml -f values-override.yaml -f .build/threshold-config/values.yaml
    ```

- **設定寫在 `thresholdConfig.tenants` / `defaults` 的**：舊 chart 在叢集上產生的 `threshold-config` 就是一棵完整的 conf.d（`_defaults.yaml` 加每個租戶一個 `<tenant>.yaml`），把它倒出來當起點：

    ```bash
    mkdir conf.d
    kubectl get configmap threshold-config -n monitoring -o json > threshold-config.json
    python3 -c 'import json, pathlib; [pathlib.Path("conf.d", k).write_text(v) for k, v in json.load(open("threshold-config.json"))["data"].items()]'
    ```

    舊 chart 自帶的 `state_filters` 與 `dimensions` 預設值你從沒寫過，但它們也在倒出來的 `_defaults.yaml` 裡，會一起帶過來；倒完把 conf.d 放進 git，之後只改它。
- **已用 `existingConfigMap`（例如 `da-tools init --deploy kustomize` 的舊產物）**：conf.d 本來就在你的 git 裡，直接照方式 A 組出切片，並從 values 拿掉 `existingConfigMap`。`da-tools init` 新產生的管線已經這樣部署（[`cli-reference.md#init`](../cli-reference.md#init)）。

### Method B: Helm values overlay

`values-override.yaml` 只放其他 chart 設定（image、resources 等），不放租戶與平台設定：chart 的 `thresholdConfig` 只剩 `configMaps` 與 `pathEncoded`，`defaults`、`tenants` 等鍵 schema 一律拒收，conf.d 一律以方式 A 的切片部署（[從舊版 chart 搬到切片](#從舊版-chart-搬到切片)）。因此每次 `helm upgrade` 都要連同切片清單（`-f .build/threshold-config/values.yaml`）一起給，否則清單是空的、渲染失敗。⚠️ 已發布的 2.9.0 chart 仍是舊行為，新行為隨下一版 chart 發布。

```bash
# 釘住的 chart 必須掛上切片清單：2.9.0 會默默忽略它，部署出沒有租戶設定的 exporter
helm template threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -n monitoring --set 'thresholdConfig.configMaps={probe-shard}' \
  | grep -q probe-shard || { echo "chart does not mount thresholdConfig.configMaps; pin a newer chart" >&2; exit 1; }
helm upgrade threshold-exporter \
  oci://ghcr.io/vencil/charts/threshold-exporter --version 2.9.0 \
  -n monitoring \
  -f values-override.yaml \
  -f .build/threshold-config/values.yaml
```

### Method C: `--output-configmap` (Alertmanager ConfigMap, v1.10.0)

如果 Alertmanager 的路由配置也走 GitOps，可用 `generate-routes --output-configmap` 產出完整 Alertmanager ConfigMap YAML：

```bash
# CI 中自動產出 Alertmanager ConfigMap
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir config/conf.d/ --output-configmap \
  --base-config deploy/base-alertmanager.yaml \
  -o deploy/alertmanager-configmap.yaml
```

ConfigMap 裡的 `alertmanager.yml` 一律先交給 Alertmanager 自己的設定載入器（`da-read`）；拒收就結束碼 1 且不寫出 `-o`，PATH 上有沒有 `amtool` 不影響結論（#2219、#3689、#3793）。da-tools 映像內含 `da-read`。⚠️ v2.9.0 映像沒有 `da-read` <!-- image-caveat: v2.9.0 -->

產出的 YAML 以 `kubectl apply --server-side` 套用，或由 ArgoCD/Flux 自動 sync（client-side 的 `kubectl apply -f` 會把整個物件存進 `last-applied-configuration` annotation，ConfigMap 一大就撞到 Kubernetes 對 annotation 的上限；超過時產生器會印 WARN。Argo CD 請開 `ServerSideApply=true` sync option）。與方式 A（threshold-config）搭配使用，實現 threshold-exporter 和 Alertmanager 配置的完整 GitOps 閉環。

不提供 `--base-config` 時使用內建預設值。需要自訂 `global`（如 SMTP 設定）、default receiver、或 inhibit_rules 基礎規則時，建議維護一份 `base-alertmanager.yaml` 作為輸入。詳見 [BYO Alertmanager 整合指南 Step 5](byo-alertmanager-integration.md#step-5-merge-into-alertmanager-configmap)。⚠️ 這份 base 必須是 Alertmanager 收得下的**完整設定**：要有 `route:` 與它指名的 `receivers:`（`global:`、`inhibit_rules:` 可省略），否則 generator 以 Alertmanager 自己的載入函式讀它時拒收、結束碼 2（#3206）。⚠️ 這份 base 的 root route receiver 要接上真的 integration（非空的 `*_configs`）：沒被子 route 接走的告警（含平台自監控告警）都落到它，空 receiver 等於丟掉；generator 遇到這種 root receiver 會印一行 WARN（#2660），接法見 [§11](byo-alertmanager-integration.md#11-平台自監控告警的投遞)。

⚠️ **v2.10.0 起這一格的失敗模式改了（BREAKING，[#1616](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1616) / [#1617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1617)）**：上面範例裡的 `--base-config` 與 `-o` 都是相對路徑，在 CI 的 workdir 打錯或目錄不存在時——

- **舊行為**：`--base-config` 路徑錯 ⇒ 結束碼 **0**，而產出的 ConfigMap 內容與「完全沒提供 `--base-config`」**逐位元組相同**。你的 `global:`（SMTP smarthost、Slack webhook）被換成平台內建的佔位值，然後被 `kubectl apply` / ArgoCD sync 進叢集——**告警送不出去，而流水線是綠的**。
- **新行為**：結束碼 **2** 並指名是哪一個旗標。`-o` 的父目錄不存在或不可寫同樣是結束碼 2（舊行為是未攔的 Python traceback + 結束碼 1，而 1 在本工具的語意是「你的設定有違規」）。

⛔ **正確的處置是修路徑，不是拿掉 `--base-config`**——拿掉之後的結果與舊的錯誤行為相同（改用平台內建 `global:`）。

## 4. ArgoCD 範例

```yaml
# argocd/dynamic-alerting.yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dynamic-alerting
  namespace: argocd
spec:
  project: monitoring
  source:
    repoURL: https://github.com/your-org/dynamic-alerting-config.git
    targetRevision: main
    path: deploy/
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated:
      prune: true
      selfHeal: true    # 自動修正 runtime drift
    syncOptions:
      - CreateNamespace=true
```

## 5. Flux 範例

```yaml {.k8s}
# flux/dynamic-alerting.yaml
apiVersion: source.toolkit.fluxcd.io/v1
kind: GitRepository
metadata:
  name: dynamic-alerting
  namespace: flux-system
spec:
  interval: 1m
  url: https://github.com/your-org/dynamic-alerting-config.git
  ref:
    branch: main
---
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: dynamic-alerting
  namespace: flux-system
spec:
  interval: 5m
  sourceRef:
    kind: GitRepository
    name: dynamic-alerting
  path: ./deploy
  prune: true
  targetNamespace: monitoring
```

## 6. 三層變更流程

```
                    ┌─────────────────────────────────────────┐
                    │          ① Standard Pathway              │
                    │                                          │
  Tenant/Platform   │   conf.d/*.yaml                          │
  修改 YAML ───────►│── Git PR ──► CI validate ──► merge ─┐   │
                    │                                      │   │
                    └──────────────────────────────────────┼───┘
                                                           │
                            ArgoCD / Flux sync (自動)      │
                                                           ▼
               ┌──────────────┐                   ┌────────────────┐
               │ ② Break-Glass│  本機 commit +    │   ConfigMap    │
  P0 事故 ────►│  SRE 跳過     ├──────────────────►│   (K8s)        │
  緊急 bypass  │  PR review    │  §3 部署步驟      └───────┬────────┘
               └──────┬───────┘                            │
                      │                          rolling restart
                      │                                    ▼
               ┌──────▼───────┐                   ┌────────────────┐
               │ ③ Drift      │                   │ threshold-     │
               │  Reconcile   │                   │ exporter       │
               │  事後補 PR    │                   │ 套用新配置      │
               │  同步回 Git   │                   └────────────────┘
               └──────────────┘
```

**① 常規流程 (Standard Pathway)** — Tenant 修改 YAML → PR → CI → merge → GitOps sync → ConfigMap 切片 + `helm upgrade` → rolling restart。平均落地時間：PR merge 後 < 2 分鐘。

**② 緊急破窗 (Break-Glass)** — P0 事故期間，SRE 可跳過 PR review：在 conf.d 的 checkout 裡改值、commit，再從那份 checkout 直接跑 [§3](#3-configmap-assembly) 的組裝與套用步驟：

```bash
test -z "$(git status --porcelain)"   # 從乾淨的 checkout 開始（含暫存區），commit 才只帶這次的改動
da-tools patch-config <tenant> <key> <value> --config-dir conf.d/
git add conf.d/ && git diff --cached --stat   # 只該有這次改的（或新建的）租戶檔
git commit -m "break-glass: <tenant> <key>"
# 接著跑 §3 的 make configmap-assemble → kubectl apply --server-side → helm upgrade
```

`patch-config` 改的是 `tenants:` 宣告了該租戶的那個檔；無法判定時拒絕（見 [`cli-reference.md` patch-config](../cli-reference.md#patch-config)）。它不連叢集：以切片部署（[ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)）後沒有可以就地 patch 的 ConfigMap，值一律經新的切片與 `helm upgrade` 生效。

**③ 飄移收斂 (Drift Reconciliation)** — 破窗修改後，SRE **必須**事後把那個 commit 開 PR 合回 Git。否則下一次 GitOps sync 會將 K8s 配置覆蓋回 Git 版本——這正是 GitOps 的自癒特性，天然防止「急救後忘記改程式碼」造成永久技術債。

## 7. Tenant 自助設定範圍

GitOps 工作流下，Tenant 可在自己的 YAML 中自行管理以下設定（無需 Platform Team 介入）：

| 設定 | 說明 | 範例 |
|------|------|------|
| 閾值三態 | 自訂值 / 省略用預設 / `"disable"`（⚠️ 「省略用預設」僅限有平台值、或上層 `_defaults.yaml` 的 `defaults:` 有值的 key） | `mysql_connection_usage_percent: "70"` |
| 沒有平台值的 key | 平台認得 key 名但不主張值（讀取端內建、值為 off，根層不必宣告）：租戶填了才生效，**省略＝沒有值＝靜默**（無預設可繼承；有哪些見 `validate-config` 的 `platform_defaults` 列） | `oracle_wait_time_rate: "<你校準出的值>"` |
| `_critical` 後綴 | 多層嚴重度 | `mysql_connection_usage_percent_critical: "95"` |
| `_routing` | 通知路由（6 種 receiver type） | `receiver: {type: "webhook", url: "..."}` |
| `_routing.overrides[]` | 特定 alert 使用不同 receiver | `alertname: "..."`，`receiver: {type: "email", ...}` |
| `_silent_mode` | 靜默模式（TSDB 有紀錄但不通知） | `{target: "all", expires: "2099-04-01T00:00:00Z"}` |
| `_state_maintenance` | 維護模式（`maintenance: mute` 的告警不觸發，[範圍](../design/config-driven.md#27-三態運營模式-operational-modes)） | 同上，支援 `expires` 自動失效 |
| `_severity_dedup` | 嚴重度去重 | `"enable"`（預設）/ `"disable"` |

Platform Team 控制的設定（`_defaults.yaml`）包括全域預設、`_routing_defaults`、`_routing_enforced`（雙軌通知）。

## 8. 新增租戶 Checklist

1. `da-tools scaffold --tenant <name> --db <type>` 產生 YAML（多 namespace 加 `--namespaces ns1,ns2`）
2. 將產出放入 `conf.d/<tenant>.yaml`
3. 更新 `.github/CODEOWNERS` 加入該租戶的 owner（org 環境寫 `@<org>/team-<tenant>`；⛔ **不要裸寫 `@team-<tenant>`**——那會被當成使用者帳號，且無 write 權者不會被指派）
4. 發 PR → CI 驗證（`validate-config` 一站式檢查） → merge → 自動部署
