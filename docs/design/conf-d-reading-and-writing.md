---
title: "conf.d 讀寫規格"
tags: [architecture, config, routing, tenant-api, design]
audience: [platform-engineer, sre, contributors]
lang: zh
parent: architecture-and-design.md
---
# conf.d 讀寫規格

> **Language / 語言：** **中文 (Current)** | [English](./conf-d-reading-and-writing.en.md)

> ← [返回主文件](../architecture-and-design.md)

conf.d（租戶設定目錄）的檔案怎麼讀、怎麼寫、tenant-api 怎麼驗證一筆寫入：欄位、錯誤碼、上限與流程都在這裡。**決定了什麼、為什麼這樣選**在 [ADR-203](../adr/203-conf-d-is-parsed-once.md)。

本頁的「產生器」指路由產生器（Python，`da-tools generate-routes`）；finding 是它回報的每一筆問題。

節號與 ADR-203 相同：程式註解寫「ADR-203 §4」時，決定在 ADR 的 §4，細節在本頁的 §4。§1（誰解析什麼）、§10（tenant-api 的讀取端點）、§11（不得再有的程式）只在 ADR。

## 2. 解析結果 JSON

`da-guard parse-tree` 可以讀整棵樹、判一份還沒寫上磁碟的檔、只列檔不讀內容，或只依名稱分類（例如 ConfigMap 的鍵），四種模式輸出同一種文件。用法與全部欄位看 `da-guard parse-tree -h`。

`schema` 是 `"da-guard.parse-tree/v2"`；讀取端遇到其他值，整份當成不可用。新增欄位不換 `schema`，改變讀取端依賴的形狀才換。每個路徑一筆，讀取端主要看三個欄位：

- `role`：這個路徑是什麼，讀取端照讀、不自己從檔名或其他欄位組合。`config` 是設定檔，讀不了也算；`dir` 是走訪會走進去的目錄；`not_a_file` 是碰不到一般檔的地方（指向目錄的 symlink、FIFO、懸空或迴圈的連結）；`unlistable_dir` 是列不出內容的目錄，代表這份文件不完整。其餘任何失敗（權限不足、EIO）一律是 `config`，免得一份 stat 失敗的租戶檔從清單上消失。
- `problem`：讀它會失敗的原因，`{kind, message}`。
- `verdict`：不帶 `--scope` 的 da-guard 驗證會怎麼列這個路徑：`unservable`（結束碼 3：exporter 無法服務）、`tree_refused`（結束碼 4：產生器因它拒收整棵樹）或 `null`。它只回答單一路徑：每筆都是 `null` 不等於驗證通過（例如同一租戶在兩個檔宣告）。

**每份檔的內容**：輸出 yaml.v3 解碼後的結構。

- 別名（`*x` 指回 `&x` 標記的內容）與未加引號的合併鍵 `<<`（把另一個 mapping 併進來）都已展開；加了引號的 `"<<"` 是普通的鍵。
- mapping 的鍵一律輸出原文字串（`010` 就是 `"010"`，與 exporter 讀租戶 id 的方式相同）。
- 純量輸出原文、yaml.v3 判定的型別與換算後的值，例如 `{"text": "0777", "tag": "!!int", "value": "511"}`。整數與浮點數以十進位字串輸出，避免精度在兩種語言間不一致；時間與無限大只有原文與型別。
- 語意層只依這個型別與值判斷，不採用 yaml.v3 解碼進 Go 有型別欄位時的寬鬆轉換（例如字串 `yes` 變成 `true`）。

**讀不了的檔**：`problem.kind` 是一份封閉清單，共 13 種；`files` 裡沒有它的內容。清單上只放各讀取端可能讀出不同意思的寫法：

| `kind` | 情況 |
|---|---|
| `read_failure`、`not_regular_file`、`invalid_utf8`、`syntax_error` | 讀取失敗、不是一般檔、不是合法 UTF-8、語法錯 |
| `top_level_not_mapping` | 頂層不是 mapping（空檔不算） |
| `decode_error` | yaml.v3 解碼會報錯的一切情況，例如別名展開超過上限、`!!int abc`、`<<: 1` |
| `multiple_documents` | 一個檔裡有多份文件（以 `---` 分隔）。yaml.v3 只讀第一份，照抄等於讓 `---` 之後的內容靜默失效 |
| `duplicate_key` | 同一個 mapping 裡有重複的鍵（以展開別名後的鍵原文比對） |
| `null_key`、`non_scalar_key` | 鍵是 null（`~:`、`null:`、空鍵），或鍵不是純量（`? [a]`） |
| `tag_not_allowed` | 型別標記不在白名單。純量只收 `!!str`、`!!int`、`!!float`、`!!bool`、`!!null`、`!!timestamp`；`!!binary`、`!!set`、`!!merge`、`!foo` 等都算讀不了 |
| `non_specific_tag` | YAML 的非特定標記 `!`（`! "x"`、`! "<<"`）：當成合併鍵或字面上的鍵都可能靜默地多出或少掉 policy |
| `bom_not_at_start` | 檔案開頭以外出現 BOM（U+FEFF，一種標示編碼的不可見字元）：它可能讓鍵或值帶上看不見的字元 |

清單以外的一律照 yaml.v3 讀，包括 PyYAML 拒收的寫法，例如同一個錨點名稱定義兩次、冒號後接 TAB（理由見 [ADR-203](../adr/203-conf-d-is-parsed-once.md)「考慮過的替代方案」）。

範例。一個檔裡有兩份文件：

```yaml {.confd .expect-refused=multiple_documents}
# t1.yaml
tenants:
  t1:
    mysql_connection_usage_percent: "80"
---
tenants:
  t2:
    mysql_connection_usage_percent: "90"
```

`parse-tree` 判為 `multiple_documents`（「a second document starts at line 4; only one document per file is read」），`verdict` 為 `unservable`；exporter 不服務 `t1`、`t2`；`da-guard --config-dir conf.d` 以結束碼 3 點名 `t1.yaml`。修法是把第二份文件拆成另一個檔。

**Go 端的讀取者也照這份判定**：exporter、tenant-api、da-guard 載入時都先經同一個 Go 套件（`pkg/parsetree`），再各自把讀得了的檔解碼成自己的結構。

- exporter 遇到讀不了的租戶檔：不服務這份檔宣告的租戶，其他租戶不受影響，記 log、`da_config_parse_failure_total` 加一。遇到讀不了的 `_defaults` 或其他 `_` 平台檔：整份略過，合併預設值時當成空檔，只靠它的預設值才送出的閾值不再送出。
- tenant-api 寫入的本文被判為讀不了時回 400，錯誤文字寫出 `kind`。整檔寫入要取代的原檔若是一檔一租戶的形狀、但讀不了（例如有 `!!binary` 值），只有平台管理員能取代（[ADR-305](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §7）；語法錯、多份文件等看不出是這個形狀的檔，對任何人都回 409 `TENANT_GIT_MANAGED`，要在 Git 修。
- tenant-api 自己讀的管理設定（`_tenant_orgs.yaml`、RBAC 設定、群組、視圖、聯邦白名單與子集合、AccountID 帳本）也先經判定。讀不了時照該讀取端的解析失敗處置，不當成空檔：這些多半是授權邊界的輸入，空的 RBAC 是另一種授權，不是「沒有設定」。例如 RBAC 設定熱重載失敗時保留上一版。
- da-guard 對這些檔回結束碼 3（§9）。

**Python 端怎麼取得**：呼叫 da-guard、讀 JSON（`scripts/tools/_lib_parse_tree.py`）。整棵樹的索引裡只要有一筆 `verdict` 不是 null，工具就點名那些路徑，在寫任何東西之前以結束碼 2 結束。

**寫 conf.d 檔：只有 Go 一個寫者。** Python 工具決定「要改什麼」，交給 `da-guard write`：

- 一次呼叫是一批，整批只判一次，全部通過才寫。判定的是寫入後的整棵樹：每個檔讀回的內容必須等於預期，而且不能讓樹變壞（例如別的檔失去讀取端、da-guard 驗證新出現錯誤）；別處原本就有的問題不擋無關的寫入。
- 改寫只換掉被編輯的節點，其餘節點與註解照原樣寫回（§4 的合併不變式同樣適用）。整份取代不讀舊檔，所以也能修好 `parse-tree` 讀不了的檔。
- 刪除可以帶前提「這個檔恰好宣告這些租戶」，不符就整批不寫。

寫出的格式是 yaml.v3 的寫法：空行可能被壓掉，行尾註解的對齊與被寫出的值的引號樣式會變。

## 3. 運作方式（tenant-api）

**tenant-api 的 pod 有一個產生器容器（da-tools 映像，`da-tools generator-service`），tenant-api 每次寫入前都問它。**

容器裡一個常駐程序負責從 git 取檔、跨請求快取每份檔的解析結果；每次判定由它 fork 一個子程序（作業系統複製出來的程序，直接繼承快取），在記憶體上限與判定期限內跑完，同一時間只跑一個。子程序出事只拒收那一筆；常駐程序出事才算容器不可用。

- **溝通**：HTTP/1.1 走 pod 內共用目錄裡的 Unix socket，不開網路埠。
- **快取**：key 是（檔案內容的 SHA-256，解析模式），內容一改 key 就變，不會讀到過期內容。不用 git 的 blob SHA：SHA-1 可以被刻意造出碰撞，讓一份被拒內容的解析結果拿去判另一份。最新 base commit 樹裡的內容一律保留；其他內容（例如被拒的寫入帶來的）有總量上限，用完先丟最久沒用到的。快取只存內容，選檔與讀不讀得了每次判定都重算；部署端 policy 檔不在 git 裡，每次都重新讀。
- **快取的去留**：快取存的是 Go 的輸出，不是第二個讀者，所以它的去留是效能決定。撤快取的條件是：在 5000 個租戶的樹上不用快取做一次完整判定，每支程式的峰值記憶體不超過子程序上限的 75%，而且時間不超過判定期限的一半。以 `scripts/tools/dx/measure_judgement_budget.py --count 5000` 量測，條件不成立，所以保留快取。
- **期限**：一個請求的總期限是 tenant-api 的 HTTP 寫入逾時（`--write-timeout`，預設 30 秒）；等寫入鎖、問產生器、重驗、commit 都在其中。tenant-api 每次呼叫都帶上剩餘時間，容器的判定期限取「20 秒」與「剩餘時間減 5 秒」較小者，排隊時間也算在內；那 5 秒留給回應傳遞與 tenant-api 的核對與 commit。到期時整個子程序群組一起結束，常駐程序回應「拒收該筆」。
- **資源**：容器的 request 與 limit 相同（512Mi、1 CPU）。每個判定子程序與它啟動的每支 Go 程式各受 `RLIMIT_DATA` 192 MiB 限制（Linux 對單一程序可寫記憶體的上限；繼承來的快取也算在內），同時最多各一個，加上常駐程序約 80，小於 512。不用位址空間上限（`RLIMIT_AS`）：Go 執行期一啟動就預留大量虛擬位址，上限設低了程式啟動不了。
- **租戶數變多時**：快取隨租戶數成長，加上一次判定放不進子程序上限時，每筆寫入都會以 reason `memory` 拒收。用量超過上限八成時 `GeneratorJudgementMemoryNearLimit` 先告警；做法是調高 helm 的 `generator.resources`；chart 依容器記憶體算出 `--memory-limit-bytes`（扣掉常駐程序的 128Mi 再除以二），所以只要改一處。預設值支援到多少租戶寫在 `generator_service.py` 的 `SUPPORTED_TENANTS`，接近時 `GeneratorTreeNearSupportedSize` 告警。

**拒收該筆與容器不可用的分界**：常駐程序有回應、而且回應指明這一筆的結果，就是「拒收該筆」，容器照常可用。

| 情況 | tenant-api 回什麼 |
|---|---|
| 產生器有擋下的 finding | 422 `GENERATOR_FINDINGS` |
| 子程序超過記憶體上限、輸出不完整、這次寫入產生的檔太大、git 屬性會讓 commit 的位元組與判定的不同 | 422 `GENERATOR_REJECTED`（reason `memory`、`incomplete`、`too_large`、`normalized` 等），重送同一筆也不會過 |
| 判定期限到期、容器忙碌、git 讀取失敗、重驗後仍不一致、剩餘時間不夠判定或不夠重驗 | 429 `GENERATOR_BUSY`（reason `deadline`、`busy`、`git_read`、`mismatch`、`no_time`），可稍後重送 |
| 產生器通過，但鍵的判決（[ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §5）沒有完成 | reason `key_verdict_*`：時間不夠（`key_verdict_no_time`、`key_verdict_deadline`）是 429 `GENERATOR_BUSY`，其餘（`key_verdict_memory`、`key_verdict_error`、`key_verdict_platform_file`）是 422 `GENERATOR_REJECTED` |
| 常駐程序沒有回應或回應讀不懂、判定要跑的程式沒跑成、產生器比 policy 要求的版本舊或映像不給鍵的判決、容器自己出錯 | 503 `VALIDATOR_UNAVAILABLE`（reason `unreachable`、`bad_response`、`tool_fault`、`generator_too_old`、`internal_error`） |
| 部署端 policy 檔不可用 | 503 `POLICY_UNAVAILABLE`（§5） |

reason 的完整清單在 `components/tenant-api/internal/generator/errors.go`。容器的回應只帶封閉的代碼與結構化欄位，不帶自由文字；細節寫在容器自己的 log。

**判定要跑的程式必須跑成**：一次判定會跑 Go 程式 da-guard、da-read（Alertmanager 與 Prometheus 的設定載入器，§12）與 da-crdecode（照 kubectl 的讀法讀 manifest）。其中任何一支沒跑成，那筆寫入就沒有結論，回 503 `tool_fault`，不論產生器少了它得出什麼結果。

- 「沒跑成」是程式本身出問題：找不到、無法執行、逾時、被訊號結束、結束碼或輸出不在契約內。程式對輸入的回答不算：da-guard 判某個檔讀不了、da-read 拒收一份設定，照常是那筆寫入的結果。
- da-read 與 da-crdecode 的拒收和用法錯都以結束碼 2 結束，只有拒收會在標準輸出印出 `{"answer":"refused"}`；結束碼 2 而沒有這份文件就是沒跑成。所以 Python 工具與這兩支程式必須同版。
- 因判定的記憶體上限而由 Go 執行期自己結束的程式不算故障：那筆寫入以 reason `memory` 拒收。
- **就緒**：容器只在 policy 可用、產生器不比 policy 要求的舊、三支程式內建的自檢都通過、而且沒有還沒清除的工具故障時才回報就緒（`GET /v1/status` 的 `ready`）。自檢（`da-guard self-check`、`da-read self-check`、`da-crdecode --self-check`）以打包在 binary 裡的樣本把每個子指令跑一次。判定裡一出現工具故障，容器立刻回報未就緒並跑一輪自檢，只有通過的自檢清除故障。
- 自檢對每個子指令只跑一種輸入，所以通過之後判定仍可能遇到工具故障。

**取檔方式：產生器容器只從 git 物件取檔，不讀工作目錄。**

- 唯讀掛載 tenant-api 用的同一個 repo，以 `git ls-tree` 與 `git cat-file` 依指定的 commit 取檔。不讀工作目錄：寫入會就地改它，可能讀到改到一半的狀態。不用 `git archive`：它會套用 `.gitattributes` 的匯出規則，客戶把 policy 檔標成不匯出時產生器就看不到。
- 只取一般檔。symlink、gitlink（子模組）等其他項目判為 `not_regular_file`，擋下寫入：從 git 物件讀到的 symlink 只是連結文字。這比 exporter 與客戶 CI 嚴，它們從檔案系統讀、會跟隨 symlink，所以同一棵樹可能客戶 CI 綠、tenant-api 的寫入被拒；修法是換成內容相同的一般檔。隱藏路徑（某一段以 `.` 開頭）不判。
- 兩個容器以同一個 uid 執行：git 拒絕讀別的 uid 擁有的 repo。repo 關閉自動垃圾回收（`gc.auto=0`），避免一邊 commit 一邊讀時物件被清掉。
- git 為必要：不支援沒有 git 的部署。

## 4. 寫入怎麼驗證

**寫入後，產生器檢查整棵樹；全部通過才寫入。**

- **判準**：產生器容器把要寫的檔換成新內容，對寫入後的整棵樹以 `--validate --strict` 執行；結束碼 0 才寫入。判準就是產生器自己的結果。
- **哪些寫入要送驗**：凡是會改變檔案內容的寫入都送驗，包括只改閾值的；不由 Go 判斷「有沒有改到路由」。
- **錯誤回應**：列出產生器回報的 finding，與被寫入檔有關的排在前面，並標出哪些在寫入前就存在；這只影響訊息，不影響判定。
- **批次**：一次請求、一次 commit、全有全無；同步與非同步批次規則相同。每個批次在獨立的暫存 git worktree 裡套用、判定、commit，再推進分支 ref、更新服務中的工作目錄；推進到一半中斷時，下次啟動或寫入前把這批路徑重設成分支上的內容。讀者不會看到從未 commit 的內容。
- **批次 patch 的合併（`PUT …/custom-alerts`、`PUT …/routing` 同）**：由 Go 讀出檔案、套用變更、再寫回，合併後的內容一定送驗。合併要符合一條不變式，否則以 `TENANT_CONFIG_NOT_LOADABLE`（`config_error` 為 `not_round_trippable`）拒收：把原檔與合併結果都解析成 yaml.v3 的節點樹，這次編輯取代的部分以外，每個節點寫出來都要相同。字元相同，對任何讀取端意思都相同，所以這條判準與讀取端無關。
  - 批次 patch 寫出的值一律是字串、用雙引號，避免任何讀取端把它讀成時間、數字或布林；批次不能寫 `_custom_alerts`（回 400）。`PUT …/custom-alerts` 寫出的字串同樣用雙引號，但含換行、而且寫成 literal block（`|`）讀回仍是原字串的寫成 literal block，讓 diff 看得到逐行內容；數字與布林照型別寫出。
  - 錯誤訊息只在呼叫者自己租戶的 block 裡寫出第一個差異的路徑，其他位置只說「另一處」：一份檔可能有多個租戶。
- **寫入的檔本身是解不開的 symlink 時可以修**：整檔寫入直接換掉那個連結，沒有內容會損失。樹上其他地方有這種連結時，寫入仍被擋下。
- **驗的和寫的必須是同一份**：容器回傳它驗過的檔案路徑、內容 hash、base commit 與部署端 policy 檔的 hash；tenant-api 在寫入鎖之下核對。不一致就重驗一次，仍不一致就拒收（429 `mismatch`）。寫入的位元組必須和驗過的一模一樣。
- **PR 模式驗的是分支起點**：單筆寫入與批次都在獨立的暫存 git worktree 裡，從最新的 base 切出 PR 分支、套用、判定、commit、push，服務中的工作目錄只會被重設回 base。PR 合併進主幹後的結果不在 tenant-api 的判定範圍，由客戶 CI 或 merge queue 把關。

## 5. policy 檔與 policy 狀態

部署端的 policy 檔與狀態端點。部署端 policy 檔不可用時寫入一律被拒、沒有放行開關，理由見 [ADR-203](../adr/203-conf-d-is-parsed-once.md) §5。

- **部署端的 policy 檔**（`--policy`）：裡面的 `allowed_domains` 限制 webhook 網址的網域，用來防 SSRF（服務被拿來替攻擊者對內網發請求），所以放在租戶 repo 之外，有 repo 寫入權限的人改不掉。Helm chart 的 `generator.policy` 把它唯讀掛進兩個容器（tenant-api 用它核對 hash，§4）。`da-tools init` 產生的客戶 CI 可以帶入同一份檔（GitHub 的 variable 或 GitLab 的 File 型 CI 變數 `DA_TOOLS_POLICY`），讓 CI 在 PR 上提早看到 tenant-api 會給的答案；這一側不是安全控制。設定方式見 [GitOps 部署](../integration/gitops-deployment.md#限制-webhook-網域)。
- **狀態端點**：產生器容器回報部署端 policy 檔是否可用，tenant-api 據此輸出 `tenant_api_policy_available`（容器不可達時為 0），告警 `TenantApiPolicyUnavailable` 讀它。repo 裡的 policy 檔有錯不會讓它變 0，那是產生器的 finding，照 §4 拒收。

## 6. 版本

縮小版本落差的做法：

- tenant-api 的 chart 固定一個 da-tools 版本（`generator.image.tag`）；`da-tools init` 產生的設定也固定版本，不用 `latest`。
- 部署端 policy 檔可以宣告 `min_generator_version: "X.Y.Z"`：容器裡的產生器比它舊時，所有會改變檔案內容的寫入回 503（reason `generator_too_old`），修法是調高 chart 的 da-tools 版本。用同一份 `--policy` 判定 receiver 的 CLI（`validate-config` 等）比它舊時也拒絕判定。這個鍵只從部署端的 policy 檔讀。
- tenant-api 的 `/metrics` 轉出產生器容器的 metric，其中 `da_generator_build_info` 帶產生器與 da-guard 的版本。

## 7. 各步驟定下的規則

ADR-203 的決策分步做完，程式碼註解以步驟編號引用它定下的規則，所以編號保留；下表是每一步現在仍有效的規則。

| 步驟 | 規則 |
|---|---|
| 0 | `parse-tree` 的判定由固定語料 `tests/shared/parse_tree_corpus.json` 釘住 |
| 1 | tenant-api 的寫入由產生器容器判路由與 policy（§3、§4）。不是路由判定的檢查仍由 tenant-api 做：遮罩憑證佔位字串的回寫防護、確認 exporter 讀得了寫入內容、保留鍵的值檢查 |
| 2 | da-guard 不判路由與 policy，報「未判定」（結束碼 4，§9）；跑 da-guard 的 CI 另跑產生器 |
| 3 | 沒有任何 Go 程式產生路由或 policy 的 finding（[ADR-203](../adr/203-conf-d-is-parsed-once.md) §11） |
| 4 | 產生器與 Python 工具讀解析結果 JSON，不自己解析 conf.d；沒有 da-guard 就失敗（結束碼 2），不退回自己解析 |
| 5 | `parse-tree` 的判定是 `pkg/` 下的共用套件，不屬於任何一支程式 |
| 6 | exporter、da-guard 與 tenant-api 的讀取面載入 conf.d 先經這份判定；exporter 不服務讀不了的檔。升級前的檢查見 §8 |
| 7 | tenant-api 的寫入本文與它自己讀的管理設定也先經這份判定（§2） |
| 8 | vendored yaml.v3 沒有「非特定 tag」patch：帶 `!` 的檔由步驟 6、7 的判定擋在解碼之前，不必改解析器 |
| 9 | Go 端的檔名規則只有一份（`pkg/confdname`）；`parse-tree` 每種模式輸出同一份逐路徑索引，Python 讀 `role`，不自己判斷路徑是不是設定檔。樹裡有 `verdict` 不是 null 的路徑，或檔名不是 UTF-8 時，工具在寫任何東西之前以非 0 結束並點名（檔名以跳脫形式寫出） |
| 10 | 編輯原語在共用套件 `pkg/confedit`；所有寫 conf.d 的 Python 工具只送「要改什麼」給 `da-guard write` |
| 11 | Python 端沒有以 PyYAML 改寫 conf.d 的程式。文件裡的 yaml 範例由單一清冊（`scripts/tools/_lib_doc_yaml_inventory.py`）判定，作者在 fence 上以屬性宣告讀者（例如 `{.confd}`、`{.k8s}`、`{.alertmanager}`），寫法見[文件模板](../internal/doc-template.md) |
| 12 | conf.d 以外的 YAML 以消費者為準，由 lint 守住邊界（§12） |
| 13 | 沒有模仿 yaml.v3 的 Python loader，也沒有遷移稽核指令；升級前的檢查寫在漸進遷移 playbook（§8） |

## 8. 升級前怎麼知道影響

從以 PyYAML 讀 conf.d 的舊版升級時，PyYAML 與 yaml.v3 讀法不同的值都會改變：

- 未加引號的 `yes`／`no`／`on`／`off` 以前是布林，現在是字串。
- `!!merge` 標記的鍵、非特定標記 `!`（`! "x"`）等寫法，讓整份檔讀不了（§2 的清單）；exporter 不服務這些檔。

升級前在客戶自己的樹上、以新版工具做兩件事，做法寫在[升級平台版本前的檢查](../integration/upgrade-and-rollback.md#升級平台版本前的檢查)：

- **新版拒收什麼**：以新版 da-guard 驗自己的 conf.d。回結束碼 3 的檔，就是新版 exporter 不服務、產生器與 tenant-api 拒收的檔（三者用同一份判定）。
- **輸出差在哪裡**：以新舊兩版的 da-tools 映像各渲染一次同一棵樹，比對渲染結果。它指出結果哪裡變了，不指出是哪一項讀法造成的。

## 9. da-guard

- 樹上有只能由產生器判的內容（路由、policy，或只由產生器讀的 `_` 鍵，判法見 [ADR-205](../adr/205-keys-no-reader-reads-are-judged-by-measurement.md)）時，報告明示「未判定」並回結束碼 4，讓「沒判」和「判過、沒問題」分得開；沒有這類內容的樹回 0。
- 同時符合多個結束碼時，優先順序是 3 > 1 > 4（3 是有檔讀不了，1 是有錯誤等級的 finding）。
- 結束碼 3 表示有 exporter 會整份略過的檔，包括 `parse-tree` 判為讀不了的每一份檔；`--config-dir` 本身列不出內容時也是 3，`unreadable` 列的是 `.`。唯一定義是 [`main.go`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/cmd/da-guard/main.go) 開頭的說明，由契約測試固定。結束碼 4 的證據裡，另列本次執行點不到、產生器卻會整棵拒收的路徑（`unreadable_outside_run`）：`--scope` 以外的讀不了的檔、名稱像設定檔的目錄等。
- `--required-fields _routing.*` 直接以結束碼 2 報錯，不會悄悄失效。

## 12. conf.d 以外的 YAML

原則是能問消費者就問，否則照規格嚴格讀（[ADR-203](../adr/203-conf-d-is-parsed-once.md) §12）。

| 檔案 | 權威讀者 | Python 端怎麼取得 |
|---|---|---|
| Kubernetes manifest | kubectl（sigs.k8s.io/yaml，採 YAML 1.1 的規則） | `da-crdecode`（manifest 讀法） |
| Helm values 檔 | Helm（sigs.k8s.io/yaml） | `da-crdecode --any-shape` |
| Alertmanager 設定 | Alertmanager 自己的設定載入函式（上游 `config.Load`） | `da-read alertmanager` |
| Prometheus 規則檔 | Prometheus 的載入函式（上游 `rulefmt.Parse`） | `da-read prometheus-rules` |
| Prometheus 設定（`prometheus.yml`） | Prometheus（上游 `config.Load`） | `da-read prometheus` |
| tenant-api 的狀態紀錄（群組、視圖、聯邦白名單與子集合、AccountID 帳本） | tenant-api 每種紀錄的解析函式 | `tenant-api state show` |
| tenant-api 讀的 RBAC 設定與 `_tenant_orgs.yaml` | 同上 | `tenant-api config check` |
| 文件裡的 conf.d 範例 | exporter 與產生器 | `parse-tree`（經 §7 步驟 11 的清冊） |
| 沒有 Go 消費者的檔（GitHub workflow、pre-commit 設定、mkdocs 設定、repo 內部資料） | — | 嚴格讀法（見下方第二條邊界） |

**`da-read`**：呼叫消費者自己的載入函式，印出載入後的設定，只留原文寫了的鍵（補上的預設值不印）。載入函式拒收、或原文寫了的鍵在載入結果裡對不上時拒收並點名路徑。`da-read alertmanager` 另外拒收部署版 Alertmanager 載入不了、但這個模組較新的 YAML 函式庫會接受的寫法：非文字欄位寫成帶引號的 `"null"` 或 `"~"`。它是獨立的 Go 模組，讓 Prometheus 與 Alertmanager 的相依不進兩個正式元件；編進的 Prometheus 版本與部署的映像相同，由版本釘值測試守住。`da-read prometheus` 與 Prometheus 一樣註冊所有內建的服務探索設定型別（上游 `discovery/install`），否則 `kubernetes_sd_configs` 這類欄位會被拒收；代價是 binary 約 82 MB，不註冊時約 21 MB。vmalert 也讀同一批規則檔，但以 rulefmt 為準。

**`da-crdecode` 的兩種讀法**：同一個轉換（sigs.k8s.io/yaml，照 `kubectl apply -f` 切文件），差在對文件形狀的要求。輸出的 `reading` 欄寫明是哪一種，Python 端拿到的不是它要的那一種時當成讀不到；`differs_from_text` 列出每份文件裡讀法與原文不同的鍵與字串。

- **manifest（預設）**：每份文件必須是有 `kind` 的物件，`apiVersion` 與 `metadata` 以 kubectl 用的同一個函式庫解碼；list 照 kubectl 換成它的 items。比 kubectl 嚴的地方：item 也做型別檢查；list 在 `items` 旁邊帶自己的內容時拒收（kubectl 會不出聲地丟掉它）；任何一份被拒收時整個檔都不輸出。
- **`--any-shape`**：讀不是 manifest 的 YAML（Helm values、單獨的 rule file、ConfigMap 裡的字串值），只轉換、不要求形狀。例如只有 `replicaCount: 1` 的 values 檔，預設讀法拒收（沒有 `kind`），`--any-shape` 讀得了。

**`tenant-api state show` 與 `config check`**：tenant-api 自己的子命令，呼叫 server 用的同一組解析函式。`state show` 讀 server 設定的 state store，或以 `--from` 讀備份，每筆紀錄恰有 `record`（解碼結果）或 `problem` 其中一個；`config check --kind rbac|tenant-orgs` 判一份 RBAC 設定或 `_tenant_orgs.yaml`。Python 工具用到的紀錄帶 `problem` 時算未判定，不當成空。

tenant-api 的設定以 `TA_*` 環境變數傳入（helm chart 不用命令列參數傳它們），所以在 pod 裡 `kubectl exec` 執行這兩個子命令，讀到的就是 server 的設定。這一版不認得的 `TA_*` 變數是用法錯，拒絕啟動（結束碼 2）：否則比映像新的 chart 傳來的設定會不出聲地失效。

**第一條邊界：有 Go 消費者的檔，Python 不得以 PyYAML 讀。** `tests/shared/test_yaml_reader_boundary.py` 解析 Python 語法樹，找出每個呼叫 YAML 解析器的地方；呼叫點要列在白名單（`tests/shared/_yaml_reader_baseline.py`）並附理由，白名單只收沒有 Go 消費者的讀者。

**第二條邊界：Python 讀 YAML 只有一種讀法，就是規格的讀法——同一個 mapping 裡的鍵必須唯一。** 讀法只有 `_lib_yaml_strict` 一處，重複的鍵即拒收；PyYAML 預設會不出聲地取後者。`tests/shared/test_yaml_strict_only.py` 守住這條，沒有例外清單；只有測試不掃，因為測試讀的是自己寫的 fixture。

## 驗收條件與守住它們的測試

這些條件不可協商：

- 任何讀取端都不得比產生器寬鬆。tenant-api 的寫入判準就是產生器自己的結果（§4），由定義保證。
- 「讀不了」是封閉清單，每一種 `kind` 在固定語料 `tests/shared/parse_tree_corpus.json` 至少有一列。
- 同一份檔，每個 Go 讀取端判定「讀不了」的結果都相同：同一組寫法在 exporter（`config_parse_refused_test.go`）、da-guard（`cmd/da-guard/parse_verdict_exit_test.go`）與 `pkg/config/parse_verdict_test.go` 各跑一次。
- 判定要跑的程式出故障時，回應只能是 503 `tool_fault` 或沒有判定結果的拒收，絕不是通過或 finding（`tests/ops/test_gsvc_tool_fault_matrix.py`）；期限與記憶體上限只拒收那一筆（`tests/ops/test_generator_service.py`）。
- `da-guard write` 只改被編輯的部分，被拒時什麼都不寫（`cmd/da-guard/write_test.go`）。

## 實作位置

| 本文用語 | 程式碼 |
|---|---|
| `parse-tree` 的判定 | `components/threshold-exporter/app/pkg/parsetree`；da-guard 子命令 `cmd/da-guard/parse_tree.go`、`parse_tree_list.go` |
| Go 端的檔名規則 | `pkg/confdname` |
| 編輯原語與合併不變式 | `pkg/confedit`（`Verify`）；`da-guard write` 在 `cmd/da-guard/write.go` |
| Python 讀 `parse-tree` | `scripts/tools/_lib_parse_tree.py`；送寫入 `scripts/tools/_lib_confedit.py` |
| 產生器容器 | `scripts/tools/ops/generator_service.py`、`_gsvc_child.py`；tenant-api 的呼叫端 `components/tenant-api/internal/generator` |
| tenant-api 經共用判定的入口 | `internal/confd/verdict.go` 的 `Judge` |
| tenant-api 的 `state show`／`config check` | `components/tenant-api/cmd/server/state_cmd.go`、`config_cmd.go`；Python 讀取端 `scripts/tools/_lib_tenant_state.py` |
| `da-crdecode`、`da-read` | `components/threshold-exporter/app/cmd/da-crdecode`、`components/da-read` |
| vendored yaml.v3 | `components/threshold-exporter/app/third_party/yaml.v3`（說明在同層 `README.md`） |
