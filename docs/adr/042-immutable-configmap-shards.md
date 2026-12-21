---
title: "ADR-042: 設定拆成多個不可變 ConfigMap，以滾動重啟換設定"
tags: [adr, architecture, exporter, helm, deployment, conf.d]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-042
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-06
updated_at: 2026-12-13
---

# ADR-042: 設定拆成多個不可變 ConfigMap，以滾動重啟換設定

> **Language / 語言：** **中文 (Current)** | [English](./042-immutable-configmap-shards.en.md)

## 狀態

✅ **Accepted**（2026-12-06）；2026-12-07 修訂：assembler 定為 Go 工具 `da-guard` 的子命令 `confd-split`，Python 的 `configmap_assemble.py` 與單一 ConfigMap 的輸出一起退場。2026-12-09 修訂：Vector 的 log-projection 產生器不掛載切片，改經 exporter chart 建的索引 ConfigMap 讀取（見第 5 點）；舊切片不以天數寬限再由部署步驟刪除，改掛在掛載它的 ReplicaSet 下、由 Kubernetes 的垃圾回收移除（見第 7 點）。2026-12-10 修訂：讀取者讀 exporter 的 Deployment 掛載的清單，不依 label 列出切片（見第 8 點）。2026-12-11 修訂：GitOps 的切片不靠 Flux `dependsOn` 排序，Pod 會等它掛載的 ConfigMap 出現（見下面 Argo CD、Flux 一段）；`--deploy kustomize` 的 base 改為提交 assembler 的產物。2026-12-12 修訂：chart 不再自己渲染 ConfigMap，清單必填（見第 5 點與「breaking」一段）。2026-12-13 修訂：切片的內容是換行正規化後的位元組，單檔上限量的是正規化後的大小（見第 1 點）。2026-12-13 修訂：init container 寫不成擁有者時有 metric 與告警（第 7 點）。已實作：本篇各件都已合入 main，threshold-exporter chart、`da-tools`、exporter 映像與 tenant-api 映像（第 5 點的 log-projection 產生器）尚待同一輪發版。[ADR-016](016-conf-d-directory-hierarchy-mixed-mode.md) §決策 第 5 點 與 [ADR-017](017-defaults-yaml-inheritance-dual-hash.md) 對 Kubernetes 上熱重載的描述已照本篇修訂。

## 決策

**threshold-exporter 在 Kubernetes 上的設定，由 assembler 這一個入口產生：讀整棵 conf.d，切成多個名稱帶內容雜湊、設成 `immutable: true` 的 ConfigMap，每片資料不超過 512 KiB，同時產生一份列出這些名稱的 helm values 片段。叢集裡讀設定的元件一律以一個 projected volume 掛上清單裡的全部 ConfigMap；名稱一變 pod spec 就變，Deployment 滾動重啟換上新設定。kustomize 的 `configMapGenerator` 與 chart 從 values 渲染 ConfigMap 這兩條路退場。**

用語：

- **assembler**：產生切片與 values 片段的命令 `da-guard confd-split`。`da-guard` 是隨 da-tools 映像發佈的 Go 工具，與 exporter 同一個 Go module。
- **不可變 ConfigMap**：設了 `immutable: true` 的 ConfigMap。建立後內容不能改，只能刪掉；kubelet 不再追蹤它的變化。
- **Projected volume（投影卷）**：Kubernetes 的一種 volume，把多個來源（這裡是多個 ConfigMap）合併掛到同一個目錄。平台的 Rule Pack 已經這樣掛（[ADR-008](008-operator-native-integration-path.md)）。
- **滾動重啟**：Deployment 的 pod 範本一改，Kubernetes 逐一以新 pod 取代舊 pod。
- **Server-side apply**：由 API server 合併並記錄欄位歸屬的 `kubectl apply --server-side`。
- **PodDisruptionBudget**：限制同時有多少 pod 可以因維護而被撤下的物件。
- **config-validation CronJob**：chart 附的定時工作，對掛載的設定跑 `validate-config`。

具體分成八件事。

1. **assembler 是唯一入口，也是解析的關卡。** 它讀整棵 conf.d，以 [ADR-016](016-conf-d-directory-hierarchy-mixed-mode.md) §決策 第 5 點 的路徑編碼產生 key。一個檔 exporter 讀不了（YAML 語法錯、同一個 mapping 裡寫了兩次的 key），就結束碼 2、點名該檔，什麼都不寫，這是所有 conf.d 工具共用的拒收；兩個檔宣告同一個租戶、或單一檔案超過 512 KiB，則結束碼 1、點名，同樣什麼都不寫。列出哪些檔、判定重複租戶、產生 key，用的都是 exporter 讀設定的同一份程式碼；名稱、label 與 key 的合法性照 Kubernetes 自己的驗證程式（`k8s.io/apimachinery`）；manifest 由 kubectl 輸出 YAML 用的同一個程式庫（`sigs.k8s.io/yaml`）序列化，不呼叫 kubectl。所以切片的內容只取決於 conf.d，不取決於執行它的機器上裝了哪一版 kubectl。512 KiB 計的是值的位元組總和，與 Kubernetes 驗證 ConfigMap 大小的算法相同。切片的值是讀到的位元組把換行正規化之後的結果：行尾的 CRLF 換成 LF，後面沒有 LF 的 CR 不動；一行以兩個以上 CR 接 LF 結尾的檔則結束碼 1、點名、什麼都不寫——YAML 把每個 CR 都讀成換行，而 git commit 文字檔時會去掉 LF 前的一個 CR，同一個檔在工作目錄與 commit 裡意思不同，收成一個 LF 又是第三種（兩個不同的租戶 ID 可能變成同一個），所以在源頭擋下；512 KiB 量的也是正規化後的大小，超過時錯誤訊息標明這一點，讀到的大小不同時一併列出。原因：同一個 commit 會在三處切——開發者的工作目錄（pre-commit hook）、CI 的 checkout、產生器服務處理帶 `render` 的判定請求時讀的 git 物件，也就是 tenant-api 每筆寫入時把切片和 conf.d 的變更放進同一個 commit 用的那一份（與第 5 點的 log-projection 產生器無關）——三處的換行可能不同（Windows 上 `core.autocrlf=true` 的 clone 是 CRLF），正規化後三處切出相同的切片。
2. **分組邊界由 key 決定，大小只決定要不要對半切。** key 排序後，凡是 key 的 SHA-256 前 16 位元除以 64 餘 0，就在它之後切開成一組，平均每組 64 個檔。一組超過 512 KiB 時從中間的 key 對半再切，直到每片都不超過。分組邊界只看 key，所以改一個檔的內容只會讓同一組 key 裡的切片改名：通常就是它所在的那一片；只有那組因為超過 512 KiB 而對半切過、這次修改又改變了切法時，同組的其他片才跟著改名。增刪一個檔只影響它前後的切片。路徑編碼的標記 key（`.da-confd-encoding`）只放在第一片：projected volume 各來源若有同名的 key，其中一個會被默默蓋掉。
3. **名稱取內容雜湊。** 每片名為 `threshold-config-<雜湊>`，雜湊取自該片排序後的全部 key 與內容。內容沒變的切片名稱不變，重跑 assembler 不會產生新物件。
4. **helm values 片段，先建 ConfigMap 再升級。** assembler 另寫一份 values 檔，只含 `thresholdConfig.configMaps: [<名稱>, …]`。部署步驟先以 server-side apply 建立這些 ConfigMap，再 `helm upgrade -f <該檔>`。順序反過來時，新 pod 會停在建立中、等 ConfigMap 出現後自己起來；風險在 `helm upgrade --wait`／`--atomic`，等不到就逾時、甚至自動回滾。
5. **讀設定的元件都掛同一個 projected volume，每個來源都必要。** exporter 的 Deployment 與 config-validation CronJob 都以這份清單掛 projected volume，每個名稱一個來源、不設 `optional`。少一片，pod 就不會啟動，而不是帶著半棵樹啟動。清單為空時 chart 渲染失敗，訊息列出 assembler、套用、升級三步；chart 本身不渲染任何承載 conf.d 的 ConfigMap。`checksum/config` annotation 拿掉：名稱本身就帶雜湊。Vector chart 的 log-projection 產生器跑在 Vector 的 namespace，projected volume 只能引用 pod 自己 namespace 的 ConfigMap，所以它不掛載，而是經 API 讀：exporter chart 開了 `logProjectionReader` 時，另外渲染一份固定名字的索引 ConfigMap（預設 `threshold-config-index`，鍵 `configmaps.json` 是所掛名稱的 JSON 陣列、依掛載順序），以及只對索引與那些名稱有 `get` 的 Role，跨 namespace 綁給產生器的 service account。產生器讀索引、再逐一讀清單上的 ConfigMap，同一個 key 出現在兩份裡就拒絕。名稱只有掛載它們的這張 chart 寫得出來，所以授權也由它給。exporter 解碼用的 emptyDir，`sizeLimit` 由 chart 依清單長度算出，下限 16 Mi。
6. **滾動重啟的安全條件。** 維持 chart 預設的 `replicaCount: 2`、模板固定的 `maxUnavailable: 0`、`maxSurge: 1`，以及 `replicaCount > 1` 時的 PodDisruptionBudget。新 pod 第一次載入失敗時程式結束，pod 反覆重啟、永遠不 ready，舊 pod 因 `maxUnavailable: 0` 留著繼續服務，rollout 停在那裡直到逾時，不會自動回滾。個別檔案解析失敗時 exporter 略過該檔、照常 ready；這在部署前已由第 1 件事擋下。
7. **舊切片由 Kubernetes 的垃圾回收移除，保留的範圍就是 ReplicaSet 的保留範圍。** assembler 給每片加上 label `dynamic-alerting.io/config-shard`，值是名稱的前綴（預設 `threshold-config`）。exporter 的每個 pod 有一個 init container（在主容器之前跑完的容器），把自己所屬的 ReplicaSet（Deployment 每一版 pod 模板對應的物件）加進它掛載的每個切片的 `ownerReferences`。Kubernetes 的垃圾回收在一個物件的擁有者全部消失後刪掉它，所以一個切片在最後一個掛過它的 ReplicaSet 被 Deployment 的 `revisionHistoryLimit`（預設 10）清掉時跟著消失。`kubectl rollout undo` 只能回到留著的 ReplicaSet，所以它做得到的回滾都找得到切片。`helm rollback`（Deployment 由 helm 管，這是主要的回滾方式）依 helm 自己存的 release 歷史（`--history-max`，預設 10），與 ReplicaSet 的保留各算各的：`kubectl rollout restart` 只增加 ReplicaSet、不增加 release，沒改 pod 模板的升級只增加 release。回到一個 ReplicaSet 已被清掉的 release 前，先重跑該版本的 assembler、重新套用它的切片（見下面的「後果」）。保留以版數計，不是天數。

   寫法：以 server-side apply 寫入，每個 ReplicaSet 用自己的 field manager（`da-shard-owner-<ReplicaSet uid>`），擁有者因此累加；同一個 ReplicaSet 的 pod 重寫是同一筆；部署步驟重新套用切片時不帶 `ownerReferences`，也不會清掉它們。權限：chart 建一個 ServiceAccount，Role 只能 `get` ReplicaSet（ReplicaSet 的名字帶雜湊、無法事先列出，所以涵蓋該 namespace 的每個 ReplicaSet，讀得到它們的 pod 模板），以及對清單上的那幾個名字 `patch` 與 `delete`。`delete` 是 Kubernetes 的 `OwnerReferencesPermissionEnforcement` 准入控制（OpenShift 預設開）改 `ownerReferences` 時的要求，少了它每次寫入都被拒。它讓 init container 能直接刪掉這幾個切片；在沒開這個准入控制的叢集上，只有 `patch` 也已經能讓它們被刪：寫一個不存在的擁有者即可。token 只掛進 init container，exporter 本身拿不到。chart 的 egress NetworkPolicy 同時對 API server 的埠（`shardOwner.apiServerEgress`，預設 443 與 6443）放行。init container 每次 API 呼叫最多試三次（有一次三次都失敗後，其餘只試一次：那不是暫時性錯誤，不讓 pod 啟動被拖上數分鐘），仍失敗時記一行日誌、以 0 結束，不擋 pod 啟動，並把沒掛上擁有者的切片數與 ReplicaSet 寫進與 exporter 共用的 emptyDir；exporter 啟動時讀它，送出 `da_shard_owner_unowned_shards{replicaset}`（讀不到為 -1），同一個 ReplicaSet 沒有任何 pod 為 0 時平台告警 `ConfigShardsNotOwned`（warning）觸發。沒掛上擁有者的後果：那些切片少了這個擁有者，仍由其他擁有者留著（沒有擁有者就永遠不刪），隨最後一個擁有者消失；之後回滾到這一版，或這一版仍在用時較舊的 ReplicaSet 被清掉（例如調低 `revisionHistoryLimit`）後它新起的 pod，都會找不到，已在跑的容器不受影響。chart 值 `shardOwner.enabled`（預設開）關掉它；只在有切片清單時生效。

   例：第 1 版掛 `a`、`b`，第 2 版掛 `b`、`c`，第 3 版掛 `c`、`d`，`revisionHistoryLimit: 1`。第 3 版上線後第 1 版的 ReplicaSet 被清掉，`a` 只屬於它所以被回收，`b` 還屬於第 2 版所以留著；再把上限調成 0，第 2 版被清掉，`b` 跟著被回收；刪掉 Deployment 後全部回收。

8. **其他寫入者與讀取者。** `da-tools patch-config` 不 patch ConfigMap（它不可變、名稱也不固定），而是修改 conf.d 的檔案、經同一條部署流程送出。向 API 讀設定的命令列工具（`batch_diagnose`）不讀固定名稱 `threshold-config`，而是讀 exporter 的 Deployment 以 `config` volume 掛載的 ConfigMap 清單，不依第 7 件事的 label 列出：等垃圾回收的舊切片也帶同一個 label，照 label 讀會讀到舊值，同一個租戶也會出現好幾次。讀的是 pod 模板，所以 rollout 進行中讀到的是新版本的清單。`analyze_rule_pack_gaps` 與 `gitops-check` 只讀本機的檔案，不受影響。

產生切片（以兩個檔的樹為例，名稱隨檔案內容而異；`out/configmaps.yaml` 是各切片的 manifest，多片時以 `---` 分隔）：

```console
$ da-guard confd-split --config-dir conf.d --out-dir out
{"configmaps":["threshold-config-e2d97acbd4"],"files":2,"manifest":"out/configmaps.yaml","values":"out/values.yaml"}
```

`--name` 換掉名稱前綴（預設 `threshold-config`），`--namespace` 換掉 manifest 裡的 namespace（預設 `monitoring`）；namespace 不進雜湊，換了名稱不變。

部署步驟的形狀（values 片段是 assembler 寫出的格式，volume 是 chart 讀到它時渲染的形狀；切片名稱為示意）：

```yaml
# assembler 寫出的 values 片段
thresholdConfig:
  configMaps:
    - "threshold-config-3f9a1c2b7d"
    - "threshold-config-8e04d6a1f2"

# chart 渲染出的 volume
volumes:
  - name: config
    projected:
      sources:
        - configMap: {name: threshold-config-3f9a1c2b7d}
        - configMap: {name: threshold-config-8e04d6a1f2}
```

### GitOps 工具

用 Argo CD 或 Flux 的使用者，把 assembler 的產物（各切片的 manifest 與 values 片段）commit 進 git；CI 重跑 assembler 比對，產物與 conf.d 不一致就擋下。`da-tools init --deploy kustomize` 產生的就是這個形狀：產物放在 `kustomize/base/rendered/`，base 只列它的 `configmaps.yaml`，另附一個重切產物的 pre-commit hook。這兩個工具自己渲染 chart、不跑 `helm upgrade`，所以第 4、7 件事改這樣做：

- **先建 ConfigMap。** assembler 給切片加上 Argo CD 的 `argocd.argoproj.io/sync-wave: "-1"`，讓它們比 Deployment 早同步。這個順序只是省掉等待，不是必要條件：先到的 Deployment 起的新 pod 會停在建立中、等 ConfigMap 出現後自己起來，舊 pod 照常服務（第 4 件事）。所以 Flux 不另加 `dependsOn`：它只能指向同種資源（Kustomization 等 Kustomization、HelmRelease 等 HelmRelease），而切片與 exporter 通常分屬 Kustomization 與 HelmRelease。
- **舊切片不被 prune 立即刪掉。** 舊切片從 git 消失時，開著 prune 的工具會立刻刪除它，關著就永遠不刪。assembler 給切片加上 Argo CD 的 `argocd.argoproj.io/sync-options: ServerSideApply=true,Prune=false`（多個選項以逗號接在同一個 annotation）與 `argocd.argoproj.io/compare-options: IgnoreExtraneous`（只有 `Prune=false` 時，舊切片還在叢集裡的期間 Argo CD 會一直顯示應用未同步），以及 Flux 的 `kustomize.toolkit.fluxcd.io/prune: disabled`，回收交給第 7 件事的垃圾回收。

## 背景

Kubernetes 對單一 ConfigMap 的資料上限是 1 MiB。改用切片之前，整棵 conf.d 只放進一個 ConfigMap：

- `make configmap-assemble` 只產生一個 ConfigMap，總量超過 1 MiB 時拒收。
- `da-tools init --deploy kustomize` 產生的 kustomize base 只有一個 `configMapGenerator`（`disableNameSuffixHash: true`，名稱固定為 `threshold-config`），exporter 的 Deployment 由 helm chart 部署，以 `thresholdConfig.existingConfigMap` 指向這個名稱。
- 用 helm 部署時，chart 從 values 渲染自己那一個 `threshold-config`。

以合成的租戶設定量，每個租戶約 0.8 KB，1 MiB 約 1300 個租戶；平台的容量目標是 2500 個租戶，換算約 2 MB。以 repo 範例檔的大小估，2500 個租戶約 6 MB。單一 ConfigMap 達不到。

只把一個 ConfigMap 拆成多個還不夠。kustomize 的雜湊後綴只改寫同一棵 kustomize 樹裡的引用，傳不到 helm 部署的 Deployment；一個 `configMapGenerator` 也只產生一個物件，不會依大小切片。所以切片與「讀取者知道有哪些切片」必須出自同一處，這就是第 1 與第 4 件事讓 assembler 同時產生兩者的原因。

## 後果與已知限制

- **Kubernetes 上不再就地熱重載。** 改設定就是滾動重啟。exporter 的目錄監看與 SHA-256 比對保留：本機目錄掛載照舊熱重載；Kubernetes 上同一個 pod 的設定在它的生命週期內不變，每輪監看的解碼與掃描在這裡是白做的。
- **一個 pod 不會讀到兩代設定。** 不可變切片在 pod 的生命週期內不變，所以不需要另外做「確認各切片屬於同一代」的檢查。
- **改一個租戶也會重啟所有 pod。** 切片邊界穩定只省下物件與回收的數量，滾動重啟的次數不變。
- **breaking。** 受影響的對象：
  - 用 helm values 放租戶設定（`thresholdConfig.defaults` 等）的使用者：改成在 conf.d 的 `_defaults.yaml` 與各租戶檔寫。`thresholdConfig.defaults`、`dimensions`、`state_filters`、`optional_overrides`、`max_metrics_per_tenant`、`tenants` 已從 chart 移除，values schema 點名拒絕；舊 chart 在叢集上渲染的 `threshold-config` 本身就是一棵 conf.d，可以倒出來當起點（[遷移指南](../migration-guide.md)〈chart 不再產生 ConfigMap〉）。
  - 用 `thresholdConfig.existingConfigMap` 或 kustomize base 的使用者：改用 assembler 產生的清單；`existingConfigMap` 同樣已移除。
  - 用 `patch-config` 就地改 ConfigMap 的使用者：改成修改 conf.d 的檔案。
  - 開了 Vector log-projection 的使用者：`logProjection.confd.configMapName` 換成 `logProjection.confd.indexName`，並在 threshold-exporter chart 開 `logProjectionReader.enabled`、把 `logProjectionReader.namespace` 設成 Vector release 的 namespace。
- **`gitops-check --kustomize-base` 移除。** 它檢查的是「kustomize 的 `files:` 清單漏了 conf.d 的檔案」；assembler 讀整棵樹，這類漂移不再存在。提交的產物與 conf.d 不一致，改由 CI 重切比對擋下。
- **超過 ReplicaSet 保留範圍的回滾會失敗。** helm 的 release 歷史可能比 ReplicaSet 長。回滾到一個 ReplicaSet 已被清掉的版本時，它掛的切片可能已被回收，新 pod 停在建立中；舊 pod 因為 `maxUnavailable: 0` 不會被撤下，服務不中斷，但 rollout 停住。要回滾到更早的版本，先重跑該版本的 assembler 建回 ConfigMap。調低 `revisionHistoryLimit` 會一併縮短這個範圍。
- **刪除或重建 Deployment 會帶走所有切片。** `helm uninstall`、`kubectl delete`、Argo CD 的 `Replace=true,Force=true`（先刪再建）都會刪掉 Deployment 與它的 ReplicaSet，切片跟著被回收，連目前這一版在用的也是。回收完成前就重新套用，同名的切片還帶著已消失的擁有者，可能在新 pod 寫上擁有者之前被回收；所以刪掉 Deployment 後，先自己刪掉這個前綴的全部切片（`kubectl delete configmap -l dynamic-alerting.io/config-shard=<前綴> --wait=true`，前綴預設 `threshold-config`；連帶清掉從未被掛載的殘留），再重新套用、讓 Deployment 回來。Argo CD 的 `Replace=true,Force=true` 在同一次 sync 裡先套用 ConfigMap 才重建 Deployment（Argo CD 依資源種類排序），避不開這個順序：sync 後若有切片不見，再 sync 一次（或開 self-heal）會把它們建回來。
- **沒被任何 pod 掛過的切片不會被回收。** 部署在 rollout 前就失敗時，新套用的切片沒有擁有者，會一直留著；依 label `dynamic-alerting.io/config-shard` 找出沒有 `ownerReferences` 的，確認沒有任何 ReplicaSet 引用它（`kubectl get replicaset -o jsonpath='{..configMap.name}'` 列出所有被引用的名字）再手動刪除：init container 寫入失敗時，在用的切片也可能沒有 `ownerReferences`。init container 出錯只寫在它自己的日誌裡，沒有指標。
- **單檔上限 512 KiB（換行正規化後的大小）。** 一個租戶檔超過它時 assembler 拒收；以目前每租戶不到 3 KB 的量，這是設定錯誤而不是容量問題。
- **GitOps 使用者多一份產物。** 產物進 git 會讓每次改設定多一份生成檔的 diff；換來的是 Argo CD、Flux 不用跑任何外掛，只靠標準 annotation，同步的就是 review 看過的內容。

## 考慮過的替代方案

| 選項 | 為什麼沒選 |
|---|---|
| 固定數量的切片槽位，就地更新，加「各切片屬於同一代」的檢查 | kubelet 對 projected volume 的更新是一次原子替換，但每個來源各自從快取讀，同一次替換可能新舊混雜，檢查非做不可；槽位數要在 assembler、chart、CronJob 之間保持一致，多一種失敗模式 |
| 依序填滿 512 KiB 再開下一片 | 一個檔變大或變小，後面每一片的邊界都跟著移、全部改名 |
| 依 `hash(路徑) mod N` 分配切片 | N 一變幾乎所有檔都換切片，diff 失去可讀性 |
| kustomize 拿掉 `disableNameSuffixHash`，把 Deployment 搬進同一棵 kustomize 樹 | 仍是單一 ConfigMap，卡在 1 MiB |
| 整棵樹壓縮後放 `binaryData` | 範例 conf.d 只壓縮約 2.4 倍，6 MB 的樹在邊緣；diff 變成不可讀的二進位 |
| exporter 直接向 API server 讀 ConfigMap | 多一條讀取路徑與一組 RBAC 權限，換設定時仍要另外解決「各物件屬於同一代」的問題 |
| git-sync、OCI 映像卷、HTTP 設定包 | 多一個元件或憑證，換設定一樣要重啟 pod；映像卷還要求較新的 Kubernetes |
| 叢集內的 controller 代為切片（prometheus-operator 的做法） | 多一個要部署與維運的元件；平台目前沒有 operator |
| assembler 用 Python 寫，以 `kubectl create configmap --dry-run=client -o yaml` 產生 manifest，再逐行補上 label 與 annotation | 列檔、重複租戶判定與 key 規則各有一份 Python 實作，與 exporter 的平行維護；輸出格式取決於客戶機器上的 kubectl 版本，只能產生後再讀回檢查。改呼叫固定版本的 kubectl 也只消除版本差異，前兩件事還在 |
| 由 kustomize 的 `configMapGenerator` 產生 | 它的 `files:` 清單要手寫、會與 conf.d 漂移；不依大小切片；雜湊後綴傳不到 helm 部署的 Deployment |
| log-projection 產生器也掛載切片 | projected volume 只能引用 pod 自己 namespace 的 ConfigMap，產生器得搬進 exporter 的 namespace，Vector chart 就要在別人的 namespace 擁有一個工作負載 |
| 產生器的 Role 依 label 或 `list` 授權 | RBAC 的 `resourceNames` 綁不住會變的名字，也沒有 label 條件；給 `list` 等於讀得到那個 namespace 的每一個 ConfigMap |
| Vector chart 的 values 也帶一份切片清單 | 每次改設定都得連 Vector 一起升級，漏了就一直讀舊的那一代，舊切片回收後就讀不到 |
| 由 chart 從 values 渲染切片 | 租戶設定要整份塞進 values，helm 存 release 的 Secret 也受同一個 1 MiB 上限 |
| 舊切片保留固定天數再由部署步驟刪除 | 套用已存在的物件不會更新 `creationTimestamp`，天數無從起算；就算記下時間，天數也對不上回滾真正需要的範圍（回滾能回到第幾版取決於版數，不是時間）；部署步驟要依 label 批次刪除，而 RBAC 的 `deletecollection` 不能以 `resourceNames` 限定，等於能刪該 namespace 的每個 ConfigMap |
| 由部署步驟（CI）寫入 `ownerReferences` | 擁有者要寫 ReplicaSet 的 uid，而 ReplicaSet 在 `helm upgrade` 之後才由 Deployment 建立；CI 得等 rollout 再補寫，Argo CD、Flux 部署時沒有這一步 |
| 叢集內的 CronJob 定期比對、刪除未被引用的切片 | 多一個常駐元件；它要有刪除權，還要自己算出哪些版本仍可回滾，重寫一次 Deployment 控制器已經在做的判斷 |

## 相關

- [ADR-008](008-operator-native-integration-path.md)：Rule Pack 以 projected volume 掛載。
- [ADR-016](016-conf-d-directory-hierarchy-mixed-mode.md)：conf.d 分層與 ConfigMap 的路徑編碼（決策 5）。
- [ADR-017](017-defaults-yaml-inheritance-dual-hash.md)：`_defaults.yaml` 繼承與熱重載用的雙重雜湊。
- 追蹤：[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)。
