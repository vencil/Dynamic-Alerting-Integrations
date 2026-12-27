---
title: "conf.d 繼承與合併規格"
tags: [architecture, config, defaults, inheritance, design]
audience: [platform-engineer, sre, contributors]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# conf.d 繼承與合併規格

> **Language / 語言：** **中文 (Current)** | [English](./conf-d-inheritance.en.md)

> ← [返回主文件](../architecture-and-design.md)

`_defaults.yaml` 各層怎麼疊到租戶身上的細節：`null` 與 `"disable"` 在每個位置的結果、主要頂層鍵由誰讀、兩個雜湊怎麼算、路由設定的限制、內建層的寫法與版本落差都在這裡。**決定了什麼、為什麼這樣選**在 [ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.md)。

「租戶這一側」「保留鍵」「最終設定」「內建層」等用語照 [ADR-201 的〈名詞〉](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#名詞)與 §11。

節號與 ADR-201 相同：程式註解寫「ADR-201 §4」時，決定在 ADR 的 §4，細節在本頁的 §4。§1（每一層都可以放 `_defaults.yaml`）、§2（合併規則）、§8（最終設定看不到的變更）只在 ADR。

## 3. 範例

下面的「範例」是 [ADR-201 §3](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#3-範例)的那棵樹。

- **引號**：租戶檔裡未加引號的數字會被 `check_confd_schema.py` 擋下。
- **沒宣告的閾值**：把範例根目錄的 `pg_locks_count` 拿掉，最終設定仍顯示 100，`/metrics` 卻不送：`not_served`（§10）標 `undeliverable`，da-guard 以 `subtree_default_undeliverable` 報錯，結束碼 1。租戶檔寫了沒宣告的鍵，`/metrics` 同樣不送；由 `da-guard key-verdict` 與 tenant-api 的寫入判定判為 `unread` 的 error，da-guard 主報告不報。
- **`<鍵>_critical`**：exporter 只在基底有值時送 critical 列，所以基底要在根目錄 `defaults:` 有值或在內建層裡（包括 off，§11），只列在 `optional_overrides:` 不夠。根目錄 `defaults:` 的 `<鍵>_critical` 是每個租戶的 critical 預設值，租戶可以覆寫，同樣只在基底有值時送出。

## 4. 閾值寫 `null` 等於這一層沒寫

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

## 5. `_defaults.yaml` 裡哪些鍵進最終設定

進最終設定與 `merged_hash` 的三種來源：

- **`defaults:`**：根目錄的 `_defaults.yaml` 一定要有它，沒有時 exporter 不讀其中的閾值，`/effective` 照樣顯示，`not_served` 標 `root_defaults_unwrapped`。子目錄的檔沒有 `defaults:`（或寫成 `null`）時，整份文件都當成預設值併入；但 schema 只允許這種檔的頂層出現固定的鍵，直接寫閾值鍵會被擋下。
- **根目錄平台檔的 `tenants:`**：`key_sources` 標 `layer: platform`。勝出順序、不能建立租戶、子目錄不讀，見[平台檔的 `tenants:` 區塊](#平台檔的-tenants-區塊)。
- **根目錄平台檔的 `profiles:`**（通常寫在 `_profiles.yaml`）：租戶寫 `_profile: std` 選用時進入最終設定，`key_sources` 標 `layer: profile`。改 profile 的值，只動到沒把那個鍵蓋掉的租戶的 `merged_hash`。展開規則見[Profile 展開](#profile-展開)。

根目錄同時有 `_defaults.yaml` 與 `_defaults.yml` 時只讀前者，後者整份被忽略並記 WARN。

**下列頂層鍵各有自己的讀取程式，改了不一定反映在 `merged_hash`**，要到讀它的地方確認。這張表不是全部；不在表上的鍵，先找到讀它的程式再判斷：

| 你改的鍵 | 去哪裡確認 |
|:--|:--|
| `state_filters` | `/metrics` 的 `user_state_filter{tenant,filter,severity}` |
| `_routing_defaults`、`_routing_enforced` | `generate_alertmanager_routes.py --config-dir conf.d/ --output-alertmanager --dry-run` 的完整輸出，改前改後對照 |
| `_custom_alerts` | `da-guard served-values` 的 `custom_alerts`（寫在 `_defaults.yaml` 裡的不送出，也不編譯成規則） |
| `max_metrics_per_tenant` | 每個租戶最多送幾條閾值 series。只認根目錄 `_defaults.yaml` 的頂層；寫在子目錄或租戶檔會記 WARN 並忽略，租戶因此不能替自己調高上限。未設或 0 時上限是 500，負值表示不截斷 |

## 6. 不要把頂層鍵縮排進 `defaults:`

想讓頂層鍵「出現在最終設定裡」而把它縮排進 `defaults:`，讀它的程式就找不到它了；結果依值的型別而定，而 `check_confd_schema.py` 對每一種都回 `OK`：

| 縮排進去的 | 結果 |
|:--|:--|
| 值是對照表或清單 | exporter 丟掉**整份檔**，同檔的其他閾值一起消失；log 有 `ERROR: skip unparseable defaults/profiles file …`，`da_config_defaults_unusable{reason="parse_failure"}` 變 1，da-guard 結束碼 3 |
| 值是讀不成數字的純量 | 只拒收那個鍵，da-guard 報 `root_default_refused` |
| 保留鍵，值是數字或字串（例如 `_severity_dedup: disable`） | 不傳給任何租戶，最終設定卻顯示它；`not_served` 標 `root_defaults_reserved`，da-guard 報 `root_defaults_reserved_key`（error），訊息寫出該寫在哪裡 |
| 值是數字（例如 `max_metrics_per_tenant: 100`） | 變成每個租戶的一條閾值 series，沒有任何警告 |

`_routing_defaults` 縮排後，沒有自己 `_routing`、也沒有 routing profile 的租戶整條 route 消失：路由產生器印出訊息但結束碼仍是 0，加 `--validate` 才回 1。

## 7. 雙雜湊與重新載入

| 雜湊 | 怎麼算 | 用途 |
|:--|:--|:--|
| `source_hash` | 租戶檔位元組的 SHA-256，取前 16 個十六進位字元 | 租戶檔有沒有變 |
| `merged_hash` | 各層寫下的值疊成一份（規則見下），轉成正規化 JSON（鍵排序、無空白）後的 SHA-256，取前 16 個十六進位字元 | 租戶拿到的設定有沒有變 |

以 [ADR-201 §3](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#3-範例)的 `fin-db-001` 對照：

```bash
$ sha256sum conf.d/finance/fin-db-001.yaml | cut -c1-16
45006e7b8bf54ba3
$ da-guard effective --config-dir conf.d | jq -jcS '.tenants["fin-db-001"].effective_config' | sha256sum | cut -c1-16
277912adb490c0d1
```

範例裡根目錄的 `pg_locks_count` 改成什麼值或拿掉，`merged_hash` 都還是 `277912adb490c0d1`：finance 層已經覆蓋了它。

**疊成一份的規則**：

- **閾值每個只算一個值**：寫了它的各層裡最靠近租戶的那一層整份勝出，鍵用那一層的寫法。較靠近根目錄的各層寫的值，不論用新名稱還是舊名稱（例如 `mysql_threads_running` 與舊名 `mysql_cpu`），都不算進去；排程（帶 `default:` 的 mapping）也不與上層逐欄合併。這和 `/metrics` 送出的形狀相同。
- **其他鍵**（保留鍵與不是排程的 mapping）照 [ADR-201 §2](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#2-合併規則) 深合併；保留鍵寫 `null` 刪掉上層傳來的值。
- **算的是寫下的值**：`80` 改成 `"80"` 雜湊就變，`/metrics` 送的值不變。`/metrics` 不送的值也照寫下的算，所以上面那條指令一般等於 `merged_hash`，但不保證。
- **不看時間**：值過了 `expires:`，雜湊不會在沒有改檔的情況下自己變。
- **內建層的值也算**：平台改了內建表的某個值，沒覆寫那個鍵的租戶 `merged_hash` 跟著變。

以 `tenant-verify --expect-merged-hash` 比對的快照，只能拿同一套規則的版本比對；升級改了規則就要重新記下。

**重新載入的時機**：掃描間隔與去抖動見[改了設定怎麼生效](config-driven.md#改了設定怎麼生效)。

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

各項指標見 [threshold-exporter 的指標參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/REFERENCE.md#指標)；其中 `da_config_blast_radius_tenants_affected{reason,scope,effect}` 是每次重新載入受影響租戶數的分布。雜湊不當 metric label 用，避免 series 數量爆增。

## 9. 路由設定沿目錄逐層繼承

以下的結束碼都是 `generate_alertmanager_routes.py` 的；回 2 時什麼都不產生。

**放在哪裡讀**：根目錄從任一 `_` 開頭的檔的頂層讀 `_routing_defaults` 與 `_routing_enforced`。子目錄每一層只讀該層 `_defaults.yaml`（或 `_defaults.yml`）頂層的 `_routing_defaults`；寫在子目錄其他 `_` 檔裡的會被略過並記 WARN，`--validate` 回 1。

**怎麼合併**（例子與為什麼採淺合併，見 [ADR-201 §9](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#9-路由設定沿目錄逐層繼承)）：

```
rd(t)       = 根目錄._routing_defaults ⊕ 第 1 層 ⊕ … ⊕ 租戶所在的那一層
resolved(t) = rd(t) ⊕ profiles[t._routing_profile] ⊕ t._routing

  a ⊕ b：b 的每個頂層鍵整個取代 a 的同名鍵，不往下遞迴
```

**限制**：

- 子目錄的 `_routing_defaults` 不能把 `receiver` 或 `overrides` 寫成 `null`（回 2）。
- `_routing_enforced`（平台強制的路由）只認根目錄，出現在子目錄回 2。
- routing profile（`_routing_profiles.yaml`）可以放在子目錄，只對該層以下的租戶可見；同一個名稱在整棵樹只能定義一次，重複回 2。
- domain policy（`_domain_policy.yaml`）可以放在子目錄，只約束該子樹；點名子樹外的租戶不生效，加 `--strict` 時是錯誤（回 1），否則記 WARN。不同層的 policy 疊加判定，租戶要同時滿足每一條。
- 同一個租戶 id 宣告在兩個檔，回 1。

## 10. 最終設定與 `/metrics` 不一致時

五項決定在 [ADR-201 §10](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#10-最終設定與-metrics-不一致時)；第 2、3 項沒有另外的細節。

- **原文與送出值（第 1 項）**：子目錄寫 `017`，最終設定顯示 `"017"`、`/metrics` 送 17；寫 `0x1F`，最終設定顯示 `"0x1F"` 並標 `value_rejected`，`/metrics` 改送上一層的值。子目錄寫的保留鍵見 §4 的表。原因是封閉集合，清單見 [CLI 參考的 `da-guard effective`](../cli-reference.md#guard)。
- **語法壞掉的 `_defaults.yaml`（第 4 項）**：`merged_hash` 以略過該檔後的鏈計算。tenant-api 回 HTTP 200，`da-guard effective` 與主檢查都以結束碼 3 結束。
- **舊拼法（第 5 項）**：對照在 `da-guard served-values` 的 `aliases`。

## 11. 內建層：平台預設啟用的閾值由讀取端自己帶著

內建值的效果等同把同一個數字寫在根目錄 `defaults:`，所以子目錄與租戶可以覆寫它或寫 `"disable"`（過了 `expires:` 就失效），租戶寫的 `<鍵>_critical` 也會送出。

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

**根目錄檔讀不了時**整層撤掉，條件與理由見 [ADR-201 §11](../adr/201-conf-d-defaults-are-inherited-level-by-level.md#11-內建層平台預設啟用的閾值由讀取端自己帶著)。

**off 的鍵過了 `expires:`** 與有數字的鍵不同：上層都沒有給值時，值過了 `expires:` 照送，因為退回 off 會讓告警悄悄消失；tenant-api 寫入時擋下這種 `expires:`，已在磁碟上的由 exporter 載入時記 WARN。

**根目錄的 `"disable"`** 關掉整族；租戶自己的 `"disable"` 過期後，落回這個繼承來的 `"disable"`。它比子目錄嚴格：

- **只收 `disable` 這個字**（大小寫不拘）。子目錄也收 `false`、`off`、`disabled`，在根目錄它們以 `root_default_refused` 報錯，該鍵照送平台值。退役鍵名（例如 `mysql_cpu`）寫的 `disable` 與現役鍵名同樣有效。
- **不收排程與 `expires:`**：根目錄的值只能是純量，寫成排程的根目錄檔整份讀不了。限時關閉寫在子目錄或租戶檔。
- **只對內建層裡的鍵有效**，其他鍵見 §4。
- **根目錄不得同時給同一族的 `<鍵>_critical` 或 `<鍵>{…}` 值**：那些值跟著基底關掉，是自相矛盾，da-guard 以 `root_disable_family_value` 報錯。
- **不能用 `optional_overrides:` 列名代替**：列名關不掉預設啟用的告警，da-guard 以 `root_optional_builtin` 報錯。

**改動內建表的檢查**：內建表由 `check_threshold_registry.py --regen` 從登錄表生成 Go 原始碼，並以內容的 SHA-256 前 12 個字元（摘要）命名；`--ci` 要求新摘要出現在一份標 `⚠️ breaking` 的 `changelog.d/` 片段或已發布的 `CHANGELOG.md` 裡。

**元件之間的落差**，後果依方向而定：

| 落差 | 結果 |
|:--|:--|
| 規則包的登錄表比 exporter 新 | 新的預設啟用鍵沒有內建值，告警不響 |
| exporter 比規則包新 | 新增的鍵多出沒有規則讀的列；重新校準過的值由舊規則照讀 |
| CI 的 da-guard 或 tenant-api 比部署中的 exporter 新 | 靠內建層的樹或寫入在檢查端通過，exporter 卻不送那些列（[ADR-203](../adr/203-conf-d-is-parsed-once.md) §6） |

**怎麼看落差**：

- `da-tools validate-config` 的 `platform_defaults` 列印出 da-tools 帶的摘要，與這棵樹怎麼處理每個預設啟用鍵；欄位見 [CLI 參考](../cli-reference.md#validate-config)。
- exporter 送 `da_config_builtin_defaults_info{digest}` 與 `da_config_builtin_default_state{key,state}`（多一種狀態 `withheld`：內建層撤掉了），tenant-api 送 `tenant_api_builtin_defaults_info{digest}`。
- 平台規則包帶告警 `BuiltinDefaultsDigestMismatch`：exporter 或 tenant-api 的摘要與規則包不同、或沒送摘要，持續 30 分鐘就觸發。同一個 Prometheus 載入兩份摘要不同的平台規則包時，由 `BuiltinDefaultsRulePackDigestsDiffer` 觸發。⚠️ threshold-exporter 的 Helm chart 不出貨規則包，沒有部署平台規則包的環境沒有這兩條告警；CI 裡的 da-guard 不送指標，它與 exporter 的落差也要自己比對摘要。

**升級、刪除複製品與回退的順序**見[漸進遷移 playbook 的〈內建閾值的升級順序〉](../scenarios/incremental-migration-playbook.md#內建閾值的升級順序)；複製品用 [`da-tools migrate-builtin-defaults`](../cli-reference.md#migrate-builtin-defaults) 刪除，它在寫入前核對 exporter 的摘要。

## 12. 共用值寫在 `_defaults.yaml`，租戶檔只寫差異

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

`redundant_override` 是警告（結束碼 0）；要擋就在 CI 加 `--warn-as-error`（結束碼 1）。判定方式：

- **閾值鍵問的是「刪掉這行會怎樣」，不比較兩個值。** 刪掉這一行、重建這個租戶之後，exporter 送出的閾值列（值、severity、label）從現在起都不變，才算多餘；排程的每個時段與 `expires:` 到期之後也比。寫法（`80`、`"80.0"`、`"80:warning"`）、子目錄與 profile 的繼承因此都照 exporter 的讀法決定。
- **保留鍵只在它的值是這一行唯一的作用時才判**：exporter 是唯一讀者，且值是與繼承值相同的純量（目前是 `_silent_mode` 與 `_state_*`）。其他保留鍵另有讀者，或帶結束日期、每週時段，比對執行當下的 `/metrics` 會判錯。
- **一個原因只報一條 finding**：值被拒收、鍵沒有讀取端讀等，已由別的 finding 負責的行不再報多餘。

## 平台檔的 `tenants:` 區塊

根目錄 `_` 開頭的檔可以寫 `tenants:`，替既有的租戶給預設值。租戶檔寫了同一個鍵就以租戶檔為準。

- **不能建立租戶**：沒有任何租戶檔宣告的租戶會被略過，並印 WARN 指出檔案與租戶。
- **好幾個平台檔給同一個值時**，檔名排序在後面的贏。
- **子目錄平台檔的 `tenants:` 不讀**，只印 WARN。
- **「同一個鍵」不看拼法**：新舊名稱（`mysql_threads_running` 與 `mysql_cpu`）算同一個鍵；依 label 的鍵不分 label 的順序與引號種類。同一個檔用兩種拼法寫同一個閾值時，只有一個生效，另一個由 da-guard 以 `value_not_served` 擋下（原因 `spelling_duplicate`）。
- **`_metadata` 逐欄位合併**：平台檔寫 `environment`、租戶檔寫 `tier`，兩個都在；同一欄位以租戶檔為準。欄位的值整份取代，清單不聯集。`_expected_exporters`、`_custom_alerts` 這類清單也是整份取代。
- `/effective` 與 `da-guard effective` 以 `platform_overlay` 標出由哪個平台檔提供；`_metadata` 照樣生效，但不在輸出裡，要查來源得看設定檔。`/simulate` 只收 `_defaults.yaml` 那條鏈，所以不含這一層。

## Profile 展開

租戶寫 `_profile: <名稱>`，就套用根目錄平台檔（通常是 `_profiles.yaml`）裡 `profiles:` 的那一組值。

- **只補沒寫的**：租戶檔與平台檔 `tenants:` 都沒寫的鍵才補，所以 profile 的優先序在它們之後、`_defaults.yaml` 之前。`_metadata` 不逐欄位補，兩者都沒寫 `_metadata` 時才整份帶入。
- **同名的 profile 寫在好幾個檔時**逐鍵合併，檔名排序在後面的贏。子目錄與租戶檔裡的 `profiles:` 不讀。
- **不補的鍵**：根目錄 `optional_overrides:` 列出、而且沒有內建閾值的鍵（在 `defaults:` 給了值也一樣）。`_critical` 結尾的鍵不受此限，照樣補。
- **不能放通知設定**：`_severity_dedup` 與 `_routing` 開頭的鍵寫在 profile 裡是錯誤，見 [`routing_in_unread_location`](../cli-reference.md#guard)。要共用通知設定，用 routing profile（[ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.md)）。
- 找不到那個名稱時什麼都不補。`/simulate` 只展開根目錄 `_defaults.yaml` 裡的 profile。
- `/effective` 與 `da-guard effective` 以 `profile_overlay` 標出補了哪些鍵，`_metadata` 同樣不在輸出裡。

## 實作位置

- 繼承、合併與雜湊：`components/threshold-exporter/app/pkg/config/`（exporter、da-guard、tenant-api 共用）；內建表在同目錄的 `builtin_defaults_gen.go`。
- 重新載入與變更歸類：`components/threshold-exporter/app/config_debounce.go`。
- 多餘覆寫的檢查：`components/threshold-exporter/app/internal/guard/redundant.go`。
- 路由繼承：`scripts/tools/ops/_grar_parse.py`、`_grar_merge.py`。
- Schema：`docs/schemas/platform-defaults.schema.json`（`_defaults*.yaml`）、`tenant-config.schema.json`（租戶檔）。
