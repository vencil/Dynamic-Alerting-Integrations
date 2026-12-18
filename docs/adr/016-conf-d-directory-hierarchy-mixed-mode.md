---
title: "ADR-016: conf.d/ 目錄分層 + 混合模式 + 遷移策略"
tags: [adr, conf.d, directory-scanner, hierarchy, migration, v2.7.0]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-016
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-04-18
updated_at: 2026-12-18
---
# ADR-016: conf.d/ 目錄分層 + 混合模式 + 遷移策略

> **Language / 語言：** **中文 (Current)** | [English](./016-conf-d-directory-hierarchy-mixed-mode.en.md)

## 狀態

✅ **Accepted**（v2.7.0，2026-04-19）。與 [ADR-017](017-defaults-yaml-inheritance-dual-hash.md)（`_defaults.yaml` 的繼承語意）為一組。

2026-09-28 修訂：路由面改跟閾值面走同一套目錄階層，不再只讀根目錄。

2026-10-16 修訂：路由面只剩路由生成器一個讀者，da-guard 不再有自己的路由層。

2026-11-22 修訂：改寫為現行行為。

2026-11-24 修訂（owner 裁決）：撤回「由目錄路徑推斷 `_metadata` 預設值」，`_metadata` 是唯一來源，目錄路徑與它矛盾時 CI 擋下；補上分層在標準部署下不成立的限制。

2026-12-02 修訂（owner 裁決）：分層可以部署——ConfigMap 以路徑編碼的 key 帶整棵目錄樹，exporter 載入時解碼回目錄樹（決策 5）。

2026-12-11 修訂：`--deploy kustomize` 的 base 改為提交切好的 ConfigMap，pipeline 重切比對（見「後果」）。

2026-12-12 修訂：以 Helm chart 部署到 Kubernetes 時，設定是 [ADR-042](042-immutable-configmap-shards.md) 的不可變切片，換設定是滾動重啟；自己掛載可變的目錄或 ConfigMap 時仍就地熱重載（決策 5、「後果」）。

2026-12-17 修訂：`drift-detect` 改為遞迴比對整棵樹（見「支援邊界」）。

2026-12-18 修訂：`config-history` 改為快照整棵樹（見「支援邊界」）。

## 決策

**`conf.d/` 同時接受平面與分層兩種布局，不強制遷移。** 租戶設定可以全部放在根目錄（平面），也可以放進任意深度的子目錄；兩種可以混在同一棵樹裡。

```
conf.d/
├── legacy-tenant-a.yaml          ← 平面（向下相容）
├── _defaults.yaml                ← 全域 defaults（可選）
├── finance/                      ← domain 層
│   ├── _defaults.yaml            ← domain 層 defaults
│   └── us-east/                  ← region 層
│       └── prod/                 ← environment 層
│           ├── _defaults.yaml
│           └── fin-db-001.yaml
└── logistics/
    └── ap-northeast/
        └── prod/
            └── log-db-001.yaml
```

1. **深度不限，命名是建議。** 建議用 `{domain}/{region}/{env}/` 三層，與 `_metadata` 的欄位對齊；但任何深度都會被掃描。`_defaults.yaml` 的繼承也沒有深度上限：從根目錄到租戶所在目錄，每一層的 `_defaults.yaml` 都進繼承鏈（語意見 ADR-017）。
2. **哪些檔案算數。** 掃描遞迴走訪整棵樹，略過隱藏目錄。檔名轉成小寫後以 `.yaml`／`.yml` 結尾才讀；以 `_` 開頭的是平台檔（`_defaults.yaml` 等），不是租戶設定、不產生 metric。
3. **閾值面與路由面走同一套階層。** threshold-exporter 吐出的 metric、`/effective`，與路由生成器產生的 Alertmanager 路由，讀的是同一棵樹。路由設定沿目錄鏈逐層繼承，語意記在 [ADR-017 決策 9](017-defaults-yaml-inheritance-dual-hash.md#9-路由設定沿目錄逐層繼承)。整棵樹都讀之後，子目錄有設定檔本身不是錯誤；會擋下的是：子目錄檔案裡出現 `_routing_enforced`（rc 2，它只認根目錄）、同一個租戶 id 在多個檔案宣告（rc 1），以及 ADR-017 決策 9 列出的其餘錯誤。
4. **遷移是可選的。** `migrate-conf-d` 依每個租戶的 `_metadata.domain/region/environment` 規劃搬移，預設只列出計畫（`--dry-run`），`--apply` 才搬。缺 `_metadata` 的檔案不動，列出來讓人決定。
5. **部署時，ConfigMap 以路徑編碼的 key 帶整棵樹，exporter 載入時解碼回目錄樹。** ConfigMap 的 key 是平的、不能含 `/`，所以部署組裝（`make configmap-assemble`、`da-tools init --deploy kustomize` 產生的 kustomize base）把子目錄裡的檔以「相對路徑、`/` 寫成 `..`」當 key 放進去，另加一個標記 key `.da-confd-encoding`（內容 `path-v1`）。Kubernetes 只禁止 key 整個是 `.`、`..` 或以 `..` 開頭，中間的 `..` 合法。exporter 以 `-config-decode-dir`（chart 值 `thresholdConfig.pathEncoded`，預設開啟）啟動時，每次掃描前把掛載點的 key 解碼、寫進一個固定的真實目錄，再由原本的目錄掃描讀它，所以繼承、熱重載與 hash 的行為與直接讀那棵樹相同。
   - **編碼規則（組裝時強制，違反就結束碼 1、逐條具名、什麼都不寫）：** 每一段路徑非空、只含 `[-._a-zA-Z0-9]`、不含 `..`、不以 `.` 開頭也不以 `.` 結尾；整個 key 不超過 253 bytes；整組路徑不分大小寫比較時不得撞名（檔與檔、檔與目錄、目錄的兩種拼法）。在這些規則下，key 裡的 `..` 只可能是分隔符，解碼就是以 `..` 切段，結果唯一：`a...b` 切成 `a` 與 `.b`，`.b` 以 `.` 開頭，拒收而不是猜。
   - **標記是唯一的判定依據。** 解碼只在掛載點帶標記時發生；沒有標記的掛載（例如平的 ConfigMap）原樣複製，平的檔名 `a..b.yaml` 不會被誤解成目錄。反過來，沒開 `-config-decode-dir` 的 exporter 遇到帶標記的掛載會具名拒收、保留上一份設定，不會把 `finance..db.yaml` 當成平的租戶檔讀。平的樹組出來的 ConfigMap 沒有標記、key 與以前相同。
   - **解碼目錄與同步方式。** 解碼目錄必須是真實目錄（不是 symlink），exporter 對每個檔的狀態以絕對路徑記錄，根目錄不能換位置。內容逐檔同步：位元組有變的檔先寫進同目錄的隱藏暫存檔再改名覆蓋，掛載點已沒有的檔刪除，沒變的檔不動。exporter 的解碼與每一次重載互斥（同一把重載鎖），watch tick 從解碼到它自己的掃描結束都持有這把鎖；所以重載期間延後的讀檔讀到的是那次重載掃描時的同一代內容，tick 的掃描也只看到它自己解碼的那一代。kubelet 以切換 `..data` 更新掛載點；解碼器先讀 `..data` 指向的那一代，讀完再確認它沒變，變了就重讀，不會混用兩代的 key。chart 掛的是不可變切片，掛載點在 pod 的生命週期內不變，改設定是換切片名稱、滾動重啟（[ADR-042](042-immutable-configmap-shards.md)）；就地更新只發生在自己掛載可變 ConfigMap 或目錄的部署。
   - **Python 工具不自己解碼。** 要讀掛載點的工具（chart 的 config-validation CronJob 跑的 `validate-config`）遇到標記時，經 `da-guard confd-decode` 呼叫同一段 Go 解碼；`da-guard parse-tree` 遇到帶標記的目錄會具名拒收，所以其他工具不會把它當成平的樹讀。

   ```
   $ echo '["_defaults.yaml","finance/_defaults.yaml","finance/us-east/prod/_defaults.yaml",
           "finance/us-east/prod/fin-db-001.yaml","legacy-tenant-a.yaml"]' | da-guard confd-encode
   keys:
     _defaults.yaml                        → _defaults.yaml
     finance/_defaults.yaml                → finance.._defaults.yaml
     finance/us-east/prod/_defaults.yaml   → finance..us-east..prod.._defaults.yaml
     finance/us-east/prod/fin-db-001.yaml  → finance..us-east..prod..fin-db-001.yaml
     legacy-tenant-a.yaml                  → legacy-tenant-a.yaml
   marker: .da-confd-encoding = path-v1

   $ echo '["finance./x.yaml"]' | da-guard confd-encode     # 結束碼 1
   problems: finance./x.yaml: segment "finance." ends with '.' (it would run into the separator)
   ```

   （輸出為 JSON，這裡逐欄摘錄。）

### 範例：規劃一次遷移

輸入是一棵平面的 `conf.d/`，一個租戶有 `_metadata`、一個沒有：

```yaml
# fin-db-001.yaml
tenants:
  fin-db-001:
    _metadata:
      domain: finance
      region: us-east
      environment: prod
    mysql_connection_usage_percent: "70"
```

```yaml
# legacy-db.yaml
tenants:
  legacy-db:
    mysql_connection_usage_percent: "75"
```

`python3 scripts/tools/dx/migrate_conf_d.py --conf-d conf.d --dry-run` 的輸出（需要 da-guard：`$DA_GUARD_BINARY` 或 `$PATH` 上的 `da-guard`，沒有就結束碼 2；結束碼 0，不搬任何檔；第一行的路徑省略）：

```text
   Migratable:        1
   Skip (no metadata): 1
   Skip (nested):      0
   Skip (system):      0
   Skip (unplaceable): 0

📋 Dry-run — `da-guard write --dry-run` accepts these moves:

  fin-db-001.yaml -> finance/us-east/prod/fin-db-001.yaml

Run with --apply to move them. (1 files will be moved)

⚠️  1 file(s) skipped (missing _metadata). Decide manually:
    legacy-db.yaml
```

`--apply` 把整份計畫當成一批交給 da-guard 判定：任何一筆搬不成（目的地沒有讀者會讀、已存在、搬完會讓整棵樹變差），一個檔都不搬、結束碼 2。樹在 git 工作目錄裡、且找得到 `git` 時，每個來源都要是 git 追蹤的檔案，搬完後 index 的效果與 `git mv` 相同；檔案搬完但 index 更新失敗時結束碼 2，訊息列出補記 index 的指令（重跑不會補上）。找不到 `git` 時照樣搬檔，不檢查是否受追蹤、也不更新 index，最後一行寫明沒有記進 git。`--dry-run` 不改任何檔，可以放進 PR 檢查。

## 背景

平面布局把所有租戶 YAML 放在同一個 `conf.d/`。租戶到兩百個以上時：

1. **難找**：查某個 domain／region 的租戶只能靠 grep。
2. **影響範圍看不出來**：改一份 defaults 會影響多少租戶，從目錄結構看不出來，PR 審查與 CI 都難判斷。
3. **metadata 重複**：每個租戶都要手填 `_metadata.domain/region/environment`，與目錄結構表達的是同一件事。

分層布局解決前兩點：目錄就是範圍，一份 `_defaults.yaml` 只影響它底下的租戶。第三點不由分層解決，見「後果與已知限制」的第一條。

## 後果與已知限制

- **`_metadata` 是 domain／region／environment 的唯一來源，目錄路徑不提供預設值。** 其中 domain 與 environment 是 tenant-api 判定 RBAC 範圍的輸入，只有不受範圍限制的管理員能改（[ADR-027](027-tenant-api-caller-identity.md) §7）；若由路徑推斷，任何能移動檔案的人都能改變一個租戶的授權範圍。而且推斷出來的值幾乎沒有讀者：tenant-api 只讀根目錄的租戶檔，exporter 與路由生成器以 `_metadata` 為準、不讀路徑當 metadata。所以分層之後 `_metadata` 仍要手填；`migrate-conf-d` 依 `_metadata` 決定檔案放哪個目錄，方向一致。`check_path_metadata_consistency.py --ci` 在目錄第一段與 `domain` 矛盾、或某一段是已知環境名而與 `environment` 矛盾時擋下（結束碼 1），讓目錄結構不會誤導讀者。
- **chart 預設就解碼。** `thresholdConfig.pathEncoded` 預設為 true：exporter 每次掃描前把掛載點複製進一個 emptyDir（`sizeLimit` 依切片數算出、至少 16Mi）——帶標記就解碼、沒有就原樣複製——所以平的與編碼的 ConfigMap 都能直接用，不會有「沒開解碼卻收到編碼的 ConfigMap、啟動失敗」的錯配。代價是每次 watch tick 多讀一遍掛載點：1000 個約 800 bytes 的 key、內容沒變時約 10 ms 與 4 MB 的短期配置（`BenchmarkMaterializeUnchanged`）。關掉它時 exporter 照舊直接讀掛載點，遇到帶標記的掛載具名拒收、保留上一份設定（啟動時則失敗）。`make sharded-assemble` 的輸出是一個目錄而不是 ConfigMap，所以它把來源的子目錄檔放到相同的相對路徑；要部署成 ConfigMap 時再對那個目錄跑 `make configmap-assemble`。
- **kustomize base 提交的切片會落後 conf.d，由 pipeline 擋下。** `da-tools init --deploy kustomize` 產生的 kustomize base 提交的是 conf.d 切好的 ConfigMap（`kustomize/base/rendered/`，[ADR-042](042-immutable-configmap-shards.md)），子目錄檔以它的 key 進切片。改了 conf.d 沒重切，叢集拿到的就是舊設定。init 產生的 pipeline 在 validate 階段、apply 之前重切一次、與提交的那份逐檔比對，不同就失敗並印出重切的命令；另附一個 pre-commit hook 在 commit 前重切（[GitOps CI 整合](../scenarios/gitops-ci-integration.md) §3.1）。重切用的是 da-tools 映像裡的 `da-guard confd-split`，不需要 kubectl。代價是 conf.d 每次改內容都要連產物一起 commit：tenant-api 寫入 conf.d 時不會重切，寫進這種 repo 後 pipeline 會擋下，要有人重切再 commit。
- **解碼中途失敗時，解碼目錄留下一部分新檔。** 寫檔或改名被磁碟拒絕時，解碼回傳錯誤，目錄裡已經換掉的檔留著。這時沒有讀者讀它：tick 在掃描前就因錯誤返回、也不重試讀取失敗的 merged hash，重載在掃描前就返回，服務中的設定在記憶體裡。下一次成功的解碼會把不同的檔補齊。
- **大小上限在單一檔案，不在整棵樹。** 組裝把一棵樹切成多個不可變的 ConfigMap（[ADR-042](042-immutable-configmap-shards.md)），每片不超過 512 KiB；單一檔案超過 512 KiB 時擋下並具名。套用用 `kubectl apply --server-side`，避開 client-side 的 256 KiB annotation 上限。編碼只讓 key 變長，值不變。
- **metric 不帶路徑。** 目錄深度不影響 metric label，`tenant` 仍是唯一的租戶鍵；搬目錄不會改變任何 series。
- **子目錄 `_defaults.yaml` 裡的路由鍵不被讀。** 子目錄 `_defaults.yaml` 的 `defaults:` 區塊裡寫 `_routing*`，沒有任何元件消費；路由生成器會點名它（`routing_in_unread_location`），`--validate` 時擋下。

### 支援面邊界：不是每個讀者都遞迴

| 讀者 | 分層 `conf.d/` |
|:--|:--|
| threshold-exporter（吐出的 metric 與 `/effective`） | ✅ 遞迴，完整繼承（部署時讀的是從 ConfigMap 解碼回來的整棵樹，見決策 5） |
| `validate_config.py` | ✅ 遞迴 |
| 路由生成器（`generate_alertmanager_routes.py`） | ✅ 讀整棵樹的租戶與路由層 |
| da-guard | 不判路由：樹上有路由內容時列為未判定（結束碼 4），交給路由生成器（[ADR-036](036-single-parser-effective-config.md) §9） |
| tenant-api | 只服務根目錄的租戶檔，不自己讀路由層；寫入由產生器對整棵樹判定（[ADR-036](036-single-parser-effective-config.md) §4） |
| `drift-detect` | ✅ 遞迴；以相對於目錄的路徑比對，`a/t.yaml` 與 `b/t.yaml` 是兩個檔 |
| `config-history` | ✅ 遞迴；快照以相對於目錄的路徑記每個檔，副本放在快照目錄下同一個路徑 |
| 其餘 Python 工具 | 平面，但會列出被略過的檔案並指回本節 |

「平面就要出聲」由 `tests/shared/test_confd_enumeration_contract.py` 強制：一支新工具平面讀取設定目錄、又不列出略過的檔案，就會被擋下。成員是從工具實際的呼叫推導出來的，不是名單。共用的列舉層在 `scripts/tools/_lib_confd.py`。

## 考慮過的替代方案

- **強制遷移到分層**：破壞向下相容，所有既有使用者升級時都得一次重整 `conf.d/`；對十幾個租戶的小部署是不必要的負擔。
- **只支援平面**：解決不了兩百個租戶以上的可讀性與影響範圍問題。
- **用外部索引（資料庫／JSON）取代目錄結構**：偏離 config-as-code，增加部署元件；本平台的原則是檔案系統就是設定的唯一來源。
- **部署時把每個租戶的有效設定攤平成頂層檔**：線上讀的不再是 repo 裡的原檔，子樹 `_defaults.yaml` 的繼承與 hash 要在組裝端重算一份，和 exporter 的算法分岔。
- **部署時擋下分層的樹**：最簡單，但等於宣告分層不能部署。
- **改用保留目錄的掛載（git-sync、ConfigMap `items` 的 `path`）**：git-sync 多一個元件與 repo 存取權限；`items` 掛出的子目錄是 symlink，目錄掃描不跟 symlink 目錄，exporter 讀不到。
- **在記憶體裡把扁平 key 當成虛擬目錄給掃描讀**：重載流程有多處在掃描之後以絕對路徑回磁碟讀檔，虛擬目錄要逐處改寫；寫成真實目錄只動掃描前一步。

## 相關

- [ADR-017: `_defaults.yaml` 繼承語意 + dual-hash hot-reload](017-defaults-yaml-inheritance-dual-hash.md)
- [ADR-006: Tenant Mapping Topologies](006-tenant-mapping-topologies.md)
- [ADR-036](036-single-parser-effective-config.md) — 單一解析器與 effective config
- [多 domain 的 conf.d 布局](../scenarios/multi-domain-conf-layout.md)
- [Benchmark Playbook §Synthetic Fixture Generation](../internal/benchmark-playbook.md#synthetic-fixture-generation-速率對照) — 平面與分層的效能對照
