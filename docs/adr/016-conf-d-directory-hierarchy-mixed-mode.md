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
updated_at: 2026-12-02
---
# ADR-016: conf.d/ 目錄分層 + 混合模式 + 遷移策略

> **Language / 語言：** **中文 (Current)** | [English](./016-conf-d-directory-hierarchy-mixed-mode.en.md)

## 狀態

✅ **Accepted**（v2.7.0，2026-04-19）。與 [ADR-017](017-defaults-yaml-inheritance-dual-hash.md)（`_defaults.yaml` 的繼承語意）為一組。

2026-09-28 修訂：路由面改跟閾值面走同一套目錄階層，不再只讀根目錄。

2026-10-16 修訂：路由面只剩路由生成器一個讀者，da-guard 不再有自己的路由層。

2026-11-22 修訂：改寫為現行行為。

2026-11-24 修訂（owner 裁決）：撤回「由目錄路徑推斷 `_metadata` 預設值」，`_metadata` 是唯一來源，目錄路徑與它矛盾時 CI 擋下；補上分層在標準部署下不成立的限制。

2026-12-02 修訂（owner 裁決）：扁平的部署組裝遇到子目錄裡 exporter 會讀的檔時改為擋下，不再只印 WARN。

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

- **`_metadata` 是 domain／region／environment 的唯一來源，目錄路徑不提供預設值。** 其中 domain 與 environment 是 tenant-api 判定 RBAC 範圍的輸入，只有不受範圍限制的管理員能改（[ADR-027](027-tenant-api-caller-identity.md) §7）；若由路徑推斷，任何能移動檔案的人都能改變一個租戶的授權範圍。而且推斷出來的值幾乎沒有讀者：tenant-api 只讀根目錄的租戶檔，標準部署又是扁平的（見下一條），線上 exporter 看不到目錄。所以分層之後 `_metadata` 仍要手填；`migrate-conf-d` 依 `_metadata` 決定檔案放哪個目錄，方向一致。`check_path_metadata_consistency.py --ci` 在目錄第一段與 `domain` 矛盾、或某一段是已知環境名而與 `environment` 矛盾時擋下（結束碼 1），讓目錄結構不會誤導讀者。
- **分層目前部署不出去。** 客戶部署用的組裝（`configmap-assemble`、`sharded-assemble`、`da-tools init --deploy kustomize` 產生的 kustomize base）都是扁平的：ConfigMap 的 key 表達不出子目錄，只有 conf.d 頂層的檔進得去。CI 的工具與路由產生器讀整棵樹，所以子目錄租戶若照常出貨，會在 Alertmanager 有路由、在 exporter 沒有閾值；子目錄 `_defaults.yaml` 只改得動 CI 算出的有效值。因此遇到子目錄裡 exporter 會讀的檔（子目錄租戶、子目錄 `_defaults.yaml`）時：`configmap-assemble` 與 `sharded-assemble` 擋下、具名列出、什麼都不寫；`da-tools init --deploy kustomize` 在產生時擋下，而 kustomize base 的檔案清單是產生當下寫死的，所以之後才加進子目錄的檔，由 init 產生的 pipeline 在 validate 階段、apply 之前擋下（`da-tools gitops-check local --flat`，同一個判定；[GitOps 部署](../integration/gitops-deployment.md) §3）。只有路由產生器讀的子目錄檔不在此限。把每個子目錄當成獨立來源組裝不是出路：那樣組出的 ConfigMap 沒有根目錄的 `_defaults.yaml`，子目錄的 `_defaults.yaml` 反而套用到同層每個租戶。讓 ConfigMap 帶得動目錄結構、解除這道擋的工作追蹤在 [#4266](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4266)。
- **metric 不帶路徑。** 目錄深度不影響 metric label，`tenant` 仍是唯一的租戶鍵；搬目錄不會改變任何 series。
- **子目錄 `_defaults.yaml` 裡的路由鍵不被讀。** 子目錄 `_defaults.yaml` 的 `defaults:` 區塊裡寫 `_routing*`，沒有任何元件消費；路由生成器會點名它（`routing_in_unread_location`），`--validate` 時擋下。

### 支援面邊界：不是每個讀者都遞迴

| 讀者 | 分層 `conf.d/` |
|:--|:--|
| threshold-exporter（吐出的 metric 與 `/effective`） | ✅ 遞迴，完整繼承（它讀到的樹；標準部署送到線上的是平的一層，見上） |
| `validate_config.py` | ✅ 遞迴 |
| 路由生成器（`generate_alertmanager_routes.py`） | ✅ 讀整棵樹的租戶與路由層 |
| da-guard | 不判路由：樹上有路由內容時列為未判定（結束碼 4），交給路由生成器（[ADR-036](036-single-parser-effective-config.md) §9） |
| tenant-api | 只服務根目錄的租戶檔，不自己讀路由層；寫入由產生器對整棵樹判定（[ADR-036](036-single-parser-effective-config.md) §4） |
| 其餘 Python 工具 | 平面，但會列出被略過的檔案並指回本節 |

「平面就要出聲」由 `tests/shared/test_confd_enumeration_contract.py` 強制：一支新工具平面讀取設定目錄、又不列出略過的檔案，就會被擋下。成員是從工具實際的呼叫推導出來的，不是名單。共用的列舉層在 `scripts/tools/_lib_confd.py`。

## 考慮過的替代方案

- **強制遷移到分層**：破壞向下相容，所有既有使用者升級時都得一次重整 `conf.d/`；對十幾個租戶的小部署是不必要的負擔。
- **只支援平面**：解決不了兩百個租戶以上的可讀性與影響範圍問題。
- **用外部索引（資料庫／JSON）取代目錄結構**：偏離 config-as-code，增加部署元件；本平台的原則是檔案系統就是設定的唯一來源。

## 相關

- [ADR-017: `_defaults.yaml` 繼承語意 + dual-hash hot-reload](017-defaults-yaml-inheritance-dual-hash.md)
- [ADR-006: Tenant Mapping Topologies](006-tenant-mapping-topologies.md)
- [ADR-036](036-single-parser-effective-config.md) — 單一解析器與 effective config
- [多 domain 的 conf.d 布局](../scenarios/multi-domain-conf-layout.md)
- [Benchmark Playbook §Synthetic Fixture Generation](../internal/benchmark-playbook.md#synthetic-fixture-generation-速率對照) — 平面與分層的效能對照
