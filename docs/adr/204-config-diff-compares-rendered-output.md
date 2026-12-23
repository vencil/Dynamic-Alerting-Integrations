---
title: "ADR-204: config-diff 改為比較渲染結果"
tags: [adr, config-diff, blast-radius, gitops, routing, ci]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-204
tracking_kind: adr
status: accepted
domain: platform
created_at: 2026-10-10
updated_at: 2026-12-23
---

# ADR-204: config-diff 改為比較渲染結果

> **Language / 語言：** **中文 (Current)** | [English](./204-config-diff-compares-rendered-output.en.md)

## 狀態

**Accepted**（2026-10-10）

## 決策

**`da-tools config-diff` 不自己讀 YAML。** 它在 base（PR 要合進去的分支，通常是 main）與 PR 兩側各「渲染」一次 conf.d，再比較兩邊的渲染結果。「渲染」是指跑那兩支真正把 conf.d 變成線上設定的程式：

- `da-guard served-values`：exporter 對每個租戶實際送出的值，是 exporter 解析程式的離線版本。
- 路由產生器 `generate_alertmanager_routes.py --output-configmap`：完整的 Alertmanager 設定。

[ADR-203](./203-conf-d-is-parsed-once.md) 指定閾值只由 exporter、路由只由產生器解讀，所以這裡不會出現第三種讀法。報告因此能說出平台層的變更（例如 `_defaults.yaml`）影響了哪些租戶。

### 範例：改平台預設的 `group_wait`

輸入：在 repo 的範例 conf.d（`components/threshold-exporter/config/conf.d`）上，把 `_defaults.yaml` 裡 `_routing_defaults` 的 `group_wait` 從 `30s` 改成 `99s`：

```yaml {.quote src="components/threshold-exporter/config/conf.d/_defaults.yaml"}
_routing_defaults:
  # ...
  group_by: ["alertname", "tenant"]
  group_wait: "30s"
  group_interval: "5m"
  repeat_interval: "4h"
```

輸出（`config-diff --old-dir <base> --new-dir <pr> --at 2026-10-10T00:00:00Z`，結束碼 1；節錄 Markdown 報告）：

```text
## Platform Settings
...
- `_defaults.yaml` `_routing_defaults` (modified)
  - the renders that read it changed; which of those changes come from this key is not told apart

## Routing Changes
...
- 2 tenants: `db-a`, `es-prod` — 2 routes (changed), e.g. `tenant="db-a"`
  - `group_wait`: `30s` → `1m39s`
```

這棵樹有 5 個租戶。db-b 有自己的 `_routing`，mongo-prod 與 redis-prod 綁了 routing profile（具名的共用路由設定），所以不受影響；db-a 與 es-prod 繼承 `_routing_defaults`，被列出。路由的值是 Alertmanager 載入設定後的讀法，所以 `99s` 印成 `1m39s`；只是寫法不同的時長（`30s` 與 `0m30s`）不算變更。

另一個輸入：在同一個 `_defaults.yaml` 加上 `defaults:` 區塊、寫 `container_memory: 999`（範例樹沒有寫這個鍵，用的是平台內建值 85）。輸出（加 `--format json`，結束碼 1；節錄）：

```json
"threshold_changes": [
  {"key": "container_memory", "old": 85, "new": 999, "change": "looser",
   "tenants": ["db-a", "es-prod", "mongo-prod", "redis-prod"]}
]
```

db-b 自己把 `container_memory` 設成 90，所以不在清單裡。兩個範例由 `tests/ops/test_config_diff.py` 的 `TestAcceptance` 釘住。

以下是決定 1 到 6。命令的參數、報告區段與 JSON 欄位見 [CLI 參考的 config-diff](../cli-reference.md#config-diff)。

### 1. 比較什麼

| 面向 | 渲染來源 | 比較的內容 |
|---|---|---|
| exporter 值 | `da-guard served-values --at <時間點> --schedules --disable-effects` | 每個租戶的值、severity、state filter 的 severity、租戶的 routing、有期限的靜默與維護、整天的排程、沒送出或被丟掉的鍵 |
| 路由 | 路由產生器的完整 Alertmanager 設定，以 Alertmanager 自己的載入方式讀回 | route 樹的每個節點、receiver 的定義、inhibit rules |

- **兩側用同一版工具渲染**，所以差異只反映設定的差異，不會混進工具改版造成的輸出變化。
- **兩側用同一個時間點**，並印在報告上（`Rendered at:`）；各取各的執行時間的話，連只改註解都可能變成差異。沒有傳 `--at` 時，在執行當下取一次、兩側共用。平台 CI 傳 base commit 的時間，所以重跑時答案不變。`--schedules` 讓當天（UTC）整天的排程也納入比較。
- **route 節點的身分是「從根到它的 matcher 路徑」。** matcher 是 Alertmanager 決定告警走哪條路的條件，例如 `tenant="db-a"`。用它當身分，就不依賴產生器替 receiver 取的名字。比較的欄位是 `receiver`、`group_by`、`group_wait`、`group_interval`、`repeat_interval`、`continue`。inhibit rules 當成不計順序的集合比較。
- **憑證欄位只報「有變」，前後值都遮罩**，因為報告會貼成 PR 留言。同一個值出現在其他欄位時也遮：YAML 的 anchor／alias 或手抄都會把它放到那裡，而渲染結果分不出來。

### 2. 差異歸給誰

- route 節點的 matcher 路徑上有 `tenant="X"`，就歸給租戶 X；沒有租戶 matcher 的節點（例如 `_routing_enforced` 產生的平台通道）歸為「平台級」。
- receiver 定義有變，就歸給每個 route 指向它的租戶。
- inhibit rule 歸給它的 `tenant="X"` matcher 所指的租戶。severity 去重複的規則不指名租戶；它只有排除清單（`tenant!~"a|b"`）有變時，歸給清單增減的每個租戶，其餘歸為平台級。
- exporter 值的差異按 served-values 的租戶歸屬。

### 3. 沒比對到的要說出來

渲染結果沒有涵蓋所有平台設定。以下把 `_` 開頭檔案裡的每一個頂層鍵（`defaults`、`_routing_defaults` 等）稱為一個「載體」。config-diff 對兩側每個 `_` 開頭的檔（任何深度）逐一比較每個載體的值（只看是否相等，不解讀意義），再對照一張表（`scripts/tools/ops/config_diff.py` 的 `RENDERED_CARRIERS`）：

| 載體 | 面向 | 涵蓋 | 部分涵蓋的原因 |
|---|---|---|---|
| `defaults`、`profiles` | exporter 值 | 完整 | |
| `tenants` | exporter 值、路由 | 完整 | |
| `_routing_enforced`、`routing_profiles` | 路由 | 完整 | |
| `optional_overrides`、`dimensions` | exporter 值 | 部分 | 清單或宣告本身不會送出 |
| `state_filters` | exporter 值 | 部分 | `reasons` 沒有渲染程式讀 |
| `_routing_defaults` | 路由 | 部分 | 其中的 `routes` 不會被套用 |

每個有變的載體在報告的「Platform Settings」段列成一行：

| 情況 | 報告列為 | 結束碼 |
|---|---|---|
| 涵蓋它的面向出現差異 | `Rendered` | 1 |
| 完整涵蓋、寫在讀取端會讀的位置，渲染沒有差異：真的沒有效果，例如改了一個所有租戶都自己覆寫的預設值 | `Changed, no effect on the renders that read it` | 不影響 |
| 部分涵蓋，渲染沒有差異：可能沒有效果，也可能落在比較看不到的部分 | `Changed, but the renders show no difference` | 1 |
| 寫在讀取端不讀的位置 | `Not read where it is written` | 1 |
| 沒有面向涵蓋，包括表上沒有的新鍵 | `Not compared` | 1 |
| 由 CI 檢查負責，且寫在檢查會讀的位置 | `Checked by CI, not compared` | 不影響 |

原則是寧可多列一行，也不說「沒有變更」。這張表由 `tests/ops/test_config_diff_carriers.py` 守住：每個載體改一次，斷言表上宣稱涵蓋它的面向真的出現差異；完整涵蓋的再對每個子鍵各改一次。

**延後處理的載體**，目前列為 `Not compared`：

| 載體 | 延後理由 | 什麼時候做 |
|---|---|---|
| `_` 檔頂層的 `_custom_alerts` | 沒有讀取端：exporter 不送出，自訂告警的編譯器也不編它（見 [ADR-105](105-custom-alert-engine.md) §3） | 有讀取端讀它時 |
| `max_metrics_per_tenant` | served-values 不輸出上限值本身 | 有人需要時 |

**由 CI 檢查負責的載體。** `domain_policies` 的違規由路由產生器的 `--validate --strict` 擋下；`_policies` 由 `validate-config` 檢查。它們寫在別的位置時，`_policies` 列為 `Not read where it is written`，免得報告暗示一條沒有人讀的規則有被執行；`domain_policies` 則會讓路由產生器拒收整棵樹，PR 側因此沒有路由結果、結束碼 2，原因點名該檔。

**怎麼知道寫在那裡有沒有人讀。** 同一個鍵寫在哪個檔、哪一層，決定讀取端讀不讀它：`defaults` 只在預設檔（`_defaults.yaml`）裡被讀，子目錄 `_` 檔裡的 `tenants:` 沒有人讀。config-diff 不自己判斷，而是讀 `da-guard parse-tree` 對每個鍵輸出的 `rendered_by`（改它會影響哪一份渲染結果）。da-guard 太舊、沒有這個欄位時，結束碼 2。值也以 parse-tree 讀出的結果比較，所以只改註解、縮排、引號或鍵的順序不算變更。

範例一：在根目錄加一個 `_platform.yaml`，內容是 `defaults: {cpu: 1}`（它不是預設檔，exporter 不讀它的 `defaults`）。結束碼 1，報告列出：

```text
**:warning: Not read where it is written** (1)

- `_platform.yaml` `defaults` (added)
  - no render reads this key where it is written
```

範例二：同一個檔改成只有 `tenants: {}`（這裡有人讀，但空的區塊不改變任何渲染結果）。結束碼 0，報告列出：

```text
**Changed, no effect on the renders that read it** (1)

- `_platform.yaml` `tenants` (added)
  - read here by the renders that show it in full, which show no difference: the change has no effect on them
```

**base 側有這一版拒收的設定。** 例如 base 側還寫著已移除的欄位，PR 把它改成新寫法。兩側都用這一版渲染，舊寫法等於沒寫，報告會說宣告從「沒有」變成「有」；但線上較舊的 exporter 可能一直在讀舊寫法。所以 config-diff 另以 `da-guard key-verdict` 檢查 base 側，把會讓 `validate-config` 拒收整棵樹的設定列在「Base Side Settings This Version Refuses」段，附上受影響的租戶。這一段只是點名，不影響結束碼；`key-verdict` 沒有交出結果時是工具失敗，結束碼 2。PR 側不列，因為 `validate-config` 會直接擋下。

### 4. 結束碼與報告

- **0**：沒有變更，或只有上一節不影響結束碼的項目。
- **1**：有變更，或有東西沒比對到。
- **2**：沒算出結果，不會假裝成「沒有變更」。

渲染失敗時的原則：**PR 側失敗、或工具失敗，結束碼 2；base 側的設定壞了、或第一次匯入還沒有設定，結束碼 1。** main 上的設定已經壞了時，修好它的 PR 不該被擋。

| 情況 | 結束碼 | 報告 |
|---|---|---|
| PR 側某個面向渲染失敗（不論 base 側如何） | 2 | 該面向寫「not computed」，其他面向照常比較 |
| PR 側沒有 conf.d，或裡面沒有設定檔 | 2 | 不輸出報告，stderr 點名 `--new-dir` |
| base 側的設定壞了 | 1 | 該面向**整個**列為「not compared」並寫出原因；還渲染得出的部分也不拿來比 |
| base 側沒有 conf.d，或裡面沒有設定檔（第一次匯入） | 1 | 把 base 當成空的，所有租戶都算新增 |
| 任一側的目錄存在但讀不到（例如 symlink 迴圈） | 2 | 不輸出報告，stderr 點名路徑；不當成第一次匯入 |
| 工具失敗（不論哪一側） | 2 | 寫「not computed」 |

只有三種情況算「設定壞了」：served-values 回 3（有檔案解不開或讀不到）；served-values 認得參數卻回 2（例如同一個租戶在兩個檔重複宣告）；路由產生器拒收這棵樹。其他一律當成工具失敗（判不清就擋），例如找不到 da-guard、輸出格式不對、逾時、程式崩潰。

報告依「同一個變更」分組：一筆變更列出受影響的租戶數與前 5 個租戶名，其餘寫成「(+N more)」，所以一個影響上千個租戶的變更也只占一筆。`--format json` 同樣一個變更一筆，帶完整的租戶清單。

### 5. served-values 補上 state filter 的 severity

state filter 是平台宣告的狀態類告警開關（例如容器陷入 CrashLoopBackOff、租戶維護中），不比較數值。served-values 每個租戶有一個與 `values` 同層的欄位 `state_filters`，記錄每個開啟中的 state filter 的 severity，與 exporter 的 `/metrics` 送出的 `user_state_filter{tenant,filter,severity}` 一一對應；關閉的 filter 不列。

輸出頂層帶 `schema`，目前的值與各版差異寫在 `served_values.go` 的 `servedValuesSchema`；改了讀取端依賴的形狀就換一個值，Python 讀取端遇到不是自己認得的那個值就拒收。

不改 `values` 裡 `_state_<filter>` 的型別（仍是 true／false）：有讀取端以「等於 true」判斷維護模式，改型別會讓它悄悄失效。也不放進既有的 `severities` 欄位：讀取端把那個欄位的鍵當成「有輸出的閾值鍵」清單。

### 6. 上線方式

1. 先在平台 repo 的 CI 以**只留言、不擋 merge** 的方式運作（`.github/workflows/config-diff-advisory.yml`）：範例 conf.d 或這個工作用到的程式變更時觸發，base 側取自 merge base，結束碼 2 只發警告。目前在這一步。
2. 改為必要檢查的條件（全部成立）：至少 20 個觸發的 PR 或 6 週（取較晚者），期間誤報 0、漏報 0，1000 個租戶的樹在 5 分鐘內比較完。記錄方式寫在該 workflow 的檔頭。
3. 客戶端：`da-tools init` 產生的 CI 會呼叫 `config-diff`，換上帶這個行為的 da-tools 映像就自動改用。

## 背景

`da-tools config-diff` 是 PR review 用的「這個變更影響誰」報告。只比對每個租戶檔自己寫的值，看不到 `_` 開頭的平台檔與子目錄裡的檔。可是平台層的變更恰好影響面最大：改一個預設的告警接收端，所有沒有自己設定路由的租戶都會跟著變。

以每個租戶合併後的設定為基礎也不夠。依 [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.md)，合併結果含 `defaults:` 裡的值，但不含與 `defaults:` 同層的鍵，`_routing_defaults` 就是其中之一，所以上面範例的 `group_wait` 變更它看不到。

兩支渲染程式也各看得到不同的東西，任何一支單獨都不夠：`_routing_defaults` 與 `_routing_enforced`（平台強制的額外通道）的變更只有路由產生器看得到，`defaults:` 裡的閾值與 `state_filters` 的 severity 只有 served-values 看得到。

## 後果與已知限制

- **一律需要三支 binary**：da-guard，以及路由產生器用來讀回輸出的 da-read 與 da-crdecode。da-tools 映像內建；在 repo 裡直接跑要先 `make da-guard-build da-read-build da-crdecode-build`。
- **比只讀 YAML 慢**：1000 個租戶的樹改一個 `group_wait`，在同時有其他工作的 4 核機器上量到約半分鐘。
- **exporter 不送出的鍵**（例如 `_log_projection`）：變更仍會列出，但沒有一份渲染結果能說出它對告警行為的效果。
- **matcher 完全相同的兄弟節點**只能依出現順序對應；順序改變時，可能報成一刪一增。
- **放寬或刪除 `domain_policies`、`_policies` 的規則不會被擋**：它們只列為提示，不影響結束碼；`severity: warning` 的 `_policies` 規則被違反時，CI 也不會失敗。
- **閾值 profile 裡寫的路由層鍵**（`_routing`、`_severity_dedup` 等）沒有讀取端套用，報告把這種變更列為沒有效果；原因見 [`routing_in_unread_location`](../cli-reference.md#guard)。
- **PR 同時改了渲染程式時，看不到渲染程式本身的效果。** 平台 CI 兩側都用 PR 這一版的工具渲染，所以報告只回答「這一版下，設定的改動做了什麼」。da-guard 解讀的改變，只有落在它的自我檢查（`da-guard self-check`）或 `tests/golden/golden.json` 的小型測試樹上才看得到；範例 conf.d 的渲染輸出沒有完整快照，只有載體測試與上面兩個範例這類個別斷言。補上快照的觸發條件，是記錄到一則這類漏報：渲染程式的變更改了範例 conf.d 的閾值或路由，而各處都沒有顯示。試行期的誤報與漏報也以「同一版工具下的設定差異」為判準。

## 考慮過的替代方案

| 做法 | 否決理由 |
|---|---|
| 把 `defaults:` 以外的鍵併進合併後設定與 `merged_hash`（每個租戶合併後設定的雜湊值） | `merged_hash` 決定一次變更記成影響了哪些租戶；放進 `_routing_defaults` 這類 exporter 不用的鍵，每次平台改路由都會把所有租戶記成受影響，既存的雜湊也全部失效（[ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md)〈考慮過的替代方案〉的 D） |
| 另開新工具比較平台層，保留 config-diff 自己比對 YAML | reviewer 會同時看到兩份報告，對同一件事可能說法相反；客戶端還要另外接一個 CI 步驟 |
| 保留 config-diff 自己讀 YAML，再加一段平台層比較 | 會出現第三種讀法，違反 ADR-203 |
| 用 amtool（Alertmanager 的命令列工具）拿每個租戶的 label 去問「告警會送到哪」 | 只改 `group_wait` 時答案相同，看不出差異；依 alertname 或正規表示式分流的路由，沒帶到那個值就看不到 |
| 比較產生器自己的輸出格式，或一份另外整理的設定 JSON | 產生器的輸出格式是它自己的；Alertmanager 的設定格式由上游定義，比較穩定。ADR-203 也決定不輸出整理好的設定 JSON |
| 把 `_state_<filter>` 改成帶 severity 的物件，或放進 `severities` | 會讓現有讀取端悄悄失效（見決定 5） |
| base 側有這一版拒收的設定時，整個不比 | 會藏掉這一版下真實的差異；base 側任何一個租戶有一個錯，所有 PR 的報告都會整份消失 |
| 起一個 exporter 去抓 `/metrics` | CI 要起容器，成本高；served-values 是同一套解析程式的離線版本 |

## 相關

- [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.md)：conf.d 的目錄繼承與合併
- [ADR-203](./203-conf-d-is-parsed-once.md)：YAML 只由 Go 解析；路由與 domain policy 只由產生器判
- 實作位置：`scripts/tools/ops/config_diff.py`（報告與載體表）、`scripts/tools/ops/_render_diff.py`（渲染與比較）、`components/threshold-exporter/app/cmd/da-guard/served_values.go`
- [#1516](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1516)：試行階段記錄誤報與漏報的地方
