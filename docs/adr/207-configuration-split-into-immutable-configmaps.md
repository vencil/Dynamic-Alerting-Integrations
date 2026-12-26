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
updated_at: 2026-12-25
---

# ADR-207: 設定拆成多個不可變 ConfigMap，以滾動重啟換設定

> **Language / 語言：** **中文 (Current)** | [English](./207-configuration-split-into-immutable-configmaps.en.md)

## 狀態

**Accepted**（2026-12-06）

## 決策摘要

**threshold-exporter 在 Kubernetes 上的設定由一個命令產生：它讀整棵 conf.d，切成多個名稱帶內容雜湊、設成 `immutable: true` 的 ConfigMap（下稱切片），每片資料不超過 512 KiB，同時產生一份列出這些名稱的 helm values。exporter 的 pod 以一個 volume 掛上清單裡的全部切片；內容一變名稱就變，pod 範本跟著變，Deployment 滾動重啟換上新設定。chart 本身不產生承載 conf.d 的 ConfigMap，也不在 Kubernetes 上就地熱重載。**

## 背景

Kubernetes 對單一 ConfigMap 的資料上限是 1 MiB。平台支援的規模是 2500 個租戶：以合成的租戶設定（每個約 0.8 KB）估約 2 MB，以 repo 較大的範例租戶檔（約 2.5 KB）估約 6 MB，一個 ConfigMap 都裝不下。

只拆成多個還不夠，讀設定的元件必須知道這次有哪幾個。kustomize 的雜湊後綴只改寫同一棵 kustomize 樹裡的引用，傳不到 helm 部署的 Deployment；清單漏了一片，就少了那一部分租戶的閾值，而 Kubernetes 不會報錯。所以切片與它們的清單出自同一個命令。

另外，子目錄的 `_defaults.yaml` 要在線上生效，切片就得帶得動整棵分層的樹，這是〈決策〉第 9 點的由來。

## 決策

用語：

- **assembler**：產生切片與 values 的命令 `da-guard confd-split`。`da-guard` 是隨 da-tools 映像發佈的 Go 工具，與 exporter 同一個 Go module；`make configmap-assemble` 跑的也是它。
- **不可變 ConfigMap**：設了 `immutable: true` 的 ConfigMap，建立後內容不能改，只能刪掉。
- **projected volume**：Kubernetes 的一種 volume，把多個來源（這裡是多個 ConfigMap）合併掛到同一個目錄。Rule Pack 也這樣掛（[ADR-403](403-operator-native-integration-path.md)）。
- **server-side apply**：`kubectl apply --server-side`，由 API server 合併並記錄每個欄位由誰寫入。client-side apply 會把整個物件抄進 annotation，而 annotation 上限是 256 KiB，裝不下 512 KiB 的切片。
- **ReplicaSet**：Deployment 為每一版 pod 範本保留的物件；回滾就是回到其中一個。

具體分成九件事。

1. **assembler 是唯一入口，也是部署前的關卡。** 樹沒有整棵讀到、兩個檔宣告同一個租戶、單一檔案過大、路徑做不成合法的 key 時，它什麼都不寫，並點名檔案。列檔、判定重複租戶、產生 key 都用 exporter 讀設定的同一份程式碼，也不呼叫 kubectl，行尾一律換成 LF，所以同一個 commit 在開發者的工作目錄、CI 與 tenant-api 切出相同的結果（[細節](../design/conf-d-configmap-shards.md#1-拒收與換行)）。
2. **分組邊界由 key 決定，大小只決定要不要對半切。** 所以改一個檔的內容通常只讓它所在的那一片改名，增刪一個檔只影響前後的切片（那組若對半切過，可能整組改名），不會整串跟著變（[切法](../design/conf-d-configmap-shards.md#2-切分算法)）。
3. **名稱取內容雜湊。** 每片名為 `threshold-config-<雜湊>`，雜湊取自該片的全部 key 與內容，不含 namespace。內容沒變名稱就不變，重跑不會產生新物件。
4. **先建 ConfigMap，再升級 chart。** assembler 寫出 `configmaps.yaml`（切片）與 `values.yaml`（只含 `thresholdConfig.configMaps` 清單）。部署步驟先以 server-side apply 套用前者，再 `helm upgrade -f` 後者。順序反過來時，新 pod 會停在建立中、等 ConfigMap 出現後自己起來；風險在 `helm upgrade --wait`／`--atomic`，等不到就逾時、甚至自動回滾。
5. **讀設定的元件都由這份清單得知有哪些切片，每一片都必要。** exporter 的 Deployment 與 config-validation CronJob（chart 附的定時工作，對掛載的設定跑 `validate-config`）以同一份清單掛 projected volume，不設 `optional`：少一片，pod 就不會啟動，而不是帶著半棵樹啟動。清單為空時 chart 渲染失敗，訊息列出要做的步驟。

   跑在別的 namespace、掛不到這些切片的 log-projection 產生器（[ADR-405](405-tenants-query-their-own-logs-on-the-platform.md)）經 API 讀：exporter chart 另外渲染一份固定名字的索引，以及只准讀索引與那幾片的 Role。名稱只有掛載它們的這張 chart 知道，所以授權也由它給（[細節](../design/conf-d-configmap-shards.md#5-log-projection-產生器怎麼讀切片)）。
6. **滾動重啟的安全條件。** chart 預設 `replicaCount: 2`，固定 `maxUnavailable: 0`、`maxSurge: 1`，`replicaCount` 大於 1 時另有 PodDisruptionBudget（限制維護時可同時撤下的 pod 數）。新 pod 第一次載入失敗時程式結束、永遠不 ready，舊 pod 留著繼續服務，rollout 停住，不會自動回滾。個別檔案解不開時 exporter 會略過該檔、照常 ready，所以這種錯要靠第 1 點在部署前擋下。
7. **舊切片由 Kubernetes 的垃圾回收移除，保留到最後一個掛過它的 ReplicaSet 消失。** exporter 的每個 pod 有一個 init container（在主容器之前跑完的容器），把自己所屬的 ReplicaSet 加進它掛載的每個切片的 `ownerReferences`；一個物件的擁有者全部消失後，Kubernetes 就刪掉它。Deployment 只保留 `revisionHistoryLimit` 個舊 ReplicaSet（預設 10），所以保留以版數計，不是天數。

   例：第 1 版掛 `a`、`b`，第 2 版掛 `b`、`c`，第 3 版掛 `c`、`d`，`revisionHistoryLimit: 1`。第 3 版上線後第 1 版的 ReplicaSet 被清掉，`a` 只屬於它所以被回收，`b` 還屬於第 2 版所以留著。

   - **代價是 init container 能刪掉這幾片。** 寫擁有者需要對清單上的切片有 `patch`，在 OpenShift 這類環境還要 `delete`。token 只掛進 init container。
   - **寫入失敗不擋 pod 啟動**，改以告警 `ConfigShardsNotOwned` 說出來：這些切片可能比預期早消失，回滾到這一版時會找不到。

   權限、寫法、告警怎麼處理與 `kubectl rollout undo` 之後的誤報，見[規格 §7](../design/conf-d-configmap-shards.md#7-舊切片的回收)。
8. **其他寫入者與讀取者。** `da-tools patch-config` 改的是本機 conf.d 的檔案，不連叢集，改完走同一條部署流程。`batch-diagnose` 從 API 讀設定時，讀的是 exporter 的 Deployment 掛載的清單，不依 label 列出切片：等待回收的舊切片帶同一個 label（`dynamic-alerting.io/config-shard`，值是名稱前綴），照 label 讀會讀到舊值，同一個租戶也會出現好幾次。
9. **子目錄以路徑編碼的 key 帶過去，exporter 載入時解碼回目錄樹。** conf.d 可以分層（[ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)），但 ConfigMap 的 key 是平的、不能含 `/`。所以子目錄裡的檔以「相對路徑、`/` 寫成 `..`」當 key，另加一個標記 key `.da-confd-encoding`（內容 `path-v1`）。exporter 每次掃描前把掛載點的 key 解碼成一個真實目錄再讀，繼承、雜湊的結果與直接讀那棵樹相同。
   - **解不回唯一路徑的就拒收，不猜。** 標記是唯一的判定依據：沒有標記的掛載原樣複製，所以平的檔名 `a..b.yaml` 不會被當成目錄。
   - **一次載入只看到一代內容。** 解碼中途失敗時不掃描，繼續服務記憶體裡的上一份設定。
   - **解碼只有一份實作。** Python 工具遇到標記時呼叫同一段 Go 解碼。

   編碼規則、關掉解碼時的行為與解碼目錄的大小，見[規格 §9](../design/conf-d-configmap-shards.md#9-子目錄的編碼與解碼)。

### 範例

輸入是一棵兩個檔的樹：根目錄的 `_defaults.yaml` 與 `team/t1.yaml`。

```console
$ da-guard confd-split --config-dir conf.d --out-dir out
{"configmaps":["threshold-config-e2d97acbd4"],"files":2,"manifest":"out/configmaps.yaml","values":"out/values.yaml"}
```

`team/t1.yaml` 在切片裡的 key 是 `team..t1.yaml`（第 9 點）。`out/values.yaml` 就是交給 chart 的清單，chart 由它渲染出掛載：

```yaml
thresholdConfig:
  configMaps:
    - "threshold-config-e2d97acbd4"
```

完整的 ConfigMap 與掛載見[規格〈產出的物件〉](../design/conf-d-configmap-shards.md#產出的物件)。

### GitOps 工具

用 Argo CD 或 Flux 時，把 assembler 的產物 commit 進 git，工具同步的就是 review 看過的內容；CI 重切一次比對，不同就失敗。舊切片從 git 消失時不讓這些工具跟著刪，否則仍可回滾的版本就找不到切片，回收仍交給第 7 點。做法由切片上的 annotation 完成，見[規格〈GitOps 工具〉](../design/conf-d-configmap-shards.md#gitops-工具)。

## 後果與已知限制

- **改一個租戶也會重啟所有 exporter pod。** 換來的是一個 pod 在生命週期內只有一份設定，不必另外檢查各切片是否屬於同一代。切片邊界穩定只減少物件的更換，不減少重啟次數。
- **就地熱重載只剩自己掛載目錄或可變 ConfigMap 的部署。** exporter 的目錄監看與雜湊比對為此保留（[ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md) §7）；用 chart 部署時，每輪監看都是白做的，成本很小（[量測](../design/conf-d-configmap-shards.md#9-子目錄的編碼與解碼)）。
- **租戶設定不能寫在 helm values。** `thresholdConfig` 只收 `configMaps` 與 `pathEncoded`，`tenants`、`defaults`、`existingConfigMap` 等鍵由 values schema 拒收；從這些鍵搬到 conf.d 的做法見[從舊版 chart 搬到切片](../integration/gitops-deployment.md#從舊版-chart-搬到切片)。
- **超過 ReplicaSet 保留範圍的回滾會停住。** `kubectl rollout undo` 只能回到留著的 ReplicaSet，只要當時擁有者寫入成功，切片都在。`helm rollback` 依 helm 自己的 release 歷史，與 ReplicaSet 各算各的（`kubectl rollout restart` 只增加 ReplicaSet，沒改 pod 範本的升級只增加 release），可能回到切片已被回收的版本：新 pod 停在建立中，舊 pod 繼續服務。回到那種版本前，先以該版本的 conf.d 重跑 assembler 並套用。
- **刪除或重建 Deployment 會帶走所有切片**，包括目前在用的：`helm uninstall`、`kubectl delete`、Argo CD 的 `Replace=true,Force=true` 都是。回收完成前就重新套用，同名的切片可能再被回收，所以要照[規格 §7](../design/conf-d-configmap-shards.md#刪除或重建-deployment) 的順序做。
- **從未被 pod 掛過的切片不會被回收**，例如部署在 rollout 前就失敗時套用的那幾片，要[手動清理](../design/conf-d-configmap-shards.md#手動清理沒有擁有者的切片)。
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

## 相關

- [conf.d 切片規格](../design/conf-d-configmap-shards.md)：切法、編碼規則、權限、告警處理、手動清理與實作位置。
- [ADR-403](403-operator-native-integration-path.md)：Rule Pack 以 projected volume 掛載。
- [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)：conf.d 的目錄分層。
- [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md)：`_defaults.yaml` 繼承與熱重載用的雙重雜湊。
- [GitOps 部署指南](../integration/gitops-deployment.md)：實際的部署步驟。
