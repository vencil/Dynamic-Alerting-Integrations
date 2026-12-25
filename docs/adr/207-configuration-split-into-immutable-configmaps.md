---
title: "ADR-207: 設定拆成多個不可變 ConfigMap，以滾動重啟換設定"
tags: [adr, architecture, exporter, helm, deployment, conf.d]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-207
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-06
updated_at: 2026-12-24
---

# ADR-207: 設定拆成多個不可變 ConfigMap，以滾動重啟換設定

> **Language / 語言：** **中文 (Current)** | [English](./207-configuration-split-into-immutable-configmaps.en.md)

## 狀態

**Accepted**（2026-12-06）

## 決策

**threshold-exporter 在 Kubernetes 上的設定由一個命令產生：它讀整棵 conf.d，切成多個名稱帶內容雜湊、設成 `immutable: true` 的 ConfigMap（下稱切片），每片資料不超過 512 KiB，同時產生一份列出這些名稱的 helm values。exporter 的 pod 以一個 volume 掛上清單裡的全部切片；內容一變名稱就變，pod 範本跟著變，Deployment 滾動重啟換上新設定。chart 本身不產生承載 conf.d 的 ConfigMap，也不在 Kubernetes 上就地熱重載。**

用語：

- **assembler**：產生切片與 values 的命令 `da-guard confd-split`。`da-guard` 是隨 da-tools 映像發佈的 Go 工具，與 exporter 同一個 Go module；`make configmap-assemble` 跑的也是它。
- **不可變 ConfigMap**：設了 `immutable: true` 的 ConfigMap，建立後內容不能改，只能刪掉。
- **projected volume**：Kubernetes 的一種 volume，把多個來源（這裡是多個 ConfigMap）合併掛到同一個目錄。Rule Pack 也這樣掛（[ADR-403](403-operator-native-integration-path.md)）。
- **server-side apply**：`kubectl apply --server-side`，由 API server 合併並記錄每個欄位由誰寫入。client-side apply 會把整個物件抄進 annotation，而 annotation 上限是 256 KiB，裝不下 512 KiB 的切片。
- **ReplicaSet**：Deployment 為每一版 pod 範本保留的物件；回滾就是回到其中一個。

具體分成九件事。

1. **assembler 是唯一入口，也是部署前的關卡。** 下列情況它什麼都不寫，並點名檔案：
   - 結束碼 2：有檔讀不了或 exporter 解不開（例如 YAML 語法錯、同一個 mapping 裡重複的 key）。
   - 結束碼 1：兩個檔宣告同一個租戶、單一檔案超過 512 KiB、路徑做不成合法的 key（第 9 點）、整棵樹沒有設定檔，或一行以兩個以上的 CR 接 LF 結尾。

   列檔、判定重複租戶、產生 key 都用 exporter 讀設定的同一份程式碼，也不呼叫 kubectl，所以切片的內容只取決於 conf.d，不取決於執行它的機器。512 KiB 計的是值的位元組總和，是 Kubernetes 單一 ConfigMap 上限（1 MiB）的一半。

   切片裡存的是把行尾 CRLF 換成 LF 之後的內容，大小也以此計算。同一個 commit 會在三處切：開發者的工作目錄（pre-commit hook）、CI 的 checkout、tenant-api 寫入時產生器服務讀的 git 物件；它們的換行可能不同（Windows 上 `core.autocrlf=true` 的 clone 是 CRLF），統一後三處才切出相同的結果。一行結尾有多個 CR 時不能這樣換：YAML 把每個 CR 讀成一次換行，git commit 又會去掉其中一個，同一個檔會有幾種意思，所以直接拒收。
2. **分組邊界由 key 決定，大小只決定要不要對半切。** key 排序後，凡是 key 的 SHA-256 前 16 位元除以 64 餘 0，就在它之後切開，平均每組 64 個檔；一組超過 512 KiB 時從中間的 key 對半再切，直到每片都不超過。所以改一個檔的內容通常只讓它所在的那一片改名（那組若因超過大小而對半切過、這次又改變了切法，同組的其他片才跟著改名），增刪一個檔只影響前後的切片。
3. **名稱取內容雜湊。** 每片名為 `threshold-config-<雜湊>`，雜湊取自該片的全部 key 與內容，不含 namespace。內容沒變名稱就不變，重跑不會產生新物件。
4. **先建 ConfigMap，再升級 chart。** assembler 寫出 `configmaps.yaml`（切片）與 `values.yaml`（只含 `thresholdConfig.configMaps` 清單）。部署步驟先以 server-side apply 套用前者，再 `helm upgrade -f` 後者。順序反過來時，新 pod 會停在建立中、等 ConfigMap 出現後自己起來；風險在 `helm upgrade --wait`／`--atomic`，等不到就逾時、甚至自動回滾。
5. **讀設定的元件都由這份清單得知有哪些切片，每一片都必要。** exporter 的 Deployment 與 config-validation CronJob（chart 附的定時工作，對掛載的設定跑 `validate-config`）以同一份清單掛 projected volume，不設 `optional`：少一片，pod 就不會啟動，而不是帶著半棵樹啟動。清單為空時 chart 渲染失敗，訊息列出要做的步驟。

   Vector chart 的 log-projection 產生器（[ADR-405](405-tenants-query-their-own-logs-on-the-platform.md)）跑在 Vector 的 namespace，而 projected volume 只能引用 pod 自己 namespace 的 ConfigMap，所以它經 API 讀：exporter chart 開了 `logProjectionReader` 時，另外渲染一份固定名字的索引 ConfigMap（預設 `threshold-config-index`，鍵 `configmaps.json` 是切片名稱的 JSON 陣列），以及只對索引與那些名稱有 `get` 的 Role，跨 namespace 綁給產生器的 service account。名稱只有掛載它們的這張 chart 知道，所以授權也由它給。產生器遇到同一個 key 出現在兩份切片裡就拒絕。
6. **滾動重啟的安全條件。** chart 預設 `replicaCount: 2`，固定 `maxUnavailable: 0`、`maxSurge: 1`，`replicaCount` 大於 1 時另有 PodDisruptionBudget（限制維護時可同時撤下的 pod 數）。新 pod 第一次載入失敗時程式結束、永遠不 ready，舊 pod 留著繼續服務，rollout 停住，不會自動回滾。個別檔案解不開時 exporter 會略過該檔、照常 ready，所以這種錯要靠第 1 點在部署前擋下。
7. **舊切片由 Kubernetes 的垃圾回收移除，保留到最後一個掛過它的 ReplicaSet 消失。** exporter 的每個 pod 有一個 init container（在主容器之前跑完的容器），把自己所屬的 ReplicaSet 加進它掛載的每個切片的 `ownerReferences`；一個物件的擁有者全部消失後，Kubernetes 就刪掉它。Deployment 只保留 `revisionHistoryLimit` 個舊 ReplicaSet（預設 10），所以保留以版數計，不是天數。

   例：第 1 版掛 `a`、`b`，第 2 版掛 `b`、`c`，第 3 版掛 `c`、`d`，`revisionHistoryLimit: 1`。第 3 版上線後第 1 版的 ReplicaSet 被清掉，`a` 只屬於它所以被回收，`b` 還屬於第 2 版所以留著。

   - **寫法**：以 server-side apply 寫入，每個 ReplicaSet 用自己的 field manager（`da-shard-owner-<ReplicaSet uid>`），所以擁有者會累加，部署步驟重新套用切片也不會清掉它們。
   - **權限**：chart 建一個 ServiceAccount，token 只掛進 init container。Role 可以 `get` 該 namespace 的每個 ReplicaSet（名字帶雜湊，無法事先列出），並對清單上的切片 `patch` 與 `delete`。要 `delete` 是因為 `OwnerReferencesPermissionEnforcement` 准入控制（OpenShift 預設開）只讓能刪除物件的人改 `ownerReferences`。這等於讓 init container 能刪掉這幾片；沒開這個准入控制時，只有 `patch` 也做得到（寫一個不存在的擁有者）。chart 的 egress NetworkPolicy 因此對 API server 的埠放行（`shardOwner.apiServerEgress`，預設 443 與 6443）。
   - **寫入失敗不擋 pod 啟動。** 每次 API 呼叫最多試三次；有一次三次都失敗後，其餘只試一次，免得啟動被拖上數分鐘。仍失敗時記一行日誌、以 0 結束。沒掛上的切片數由 exporter 以 `da_shard_owner_unowned_shards{replicaset}` 送出（讀不到為 -1）；同一個 ReplicaSet 沒有任何 pod 為 0 時，平台告警 `ConfigShardsNotOwned`（warning）觸發。
   - **告警的後果**：這些切片少了這個擁有者，會隨其他擁有者消失（完全沒有擁有者的則一直留著）。已在跑的容器不受影響；之後回滾到這一版，或較舊的 ReplicaSet 被清掉後這一版新起的 pod，可能找不到切片而停在建立中。先看 init container 的日誌（`kubectl logs <pod> -c shard-owner`），修好原因後重啟 Deployment，讓新 pod 再寫一次。
   - **`kubectl rollout undo` 之後的誤報**：Role 只列目前 release 的切片，退回的那一版若有不在其中的切片，它的 init container 會被拒，告警因此觸發。擁有者在那一版第一次上線時已寫入（當時沒有告警的話），切片不會提早消失。這時只重啟 Deployment 沒有用，而且會多出一個真的沒掛上擁有者的 ReplicaSet。先以該版的切片清單執行 `helm upgrade`，或用 `helm rollback` 回到該版的 release，讓 Role 換回；再重啟 Deployment，因為 pod 範本沒變時 Helm 不會換 pod，而沒掛上的切片數只在 pod 啟動時讀一次。

   chart 值 `shardOwner.enabled`（預設開）可關掉整個機制，關掉後舊切片要自己清。
8. **其他寫入者與讀取者。** `da-tools patch-config` 改的是本機 conf.d 的檔案，不連叢集，改完走同一條部署流程。`batch-diagnose` 從 API 讀設定時，讀的是 exporter 的 Deployment 掛載的清單，不依 label 列出切片：等待回收的舊切片帶同一個 label（`dynamic-alerting.io/config-shard`，值是名稱前綴），照 label 讀會讀到舊值，同一個租戶也會出現好幾次。
9. **子目錄以路徑編碼的 key 帶過去，exporter 載入時解碼回目錄樹。** conf.d 可以分層（[ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)），但 ConfigMap 的 key 是平的、不能含 `/`。所以子目錄裡的檔以「相對路徑、`/` 寫成 `..`」當 key，另加一個標記 key `.da-confd-encoding`（內容 `path-v1`）。exporter 每次掃描前把掛載點的 key 解碼成一個真實目錄再讀，繼承、雜湊的結果與直接讀那棵樹相同。
   - **編碼規則**：每一段路徑非空、只含 `[-._a-zA-Z0-9]`、不含 `..`、不以 `.` 開頭或結尾；整個 key 不超過 253 bytes；整組路徑不分大小寫比較時不得撞名。這樣 key 裡的 `..` 只可能是分隔符，解碼結果唯一；做不到唯一的拒收，不猜。
   - **標記是唯一的判定依據。** 沒有標記的掛載原樣複製，所以平的檔名 `a..b.yaml` 不會被當成目錄。平的樹切出來沒有標記。標記只放在第一片：projected volume 的兩個來源有同名的 key 時，其中一個會被默默蓋掉。
   - **chart 預設解碼**（`thresholdConfig.pathEncoded`，對應旗標 `-config-decode-dir`），平的與編碼的切片都能用。解碼目錄是 emptyDir，`sizeLimit` 由 chart 依切片數算出，下限 16 Mi。關掉它時 exporter 直接讀掛載點，遇到帶標記的掛載具名拒收、保留上一份設定（啟動時則失敗），不會把 `finance..db.yaml` 當成平的租戶檔。
   - **解碼與讀取不交錯。** 解碼目錄必須是固定的真實目錄，因為 exporter 以絕對路徑記錄每個檔的狀態；只改寫內容有變的檔。解碼與重載用同一把鎖，kubelet 在讀取途中更新掛載點時會重讀，所以一次載入只看到一代內容。解碼中途失敗時不掃描，繼續服務記憶體裡的上一份設定。
   - **Python 工具不自己解碼**：遇到標記時經 `da-guard confd-decode` 呼叫同一段 Go 解碼，`da-guard parse-tree` 則具名拒收帶標記的目錄。

### 範例

輸入是一棵兩個檔的樹：根目錄的 `_defaults.yaml` 與 `team/t1.yaml`。

```console
$ da-guard confd-split --config-dir conf.d --out-dir out
{"configmaps":["threshold-config-e2d97acbd4"],"files":2,"manifest":"out/configmaps.yaml","values":"out/values.yaml"}
```

`out/configmaps.yaml`（值的內容省略；多片時以 `---` 分隔）與 `out/values.yaml`：

```yaml
apiVersion: v1
data:
  .da-confd-encoding: path-v1
  _defaults.yaml: |
    # ...
  team..t1.yaml: |
    # ...
immutable: true
kind: ConfigMap
metadata:
  annotations:
    argocd.argoproj.io/compare-options: IgnoreExtraneous
    argocd.argoproj.io/sync-options: ServerSideApply=true,Prune=false
    argocd.argoproj.io/sync-wave: "-1"
    kustomize.toolkit.fluxcd.io/prune: disabled
  labels:
    dynamic-alerting.io/config-shard: threshold-config
  name: threshold-config-e2d97acbd4
  namespace: monitoring
```

```yaml
thresholdConfig:
  configMaps:
    - "threshold-config-e2d97acbd4"
```

chart 由這份清單渲染出的 volume：

```yaml
- name: config
  projected:
    sources:
    - configMap:
        name: "threshold-config-e2d97acbd4"
```

`--name` 換掉名稱前綴（預設 `threshold-config`），`--namespace` 換掉 manifest 的 namespace（預設 `monitoring`），要與 chart 的 release 相同。

### GitOps 工具

用 Argo CD 或 Flux 時，把 assembler 的產物 commit 進 git，工具同步的就是 review 看過的內容。`da-tools init --deploy kustomize` 產生的就是這個形狀：產物在 `kustomize/base/rendered/`，namespace 與名稱前綴寫在 conf.d 旁的 `da-render.yaml`，附一個重切產物的 pre-commit hook；CI 在套用前重切一次、與提交的逐檔比對，不同就失敗。tenant-api 寫入這種 repo 時，把切片放進與 conf.d 變更相同的 commit（tenant-api chart 的 `confDir.configSubdir` 要指到 conf.d）。做法見 [GitOps CI 整合](../scenarios/gitops-ci-integration.md) §3.1。

這兩個工具自己渲染 chart，第 4、7 點改由切片上的 annotation 處理（見上面的範例）：

- **先後順序**：Argo CD 的 `sync-wave: "-1"` 讓切片比 Deployment 早同步，只是省掉等待，不是必要條件（第 4 點）。所以 Flux 不另加 `dependsOn`，它也只能指向同種資源，而切片與 exporter 通常分屬 Kustomization 與 HelmRelease。
- **舊切片不隨 git 刪除**：舊切片從 git 消失時，開著 prune 的工具會立刻刪掉它，仍可回滾的版本就找不到切片。Argo CD 的 `Prune=false` 與 Flux 的 `prune: disabled` 擋住這件事，回收交給第 7 點；`IgnoreExtraneous` 讓舊切片還在時 Argo CD 不會一直顯示未同步。

## 背景

Kubernetes 對單一 ConfigMap 的資料上限是 1 MiB。平台支援的規模是 2500 個租戶：以合成的租戶設定（每個約 0.8 KB）估約 2 MB，以 repo 較大的範例租戶檔（約 2.5 KB）估約 6 MB，一個 ConfigMap 都裝不下。

只拆成多個還不夠，讀設定的元件必須知道這次有哪幾個。kustomize 的雜湊後綴只改寫同一棵 kustomize 樹裡的引用，傳不到 helm 部署的 Deployment；清單漏了一片，就少了那一部分租戶的閾值，而 Kubernetes 不會報錯。所以切片與它們的清單出自同一個命令。

另外，子目錄的 `_defaults.yaml` 要在線上生效，切片就得帶得動整棵分層的樹，這是第 9 點的由來。

## 後果與已知限制

- **改一個租戶也會重啟所有 exporter pod。** 換來的是一個 pod 在生命週期內只有一份設定，不必另外檢查各切片是否屬於同一代。切片邊界穩定只減少物件的更換，不減少重啟次數。
- **就地熱重載只剩自己掛載目錄或可變 ConfigMap 的部署。** exporter 的目錄監看與雜湊比對為此保留（[ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md) §7）；用 chart 部署時，每輪監看的解碼與掃描是白做的：1000 個約 800 bytes 的 key 沒有變更時，一輪解碼約十毫秒、4 MB 短期配置（`BenchmarkMaterializeUnchanged`）。
- **租戶設定不能寫在 helm values。** `thresholdConfig` 只收 `configMaps` 與 `pathEncoded`，`tenants`、`defaults`、`existingConfigMap` 等鍵由 values schema 拒收；從這些鍵搬到 conf.d 的做法見[遷移指南](../migration-guide.md)〈chart 不再產生 ConfigMap〉。
- **超過 ReplicaSet 保留範圍的回滾會停住。** `kubectl rollout undo` 只能回到留著的 ReplicaSet，只要當時擁有者寫入成功，切片都在。`helm rollback` 依 helm 自己的 release 歷史，與 ReplicaSet 各算各的（`kubectl rollout restart` 只增加 ReplicaSet，沒改 pod 範本的升級只增加 release），可能回到切片已被回收的版本：新 pod 停在建立中，舊 pod 繼續服務。回到那種版本前，先以該版本的 conf.d 重跑 assembler 並套用。
- **刪除或重建 Deployment 會帶走所有切片**，包括目前在用的：`helm uninstall`、`kubectl delete`、Argo CD 的 `Replace=true,Force=true` 都是。回收完成前就重新套用時，同名的切片還帶著已消失的擁有者，可能再被回收。所以刪掉 Deployment 後，先自己刪掉這個前綴的切片（`kubectl delete configmap -l dynamic-alerting.io/config-shard=<前綴> --wait=true`），再重新套用切片、部署 chart。Argo CD 的 `Replace=true,Force=true` 在同一次 sync 裡先套用 ConfigMap 才重建 Deployment，避不開這個順序：sync 後若有切片不見，再 sync 一次（或開 self-heal）。
- **從未被 pod 掛過的切片不會被回收**，例如部署在 rollout 前就失敗時套用的那幾片。手動清理時，依 label 找出沒有 `ownerReferences` 的切片，並確認沒有 ReplicaSet 引用它（`kubectl get replicaset -o jsonpath='{..configMap.name}'` 列出所有被引用的名字）再刪：init container 寫入失敗時，在用的切片也可能沒有 `ownerReferences`。
- **單一檔案不能超過 512 KiB。** repo 的範例租戶檔都不到 3 KB，所以碰到上限通常是設定寫錯，不是容量問題。
- **GitOps 的 repo 多一份產物。** 每次改 conf.d 都要連重切的結果一起 commit；換來的是 Argo CD、Flux 不需要外掛。
- **`make sharded-assemble` 是另一件事**：它把多個來源合併成一個 conf.d 目錄，不產生 ConfigMap；要部署時再對那個目錄跑 assembler。

## 考慮過的替代方案

換設定與切分的方式：

| 選項 | 為什麼沒選 |
|---|---|
| 固定數量的切片，就地更新，加「各切片屬於同一代」的檢查 | kubelet 對每個來源各自從快取讀，同一次更新可能新舊混雜，檢查非做不可；切片數還要在 assembler、chart、CronJob 之間一致 |
| 依序填滿 512 KiB 再開下一片 | 一個檔變大或變小，後面每一片都跟著改名 |
| 依 `hash(路徑) mod N` 分配 | N 一變幾乎所有檔都換切片，diff 失去可讀性 |
| 整棵樹壓縮後放 `binaryData` | 範例 conf.d 以 gzip 只壓縮約 2.5 倍，照這個比例 6 MB 的樹壓完仍超過 1 MiB；diff 變成不可讀的二進位 |
| exporter 直接向 API server 讀 ConfigMap | 多一條讀取路徑與一組權限，仍要另外解決「各物件屬於同一代」 |
| git-sync、OCI 映像卷、HTTP 設定包 | 多一個元件、憑證或 repo 存取權限；映像卷還要求較新的 Kubernetes |
| 叢集內的 controller 代為切片（prometheus-operator 的做法） | 多一個要部署與維運的元件；平台沒有 operator |

由誰產生：

| 選項 | 為什麼沒選 |
|---|---|
| kustomize 的 `configMapGenerator` | `files:` 清單要手寫、會與 conf.d 漂移；不依大小切片；雜湊後綴傳不到 helm 部署的 Deployment，把 Deployment 也搬進 kustomize 仍卡在單一 ConfigMap 的 1 MiB |
| chart 從 values 渲染切片 | 租戶設定要整份塞進 values，helm 存 release 的 Secret 也受 1 MiB 上限 |
| 以 Python 加 `kubectl create configmap` 產生 | 列檔、重複租戶、key 規則各有一份與 exporter 平行的實作；輸出格式隨客戶機器上的 kubectl 版本而變 |

帶子目錄的方式：

| 選項 | 為什麼沒選 |
|---|---|
| 部署時把每個租戶的有效設定攤平成頂層檔 | 線上讀的不再是 repo 裡的原檔，繼承與雜湊要在組裝端重算一份，會和 exporter 的算法分岔 |
| 部署時擋下分層的樹 | 等於宣告分層不能部署 |
| ConfigMap `items` 的 `path` 掛出子目錄 | 掛出的子目錄是 symlink，exporter 的掃描不跟 symlink 目錄 |
| 在記憶體裡把 key 當成虛擬目錄 | 重載流程有多處在掃描後以絕對路徑回磁碟讀檔，要逐處改寫；寫成真實目錄只動掃描前一步 |

舊切片的回收：

| 選項 | 為什麼沒選 |
|---|---|
| 保留固定天數，再由部署步驟刪除 | 重新套用不會更新 `creationTimestamp`，天數無從起算；回滾能回到第幾版也取決於版數，不是時間；依 label 批次刪除的權限（`deletecollection`）又不能限定名字，等於能刪該 namespace 的每個 ConfigMap |
| 由部署步驟（CI）寫入 `ownerReferences` | 需要 ReplicaSet 的 uid，而它在 `helm upgrade` 之後才建立；Argo CD、Flux 部署時也沒有這一步 |
| 叢集內的 CronJob 定期刪除未被引用的切片 | 多一個有刪除權的常駐元件，還要自己判斷哪些版本仍可回滾，重做 Deployment 控制器已經在做的事 |

log-projection 產生器的讀法：

| 選項 | 為什麼沒選 |
|---|---|
| 也掛載切片 | 產生器得搬進 exporter 的 namespace，Vector chart 就要在別人的 namespace 擁有工作負載 |
| Role 依 label 或 `list` 授權 | RBAC 沒有 label 條件，`resourceNames` 也綁不住會變的名字；給 `list` 等於讀得到那個 namespace 的每個 ConfigMap |
| Vector chart 的 values 也帶一份切片清單 | 每次改設定都要連 Vector 一起升級，漏了就一直讀舊的，舊切片回收後就讀不到 |

## 實作位置

- 切片與編碼：`components/threshold-exporter/app/cmd/da-guard/confd_split.go`、`components/threshold-exporter/app/pkg/confdmount/`
- exporter 的解碼：`components/threshold-exporter/app/config_decode.go`
- 掛載、權限與索引：`helm/threshold-exporter/templates/`；init container 的腳本在 `helm/threshold-exporter/files/shard-owner.sh`

## 相關

- [ADR-403](403-operator-native-integration-path.md)：Rule Pack 以 projected volume 掛載。
- [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)：conf.d 的目錄分層。
- [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md)：`_defaults.yaml` 繼承與熱重載用的雙重雜湊。
- [GitOps 部署指南](../integration/gitops-deployment.md)：實際的部署步驟。
