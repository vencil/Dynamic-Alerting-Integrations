---
title: "conf.d 切片規格"
tags: [architecture, config, exporter, helm, deployment, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# conf.d 切片規格

> **Language / 語言：** **中文 (Current)** | [English](./conf-d-configmap-shards.en.md)

> ← [返回主文件](../architecture-and-design.md)

conf.d 切成 ConfigMap、掛進 exporter、解碼、回收的細節：切法、編碼規則、權限、告警處理與手動清理都在這裡。**決定了什麼、為什麼這樣選**在 [ADR-207](../adr/207-configuration-split-into-immutable-configmaps.md)；部署步驟在 [GitOps 部署指南](../integration/gitops-deployment.md)。

本頁的「assembler」是產生切片的命令 `da-guard confd-split`；「切片」是它產生的每一個不可變 ConfigMap。

節號與 ADR-207〈決策〉的項次相同：程式註解寫「ADR-207 §決策 第 7 點」時，決定在 ADR 的第 7 點，細節在本頁的 §7。第 3、4、6、8 點只在 ADR。

## 1. 拒收與換行

拒收的情況、結束碼與各自的理由見 [GitOps 部署指南 §3](../integration/gitops-deployment.md)。該表沒列的兩種：同一個 mapping 裡重複的 key 屬於 exporter 解不開的檔（結束碼 2）；一行以兩個以上的 CR 接 LF 結尾則是結束碼 1，理由見下。

512 KiB 計的是值的位元組總和，是 Kubernetes 單一 ConfigMap 上限（1 MiB）的一半。

切片裡存的是把行尾 CRLF 換成 LF 之後的內容，大小也以此計算。同一個 commit 會在三處切：開發者的工作目錄（pre-commit hook）、CI 的 checkout、tenant-api 寫入時產生器服務讀的 git 物件；它們的換行可能不同（Windows 上 `core.autocrlf=true` 的 clone 是 CRLF），統一後三處才切出相同的結果。一行結尾有多個 CR 時不能這樣換：YAML 把每個 CR 讀成一次換行，git commit 又會去掉其中一個，同一個檔會有幾種意思，所以直接拒收。

## 2. 切分算法

key 排序後，凡是 key 的 SHA-256 前 16 位元除以 64 餘 0，就在它之後切開，平均每組 64 個檔；一組超過 512 KiB 時從中間的 key 對半再切，直到每片都不超過。所以改一個檔的內容通常只讓它所在的那一片改名（那組若因超過大小而對半切過、這次又改變了切法，同組的其他片才跟著改名），增刪一個檔只影響前後的切片（那組若對半切過，中間的 key 會移動，可能整組改名）。

## 5. log-projection 產生器怎麼讀切片

Vector chart 的 log-projection 產生器（[ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.md)）跑在 Vector 的 namespace，而 projected volume 只能引用 pod 自己 namespace 的 ConfigMap，所以它經 API 讀：exporter chart 開了 `logProjectionReader` 時，另外渲染一份固定名字的索引 ConfigMap（預設 `threshold-config-index`，鍵 `configmaps.json` 是切片名稱的 JSON 陣列），以及只對索引與那些名稱有 `get` 的 Role，跨 namespace 綁給產生器的 service account。名稱只有掛載它們的這張 chart 知道，所以授權也由它給。產生器遇到同一個 key 出現在兩份切片裡就拒絕。

## 7. 舊切片的回收

擁有者由 exporter pod 的 init container 寫入，用的是 exporter 自己的映像與程式（旗標 `-own-shards`）。chart 值 `shardOwner.enabled`（預設開）可關掉整個機制，關掉後舊切片要自己清。

- **寫法**：以 server-side apply 寫入，每個 ReplicaSet 用自己的 field manager（`da-shard-owner-<ReplicaSet uid>`），所以擁有者會累加，部署步驟重新套用切片也不會清掉它們。
- **權限**：chart 建一個 ServiceAccount，token 只掛進 init container。Role 可以 `get` 該 namespace 的每個 ReplicaSet（名字帶雜湊，無法事先列出），並對清單上的切片 `patch` 與 `delete`。要 `delete` 是因為 `OwnerReferencesPermissionEnforcement` 准入控制（OpenShift 預設開）只讓能刪除物件的人改 `ownerReferences`。這等於讓 init container 能刪掉這幾片；沒開這個准入控制時，只有 `patch` 也做得到（寫一個不存在的擁有者）。chart 的 egress NetworkPolicy 因此對 API server 的埠放行（`shardOwner.apiServerEgress`，預設 443 與 6443）。
- **寫入失敗不擋 pod 啟動。** 每次 API 呼叫最多試三次；有一次三次都失敗後，其餘只試一次，免得啟動被拖上數分鐘；整個過程最多兩分鐘，沒輪到的切片算沒掛上。仍失敗時每片記一行日誌、以 0 結束。沒掛上的切片數由 exporter 以 `da_shard_owner_unowned_shards{replicaset}` 送出（讀不到為 -1）；同一個 ReplicaSet 沒有任何 pod 為 0 時，平台告警 `ConfigShardsNotOwned`（warning）觸發。

### 告警 ConfigShardsNotOwned

這些切片少了這個擁有者，會隨其他擁有者消失（完全沒有擁有者的則一直留著）。已在跑的容器不受影響；之後回滾到這一版，或較舊的 ReplicaSet 被清掉後這一版新起的 pod，可能找不到切片而停在建立中。先看 init container 的日誌（`kubectl logs <pod> -c shard-owner`），修好原因後重啟 Deployment，讓新 pod 再寫一次。

**`kubectl rollout undo` 之後的誤報**：Role 只列目前 release 的切片，退回的那一版若有不在其中的切片，它的 init container 會被拒，告警因此觸發。擁有者在那一版第一次上線時已寫入（當時沒有告警的話），切片不會提早消失。這時只重啟 Deployment 沒有用，而且會多出一個真的沒掛上擁有者的 ReplicaSet。先以該版的切片清單執行 `helm upgrade`，或用 `helm rollback` 回到該版的 release，讓 Role 換回；再重啟 Deployment，因為 pod 範本沒變時 Helm 不會換 pod，而沒掛上的切片數只在 pod 啟動時讀一次。

### 刪除或重建 Deployment

**刪除或重建 Deployment 會帶走所有切片**，包括目前在用的：`helm uninstall`、`kubectl delete`、Argo CD 的 `Replace=true,Force=true` 都是。回收完成前就重新套用時，同名的切片還帶著已消失的擁有者，可能再被回收。所以刪掉 Deployment 後，先自己刪掉這個前綴的切片（`kubectl delete configmap -l dynamic-alerting.io/config-shard=<前綴> --wait=true`），再重新套用切片、部署 chart。Argo CD 的 `Replace=true,Force=true` 在同一次 sync 裡先套用 ConfigMap 才重建 Deployment，避不開這個順序：sync 後若有切片不見，再 sync 一次（或開 self-heal）。

### 手動清理沒有擁有者的切片

**從未被 pod 掛過的切片不會被回收**，例如部署在 rollout 前就失敗時套用的那幾片。手動清理時，依 label 找出沒有 `ownerReferences` 的切片，並確認沒有 ReplicaSet 引用它（`kubectl get replicaset -o jsonpath='{..configMap.name}'` 列出所有被引用的名字）再刪：init container 寫入失敗時，在用的切片也可能沒有 `ownerReferences`。

## 9. 子目錄的編碼與解碼

- **編碼規則**：每一段路徑非空、只含 `[-._a-zA-Z0-9]`、不含 `..`、不以 `.` 開頭或結尾；整個 key 不超過 253 bytes；整組路徑不分大小寫比較時不得撞名。這樣 key 裡的 `..` 只可能是分隔符，解碼結果唯一；做不到唯一的拒收，不猜。
- **標記是唯一的判定依據。** 沒有標記的掛載原樣複製，所以平的檔名 `a..b.yaml` 不會被當成目錄。平的樹切出來沒有標記。標記只放在第一片：projected volume 的兩個來源有同名的 key 時，其中一個會被默默蓋掉。
- **chart 預設解碼**（`thresholdConfig.pathEncoded`，對應旗標 `-config-decode-dir`），平的與編碼的切片都能用。解碼目錄是 emptyDir，`sizeLimit` 由 chart 依切片數算出，下限 16 Mi。關掉它時 exporter 直接讀掛載點，遇到帶標記的掛載具名拒收、保留上一份設定（啟動時則失敗），不會把 `finance..db.yaml` 當成平的租戶檔。
- **解碼與讀取不交錯。** 解碼目錄必須是固定的真實目錄，因為 exporter 以絕對路徑記錄每個檔的狀態；只改寫內容有變的檔。解碼與重載用同一把鎖，kubelet 在讀取途中更新掛載點時會重讀，所以一次載入只看到一代內容。解碼中途失敗時不掃描，繼續服務記憶體裡的上一份設定。
- **Python 工具不自己解碼**：遇到標記時經 `da-guard confd-decode` 呼叫同一段 Go 解碼，`da-guard parse-tree` 則具名拒收帶標記的目錄。

用 chart 部署時掛載的內容不會變，每輪監看的解碼與掃描是白做的：1000 個約 800 bytes 的 key 沒有變更時，一輪解碼約十毫秒、4 MB 短期配置（`BenchmarkMaterializeUnchanged`）。

## 產出的物件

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

## GitOps 工具

用 Argo CD 或 Flux 時，把 assembler 的產物 commit 進 git，工具同步的就是 review 看過的內容。`da-tools init --deploy kustomize` 產生的就是這個形狀：產物在 `kustomize/base/rendered/`，namespace 與名稱前綴寫在 conf.d 旁的 `da-render.yaml`，附一個重切產物的 pre-commit hook；CI 在套用前重切一次、與提交的逐檔比對，不同就失敗。tenant-api 寫入這種 repo 時，把切片放進與 conf.d 變更相同的 commit（tenant-api chart 的 `confDir.configSubdir` 要指到 conf.d）。做法見 [GitOps CI 整合](../scenarios/gitops-ci-integration.md) §3.1。

這兩個工具自己渲染 chart，決策的第 4、7 點改由切片上的 annotation 處理（見〈產出的物件〉）：

- **先後順序**：Argo CD 的 `sync-wave: "-1"` 讓切片比 Deployment 早同步，只是省掉等待，不是必要條件（決策第 4 點）。所以 Flux 不另加 `dependsOn`，它也只能指向同種資源，而切片與 exporter 通常分屬 Kustomization 與 HelmRelease。
- **舊切片不隨 git 刪除**：舊切片從 git 消失時，開著 prune 的工具會立刻刪掉它，仍可回滾的版本就找不到切片。Argo CD 的 `Prune=false` 與 Flux 的 `prune: disabled` 擋住這件事，回收交給 §7；`IgnoreExtraneous` 讓舊切片還在時 Argo CD 不會一直顯示未同步。

## 實作位置

- 切片與編碼：`components/threshold-exporter/app/cmd/da-guard/confd_split.go`、`components/threshold-exporter/app/pkg/confdmount/`
- exporter 的解碼：`components/threshold-exporter/app/config_decode.go`
- 掛載、權限與索引：`helm/threshold-exporter/templates/`；init container 的程式在 `components/threshold-exporter/app/shard_owner.go`
