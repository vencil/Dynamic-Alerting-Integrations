---
title: "ADR-201: conf.d 預設值逐層繼承、租戶檔只寫差異，並以雙雜湊判斷變更影響了誰"
tags: [adr, defaults, inheritance, hot-reload, dual-hash, conf-d]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-201
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-04-18
updated_at: 2026-12-22
---
# ADR-201: conf.d 預設值逐層繼承、租戶檔只寫差異，並以雙雜湊判斷變更影響了誰

> **Language / 語言：** **中文 (Current)** | [English](./201-conf-d-defaults-are-inherited-level-by-level.en.md)

**決策摘要**：

1. **逐層繼承**：conf.d/ 的每一層目錄都可以放一份 `_defaults.yaml`。租戶的設定是從根目錄往下逐層疊上預設值、最後疊上租戶檔的結果。
2. **平台預設由程式內建**：平台出貨即啟用的閾值編譯在讀 conf.d 的程式裡，墊在根目錄之下；客戶的檔案只放覆寫與退出。
3. **租戶檔只寫差異**：一群租戶共用的值寫在共同上層目錄的 `_defaults.yaml`，租戶檔只寫與繼承值不同的鍵。
4. **兩個雜湊**：每個租戶記租戶檔本身的雜湊，與疊完之後設定的雜湊；後者用來判斷一次預設值變更有沒有真的改到這個租戶。

設定檔怎麼分目錄放，由 [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) 決定。

## 狀態

**Accepted**（2026-04-19）

## 名詞

- **租戶檔**：檔名不以 `_` 開頭、用 `tenants:` 宣告租戶的檔。**平台檔**：檔名以 `_` 開頭的檔，例如 `_defaults.yaml`。
- **租戶這一側**：租戶檔、根目錄平台檔的 `tenants:` 條目，以及租戶以 `_profile` 選用的 profile，三者合稱。
- **保留鍵**：`_` 開頭的鍵，例如 `_silent_mode`、`_severity_dedup`、`_state_<filter>`。其他鍵是閾值。
- **exporter**：threshold-exporter，把閾值以 `user_threshold` series 送到 `/metrics` 給 Prometheus 抓。
- **最終設定（effective config）**：各層疊完之後，這個租戶適用的設定。用 `da-guard effective`、tenant-api 的 `GET /api/v1/tenants/{id}/effective` 或 `describe_tenant.py` 查看。
- **da-guard**：本 repo 的 conf.d/ 檢查工具。`da-guard effective` 印出最終設定，`da-guard served-values` 印出 exporter `/metrics` 會送的值。各 finding 的完整條件與修法見 [CLI 參考](../cli-reference.md#guard)。
- **熱重載**：exporter 不重啟，定期重新掃描目錄並套用新設定。用 chart 部署時，改設定是滾動重啟、不是熱重載（[ADR-207](207-configuration-split-into-immutable-configmaps.md)）；雙雜湊照樣在每個新 pod 載入時算。

## 背景

conf.d/ 能分目錄之後，要回答四個問題：

1. 哪些目錄可以放 `_defaults.yaml`，上下層的值怎麼合併？
2. 平台新增或重新校準的預設閾值，怎麼進到客戶已經擁有的樹？
3. 某一層的 `_defaults.yaml` 改了，哪些租戶受影響？租戶的設定也取決於它繼承的預設值，只對租戶檔算雜湊回答不了。
4. 哪些值該寫在 `_defaults.yaml`、哪些該寫在租戶檔？沒有明確的規則，每個經手人會各自詮釋，審查的人也看不出哪些值是刻意不同的。

## 決策

### 1. 每一層目錄都可以放 `_defaults.yaml`

```
conf.d/
├── _defaults.yaml              ← 根目錄：全平台預設
├── {domain}/
│   ├── _defaults.yaml          ← domain 層
│   └── {region}/
│       ├── _defaults.yaml      ← region 層
│       └── tenant-001.yaml
```

套用順序是**內建層（§11）→ 根目錄 → 往下每一層 → 租戶這一側**，後套用的覆蓋先套用的。每一層都可以省略，層數不限。

### 2. 合併規則

| 值的型別 | 規則 | 例子 |
|:--|:--|:--|
| 對照表（mapping） | 深合併：子層新增的鍵保留，同名鍵由子層覆蓋 | 上層 `{p: 1, q: 1}`、租戶 `{q: 9}` → `{p: 1, q: 9}` |
| 清單（list） | 整個取代，不串接 | 上層 `[ns-a, ns-b]`、租戶 `[ns-c]` → `[ns-c]` |
| 純量（數字、字串） | 子層覆蓋 | 上層 `200`、租戶 `"150"` → `"150"` |

三個例外：

- **`_metadata` 不從 `_defaults.yaml` 繼承**，也不出現在最終設定裡。根目錄平台檔的 `tenants.<id>._metadata` 不屬於這條鏈，它與租戶檔的 `_metadata` 逐鍵合併（規則見 [config-driven](../design/config-driven.md)）。
- **子目錄 `_defaults.yaml` 不帶保留鍵**（§4）。路由鍵 `_routing`、`_routing_*` 除外，它們有自己的繼承鏈（§9）。
- **`_custom_alerts`（租戶自訂告警）不跨層合併**：每個租戶只取一處，租戶自己的，否則根目錄平台檔的 `tenants:` 條目，否則 profile（[ADR-105](105-custom-alert-engine.md) §3）。

### 3. 範例

```yaml
# conf.d/_defaults.yaml（根目錄）
defaults:
  pg_stat_activity_count: 500
  pg_replication_lag_seconds: 30
  pg_locks_count: 300
```

```yaml
# conf.d/finance/_defaults.yaml（domain 層，金融更嚴格）
defaults:
  pg_stat_activity_count: 200
  pg_locks_count: 100
```

```yaml
# conf.d/finance/fin-db-001.yaml（租戶檔）
tenants:
  fin-db-001:
    pg_stat_activity_count: "150"
```

`da-guard effective --config-dir conf.d` 的輸出（節錄；`…` 處是內建層其餘的鍵）：

```json
"effective_config": {
  "container_cpu": 80,
  …
  "pg_locks_count": 100,
  "pg_replication_lag_seconds": 30,
  "pg_stat_activity_count": "150",
  …
},
"key_sources": {
  "container_cpu":              {"layer": "builtin"},
  …
  "pg_locks_count":             {"layer": "defaults", "file": "finance/_defaults.yaml", "level": 1},
  "pg_replication_lag_seconds": {"layer": "defaults", "file": "_defaults.yaml", "level": 0},
  "pg_stat_activity_count":     {"layer": "tenant",   "file": "finance/fin-db-001.yaml"},
  …
},
"source_hash": "45006e7b8bf54ba3",
"merged_hash": "277912adb490c0d1"
```

`da-guard served-values --config-dir conf.d` 顯示 `/metrics` 送出同樣的值。

- **租戶的值加引號，`defaults:` 裡不加。** 租戶的閾值是字串或帶排程的物件，未加引號的數字會被 `check_confd_schema.py` 擋下；`defaults:` 收數字。
- **閾值要在根目錄宣告過，子目錄與租戶寫的值才送得出去。** 算已宣告的有三種：根目錄 `defaults:` 給了值、列在根目錄的 `optional_overrides:`（只宣告這些鍵存在、不給平台預設值的清單），或在內建層裡。把範例根目錄的 `pg_locks_count` 拿掉，最終設定仍顯示 100，`/metrics` 卻不送：`not_served`（§10）標 `undeliverable`，da-guard 以 `subtree_default_undeliverable` 報錯，結束碼 1。租戶檔寫了沒宣告的鍵，`/metrics` 同樣不送；由 `da-guard key-verdict` 與 tenant-api 的寫入判定判為 `unread` 的 error，da-guard 主報告不報。
- **`<鍵>_critical` 的條件更嚴**：exporter 只在基底有值時送 critical 列，所以基底要在根目錄 `defaults:` 有值或在內建層裡（包括 off，§11），只列在 `optional_overrides:` 不夠。根目錄 `defaults:` 的 `<鍵>_critical` 是每個租戶的 critical 預設值，租戶可以覆寫，同樣只在基底有值時送出。

### 4. 閾值寫 `null` 等於這一層沒寫

**要關掉告警，寫 `"disable"`，不是 `null`。** YAML 裡 `kx:` 後面留白，解析出來和 `kx: ~` 一樣是 `null`；如果 `null` 代表關閉，忘了填值就會靜靜關掉一條告警。設定寫錯時，寧可多出告警，也不要少掉告警。

| 寫在哪裡 | 閾值寫 `null` | 閾值寫 `"disable"` |
|:--|:--|:--|
| 租戶檔 | 仍拿到上層的值；但 `check_confd_schema.py` 會擋，要沿用上層就刪掉這個鍵 | 關掉這個租戶的 |
| 子目錄 `_defaults.yaml` | 仍拿到上層的值 | 關掉這棵子樹的 |
| 根目錄 `defaults:`，內建層裡的鍵 | 用內建層的值 | 整棵樹關掉（§11） |
| 根目錄 `defaults:`，其他鍵 | 等於沒宣告：不送 series（不是門檻 0），租戶或子目錄給的值也送不出去，da-guard 以 `root_default_null_undeclared` 或 `subtree_default_undeliverable` 指名；另列在 `optional_overrides:` 就照常送 | 讀不了的值：只拒收那個鍵，同檔其他閾值照送，da-guard 以 `root_default_refused` 報錯，結束碼 1 |

其他鍵寫 `null` 的效果不同：

- **`_routing` 的 `group_by`、`group_wait`、`group_interval`、`repeat_interval`**：不沿用上層的值，產出的 route 不帶這個欄位；`group_by: []` 相同。`group_by` 寫 `""` 或 `0` 是型別錯誤：路由產生器回 1，什麼都不產生。三個時間欄位寫 `""`、`0`、`[]` 時產生器同樣略去欄位，但 `check_confd_schema.py` 會擋。
- **`_routing.receiver`**：租戶寫 `null`，路由產生器印 WARN 並略過這個租戶，它的告警交回 Alertmanager 的根路由。
- **保留鍵**：租戶這一側寫 `null` 會刪掉往下傳來的值，租戶拿到平台預設：`_state_<filter>` 依根目錄 `state_filters` 的 `default_state`，`_severity_dedup` 開啟，`_silent_mode` 不靜音，`_metadata` 全空。`check_confd_schema.py` 對多數這類 `null` 會擋，要回到平台預設就刪掉這個鍵；`_severity_dedup: ~` 是 schema 允許的例外。

**子目錄 `_defaults.yaml` 不帶保留鍵**：寫在子目錄 `defaults:` 裡的保留鍵，exporter 一律不套用。寫了非 `null` 的值時，da-guard 以 `subtree_default_reserved_key` 報錯，結束碼 1：

| 子目錄的值 | 租戶這一側 | da-guard | `/effective` 的這個鍵 | `not_served` | `/metrics` 送出 |
|:--|:--|:--|:--|:--|:--|
| 非 null | 沒寫或 `null` | 報 error | 不出現 | `value_rejected`，指向子目錄檔 | 平台預設 |
| 非 null | 非 null | 報 error | 租戶這一側的值 | 不列 | 租戶這一側的值 |
| `null` | 沒寫或 `null` | 不報 | 不出現 | 不列 | 平台預設 |
| `null` | 非 null | 不報 | 租戶這一側的值 | 不列 | 租戶這一側的值 |

- **哪些寫法算 `null`**：`kx:` 與 `kx: ~` 對每個保留鍵都算。`kx: {default: null}` 在子目錄對每個鍵都算；在租戶這一側則不含 `_metadata`、`_routing`、`_routing_defaults`、`_routing_enforced`，這幾個鍵整個 mapping 原樣保留，`default:` 只是其中一個欄位。
- **兩個例外**：保留鍵登錄表沒有的 `_` 鍵（例如 `_x`），`not_served` 的原因是 `unregistered`；`_metadata` 從不出現在 `/effective`，所以子目錄寫了非 `null` 的 `_metadata` 一律列入 `not_served`，租戶自己的 `_metadata` 照常送出。
- **修法**：把值寫進各租戶自己的 `tenants:` 條目，刪掉子目錄那一行；`_state_<filter>` 也可以改根目錄的 `default_state`（整棵樹一起變）。

### 5. `_defaults.yaml` 裡哪些鍵進最終設定

**`defaults:` 底下的鍵、根目錄平台檔的 `tenants:` 區塊與 `profiles:` 區塊，進最終設定與 `merged_hash`。**

- **`defaults:`**：根目錄的 `_defaults.yaml` 一定要有它，沒有時 exporter 不讀其中的閾值，`/effective` 照樣顯示，`not_served` 標 `root_defaults_unwrapped`。子目錄的檔沒有 `defaults:`（或寫成 `null`）時，整份文件都當成預設值併入；但 schema 只允許這種檔的頂層出現固定的鍵，直接寫閾值鍵會被擋下。
- **根目錄平台檔的 `tenants:`**：平台給既有租戶的預設值，`key_sources` 標 `layer: platform`。同一個鍵由租戶檔勝出，與檔名排序無關。平台檔不能建立租戶，沒有租戶檔宣告的條目被忽略並記 WARN；子目錄平台檔的 `tenants:` 不被讀取，也記 WARN。
- **根目錄平台檔的 `profiles:`**（通常寫在 `_profiles.yaml`）：租戶寫 `_profile: std` 選用時進入最終設定，`key_sources` 標 `layer: profile`。改 profile 的值，只動到沒把那個鍵蓋掉的租戶的 `merged_hash`。

根目錄同時有 `_defaults.yaml` 與 `_defaults.yml` 時只讀前者，後者整份被忽略並記 WARN。

**下列頂層鍵各有自己的讀取程式，改了不一定反映在 `merged_hash`**，要到讀它的地方確認。這張表不是全部；不在表上的鍵，先找到讀它的程式再判斷：

| 你改的鍵 | 去哪裡確認 |
|:--|:--|
| `state_filters` | `/metrics` 的 `user_state_filter{tenant,filter,severity}` |
| `_routing_defaults`、`_routing_enforced` | `generate_alertmanager_routes.py --config-dir conf.d/ --output-alertmanager --dry-run` 的完整輸出，改前改後對照 |
| `_custom_alerts` | `da-guard served-values` 的 `custom_alerts`（寫在 `_defaults.yaml` 裡的不送出，也不編譯成規則） |
| `max_metrics_per_tenant` | 每個租戶最多送幾條閾值 series。只認根目錄 `_defaults.yaml` 的頂層；寫在子目錄或租戶檔會記 WARN 並忽略，租戶因此不能替自己調高上限。未設或 0 時上限是 500，負值表示不截斷 |

### 6. 不要把頂層鍵縮排進 `defaults:`

想讓頂層鍵「出現在最終設定裡」而把它縮排進 `defaults:`，讀它的程式就找不到它了；結果依值的型別而定，而 `check_confd_schema.py` 對每一種都回 `OK`：

| 縮排進去的 | 結果 |
|:--|:--|
| 值是對照表或清單 | exporter 丟掉**整份檔**，同檔的其他閾值一起消失；log 有 `ERROR: skip unparseable defaults/profiles file …`，`da_config_defaults_unusable{reason="parse_failure"}` 變 1，da-guard 結束碼 3 |
| 值是讀不成數字的純量 | 只拒收那個鍵，da-guard 報 `root_default_refused` |
| 保留鍵，值是數字或字串（例如 `_severity_dedup: disable`） | 不傳給任何租戶，最終設定卻顯示它；`not_served` 標 `root_defaults_reserved`，da-guard 報 `root_defaults_reserved_key`（error），訊息寫出該寫在哪裡 |
| 值是數字（例如 `max_metrics_per_tenant: 100`） | 變成每個租戶的一條閾值 series，沒有任何警告 |

`_routing_defaults` 縮排後，沒有自己 `_routing`、也沒有 routing profile 的租戶整條 route 消失：路由產生器印出訊息但結束碼仍是 0，加 `--validate` 才回 1。

### 7. 雙雜湊與重新載入

| 雜湊 | 怎麼算 | 用途 |
|:--|:--|:--|
| `source_hash` | 租戶檔位元組的 SHA-256，取前 16 個十六進位字元 | 租戶檔有沒有變 |
| `merged_hash` | 各層寫下的值疊成一份（規則見下），轉成正規化 JSON（鍵排序、無空白）後的 SHA-256，取前 16 個十六進位字元 | 租戶拿到的設定有沒有變 |

以範例的 `fin-db-001` 對照：

```bash
$ sha256sum conf.d/finance/fin-db-001.yaml | cut -c1-16
45006e7b8bf54ba3
$ da-guard effective --config-dir conf.d | jq -jcS '.tenants["fin-db-001"].effective_config' | sha256sum | cut -c1-16
277912adb490c0d1
```

範例裡根目錄的 `pg_locks_count` 改成什麼值或拿掉，`merged_hash` 都還是 `277912adb490c0d1`：finance 層已經覆蓋了它。

**疊成一份的規則**：

- **閾值每個只算一個值**：寫了它的各層裡最靠近租戶的那一層整份勝出，鍵用那一層的寫法。較靠近根目錄的各層寫的值，不論用新名稱還是舊名稱（例如 `mysql_threads_running` 與舊名 `mysql_cpu`），都不算進去；排程（帶 `default:` 的 mapping）也不與上層逐欄合併。這和 `/metrics` 送出的形狀相同。
- **其他鍵**（保留鍵與不是排程的 mapping）照 §2 深合併；保留鍵寫 `null` 刪掉上層傳來的值。
- **算的是寫下的值**：`80` 改成 `"80"` 雜湊就變，`/metrics` 送的值不變。`/metrics` 不送的值也照寫下的算，所以上面那條指令一般等於 `merged_hash`，但不保證。
- **不看時間**：值過了 `expires:`，雜湊不會在沒有改檔的情況下自己變。
- **內建層的值也算**：平台改了內建表的某個值，沒覆寫那個鍵的租戶 `merged_hash` 跟著變。

以 `tenant-verify --expect-merged-hash` 比對的快照，只能拿同一套規則的版本比對；升級改了規則就要重新記下。

**重新載入的時機**：exporter 每 30 秒（`-reload-interval`）掃描一次。偵測到變動後等 300 毫秒（`-scan-debounce`）再載入，把接連發生的變動合成一次（這叫去抖動，debounce），`git pull` 一次改了 20 個檔也只重新載入一次。

檔案沒變也可能重新載入：過了 `expires:` 的閾值等於沒寫，改送上層的值（上層都沒有給值時照送原值），所以到了樹裡下一個 `expires:` 的時刻，exporter 會重新合併。重新合併一直沒提交時（例如載入被拒），exporter 照送上一版，已過期的值也照送；超過 5 分鐘由告警 `ConfigExpiryRebuildOverdue` 通知。

**每次重新載入都重建全部設定。** 兩個雜湊決定的是這次變更記成什麼，供 metrics 使用：

```
租戶檔的 source_hash 變了            → applied（reason=source；新租戶 reason=new；檔案刪除 reason=delete）
否則，鏈上的 _defaults.yaml 或根目錄平台檔裡該租戶的條目變了：
  merged_hash 變了                    → applied（reason=defaults）
  沒變，且變動的鍵都被租戶這一側覆蓋   → shadowed
  其餘沒變的                          → cosmetic（只改註解、順序、空白；只改根目錄的 _routing_defaults；
                                         或變動的鍵已被較深一層的 _defaults.yaml 蓋掉）
```

各項指標見 [config-driven](../design/config-driven.md)；其中 `da_config_blast_radius_tenants_affected{reason,scope,effect}` 是每次重新載入受影響租戶數的分布。雜湊不當 metric label 用，避免 series 數量爆增。

### 8. 有些頂層鍵的變更，最終設定看不到

根目錄的 `_routing_defaults` 與 `state_filters` 不進最終設定，改了之後 `merged_hash` 不動，所以 `/effective`、`describe_tenant`、`tenant-verify` 都看不到這些變更。這是為了 §7 的歸類正確而刻意接受的代價（理由見替代方案 D），有兩個後果：

- **`effect="cosmetic"` 不代表只改了註解。** 只改根目錄 `_routing_defaults`，或改的鍵已被較深一層的 `_defaults.yaml` 蓋掉，也記成 cosmetic。
- **`da-tools tenant-verify --expect-merged-hash` 在這裡不是證據。** 只改根目錄 `_routing_defaults` 之後它回 0，意思是這一面沒被涵蓋，不是回滾已經驗證。

「這次變更影響了誰」要看各讀取端的輸出，由 config-diff 回答（[ADR-204](204-config-diff-compares-rendered-output.md)）。

### 9. 路由設定沿目錄逐層繼承

根目錄的 `_routing_defaults` 不進最終設定（租戶自己的 `_routing` 會進），但路由設定沿著同一棵目錄有自己的繼承鏈。以下的結束碼都是 `generate_alertmanager_routes.py` 的；回 2 時什麼都不產生。

**放在哪裡讀**：根目錄從任一 `_` 開頭的檔的頂層讀 `_routing_defaults` 與 `_routing_enforced`。子目錄每一層只讀該層 `_defaults.yaml`（或 `_defaults.yml`）頂層的 `_routing_defaults`；寫在子目錄其他 `_` 檔裡的會被略過並記 WARN，`--validate` 回 1。

**怎麼合併**：各層逐頂層鍵淺合併，深層勝出；接著疊上 routing profile，最後是租戶自己的 `_routing`：

```
rd(t)       = 根目錄._routing_defaults ⊕ 第 1 層 ⊕ … ⊕ 租戶所在的那一層
resolved(t) = rd(t) ⊕ profiles[t._routing_profile] ⊕ t._routing

  a ⊕ b：b 的每個頂層鍵整個取代 a 的同名鍵，不往下遞迴
```

例如根目錄給 `receiver` 與 `group_wait: 60s`、`a/_defaults.yaml` 給 `group_wait: 10s`，`a/` 底下的租戶得到根目錄的 `receiver` 與 10s。採淺合併是因為 `receiver` 若深合併，子層把 `type` 從 `slack` 改成 `pagerduty` 時會留下上層的 `api_url`，把兩種 receiver 的欄位混在一起。

**限制**：

- 子目錄的 `_routing_defaults` 不能把 `receiver` 或 `overrides` 寫成 `null`（回 2），否則整個子樹沒有自己 receiver 的租戶都會失去 route。
- `_routing_enforced`（平台強制的路由）只認根目錄，出現在子目錄回 2。只作用於某個子樹的強制路由目前不支援，等到有客戶或團隊明確需要時再評估。
- routing profile（`_routing_profiles.yaml`）可以放在子目錄，只對該層以下的租戶可見；同一個名稱在整棵樹只能定義一次，重複回 2。
- domain policy（`_domain_policy.yaml`）可以放在子目錄，只約束該子樹；點名子樹外的租戶不生效，加 `--strict` 時是錯誤（回 1），否則記 WARN。不同層的 policy 疊加判定，租戶要同時滿足每一條。
- 同一個租戶 id 宣告在兩個檔，回 1。

### 10. 最終設定與 `/metrics` 不一致時

同一棵樹上，`/effective` 與 `/metrics` 可能給出不同的值，例如子目錄的值根目錄沒宣告、某個檔語法壞掉。決定如下：

1. **最終設定逐字顯示每一層寫下的值，不送的值在 `not_served` 逐鍵標出原因與來源檔。** 閾值顯示原文，因為 exporter 讀的就是原文：子目錄寫 `017`，最終設定顯示 `"017"`、`/metrics` 送 17；寫 `0x1F`，最終設定顯示 `"0x1F"` 並標 `value_rejected`，`/metrics` 改送上一層的值。唯一的例外是子目錄寫的保留鍵（§4 的表）。原因是封閉集合，清單見 [CLI 參考的 `da-guard effective`](../cli-reference.md#guard)。
2. **原因取自 exporter 載入與解析時自己的判定，不靠比對兩份輸出。** 合法寫法的原文與送出值本來就可能不同（例如 `"60:critical"`），用值比對會誤判。
3. **`not_served` 為空不代表 `/metrics` 送的就是最終設定顯示的值。** 租戶覆寫過了 `expires:` 時，最終設定顯示原文，`/metrics` 送的是刪掉那一行時租戶會拿到的值，`not_served` 仍是空的。
4. **鏈上語法壞掉的 `_defaults.yaml` 不讓租戶消失。** 最終設定把它當成空檔，租戶照常回傳並列在 `chain_parse_failed`，`merged_hash` 以略過該檔後的鏈計算。tenant-api 回 HTTP 200，`da-guard effective` 與主檢查都以結束碼 3 結束。
5. **鍵名保留撰寫者的拼法。** 舊拼法（例如 `mysql_cpu`）不算 `not_served`：`/metrics` 以正式名稱送出同一個閾值，對照在 `da-guard served-values` 的 `aliases`。

### 11. 內建層：平台預設啟用的閾值由讀取端自己帶著

閾值登錄表（`rule-packs/threshold-registry.yaml`，平台所有閾值鍵的唯一來源）的鍵與平台值編譯進 exporter、da-guard 與 tenant-api，排在根目錄 `_defaults.yaml` 之下。標為 `arming: default` 的鍵帶平台的數字；標為 `operator` 的鍵（平台不主張值、要部署方自己校準）值是 off。`_critical` 鍵不在內建層。

**為什麼**：預設值若由 `da-tools init` 連數字複製進客戶的根目錄檔，那份檔案之後歸客戶所有，平台新增的鍵與重新校準的值都進不來，對應的告警不會響，也沒有錯誤訊息。由讀取端帶著，客戶的樹只放覆寫與退出，預設值跟著程式升級。

**一條規則決定它的所有行為：內建層給的值，效果等同把同一個數字寫在根目錄 `defaults:`，差別只有來源標示。** 根目錄給了數字就用根目錄的；沒寫、寫 `null` 或寫了讀不了的值（da-guard 照舊報 `root_default_refused`），都拿內建值。所以子目錄與租戶可以覆寫它或寫 `"disable"`（過了 `expires:` 就失效），租戶寫的 `<鍵>_critical` 也會送出。

| 想要的結果 | 寫法 |
|:--|:--|
| 用平台值，並跟著平台之後的校準 | 不寫這個鍵 |
| 整個平台用自己的數字（也等於釘住，不跟平台變動） | 根目錄 `defaults:` 寫 `<鍵>: 70` |
| 整個平台預設不要這條告警（子目錄、profile 或租戶給了值仍會開回） | 根目錄 `defaults:` 寫 `<鍵>: "disable"` |
| 某一層子目錄或某個租戶不要這條告警 | 子目錄 `_defaults.yaml` 或租戶檔寫 `<鍵>: "disable"` |
| 某個租戶用自己的數字 | 租戶檔寫 `<鍵>: "70"` |

例：`conf.d/_defaults.yaml` 寫 `defaults: {redis_connected_clients: 1000}`，`conf.d/t1.yaml` 寫：

```yaml
tenants:
  t1:
    pg_connections: "70"
    pg_replication_lag_critical: "60"
    container_cpu: "disable"
```

`da-guard served-values --config-dir conf.d` 給 `t1`（節錄）：`pg_connections` 70、`pg_replication_lag` 30（內建層）、`pg_replication_lag_critical` 60（severity `critical`）、`redis_connected_clients` 1000，以及內建層其餘有數字的鍵；`container_cpu` 沒有列。在根目錄 `defaults:` 再加一行 `pg_replication_lag: "disable"`，`pg_replication_lag` 與 `pg_replication_lag_critical` 兩列都消失，其餘不變。

**根目錄讀不了時，內建層整個撤掉。** 根目錄 `_defaults.yaml` 不存在或 `defaults:` 是空的，是合法的樹，內建層照常給值。檔案存在卻讀不了（語法錯、symlink 指向不存在的檔）時，整棵樹不送任何預設列，da-guard 結束碼 3：寫在裡面的退出也讀不到，這時送出平台值，等於替客戶打開他關掉的告警。

**off 的鍵**：off 算「根目錄有值」，所以租戶、profile、子目錄給的值與 `<鍵>_critical` 都送得出去，不必在根目錄宣告或列進 `optional_overrides:`；off 本身不送基底列，也不關掉整族。與有數字的鍵不同的一點：上層都沒有給值時，值過了 `expires:` 照送，因為退回 off 會讓告警悄悄消失；tenant-api 寫入時擋下這種 `expires:`，已在磁碟上的由 exporter 載入時記 WARN。

**根目錄的 `"disable"`** 由每個租戶繼承，關掉整族：基底、`<鍵>_critical` 與維度鍵 `<鍵>{…}`（[ADR-205](205-keys-no-reader-reads-are-judged-by-measurement.md) §8）。子目錄、profile 或租戶給了基底值，那個範圍的整族就回來；租戶自己的 `"disable"` 過期後，落回這個繼承來的 `"disable"`。它比子目錄嚴格：

- **只收 `disable` 這個字**（大小寫不拘）。子目錄也收 `false`、`off`、`disabled`；根目錄一行影響整棵樹，收這些別名的話，一個誤填的值就會靜靜關掉一族。在根目錄它們以 `root_default_refused` 報錯，該鍵照送平台值。
- **不收排程與 `expires:`**：根目錄的值只能是純量，寫成排程的根目錄檔整份讀不了。限時關閉寫在子目錄或租戶檔。
- **只對內建層裡的鍵有效**，其他鍵見 §4。
- **根目錄不得同時給同一族的 `<鍵>_critical` 或 `<鍵>{…}` 值**：那些值跟著基底關掉，是自相矛盾，da-guard 以 `root_disable_family_value` 報錯。
- **不能用 `optional_overrides:` 列名代替**：列名關不掉預設啟用的告警，da-guard 以 `root_optional_builtin` 報錯。

**改動內建表是 breaking change**：它在客戶的 repo 沒有任何 diff 的情況下改變告警行為。內建表由 `check_threshold_registry.py --regen` 從登錄表生成 Go 原始碼，並以內容的 SHA-256 前 12 個字元（摘要）命名；`--ci` 要求新摘要出現在一份標 `⚠️ breaking` 的 `changelog.d/` 片段或已發布的 `CHANGELOG.md` 裡。

**元件以摘要對齊，不以版號**：exporter、da-tools（內含 da-guard）、tenant-api 各有自己的發布線，規則包沒有，「同一版」沒有可以比對的東西。落差的後果依方向而定，資料面都不報錯：

| 落差 | 結果 |
|:--|:--|
| 規則包的登錄表比 exporter 新 | 新的預設啟用鍵沒有內建值，告警不響 |
| exporter 比規則包新 | 新增的鍵多出沒有規則讀的列；重新校準過的值由舊規則照讀 |
| CI 的 da-guard 或 tenant-api 比部署中的 exporter 新 | 靠內建層的樹或寫入在檢查端通過，exporter 卻不送那些列（[ADR-203](203-conf-d-is-parsed-once.md) §6） |

**怎麼看出落差**：

- `da-tools validate-config` 的 `platform_defaults` 列印出 da-tools 帶的摘要，與這棵樹怎麼處理每個預設啟用鍵（`builtin`、`overridden`、`opted_out`），再按規則包列出 off 的鍵與設了它的租戶數。
- exporter 送 `da_config_builtin_defaults_info{digest}` 與 `da_config_builtin_default_state{key,state}`（多一種狀態 `withheld`：內建層撤掉了），tenant-api 送 `tenant_api_builtin_defaults_info{digest}`。
- 平台規則包帶告警 `BuiltinDefaultsDigestMismatch`：exporter 或 tenant-api 的摘要與規則包不同、或沒送摘要，持續 30 分鐘就觸發。同一個 Prometheus 載入兩份摘要不同的平台規則包時，由 `BuiltinDefaultsRulePackDigestsDiffer` 觸發。⚠️ threshold-exporter 的 Helm chart 不出貨規則包，沒有部署平台規則包的環境沒有這兩條告警；CI 裡的 da-guard 不送指標，它與 exporter 的落差也要自己比對摘要。

**與升級的先後**：沒有內建表的舊 exporter 對刪掉的鍵什麼都不送，讀到根目錄的 `"disable"` 會丟掉整份檔。所以：

- 刪掉根目錄裡與平台相同的數字，要等所有讀取端都升級完。`da-tools migrate-builtin-defaults` 刪除這些複製品，並在寫入前核對 exporter 的摘要（見 [CLI 參考](../cli-reference.md#migrate-builtin-defaults)）。
- 根目錄的 `"disable"` 要與升級放在同一個變更：早了舊 exporter 丟掉整份檔，晚了不要的告警會先響。
- 回退到沒有內建表的版本之前，先把刪掉的數字放回去。

完整步驟見[漸進遷移 playbook](../scenarios/incremental-migration-playbook.md) 的〈內建閾值的升級順序〉。

### 12. 共用值寫在 `_defaults.yaml`，租戶檔只寫差異

1. **共用的閾值寫在這群租戶共同上層目錄的 `_defaults.yaml`**，放在 `defaults:` 底下。
2. **與繼承值相同就不寫。** 租戶檔裡的每一行因此都是刻意的偏離，審查的人不必猜它是要釘住這個值、還是忘了刪的舊行。
3. **每個租戶仍有自己的租戶檔。** 租戶由租戶檔宣告：沒有檔，就沒有這個租戶。沒有鍵要覆寫的租戶寫成空 mapping。
4. **預設值取這群租戶的中位數，不取平均**，一個離群的租戶才不會把它拉偏。這是給整理 conf.d/ 的人的準則，沒有工具替你算，也沒有檢查守它；導入客戶規則的 [`da-tools migrate`](../cli-reference.md#migrate) 是逐租戶的，不會產生這種形狀。

三個租戶的閾值是 80、95、80，中位數 80 寫進 `_defaults.yaml`；`db-a` 多寫了一行相同的值，照本規則應刪掉：

```yaml
# conf.d/_defaults.yaml
defaults:
  mysql_connection_usage_percent: 80
```

```yaml
# conf.d/db-a.yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "80"
```

`db-b.yaml` 以同樣的形狀寫 `"95"`，`db-c.yaml` 什麼都不覆寫，寫 `tenants: {db-c: {}}`。

`da-guard served-values --config-dir conf.d` 給 `db-a` 80、`db-b` 95、`db-c` 80。`da-guard --config-dir conf.d` 指出 `db-a` 那一行（結束碼 0；摘要與掃描清單省略）：

```text
### Warnings (informational)

| Tenant | Field | Kind | Message |
|--------|-------|------|---------|
| db-a | mysql_connection_usage_percent | redundant_override | tenant "db-a" overrides "mysql_connection_usage_percent" with the same value as the new defaults; remove the override and rely on inheritance |
```

**`redundant_override` 是警告，不擋 merge**：多餘的覆寫執行時無害，只讓意圖變模糊。要擋就在 CI 加 `--warn-as-error`（結束碼 1）。判定方式：

- **閾值鍵問的是「刪掉這行會怎樣」，不比較兩個值。** 刪掉這一行、重建這個租戶之後，exporter 送出的閾值列（值、severity、label）從現在起都不變，才算多餘；排程的每個時段與 `expires:` 到期之後也比。寫法（`80`、`"80.0"`、`"80:warning"`）、子目錄與 profile 的繼承因此都照 exporter 的讀法決定。
- **保留鍵只在它的值是這一行唯一的作用時才判**：exporter 是唯一讀者，且值是與繼承值相同的純量（目前是 `_silent_mode` 與 `_state_*`）。其他保留鍵另有讀者，或帶結束日期、每週時段，比對執行當下的 `/metrics` 會判錯。
- **一個原因只報一條 finding**：值被拒收、鍵沒有讀取端讀等，已由別的 finding 負責的行不再報多餘。

## 後果與已知限制

- **好處**：同一個預設值只寫一次，整棵子樹繼承；預設值變更能逐租戶歸類成 applied、shadowed 或 cosmetic，metrics 看得出一次變更真正影響了誰。
- **省略一個鍵的意思是「用平台值」**（§11）。平台改了內建表，會在客戶沒有 diff 的情況下改變告警；不接受的客戶把數字寫進根目錄，就釘住了。這樣的行是刻意的，不套用 §12 的「相同就不寫」：那條規則只管租戶檔。
- 只改租戶檔的註解也記成 applied：租戶檔那條分支不比對 `merged_hash`（§7）。
- 沒有 `defaults:` 的子目錄檔整份併入，改它的頂層鍵（例如 `state_filters`）會讓該子樹每個租戶的 `merged_hash` 都動。
- 內建層多出的列計入 `max_metrics_per_tenant`。超過上限時 exporter 截斷，先被截掉的可能是租戶自己寫的列；da-guard 以 `cardinality_exceeded` 指名這些租戶，結束碼 1。

## 考慮過的替代方案

### A：只用一個雜湊（只看租戶檔）

預設值變更時只能把所有租戶都記成受影響。exporter 每次重新載入都重建全部設定，所以雙雜湊買到的是正確的歸因，不是省下載入工作。

### B：用檔案系統事件（inotify／fsnotify）取代週期掃描

在 container 掛載的目錄（ConfigMap 投影卷、NFS、FUSE）上，檔案變動事件不可靠；kernel 也限制每個使用者能掛的監看數，千租戶的目錄樹可能用完。週期掃描的實測成本見 [benchmarks §1](../benchmarks.md#1-規模能撐多少租戶)。

### C：清單串接而非取代

寫 `group_by` 的人想的是「換成這個」，不是「再加上這個」。

### D：把 `_routing_defaults`、`state_filters` 這類頂層鍵也併進最終設定

這是讓 §8 那些變更看得見最直接的做法，不採用的理由有三：

1. **歸因失真。** 每次平台路由編輯都會把每個租戶記成 applied，實際的載入工作卻不變。
2. **既存的雜湊全部失效。** `merged_hash` 是 `tenant-verify --expect-merged-hash` 的比對值，改變定義會讓所有存下來的值對不上。
3. **深合併表達不了路由的語意。** 租戶的 `_routing` 是逐頂層鍵覆蓋 `_routing_defaults`。改平台的 `group_wait` 時，自帶 `_routing.group_wait` 的租戶 route 完全不變，深合併卻可能把它記成受影響。

### E：內建層的其他做法

- **由 init 複製預設值，靠檢查點名缺的鍵**：訊號只給有跑檢查的部署，而且每次平台新增鍵，每個客戶都要手動補一次。
- **讓 init 重跑來更新**：`init --force` 會重寫它產生的每一個檔，丟掉所有手改。
- **登錄表隨規則包出貨、exporter 在執行期讀檔**：CI 裡的 da-guard 與 tenant-api 手上沒有那個檔，三個讀取端的答案會不同，違反「同一棵樹只有一個答案」（ADR-203）。
- **只在組裝 ConfigMap 時注入預設值**：自帶 ConfigMap 的部署與 tenant-api 的 Git 工作目錄拿不到。
- **用 `optional_overrides:` 列名當退出**：這份清單寫在客戶的樹裡，日後平台把清單上的鍵升為預設啟用時，既有的樹會把它讀成已退出，也沒有錯誤。
- **讓根目錄的 `null` 代表退出**：理由同 §4，留白的鍵不該靜靜關掉告警。
- **只對部署了對應規則包的租戶給值**：exporter 不知道部署了哪些規則包，只能從樹的內容推論，會誤判。多給的列也不會多出告警：告警要響還需要規則包已部署、指標存在。
- **升級時自動刪掉客戶檔裡與平台相同的數字**：那個數字可能是刻意釘住的，該由客戶決定。

### F：`merged_hash` 的其他算法

- **照逐欄合併的結果算**：同一個閾值的新舊兩種名稱會並存，而 `/metrics` 只送一個，所以改一個已經被蓋掉的值也會讓雜湊變、被記成 applied。
- **照 `/metrics` 當下送出的值算**：值過了 `expires:`，雜湊會在沒有任何檔案變更時自己變，被記成一次變更；`80` 與 `"80"` 這種寫法上的差異也看不到了。

### G：閾值放哪裡的其他做法

- **每個租戶寫完整的租戶檔**：改一個共用值要改每個檔，刻意的偏離也淹沒在重複的值裡。
- **閾值全部寫進 `_defaults.yaml`**：失去逐租戶微調的能力。
- **預設值取平均**：一個離群值就把預設拉偏，與多數一致的租戶也得寫覆寫。

## 實作位置

- 繼承、合併與雜湊：`components/threshold-exporter/app/pkg/config/`（exporter、da-guard、tenant-api 共用）；內建表在同目錄的 `builtin_defaults_gen.go`。
- 重新載入與變更歸類：`components/threshold-exporter/app/config_debounce.go`。
- 多餘覆寫的檢查：`components/threshold-exporter/app/internal/guard/redundant.go`。
- 路由繼承：`scripts/tools/ops/_grar_parse.py`、`_grar_merge.py`。
- Schema：`docs/schemas/platform-defaults.schema.json`（`_defaults*.yaml`）、`tenant-config.schema.json`（租戶檔）。

## 相關

- [ADR-200](200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)：conf.d/ 的目錄分層
- [ADR-207](207-configuration-split-into-immutable-configmaps.md)：conf.d/ 怎麼交付到 Kubernetes
- [ADR-105](105-custom-alert-engine.md)：`_custom_alerts`；[ADR-102](102-version-aware-thresholds-via-a-version-label.md)：依版本分開的閾值
- [ADR-205](205-keys-no-reader-reads-are-judged-by-measurement.md)：沒有讀取端讀的鍵怎麼判、`disable` 關掉什麼
- [CLI 參考：da-guard](../cli-reference.md#guard)：finding 與 `not_served` 原因清單
