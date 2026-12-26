---
title: "ADR-200: conf.d/ 目錄分層 + 混合模式 + 遷移策略"
tags: [adr, conf.d, directory-scanner, hierarchy, migration]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-200
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-04-18
updated_at: 2026-12-25
---
# ADR-200: conf.d/ 目錄分層 + 混合模式 + 遷移策略

> **Language / 語言：** **中文 (Current)** | [English](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.en.md)

## 狀態

**Accepted**（2026-04-19）

## 決策摘要

**`conf.d/` 同時接受平面與分層兩種布局，不強制遷移。** 租戶設定可以全部放在根目錄（平面），也可以放進任意深度的子目錄；兩種可以混在同一棵樹裡。

## 背景

平面布局把所有租戶 YAML 放在同一個 `conf.d/`。租戶到兩百個以上時：

1. **難找**：查某個 domain／region 的租戶只能靠 grep。
2. **影響範圍看不出來**：改一份 defaults 會影響多少租戶，從目錄結構看不出來，PR 審查與 CI 都難判斷。
3. **metadata 重複**：每個租戶都要手填 `_metadata.domain/region/environment`（租戶檔裡描述歸屬的欄位），與目錄結構表達的是同一件事。

分層布局解決前兩點：目錄就是範圍，一份 `_defaults.yaml` 只影響它底下的租戶。第三點不由分層解決，見「後果與已知限制」的第一條。

## 決策

兩種布局混在同一棵樹裡的例子：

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

1. **深度不限，命名是建議。** 建議用 `{domain}/{region}/{env}/` 三層，與 `_metadata` 的欄位對齊；但任何深度都會被掃描。`_defaults.yaml` 的繼承也沒有深度上限：從根目錄到租戶所在目錄，每一層的 `_defaults.yaml` 都進繼承鏈（語意見 [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md)）。
2. **哪些檔案算數。** 掃描遞迴走訪整棵樹，略過隱藏目錄。檔名轉成小寫後以 `.yaml`／`.yml` 結尾才讀；以 `_` 開頭的是平台檔（`_defaults.yaml` 等），不是租戶設定。
3. **閾值面與路由面走同一套階層。** threshold-exporter 吐出的 metric、tenant-api 的 `/effective`（回一個租戶合併後的設定），與路由產生器產生的 Alertmanager 路由，讀的是同一棵樹。路由設定沿目錄鏈逐層繼承，語意記在 [ADR-201 §9](201-conf-d-defaults-are-inherited-level-by-level.md#9-路由設定沿目錄逐層繼承)。整棵樹都讀之後，子目錄有設定檔本身不是錯誤；會擋下的是：子目錄檔案裡出現 `_routing_enforced`（結束碼 2，它只認根目錄）、同一個租戶 id 在多個檔案宣告（結束碼 1），以及 ADR-201 §9 列出的其餘錯誤。
4. **遷移是可選的。** `migrate-conf-d` 依每個租戶的 `_metadata.domain/region/environment` 規劃搬移，預設只列出計畫（`--dry-run`），`--apply` 才搬。缺 `_metadata` 的檔案不動，列出來讓人決定。

這棵樹怎麼送進 Kubernetes（切成多個 ConfigMap、以路徑編碼的 key 帶子目錄、exporter 載入時解碼回目錄樹）由 [ADR-207](207-configuration-split-into-immutable-configmaps.md) 決定。本篇的規則在兩種情況下相同：exporter 直接讀目錄，或讀解碼回來的樹。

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

## 後果與已知限制

- **`_metadata` 是 domain／region／environment 的唯一來源，目錄路徑不提供預設值。** 其中 domain 與 environment 是 tenant-api 判定 RBAC 範圍的輸入，只有不受範圍限制的管理員能改（[ADR-305](305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §7）；若由路徑推斷，任何能移動檔案的人都能改變一個租戶的授權範圍。而且推斷出來的值沒有讀者：tenant-api、exporter 與路由產生器都只讀 `_metadata`，不把路徑當 metadata。所以分層之後 `_metadata` 仍要手填；`migrate-conf-d` 依 `_metadata` 決定檔案放哪個目錄，方向一致。`check_path_metadata_consistency.py --ci` 在目錄第一段與 `domain` 矛盾、或某一段是已知環境名而與 `environment` 矛盾時擋下（結束碼 1），讓目錄結構不會誤導讀者。
- **metric 不帶路徑。** 目錄深度不影響 metric label，`tenant` 仍是唯一的租戶鍵；搬目錄不會改變任何 series。
- **`defaults:` 區塊裡的路由鍵不被讀。** 任何一層 `_defaults.yaml` 的 `defaults:` 區塊裡寫 `_routing*`（例如 `_routing_defaults`），路由產生器都不會套用；它會點名這個鍵（`routing_in_unread_location`），`--validate` 時擋下。路由鍵要寫在該檔的頂層。

### 支援面邊界：不是每個讀者都遞迴

| 讀者 | 分層 `conf.d/` |
|:--|:--|
| threshold-exporter 吐出的 metric、tenant-api 的 `/effective` | ✅ 遞迴，完整繼承（以 chart 部署時讀的是從 ConfigMap 解碼回來的整棵樹，[ADR-207](207-configuration-split-into-immutable-configmaps.md) §決策 第 9 點） |
| `validate_config.py` | ✅ 遞迴 |
| 路由產生器（`generate_alertmanager_routes.py`） | ✅ 讀整棵樹的租戶與路由層 |
| da-guard | 不判路由：樹上有路由內容時列為未判定（結束碼 4），交給路由產生器（[ADR-203](203-conf-d-is-parsed-once.md) §9） |
| tenant-api 的其他端點 | 讀得到整棵樹的租戶，但只能寫根目錄裡一檔一租戶的檔：宣告在子目錄的租戶寫入回 409（`TENANT_GIT_MANAGED`），要直接在 Git 改（[ADR-301](301-tenant-api-writes-tenant-config-back-to-git.md)）。不自己讀路由層；寫入由產生器對整棵樹判定（[ADR-203](203-conf-d-is-parsed-once.md) §4） |
| `drift-detect` | ✅ 遞迴；以相對於目錄的路徑比對，`a/t.yaml` 與 `b/t.yaml` 是兩個檔 |
| `config-history` | ✅ 遞迴；快照以相對於目錄的路徑記每個檔，副本放在快照目錄下同一個路徑 |
| 其餘讀 conf.d 的 Python 工具 | 遞迴，或只讀頂層並列出被略過的檔案 |

「只讀頂層就要說出來」由 `tests/shared/test_confd_enumeration_contract.py` 強制：一支新工具只讀設定目錄的頂層、又不列出略過的檔案，就會被擋下。成員是從工具實際的呼叫推導出來的，不是名單。共用的列舉層在 `scripts/tools/_lib_confd.py`。

## 考慮過的替代方案

- **強制遷移到分層**：破壞向下相容，所有既有使用者升級時都得一次重整 `conf.d/`；對十幾個租戶的小部署是不必要的負擔。
- **只支援平面**：解決不了兩百個租戶以上的可讀性與影響範圍問題。
- **用外部索引（資料庫／JSON）取代目錄結構**：偏離 config-as-code，增加部署元件；本平台的原則是檔案系統就是設定的唯一來源。

## 相關

- [ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md) — 預設值逐層繼承與雙雜湊
- [ADR-207](207-configuration-split-into-immutable-configmaps.md) — conf.d 怎麼交付到 Kubernetes
- [ADR-402: Tenant Mapping Topologies](402-tenant-mapping-topologies.md)
- [ADR-203](203-conf-d-is-parsed-once.md) — 單一解析器與 effective config
- [多 domain 的 conf.d 布局](../scenarios/multi-domain-conf-layout.md)
- [Benchmark Playbook §Synthetic Fixture Generation](../internal/benchmark-playbook.md#synthetic-fixture-generation-速率對照) — 平面與分層的效能對照
