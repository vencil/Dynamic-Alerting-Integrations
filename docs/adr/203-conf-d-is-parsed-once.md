---
title: "ADR-203: conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判"
tags: [adr, config, routing, domain-policy, tenant-api, security]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
lang: zh
id: ADR-203
tracking_kind: adr
status: accepted
domain: platform
created_at: 2026-10-09
updated_at: 2026-12-25
---

# ADR-203: conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判

> **Language / 語言：** **中文 (Current)** | [English](./203-conf-d-is-parsed-once.en.md)

## 狀態

**Accepted**（2026-10-09）

## 決策摘要

**同一份 conf.d（租戶設定目錄）只由一個 YAML 解析器讀：Go 的 yaml.v3。** 其他程式要知道檔裡寫了什麼，讀 Go 輸出的 JSON，不自己解析。語意也各只有一個實作：路由、domain policy、租戶清單由路由產生器（Python）判，閾值與 exporter 實際送出的值由 exporter（Go）判。

## 背景

同一份 conf.d 曾被兩個 YAML 解析器各讀一次：Go 端（exporter、tenant-api、da-guard）用 yaml.v3，Python 端（路由產生器與各工具）用 PyYAML。兩者對同一份檔常讀出不同結果：

| 寫法 | PyYAML | yaml.v3 |
|---|---|---|
| 以 `!!merge` 標記的鍵（`!!merge q: {receiver: …}`） | 合併進外層 | 普通的鍵 `q` |
| `send_resolved: yes`、`on`、`off` | 布林 | 字串 |
| `a: "x\/y"`（引號字串裡的 `\/`） | `x/y` | 整份讀不了 |
| `a:` 後面接 TAB 再接值（`a:<TAB>"v"`） | 整份讀不了 | 正常讀出 |
| 一個檔裡有多份文件 | `safe_load` 整份讀不了 | 只讀第一份，其餘靜默忽略 |

第一列的後果最重：租戶在 `_routing` 裡這樣寫 receiver 時，產生器看到被 domain policy 禁止的 receiver 而報錯，Go 端看不到、判定合規。同一份檔，兩個工具給出相反的結論，而放行的是 Go 這一邊。

讓兩邊對齊，就要在一邊的語言裡重寫另一邊解析器的每一條處理路徑。每補一條，旁邊就露出另一條；用隨機輸入同時餵兩邊比對，找得到落差，但證明不了兩邊相等。只把語意收斂到產生器也不夠：語法層的落差照樣存在。連 Go 端自己都可能有不只一個判定：exporter 若以 yaml.v3 直接解碼，會照讀多份文件、`!!binary`、檔案中段的 BOM 這類 共用解析套件（本決策讓 Go 端都先經過它；`da-guard parse-tree` 是它的命令列入口）判為讀不了的寫法。

問題的根源是「兩個解析器各讀一次，又要求結果一模一樣」。唯一不需要證明兩邊相等的做法，是只留一個解析器。

## 決策

1. **YAML 只由 Go 解析。** `da-guard parse-tree` 把整棵 conf.d 讀成一份 JSON；Python 工具（包括路由產生器）讀這份 JSON（§2）。
2. **Go 端只有一個判定。** exporter、tenant-api、da-guard 載入 conf.d 時都先經同一個套件；它判為讀不了的檔，三者都拒收（§2）。
3. **寫 conf.d 只有一個寫者。** 改寫與新建都由 `da-guard write` 完成，Python 工具只送「要改什麼」（§2）。
4. **tenant-api 每一筆改變檔案內容的寫入都先問產生器。** tenant-api 的 pod 有一個產生器容器；寫入後的整棵樹通過產生器的 `--validate --strict` 才寫入（§3、§4）。產生器容器或部署端 policy 檔不可用時回 503，沒有放行開關（§5）。
5. **conf.d 以外的 YAML：消費者的讀取器能呼叫時以它為準，否則照 YAML 規格嚴格讀**（§12）。

範例。下面這份租戶檔，鍵 `010` 與值 `yes` 都沒加引號：

```yaml {.confd .expect-invalid}
# t010.yaml
tenants:
  010:
    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
        send_resolved: yes
      group_wait: 30s
```

`da-guard parse-tree --config-dir conf.d` 輸出的 `files`（節錄）：

```json
{"t010.yaml": {"tenants": {"010": {"_routing": {
  "group_wait": {"text": "30s", "tag": "!!str", "value": "30s"},
  "receiver": {
    "api_url": {"secret": {"key": {"text": "slack-api-url", "tag": "!!str", "value": "slack-api-url"}}},
    "send_resolved": {"text": "yes", "tag": "!!str", "value": "yes"},
    "type": {"text": "slack", "tag": "!!str", "value": "slack"}}}}}}}
```

租戶 id 是字串 `"010"`，`send_resolved` 是字串 `"yes"`（PyYAML 會讀成八進位整數 8 與布林 `True`）。產生器、exporter、tenant-api 看到的都是這一份。

### 1. 誰解析什麼

| 層次 | 唯一的實作 | 其他工具怎麼取得 |
|---|---|---|
| YAML 語法：選哪些檔、每份檔的內容、哪些檔讀不了 | Go 的 `parse-tree` 套件（yaml.v3） | Python 讀 `da-guard parse-tree` 的 JSON；exporter、tenant-api、da-guard 在程序內呼叫同一個套件 |
| conf.d 的檔名規則（哪些檔名是租戶檔、對應哪個租戶 id） | Go（一份實作） | Python 讀 `parse-tree` 的逐路徑索引 |
| 寫 conf.d：改寫既有檔、產生新檔 | Go（`da-guard write`） | Python 工具送「要改什麼」 |
| 路由（`_routing_defaults`、`routing_profiles`、租戶的 `_routing`）、domain policy、租戶清單的語意 | 路由產生器（Python） | 讀產生器輸出的 finding（它回報的每一筆問題）與產生器容器的狀態端點（§5） |
| 閾值與 exporter 實際送出的值 | exporter（Go） | 讀 `da-guard served-values`／`effective` 的 JSON |
| conf.d 以外、有其他程式在讀的 YAML | 那個消費者 | 它的讀取器能呼叫時以它的讀法取得；否則照規格嚴格讀（§12） |

### 2. 解析結果 JSON

`da-guard parse-tree` 把整棵 conf.d 讀成一份 JSON，寫明每個路徑是什麼、讀不讀得了、內容是什麼。欄位、讀不了的完整清單與各讀取者的處置見 [conf.d 讀寫規格 §2](../design/conf-d-reading-and-writing.md#2-解析結果-json)。

- **內容給原文與型別，不替讀取端猜。** 每個值帶著原文、型別與換算後的值；語意層只依這些判斷，不採用解碼進 Go 有型別欄位時的寬鬆轉換。
- **「讀不了」是一份封閉清單**，只放各讀取端可能讀出不同意思的寫法，例如一個檔裡有多份文件、同一層有重複的鍵。清單以外一律照 yaml.v3 讀。
- **Go 端的讀取者也照這份判定。** exporter 不服務讀不了的租戶檔，其他租戶不受影響；讀不了的平台檔（例如 `_defaults`）整份略過，只靠它的預設值才送出的閾值不再送出。tenant-api 拒收讀不了的寫入；它自己讀的管理設定讀不了時不當成空檔，因為空的 RBAC 是另一種授權，不是「沒有設定」。
- **寫 conf.d 檔：只有 Go 一個寫者。** Python 工具決定「要改什麼」，交給 `da-guard write`；它先判定寫入後的整棵樹，不通過就什麼都不寫；別處原本就有的問題不擋無關的寫入。

本節只涵蓋 conf.d，其他 YAML 見 §12。portal 在瀏覽器裡以 js-yaml 解析，只做預覽，不作為任何寫入或 CI 的放行依據。

### 3. 運作方式（tenant-api）

**tenant-api 的 pod 有一個產生器容器（da-tools 映像，`da-tools generator-service`），tenant-api 每次寫入前都問它。** 快取、期限、資源上限、錯誤碼與就緒條件見 [conf.d 讀寫規格 §3](../design/conf-d-reading-and-writing.md#3-運作方式tenant-api)。

- **每次判定在一個子程序裡跑。** 容器裡一個常駐程序負責取檔與快取，每次判定由它 fork（複製）出一個子程序，有記憶體與時間上限。一筆過大或惡意的寫入只會讓自己被拒，不會拖垮容器。
- **「拒收該筆」與「容器不可用」分開。** 容器回答得出這一筆的結果，就是拒收該筆（4xx），容器照常可用；若把拒收也算成容器不可用，一筆寫入就能讓之後所有寫入都回 503。
- **判定要跑的程式（da-guard、da-read、da-crdecode）沒跑成，那筆寫入就沒有結論**，回 503，不論產生器少了它得出什麼結果；這叫工具故障。因判定的記憶體上限而自己結束的不算：那筆寫入以 422 拒收，重送同一筆也不會過。容器通過內建自檢、而且沒有未清除的工具故障，才回報就緒。
- **只從 git 物件取檔，不讀工作目錄**：寫入會就地改工作目錄，可能讀到改到一半的狀態。所以 git 為必要，不支援沒有 git 的部署。

### 4. 寫入怎麼驗證

**寫入後，產生器檢查整棵樹；全部通過才寫入。** 各種寫入的流程與合併不變式見 [conf.d 讀寫規格 §4](../design/conf-d-reading-and-writing.md#4-寫入怎麼驗證)。

- **判準就是產生器自己的結果**（`--validate --strict`），所以 tenant-api 不會比它容器裡的產生器寬鬆。
- **凡是會改變檔案內容的寫入都送驗**，包括只改閾值的；不由 Go 判斷「有沒有改到路由」，否則又多一份路由判定。
- **驗的和寫的必須是同一份。** tenant-api 在寫入鎖之下核對容器驗過的內容與 commit，對不上就重驗一次，仍不一致就拒收。
- **批次全有全無**，讀者不會看到從未 commit 的內容。
- **批次 patch 的合併不得改到沒編輯的內容**：編輯以外的每個 YAML 節點，寫出來必須與原檔的節點相同（空行、對齊等排版差異不算），否則拒收。
- **PR 模式在從最新 base 切出的分支上驗。** 之後合併進主幹的結果由客戶 CI 或 merge queue 把關。

**代價**：樹上任何地方有會擋下的問題，所有經 tenant-api 的寫入都會被拒，直到修好。問題在某個 tenant-api 寫得到的租戶檔（[規格 §2](../design/conf-d-reading-and-writing.md#2-解析結果-json)）、修好它就能讓整棵樹通過時，可以經 tenant-api 修；其他情況（平台檔、多個租戶同時違規）走 git。客戶 CI 用同一版 da-tools、帶同一份部署端 policy 檔時，會讓整棵樹變紅的改動進不了主幹。

### 5. policy 檔與 policy 狀態

**部署端的 policy 檔掛進產生器容器；policy 檔不可用就拒收寫入。**

- **部署端的 policy 檔放在租戶 repo 之外**：裡面的 `allowed_domains` 限制 webhook 網址的網域，用來防 SSRF（服務被拿來替攻擊者對內網發請求），有 repo 寫入權限的人不能改掉它。
- **沒有放行開關**：部署端 policy 檔或產生器容器不可用時，會改變檔案內容的寫入一律回 503（`POLICY_UNAVAILABLE` 或 `VALIDATOR_UNAVAILABLE`，見[規格 §3](../design/conf-d-reading-and-writing.md#3-運作方式tenant-api)）。能送寫入請求的使用者可以影響容器是否可用，退回較寬鬆的判定等於讓請求方自己挑判定者。
- **不輸出整理好的設定 JSON**：沒有程式需要讀它。

設定方式、狀態端點與告警見 [conf.d 讀寫規格 §5](../design/conf-d-reading-and-writing.md#5-policy-檔與-policy-狀態)。

### 6. 版本

客戶的 CI 用哪一版 da-tools，與 tenant-api 無關，所以「和客戶 CI 完全一致」做不到。能保證的是：**tenant-api 不比它容器裡的產生器寬鬆**。da-guard 與產生器在同一個 da-tools 映像裡，版本一起決定。

兩邊版本不同時，任一邊拒收，設定都進不了 Alertmanager，不會放行違規的設定；代價是判定可能不一致。

這條不涵蓋平台預設啟用的閾值：它們的值編譯在讀取端裡（[ADR-201](201-conf-d-defaults-are-inherited-level-by-level.md) §11），檢查端（CI 的 da-guard、tenant-api）比部署中的 exporter 新時，一棵靠內建值的樹在檢查端通過，exporter 卻不送那些列。這是放行；兩邊是否對齊，看兩者內建表的摘要是否相同。

縮小版本落差的做法見 [conf.d 讀寫規格 §6](../design/conf-d-reading-and-writing.md#6-版本)。

### 7. 各步驟定下的規則

這個決策分步做完，程式碼註解以步驟編號引用每一步定下的規則（例如「§7 步驟 9」）。編號與現在仍有效的規則列在 [conf.d 讀寫規格 §7](../design/conf-d-reading-and-writing.md#7-各步驟定下的規則)。

### 8. 升級前怎麼知道影響

從以 PyYAML 讀 conf.d 的舊版升級時，凡是兩個解析器讀法不同的值都會改變，例如未加引號的 `yes` 從布林變成字串。升級前在自己的樹上做兩件事：以新版 da-guard 看哪些檔會被拒收，再以新舊兩版各渲染一次、比對結果。步驟見[漸進遷移 playbook](../scenarios/incremental-migration-playbook.md) 的「升級平台版本前的檢查」，兩項檢查各看得出什麼見 [conf.d 讀寫規格 §8](../design/conf-d-reading-and-writing.md#8-升級前怎麼知道影響)。

不另提供「模擬舊讀法」的稽核指令：它得在 Python 裡再模仿一次解析器，而上面兩件事已回答客戶要問的。

### 9. da-guard

da-guard 判閾值，不判路由與 policy；那是產生器 `--validate --strict` 的事。

- **樹上有只能由產生器判的內容時，da-guard 回結束碼 4「未判定」**（除非有這次驗證範圍內、或範圍要用到的檔讀不了而回 3，或有錯誤等級的 finding 而回 1），讓「沒判」和「判過、沒問題」分得開。結束碼的優先順序與涵蓋範圍見 [conf.d 讀寫規格 §9](../design/conf-d-reading-and-writing.md#9-da-guard)。
- **不設旗標讓 CI 宣告「路由已判過」**：`da-tools init` 產生的客戶 CI 本來就跑 `generate-routes --validate --strict`；只跑 da-guard 的 CI 要加這一步。

### 10. tenant-api 的讀取端點

- `GET /tenants/{id}/routing` 供 Portal 的路由表單使用。租戶檔自己寫的部分由 Go 讀；合併後的路由、不寫時會繼承到什麼、能引用哪些 routing profile，都由產生器容器回答，tenant-api 不自己合併。
- 回應不含憑證明文，對有寫入權限的人也一樣：租戶檔裡寫出來的憑證換成一個標記，`PUT` 同一個端點時原樣送回就保留原值。
- `/effective` 回應裡的 `_routing` 是 exporter 合併出來的原始鍵，不是渲染後的路由。

### 11. 不得再有的程式

下列程式都已不存在，也不得加回來，否則又會有第二個讀者或第二份判定：

- Go 端模仿 PyYAML 讀法、或模仿產生器語意（路由與 policy 判定）的程式。包括 tenant-api：它不自己判 receiver、matcher、`group_by` 或 domain policy。
- Python 端模仿 yaml.v3 的 loader、檔案選擇規則、名稱述詞，以及以 PyYAML 改寫 conf.d 的程式。
- Go 端的第二份檔名規則。
- 為模仿別的解析器而加在 vendored yaml.v3 上的 patch；上游已內建的修正（例如不可雜湊的鍵的合併）也不再另帶 patch。

CI 以宣告表 `tests/shared/phase2_deletion_scope.json` 列出相關 Go 套件與 patch 的使用者，和宣告不一致就紅。

看起來相似、但刻意保留的兩項：

- Go 的 receiver 種類清單（`pkg/receiverspec`）：exporter 只用它查 receiver 種類是否存在，不判斷內容。
- vendored yaml.v3 的重複鍵檢查 patch（大型 mapping 的判重從逐對比較改為 hash 表）：它防的是以大量鍵拖垮解碼的阻斷服務攻擊，不是在模仿另一個解析器。

### 12. conf.d 以外的 YAML：能問消費者就問，否則照規格嚴格讀

一份 YAML 的意思由讀它、照它行事的程式決定。那個消費者的讀取器能被呼叫時，Python 工具問它；PyYAML 與 yaml.v3 都不是這些檔的權威讀者。沒有讀取器可呼叫的檔，照 YAML 規格以嚴格讀法讀，不模仿消費者比規格寬鬆的地方。

範例：Alertmanager 設定裡的 `match: {tenant: 010}`，`da-read alertmanager`（以 Alertmanager 自己的載入函式讀檔的工具）讀出字串 `"010"`（Alertmanager 以 yaml.v2 解碼進字串欄位，取原文）；同一段文字以 Kubernetes 的讀法是數字 8（YAML 1.1 把開頭是 0 的數字當八進位）。所以先看檔案由誰讀。

兩條邊界，都由測試守住：

- **有 Go 消費者的檔，Python 不得以 PyYAML 讀。**
- **Python 讀 YAML 只有一種讀法，就是規格的讀法：同一個 mapping 裡的鍵必須唯一。** 客戶的檔案也不例外：即使它的消費者取後者（例如 GitLab 讀 `.gitlab-ci.yml`），重複鍵也是回報給客戶修的錯。

每種檔由誰讀、Python 怎麼取得，以及 `da-read`、`da-crdecode`、`tenant-api state show` 的行為，見 [conf.d 讀寫規格 §12](../design/conf-d-reading-and-writing.md#12-confd-以外的-yaml)。

## 後果與已知限制

**使用者與維運要承擔的**：

- exporter 不服務 `parse-tree` 判為讀不了的檔，檔內租戶的告警停止。緩解只有 §8 的升級前檢查與 metric、log，不設「照舊讀」的開關。
- 寫 conf.d 的工具由 yaml.v3 輸出，客戶的 diff 會出現與這次修改無關的格式差異（[規格 §2](../design/conf-d-reading-and-writing.md#2-解析結果-json)）。
- 讀 conf.d 的 Python 工具需要 da-guard：da-tools 映像已內附；工具依序找 `$DA_GUARD_BINARY` 與 `PATH`；本機的 pre-commit hook 沒設 `DA_GUARD_BINARY` 時以 Go 建出 `.build/da-guard`。找不到也建不了時工具失敗並說明原因，不會退回自己解析。
- tenant-api 必須搭配 git；產生器容器或部署端 policy 檔不可用（§5）、或樹上任何地方有會擋下的問題（§4）時，經 tenant-api 的寫入都被拒。
- 只跑 da-guard 的 CI 不涵蓋路由與 policy（§9）。

**已知限制**：

- **判定成本**：每份檔在解碼前多一次判定。exporter 以檔案內容的 SHA-256 保留判定結果，上限 8,192 筆，滿了整份清掉；不同內容多於上限時只是變慢，結果不受影響。
- **讀 tenant-api 的狀態紀錄（群組、視圖、聯邦白名單等）需要 tenant-api 本身**：線上要能 `kubectl exec` 進 tenant-api 的 pod，離線讀備份要能以 docker 跑部署中的 tenant-api 映像。兩者都沒有的站點，`offboard_tenant` 只能加 `--skip-state-check`。有站點回報這種情境時，才另建一支呼叫同一組解析函式的 binary 打包進 da-tools。
- **升級 yaml.v3 基底**：先以固定語料比對新舊基底的讀法再升級。

驗收條件與守住它們的測試、實作位置，見 [conf.d 讀寫規格](../design/conf-d-reading-and-writing.md)。

## 考慮過的替代方案

| 方案 | 為什麼沒選 |
|---|---|
| 繼續在兩端互相模仿 | 每補一條旁邊就露出另一條，比對找得到落差、證明不了相等（「背景」） |
| 限縮 conf.d 到兩個解析器必然讀出相同結果的寫法 | 值都已加引號、沒用進階功能時兩邊仍讀出不同結果；這種子集只能抽樣，無法定義 |
| YAML 改由 Python 統一解析，Go 讀 Python 輸出的 JSON | exporter 是執行期元件，依賴 Python 會讓每個 exporter pod 都要帶 Python 執行環境 |
| `parse-tree` 拒收 PyYAML 拒收的一切 | 等於在 Go 裡重寫 PyYAML 的每一項檢查，又讓 Go 模仿另一個解析器 |
| 產生器拒收別名、合併鍵與顯式型別標記 | 理由是縮小兩個解析器的落差；只留一個解析器後已沒有落差可縮，卻會要求客戶改寫既有的設定檔 |
| exporter 只觀測、不拒收讀不了的檔 | 等於保留兩個判定，同一份檔仍可能 exporter 服務、產生器拒收 |
| 寫入時只看屬於這次寫入的 finding（逐筆歸屬） | 產生器的驗證依序短路，鄰居的違規會遮掉被寫入檔的問題；平台檔寫壞產生的 finding 不屬於任何一筆寫入 |
| 只比對寫入前後新增了哪些錯誤訊息 | 已經違規的租戶改寫設定時，訊息和 base 一模一樣，比對差異會放行 |
| 寫入前後的渲染結果相同就不擋 | 會漏：在 `group_by` 加一個空值，產生器多報一筆擋下的 finding，渲染結果卻不變 |
| 在常駐程序本身判定，不 fork 子程序 | 一筆過大或惡意的寫入會拖垮常駐程序，讓之後所有寫入都回 503 |
| 容器不可用時退回 Go 的判定，或設放行開關 | 能送寫入的人可以影響容器是否可用，等於讓請求方自己挑判定者 |
| 就緒只看最近一次判定有沒有工具故障 | 第一次判定之前一律回報就緒，程式根本不存在也一樣 |
| 新舊判定並行、比對差異，或用開關切換 | 要維護兩份判定與差異清單，而 Go 端判定已知較寬鬆，留著它沒有好處 |
| 所有 YAML 都以 yaml.v3 讀 | 對 Kubernetes manifest 是錯的方言：kubectl 採 YAML 1.1 的規則，`name: no` 在 kubectl 是 `false`，在 yaml.v3 是 `"no"` |
| 以 `import yaml` 劃邊界 | 太寬（只讀 GitHub workflow 的檔也被擋），又可被包裝函式繞過；改以 AST lint 找呼叫點 |
| Python 讀 `parse-tree` 的結果，自己換算出 tenant-api 的狀態紀錄 | 要在 Python 重寫依欄位型別的換算與每種紀錄的拒收規則，兩份讀法會各自演變 |
| 把整理好的 policy 另存一份檔案 commit 進 git | 只涵蓋 policy，路由仍由兩邊各自解析；忘了重產時會沿用舊版 policy |
| 把 Python 的路由與 policy 語意完整移植到 Go | 等於再造一份語意實作；只在加容器的成本無法接受時才考慮 |
| 寫入 API 只收 JSON | 只解決 tenant-api 的寫入；客戶手寫的 YAML 在 CI 與 exporter 仍要被解析 |

## 相關

- [conf.d 讀寫規格](../design/conf-d-reading-and-writing.md)：欄位、錯誤碼、上限、流程與實作位置
- [ADR-304 tenant-api 寫入平面：單一寫者不變式](./304-tenant-api-has-exactly-one-writer.md)
- [ADR-204 config-diff 改為比較渲染結果](./204-config-diff-compares-rendered-output.md)
- [ADR-205 沒有讀取端讀的鍵以實測判定](./205-keys-no-reader-reads-are-judged-by-measurement.md)
- 設計討論與量測：[#2766](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2766)
- 業界做法：驗證交給權威端，見 [Kubernetes server-side dry-run](https://kubernetes.io/blog/2019/01/14/apiserver-dry-run-and-kubectl-diff/)；把解析工具放進使用者的 pod，見 [Argo CD Config Management Plugins](https://argo-cd.readthedocs.io/en/stable/operator-manual/config-management-plugins/)；驗證端失效時拒絕而不放行，見 [Kyverno policy settings](https://kyverno.io/docs/writing-policies/policy-settings/)。
