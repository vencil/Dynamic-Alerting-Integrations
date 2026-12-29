---
title: "ADR-205: 沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告"
tags: [adr, conf.d, validation, da-guard, routing, schema]
audience: [platform-engineers, sre, contributors]
lang: zh
id: ADR-205
tracking_kind: adr
status: accepted
domain: platform
created_at: 2026-10-16
updated_at: 2026-12-25
---

# ADR-205: 沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告

> **Language / 語言：** **中文 (Current)** | [English](./205-keys-no-reader-reads-are-judged-by-measurement.en.md)

## 狀態

**Accepted**（2026-10-16）

## 決策摘要

**租戶設定裡的一個鍵有沒有用，看讀取端實際有沒有讀它，不從鍵名猜；一天中沒有任何讀取端讀的鍵是 error，會被擋下。** 讀取端是會讀租戶設定的程式：exporter（把閾值變成 Prometheus 指標）、路由產生器（產生 Alertmanager 設定）、自訂告警編譯器等。

## 名詞

- **保留鍵**：`_` 開頭、由平台定義意義的鍵，例如 `_silent_mode`、`_routing`。其他是**閾值鍵**；`X_critical` 是閾值 `X` 的 critical 等級門檻。
- **維度鍵**：只對某個 label 值生效的閾值，寫成 `metric{label="value"}`；大括號前的部分叫 base。
- **profile**：平台定義的一組共用設定，租戶用 `_profile: <名稱>` 套用。
- **根平台檔**：conf.d（租戶設定目錄）根目錄下 `_` 開頭的檔，例如所有租戶繼承的 `_defaults.yaml`。

## 背景

租戶設定裡拼錯的鍵，若沒有人報，就是默默失效：租戶以為門檻是 70，生效的是預設值；以為關掉的告警照樣響。這種錯不能靠鍵名規則擋，因為一個鍵有沒有用取決於讀取端怎麼讀：維度鍵看 label 有沒有宣告，同一個保留鍵在租戶檔有人讀、在 profile 可能沒有。各處各寫一份規則，擋得嚴會誤擋有效的鍵，擋得鬆就漏掉錯字，而且每改一個讀取端都要記得改其他幾份。

## 決策

1. **判決以實測為準。** exporter 讀了什麼，看它實際送出的值；其他讀取端讀什麼，看登錄表的宣告（§1）。
2. **保留鍵只有一份登錄表。** 每個 `_` 開頭的鍵由誰讀、可以寫在哪一層，寫在一份 JSON；各語言的常數與 schema 由它產生，並以測試對照各讀取端的實際輸出（§2、§3）。
3. **判決只算一次。** `da-guard key-verdict` 計算，CI、路由產生器與 tenant-api 都讀同一份結果，不各自判鍵名（§4–§7、§11）。
4. **`disable` 關掉整族，沒關到東西要報。** 使用者另有 `explain-keys` 可以自己檢查與測試（§8、§9）。

### 範例

根 `_defaults.yaml` 的 `defaults:` 宣告 `mysql_connection_usage_percent: 80`、`mysql_slave_lag: 30`、`redis_memory: 70`，租戶檔寫：

```yaml {.confd .expect-invalid}
# db-a.yaml
tenants:
  db-a:
    mysql_conections: "70"
    mysql_slave_lagg: disable
    _routng: disable
    redis_memory: disable
    redis_memory_critical: "90"
    _namespaces: [prod-ns]
```

`da-guard key-verdict --config-dir conf.d` 的判決：

| 鍵 | 判決 | 等級與原因 | 意思 |
|---|---|---|---|
| `mysql_conections` | `unread` | error，`no_row` | 拼錯；實際生效的是預設的 80 |
| `mysql_slave_lagg` | `unread` | warning，`disable_noop` | 拼錯；`mysql_slave_lag` 照樣以 30 送出 |
| `_routng` | `unread` | error，`unregistered` | 登錄表沒有這個 `_` 鍵 |
| `redis_memory` | `read` | — | `disable` 有作用 |
| `redis_memory_critical` | `read` | warning，`base_disabled` | 跟著 `redis_memory` 一起關掉，不送出 |
| `_namespaces` | `unread` | error，`retired` | 已退役；附的提示說刪掉它 |

這棵樹的完整輸出由測試逐位元組釘住：`components/threshold-exporter/app/cmd/da-guard/testdata/key_verdict/adr-example.json`。

### 1. 判決以實測為準

| 讀取端 | 怎麼知道它讀了這個鍵 |
|---|---|
| exporter | 用 exporter 自己的程式算出它送出的值：鍵有送出，或改變了送出的值（包括 `disable` 讓一列不送出），就是讀了 |
| 路由產生器、自訂告警編譯器、租戶日誌投影 | 登錄表宣告它在這一層讀這個鍵；宣告由 §3 的探針對照實際輸出 |
| Policy-as-Code | 登錄表宣告的 `_policies`，加上規則以 `target` 指名的任何鍵 |

**判全天，不判某一刻。** 每個租戶的一天（UTC）依它自己排程的切點分段，逐段實測再合起來：任一段有讀取端讀就是 `read`，整天都沒有才是 `unread`。只有 `expires:` 是否已過依執行的時間點（`--at`，預設現在）；在一天中的幾點跑不改變結果。只看一個時刻的話，時窗不含那一刻的錯誤永遠報不出來。

- 各段沒被讀的原因不同時，取最接近被讀的那個；`disabled` 排最後，所以只有每一段都因 `disable` 而沒被讀，才算「只因 `disable` 而未讀」。
- 某一段 `/metrics` 收集失敗（兩個鍵送出同一條 series）時，照收集前已產生的列判，兩個鍵都算被讀；這件事本身另外報成 `series_collision`（§10）。
- **判決不判閾值的值。** `abc` 或 `NaN` 是 exporter 讀了才拒收，所以鍵是 `read`；值由主檢查的 `value_not_served` 判。
- 值也照同一原則判：exporter 讀的值由 exporter 自己的解析程式判，產生器讀的值由產生器判，不另寫第二份規則。

### 2. 保留鍵登錄表

`components/threshold-exporter/app/pkg/config/reserved_keys.json` 是頂層 `_` 鍵的唯一清單。每個鍵記：

- 哪個讀取端在哪一層讀它。層有五種：租戶檔、根平台檔的 `tenants:`、profile、子目錄 `_defaults.yaml` 的 `defaults:`、根平台檔的頂層。例如 `_severity_dedup` 只在前兩層有人讀，寫在 profile 是 `unread`。
- 值的形狀（純量、對映、清單），以及由哪個讀取函式判值（`check`）。
- tenant-api 的批次操作能不能移除它。決定租戶範圍的鍵（`_metadata`，以及能帶入 `_metadata` 的 `_profile`）不可移除；退役的鍵一律可移除，否則它會擋住該租戶其他的寫入，批次卻拿不掉它。
- 退役的鍵另列，附給使用者的提示。

Python 與 Go 的常數、兩份 JSON schema 的 `_` 鍵都由它產生，CI 重新產生後比對。執行時沒有程式讀這份 JSON。新增或退役一個鍵的步驟見 [schemas README](../schemas/README.md)。

**登錄表沒有的 `_` 鍵沒有讀取端讀，任何 `_` 鍵也都不產生閾值列**，根 `defaults:` 寫了也一樣：根寫 `_myth: 5`、租戶寫 `_myth: "7"`，什麼都不送出，判為 `unread`（`unregistered`）。

登錄表不記子鍵，也不記值接受哪些字，那些以讀取它的程式為準：`_routing` 的子鍵看路由產生器，`_metadata` 的欄位看 Go 的 `TenantMetadata`，`_custom_alerts` 的欄位看 recipe 契約檔（[ADR-105](./105-custom-alert-engine.md) §9）。

**值的檢查留在 Go，不屬於判決。** 判決只答「有沒有人讀」。鍵是 `read` 但值不對的，例如 `_profile` 指向不存在的 profile、`expires:` 不是 RFC 3339 時間、`expires:` 寫在到期後沒有值可退回的鍵上、`version` 標籤不合格式，由 exporter 套件的 `ValidateTenantKeys` 判，tenant-api 寫入時據此擋下。

### 3. 防止登錄表與程式漂移

`tests/shared/test_reserved_key_probes.py` 是黑箱探針：對每個鍵、每一層寫一份最小設定，跑各讀取端，比較輸出。

- 登錄表說會讀，輸出必須改變：抓「登錄了，程式卻不讀」。
- 登錄表沒說會讀，輸出不得改變：抓「程式讀了，登錄表沒寫」。少寫一層，判決就會把有人讀的鍵判成沒人讀。
- 它只比輸出，讀取端改寫載入方式不必重做。Policy-as-Code 會讀部署端規則指名的鍵，登錄表列不出來，所以對它只驗它不會自己去讀鍵。

### 4. 判決與等級

判決對每個租戶的每個鍵給出來源（層與檔）、哪些讀取端讀它，以及 `read` 或 `unread`。

**`unread` 一律是 error，不論寫在租戶檔、profile、子目錄 `_defaults.yaml`、根 `defaults:` 或根平台檔的 `tenants:`。** 例外兩個：

- 只因 `disable` 沒關到東西而未讀：warning（`disable_noop`）。它不會讓錯的值生效，也可能是刻意的保險寫法。
- `_state_<filter>` 指向平台沒宣告的 filter：notice（§7）。

原因碼指出缺陷：`no_row`（沒有列，多半是拼錯）、`unregistered`、`retired`（附替代做法；閾值登錄表 `retired_keys:` 列的閾值鍵也是，即使 exporter 仍為它送出值）、`dimension_undeclared`（§11）等。各閘門擋不擋只在判決裡定一次：finding 帶 `blocks`，等級是 error 時為 true。同一個平台檔的錯字只報一次，並列出受影響的租戶。完整欄位與結束碼看 `da-guard key-verdict -h`。

**profile 裡的鍵報在 profile 檔上。** `_` 鍵直接依登錄表的 profile 層判，有沒有租戶綁定都一樣。閾值鍵經綁定它的租戶實測；沒有租戶綁定的 profile 上的閾值鍵**不判**，每個鍵報一筆 `profile_not_judged` notice，把「沒判」與「判了沒事」分開。例：根沒有宣告 `redis_evicted_keys`，profile `gold` 寫了它、租戶 `t1` 綁 `gold`，得到一筆 error，報在 profile 檔並列出 `t1`；沒有租戶綁的 profile `silver` 寫錯字 `redis_evictd`，得到的是 `profile_not_judged`。

### 5. 計算放在哪

由 `da-guard key-verdict` 計算。validate-config、產生器 `--validate`、`explain-keys` 與 tenant-api 的產生器容器（[ADR-203](./203-conf-d-is-parsed-once.md) §3）都讀它的輸出，不自己判。Policy-as-Code 拒收的規則從來不執行，所以這些呼叫端先驗規則，拒收的樹不判；`da-guard write` 不經這一步，無效的規則仍會讓它點名的鍵算有人讀。

**tenant-api 的寫入**：

- 產生器放行之後，容器在同一次判定裡接著判，共用同一個期限，也不因有寫入在排隊而讓位。只判被寫的檔在寫入前後宣告的租戶（`--tenant`），平台檔照常整份讀。
- 被寫的檔裡、屬於寫入對象租戶、`blocks` 為 true 的 finding 讓寫入不收（400），檔案裡原本就有的沒人讀的鍵也算（值的問題另依 §12）。會擋的 finding 全部送回，不截斷；其餘的放進回應的 `warnings`，並依呼叫者看得到哪些租戶決定顯示多少。
- **判決沒完成，寫入就不收，沒有降級路徑。** 期限到了可重試；記憶體用完、da-guard 判不了這棵樹不可重試；da-guard 沒跑成是容器不可用（503）。照收會讓拼錯的鍵進 repo；退回另一份鍵名檢查等於永久保留第二份判斷。
- 寫到 defaults 檔或帶 `profiles:` 的根平台檔時不判，同樣算沒完成：這種檔影響它沒列名的租戶，要由整棵樹的判決看。
- 預覽（`POST /tenants/{id}/validate`，direct 模式）走同一套判定，但同時只判一筆、不排隊，不把寫入擠出佇列。

回應碼的意義與處理方式見 [Tenant API：收到錯誤時](../api/tenant-api-hardening.md#收到錯誤時)；容器的狀態、metric 與支援規模見 [generator-service](../cli-reference.md#generator-service)。

鍵名不需要產生器就判得出來，但有些值只有產生器能判（例如 `_routing_profile` 指向的 profile 存不存在）。樹上有這種內容時，單獨執行 da-guard 回結束碼 4（未判定），見 [ADR-203](./203-conf-d-is-parsed-once.md) §9。

### 6. 平台側的問題不算在租戶頭上

等級只描述缺陷；一筆寫入擋不擋，看 finding 所在的檔。

| 閘門 | 擋什麼 |
|---|---|
| tenant-api | 被寫的檔裡、屬於寫入對象租戶的 `unread` error，包括原本就有的。平台檔或 profile 上的 error 不擋租戶自己的寫入，`series_collision` 除外（§12） |
| `da-guard write`（工具改 conf.d 的入口） | 只擋這次寫入讓被寫的檔**新**出現的 error；`series_collision` 不看檔，只看這個租戶是不是**新**撞上 |
| 整棵樹的 CI（validate-config、產生器 `--validate`） | 任何 error，或判決沒有給出 |

兩個寫入閘門的差別是刻意的：tenant-api 改的是租戶自己的檔，要它先修好；`da-guard write` 常一次改多個平台檔，擋既有的 error 會讓無關的修改都過不了。「新」的比對單位：鍵寫在租戶自己那一筆時看「租戶＋鍵」，所以把租戶搬到別的檔不算新；其他看「檔案＋鍵」，所以解除綁定 profile 不算新。

### 7. 沒讀到根平台檔的樹

沒有「無從判斷」這種結果，每個鍵都是 `read` 或 `unread`：

- **沒有任何根平台檔**（例如只檢出單一團隊目錄）：照常判。平台閾值內建在讀取端（[ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.md) §11），所以內建表裡的鍵是 `read`，表裡沒有、也沒有任何一層宣告的是 `unread`。後者可能是根檔宣告的，要驗就驗組好的整棵樹。
- **根 `_defaults.yaml` 在但讀不了**（語法錯）：內建層撤掉，租戶寫的 `pg_connections: "70"` 也判為 `unread`；照樣輸出判決，結束碼 3 點名那個檔。
- **exporter 整棵拒收的樹**（同一租戶宣告在兩個檔）：沒有判決，結束碼 2。

判決不區分「租戶拼錯」與「平台漏宣告」，兩者得到同一個原因。例外是 `_state_<filter>` 指向未宣告的 filter：缺的一定是平台的宣告，所以報成掛在平台檔的 notice。

### 8. `disable` 關掉什麼、有沒有作用

**閾值鍵寫 `disable`，關掉一整族**：`X`、`X_critical` 與維度鍵 `X{…}`，不論同族鍵寫在哪一層。寫在排程時窗裡的只關那段時間；過了 `expires:`、退回預設值時，同族也回來。根 `defaults:` 寫的 `disable` 規則較嚴，見 [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.md) §11。

| 想要的結果 | 寫法 |
|---|---|
| 整個告警都不要 | `X: disable` |
| 只留 critical | `X: "90:critical"`，並刪掉 `X_critical`；兩者並存會送出同一條 series，整份 `/metrics` 失敗 |
| 只停 critical | `X_critical: disable` |

被連帶關掉的同族鍵算有讀，因為 exporter 讀了才決定不送。它寫在租戶自己檔裡時報 `disable_cascade` warning，提醒作者那一行沒有作用；繼承來的不報，關掉它正是 `disable` 要的。

**有沒有作用以重算判定**：拿掉這個 `disable`，用 exporter 的程式把整天再算一次，比較送出的列。沒有差別是 `noop`，有差別是 `effective`。常見的 noop 是鍵拼錯。重算的輪數是單一租戶最多有幾個 `disable`，與租戶數無關；寫入檢查只重算被寫的租戶。整棵樹的檢查都會報 noop；這次變更**新引入**的另外出現在 config-diff 的 PR 留言（[ADR-204](./204-config-diff-compares-rendered-output.md)），那是 reviewer 實際會看的地方。

### 9. 讓使用者自己檢查

工具判得出鍵有沒有人讀，判不出值是不是你要的。`da-tools explain-keys` 對每個租戶逐鍵列出來源、讀取端、判決、`disable` 的作用與寫下的值；`--assert <檔案>` 拿輸出與預期結果比對，不同就回非 0，可以放進自己的 CI。這與 `amtool config routes test`、`promtool test rules` 的用法相同。結果不隨一天中的幾點改變。用法見 [explain-keys](../cli-reference.md#explain-keys)。

### 10. 其他一併處理的情況

| 情況 | 種類 | 等級 |
|---|---|---|
| 保留鍵的值，它的讀取端讀不懂（`_silent_mode: purple`、`_metadata` 有不認得的欄位、`_profile` 指向不存在的 profile） | `value_unread` | 租戶檔 error；平台檔的 `tenants:` 與 profile 是 notice |
| `_expected_exporters` 讀不懂，或 `_metadata` 還寫著已移除的 `db_type` | `value_unread` | 每一層都是 error：否則整批租戶會無聲地失去「exporter 不見了」的告警 |
| 保留鍵寫成排程：讀取端只讀 `default`，時窗與到期時間不生效（例外：`_routing_profile` 只收字串，寫成排程時路由產生器拒收整棵樹） | `schedule_unread` | 同第一列 |
| 閾值的排程裡，一天中沒有任何一分鐘會送出的條目 | `dead_entry` | error |
| 同一租戶的兩個鍵送出同一條 series（`container_cpu: "90:critical"` 與 `container_cpu_critical` 並存），一天中任一時段都算 | `series_collision` | 每一層都是 error：exporter 的 `/metrics` 會對所有租戶回 500 |
| 子目錄 `_defaults.yaml` 寫了 exporter 不從那裡讀的保留鍵 | `unread`（`subtree_default_reserved_key`） | error |
| 送出了，但出貨的告警規則都不比較 | validate-config 的 `no_alert` 列 | 只建議，不擋：客戶自己的規則可能在讀 |

**值在寫它的檔與層判，不在合併後判。** 在合併後判，profile 的一個錯字會算到每個選用它的租戶頭上，擋下它們無關的寫入，而它們修不了。例：profile `gold`（寫在根 `_defaults.yaml`）有 `_silent_mode: purple`，租戶 `ta`、`tb` 選用它，結果只有一筆掛在 `_defaults.yaml` 的 notice，列出 `ta`、`tb`。原因文字不帶作者寫的值。各列的細節見 [validate-config](../cli-reference.md#validate-config)。

### 11. 各讀取端的行為

**「有沒有人讀」只由共用判決判**，其他地方不再判：

- `GET /tenants/{id}` 不回報「這個鍵有沒有人讀」：即時判要佔產生器的佇列，而只有讀權限的人也能觸發。要看用 `explain-keys` 或 CI；寫入時由判決擋。
- exporter 載入時把自己沒讀的鍵記一行 log（`config keys no row of this exporter reads`），不帶嚴重度。沒有跑 CI 的部署仍有這個訊號。
- 產生器、validate-config 與 tenant-api 都沒有自己的鍵名規則。JSON schema 與 portal 的 Config Lint 會指出不認得的 `_` 鍵，用的是登錄表產生的同一份清單。`version` 標籤與舊拼法這兩項檢查由 Go 判一次，經 `key_checks` 交給 CI 工具印出。

**維度鍵只有在它送出的每個 label 都在根 `_defaults.yaml` 的 `dimensions:` 為該 base 宣告時，才會送出**，不論寫在哪一層。出貨的規則包大多以 `max by(tenant)` 合成門檻，沒被保留的 label 會併進同一個租戶門檻，寫了也不會依維度生效；所以由平台宣告哪些 label 真的有規則在讀。出貨的宣告由閾值登錄表產生；自訂規則依別的 label 讀時，平台自己加上。

```yaml
# 根 _defaults.yaml 寫 dimensions: {container_cpu: [version]}，租戶檔寫：
tenants:
  t-a:
    container_cpu{version="v2"}: "60"            # 送出
    container_cpu{version="v4"}: "90:critical"   # 送出，severity=critical
    container_cpu{pod="a"}: "70"                 # 不送出：dimension_undeclared
    container_cpu{version=~"v3.*"}: "95"         # 不送出：regex 送出的 label 是 version_re，沒宣告
    container_cpu_critical{version="v3"}: "90"   # 不送出：_critical 是等級的名字，不能當 base
```

### 12. 磁碟上既有的錯值

寫入檢查新增一條值的規則時，檔案裡可能早有不符的值；照樣擋，租戶改任何別的鍵都會失敗。所以**這次寫入沒有改到的錯值只報 notice，新寫的或改過的才擋**。這與 Kubernetes 的 CRD validation ratcheting（KEP-4008：更新物件時，新規則只驗這次改到的欄位）是同一個做法。

- **保留鍵的值與閾值，「沒改」以讀取端解析的結果比，不比文字**：引號、鍵序、註解不同，或讀取端本來就不分的大小寫，都算沒改。寫在保留鍵上的排程、死條目與不合法的時窗則照寫下的內容比，挪動時窗或改值的大小寫都算改過。
- 適用於讀取端讀不懂的保留鍵值與閾值、寫在保留鍵上的排程、死條目。`_profile` 指向不存在的 profile、`expires:` 格式錯、`NaN` 與無限大的閾值不適用，原本就在檔案裡，PUT 也擋。
- 沒有可比的基準（新檔、舊檔讀不了）時一律擋。一個檔有多個租戶時，每個租戶都適用。
- 上述幾種在 tenant-api 由寫入檢查照這條規則擋；判決看不出值有沒有改過，它報的 `value_unread`、`schedule_unread`、`dead_entry` 在這裡只當提示。`series_collision` 不適用這條規則：撞在一起的鍵即使原本就在檔案裡，或兩個都是從 profile 繼承來的，寫入那個租戶都會被擋，因為所有租戶的告警都已經停了，或在寫入後會停；寫入後這個租戶不再有撞在一起的鍵就照過。整棵樹的 CI 照判決擋，不分新舊。

例：exporter 不認得 `_silent_mode: purple`，什麼都不靜音。檔案裡沒有它時，PUT 寫入它是 400；已經有它時，只改別的鍵的 PUT 或批次 patch 照寫、附 notice；把它改成 `orange` 又是 400。

產生器的 finding 不放寬：它擋的問題有些會讓整棵 conf.d 產不出設定，而 `_silent_mode` 的錯值只是不靜音，告警照常送出。

## 後果與已知限制

- **判決壞了，tenant-api 就不收寫入。** 產生器容器本來就是寫入的必要條件，判決增加的是工作量，不是新的依賴。工作量隨租戶數與排程數成長。
- **沒有租戶綁的 profile 上的錯鍵進得了線上。** 等到有租戶綁定，只有整棵樹的 CI 擋得到；綁定那筆寫入只改租戶檔，不會被擋。
- **平台檔的改動讓既有的鍵變成沒人讀，寫入閘門擋不到。** 例如根檔拿掉一個宣告，error 掛在寫那個鍵的檔，不是被改的根檔。由整棵樹的 CI 報出。
- **沒經過 CI 就進了 exporter 所讀 ConfigMap 的樹，沒有人判。** 叢集裡沒有定期檢查：設定切片建立後不變，重複判同一份只會得到同樣的結果；唯一會隨時間改變的是 `expires:`，`validate-config` 在 CI 就連到期之後一起判（最近 100 個到期時刻，超過會寫明從哪一刻起沒判）。跳過 CI 的緊急修改要自己先跑一次 `validate-config`，之後補開的 PR 也會再判。tenant-api 的 direct 寫入只留在它的 pod 裡，也沒有人判。
- **拼錯的鍵寫成 `disable` 時寫入照收**，只附 warning（§4）。
- **`disable` 連帶之後，沒有「整個關掉、只對某個維度告警」的寫法**：`X: disable` 會連 `X{db="a"}: 5` 一起關掉。要這個效果，得把 `X` 設成不會觸發的值。
- **平台 `tenants:` 下的鍵被租戶檔同名鍵蓋掉時，平台那份不另報**：判決只判租戶那份。
- **schema 比讀取端窄。** exporter 讀 `_silent_mode` 不分大小寫，也收沒加引號的 `false`，schema 的列舉表達不了。編輯器標錯的值不一定是錯的，以讀取端為準。
- **tenant-api 放過的錯值會一直留著**，直到有人改那個鍵（§12）。

## 考慮過的替代方案

- **在判定工具裡放一份「產生器讀哪些鍵」的表**：表與它描述的程式分屬兩處，測試又只檢查表上有的鍵，程式多讀一個鍵不會有人發現。登錄表是所有讀取端共用的宣告，而且探針兩個方向都比對（§3）。
- **各讀取端在執行時回報自己讀了哪些鍵**：Python 的資料一經複製就失去追蹤，Go 的 map 讀取無法攔截，得在每個解析階段逐一埋點。改用黑箱探針。
- **讓 JSON schema 當登錄表**：Go 端沒有 JSON Schema 函式庫，得新增依賴或手抄一份；schema 本來是被程式碼釘住的一方，由它驅動程式會把方向倒過來。
- **逐一模擬租戶來判沒人綁的 profile**：模擬與真實載入在多處不同（別名、跨檔合併、policy），要先證明等價。Helm 只驗渲染到的 template，也是用到才驗。
- **平台側沒人讀的鍵只給 notice**：寫錯的 profile 永遠不會讓任何閘門變紅。不擋無關租戶這件事由檔案範圍保證（§6），不必靠低等級。
- **租戶自己寫的同族鍵不隨 `disable` 關掉，只關繼承來的**：exporter 算閾值時分不出同族鍵來自哪一層；要分得出來得逐鍵記來源，會拖慢載入。kube-prometheus-stack 的 `defaultRules.disabled.<告警名>` 也是以告警為單位整組關。
- **以規則而不是重算判斷 `disable` 有沒有作用**：exporter 有五個地方讀 `disable`，另寫一份規則會漂移。

## 實作位置

- 登錄表與維度宣告：`components/threshold-exporter/app/pkg/config/` 的 `reserved_keys.json`、`reserved_values.go`、`dimensions.go`；常數由 `scripts/tools/dx/sync_schema.py` 產生。
- 判決：同一個 app 的 `pkg/keyverdict`（擋不擋與「新」的比對在 `blocks.go`）；`cmd/da-guard/key_verdict.go` 讀樹並輸出，`key_verdict_day.go` 分段判全天，`served_disable.go` 重算 `disable`。Python 經 `scripts/tools/_lib_key_verdict.py` 讀。
- 既有錯值的比對：`components/tenant-api/internal/gitops/value_ratchet.go`。

## 相關

- [ADR-201](./201-conf-d-defaults-are-inherited-level-by-level.md)：預設值的繼承與內建層
- [ADR-203](./203-conf-d-is-parsed-once.md)：YAML 只由 Go 解析，路由語意只由產生器判；tenant-api 寫入的流程
- [ADR-204](./204-config-diff-compares-rendered-output.md)：config-diff 比較渲染結果
