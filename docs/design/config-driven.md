---
title: "Config-Driven 架構設計 — 三態配置、動態路由、Tenant API"
tags: [architecture, config-driven, design]
audience: [platform-engineer, devops]
version: v2.9.0
lang: zh
parent: architecture-and-design.md
---
# Config-Driven 架構設計

> **Language / 語言：** **中文 (Current)** | [English](./config-driven.en.md)

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

> ← [返回主文件](../architecture-and-design.md)

> 📖 **遇到不熟的術語**（三態、`group_left`、Dual-Hash 等）？查 [術語表](../glossary.md)。

## 2. 核心設計：Config-Driven 架構

### 2.1 三態邏輯 (Three-State Logic)

平台支援「三態」配置模式，提供靈活的預設值、覆蓋和禁用機制：

| 狀態 | 配置方式 | Prometheus 輸出 | 說明 |
|------|---------|-----------------|------|
| **Custom Value** | `metric_key: 42` | ✓ 輸出自訂閾值 | 租戶覆蓋預設值 |
| **Omitted (Default)** | 未在 YAML 中指定 | ✓ 輸出平台預設值 | 使用上層 `_defaults.yaml` 的 `defaults:` 值，沒寫則用讀取端內建的平台值 |
| **Disable** | `metric_key: "disable"` | ✗ 不輸出這一族 | 連同同族的 `<key>_critical` 與維度鍵 `<key>{…}`（含根目錄 `defaults:` 給的維度預設值）一起關掉，不論同族鍵寫在哪一層；排程式 `disable` 只在那段時間生效。根目錄 `defaults:` 給的 `<key>_critical`（每個租戶的 critical 預設值）也一起關掉。只要 critical 那一級時寫 `metric_key: "90:critical"`，並刪掉 `<key>_critical`（兩者並存會送出同一條 series，整份 `/metrics` 失敗）；只停 critical 那一級寫 `<key>_critical: disable`（[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)） |

> ⚠️ **適用條件**：上表只對有平台值、或在 `_defaults.yaml` 的 `defaults:` 有值的 key 成立。**沒有平台值的 key**（讀取端內建、值為 off，根層不必宣告；有哪些見 `da-tools validate-config` 的 `platform_defaults` 列）沒有預設可繼承——**省略＝沒有值＝不輸出 series**，不是「用預設」；那一格實際只有「填值」與「不填（靜默）」兩態。

> ⚠️ **閾值的數字只有一種寫法**（[#3457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3457)）：十進位，可帶正負號、一個小數點與 `e`／`E` 指數（`70`、`-1.5`、`.5`、`1e3`），尾數（指數以外的部分，小數點前後的數字合計）最多 20 位（前導零與尾端的零都算；指數的位數不計）。`1_000`、`0x1F`、`0x1p4`、`0o17`、尾數超過 20 位的寫法都不是數字，比照 `abc` 處理。這份文法寫在 exporter 的 recipe contract（`patterns.thresholdNumber`），exporter、da-guard、tenant-api、portal 的 RecipeBuilder、Python 工具與 JSON schema 的 `thresholdScalar` 讀的是同一份。
>
> ⚠️ **閾值必須是有限數**（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)）：`NaN`、`Inf`、`+Inf`、`-Inf`、`infinity`（大小寫不拘，帶 `:warning`／`:critical` 也一樣）不是門檻——告警拿 NaN 比較永遠為假，拿 ±Inf 比較則永遠為假或永遠為真。租戶的 base key、`<key>_critical`、宣告 key、維度鍵，以及子目錄 `_defaults.yaml` 寫這類值時，比照讀不懂的值處理：base key 改送平台預設值，其他的不送這一列；da-guard 與 `validate-config` 都以 `value_not_served` 擋下（結束碼 1），tenant-api 的寫入（含 `/tenants/batch` 與 `/groups/{id}/batch`）與 dry-run 回 400。tenant-api 對其他 exporter 讀不了的值（[#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267)，與 da-guard `value_not_served` 同一個判定；例如 `abc`、`70:high`、`disable:critical`、超出範圍的 `1e999`、不合數字文法的 `1_000`／`0x1p4`，以及 `<key>_critical` 帶 `:severity` 的值——只有根 `defaults:` 給了 `<key>_critical`、且沒給 `<key>` 時，`90:critical` 照收；其餘情況整串必須是數字）也擋，但依 [ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §12：這次寫入放進去或改動的回 400，檔案裡原本就有、exporter 讀起來沒變的只附 notice；`70`、`1e3`、`70:critical`、`disable` 照收，寫成 `null` 的 key 不算寫入、照收。根 `_defaults.yaml` 的 `defaults:` 與租戶值同一種讀法（[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）：每個值以原文經同一支數字讀法，讀不了的（非有限數，以及 `.nan`、`abc`、`0x10` 等讀不懂的值；根目錄的預設值只收數字，不帶 `:severity`）這個 key 不送預設列，比照 `optional_overrides:` 的宣告 key：租戶自己寫的值（含 `<key>_critical`）照送，沒寫的租戶沒有 series；同檔其他閾值照送，da-guard 報 `root_default_refused`（error），`validate-config` 的 `guard_errors` 列失敗。只有 mapping、list 這類不是純量的值，exporter 才丟掉整份檔。子目錄 `_defaults.yaml`、根目錄平台檔的 `tenants:`、profile 也是同一種讀法（[#3361](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3361)），`/effective`、`merged_hash` 讀到的與 exporter 一致：YAML 型別會讀錯的寫法（`017`、`0x1F`、`.nan`、`true`）在 `/effective` 以原文顯示。根 `defaults:` 只放閾值：裡面的保留鍵（`_silent_mode`、`_severity_dedup` 等）不傳給任何租戶，da-guard 報 `root_defaults_reserved_key`（error）。

> ⚠️ **閾值列的 `disable:<severity>` 不是停用**（[#3141](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3141)）：`disable:critical`、`off:warning` 寫在閾值列上，是讀不懂的值（base key 改送預設值，其他的不送），訊息指名兩種正確寫法：整個 key 停用寫 `disable`，只停 critical 那一級寫 `<key>_critical: disable`。custom alert 的 `threshold: "disable:critical"` 仍是停用這條告警（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)），不受影響。

**Prometheus 輸出示例：**

```
# Custom value (db-a 租戶)
user_threshold{tenant="db-a", component="mariadb", metric="replication_lag", severity="warning"} 10

# Default value (db-b 租戶，未覆蓋)
user_threshold{tenant="db-b", component="mariadb", metric="replication_lag", severity="warning"} 30

# Disabled (無輸出)
# (metric not present)
```

### 2.2 Directory Scanner 模式 (conf.d/)

**層次結構：**
```
conf.d/
├── _defaults.yaml         # Platform 全局預設值（Platform 團隊管理）
├── db-a.yaml             # 租戶 A 覆蓋（db-a 團隊管理）
├── db-b.yaml             # 租戶 B 覆蓋（db-b 團隊管理）
└── ...
```

**`_defaults.yaml` 內容（Platform 管理）：**
```yaml
# 維度鍵可帶的 label（#3475）：沒宣告的 label 不送出。出貨清單只有 container cpu/memory 的 version，這裡示範自訂
dimensions:
  mysql_connection_usage_percent: [instance, role]
defaults:
  mysql_connection_usage_percent: 80
  mysql_replication_lag: 30
  container_cpu: 80
  container_memory: 85

state_filters:
  container_crashloop:
    reasons: ["CrashLoopBackOff"]
    severity: "critical"
  maintenance:
    reasons: []
    severity: "info"
    default_state: "disable"
```

**`db-a.yaml` 內容（租戶覆蓋）：**
```yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "70"          # 覆蓋預設值 80
    container_cpu: "70"              # 覆蓋預設值 80
    mysql_replication_lag: "disable" # 無 replica，停用
    # mysql_threads_running 未指定 → 平台不給預設（健康值隨主機 CPU 核數而定，要依主機給值；#3778），這條告警不觸發
    # 維度標籤（每個 label 都要在上方 _defaults.yaml 的 dimensions: 為該 base 宣告，否則不產生 metric；見 §2.5 的 ⚠️）
    "mysql_connection_usage_percent{instance='db-primary:3306'}": "75"
    "mysql_connection_usage_percent{instance='db-replica:3306', role='replica'}": "95:critical"
```

#### 邊界強制規則 (Boundary Enforcement)

| 檔案類型 | 允許的區塊 | 違規行為 |
|----------|-----------|---------|
| defaults 載體（`_defaults.yaml`／`.yml`，不分大小寫；每個目錄只讀被選中的一個） | `defaults`, `state_filters`, `optional_overrides`, `profiles`, `tenants` | 同目錄其餘載體整檔不讀 + WARN log |
| 其他 `_` 前綴檔（`_profiles.yaml`、`_defaults-multidb.yaml` …） | `profiles`, `tenants` | `defaults`／`state_filters`／`optional_overrides` 忽略 + WARN log（#1676） |
| 租戶檔 (`db-a.yaml`) | 僅 `tenants` | 其他區塊自動忽略 + WARN log |

**平台檔的 `tenants:` 區塊（#1982）**：根目錄 `_` 前綴檔裡的 `tenants:` 是「**平台對既有租戶的預設值**」，不是第二份租戶設定：

- **租戶逐鍵贏，與檔名無關**：平台值先套、租戶檔（非 `_` 檔）的同名鍵後蓋；租戶檔沒寫的鍵保留平台值，不會被重設為預設。`TX.yaml`、`0tx.yaml` 這類排在 `_` 前面的檔名與 `tx.yaml` 結果相同。唯一的例外是平台專屬的強制機制（如 `_routing_enforced`），不走這一層。「與檔名無關」只指租戶檔對平台檔；多個平台檔對同一租戶的同一鍵給值時，仍依檔名排序、後者贏（與修正前相同）。
- **「同一鍵」指同一個閾值、不分拼法**（[#2368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2368)）：過渡期的舊拼法（如 `mysql_cpu`）與新拼法（`mysql_threads_running`）算同一鍵——租戶檔寫任一拼法都蓋掉平台檔的所有拼法，多個平台檔之間也是後者贏；`platform_overlay` 的鍵一律記新拼法。每一層解碼時就把退役拼法收進新拼法（[#4253](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4253)）：同一層兩種拼法並存時，這一層不採用的那行——它拒收的值、null、非有限數字——等於沒寫，所以另一種拼法的值就是這個閾值的值；兩行都採用時新拼法勝出。解碼只改內部的鍵：輸出點名某一層的某一行時，照那一層原本的寫法（同下方維度鍵的規則）。`/effective`、`/simulate` 與 `da-guard effective` 的 `effective_config` 對值為純量、list 或排程的閾值只列一個 key（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)）：值與拼法取自 `/metrics` 上勝出的那一層（較深的 `_defaults.yaml` 勝過較淺的，租戶這一側勝過 defaults chain，同一層兩種拼法並存時這層採用的那行勝出），`da-guard effective` 的 `key_sources` 指向那一層；某一層寫的排程（`{default: …, overrides: …}`）整份取代下層的值，不與下層排程的時段合併。其他 mapping（例如只有 `overrides`、沒有 `default`，`/metrics` 不把它當成一個閾值值）照舊逐鍵合併、保留各層拼法。`merged_hash` 刻意不跟著改，仍是逐鍵合併結果的雜湊：它是 exporter 判斷 reload 與歸因的依據，也與 `describe_tenant` 對齊，改它會讓這些形狀的租戶全部重算雜湊而 `/metrics` 毫無變化。因此這些形狀的 `effective_config` 不再是 `merged_hash` 所雜湊的那份內容。da-guard 主報告（必填欄位、cardinality 等）仍以逐鍵合併結果判斷，結論不受影響。⚠️ `describe_tenant` 的 `effective_config` 尚未跟進：仍保留各層自己的拼法（同一個閾值可能以兩個 key 出現），排程也仍逐鍵合併；實際送出的值以 `/metrics`（或 `da-guard served-values`）為準。da-guard 判斷閾值鍵的「覆寫多餘」時不另算繼承值，而是讓 exporter 自己建構兩次：照寫的樹，以及在租戶檔裡刪掉那一行的樹；兩者送出的閾值列從現在起都相同（一天中每個時段排程的切點、`expires:` 到期之後），而且這一行沒有別的 finding 負責（`value_not_served`，或 `da-guard key-verdict` 點名它的 finding），才判為多餘（[#4330](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4330)）。所以拼法、null、同層去重與逐層疊上都照 `/metrics` 的規則；租戶自己把同一閾值寫成兩種拼法時，兩者都不判斷：刪掉留下的那行會改送另一行的值。閾值寫成 null（任一拼法）在每一層都等於沒寫（[#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518)；租戶檔、根平台檔 `tenants:`、profile 與子目錄 `_defaults.yaml` 寫沒有時段的 `{default: null}` 等同 null（根 `_defaults.yaml` 的 `defaults:` 寫它會讓整檔無法解析），帶時段的排程裡出現 null 則在驗證期拒收，[#2708](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2708)）：租戶檔、根平台檔 `tenants:` 或 profile 寫 null 時，`/metrics`、`/effective` 與 da-guard 都改用下一層的值（profile、子目錄 `_defaults.yaml` 或根目錄預設值）；根 `_defaults.yaml` 寫 null 時，視為根層沒有宣告這個閾值，不再送出門檻 0，也沒有 series——子目錄 `_defaults.yaml` 給的值由 `subtree_default_undeliverable` 指名，租戶這一側（租戶檔、根平台檔 `tenants:`、profile）給的值由 `root_default_null_undeclared` 指名，並列在 `da-guard served-values` 的 `unserved`；同一個 (租戶, key) 只會有其中一條 finding。維度鍵（如 `pg_connections{env="prod"}`）同樣照 `/metrics` 判斷（[#2419](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2419)）：每一層的維度鍵——含根 `_defaults.yaml` 的（[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）——都會替沒寫它的租戶送出帶 label 的 series，所以租戶寫同值判為多餘——除非這一行刪不刪都不送：它的 label 沒在根 `dimensions:` 宣告，或租戶自己的 base `disable` 關掉了那一列（這時 `da-guard key-verdict` 以 `disable_cascade` 回報這一行）。`<key>_critical` 鍵（新舊兩種拼法）也一樣（[#4173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4173)）：每一層的 `_critical` 都是租戶沒寫時的 critical 預設值——根 `_defaults.yaml` 的也是——只在 `<key>` 有值時送出 critical 列，所以租戶寫同值判為多餘、刪掉後 critical 列退回繼承值——除非租戶自己的 base `disable` 關掉了 `<key>`，這時兩邊都不送 critical 列，這一行歸 `disable_cascade`。根 `_defaults.yaml` 的 `_critical` 鍵在 `<key>` 於根目錄與內建層都沒有值時什麼都不送，da-guard 以 `root_defaults_critical_key` 警告；`_state_`、`_silent_` 開頭的鍵本身不送 row，不報。
- **維度鍵不分 label 順序與引號**（[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）：`pg_connections{env="prod", r="x"}`、`pg_connections{r="x",env="prod"}`、`pg_connections{env='prod', r='x'}` 是同一個閾值。每一層（租戶檔、根平台檔 `tenants:`、profile、各層 `_defaults.yaml`）在合併前把鍵改寫成 canonical 拼法（label 依名稱排序、值用雙引號、以 `, ` 分隔），之後各層照「同一鍵」的規則疊上：跨層時較高層勝出，`/metrics` 只送一條 series。根 `_defaults.yaml` 的維度鍵也走同一條路：租戶沒寫時，`/metrics` 以帶 label 的 series 送出根層的值（過去送成一條不帶該 label、`metric` label 是整串鍵的獨立 series）。只在 parser 讀得無損時改寫：`x{q=~"A,B"}` 這種被 parser 在逗號處截斷的鍵保留原文，不會與 `x{q=~"A"}` 合併（兩者若送出同一條 series，da-guard 以 `metrics_not_gatherable` 擋下）。同一層把一個閾值寫成兩種拼法時，原文已是 canonical 的勝出，否則取字典序最小的；該層是勝出層時，另一種在 `not_served` 標 `spelling_duplicate`，da-guard 以 `value_not_served` 擋下（#1231 新舊兩名同層並存也照此標記；兩名之中送哪一行照上一條的收斂規則：這層不採用的那行等於沒寫）。所有對外輸出（`/effective`、`da-guard effective` 的 `effective_config`／`key_sources`／`not_served`、`da-guard served-values`、da-guard finding）都換回勝出那一層的原文拼法（#1231 的退役拼法也一樣，[#4253](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4253)）；`merged_hash` 也以這份原文拼法計算；把同一個閾值寫成不同拼法的樹，`describe_tenant` 尚未跟進。
- **`_metadata` 逐鍵合併**（[#2370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2370)）：平台檔 `tenants.<id>._metadata` 與租戶檔的 `_metadata` 依同一條規則逐鍵合併——同一個鍵兩邊都寫時租戶檔贏，多個平台檔之間依檔名排序、後者贏，只有一邊寫的鍵照樣保留。例如平台檔寫 `environment`／`domain`／`owner`、租戶檔只寫 `tier`，四個欄位都在。合併只到 `_metadata` 底下第一層：某個鍵的值整份取代，`tags: [c]` 蓋過 `tags: [a, b]` 的結果是 `[c]`，不聯集；某一層把 `_metadata` 寫成非 mapping（例如 `null`）時，下層的值一個都不留。`/metrics`（`tenant_metadata_info`，以及讀它的 `da-guard served-values`）照這條規則合併這兩層；tenant-api 的租戶清單、搜尋，以及寫入判定時讀的現有檔案與新提交內容，也照這條規則合併並用同一個結果；過去 `/metrics` 只要租戶檔有任何 `_metadata` 就整塊捨棄平台層，清單則只讀租戶檔。`/effective` 與 `platform_overlay` 仍不帶 `_metadata`。exporter 解析失敗而丟棄的平台檔，在 tenant-api 一樣不提供 `_metadata`。tenant-api 讀不到根目錄平台檔（stat／讀取失敗或逾時）時，在 server log 記一行 ERROR，且：清單與搜尋把每一列的 metadata 視為未知——列上只有租戶檔自己的值並標 `metadata_incomplete: true`，可見性比照 degraded 列（只有 RBAC 規則不限制 environment／domain 的 caller 看得到），搜尋的 metadata 篩選（environment／tier／domain／expected_exporters／tag）不命中、`q` 只比對 id；寫入判定同樣把每個租戶視為未標記——只有 RBAC 規則不限制 environment／domain 的 caller 通過寫入範圍判定，會改到標記的寫入（整檔寫入、動到範圍欄位的 batch 操作）只放行不受任何範圍限制的平台管理員（[#4648](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4648)）。讀取逾時（例如卡住的網路掛載；以 `_` 開頭的 FIFO 自 [#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939) 起不開不讀，不會卡住）之後，直到那次卡住的讀取返回前不再重讀；返回後的下一次讀取恢復平台層。
- **`_expected_exporters`：租戶跑哪些 exporter**（[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）：租戶頂層的保留鍵，值是一個 exporter 種類的列表，例如 `_expected_exporters: [mariadb, redis, nginx]`。種類就是 `rule-packs/threshold-registry.yaml` 裡帶 `presence:`（存在指標）的 Rule Pack——各資料庫 pack，加上 `jvm` 與 `nginx`；`kubernetes` 不是。exporter 對每個宣告的種類送一條 `tenant_expected_exporter{tenant, pack}`，`TenantExporterAbsent` 逐（租戶, 種類）判斷那一種 exporter 有沒有在回應，所以**宣告就等於打開該種類的缺席告警**；沒宣告、寫 `null` 或空列表都不送，有 exporter 在回應卻沒宣告那一種的租戶由 `TenantExporterUndeclared` 點名（`jvm` 例外：很多應用順帶吐 `jvm_*`，不點名，但可以宣告）。它與其他 exporter 讀的保留鍵一樣疊層：根平台檔的 `tenants.<id>`、租戶檔（贏）、兩者都沒寫時由 profile 補；值是**整份取代**，租戶檔的 `[redis]` 蓋過平台檔的 `[mariadb, redis]` 結果是 `[redis]`，不聯集。值由 exporter 自己判：不是列表、有非字串的項目、不認得的種類、重複、`@` 後面不是叢集 ID、同一個種類既單獨寫又寫成 `種類@叢集`，都是 key verdict 的 error——在租戶檔、根平台檔的 `tenants:`、profile **三層都是 error**（其他保留鍵讀不懂的值在後兩層只是 notice），而且整個值不送出任何期望，不會只送出拼對的那幾種。**逐叢集的期望**：條目可以寫成 `種類@叢集`，例如 `_expected_exporters: [mariadb@east, mariadb@west, redis]`。只寫種類是「任一個叢集有這一種 exporter 在回應就算存在」；`種類@叢集` 是「那個叢集要有」，exporter 送的是 `tenant_expected_exporter{tenant, pack, expected_cluster}`，`TenantExporterAbsent` 對沒有回應的那個宣告叢集告警（告警的 `da_cluster` 就是它），`TenantExporterUndeclared` 也逐叢集指名（宣告了 `mariadb@east`、MariaDB exporter 卻在 west 回應）。叢集是那個叢集 Prometheus 的 `da_cluster`（[ADR-401](../adr/401-multi-cluster-deployment.md)），值限 1–63 個英數字元與 `.`、`_`、`-`，頭尾是英數字元。同一個種類只能擇一寫法。平台沒有叢集清單：叢集 ID 打錯不會在載入時被擋，而是對那個 ID 發 `TenantExporterAbsent`。⚠️ 逐叢集的判斷要在序列帶 `da_cluster` 的 Prometheus（收了各叢集資料的中央）上才成立；各叢集各自評估告警規則的部署請只寫種類，原因見 ADR-401 的已知限制。這個鍵取代已移除的 `_metadata.db_type`（沒有別名）：還寫著 `db_type` 的 `_metadata` 在三層同樣是 error，訊息就是遷移指示——值都是認得的種類時直接印出要寫的那一行（例如 `_expected_exporters: [mariadb]`），否則說有幾個值不是種類並列出可用的種類。`da-guard served-values` 以 `values._expected_exporters`（`--config-facts` 為 `expected_exporters`）送出 exporter 讀到的條目，照寫的樣子（`mariadb@east`）；tenant-api 的清單與搜尋以 `expected_exporters` 欄位與同名的篩選參數提供，篩選值是種類時依種類比（`mariadb` 會找到宣告 `mariadb@east` 的租戶），帶 `@` 時要整個條目相同。
- **`_partition_owners`：共用資料庫的分區交給誰**（[ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)）：一個資料庫服務多個租戶時，**資料庫擁有者**（exporter 序列原本歸屬的租戶）在自己的檔案寫這個鍵，把某個資料庫的 tablespace 交給另一個租戶。值是列表，每筆剛好四個非空字串欄位：`db_name`（exporter 序列上的 `db_name`，由 exporter 的查詢從資料庫本身讀出：Oracle 是 `v$database.name`（在 PDB 裡是容器資料庫的名稱），連到 PDB 時接上 `/` 與 PDB 名稱，例如 `FREE/FREEPDB1`；DB2 是 `CURRENT SERVER`）、`label`（目前只有 `tablespace`）、`value`（精確值，不接受正則）、`tenant`（分區租戶），例如 `_partition_owners: [{db_name: ORCL/APP_PDB, label: tablespace, value: APP_A, tenant: tenant-x}]`。RAC／pureScale 的每台 instance 回報同一個 `db_name`，所以一筆宣告涵蓋所有 instance，新增節點不必改宣告。exporter 每筆送一條 `da_partition_owner{tenant=<擁有者>, db_name, tablespace, partition_tenant}`，Oracle 與 DB2 的 tablespace 規則以 `on(tenant, db_name, tablespace)` join 它，把序列移給分區租戶，之後的閾值、維護與路由都用分區租戶的；沒宣告的 tablespace，以及沒有 `db_name` 的序列（exporter 還在用舊查詢檔），留給擁有者。分區租戶不在自己的檔案認領。值由 exporter 自己判，形狀不對、超過 500 筆、同一個分區寫兩次、交給擁有者自己、交給 conf.d 裡沒宣告的租戶，在租戶檔與根平台檔的 `tenants:` 都是 error，整個值不送出；寫在 profile 裡不讀，da-guard 報 `not_read_in_profile` error（profile 會讓每個綁定的租戶都交出同樣的分區）。宣告對不上時擁有者會收到告警：宣告的 `db_name` 不在擁有者任何 tablespace 序列上（打錯、資料庫改名、exporter 還在用沒有 `db_name` 的舊查詢檔）是 `PartitionOwnerDatabaseUnseen`；某台 exporter 的資料庫沒回應（由 `OracleDatabaseDown`／`DB2DatabaseDown` 回報），或那台 exporter 停了（`up` 為 0、一小時內有存活序列）且 `_expected_exporters` 有同一種（交給 exporter 告警）時，只有那台 exporter 一小時內送過的資料庫的宣告不響，其餘照響；資料庫送著擁有者的 tablespace 序列、就是沒有宣告的那一個是 `PartitionOwnerUnmatched`；擁有者底下兩個 Oracle 資料庫同名（DBID 不同）而這個名稱有宣告時是 `PartitionOwnerDatabaseAmbiguous`，一筆宣告會把兩邊一起移走（clone 出來的庫 DBID 相同，看不到；DB2 沒有 DBID，不偵測）。DB2 沒有上限（MAXSIZE NONE）的 tablespace 以所在檔案系統的剩餘空間為上限送出使用率序列（label `bound="fs"`），可以交出去；那個檔案系統若與其他資料共用，分區租戶收到的使用率也反映它（見 [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) 的限制）；同一個分區同時被交給兩個租戶（例如兩個 exporter 副本重載時讀到不同版本）時是 `PartitionOwnerConflict`。分區層級以外的指標（連線數、記憶體這類資料庫層級的指標）與存活判定仍屬於擁有者，分區租戶不要在 `_expected_exporters` 宣告這個 exporter。
- **`_metadata` 的讀法，tenant-api 與 exporter 相同**（[#2830](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2830)）：tenant-api 的清單與搜尋，以及它其他讀 `_metadata` 的地方，都共用 exporter 讀 `/metrics` 時的疊層、profile 補值與解碼函式讀 `_metadata`。各層（平台檔、租戶檔）都沒寫 `_metadata` 時，租戶以 `_profile` 選用的 profile 若有 `_metadata`，整份帶入；任一層寫了就不用 profile 的，不逐鍵補；根 carrier 的 `optional_overrides` 宣告 `_metadata` 時，profile 也不帶入。寫成字串（`_metadata: "environment: production\n..."`）不是 mapping，不論文字讀起來像什麼，exporter 都不讀它：每個欄位都是空的（[#3638](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3638)）；schema 規定 `_metadata` 是 mapping，tenant-api 寫入與 conf.d schema lint 都拒收字串寫法，batch 也因此不能寫 `_metadata`，exporter 以 `da_config_metadata_string_form` 計數並 WARN 點名（[#2859](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2859)）。非字串的純量值讀成文字（`environment: 123` 讀成 `"123"`）；每個欄位依型別解讀——`environment`／`domain`／`owner` 等要純量，`tags`／`groups` 要純量清單（清單裡的非字串項目同樣讀成文字）；任一欄位不合型別（例如 `environment` 底下是 mapping、`tags` 給單一字串）時，整份 `_metadata` 讀成空，tenant-api 並把它與讀不到的檔案一樣標成 metadata 未知（`metadata_incomplete`）。
- **不得建立租戶**：只在平台檔出現、沒有任何租戶檔宣告的租戶，從 `/metrics` 與路由產生器剝除，並印 WARN 點名檔案與租戶 id。「租戶存在」由任一層目錄的非 `_` 檔宣告：exporter 以它自己完整解析的結果判定；Python 讀取端以該檔**第一個 YAML 文件** `tenants:` 的 key 判定。exporter 拒收的租戶檔（如重複 key、租戶 body 不是 mapping），其租戶在 exporter 端不存在、平台值不上 `/metrics`（除非另一個可解析的檔也宣告它），exporter 對該檔記 parse failure（冷載入、full rebuild、帶 defaults 載體的熱重載與扁平樹的增量 patch 路徑一律如此；增量 patch 路徑原本會保留該租戶最後的正確值，[#1980](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1980) 起不再保留）；路由平面則仍可能保留平台給的路由設定（與修正前相同）。
- **巢狀平台檔不讀**：子目錄裡 `_defaults.yaml` 等檔的 `tenants:` 不被任何平面讀取；exporter 會印一行具名 WARN（檔名＋租戶 id），行為維持丟棄。
- **walker 平面同樣套用**（[#2019](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2019)）：`/effective`（tenant-api）、da-guard、`describe_tenant` 與 exporter 的 `merged_hash` 依 defaults chain → 根目錄平台檔的 per-tenant 值 → 租戶檔的順序合併，逐鍵、租戶檔贏；回應以 `platform_overlay`（`[{file, keys}]`，依合併順序，只列最終生效的鍵——含刪掉繼承值的保留鍵 null，不含 `_metadata` 與門檻鍵的 null——無貢獻時省略）標出提供值的平台檔。只改平台檔的 `tenants:` 區塊也會重算該租戶的 `merged_hash` 並計入 reload 歸因。⚠️ `/simulate` 的請求只帶 defaults chain、不含平台檔，因此不套用這一層。

**Profile 展開（`_profile`；[#2117](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2117)）**：租戶以 `_profile: <名稱>` 選用的 profile，只補租戶層（租戶檔＋上述平台 `tenants:` 值）沒設的鍵，`/metrics` 與 walker 平面（`/effective`、da-guard、`describe_tenant`）結果相同：

- **優先序**：租戶檔 > 根目錄平台檔的 `tenants:` 值 > profile > defaults chain（含子目錄的 `_defaults.yaml`）。`_profile` 本身也可以由平台 `tenants:` 值給，租戶檔寫的優先。
- **讀哪些檔**：只讀根目錄 `_` 前綴檔（`_profiles.yaml`、`_defaults.yaml` …）的 `profiles:`；同名 profile 跨檔依檔名排序逐鍵合併、後者贏。子目錄平台檔與租戶檔的 `profiles:` 不被任何平面讀取。找不到的 profile 名稱不展開任何鍵。
- **不補的鍵**：租戶層以任一拼法（含 #1231 的舊名）已設的鍵；根目錄 defaults 載體 `optional_overrides` 宣告的鍵（`_critical` 形式除外）；路由層的鍵——`_severity_dedup` 與所有以 `_routing` 開頭的鍵（見下一點）。
- **profile 不准帶路由層的鍵**（[#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)）：`_severity_dedup` 與 `_routing` 開頭的鍵不補入租戶，寫在 profile 裡是錯誤；判定、原因與遷移見 [`routing_in_unread_location`](../cli-reference.md#guard)。
- **回應**：walker 平面以 `profile_overlay`（`[{profile, file, keys}]`，依合併順序，無貢獻時省略）標出 profile 補上的鍵；da-guard 的冗餘覆寫判斷以「刪掉後會回落到的值」為準，因此含 profile 值。
- ⚠️ `/simulate` 只展開請求 chain **根層（L0）** `_defaults.yaml` 的 `profiles:`——`_profiles.yaml` 不在請求內，只定義在那裡的 profile 在 `/simulate` 不展開。
- **`merged_hash` 與 reload 歸因**：exporter 的 `merged_hash` 也含 profile 補上的值，因此選用 profile 的租戶其 `merged_hash` 與先前不同。只改根目錄平台檔的 `profiles:` 也會重算「選用了被改 profile」的租戶並計入 reload 歸因（與改平台 `tenants:` 值同一桶：reason `defaults`、scope `global`；租戶層已設所有被改的鍵時為 `shadowed`）。

#### SHA-256 熱重新加載 (Hot-Reload)

不依賴檔案修改時間 (ModTime)，而是基於 **SHA-256 內容雜湊**：

```bash
# 每次 ConfigMap 更新時
$ sha256sum conf.d/_defaults.yaml conf.d/db-a.yaml conf.d/db-b.yaml
abc123... conf.d/_defaults.yaml
def456... conf.d/db-a.yaml
ghi789... conf.d/db-b.yaml

# Prometheus 掛載的 ConfigMap 符號鏈接會旋轉
# 舊的雜湊值 → 新的雜湊值
# threshold-exporter 偵測到變化，重新載入配置
```

```mermaid
flowchart LR
    A["kubectl patch<br/>ConfigMap"] --> B["K8s 更新<br/>符號鏈接"]
    B --> C{"SHA-256<br/>比對"}
    C -->|hash 變更| D["重新載入<br/>受影響 tenant"]
    C -->|hash 相同| E["跳過<br/>無需操作"]
    D --> F["更新 Prometheus<br/>metrics"]
    F --> G["da_config_reload_total<br/>+1"]
```

**為什麼 SHA-256 而不是 ModTime？**
- Kubernetes ConfigMap 會建立符號鏈接層，ModTime 不可靠
- 內容相同 = 雜湊相同，避免不必要的重新加載

#### Incremental Reload Internal Mechanism (v2.1.0)

增量重載由套件內部方法 `ConfigManager.incrementalLoadFrom()` 實作，分四階段，避免每次 reload 都全量解析。它唯一的入口是 watch loop 的 `diffAndReload`：先以 `scanDirTree` 走一次樹（即下方 Phase 1）、拒絕跨檔重複宣告的租戶，且只有樹內**沒有任何** `_defaults` carrier 時才把這次掃描交給它；有 carrier 的樹走階層式 reload（每次都是完整的平面重建）。原本的公開入口 `IncrementalLoad()` 會跳過重複租戶檢查，已於 [#1577](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1577) 移除。

```
Phase 1: Mtime Guard — 快速篩選
  ├─ 每檔 stat() 取 mtime + size
  ├─ 若 (mtime + size 不變) 且 (檔齡 > 2s) → 複用快取 SHA-256
  ├─ 否則 → 讀檔 + 計算 SHA-256
  └─ 每檔（路徑＋hash）、讀不到的項目、非檔案的設定名各一筆紀錄 → composite hash（walk 身分）
     └─ composite hash == 前次 → 直接 RETURN（零成本）

Phase 2: Per-File Hash Diff
  ├─ 新 hash 不在舊表 → ADDED
  ├─ hash 值不同 → CHANGED
  └─ 舊 hash 不在新表 → REMOVED

Phase 3: Selective Re-Parse
  ├─ 僅重新解析 ADDED + CHANGED 檔案（YAML unmarshal）
  ├─ REMOVED 檔案的快取清除
  └─ Boundary enforcement（租戶檔不允許 state_filters 等）

Phase 4: Incremental Merge
  ├─ 若僅 tenant 檔變更（非 _defaults / _profiles）
  │   → shallow-copy 前次 config + patch 受影響 tenant（快速路徑）
  └─ 否則 → 全量 merge 所有 partial configs
```

**壞掉的租戶檔**（[#1980](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1980)）：CHANGED 的檔若解析失敗（語法錯、租戶 body 型別錯、泛型解碼失敗，如顯式 tag 與內容不符的純量 `!!int abc`、未知頂層 key 內的重複 key，[#3063](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3063) 起；`_` 開頭的平台檔不套用，見 [#3131](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3131)）或讀不到，視同它不再宣告任何租戶——該檔宣告的租戶從這一版移除（除非另一個可解析的檔也宣告它），結果與全量載入、階層式 reload、重啟一致。不保留「最後正確值」；之前的版本會保留，且壞檔之後被刪除時租戶仍繼續服務（[#2022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2022)）。訊號：解析失敗時，每次掃描都會印 `WARN: skip unparseable file "<路徑>": <錯誤>` 並累加 `da_config_parse_failure_total{file_basename}`；讀不到時則印 `WARN: cannot read <路徑>: <錯誤>`，`da_config_unreadable_files{reason="read_error"}` 非 0。

**Atomic Swap**：`RWMutex` 保護 config / hash / cache 的原子更新。讀端（Prometheus scrape）用 `RLock()`，reload 用 `Lock()`，確保 scrape 期間不會讀到半更新的狀態。

**效能特性**（benchmark 數據見 [§1 規模](../benchmarks.md#1-規模能撐多少租戶)）：

| 場景 | 延遲 | 程式路徑 |
|------|------|---------|
| 1000 tenant，無變更（mtime guard 命中） | ~1.5ms | stat-only + hash 比對 |
| 1000 tenant，1 檔變更 | ~6.9ms | scan 6.2ms + re-parse 0.2ms + merge 0.5ms |
| 100 tenant，無變更 | ~129µs | per-file stat |

**Fallback**：若快取為空或損壞，自動退回 `fullDirLoad()`（全量載入）。

#### 階層式 conf.d/ + 繼承引擎 (v2.7.0，ADR-200 / ADR-201)

v2.7.0 將 conf.d/ 從扁平結構升級為四層階層目錄，並引入 `_defaults.yaml` 繼承語意、dual-hash 熱重載與 300ms debounce。平面模式（v2.1.0）完全相容，可混用。

**四層階層結構（L0 → L3）**

```
conf.d/
├── _defaults.yaml                         # L0 — 平台全局預設值（Platform Team 管理）
├── db-legacy.yaml                         # 平面模式（L3 單檔，向後相容）
└── mariadb/                               # L1 — domain 群組
    ├── _defaults.yaml                     # L1 domain defaults
    ├── prod/                              # L2 — environment 分群
    │   ├── _defaults.yaml                 # L2 environment defaults
    │   ├── db-a.yaml                      # L3 — tenant override（深度覆蓋）
    │   └── db-b.yaml
    └── staging/
        └── db-c.yaml
```

**繼承語意（deep-merge，L0 → L1 → L2 → L3 後者覆蓋前者）**

| 規則 | 行為 | 典型使用 |
|------|------|---------|
| Scalar / Map 深度合併 | 同 key 深度合併；child 覆蓋 parent | 大部分 defaults override |
| Array 完整取代（non-merge） | Child array 完整替換 parent，不連接 | `state_filters.reasons` / `_routing.group_by` |
| `null` 退出繼承（**分欄位**） | 只有 `_routing` 的 `group_by` / `group_wait` / `group_interval` / `repeat_interval` 四個欄位：child `key: null` 讓產出的 route 省略該欄位。**閾值 key 不適用**——null 不退出繼承，且 schema 會擋（與漏打不可分辨） | 退掉繼承來的通知節奏；**停用閾值請用 `"disable"`**（#1339） |
| `_` 前綴保留 | `_silent_mode` / `_state_maintenance` / `_routing` / `_severity_dedup` 等 meta 欄位全程保留 | 租戶生命週期 meta |

**Dual-Hash 熱重載**

v2.7.0 從單一 SHA-256 升級為雙層 hash，區分「source 變更」與「merged 變更」：

| Hash 類型 | 輸入 | 用途 |
|-----------|------|------|
| `source_hash` | 單一 YAML 原始內容 | 偵測使用者的實際寫入操作 |
| `merged_hash` | 各層寫下的值疊成一份（每個閾值只取勝出那一層的值，照寫下的型別）再 canonical-JSON 正規化，規則見 [ADR-201](../adr/201-conf-d-defaults-are-inherited-level-by-level.md) §7 | 偵測「對該 tenant 有實質影響的變更」（濾除 formatter 噪音） |

**Merge noop 偵測**：`_defaults.yaml` 變更但某租戶的 merged_hash 未改變時，exporter 仍重建全部設定，只把這次變更對該租戶記成 noop，依 effect 分兩類：變動的 key 全被租戶這一側蓋掉 → `da_config_defaults_shadowed_total`（shadowed）；其餘（純註解/空白/排序、已被較深一層 `_defaults.yaml` 蓋掉等）→ `da_config_defaults_change_noop_total`（cosmetic）。

**300ms Debounce**

`_defaults.yaml` 層通常觸發所有 tenant 的 merged_hash 重算，為避免批次編輯（如 `kubectl apply` 多個檔案）造成短時間內多次全量 reload，Go engine 以 300ms debounce window 聚合事件：

```
t0    _defaults.yaml 寫入    → timer 啟動 300ms
t+50  db-a.yaml 寫入         → 延遲計時重啟
t+120 db-b.yaml 寫入         → 延遲計時重啟
t+420 timer fires            → 一次 reload 處理三筆變更
```

Debounce 可透過 `--scan-debounce=<duration>` 調整；壓測建議 100ms-500ms 區間。

**新增 Prometheus metrics（v2.7.0）**

| Metric | Type | 說明 |
|--------|------|------|
| `da_config_scan_duration_seconds` | histogram | 單次 directory scan + merge 的延遲分佈（`le={0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5}`；[#2153](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2153) 起追加 `10, 30, 60, 120`） |
| `da_config_reload_trigger_total{reason}` | counter | Reload 觸發原因統計，`reason ∈ {source, defaults, new_tenant, delete, forced}` |
| `da_config_scan_failures_total{reason}` | counter | **[#2452](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2452)** — watch 路徑上（每 tick 的變更偵測、debounced reload 自己的掃描；僅目錄模式）掃描失敗的次數。`reason` 是封閉集合：`duplicate_tenant`（同一租戶 id 在兩個檔宣告；有無 `_defaults.yaml` 兩種目錄模式都會）、`walk_error`（設定目錄不存在或不是目錄）、`root_unreadable`（設定目錄存在但列不出內容；[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)）、`empty_tree`（沒有任何可用的設定檔；#2592）、`mount_decode`（`-config-decode-dir` 解碼路徑編碼的 ConfigMap 掛載失敗；掛載點本身不存在或列不出內容仍是 `walk_error`／`root_unreadable`；[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）、`encoded_mount`（沒開 `-config-decode-dir` 卻遇到帶編碼標記的掛載；#4477）；全部從 0 起。掃描失敗時什麼都不套用、`da_config_reload_trigger_total` 不動、`da_config_last_scan_complete_unixtime_seconds` 也不更新、`/ready` 仍 200，exporter 繼續服務最後一版正確設定；持續失敗時每 tick 加 1（兩種模式都由變更偵測擋下、不排 reload，與 `--scan-debounce` 長短無關），失敗出現前已排定、尚未執行的 debounced reload 再各加 1。告警 `ConfigScanFailing`：設定已超過 5 分鐘無法掃描（有掃描失敗，且上述 gauge 超過 5 分鐘未更新）；`--reload-interval` 從 30s 到 420s 實測都在出現後 10 分鐘內觸發；修好後第一個成功的 tick 就解除 |
| `da_config_valid_until_unixtime_seconds` | gauge | **[#4263](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4263)** — 已提交設定的下一個閾值 `expires:`（unix 秒），每次提交都設定，三種設定模式皆有；沒有待到期的值時為 0。過了這一刻，exporter 會重新合併整棵樹；合併一直沒提交時這個值停在過去。告警 `ConfigExpiryRebuildOverdue`：過了這一刻 5 分鐘仍未重新合併（期間照送上一版的答案，包括已過期的值） |
| `da_config_unreadable_files{reason}` | gauge | **[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)** — 最近一次掃描因為讀不到而略過的設定檔／子目錄數。`reason` 沿用 walker 的封閉集合：`stat_error`、`read_error`、`walk_error`（根目錄以下的子目錄列不出內容）、`special_file`（不是一般檔：FIFO、socket、裝置檔，或指向它們的 symlink；掃描一律不開不讀，否則讀 FIFO 會讓整個掃描卡住，[#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939)）；全部從 0 起，每次完成的掃描都重設；掃描本身失敗（設定目錄不見或不是目錄）時保留上一輪的值，那時 `ConfigScanFailing` 會響。被略過的檔不是掃描失敗：其他租戶照常 reload，只有那些檔裡的租戶不再出現在 `/metrics`。告警 `ConfigFilesUnreadable`（critical）：`> 0` 持續 10 分鐘。定為 critical 而非 warning：讀不到的租戶檔讓該租戶整個從 `/metrics` 消失、所有閾值告警停止；子目錄讀不到（`walk_error`）時底下全部租戶一起消失。⚠️ 限制（[#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)）：已成功讀取過的檔（前次結果可沿用；例外是掃描標為解析失敗的租戶檔，每次掃描都重讀，不受此限；`_` 開頭的保留檔如 `_defaults.yaml` 不在掃描時解析，即使內容解析失敗仍受此限），之後只改權限（chmod／chown，內容、mtime、大小都沒動）時，只要那次掃描距該檔 mtime 已超過 2 秒保護窗（看的是掃描當下距 mtime 多久，與 chmod 何時發生無關；預設每 30 秒掃一次，實務上幾乎都超過），掃描就沿用前次結果不重讀，因此不計入、也不印 `cannot read`，租戶照常服務，直到它的 mtime 或大小改變、或重啟時的冷掃描讀不到它（symlink 取 link 與目標中較新的 mtime）。先前就讀不到而被略過的檔沒有前次結果可沿用，修好權限後下一次掃描即會讀到 |
| `da_config_defaults_unusable{reason}` | gauge | **[#2592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2592)** — 目前這份設定無法使用的 `_defaults.yaml` 檔數（任何層級），`reason ∈ {parse_failure, unreadable}`。依 ADR-201 整組 defaults 被丟掉，根目錄那份會讓所有租戶繼承來的閾值消失。整個子目錄列不出內容（`walk_error`）時，裡面的 `_defaults.yaml` 不計入（掃描看不到它），該目錄下租戶整批消失由 `da_config_unreadable_files{reason="walk_error"}` 與 `ConfigFilesUnreadable`（critical）兜底。狀態型：`parse_failure` 每次 config commit 重設、`unreadable` 每次完成的掃描重設（讀不到的檔不是變更偵測的輸入，增刪它不會觸發 commit），檔案壞多久就維持多久，修好後回 0——`da_config_parse_failure_total` 只在 reload 讀到壞檔時增加，`ConfigDefaultsParseFailure` 約 5 分鐘後就自行解除。告警 `ConfigDefaultsUnusable`：`> 0` 持續 10 分鐘 |
| `da_config_platform_files_unusable` | gauge | **[#4415](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4415)** — 目前這份設定解析不了的根目錄平台檔數（`_defaults.yaml` 以外的根目錄 `_*.yaml`，如 `_profiles.yaml`）。這類檔可以放 `profiles:` 與 `tenants:`，壞掉時整份內容被丟掉，選用其中 profile 的租戶失去 profile 給的閾值。子目錄的 `_*.yaml` 不合併、不計入。狀態型：每次 config commit 重設，修好後回 0（`da_config_parse_failure_total` 只在 reload 讀到壞檔時增加，`ConfigParseFailure` 要一小時內超過 5 次才響）。告警 `ConfigPlatformFilesUnusable`：`> 0` 持續 10 分鐘 |
| `da_config_last_reload_successful` | gauge | **[#4414](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4414)** — 最後一次設定載入或重載是否成功，三種模式都有（單檔模式先前沒有任何訊號）。失敗時為 0，exporter 照送最後一份正確的設定；重載成功或來源改回已提交的內容後回 1。目錄模式下掃描失敗也是 0，原因由 `ConfigScanFailing` 指名；個別檔案解析不了時其餘照常重載，不算失敗。告警 `ConfigReloadFailing`（warning）：`== 0` 持續 10 分鐘 |
| `da_config_defaults_change_noop_total` | counter | `_defaults.yaml` 變更但 merged_hash 未變的次數。**v2.8.0 (Issue #61) 起語義收窄為 cosmetic-only**（comment-only / reorder / whitespace，或變動的 key 已被較深一層 `_defaults.yaml` 蓋掉） |
| `da_config_defaults_shadowed_total` | counter | **v2.8.0 (Issue #61)** — defaults 變更被 tenant override 擋下的次數（從 `noop_total` 拆出） |
| `da_config_blast_radius_tenants_affected` | histogram | **v2.8.0 (Issue #61)** — 每 tick 受影響 tenant 分佈，labels = `reason / scope / effect`，buckets `[1, 5, 25, 100, 500, 1000, 2500, 5000, 10000]` |

**Tenant API `/effective` endpoint（v2.7.0 delivery）**

```
GET /api/v1/tenants/{id}/effective
→ 200 OK
{
  "tenant_id": "db-a",
  "merged": { /* L0 + L1 + L2 + L3 合併後完整配置 */ },
  "source_chain": [
    "conf.d/_defaults.yaml",
    "conf.d/mariadb/_defaults.yaml",
    "conf.d/mariadb/prod/_defaults.yaml",
    "conf.d/mariadb/prod/db-a.yaml"
  ],
  "source_hash": "abc123...",
  "merged_hash": "def456..."
}
```

- `404 ErrTenantNotFound` — tenant 不存在
- `400` — tenant_id 驗證失敗（長度、字元集）
- 租戶 YAML 裡的 `.inf`／`-.inf`／`.nan` 在 `effective_config` 以字串 `"Infinity"`／`"-Infinity"`／`"NaN"` 輸出（JSON 沒有這些數值；寫法同 Python `json.dumps`），`/simulate` 相同；`merged_hash` 仍以原始數值計算、與 `describe_tenant` 一致。⚠️ 因此字串 `"Infinity"` 無法分辨是原本的浮點數還是租戶寫的字串
- Handler 每個請求走一次 exporter 同一支 conf.d walker（`ScanDirTree`，#1677），以上一次完成的 walk 為 prior（mtime 沒動且超過 exporter mtime guard 的檔不重讀；walk 有 timeout 與 stuck-walk breaker，卡住只讓讀取失敗、不擋寫入），再交給 `pkg/config.ResolveEffectiveFromScan`：只讀該租戶的檔、根目錄的 `_` 檔、以及根到租戶目錄各層的 defaults 載體，回應與冷掃整棵樹逐 byte 相同（#1977）。合併核心也與 exporter 同一個，所以 symlink 的 `--config-dir`、隱藏目錄、空 body 租戶的判定都與 exporter 相同。defaults chain 也是同一條規則（#1674）：`_defaults.yaml`／`.yml` 不分大小寫都算載體，但**每個目錄只讀一個**——`.yaml` 拼法勝過 `.yml`；同副檔名的大小寫變體中，`.yaml` 取 walk 順序最後一個、`.yml` 取第一個——一個目錄有多個載體時 exporter 與 `describe_tenant` 都會 WARN，其餘的不被任何平面讀取（`/metrics` 的根層 `Defaults` 也只來自根目錄那一個）。租戶「存不存在」也是同一個判定（#1957）：walker 與 `/metrics` 用同一個完整 parse，body 形狀錯（如純量）的檔不宣告任何租戶，該租戶在 `/metrics` 不存在、在 `/effective` 回 404

**除錯 CLI（da-tools）**

```bash
# 檢視某 tenant 套完繼承後的 merged config + merged_hash（drift audit / rollback 驗證）
da-tools tenant-verify db-a --conf-d conf.d/

# 拍所有 tenant 的 pre-base snapshot（供 rollback 後 diff）
da-tools tenant-verify --all --json
```

**ADR 參考**

- [ADR-200：`conf.d/` 階層式目錄 + 混合模式遷移](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)
- [ADR-201：`_defaults.yaml` 繼承 + Dual-Hash 熱重載](../adr/201-conf-d-defaults-are-inherited-level-by-level.md)

### 2.3 Tenant-Namespace 映射模式 (Tenant-Namespace Mapping)

平台的 `tenant` 是**邏輯身分**，由兩個獨立來源決定：

1. **閾值側**：threshold-exporter 從 YAML config key（`tenants.db-a`）取得 tenant，與 K8s namespace 零耦合
2. **資料側**：Prometheus `relabel_configs` 將抓取到的指標注入 `tenant` 標籤

兩側的 `tenant` 值必須精確匹配，但**來源可以不同**。這使得以下三種映射模式都可行：

| 映射模式 | 說明 | Prometheus relabel 策略 | 適用場景 |
|---------|------|------------------------|---------|
| **1:1**（標準） | 一個 Namespace = 一個 Tenant | `source_labels: [__meta_kubernetes_namespace]` → `target_label: tenant` | 大多數部署 |
| **N:1** | 多個 Namespace 視為同一 Tenant | 多個 namespace 的指標 relabel 到同一個 tenant 值 | 讀寫分離（`db-a-read` + `db-a-write` → `db-a`） |
| **共享 Namespace** | 一個 Namespace 內多個 Tenant，各有自己的 exporter | 以 Service label/annotation 而非 namespace 作為 tenant 來源 | 共享 namespace 的多租戶架構 |

**N:1 relabel 範例**（多 namespace → 一個 tenant）：

```yaml
relabel_configs:
  - source_labels: [__meta_kubernetes_namespace]
    action: keep
    regex: "db-a-(read|write)"
  # 統一映射為 db-a
  - source_labels: [__meta_kubernetes_namespace]
    target_label: tenant
    regex: "(db-[^-]+).*"    # 擷取第一段作為 tenant
    replacement: "$1"
```

**共享 Namespace relabel 範例**（一個 namespace → 多個 tenant）：

```yaml
relabel_configs:
  - source_labels: [__meta_kubernetes_namespace]
    action: keep
    regex: "shared-db"
  # 從 Service annotation 讀取 tenant 身分
  - source_labels: [__meta_kubernetes_service_annotation_alerting_tenant]
    target_label: tenant
```

共享 Namespace 時，磁碟、PVC、容器這類基礎設施指標仍以 `namespace` 歸給租戶（[ADR-402](../adr/402-tenant-mapping-topologies.md)「基礎設施指標的租戶歸屬」），歸到的是 namespace 名，不是各租戶。

**自動化工具**：`scaffold_tenant.py --namespaces ns1,ns2` 可自動產出 N:1 relabel_configs snippet；tenant YAML 不記錄 namespace（退役的 `_namespaces` 沒有任何讀取端讀它）。

**一個資料庫實例服務多個租戶**（[ADR-402](../adr/402-tenant-mapping-topologies.md) 的 1:N，例如一台 Oracle 的多個 schema）：Oracle 與 DB2 的 tablespace 使用率由實例擁有者在 `_partition_owners` 交給其他租戶，規則評估時移轉（見上方 `_partition_owners` 與 [ADR-110](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)）；實例層級的指標留給擁有者。其他帶分區 label 的指標**目前不支援**，請在抓取時自己寫 `metric_relabel_configs`，寫法見 ADR-402 的範例；同一批 tablespace 序列不要再用 relabel 改寫 `tenant`，宣告會對不上。每個 schema 各跑一個 exporter 行不通：平台附的 exporter 讀整台實例的視圖，每個 exporter 會送出同一份數字。

**設計原則**：平台核心（threshold-exporter + Rule Packs）完全不感知 namespace 結構。映射彈性完全由 Prometheus scrape config 提供，無需修改平台任何元件。詳見 [BYO Prometheus 整合指南](../integration/byo-prometheus-integration.md)。

### 2.4 多層嚴重度 (Multi-tier Severity)

支援 `_critical` 後綴與 `"value:severity"` 兩種語法：

**方式一：`_critical` 後綴（適用於基本閾值）**
```yaml
tenants:
  db-a:
    mysql_connection_usage_percent: "85"             # warning 閾值
    mysql_connection_usage_percent_critical: "95"    # _critical → 自動產生 critical alert
```

**方式二：`"value:severity"` 語法（適用於維度標籤）**
```yaml
tenants:
  redis-prod:
    "redis_connected_clients{instance='redis-orders:6379'}": "500:critical"
```

> 這只示範語法：出貨的 Redis Rule Pack 只讀 `severity="warning"` 的列（`RedisHighConnections` 也只是 warning 告警），要 critical 告警得自訂讀 `severity="critical"` 的 Recording／Alert Rule。

severity 取最後一個 `:` 之後的部分，只能是 `warning` 或 `critical`（不分大小寫）。其他寫法（`500:high`、空的 `500:`）沒有任何 Rule Pack 規則會選，整個值視為讀不懂：基本 key 改送平台預設值（severity 為 warning），維度 key 與 `optional_overrides:` 宣告的 key 不送出該 series；兩者都由 da-guard 的 `value_not_served` 報出（[#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071)）。

**Prometheus 輸出：**
```
user_threshold{tenant="db-a", component="mysql", metric="connection_usage_percent", severity="warning"} 85
user_threshold{tenant="db-a", component="mysql", metric="connection_usage_percent", severity="critical"} 95
```

#### 自動抑制 (Auto-Suppression) — Severity Dedup via Alertmanager Inhibit

v1.2.0 起，Severity Dedup 從 PromQL 層移至 **Alertmanager inhibit 層**（詳見 §2.8）。Alert Rule 不再使用 `unless critical` 邏輯，warning 和 critical 均在 Prometheus 中獨立觸發，TSDB 保有完整紀錄。通知去重由產生器產出的**兩條** Alertmanager inhibit rule 控制（帶 `da_cluster` 的告警一條、不帶的一條；不隨租戶數增加；[#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899)、[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）。

```yaml
# Warning 和 Critical 獨立觸發，TSDB 完整保留
- alert: MariaDBHighConnections          # warning
  expr: |
    ( tenant:mysql_connection_usage:percent > on(tenant) group_left tenant:alert_threshold:mysql_connection_usage_percent )
    unless on(tenant) (user_state_filter{filter="maintenance"} == 1)
  labels:
    severity: warning
    metric_group: mysql_connection_usage_percent
- alert: MariaDBHighConnectionsCritical  # critical
  expr: |
    ( tenant:mysql_connection_usage:percent > on(tenant) group_left tenant:alert_threshold:mysql_connection_usage_percent_critical )
    unless on(tenant) (user_state_filter{filter="maintenance"} == 1)
  labels:
    severity: critical
    metric_group: mysql_connection_usage_percent
```

**結果：** 連線使用率超過 95%（佔 max_connections）時，warning 和 critical 均觸發（TSDB 完整），但 Alertmanager inhibit rule 攔截 warning 通知，只送出 critical 通知。

### 2.5 Regex 維度閾值 (Regex Dimension Thresholds)

v0.12.0 起，Config parser 支援 `=~` 運算子，允許以 regex 模式精細匹配維度標籤。此設計在不引入外部資料依賴的前提下，讓閾值配置可針對特定維度子集生效。

**配置語法：**
```yaml
tenants:
  db-a:
    # 精確匹配
    "oracle_tablespace_used_percent{tablespace='USERS'}": "85"
    # Regex 匹配：所有 SYS 開頭的 tablespace
    "oracle_tablespace_used_percent{tablespace=~'SYS.*'}": "95"
```

**實現路徑：**

1. **Exporter 層**：Config parser 偵測 `=~` 運算子，將 regex pattern 作為 `_re` 後綴 label 輸出
   ```
   user_threshold{tenant="db-a", component="oracle", metric="tablespace_used_percent",
                  tablespace_re="SYS.*", severity="warning"} 95
   ```
2. **Recording Rule 層**：PromQL 使用 `label_replace` + `=~` 在查詢時完成實際匹配
3. **設計原則**：Exporter 保持為純 config→metric 轉換器，匹配邏輯完全由 Prometheus 原生向量運算執行

> ⚠️ **出貨的 Rule Pack 大多不依維度判斷**：多數門檻正規化寫的是 `max by(tenant)(user_threshold{…})`，維度 label 在這一步就丟掉了，觀測序列也只依 `tenant` 聚合。這類規則若讀到維度鍵（精確或 regex），改到的是**整個租戶**的門檻：各維度值與 base 值合成單一個值（取最大；沒有 base 列時就是維度值本身），不會依維度分開生效——告警方向是 `>` 的指標因此被放寬，方向是 `<` 的（例如 hit ratio）反而變嚴。例外是規則包依該 label 分組、且 `dimensions:` 宣告了的維度：目前只有 kubernetes pack 的 `version`（`container_cpu`、`container_memory`；[ADR-102](../adr/102-version-aware-thresholds-via-a-version-label.md)），它的值依版本分開生效。因此維度鍵只有在它送出的每個 label 都在根 `_defaults.yaml` 的 `dimensions:` 為該 base 宣告過時才送出（[ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §11）。其餘不送出列，判決通常讀成 `unread`（`dimension_undeclared`）；兩個例外同樣沒有列：值寫 `disable` 的報 `disable_noop`（警告），Policy-as-Code 規則指名的鍵讀成 `read`。regex 選擇器送出的 label 名稱帶 `_re` 後綴（`version=~"v3.*"` 送出 `version_re`），所以要宣告的是 `version_re`；只宣告 `version` 不涵蓋它。出貨的 `dimensions:` 只有精確比對的 `version`，`container_cpu{version=~"v3.*"}` 因此不送出。出貨的 `dimensions:` 由門檻登錄表生成，只列規則包真的保留的 label；自訂規則依某個 label 讀時，平台自行在 `dimensions:` 加上該 base 與 label。出貨範例因此不放維度鍵。

### 2.6 排程式閾值 (Scheduled Thresholds)

v0.12.0 起，閾值支援時間窗口排程，允許在不同時段自動切換不同閾值。典型場景：夜間維護窗口放寬閾值、尖峰時段收緊閾值。

> **時區注意事項：** 所有時間窗口 (`window`)，包括 recurring maintenance 的 `window`，均使用 **UTC 時區**。配置時請將本地時間轉換為 UTC。例如 UTC+8 的 06:00-14:00 在此應寫為 `"22:00-06:00"`。

**配置語法：**
```yaml
tenants:
  db-a:
    mysql_connection_usage_percent:
      default: "80"
      overrides:
        - window: "22:00-06:00"    # UTC 夜間窗口（支援跨午夜）
          value: "95"              # 夜間批次作業，放寬到 95%
        - window: "09:00-18:00"
          value: "70"              # 日間高峰，收緊到 70%
```

**技術實現：**

- **`ScheduledValue` 自訂 YAML 型別**：支援雙格式解析——純量字串（向後相容）和結構化 `{default, overrides[{window, value}]}`
- **`ResolveAt(now time.Time)`**：根據當前 UTC 時間解析應使用的閾值，確保確定性與可測試性
- **時間窗口格式**：`HH:MM-HH:MM` (UTC)，支援跨午夜（如 `22:00-06:00` 表示晚上十點到隔天早上六點）；時段是左閉右開 `[start, end)`，結束那一分鐘不算（`01:00-09:00` 涵蓋 01:00–08:59），與 Alertmanager `time_intervals` 的 `end_time` 相同，所以寫不出涵蓋整天的時段——`00:00-23:59` 在 23:59 那一分鐘不生效，整天都要的值寫在 `default:`（[#3368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3368)）；起訖相同（如 `05:00-05:00`）不涵蓋任何一分鐘，與格式不符、缺 `window:` 一樣視為不合法：exporter 印 WARN、該時段不生效，載入時以 `da_config_values_not_served{reason="window_invalid"}` 與一行 WARN 點名，da-guard 以 `value_not_served` error 擋下（[#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065)）；tenant-api 寫入關卡拒收新寫或改過的不合法 window（`PUT` 400；batch 的 patch 只寫字串值，寫不出 window），檔裡原封不動的（條目位置、window、值都沒變）只回 NOTICE，與死條目同一種 ratchet（[#3683](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3683)）。⚠️ 破壞性變更：值合法、只有 window 不合法的寫入以前回 200
- **測試案例**：覆蓋邊界條件——窗口重疊、跨午夜、純量退化、空 overrides
- **永遠不生效的條目**（[#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502)）：同一分鐘由**第一個**涵蓋它的 window 決定，所以被寫在前面的 window 完全遮住的 window（例如 `22:00-06:00` 之後的 `01:00-03:00`），以及被 window 合起來蓋滿整天的 `default`，一天中沒有任何一分鐘會送出。exporter 以條目為單位回報：`da-guard effective`／`served-values`／`key-verdict` 都帶 `dead_entries`，共用判決報 `dead_entry`（error），掛在寫下它的檔（含 profile）；tenant-api 與 `da-guard write` 拒收新寫或改過的死條目，原封不動留在檔裡的只回 NOTICE。部分重疊（例如 `22:00-06:00` 之後的 `05:00-08:00`，06:00 起生效）合法。死條目與不合法 window 裡的值不另判「exporter 讀不了的閾值」：每個條目只報一次，報的是讓它送不出的那個缺陷（[#3683](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3683)；非有限數例外，照 #3140 一律擋）。判定與送值共用同一個「哪個條目送出這一分鐘」的函式，不會分歧
- **只有閾值能排程**（[#3269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3269)）：保留鍵（`_silent_mode`、`_severity_dedup`、`_state_<filter>`、`_profile`、`_routing_profile` 等，`_metadata`／`_routing` 這類整個 mapping 原樣保留的鍵除外）不支援 `overrides:` 時間窗，也不支援 `{default: …, expires: …}` 這種排程形式的 `expires:`／`reason:`——exporter 與 annotation 這些讀取端只讀 `default`，`_routing_profile` 寫成 mapping 則由產生器整棵樹拒收（見下）。這種寫法：exporter 只用 `default`（送出結果與只寫 `default` 完全相同），載入時印一行 WARN 點名檔案、租戶與 key；`da-guard served-values` 與 `/effective` 也只看到 `default`，時段不再被當成切點；tenant-api 的寫入拒收（400），檔案裡原本就有、這次寫入沒改動的（`default`、每個時段與 expires 都相同）只回 NOTICE；共用鍵判決（`da-guard key-verdict`）報 `schedule_unread`，掛在寫下它的檔：租戶檔是 error（`da-guard write` 擋新出現的、`generate-routes --validate` 整棵樹擋），根平台檔的 `tenants:` 與 profile 是 notice（[#3834](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3834)）；JSON schema 與路由產生器（`_routing_profile` 寫成 mapping 時整棵樹拒收，finding kind `routing_profile_invalid`）也拒收。子目錄 `_defaults.yaml` 寫保留鍵，不論是不是這種形式，exporter 都不往下傳給租戶（[#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341)；da-guard 何時報 `subtree_default_reserved_key`、`/effective` 與 `not_served` 怎麼呈現，見 [ADR-201 §4 的表](../adr/201-conf-d-defaults-are-inherited-level-by-level.md)）。一次性的結束時間請用 `_silent_mode`／`_state_maintenance` 的結構化物件（`{target: …, expires: …}`），週期性的維護窗請用 `_state_maintenance` 的 `recurring:`。

### 2.7 三態運營模式 (Operational Modes)

v1.2.0 新增 **Silent Mode**，與既有的 Maintenance Mode 形成三態運營模式，解決「使用者把 Maintenance Mode 當靜音用」的問題。

**行為矩陣**

| 運營狀態 | 語義 | Alert 觸發 | TSDB 紀錄 | 通知 | 控制層 |
|---------|------|-----------|----------|------|--------|
| Normal | 正常運行 | ✅ | ✅ | ✅ | — |
| Silent | 靜音 | ✅ | ✅ | ❌ | Alertmanager |
| Maintenance（`maintenance: mute` 的告警） | 真正維護 | ❌ | ❌ | ❌ | Prometheus (PromQL) |
| Maintenance 的 `recurring:` 窗內（`maintenance: mute` 的告警） | 週期維護 | ❌ | ❌ | ❌ | Prometheus (PromQL) |

`maintenance: page` 的告警在維護期間照 Normal 那一列（範圍見下方 Maintenance Mode 一段）。

```mermaid
stateDiagram-v2
    [*] --> Normal
    Normal --> Silent : _silent_mode = warning / all
    Normal --> Maintenance : _state_maintenance = enable
    Silent --> Normal : _silent_mode = disable / expires 到期
    Maintenance --> Normal : _state_maintenance = disable / expires 到期

    note right of Normal
        Alert ✅ TSDB ✅ 通知 ✅
    end note
    note right of Silent
        Alert ✅ TSDB ✅ 通知 ❌
        控制層 — Alertmanager inhibit
    end note
    note right of Maintenance
        maintenance: mute 的告警：Alert ❌ TSDB ❌ 通知 ❌
        控制層 — PromQL unless
    end note
```

**設計原則**：Prometheus 管「什麼該 alert」，Alertmanager 管「要不要通知」。

- **Maintenance Mode**（既有）：每條租戶告警都帶 label `maintenance: mute` 或 `maintenance: page`，這是「維護期間要不要擋」唯一寫下決定的地方（[#3309](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3309)）。`mute` 的告警由 `generate_rulepack_derived.py` 在 expr 尾端寫入 `unless on(tenant) (user_state_filter{filter="maintenance"} == 1)`，維護期間不觸發，TSDB 無紀錄，無通知；`page` 的告警維護期間照常觸發。逐條清單見 [告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md) 的「維護期間」欄（由 label 生成）。原則上平台哨兵、exporter 缺席類（[ADR-107](../adr/107-alerts-during-planned-maintenance-and-operations.md)）、叢集存活類（`*ClusterDown`、`*NoPrimary` 等）與沒有叢集級訊號的單實例 critical 停機類（`PostgreSQLDown`、`RedisDown` 等）是 `page`。exporter 存活分兩級：副本級（同租戶仍有健康的 target，`TenantExporterReplicaDown`）用 `mute`，租戶整體缺席（`TenantExporterAbsent`）用 `page`（[#3737](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3737)）。`recurring:` 週期維護窗走同一條路（[#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)）：threshold-exporter 每次 scrape 自己判斷，窗內輸出 `user_state_filter{filter="maintenance"} 1`，同一組 `mute` 告警在窗內不觸發、TSDB 無紀錄，不經 Alertmanager silence。寫法是 `weekdays`（`sun`…`sat`）加 UTC 的 `window: "HH:MM-HH:MM"`，跨午夜的窗口算在開始那天；舊的 `cron` + `duration` 寫法不再接受（整個值不被讀、維護不開啟）。
- **Silent Mode**：Alert 在 Prometheus 正常觸發（TSDB 有 `ALERTS` 紀錄），但 Alertmanager 透過 `inhibit_rules` 攔截通知。

**Silent Mode 資料流**

```
tenant YAML: _silent_mode: "warning"
    ↓
threshold-exporter: user_silent_mode{tenant="db-a", target_severity="warning"} 1
    ↓
Prometheus alert rule (rule-pack-operational.yaml):
    TenantSilentWarning{tenant="db-a"} fires
    ↓
Alertmanager inhibit_rules:
    source: alertname="TenantSilentWarning"
    target: severity="warning", equal: ["tenant"]
    ↓
結果: db-a 的 warning alert 照常觸發（TSDB 有紀錄），但通知被攔截
```

**Tenant 配置**

```yaml
tenants:
  db-a:
    _silent_mode: "warning"    # 只靜音 warning 通知
  db-b:
    _silent_mode: "all"        # 靜音 warning + critical 通知
  db-c:
    _state_maintenance: "enable"  # 真正維護：maintenance: mute 的告警不觸發
  db-e:
    _state_maintenance:           # 週期維護：每週日 02:00-06:00 UTC 窗內同上
      recurring:
        - weekdays: [sun]
          window: "02:00-06:00"
          reason: weekly patching
  db-d: {}                        # Normal — 預設行為
```

可用的 `_silent_mode` 值：`warning`、`critical`、`all`、`disable`（關閉的別名 `disabled`／`off`／`false` 也接受；`false` 須加引號：未加引號時 yaml.v3 讀成布林，schema lint 會拒收並提示加引號。未加引號的 `off` 在 yaml.v3 是字串，只有 repo 外的 YAML 1.1 loader 會讀成布林）。未設定等同 Normal。

**自動失效 **：`_silent_mode` 和 `_state_maintenance` 支援結構化物件（向後相容純量字串；⚠️ 是 `target:` 這種物件，不是閾值的 `{default, overrides}` 排程形式——保留鍵不支援時間窗，見 §2.6），帶 `expires` RFC3339 時戳（如 `"2099-04-01T00:00:00Z"`；exporter 解析不了時印 WARN 並**忽略這筆設定**——不靜音、maintenance 不生效，告警照常發；[#2000](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2000)）。Go 引擎 `time.Now().After(expires)` 過期即停止 emit sentinel metric，alert 自動恢復正常。失效時產出瞬時 gauge `da_config_event{event="silence_expired"}` 搭配 `TenantConfigEvent` alert rule 通知。

```yaml
tenants:
  db-a:
    _silent_mode:
      target: "all"
      expires: "2099-12-31T23:59:59Z"
    _state_maintenance:
      target: "enable"   # state filter 只吃 enable/disable；
                         # "all" 是 _silent_mode 的值
      expires: "2099-12-31T23:59:59Z"
      reason: "Scheduled maintenance window"
```

**`_state_<filter>` 的值怎麼讀**（[#3620](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3620)；exporter 與 tenant-api 寫入閘門共用同一個讀法）：

| 寫法 | 結果 |
|---|---|
| `enable`（不分大小寫） | 開啟 |
| `disable`（或 `disabled`／`off`／加引號的 `"false"`） | 關閉 |
| 其他純量（`"yes"`、`"true"`、`"1"`、空字串、亂打的字） | **不開啟**，印 WARN 點名租戶、key 與值；tenant-api 拒收 |
| 物件，開關說關（`target: disable` 或 `enabled: false`） | 關閉——不論有沒有 `expires`；`recurring:` 的窗內也不開 |
| 物件，開關說開（`target: enable` 或 `enabled: true`） | 開啟，有 `expires` 就到期為止；`recurring:` 的窗內也開（`expires` 不限制週期窗） |
| 物件，沒寫開關、有 `expires` | 開啟到 `expires` 為止；`recurring:` 的窗內也開 |
| 物件，沒寫開關、只有 `recurring:` | 只在每個窗內開啟（UTC；[#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)） |
| 物件，`target` 與 `enabled` 互相矛盾、`target` 不是上面的字、`enabled` 不是 YAML 布林、有未知欄位（`recurring` 條目裡的也算，例如舊的 `cron`／`duration`、不認得的星期、解析不了的 `window`），或什麼都沒說（只有 `reason`） | **不開啟**，印 WARN；tenant-api 拒收 |

只有 `_state_maintenance` 接受物件；其他 `_state_<filter>` 寫成物件一律不開啟。沒寫這個 key 時照舊依 `state_filters` 的 `default_state`；寫了但讀不懂的值**不會**退回 `default_state`，而是不開啟——寧可多吵，不可靜默壓掉告警。檔案裡原本就有、這次寫入沒改動的值，tenant-api 只回 NOTICE。

**Alertmanager inhibit_rules 範本**

```yaml
inhibit_rules:
  # Severity Dedup: 兩條規則涵蓋所有租戶（由 generate_alertmanager_routes.py 產出，
  # 不要寫進 base——base 裡有產生器寫出的這兩條規則會被拒收；#3899、#4097）
  # _severity_dedup: "disable" 的 tenant 列在兩條 target 的 tenant!~ 排除清單 → 兩種通知都收到
  # 沒有任何 tenant 是 enable 時不產出這兩條規則
  # (1) 兩邊都帶 da_cluster：同租戶、同 metric_group、同叢集才抑制
  - source_matchers:
      - severity="critical"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=~".+"
      - da_migrated=""          # #4355：migrated 告警不當 source
    target_matchers:
      - severity="warning"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=~".+"
      - tenant!~"db-b"          # 排除清單：disable 的 tenant，排序後以 | 串接
    equal: ["tenant", "metric_group", "da_cluster"]
  # (2) 兩邊都不帶 da_cluster（Prometheus 沒設 external_labels.da_cluster）：同租戶、同 metric_group
  - source_matchers:
      - severity="critical"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=""
      - da_migrated=""          # #4355：migrated 告警不當 source
    target_matchers:
      - severity="warning"
      - metric_group=~".+"
      - tenant=~".+"
      - da_cluster=""
      - tenant!~"db-b"
    equal: ["tenant", "metric_group"]

  # Silent Mode: 壓制 warning 通知
  - source_matchers:
      - alertname="TenantSilentWarning"
      - da_migrated=""
    target_matchers:
      - severity="warning"
    equal: ["tenant"]

  # Silent Mode: 壓制 critical 通知
  - source_matchers:
      - alertname="TenantSilentCritical"
      - da_migrated=""
    target_matchers:
      - severity="critical"
    equal: ["tenant"]

  # Infra-outage → SLO burn 通知風暴抑制（選用 pattern，平台不預設出貨；ADR-105 §11）
  # infra 全局事故時，per-tenant 的 SLO burn 告警是「症狀」——以 infra 告警為 source
  # 抑制它們的通知 fan-out。量測不受影響：inhibit 只擋通知，recording rules 與
  # ALERTS 評估照常，錯誤預算燒蝕在 TSDB 全程留痕。
  - source_matchers:
      - alertname="MassExporterOutage"   # 換成你環境的 infra-outage 告警／哨兵
    target_matchers:
      - slo_burn="true"                  # slo_burn_rate recipe 產出的 discriminator 標籤
    # 刻意不設 equal：infra 全局事故抑制「所有租戶」的 burn 通知
```

> **為什麼 infra-outage 抑制不預設出貨**：infra 事故期間 SLO page 該不該靜音是**組織決策**——有的團隊要它照響（SLO 是使用者視角，infra 修好前使用者仍在受害）；有的團隊視它為重複噪音。平台的立場是把 pattern 文件化、把 `slo_burn="true"` discriminator 標籤結構化備好（[ADR-105](../adr/105-custom-alert-engine.md) §11），由 operator 依組織政策自行掛載。source 告警不必是 sentinel——任何「infra 全局事故」語意的告警（如 `MassExporterOutage`）都可當 source。
>
> ⚠️ **與抑制語意 gate 的交互**：本 repo 內兩份被 gate 的 AM config（try-local 與 k8s configmap），以及產生器的 dedup 規則（`tests/alertmanager-inhibit/testdata/generated_dedup_inhibit.yaml`），由 `tests/alertmanager-inhibit` 強制「每條 inhibit rule 必須 tenant-scoped」（`tenant` 入 `equal:`，或兩側釘同一租戶）。本 pattern 刻意全域、且 source 為平台級告警**沒有 `tenant` label**——`equal: ["tenant"]` 會因 source 缺該 label 而永不成立（Alertmanager 的 equal 語意）、兩側同租戶 pin 亦不可能——故它**結構上無法以 tenant-scoped 形式表達**。在你自己的 Alertmanager 部署照用即可；要掛進本 repo 的 gated config，須先為此 pattern 在該 gate 加上顯式（audited）豁免——這正是「不預設出貨、組織拍板後才掛」的另一層機械強制。

### 2.8 Severity Dedup（嚴重度去重）

v1.2.0 新增 **Severity Dedup**，解決「critical 觸發時 warning 的 TSDB 紀錄被消滅」的問題。

**設計變更**：Auto-Suppression 從 PromQL 層（`unless critical`）移至 Alertmanager 層（`inhibit_rules`）。TSDB 永遠同時記錄 warning 和 critical，dedup 只控制通知行為。

```mermaid
flowchart TD
    A["Prometheus<br/>warning alert 觸發"] --> B["TSDB 記錄 ✅"]
    C["Prometheus<br/>critical alert 觸發"] --> D["TSDB 記錄 ✅"]
    B --> E{"Alertmanager<br/>inhibit_rules"}
    D --> E
    E -->|"critical 存在<br/>same metric_group + tenant + cluster"| F["warning 通知 ❌ 被抑制"]
    E -->|"只有 warning"| G["warning 通知 ✅"]
    E -->|"critical"| H["critical 通知 ✅"]
```

**Per-Tenant 控制機制**

可選化以**兩條**全域 inhibit rule 加排除清單實現（規則數不隨租戶數成長；[#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899)、[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）：

1. `generate_alertmanager_routes.py` 掃描所有 tenant YAML 的 `_severity_dedup` 設定
2. 產出兩條規則：source `severity="critical"`（另帶 `da_migrated=""`：migrate 寫回的 migrated 告警不當 source，[#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)）、target `severity="warning"`，兩側都要求 `metric_group=~".+"` 與 `tenant=~".+"`，差別只在怎麼讀叢集標籤 `da_cluster`（每個 Prometheus 的 `external_labels.da_cluster`，[ADR-401](../adr/401-multi-cluster-deployment.md)）：
    - 兩側都帶（`da_cluster=~".+"`）：`equal: ["tenant", "metric_group", "da_cluster"]`——同租戶、同 `metric_group`、同叢集才抑制；租戶跑在多個叢集時，一個叢集的 critical 不抑制另一個叢集的 warning
    - 兩側都不帶（`da_cluster=""`，Prometheus 沒設這個 external label）：`equal: ["tenant", "metric_group"]`——同租戶、同 `metric_group` 就抑制，所以兩個都沒設標籤的叢集仍會互相抑制

    帶標籤與不帶標籤的告警不會配對。一條規則把不加存在性條件的 `da_cluster` 放進 `equal`，配對結果相同（Alertmanager 把兩邊都沒有的標籤視為相等）；分成兩條，是因為本專案要求 `equal` 的每個標籤至少在一側有存在性條件，讓兩邊都缺的標籤不會默默被當成相等，而「都不帶」自成一條規則，這項檢查就不必開例外。Silent Mode（`equal: ["tenant"]`）與 `CustomRecipeSilent`（`equal: ["tenant", "name"]`）刻意維持整個租戶：sentinel 由 threshold-exporter 序列算出，它的 `da_cluster` 只代表是哪一台 Prometheus 評估的
3. `_severity_dedup: "disable"` 的 tenant 列進兩條規則 target 的 `tenant!~"<清單>"`（排序、逐一轉成 regex 字面值、以 `|` 串接；Alertmanager 的 regex matcher 錨定整串，`tb` 不會排除 `tbb`）→ 兩種通知都收到。清單為空時不寫這個 matcher；沒有任何 tenant 是 enable 時不產出規則。產生器為每個 disable 的 tenant 印一行 `INFO: <tenant>: severity_dedup disabled, excluded from the severity dedup inhibit rule`（finding kind `severity_dedup_excluded`，不擋）
4. ⚠️ 規則寫的是「誰**不**參與」：告警帶 `tenant`、但該租戶不在 conf.d 裡（例如還沒納管的租戶），也會被 dedup
5. dedup 只能由產生器產出：`--base-config`（或 `--apply` 的叢集來源）裡若有路由產生器自己寫出的 severity dedup 規則（現在的兩條之一、#3899 到 #4097 之間不比對 `da_cluster` 的單一全域規則，或 #3899 之前的 per-tenant 形狀；比對以產生器重建後的 matcher 集合為準：matcher 的寫法不影響，但 `tenant!~` 排除清單須是產生器的寫法（排序、去重）），會被拒收（結束碼 1、不寫檔）——它會被原樣併進輸出、蓋過 conf.d 的 `_severity_dedup`（含 `disable`），通常是舊版產物被當成來源傳回。運維在 base 自己寫的 inhibit 規則屬於運維政策：dedup 守衛不判，即使它會蓋過 `_severity_dedup`（含 `disable`）；Watchdog 不得被抑制、platform 告警不得被租戶規則靜音、`equal` 標籤要有存在性 gate 等其他不變式照常適用
6. Exporter 仍輸出 `user_severity_dedup{tenant, mode}` metric（只有 enable 的 tenant 有序列；disable 的 tenant 不送）→ Prometheus sentinel `TenantSeverityDedupEnabled` 供 Grafana 面板顯示各 tenant dedup 狀態

**行為矩陣**

| 設定 | TSDB warning | TSDB critical | Warning 通知 | Critical 通知 |
|------|-------------|--------------|-------------|--------------|
| `_severity_dedup: "enable"`（預設） | ✅ | ✅ | ❌ 被 AM 攔截 | ✅ |
| `_severity_dedup: "disable"` | ✅ | ✅ | ✅ | ✅ |

**配對機制**：Alert rule 的 `metric_group` label 讓 Alertmanager 正確配對 warning/critical（因為兩者 alertname 不同）。例如 `MariaDBHighConnections` 和 `MariaDBHighConnectionsCritical` 共享 `metric_group: "mysql_connection_usage_percent"`。dedup inhibit rule 兩側都限定 `metric_group=~".+"`，故無 `metric_group` label 的 alert 不參與 dedup。（存活分級告警 `MariaDBDown`／`MariaDBClusterDown`／`MariaDBNoPrimary` 自 [#875](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/875) 起帶 `metric_group: mariadb_liveness`（MongoDB 的同類告警帶 `mongodb_liveness`），使 critical 叢集存活告警自動抑制同租戶的 warning instance 告警。）

**群組名在一個租戶內是同一個命名空間**：inhibit 比對租戶與 `metric_group`，不比對規則包，所以兩個規則包若用同一個值，同時使用兩包的租戶會被另一包的 critical 抑制 warning。`check_metric_group_pairs.py` 因此要求：每個值只屬於一個規則包；每個群組同時有 critical 與 warning 成員（inhibit 只抑制 `severity="warning"`，否則不抑制任何東西）；`slo_` 開頭保留給 custom alert 編譯器（[#3692](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3692)）。`migrate_rule` 不產生群組名：原規則的 labels 原樣保留。

**Tenant 配置**

```yaml
tenants:
  db-a: {}                                # 預設 enable — warning 被壓制
  db-b:
    _severity_dedup: "disable"           # 兩種通知都收到
```

**產出 Alertmanager 設定**

```bash
python3 scripts/tools/ops/generate_alertmanager_routes.py --config-dir conf.d/ \
  --output-alertmanager --base-config alertmanager.yml --dry-run
# 預覽合併後的 alertmanager.yml：dedup inhibit rule（兩條）已合併進你的 base
```

### 2.9 Alert Routing 客製化 (Config-Driven Routing)

Tenant 可透過 `_routing` section 自主管理通知目的地、分群策略與時序控制。平台工具 `generate_alertmanager_routes.py` 讀取所有 tenant YAML，產出 Alertmanager route + receiver + inhibit_rules，合併進一份 base Alertmanager 設定（你自己的設定，即來源；輸出是另一份產物，[#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211)）。

> 支援 webhook / email / slack / teams / rocketchat / pagerduty 六種 receiver type。Receiver 為結構化物件（`{type, ...fields}`），由 `generate_alertmanager_routes.py` 驗證必要欄位並產出對應 Alertmanager config。

**Schema**

```yaml
tenants:
  db-a:
    _routing:
      receiver:                                         # required — 結構化物件
        type: "webhook"                                 #   type: webhook/email/slack/teams/rocketchat/pagerduty
        url: "https://webhook.db-a.svc/alerts"
      group_by: ["alertname", "severity"]               # optional
      group_wait: "30s"                                  # optional, guardrail 5s–5m
      group_interval: "1m"                               # optional, guardrail 5s–5m
      repeat_interval: "4h"                              # optional, guardrail 1m–72h
      overrides: []                                      # optional, per-rule routing (§2.10)
```

**Timing Guardrails**

平台對時序參數設定硬性上下界，超限值自動 clamp 並發出 WARN log：

| 參數 | 最小值 | 最大值 | 預設值 |
|------|--------|--------|--------|
| `group_wait` | 5s | 5m | 30s |
| `group_interval` | 5s | 5m | 5m |
| `repeat_interval` | 1m | 72h | 4h |

時長的寫法以 Alertmanager 為準（`tenant-config.schema.json` 的 `definitions.duration`）：整數加單位、由大到小、每個單位最多一次（`y`、`w`、`d`、`h`、`m`、`s`、`ms`），或單獨一個 `0`——`1h30m`、`90m`、`1d` 都可以。Alertmanager 不接受的寫法（`1.5h`、`30m1h`、`1ns`）由產生器換成平台預設值並印 WARN，`generate-routes --validate` 與 `validate-config` 回 1；exporter 忽略該值（[#2490](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2490)）。

**與 Silent Mode 的交互**

Silent Mode 天然 bypass routing：Alertmanager 的 inhibit_rules 在 route evaluation 之前攔截通知。因此即使 tenant 配置了自訂 routing，silent 的 alert 仍不會送出通知。

**工具鏈**

```bash
# 預覽模式（合併進你的 base，不寫檔）
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --output-alertmanager --base-config alertmanager.yml --dry-run

# CI 驗證（--validate 不寫檔；配 -o 會被拒絕，結束碼 2）
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --validate \
  --policy .github/deployment-policy.yaml

# 產出合併後的 alertmanager.yml（K8s GitOps 改用 --output-configmap）
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --output-alertmanager --base-config alertmanager.yml \
  -o alertmanager.new.yml --policy .github/deployment-policy.yaml

# 一站式合併至 Alertmanager ConfigMap + reload
python3 scripts/tools/ops/generate_alertmanager_routes.py \
  --config-dir conf.d/ --apply --yes
```

模式旗標恰好一個（`--validate`、`--output-alertmanager`、`--output-configmap`、`--apply`），不帶是結束碼 2；先前的 fragment 模式已移除，因為照檔頭把片段接在自有路由後面會讓平台路由（Watchdog 等）排不到最前面。`--validate` 檢查 YAML 合法性 + webhook domain allowlist（exit 0/1，供 CI 消費）；搭配 `--strict` 時 domain policy（ADR-104）違規由 WARN 升級為 ERROR 並 fail（CI 跑 `--validate --strict`）。三個輸出模式共用同一個合併：輸出＝合併（來源 base, conf.d），base 是你自己的設定、不是本工具的輸出（帶產物第一行的 `# GENERATED by da-tools generate-routes` 標記、或含 `tenant-*`／`platform-enforced*` receiver 就拒收、結束碼 1），平台路由排最前、你自己的路由原順序居中、租戶路由在後；conf.d 改了就拿同一份來源再跑。`--apply` 以叢集 ConfigMap 的 `alertmanager.base.yml`（來源；第一次為現有的 `alertmanager.yml`）做同一個合併，寫回 `alertmanager.yml` 與 `alertmanager.base.yml` 並觸發 reload。⚠️ v2.9.0 映像仍有 fragment 模式、沒有 `--output-alertmanager`，`--apply` 整個取代 `route.routes` <!-- image-caveat: v2.9.0 -->產出支援 webhook、email、slack、teams、rocketchat、pagerduty 六種 receiver type。

### 2.10 Per-rule Routing Overrides

v1.8.0 新增 **Per-rule Routing Overrides** 功能，允許 tenant 針對特定 alert 或 metric group 指定不同的 receiver（例如：DBA 特定 alert 走 PagerDuty，其餘走 Slack）。

**YAML 設定範例：**

```yaml
tenants:
  db-a:
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
      overrides:
        - alertname: "MariaDBReplicationLag"
          receiver:
            type: pagerduty
            service_key: {secret: {key: pagerduty-service-key}}
        - metric_group: "redis_memory_used_bytes"
          receiver:
            type: webhook
            url: "https://oncall.example.com/redis"
```

**設計規則：**

- 每個 override 必須指定 `alertname` 或 `metric_group`（二擇一，不可同時設定）
- override receiver 走同一個 `build_receiver_config()` 驗證 + domain allowlist 檢查
- `expand_routing_overrides()` 產出的子路由掛在 tenant 主路由的 `routes` 底下（依 `overrides` 順序、第一個命中者生效），沒命中任何 override 的告警才用主路由的 receiver；`tenant="<id>"` matcher 只寫在主路由上，子路由只帶自己的 `alertname` / `metric_group` matcher
- Timing parameters（`group_wait`、`group_interval`、`repeat_interval`）與 `group_by` 可在 override 層級覆寫，同樣受平台 guardrails 約束；**override 沒寫的值繼承 tenant 主路由**（Alertmanager 子路由繼承父節點）。在 [#2252](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2252) 之前 override 與主路由同層，沒寫的值繼承的是 root（例如 12h）

### 2.11 Platform Enforced Routing

Platform Team 可在 `_defaults.yaml` 設定 `_routing_enforced`，在所有 tenant route 之前插入平台路由（帶 `continue: true`），實現「NOC 必收 + tenant 也收」雙軌通知：

```yaml
# _defaults.yaml — 模式 A：統一 NOC 接收
_routing_enforced:
  enabled: true
  receiver:
    type: "webhook"
    url: "https://noc.example.com/alerts"
  match:
    - 'severity="critical"'  # 僅 critical 送 NOC（Alertmanager matcher 字串的清單）
```

⚠️ `enabled` 必須是 YAML 布林（`true`／`false`）。寫成 `yes`、`n`、`'true'` 這類字串（產生器經 `da-guard parse-tree` 以 yaml.v3 讀，未加引號的 `yes`／`no` 也是字串），產生器**不會**啟用 NOC 路由，並在所有模式拒收整棵樹、回 1（[#2164](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2164)、[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）。`_routing_enforced` 其餘欄位的形狀由 `platform-defaults.schema.json` 沿用租戶 schema 的定義檢查。

`match` 不要寫 `da_migrated`：這個 label 只有 migrate-rule 的告警帶；影子期的 migrated 告警在這條路由之前就被影子路由收走，切換後與租戶的其他告警走同一條路，包括這條 NOC 路由。寫了會讓 NOC 路由只收、或完全不收已切換租戶的 migrated 告警；產生器照寫的產出，並印 WARN（`routing_enforced_match_migrated`，不擋，[#4368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4368)）。 `alert_source` 也要照 [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273) 之後的寫法：租戶告警帶 `alert_source="tenant"`，所以「只收租戶告警」寫 `alert_source="tenant"`、「平台以外全部」寫 `alert_source!="platform"`；舊寫法 `alert_source=""`（收不到任何租戶告警）與 `alert_source!=""`（連租戶告警一起收、雙送）照寫的產出，並印 WARN（`routing_enforced_match_alert_source`，不擋，[#4927](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4927)）。

**Per-tenant Enforced Channel：** 若 receiver 欄位包含 `{{tenant}}`，系統自動為每個 tenant 建立獨立的 enforced route，讓 Platform 可 by-tenant 建立各自的通知通道，tenant 無法拒絕也無法覆寫：

```yaml
# _defaults.yaml — 模式 B：per-tenant 獨立通道
_routing_enforced:
  enabled: true
  receiver:
    type: "slack"
    api_url: {secret: {key: slack-api-url}}
    channel: "#alerts-{{tenant}}"    # → #alerts-db-a, #alerts-db-b, ...
```

`generate_alertmanager_routes.py` 在 tenant route 之前插入 platform route。模式 A 產生單一共用 route，模式 B 產生 N 個 per-tenant route（各帶 `tenant="<name>"` matcher + `continue: true`）。預設不啟用，Platform Team 按需開啟。詳見 [BYO Alertmanager 整合指南 §8](../integration/byo-alertmanager-integration.md#8-platform-enforced-routing)。

### 2.12 Routing Profiles 與 Domain Policies（ADR-104）

當多個租戶共享相同的 on-call 團隊和通知策略時，`_routing` 區塊會大量重複。ADR-104 引入兩層機制解決此問題：

**Routing Profiles**：在 `_routing_profiles.yaml` 中定義命名路由配置，租戶透過 `_routing_profile` 引用：

```yaml
# _routing_profiles.yaml
routing_profiles:
  team-sre-apac:
    receiver:
      type: slack
      api_url: {secret: {key: slack-api-url}}
    group_by: [tenant, alertname, severity]
    group_wait: 30s
    repeat_interval: 4h

# db-a.yaml — 租戶只需引用 profile
tenants:
  db-a:
    _routing_profile: team-sre-apac
```

**Domain Policies**：在 `_domain_policy.yaml` 中定義業務域的合規約束（如金融域禁止 Slack 通知），在路由產生後驗證，不注入配置值。receiver type 約束由產生器 `--validate --strict` 執行（CI 的 `guard-defaults-impact.yml` 也跑它）；da-guard 自 [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) 起不判，樹上有路由或 `_domain_policy` 時回 exit 4（未判定）；tenant-api 不自己判，每筆寫入交同 pod 的產生器判，違反回 422 `GENERATOR_FINDINGS`（[#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)，[ADR-203](../adr/203-conf-d-is-parsed-once.md) §4）。產生器判合併後的 routing（含 profile 帶來的 `routes`），`forbidden_receiver_types` 與 `allowed_receiver_types` 分開判（[#2280](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2280)）。`require_critical_escalation` 也由產生器執行；比 PagerDuty 先攔走部分 critical 告警的目的地只是警告（[#2325](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2325)）。

**policy 檔不可用時（[#2486](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2486) Q7-2、[#2730](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2730)）**：判定方是路由產生器（`generate-routes --validate --strict`）。da-guard 不讀 policy 檔的內容：樹上有 `_domain_policy.yaml`／`.yml` 就列為未判定證據（`domain_policy`），結束碼 4；`parse-tree` 讀不了的 policy 檔自 [#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206) 起由 exporter 整份丟掉，是結束碼 3（`--scope` 以外的是未判定證據 `unreadable_outside_run`），交給產生器（[ADR-203](../adr/203-conf-d-is-parsed-once.md) §9）。產生器以 PyYAML 讀檔，凡是報 `domain_policy_unusable` 的情況，產生器在**所有模式**整棵樹拒收（rc 1、不寫出、不套用；[#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116)，過去多數只在 `--strict` 擋）。下列情況整份不可用：含第二份 YAML 文件；`domain_policies:` 不是 mapping（沒有值是沒有任何 policy，照收）；PyYAML 沒有 constructor 或建構失敗的值（`=`、`! "*"`、`!custom x`、`!!int x`、值的位置的 `!!merge`），以及 PyYAML 拒收的 `require_critical_escalation`（`!!bool maybe`、`!!null {}`）；引號、註解、block scalar 以外的 TAB（`key:<TAB>值`、行尾 TAB、`---<TAB>`）；不是 UTF-8 的檔（含帶 BOM 的 UTF-16）；policy 路徑是目錄或 dangling symlink。下列情況則是單一 policy 寫不成可執行的約束，同樣報 `domain_policy_unusable`、整棵樹拒收：policy 或 `constraints` 不是 mapping（null 是「沒有約束」，照收）；`tenants` 不是 list 或有項目不是 tenant id（`tenants: null` 是不套用任何租戶，照收）；list 型 constraint 不是 list，或 `enforce_group_by` 有項目不是非空字串；`max_repeat_interval`／`min_group_wait` 讀不出（`banana`、`-1h`）；`require_critical_escalation` 讀得出但不是布林（`"true"`、`1`；[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)），未加引號的 `yes`／`on` 與 `! "true"` 則照 PyYAML 讀成 true、照收；`forbidden_receiver_types`／`allowed_receiver_types` 裡有一項不是產生器做得出來的 receiver 類型——拼錯的名稱（`webhok`）、`opsgenie`、非字串（`!!null webhook`、`yes`、`1`）、集合（mapping、list）（[#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116)）。類型清單與 tenant-config schema 的 receiver 定義是同一組，`domain-policy.schema.json` 的 enum 釘在它上面。名為 null 的 domain key（`~:`）不算 domain。`domain_policies:` 寫在 `_domain_policy.yaml`／`.yml` 以外的檔（`_defaults.yaml`、租戶檔、其他 `_` 開頭檔）時，那個 block 不論內容都不會被讀，同樣報 `domain_policy_unusable`（`field` 為 `domain_policies`）、整棵樹拒收，訊息指出要搬到同目錄的 `_domain_policy.yaml`；過去只有 `--strict` 擋，非 strict 只印 WARN、結束碼 0。da-guard 把這種頂層鍵也列為未判定證據 `domain_policy`（[#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)）。tenant-api 不自己讀 policy 檔（[#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)）：repo 裡的 policy 檔不可用時，產生器報 `domain_policy_unusable`，經 tenant-api 的寫入回 422 `GENERATOR_FINDINGS`，不沿用上一份內容。`tenant_api_policy_available` 反映的是產生器容器能不能判定（含部署端的 policy 檔），不是這裡的檔；容器無法判定時，寫入才回 503。檔案不存在是合法的「沒有 policy」。

**CI 分工（[#2315](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2315)）**：**租戶檔**（非 `_` 開頭）的 routing 由產生器 `generate_alertmanager_routes.py --validate --strict --policy` 把關——`validate.yaml` 的必要檢查對 `components/threshold-exporter/config/conf.d/` 與 `try-local/seed/conf.d/` 各跑一次。da-guard（`guard-defaults-impact.yml`）**只在 `_` 開頭的平台檔變更時觸發**，只改租戶檔的 PR 不會跑到它，因此別把它當租戶 routing 的閘門。同一個 tenant id 寫在兩個租戶檔（任何深度）時，產生器在每個模式都以 rc 1 拒絕並點名所有檔案，與 exporter／da-guard 整棵樹拒收一致；`_` 平台檔的 `tenants.<id>` 是 overlay，不算第二次宣告。「重複」的定義由產生器與 validate-config 的 `tenant_uniqueness` 共用同一份；exporter 無法 decode 的罕見形狀，兩者都當成宣告。⚠️ 產生器只讀扁平的 conf.d：子目錄裡的租戶檔目前只參與重複檢查，它們的 routing 不會被驗（見 [#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326)）。

**四層合併流水線**：

```
_routing_defaults → routing_profiles[ref] → tenant _routing → _routing_enforced
     全域預設          團隊共享模板          租戶覆寫          NOC 不可變覆蓋
                                                    ↓
                                          domain_policies（驗證約束）
```

後者覆蓋前者，`_routing_enforced` 永遠最終覆蓋。Domain Policies 不修改值，僅驗證最終結果是否符合約束。

**偵錯工具**：`explain_route.py --show-profile-expansion` 可顯示每一層合併的結果，定位配置來源。

詳見 [ADR-104](../adr/104-cross-domain-routing-profiles-and-domain-policies.md)。

---

> 💡 **互動工具**
>
> **Routing 與 Receiver 配置**助手：
>
> - [Config Diff](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/config-diff.jsx) — 比較租戶路由與接收器配置的變更
> - [Routing Trace](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../interactive/tools/routing-trace.jsx) — 模擬一則告警沿路由樹走到哪個 receiver
> - [入門精靈](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx) — 依角色與目標（含部署型態）指出下一步的工具與文件
>
> 更多工具見 [Interactive Tools Hub](https://vencil.github.io/Dynamic-Alerting-Integrations/)

### 2.13 效能架構：Pre-computed Recording Rule vs Runtime Aggregation

客戶最常見的問題：「隨著 tenant 增加，Prometheus CPU/Memory 是否會暴增？」答案是不會，因為本平台的三層 Rule Pack 設計將運算成本從「告警評估時」移到「背景預算時」。

**傳統做法（Runtime Aggregation）— 每次評估都掃全量原始資料：**

```yaml
# 每次 Alert 評估：Prometheus 必須載入所有 Pod 的 raw time series，執行 rate + sum
- alert: TenantCPUHigh
  expr: |
    sum by (namespace) (rate(container_cpu_usage_seconds_total{container!=""}[5m]))
    > on(namespace) group_left()
    tenant_cpu_threshold
```

當有 N 個 tenant、底下有 10,000 個 Pod 時，每 15 秒評估一次，Prometheus 必須：從 TSDB 載入 10,000 條序列過去 5 分鐘的 chunks → 執行 `rate()` → 執行 `sum by (namespace)` → 最後才做 `>` 比對。運算量 O(pods × tenants)，隨規模線性增長。

**本平台做法（Pre-computed Vector Join）— 告警評估只做記憶體內數字比對：**

```yaml
# Part 2 Recording Rule（背景穩定執行，產出低基數指標）
- record: tenant:cpu_usage:rate5m
  expr: sum by (tenant) (label_replace(rate(container_cpu_usage_seconds_total{container!=""}[5m]), "tenant", "$1", "namespace", "(.+)"))

# Part 3 Alert Rule（只比較兩組已預算好的數字向量）
- alert: TenantCPUHigh
  expr: |
    tenant:cpu_usage:rate5m
    > on(tenant) group_left()
    tenant:alert_threshold:cpu_usage
```

Recording Rule 在背景將 10,000 條 raw series 聚合成 N 個 tenant 級數字。Alert 評估時，Prometheus 只做 N 個數字 vs N 個數字的 Vector Join。運算量 O(tenants)，與 Pod 數量無關。

**防護機制：**

- **Cardinality Guard**：threshold-exporter 的 per-tenant 500 指標上限。即使配置異常，Go 引擎也會主動截斷輸出並記錄 ERROR，防止 TSDB 被撐爆
- **500 是告警情境數，不是 raw metric 數**：一個 `cpu_warning_threshold: 80` 經由 Recording Rule 的 Vector Join 會自動套用到該 tenant 下所有 Pod。500 代表的是「500 種不同的告警閾值定義」，以 SRE 最佳實踐而言（核心告警 10-20 條），這個上限足以容納大量歷史包袱和特殊場景

**在你的環境中驗證：**

效能與你的 TSDB 大小、scrape interval、硬體規格高度相關。我們不提供合成 benchmark 數據，而是提供工具讓你在自己的環境中評估：

```bash
# 評估當前基數增長趨勢，預測何時觸頂
da-tools cardinality-forecast --prometheus http://prometheus:9090 --warn-days 30

# 查看每個 tenant 的指標數量是否健康
da-tools diagnose <tenant> --config-dir conf.d/
```

> threshold-exporter 的 config reload 延遲基線 (1000-tenant cold 112 ms / steady reload 1.30 ms) 見 [benchmarks.md §1 規模](../benchmarks.md#1-規模能撐多少租戶)；engineering-reference 完整 `Resolve_*` 系列見 [Benchmark Playbook §Engineering Reference Benchmarks](../internal/benchmark-playbook.md#engineering-reference-benchmarks)。漸進式遷移指南見 [incremental-migration-playbook](../scenarios/incremental-migration-playbook.md)。

### 2.14 Tenant Management API Architecture (ADR-301)

v2.4.0 引入 tenant-api，作為 da-portal 的管理平面後端。設計遵循四大核心原則：Git 為單一事實來源、認證委派、共用驗證邏輯、優雅降級。

**Commit-on-Write 機制：**

tenant-api 不使用任何資料庫。每次租戶設定的寫入都修改 `conf.d/` 下的 YAML 檔案，並以操作者的 email 作為 git commit author 提交：直接模式 commit 在自己的工作目錄，PR 模式開一個待審的 PR。這確保：(1) Git repo 維持單一事實來源，沒有 Git↔DB 同步問題；(2) 任一時間點的配置狀態都可透過 `git log` 完整重建；(3) 變更稽核自然整合進 GitOps 工作流。

直接模式下，寫入期間若有別的行程在同一個工作目錄 commit，回 HTTP 409、不寫入。要防止蓋掉別人在讀取之後的修改，單一租戶的寫入要帶 `X-DA-Base-Hash`（讀取時拿到的檔案雜湊）；批量端點不收這個 header，帶了回 400。PR 模式不支援它，只擋「租戶已有待審 PR 時再開一個」，而且批量寫入不做這項檢查。PR 合併後讀取可能仍是舊值，拿舊值送出整份檔案會提議撤銷剛合併的修改，審核時要看 diff。群組、saved view 等執行期狀態不寫回 Git，見 [ADR-300](../adr/300-runtime-state-lives-in-a-configmap-state-store.md)。

**RBAC 熱重載：**

`_rbac.yaml` 將 IdP group 對應到 tenant 子集。API server 將解析後的 RBAC 結構存於原子指標（`sync/atomic.Pointer`，設定與其 SHA-256 一起換），搭配週期性 SHA-256 比對做無鎖熱重載——與 threshold-exporter 的 config reload 相同模式。Handler goroutine 透過 `Load()` 讀取，零鎖競爭。

**共用驗證邏輯：**

tenant-api 直接 import `"github.com/vencil/threshold-exporter/pkg/config"`，重用 `ValidateTenantKeys()`、`ResolveAt()`、`ParseConfigFile()` 等核心驗證函式，所以鍵驗證與 exporter 同源。但 API 與 `da-tools validate-config`（Python）拒收的集合**並不相同**：API 另有寫入專屬的拒絕條件（例如在租戶檔裡新增別的租戶區塊），`validate-config` 另有路由與 policy 檢查。

**Portal 優雅降級：**

portal 的 tenant-manager.jsx 在載入時探測 tenant-api 可用性。API 回 401（未登入或 session 過期）時，頁面導去 oauth2-proxy 登入、登入後回到原頁，不改顯示其他資料（[ADR-305](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §5）。API 健康時啟用完整 CRUD；不可用時（API server 重啟、沒有部署 tenant-api 的靜態站）改讀部署時產生的 `platform-data.json`，讀不到再用內建示範資料。這兩種都不是即時資料：頁面以橫幅標示目前是離線資料或示範資料，此時不提供任何寫入；離線資料照原樣顯示，不混入示範租戶或群組（[#3306](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3306)）。

> 完整決策脈絡與替代方案分析見 [ADR-301](../adr/301-tenant-api-writes-tenant-config-back-to-git.md)。

### 2.15 Custom Alerts（租戶自訂告警，ADR-105 §3）

平台與租戶可用平台 authored 的**參數化 recipe**自訂告警，**永不寫 PromQL**（守住宣告式地基）。在 `_custom_alerts` 區塊填表即可，可以寫在三處：租戶自己的條目、根目錄平台檔（例如 `_platform.yaml`）裡該租戶的 `tenants:` 條目、profile。exporter 為每個租戶依這個順序取第一處，**不合併**；一組租戶共用的告警寫在 profile、讓它們綁定。`_defaults.yaml`（任何一層的頂層或 `defaults:`）裡的 `_custom_alerts` 不會送出，不做子樹繼承。編譯器編的就是 exporter 的這份讀法（`da-guard served-values`），所以 exporter 送出的 recipe 都有規則，不論寫在三處的哪一處（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)）——規則與範例見 [ADR-105 §3「宣告位置」](../adr/105-custom-alert-engine.md)。

有哪些 recipe、各自的用途與參數，見 [recipe 庫 README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md)。label 過濾用安全的 `selectors`（`=`）/ `selectors_re`（`=~`）map，由編譯器組裝（key 過濾 + value 跳脫），杜絕 PromQL 注入。

**向量化編譯（守 O(M)）**：編譯器把所有宣告依 shape signature `(recipe, metric, op, window, quantile, denominator, selectors)` 分組，**每個 shape 產出一條** `app_metric > on(tenant) group_left(...) user_threshold{...}` 規則——規則數 = shape 數，**非**租戶數（同 [benchmarks.md §2](../benchmarks.md) 的 rule-pack O(M) 保證）。alertname 是靜態 shape slug、跨租戶共用一條規則。severity 由租戶決定，每個 shape 只生宣告過的 severity 分支。`mode`（page/silent）是 per-tenant 路由類別、**不入 shape signature**（不分叉規則、守 O(M)），改搭資料平面經 `group_left(name, mode)` 帶成 alert label——同 shape 不同 mode 的兩租戶共用一條規則仍能各自路由（silent→null / page→pager）。version graceful-join 全程沿用既有 version-aware 機制（label 缺時落 `default`）。

**實作分期**：S1+S2 交付**編譯器 + recipe 庫 + schema + 測試**（`make custom-alerts-compile`）。**S3a** 補上 data-plane：threshold-exporter 解析 tenant `_custom_alerts` 並 emit `user_threshold{component="custom", metric, recipe_id, name, mode}`（label 形態 A；malformed 宣告 fail-loud → `da_custom_alert_parse_errors` gauge；`_custom_alerts` 依寫下的結構讀，寫成純量——即使是內容為清單文字的字串——整塊不送出、計為 parse error，寫入關卡同樣拒絕，[#3638](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3638)）。**S3b 已交付（v2.9.0）**：committed pack 已部署（`k8s/03-monitoring/configmap-rules-custom-alerts.yaml`），custom 告警可在 prod fire；先前 #731 closed-label 契約把「committed pack」與「exporter emission」結構性耦合，故 pack 在 exporter 會 emit 之後才 commit（避免部署一條 prod 跑不動的規則）。recipe 庫見 [`rule-packs/recipes/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/rule-packs/recipes)；完整設計見 [ADR-105 §Custom Alerts](../adr/105-custom-alert-engine.md)。
