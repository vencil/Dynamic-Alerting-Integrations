# tenant-api

> 多租戶 alerting 平台的**配置寫入 / 讀取 API**:RBAC 過濾的 CRUD、批次、async task,寫入會落成真實 git commit 或可審查 PR/MR——**零資料庫**。
>
> *GitOps-native, RBAC-scoped tenant config API. Writes become Git commits / reviewable PRs. No database.*

## 給誰看

這份是**元件層的技術文件**,依**文件型別**組織(不依組織角色——角色路徑在 [`docs/getting-started/`](../../docs/getting-started/)):

| 你是… | 看這裡 |
|-------|--------|
| **平台工程師 / 維運**(部署、設定 RBAC / 寫回 / 聯邦、接 oauth2-proxy) | 本 README(參考) + [QUICKSTART](QUICKSTART.md)(5 分鐘跑起來) |
| **API 整合 / 自動化**(CI 寫 config、拉 federation token) | 下方 [API 參考](#api-參考) + [QUICKSTART 的整合路徑](QUICKSTART.md) |
| **想自助改告警的租戶 / 領域專家**(人類,用 UI) | 不需碰這個 API → 用 **Tenant Manager portal**;入門見 [租戶指南](../../docs/getting-started/for-tenants.md) |

> 💡 **想先把它跑起來?** → **[QUICKSTART.md](QUICKSTART.md)**(`docker run` + `curl /me`,看到零 DB 的 RBAC 身分)。本篇是完整 endpoint **參考**。
>
> 認證不在這裡做——身分由前置的 **oauth2-proxy**(處理 SSO 登入的前置 proxy)sidecar 注入 header,本服務信任它。

## 這個服務做什麼 / 不做什麼

**做**

- 租戶 / 群組 / saved view 的 CRUD、批次操作、effective config 解析(含繼承來源鏈)
- 租戶**自助宣告式告警**(Custom Alerts):租戶從平台提供的參數化 recipe 產生合法告警,**不需寫 PromQL**(人類走 portal,自動化走 API)
- 租戶設定寫入時做 schema 驗證、交同 pod 的產生器容器判定(routing 與 domain policy 都由它判),再以 git commit-on-write 或開 PR/MR 寫回(群組、saved view 等 tenant-api 自己的紀錄寫進 state store,見[聯邦](#聯邦federation)一節表格下方的說明)
- 以 RBAC 對租戶列表 / 群組成員 / pending PR / async task 結果做**逐呼叫者**過濾
- 租戶聯邦:簽發短效 token 供租戶拉取自己的 metrics 子集、管理聯邦白名單與每租戶子集
- 維運硬化面:逐呼叫者限流、`X-Request-ID` 回拋、request body 大小與內容範圍驗證

**不做**

- **不做認證**——身分來自同一個 pod 的 oauth2-proxy 經 Unix socket 注入的 header(哪些 header 由 oauth2-proxy 設定檔決定);TCP port 不提供 API,只有 `/health`、`/ready`、`/metrics`([ADR-305](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §2、§3,見「兩個 listener」)
- **不做 schema 演化**——YAML schema 由 threshold-exporter 的 config 套件擁有
- **不做持久化 task store**——async task 存在記憶體,pod 重啟後消失(polling 收到 404 視為 task 遺失)。持久狀態只有聯邦 token 記錄與 tenant-api 自己的紀錄(群組、saved view、聯邦白名單與子集、AccountID 帳本),各存於一個 ConfigMap(單機為一個目錄),非資料庫
- **不做 PR / MR 合併**——建立後等人工 review,只追蹤狀態

## 架構速覽

- **chi router** + middleware 鏈(RequestID / Logger / Recoverer / Timeout);沒有路由的 404、方法不對的 405,以及回應尚未寫出時的 handler panic(500)與逾時(504)都回 JSON 錯誤信封(code、`request_id`;[#3226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3226),見 [hardening §2.5](../../docs/api/tenant-api-hardening.md)),不是 chi 預設的純文字或空 body;回應已開始寫出後的 panic 中斷連線,逾時則保留已寫出的回應;**不用 `RealIP`**——它會用 client 送的 `X-Forwarded-For`/`X-Real-IP` 覆寫 `RemoteAddr`(可偽造),故保留真 TCP peer(ADR-305)
- **`X-Request-ID` 回拋**:把 request id 寫回 response header,方便對應後端 log
- **逐呼叫者限流**:sliding-window,預設 100 req/min/caller,可關閉
- **RBAC**:`_rbac.yaml` 定義 group → tenant → permission,熱重載(預設 30s)。**未設 `--rbac`、或檔案沒有任何規則**(打錯字/空檔)→ **拒絕所有存取**(啟動 WARN;ADR-305 §7:沒有 open mode,也沒有恢復它的開關)
- **逐租戶授權**:群組 / view / batch / PR 列表 / task 結果的每個成員都再過一次 per-tenant RBAC
- **GitOps Writer**:schema 驗證 → 寫 YAML → `git commit`(operator email 當 author,service account 當 committer)
- **產生器容器判定每筆寫入**([ADR-203](../../docs/adr/203-conf-d-is-parsed-once.md) §3–§5,[#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)):凡是會改變 conf.d 檔案內容的寫入(`PUT /tenants/{id}`、custom-alerts `PUT`、tenant／group 批次,直寫與 PR 兩種模式、同步與 async),在寫入鎖之下、commit 之前,把「要寫入的 base commit + 每個檔的完整新內容」送給同 pod 的產生器容器(`da-tools generator-service`,經 Unix socket,`--generator-socket` 必填),由它對寫入後的整棵樹跑 `generate-routes --validate --strict`;通過才 commit。直寫模式的 base 是鎖下的 HEAD,PR 模式是分支起點;批次整批一次判定。期限:送出請求剩餘的時間(`deadline_ms`;async 批次從 task 開始起算 `--write-timeout`)。驗的和寫的必須是同一份:回應的 base commit、每個檔的 sha256 與部署端 policy 檔(`--deploy-policy`,與產生器的 `--policy` 同一份)的 sha256 都要相符,不符就重驗一次,仍不符(或剩餘時間不夠重驗)回 429;commit 也只落在判定的那個 base 上(直寫時判定期間 HEAD 被外部 commit 移動 → 409,不 commit),且 staging 後 index 的內容須與判定的位元組相同(`.gitattributes` 改了內容 → 422 `normalized`)。`PUT` 內容與現有檔案、也與 HEAD 裡的那份都逐位元組相同時直接成功,不問產生器(只有工作目錄相同、尚未 commit 時照常判定並 commit)。結果對應:有 finding → 422 `GENERATOR_FINDINGS`(列出 finding,與這次寫入的檔／租戶相關的排前面並標 `related`;時間夠時再判一次寫入前的 base,標出 `pre_existing`;不相關的 finding 只給對所有租戶有寫入權限的呼叫者看,其他人只看到數量);產生器這次沒能判定 → `reason` 為 `busy`／`deadline`／`git_read`／`mismatch`／`no_time` 時 429 `GENERATOR_BUSY`(帶 `Retry-After`;#3202 前為 `GENERATOR_REJECTED`),`memory`／`incomplete`／`too_large`(整批寫入後的檔案太大,請拆批;或判定結果——含要求的 conf.d 切片——超過產生器的 `--max-result-bytes`,#4570)／`invalid_request`、`normalized`(git 屬性——`.gitattributes` 的 eol 或 text——在 staging 時改了檔案內容,commit 的位元組不會是判定過的那份;git 設定裡有 filter／diff／merge driver 時 tenant-api 拒絕啟動與寫入,見 [hardening §3.11](../../docs/api/tenant-api-hardening.md),[#3175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3175))時 422;產生器不可用 → 503 `VALIDATOR_UNAVAILABLE`(連不上、逾時無回應、回應無法解析、找不到 da-read 或 da-guard、版本太舊)或 `POLICY_UNAVAILABLE`(部署端 policy 檔不可用),原因在 `reason`。`GENERATOR_REJECTED`、`GENERATOR_BUSY` 與 503 都只回 code、`reason` 與固定說明,細節只寫進 server log(訊息可能含路徑、例外內容或其他租戶的檔名,不回給 client);不認得的 reason 一律顯示 `unknown`。任何拒收都不寫入、不 commit、不留暫存
- **衝突偵測**:寫入後比對 commit 的 parent 與寫入前的 HEAD;若期間被外部 commit 移動 → 回 409
- **租戶檔解析**:一個租戶的設定檔可拼成 `<id>.yaml` 或 `<id>.yml`(副檔名大小寫不敏感),讀取與寫入都解析**同一個實際檔案**——寫入落在既有檔上,只有全新租戶才用 `.yaml` 預設拼法。同一個 id 被兩種拼法同時宣告時 **fail-loud**:`GET`／`PUT`／diff／custom-alerts 只看檔名就回 409；`/effective` 則在兩個檔都確實宣告這個租戶時才回 409,另一個拼法是 `tenants: {}`、只宣告別的租戶、解析不了、dangling symlink 或指向目錄的 symlink 時照常回 200(判定用 exporter 同一支 walker)。兩者都是 409 `TENANT_FILE_AMBIGUOUS`(`/effective` 遇到非頂層兩種拼法的重複宣告時是 `TENANT_DECLARED_ELSEWHERE`;[#3202](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3202) 前是 `CONFLICT`),訊息只帶兩個基底檔名(如 `<id>.yaml`、`<id>.yml`),不含伺服器路徑([#2511](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2511))，`POST /validate` 回 200 `valid: false`，租戶清單整個以 500 失敗並指名兩個檔(與 threshold-exporter 的 `DuplicateTenantError` 同一立場,不做優先序猜測)
- **內容範圍驗證**:固定欄位走 struct validator,`Patch` / `Filters` map 走逐 key 規則,違反一次回完整清單
- **API 管理與 git 管理**([#3064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3064),breaking):tenant-api 只管理檔案(依檔名找到的 `<id>.yaml`)是「API 形狀」的租戶——只有一份 YAML document、`tenants:` 只宣告這個租戶且 id 等於檔名、頂層與 `tenants:` 底下沒有 anchor／alias／merge key／帶 tag 的 key(租戶自己段落裡面的 anchor／alias 不受限)。這種檔只屬於該租戶,`GET` 照舊回原文、`source_hash`、`custom_alerts`(`managed_by: "api"`),`X-DA-Base-Hash`(`PUT` 與 custom-alerts)照常使用。其他形狀(多租戶共用檔、檔名與 id 不同、多份 document、頂層 anchor、不是 YAML)是 git 管理:`GET` 只回 effective 結果與 `managed_by: "git"`、`git_managed_reason`,不回 `raw_yaml`、`source_hash`、`custom_alerts`,`/effective` 的 `source_hash` 也對任何呼叫者為空(帶 `source_hash_withheld: true`);`PUT`、custom-alerts、批次、群組批次(兩種寫入模式)一律回 409 `TENANT_GIT_MANAGED`(批次是該筆結果的 code),`/diff` 同,`/validate` 回 `valid: false` 加 `code: TENANT_GIT_MANAGED`;請直接改 git。判定只有一份(`internal/confd/managed.go`):走 YAML 節點判形狀,再併入 exporter 解碼器讀到的 id 作為縱深防禦。完整契約見 [tenant-api-hardening §3.1](../../docs/api/tenant-api-hardening.md)
- **憑證遮罩**([#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)):租戶檔的 receiver 憑證(webhook / Slack / Teams / Rocket.Chat 的 URL、PagerDuty key、SMTP 密碼、整個 `http_config` / `tls_config` / header map,以及 Alertmanager 同類欄位)只給**對該租戶有寫入權限**的呼叫者看——判定與 `PUT /tenants/{id}` 的閘門是同一個述詞,所以看到遮罩的人一定不能 `PUT`。其他人在 `GET /tenants/{id}`(`raw_yaml`、`custom_alerts`)、`/effective`、`POST /diff` 看到的值是 `<masked: write permission required>`,回應帶 `masked: true`;`raw_yaml` 是重新序列化、**不含註解**的版本(註解掉的舊憑證也算憑證)。依 key 名比對、不限位置,所以同名但不是憑證的值(例如某個 `url`)也會被遮。租戶段落內用了 anchor / alias / merge key 時無法確定遮得乾淨,`GET` 改回空的 `raw_yaml` 與 `custom_alerts` 加 `raw_yaml_withheld: true`,`/diff` 回 422 `MASKED_PREVIEW_UNAVAILABLE`。git 管理的租戶(見下方「API 管理與 git 管理」)任何人都拿不到原文,`/effective` 的 `source_hash` 也對任何人為空並帶 `source_hash_withheld: true`。遮罩後的 `/diff` 對兩側的遮罩版本比對,只改憑證的提案 `has_diff` 為 `false`;提案超過租戶文件大小上限或 request body 上限回 413。`PUT` 的 body 只要有任何值解碼後等於這個佔位字串就回 400(`/validate` 回 `valid: false`),避免遮罩後的內容被寫回蓋掉真值。被遮罩的人拿到的 `source_hash` / `merged_hash` 是空字串(否則可離線驗證猜測的憑證);key 帶 `!!str` 以外的明確 tag 也算無法確定遮乾淨。完整說明見 [tenant-api-hardening §3.7](../../docs/api/tenant-api-hardening.md)
- **Routing 與 domain policy 只由產生器判**(**breaking**,[#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903),[ADR-203](../../docs/adr/203-conf-d-is-parsed-once.md) §4):tenant-api 不再自己讀 `_domain_policy.yaml`、不再自己判 routing。domain policy 違規(含 `require_critical_escalation`)、receiver 形狀、不是 mapping 的 `_routing`、matcher 或 `group_by` 的值、產生器不讀的鍵,以及 `_domain_policy.yaml`／`.yml` 讀不了,都是產生器對寫入後整棵樹回報的 finding,回 422 `GENERATOR_FINDINGS`(見上一項),直寫與 PR 模式、`PUT` 與批次都一樣;不再有 403 `POLICY_VIOLATION`、tenant-api 自己判 policy 時的 503 `POLICY_UNAVAILABLE`,PUT 這幾類也不再回 400 `INVALID_BODY`。critical 告警可能被提早攔走的警告(產生器的 WARN)不會擋寫入,也不再附在回應的 `warnings`。Go 端只留一項 400:receiver 憑證欄位是遮罩佔位字串(`INVALID_BODY`,見上方「憑證遮罩」)。扁平鍵 `_routing_receiver_type` 與其他產生器不讀的 `_routing*` 鍵由鍵的判決擋下(見下一項,[#2983](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2983))
- **寫入回應附上鍵的判決**（[ADR-205](../../docs/adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §5）：寫入對象租戶的 error 級 finding（沒有讀取端讀的鍵）擋下寫入，回 400 `BAD_REQUEST`；判決未完成也擋下（`key_verdict_*`，時間不夠可重試）；產生器沒回判決回 503（**breaking**，見 [tenant-api 安全強化](../../docs/api/tenant-api-hardening.md) §3.9）。其餘的 finding 以 `key verdict:` 開頭的行加進 `warnings`。tenant-api 自己的鍵驗證不再判「這個鍵有沒有人讀」。揭露規則：被寫入檔案裡、寫入對象租戶的 finding 一律顯示；同檔其他租戶的，只在呼叫者能讀該租戶時顯示；平台檔、profile 或沒被寫到的檔案上的，只給對所有租戶都有寫入權限的呼叫者，其他人（以及任何非同步批次的任務結果）只看到一行「有看不到的 finding」（log 只記數量與 kind，[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）。判決未完成時不轉述產生器容器的 `message`（可能帶平台路徑或 stderr）。
- **Async task**:worker goroutine 池跑批次,`/api/v1/tasks/{id}` polling
- **Path traversal 防護**:租戶 id 驗證拒絕 `..`、`/`、`\`
- **寫入套用 tenant id 規則**(ADR-202):寫入的 id 必須是 DNS-1123 label(小寫字母、數字與 `-`,首尾為字母或數字,長度上限見 `docs/schemas/tenant-config.schema.json` 的 `definitions.tenantId`)。`PUT`、`POST /{id}/validate`、custom-alerts `PUT`、聯邦子集 `PUT` 在 handler 先回 400,租戶 batch 則是該筆結果 `status: error`(整批拒收,見下方批次列);writer 的咽喉點 `gitops.guardTenantID` 對每個租戶寫入再判一次(`ErrInvalidTenantID`,`PUT` 等端點回 400),漏了 handler 那一關也寫不進去。讀取端點不套用,既有的不合規 id 仍可讀
- **瀏覽器跨來源的寫入回 403 `CROSS_ORIGIN_REFUSED`**（`net/http.CrossOriginProtection`，[#4831](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4831)）：`GET`／`HEAD`／`OPTIONS` 以外的方法，`Sec-Fetch-Site` 不是 `same-origin`／`none`、或沒有它而 `Origin` 的 host 不是請求的 `Host`，在路由之前拒收；兩個標頭都沒有的請求（非瀏覽器）照常。詳見 [tenant-api 安全強化](../../docs/api/tenant-api-hardening.md) §2.9
- **自帶輕量 Prometheus metrics**(無額外 client 函式庫依賴)、安全預設(header read timeout、1 MB body 上限、non-root 容器)

## API 參考

> 慣例:除 Health / Identity / Metrics 外皆需身分(oauth2-proxy header)。「權限」欄為該端點要求的 RBAC 動作;標「逐租戶」者會對每個受影響租戶再驗一次。路徑不帶 `{id}` 租戶的端點,`read` / `write` 指**至少對一個租戶**有該權限([#2520](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2520);只看呼叫者自己的規則,不看租戶是否存在),回應內容再由 handler 逐租戶過濾;標 `(*)` 的端點則要求規則寫了 `tenants: ["*"]`。

### Health / Identity / Metrics(無需認證)

| Method | Path | 說明 |
|--------|------|------|
| `GET` | `/health` | Liveness——永遠 200 |
| `GET` | `/ready` | Readiness——config 目錄無法存取（或啟用 human socket 時其自測失敗）回 503；body 只有 `status` 與固定的 `reason`，路徑與錯誤原文只進 server log（[#2811](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2811)） |
| `GET` | `/metrics` | Prometheus 文字格式 |

### 租戶配置

| Method | Path | 權限 | 說明 |
|--------|------|------|------|
| `GET` | `/api/v1/me` | 身分(不需授權) | 當前呼叫者的 email + groups + 命中他的規則摘要;沒有任何授權也回 200(空的 `permissions` / `accessible_tenants`),缺身分 401 |
| `GET` | `/api/v1/tenants` | read | 列出 RBAC 可見的租戶;設定檔存在但無法使用的租戶以**降級列**回傳(只有 `id` + `config_error`,見下方「降級列」),不再靜默消失;每筆的 `config_derived`(`silent_targets` / `maintenance_active`)見下方「依設定推算的狀態」;每筆帶 `managed_by`(`api` / `git`,git 時加 `git_managed_reason`),與 `GET /tenants/{id}` 對同一檔的判定相同,檔名與宣告 id 不同的檔標 `id_mismatch` 與 `metadata_incomplete`、不再是不帶任何標記的空列,可見性比照降級列(`unreadable` / `not_regular_file` 的降級列不帶這兩個欄位,[#3157](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3157)) |
| `POST` | `/api/v1/tenants/simulate` | 身分(不需授權) | 一律回 501 `SIMULATE_NOT_PROVIDED`：simulate 預覽是 threshold-exporter 的端點，本部署不提供；portal 的 simulate 小工具據此顯示「不提供」。只有 `POST`，其他方法仍是名為 `simulate` 的租戶（[ADR-305](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §5） |
| `GET` | `/api/v1/tenants/search` | read | 伺服端 search / filter / 分頁(`q` / `environment` / `tier` / `domain` / `expected_exporters` / `tag` / `page_size` / `offset` / `sort`;`expected_exporters=mariadb` 依種類比,宣告 `mariadb@east` 的租戶也命中,`expected_exporters=mariadb@east` 則要整個條目相同);與 `/tenants` 共用快照快取。回應頂層的 `config_derivation` 附推算時間,並列出解析失敗而被跳過的檔案(`parse_failed_files`) |
| `GET` | `/api/v1/tenants/{id}` | read | API 管理的租戶取得 raw YAML + `resolved_thresholds`;git 管理的(含 exporter 從別的檔服務、根目錄沒有以它命名之檔的 `no_own_file`,[#4623](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4623))只回唯讀的 effective 結果,不回 `raw_yaml`(見[加固文件](../../docs/api/tenant-api-hardening.md)「API 管理與 git 管理」)。`resolved_thresholds` 套根目錄的 defaults carrier、根目錄平台檔的 `tenants:` 區塊與租戶選用的 `_profile`,見下方「單一租戶端點與 conf.d 範圍」);`.yaml` / `.yml` 兩種拼法皆可解析,同一 id 兩種拼法並存回 409;對該租戶沒有寫入權限的呼叫者看到遮罩後的憑證(見上方「憑證遮罩」);`declared_elsewhere` 為 `true` 表示伺服器目前讀到的樹裡,有自己的檔以外的檔宣告同一 id——也就是 409 `TENANT_DECLARED_ELSEWHERE` 判的條件,判法同 `/diff`。它不保證寫入的回應:寫入可能先因別的原因被拒,PR 模式則以最新 base 判定(只是布林、不點名檔案;conf.d walk 跑不了時欄位不出現,[#3172](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3172)) |
| `GET` | `/api/v1/tenants/{id}/effective` | read | 沿 `_defaults.yaml` 鏈逐層合併租戶覆寫後的**設定**(對齊 `describe_tenant`),不是 exporter 會 emit 的值(見下方「單一租戶端點與 conf.d 範圍」)+ 繼承來源鏈 + 雙重 hash(`source_hash` / `merged_hash`,供變更偵測);值照原文保留,defaults 鏈、根目錄缺 `defaults:` 包裝、平台檔／profile／租戶檔值解析不了而 exporter 不送的,以及 profile 寫了卻不填入的 key,在 `not_served` 逐 key 標原因(過期 override 目前不標),defaults 鏈上 exporter 整份不讀的語法錯檔當空檔、列在 `chain_parse_failed`(仍回 200,[#2296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2296));同一 id 的兩種拼法都宣告該租戶時回 409;對該租戶沒有寫入權限的呼叫者看到遮罩後的憑證(見上方「憑證遮罩」) |
| `GET` | `/api/v1/tenants/{id}/versions` | read | 版本感知閾值的對帳([ADR-102](../../docs/adr/102-version-aware-thresholds-via-a-version-label.md)、[#716](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/716)):`declared`(exporter 實際送出的版本閾值版本,讀 Prometheus 的 `user_threshold`,不讀磁碟)、`observed`(Pod 現在帶的版本)、`orphaned`／`missing`,以及原因碼 `version_data`(`present`／`no_pods`／`pod_labels_absent`／`pods_unversioned`／`prometheus_unavailable`);只有 `present` 才判 `orphaned`／`missing`。Prometheus 查詢失敗回 200 + `prometheus_unavailable`(不是 502),沒設 `--federation-prometheus-url` 回 503。獨立端點,`/effective` 的磁碟讀取不因此依賴 Prometheus。用法見 [version-aware-thresholds §5](../../docs/scenarios/version-aware-thresholds.md) |
| `POST` | `/api/v1/tenants/{id}/recipe-preview` | read | would-fire 預覽:body `{recipe, scenario}`,回 `{alertname, supported, states, warnings}`。授權後才經 pod 內 socket 問 recipe-preview 容器(ADR-305 §5,它不讀身分);容器的時間是這次請求剩下的時間減 1 秒。`429 PREVIEW_BUSY`(`reason` busy／deadline／no_time)與 `503 PREVIEW_UNAVAILABLE` 帶 Retry-After;沒設 `TA_RECIPE_PREVIEW_SOCKET` 回 `503 PREVIEW_NOT_CONFIGURED` |
| `GET` | `/api/v1/audit/tenants/{id}/access-report` | platform admin(非 org-scoped) | 逆向存取稽核報告:列出「誰、經哪條規則、在什麼 org 條件下」能存取該租戶(每條規則的 org 閘門結果 `org_gate.outcome`;audit-only,不參與授權)。`?include=org_values` 展開 org 值、`?view=redacted` 去識別化投影;非 admin 恆定 403(防租戶枚舉)。redacted 視圖無法消除 grant 存在性本身的 org-membership 推論(value-pinned org rule 的 grant entry 即弱識別)。**⚠️ environments/domains 為 rule 原文照錄、約束租戶清單可見性與寫入、不阻擋 read-by-id**——受影響 grant 以機器可讀欄 `constraints_not_evaluated` 標示,稽核判讀勿當作存取邊界 |
| `POST` | `/api/v1/audit/tenants/{id}/access-report/dry-run` | platform admin(非 org-scoped) | what-if 稽核:body 送候選 `_rbac.yaml`(`{"candidate":{"rbac_yaml":"..."}}`),與 live 基準各算一份逆向報告並做結構化 diff(changed / added / removed;以 rule name 對齊,rename 呈現為 removed+added)。純模擬、不寫入;query 同上(`include` / `view`);orgs 沿用 live `_tenant_orgs.yaml`;候選解析失敗回 400 `CANDIDATE_INVALID`;非 admin 恆定 403(同上) |
| `PUT` | `/api/v1/tenants/{id}` | write | 寫入(驗證 → 產生器判定 → commit / PR),body 整檔取代租戶檔。只寫 API 管理的租戶([#3064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3064),**breaking**):git 管理的租戶(共用檔等)回 409 `TENANT_GIT_MANAGED`(在 `X-DA-Base-Hash` 之前判,PR 模式在最新 base 上判);租戶已有檔時必帶 `X-DA-Base-Hash`(`GET` 回的 `source_hash`),沒帶或過期回 409 `CONFLICT`,新增租戶不帶,PR 模式在最新 base 上比對([#5106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5106),**breaking**);body 也必須是 API 形狀,只宣告 `{id}`,否則 400;body 格式錯誤回 400;同一 id 兩種拼法並存回 409;租戶已由其他檔宣告回 409 `TENANT_DECLARED_ELSEWHERE`(見下方「單一租戶端點與 conf.d 範圍」);conf.d 有讀不了的項目時拒收(**breaking**,#2939,見 [API 硬化](../../docs/api/tenant-api-hardening.md) §3.8):別處有無法解析的 symlink(懸空、迴圈、路徑中段不是目錄)回 409 `TENANT_TREE_UNREADABLE`(在 git 修);tenant-api 那份 conf.d 有伺服器讀不了的項目(FIFO 等非一般檔、讀取失敗的檔、列不出的子目錄)回 500 `TENANT_STORE_FAULT`(在伺服器或 volume 修,兩種並存時回這個);要寫的租戶檔本身是這種 symlink(含指向自己的迴圈)時照常寫入、換成一般檔,本身讀不了或是 FIFO 時回 409 `TENANT_CONFIG_NOT_LOADABLE`(任何角色皆同);直寫模式下，租戶檔在 tenant-api 那份工作樹（含 index）與 HEAD 不同時（tenant-api 以外未 commit 的修改、staged、刪除、未追蹤的同名檔、`skip-worktree`／`assume-unchanged` 標記，或經 symlink 抵達時沿路連結或 repo 內目標被改；目標在 repo 外、巢狀 repo 或 submodule 內則不判；只擋進寫入鎖時已存在的不一致）回 409 `TENANT_FILE_DIRTY`（**breaking**，[#1535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1535)；固定訊息、不含路徑；`/validate`、`/diff` 同判；batch 為整批 422、該筆 `code: TENANT_FILE_DIRTY`），先在 repo 裡 commit 或捨棄再重試；直寫在 commit 推進 HEAD 之後才寫服務中的租戶檔，沒發布的寫入不動它；結果未知或發布後工作樹沒跟上（含程序被殺）時由 publish marker 記著，下一次寫入或重啟時在 HEAD 讀得到後先收尾（收尾前寫入失敗並指出 marker）（[#3173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3173)、[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)） |
| `POST` | `/api/v1/tenants/{id}/validate` | read | Dry-run 驗證,不寫入;依 `PUT` 的拒收順序判(#3062);git 管理的租戶回 `valid: false`、`warnings` 是 `PUT` 的 409 文字、`code: TENANT_GIT_MANAGED`(直寫模式;PR 模式只檢查 body)([#3064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3064));conf.d 有讀不了的項目時回 `valid: false`,`warnings` 與 `PUT` 的 409 `TENANT_TREE_UNREADABLE`／500 `TENANT_STORE_FAULT`／409 `TENANT_CONFIG_NOT_LOADABLE` 同一段文字(PR 模式只檢查 body、不讀樹,不預告這些拒收);request 的讀法與 `PUT` 相同([#4768](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4768),**breaking**):`X-DA-Base-Hash` 過期、或租戶已有檔卻沒帶時回 `valid: false`、`warnings` 是 `PUT` 的 409 文字、`code: CONFLICT`,兩行或格式錯誤回 `PUT` 的 400;PR 模式不判它 |
| `POST` | `/api/v1/tenants/{id}/diff` | read | 預覽 unified diff(標頭是 `current/<id>.yaml` / `proposed/<id>.yaml`,不含伺服器路徑);提議側是 `PUT` 要寫入的 body;`PUT` 會拒的回同一個狀態碼與 body(#3062),git 管理的租戶回 409 `TENANT_GIT_MANAGED`([#3064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3064));同一 id 兩種拼法並存回 409;租戶已由其他檔宣告回 409 `TENANT_DECLARED_ELSEWHERE`;conf.d 有讀不了的項目時回與它預覽的 `PUT` 相同的 409 `TENANT_TREE_UNREADABLE` 或 500 `TENANT_STORE_FAULT`;對該租戶沒有寫入權限的呼叫者拿到的是兩側都遮罩後的 diff(見上方「憑證遮罩」);request 的讀法與 `PUT` 相同([#4768](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4768),**breaking**):body 就是租戶 YAML,不論 Content-Type(不再收 `{"proposed":...}` JSON 信封),`X-DA-Base-Hash` 照 `PUT` 判——過期、或租戶已有檔卻沒帶時回 409 `CONFLICT` 加 `current_source_hash`,兩行或格式錯誤 400(PR 模式比對的是本機那份,可能落後 base);看到遮罩預覽的呼叫者帶 `X-DA-Base-Hash` 回 `PUT` 的 403(它拿不到 `source_hash`) |
| `POST` | `/api/v1/tenants/batch` | read + 逐租戶 write | 批次**部分合併** patch(只改指定 key、保留其餘 key 與註解,非整檔取代;逐筆 RBAC;`?async=true` 走 task 池)。**全有全無、一次 commit**([#2900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2900)):每筆 op 先過既有檢查(tenant id、寫入權限,再於寫入鎖內依序合併、驗證,後面的 op 判在前面 op 留下的樹上;整批套用後的樹再由產生器判一次),全部通過才把改到的檔一起寫入——直寫模式一個 commit,PR 模式一支只有一個 commit 的 PR/MR。任何一筆被拒就整批不寫:回 **422**,`status: rejected`,`results` 依請求順序逐筆列出,被拒的是 `status: error`(`message`、`code`),其餘是 `status: not_applied`;`summary` 如 `1 failed, 2 not applied`。非同步批次在執行時才判定,整批拒收時 task 為 `failed`、`error` 說明整批拒收,`results` 同上。批次在 `<git dir>/batch-worktrees/` 下另開的暫存 git worktree 裡套用與判定(直寫模式複製服務中 conf.d 的現況,PR 模式取最新 origin base),全部通過才在那裡 commit;直寫模式再以 compare-and-swap 把分支推進到該 commit,並只更新這批改到的檔。先推進分支、再更新工作目錄。保證範圍:讀者不會看到從未 commit 的內容——批次進行中、被拒、取消或中途失敗時看到的都是原狀;更新工作目錄的那一小段期間,可能看到這批的檔有的已是新版、有的仍是舊版,但都是已 commit 的內容。若在推進分支後、更新工作目錄前崩潰,下次啟動或下一次寫入取得寫入鎖後,會先把這批的路徑重設成分支上的內容(只動這批的 conf.d 路徑)。這個補救本身失敗時(例如 repo 損壞、取不到那個 commit),紀錄檔 `<git common dir>/tenant-api-batch-publish` 會保留,之後**每一次寫入都失敗**,直到補救成功;server log 的錯誤會指出這個檔——若它記的 commit 已不存在,先確認服務中的工作目錄與分支一致,再刪掉它。暫存 worktree 用完即刪,程序被殺留下的會在下次啟動時清掉。PR 模式在最新 base 上判出的拒收同樣是 422 逐筆結果(`code` 如 `FORBIDDEN`、`TENANT_DECLARED_ELSEWHERE`、`TENANT_CONFIG_NOT_LOADABLE`、`TENANT_TREE_UNREADABLE`、`CONFIG_DECODE_ERROR`),不開 PR、不留分支。PR 模式下,批次裡任一租戶已有待審 PR(或正在建立)時同樣整批 422,該筆 `code: PENDING_PR_EXISTS`([#5106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5106))。寫入後的樹有無法解析的 symlink(本批各筆的租戶檔除外)時,直寫與 PR 模式都整批回 422,每一筆沒有其他拒收原因的 op 帶 `code: TENANT_TREE_UNREADABLE`;tenant-api 那份 conf.d 有伺服器讀不了的項目時整批回 500 `TENANT_STORE_FAULT`(不是逐筆:問題不屬於任何一筆)(#2939,見 [API 硬化](../../docs/api/tenant-api-hardening.md) §3.8);要寫的租戶檔本身是 FIFO 等非一般檔、目錄或讀不了時,該筆 `code: TENANT_CONFIG_NOT_LOADABLE`;合併後的檔與原檔逐個 yaml.v3 節點比對,編輯以外的寫法(style、引號、tag、原文、anchor、別名所指)必須完全相同,被編輯的鍵解碼後也要是新值或已刪除,否則(重新輸出會連帶改到沒編輯的內容)拒收,同樣是 `TENANT_CONFIG_NOT_LOADABLE`,`config_error` 為 `not_round_trippable`([#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903),ADR-203 §4)。整批層級的失敗(寫入佇列滿 503 `WRITE_OVERLOADED`、worktree 停在 PR 分支 503 `TREE_NOT_ON_BASE`、取消或 git 逾時而分支沒動的 503、commit 失敗 500)都不寫入;唯一例外是推進分支回錯、又讀不回分支的 503「可能已寫入,請重新整理」([#3173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3173)),那時保留的 publish marker 會在下次寫入或重啟時把工作目錄帶到分支上。直寫模式的 409 有兩種:`CONFLICT`(`committed: false`)是批次執行期間 repo 被 tenant-api 以外的人改動,什麼都沒寫,重新讀取後重送;`BATCH_COMMITTED`(`committed: true`,帶 `commit`;#3202 前也是 `CONFLICT`)是整批**已經** commit,只是伺服器端收尾沒完成,先重新讀取確認,不要直接重送。每筆 op 另可帶 `unset: ["_routing"]` 刪除 key(接受任何閾值鍵、`_routing` 與已退役的保留鍵;刪掉閾值鍵就回到繼承來的值。`_routing_receiver_type` 是 tenant-api 以前會寫入的扁平鍵,產生器不讀,留在檔裡時這個租戶的其他寫入都會被 key 驗證擋下,所以要先刪掉它,[#2983](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2983);刪掉 `_routing` 即回到 `_routing_defaults` + profile,重新啟用被停用的路由;key 或租戶不存在時為 no-op:不寫入、不開 PR、不建立租戶)。每筆 op 另可帶 `maintenance`／`silent` 來開始、提早結束維護或靜默,或清掉已到期的設定:`{"action":"start","expires":"<RFC 3339>","reason":"…"}`(`silent` 另帶 `target`:`warning`／`critical`／`all`)、`{"action":"end"}`、`{"action":"clear_expired"}`。`expires` 必填、最多 30 天後;維護的每週 `recurring` 時段一律保留。拒收與 `NOTICE` 的條件見 OpenAPI 規格的這個端點。routing 與 domain policy 由產生器對整批套用後的整棵樹判:樹上任何會擋下的 finding 都讓整批拒收(422 `GENERATOR_FINDINGS`),包括 patch 沒碰到的租戶既有的違規 |

> **寫入回應**:`PUT /{id}` 回 `{"status","tenant_id"}`;PR 模式另含 `pr_url` / `pr_number`(CI 可據此取得待審 PR)。request body 直接送租戶 YAML,不需特定 `Content-Type`。

> **降級列(#1680)**:`GET /api/v1/tenants` 與 `/search` 對「conf.d 裡有這個租戶檔、但檔案無法使用」的租戶回一列 `{"id":"<id>","config_error":"<原因>"}`,其餘欄位全空——它的 metadata 是**未知**,不是「未標記」。`config_error` 的值是穩定契約:`unreadable`(stat/讀取失敗,例如斷掉的 symlink、權限不足)、`not_regular_file`(例如指向目錄的 symlink)、`malformed_yaml`(不是合法 YAML)、`invalid_config`(語法層面可解析為 YAML,但無法載入為租戶設定:結構不對、只有型別化解碼才會抓到的錯誤(例如重複的 key)、泛型解碼(解成 `any`)失敗的檔(#3063 起,例如顯式 tag 與內容不符的純量 `!!int abc`、未知頂層 key 內的重複 key;`/effective` 與路由產生器同樣不收),或宣告了非 UTF-8 的租戶 id——threshold-exporter 會整份跳過這種檔);健康的列沒有這個欄位。空檔視為可用(列出一列無 metadata 的租戶,與過去相同)。**只有**命中規則對 `environments` 與 `domains` **都不設限**的呼叫者看得到降級列——受限呼叫者看不到,因為該租戶真實的環境/域讀不出來,不能當成未標記放行;org 軸照常判定(組織清單來自 `_tenant_orgs.yaml`,不受壞檔影響)。`/search` 的 metadata 篩選(`environment` / `tier` / `domain` / `expected_exporters` / `tag`)不會命中降級列,`q` 仍比對其 `id`。`GET /api/v1/tenants/{id}` 對 `malformed_yaml` / `invalid_config` 的檔回 **200** 與同義的 `config_error`;API 形狀的檔另帶 `raw_yaml`、`source_hash`,讓編輯器仍能開檔修正。不是 YAML 的檔、共用檔等是 git 管理([#3064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3064)),不帶 `raw_yaml` 與 `source_hash`,寫入一律 409 `TENANT_GIT_MANAGED`,要在 git 修;exporter 不 serve 這種檔,所以**不帶** `resolved_thresholds`、`custom_alerts`、`validation_warnings` / `validation_notices`(不是空陣列——空陣列會被讀成「確定沒有」)。對這種檔的部分更新——`PUT /{id}/custom-alerts`、`POST /tenants/batch`、`POST /groups/{id}/batch`——一律拒絕且不寫入:前者回 409 `TENANT_CONFIG_NOT_LOADABLE` 並帶 `tenant_id`、`config_error`,batch 在直寫模式是該筆結果 `code: TENANT_CONFIG_NOT_LOADABLE`(整批 422 不寫)、PR 模式同樣是該筆結果、整批 422(判定以 PR 分支所依據的最新 origin base 為準)。須先修好租戶檔本身:只有 API 形狀的 `invalid_config` 租戶檔可以用整檔 `PUT /{id}` 整份覆蓋修回(#2373、#2405),git 管理的壞檔(不是 YAML、`tenants:` 不是 mapping 等)一律在 git 修;其他 `config_error`(讀不到、不是一般檔)能否以 `PUT` 修回取決於底層檔案狀態,不保證,必要時直接改 git。⚠️ API 形狀的現有檔,tenant-api 的 eol 檢查**解碼不了**它時,整檔 `PUT` 只接受**對所有租戶都有寫入權限**的呼叫者:命中一條 `tenants: ["*"]`、授予 `write`(或 `admin`)且不帶 `org-scope` / `environments` / `domains` 的規則——前綴樣式(如 `svc-*`)不算,帶 scope 限制的 `"*"` 規則不算。其他呼叫者回 400、檔案不動,訊息指明需要全租戶寫入權限,否則直接改 git。直寫模式下 `POST /{id}/validate` 的判定跟著呼叫者走;PR 模式的 dry-run 只檢查 body、不讀現有檔,所以反映不了這項限制(可能回 `valid: true`,實際 `PUT` 仍回 400)。放行時,eol 檢查把舊檔的 end-of-life recipe 用量當成**零**:body 不含 eol recipe 就放行,含了就擋——不會因為解析不了舊檔就放寬;解析得了的檔照實際用量比對;檔案存在卻讀不到(權限、I/O、指向目錄)則直接拒絕寫入。「解析不了」以 eol 檢查的解碼為準(只解碼 `tenants:` 區塊);不是 YAML 的檔是 git 管理,到不了這一步(#3064)。federation 的 orphan 偵測、啟動時的 registry 完整性檢查與寫入平面的檔案解析刻意**不看檔案內容**,壞檔租戶在這些平面仍算活著——所以 API 形狀的壞檔仍能以 `PUT` 修回來。

> **metadata 不完整(#2370)**:租戶的 metadata 是根目錄平台檔 `tenants.<id>._metadata` 與租戶檔 `_metadata` 的逐鍵合併(同鍵租戶檔贏)。tenant-api 讀不到根目錄平台檔(stat/讀取失敗或逾時)時,`GET /api/v1/tenants` 與 `/search` 的每個健康列只帶租戶檔自己的 metadata 值,並標 `"metadata_incomplete": true`;可見性比照降級列(只有命中規則對 `environments` 與 `domains` 都不設限的呼叫者看得到),`/search` 的 metadata 篩選不會命中,`q` 只比對 `id`。平台檔可讀時，只有兩種列仍帶這個欄位(可見性同樣比照降級列):租戶檔自己的 `_metadata` 解碼不了;或檔案是 git 管理、且檔內沒有宣告這一列的 id(`id_mismatch` 等,[#3157](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3157))。寫入判定在平台檔讀不到時只用租戶檔的 `_metadata`。

#### 依設定推算的狀態(`config_derived`)

`GET /tenants` 與 `/tenants/search` 的每個租戶帶 `config_derived`:`silent_targets`(會被靜音的 severity)與 `maintenance_active`。它回答的是「依 tenant-api 手上這份 conf.d,threshold-exporter 會 emit 什麼」,**不是**從 Alertmanager 或線上 exporter 觀測到的狀態——rollout 有時間差,conf.d 範圍也不同(見下方「單一租戶端點與 conf.d 範圍」)。UI 文案標「依設定推算」。

- **同一份計算**:config 由 `config.LoadDirAt`(exporter 的冷載入,以載入當下的時點決定 `expires:`)取得,狀態由 `OperationalStatesAt(now).ByTenant` 在每次請求時判讀,所以 `expires` 以請求當下為準。舊的 `silent_mode` / `maintenance` 欄位是租戶檔裡的原始值(`disable` 也是非空字串),不代表狀態。
- **快取**:載入結果放在快照快取裡,不是每個請求都重載。載入只在**不必等待**就拿得到 GitOps writer 的鎖時進行,所以不會讀到寫入進行中的樹,讀取也不會等寫入;單次載入持鎖有時限,超時(例如讀到會卡住的檔案)就放開鎖、回傳不帶 `config_derived` 的清單,並在卡住的那次返回前不再開始新的載入。writer 每段寫入結束時(成功或失敗)會把快照標為過期,**過期的快照不會再被當成已知狀態回傳**:writer 正在寫入時,尚未過期的快照照常回傳(`config_loaded_at` 標出它的時間,可能超過 TTL),已過期的則回傳不帶 `config_derived` 的清單;同一時間只有一個請求在重載,其他請求等它的結果,不會把「另一個請求在重載」誤判成「寫入進行中」。PR 模式下,工作樹不在 base branch 上、或有 loader 會讀到的未提交變更(已追蹤檔案的修改,或未追蹤的 `.yaml`/`.yml`)時(例如 PR 寫入後切回 base 失敗),不推算、不快取,各租戶不帶 `config_derived`;其他未追蹤檔案(如寫入中斷留下的暫存檔)不影響。沒有推算時,原始的 `silent_mode` / `maintenance` 也不回傳。API 以外的變更(git pull、ConfigMap 更換)最慢在 TTL 到期後生效——tenant-api 沒有 conf.d watcher。
- **解析失敗的檔案**:exporter 會跳過無法解析的檔案,這些租戶沒有 `config_derived`(根目錄的租戶檔以上方的降級列出現)。`/tenants/search` 的 `config_derivation.parse_failed_files` 列出這些檔案,讓呼叫端分得出「檔案壞了」與「沒有這個租戶」;子目錄的檔案與 `_` 平台檔只出現在這裡。
- **誰看得到什麼**:只有不受限的呼叫者(規則對 org、environments、domains 都不設限的 platform admin)拿到相對於 conf.d 的完整路徑,以及載入失敗時 loader 的原始訊息(`load_error`,已去掉伺服器上的絕對路徑)。其他呼叫者的 `load_error` 是固定字串,不含任何檔名或租戶 id;`parse_failed_files` 只給檔名(不含目錄),且只列出呼叫者依降級列規則看得到的租戶的檔案,其餘不列也不計數(#3123:不再有 `parse_failed_hidden`)。conf.d 整份載入失敗(例如同一租戶宣告在兩個檔)時,各租戶不帶 `config_derived`。

#### 單一租戶端點與 conf.d 範圍

- **平台檔的 `tenants:` 區塊**:根目錄平台檔(`_` 開頭、非未被選用的 defaults carrier,例如 `_platform.yaml`)的 `tenants.<id>` 是平台替該租戶設的預設值。`GET /{id}` 的 `resolved_thresholds` 與 `/effective` 都套用它,規則與 exporter 的 `/metrics` 相同:租戶檔逐 key 優先、平台檔不能建立租戶、多個平台檔依檔名排序後者優先(#2019、#2208)。唯一刻意的差異是 `_metadata`:這兩個端點沿用 `/effective` 的規則,不繼承平台檔替租戶設的 `_metadata`;`/metrics` 的 metadata 則會帶入。`GET /{id}` 沒有 metadata 欄位,所以目前看不到這個差異。租戶檔寫舊拼法(如 `mysql_cpu`)、平台檔寫新拼法(`mysql_threads_running`)時,生效的是平台值(與 `/metrics` 相同),`validation_notices` 會說明租戶的值沒有套用,並提示改成新拼法。子目錄的平台檔、隱藏檔、無法解析的平台檔都不套用。
- **驗證只判租戶自己寫的 key**:`validation_warnings`(寫入這份檔會被 tenant-api 自己的值檢查擋的原因)與寫入驗證只看租戶檔本身;「這個鍵有沒有人讀」(未知 key、懸空的 `_critical` 等)GET 不回報,由寫入時的鍵判決擋下,要先看用 `da-tools explain-keys` 或 CI 的 validate-config([ADR-205](../../docs/adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §11)。平台檔替該租戶設的 key 有值的問題(`expires:` 格式錯、未知 `_profile`、錯誤的 version label、舊拼法)**不擋寫入**,改以 `validation_notices`(寫入回應的 notices 同)回報,訊息帶 `platform file <檔名>, entry tenants.<id>:`(檔名是相對 conf.d 的檔名,不含伺服器路徑),要到那個平台檔修(#2208)。
- **展開 `_profile`**:`GET /{id}` 的 `resolved_thresholds` 與寫入驗證都照 exporter 的 `/metrics` 展開租戶選用的 profile(#1385):profile 定義在根目錄平台檔的 `profiles:`(`_profiles.yaml`、defaults carrier 或其他根目錄 `_` 檔;子目錄的檔、未被選用的 carrier、無法解析的檔都不算),多個檔定義同名 profile 時依檔名排序、逐 key 後者優先;選用的是租戶檔的 `_profile`,沒寫才用平台檔 `tenants:` 區塊替它選的。優先序:租戶檔 > 平台檔 `tenants:` 區塊 > profile(只補缺)> defaults;profile 不會補 `optional_overrides` 宣告而無平台值的 key。profile 讀自同一次有時限的根目錄讀取,不另外讀檔。
- **profile 的問題不擋寫入**:租戶的 `_profile` 指向任何根目錄平台檔都沒定義的名字,仍回 unknown profile(與過去相同,擋寫入);有定義的不再誤報。profile 補給租戶的那些 key 有值的問題(`expires:` 格式錯、錯誤的 version label、宣告而無平台值的 key)**不擋寫入**,改以 `validation_notices` 回報,訊息帶 `platform file <檔名>, profile "<名稱>"`,要到那個檔修;沒有讀取端讀的 key(未知 key、懸空的 `_critical`)由鍵的判決報,不在這裡([ADR-205](../../docs/adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §6、11)。值本身無法解析(例如 `abc`)與租戶檔相同:不報,解析時退回 defaults。exporter 對這兩類情況(未知 profile、宣告而無平台值的 key)寫的 WARN,tenant-api 不寫進自己的 log——同樣的資訊已在回應的 warnings / notices 裡。
- **讀根目錄平台檔有時限**:`GET /{id}` 會讀根目錄所有 `_*.yaml` / `_*.yml`。讀取進行中才進來的 `GET /{id}`(不論哪個租戶)共用那一次讀取,看到的是**那次讀取開始時**的檔案內容——讀取開始後才改寫的平台檔,這些請求看不到;這個過期時間窗最多等於那一次讀取的耗時,上限是讀取逾時。讀取結束之後才開始的請求一定重讀,讀完的結果不保留。讀不完(例如卡住的掛載;名為 `_x.yaml` 的 FIFO 自 [#2939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2939) 起不開不讀,不會卡住)時回 500 `INTERNAL_ERROR`(固定訊息,不含路徑),一次卡住的讀取只佔一條 goroutine,不會隨並發請求數增加;卡住的那次讀取返回前,之後的 `GET /{id}` 立即回 500;刪掉那個檔不會解除,要讓讀取返回或重啟 tenant-api。
- **只認 `<id>.yaml` 租戶檔**:tenant-api 以 conf.d 頂層的 `<id>.yaml`(或 `.yml`)認租戶檔。宣告在其他檔(子目錄檔,或頂層共用檔的 `tenants:`)的租戶,`GET` 回 200 的唯讀 effective 結果(`managed_by: "git"`、`git_managed_reason: "no_own_file"`;列表也列出它,[#4623](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4623))、`PUT` 回 409 `TENANT_DECLARED_ELSEWHERE`(batch 見下),不會寫進 `<id>.yaml`;custom-alerts 只接受既有的 `<id>.yaml`,沒有這個檔時回 404——同一 id 出現在兩個檔,exporter 會拒收整份設定(#2078)。`<id>.yaml` 已存在但沒宣告任何租戶(例如 `tenants: {}`)時仍是 API 形狀:`GET` 回 200 並顯示該檔內容,`PUT` 會把這個 id 寫進去;`<id>.yaml` 只宣告了另一個 id 時是 git 管理(`id_mismatch`,見上方「API 管理與 git 管理」):`GET` 只回 effective 結果,`PUT` 回 409 `TENANT_GIT_MANAGED`。檔名與宣告的 id 不同、或一個檔宣告多個租戶的樹,`da-tools validate-config` 的 `tenant_file_name` 列報 FAIL(#3157),在 CI 就擋下。`<id>.yaml` 與另一個檔都宣告同一 id 時,那棵樹 exporter 本來就不收,連更新 `<id>.yaml` 也回 409,要先移除另一份宣告;`GET` 以 `declared_elsewhere: true` 標出(#3172)。`<id>.yaml` 存在但沒宣告這個 id、只有別的檔宣告時,旗標也是 `true`:那不是重複宣告,exporter 照常從別的檔載入,但寫入守衛一樣不讓 id 寫進 `<id>.yaml`。batch(直寫與 PR 模式皆然)遇到以上任一情況都不回 409,而是整批回 422(不寫入),該筆結果帶 `status: error` 與 `code: TENANT_DECLARED_ELSEWHERE`。回應不含宣告它的那個檔名。這個判定每次寫入都掃描整棵 conf.d,掃描有時限;掃描失敗或逾時時不寫檔:`PUT` 等端點回 500 `INTERNAL_ERROR`(固定訊息);batch 在判某一筆時掃描失敗(PR 模式,或直寫模式判 op 時)整批回 422、該筆 `code: INTERNAL_ERROR`;直寫模式把 conf.d 複製進暫存 worktree 時就失敗(例如建不出複製的目錄)則不寫入,同步的 batch 回 500 `INTERNAL_ERROR`(通用的內部錯誤訊息),非同步的 batch 則任務以 `failed` 結束。複製不判斷項目能不能讀:FIFO 等非一般檔、讀取失敗的檔在暫存 worktree 裡是指向原項目的 symlink,列不出的子目錄不複製,這些由寫入後整棵樹的判定拒收(500 `TENANT_STORE_FAULT`,#2939)。若是 conf.d 裡有讀取會卡住的檔(例如卡住的掛載),刪掉那個檔不會解除,要重啟 tenant-api;名為 `*.yaml` 的 FIFO 自 #2939 起不開不讀,不會卡住。子目錄檔在 ConfigMap 部署本就不生效——[扁平組裝](../../docs/integration/gitops-deployment.md#3-configmap-assembly)會丟掉子目錄檔並 WARN。`/effective` 遞迴掃描整棵樹,找得到這些租戶;同一 id 被兩個以上的檔宣告時回 409 `CONFLICT`。訊息依 walker 回報的**前兩個**宣告檔決定:兩個都是頂層的 `<id>.yaml`／`<id>.yml` 時帶這兩個基底檔名,否則(子目錄檔——含子目錄內兩種拼法並存——或共用檔的 `tenants:`)是固定文字、不含檔名;完整路徑只進 server log(#2511)。有第三份以上的宣告時,訊息可能只列兩個拼法、不提其餘的檔,也可能因走訪順序而是固定文字。`/effective` 的其他內部錯誤(例如 conf.d 根目錄不存在)回 500 固定訊息、不帶路徑;只有某個檔解碼失敗時保留解碼器原文(`parse defaults[i]: …`／`parse tenant: …`,不含路徑)。list 除了 `<id>.yaml` 租戶,也列出 exporter 服務、根目錄沒有以它命名之檔的租戶(`no_own_file`,#4623);子目錄檔解析失敗只出現在 `parse_failed_files`。
### Custom Alerts(租戶自助告警)

租戶從平台提供的**參數化 recipe** 產生告警(免寫 PromQL)。**人類請用 Tenant Manager portal 的 RecipeBuilder**(選 recipe、填參數、一鍵 commit);以下端點供**自動化 / 整合**直接呼叫。

| Method | Path | 權限 | 說明 |
|--------|------|------|------|
| `GET` | `/api/v1/tenants/{id}/metrics` | read | Metric 探索:回傳該租戶近期出現的 metric 名稱,供 RecipeBuilder 選取(伺服端強制鎖該租戶 label) |
| `PUT` | `/api/v1/tenants/{id}/custom-alerts` | write | 寫入該租戶的 custom-alert recipe 集合(base hash 走必填的 `X-DA-Base-Hash` 標頭,body 只有 `custom_alerts`,#4800;驗證後 commit,PR 模式開一支 PR/MR、回 `pending_review`,`X-DA-Base-Hash` 在最新 base 上比對,[#5106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5106));conf.d 有讀不了的項目時回 409 `TENANT_TREE_UNREADABLE` 或 500 `TENANT_STORE_FAULT`(同 `PUT /tenants/{id}`);租戶檔本身讀不了時回 409 `TENANT_CONFIG_NOT_LOADABLE` |

### 通知路由

| Method | Path | 權限 | 說明 |
|--------|------|------|------|
| `GET` | `/api/v1/tenants/{id}/routing` | read | 租戶檔自己寫的 `_routing_profile`、`_routing`,以及產生器容器合併後的結果、不寫時會繼承到什麼、能引用哪些 profile。回應不含憑證明文:寫出來的憑證換成標記 `{"kept": "<JSON Pointer>"}`;沒有寫入權限時換成遮罩字串,且不附 `source_hash`。路由裡用了 anchor／alias／merge key 時只給合併結果(`managed_by: git`、`yaml_indirection`),要改請到 git |
| `PUT` | `/api/v1/tenants/{id}/routing` | write | 整份取代 `_routing_profile` 與 `_routing`(`null` 為移除),原樣送回標記就保留原憑證。`X-DA-Base-Hash` 必填;收不收由產生器判定(422 `GENERATOR_FINDINGS`);PR 模式開 PR/MR。成功只代表已寫入檔案,Alertmanager 設定要重新產生並載入才生效 |

### 群組 / View

| Method | Path | 權限 | 說明 |
|--------|------|------|------|
| `GET` | `/api/v1/groups` | read | 列出群組(自動隱藏成員全不可讀的群組) |
| `GET` | `/api/v1/groups/{id}` | read | 取得群組(只列呼叫者讀得到的成員);帶 `source_hash`(寫入時當 `X-DA-Base-Hash` 送回,#4828)。hash 只涵蓋 label、description、filters,不含成員(#4839),所以看得到群組的人都拿得到,不再有 `source_hash_withheld` |
| `PUT` | `/api/v1/groups/{id}` | write + 逐成員 write | **建立**群組,或**修改**既有群組的 label、description、filters。建立時 `members` 必填、至少一個,每個須是可寫入的租戶 id、不得重複(#4801),且對每個都需 write,否則回 403 + 不足清單。⚠️ **breaking**(#4839):既有群組的 `PUT` 不收 `members`,帶了(含 `[]`)回 400 `INVALID_BODY`(violation 在 `members`),成員改用下面的子資源逐一增刪;修改保留現有成員,只需對至少一個現有成員有 write。所以帶 `members` 的 `PUT` 只會建立、不會覆寫同 id 的既有群組。id 已被看不到的群組佔用時回 409 `GROUP_ID_UNAVAILABLE`(換 id,勿重試)。可帶 `X-DA-Base-Hash`(#4828):label、description 或 filters 自那次 `GET` 後被改過、或群組已不存在時回 409 `CONFLICT`(帶 `current_source_hash`,群組已不存在時不帶),不寫入;不帶則不檢查。成功時回應帶新的 `source_hash` |
| `PUT` | `/api/v1/groups/{id}/members/{tenant}` | write(該成員) | 加入一個成員(#4839)。冪等:已是成員時同樣回 200、不寫入。需要對該租戶有 write(否則 403,只點名該租戶),且看得到群組(不存在或看不到時回與 `GET` 相同的 404)。`{tenant}` 依成員的同一條規則檢查(可寫入的租戶 id),不合回 400;群組已有 1000 個成員時回 400。不收 body 與 `X-DA-Base-Hash`。回應與 `GET /groups/{id}` 同形狀(寫入後的群組) |
| `DELETE` | `/api/v1/groups/{id}/members/{tenant}` | write(該成員) | 移除一個成員(#4839)。冪等:不是成員時同樣回 200、不寫入。權限、404 同上;`{tenant}` 照讀取規則檢查(凡能指名租戶檔的 id 都收,所以名稱早於 id 規則的舊成員也刪得掉,#4866),不合回 400。移除最後一個成員回 409 `GROUP_LAST_MEMBER`、不寫入——群組至少要有一個成員(#3123),要清空請刪除整個群組。回應同上 |
| `DELETE` | `/api/v1/groups/{id}` | write + 逐成員 write | 刪除;對**每個**現有成員都需 write(#1529;#4839 之後只剩刪除群組要求這一條)。沒有成員的舊群組只有不受限的 platform admin 看得到、刪得掉。`X-DA-Base-Hash` 同 `PUT`(#4828):label、description 或 filters 被改過時回 409 `CONFLICT`、不刪;成員的增減不影響 hash |
| `POST` | `/api/v1/groups/{id}/batch` | read + 逐成員 write | 對群組全成員部分合併 patch(只改指定 key、保留其餘;同步 / 非同步);`unset`、`maintenance`、`silent` 與 `POST /tenants/batch` 同義。每個成員展開成一筆 op(重複列的成員只算一次,#4801)、走與 `POST /tenants/batch` 同一條管線:patch 值檢查(違規 400)、逐成員 RBAC + domain policy;PR 模式整組合成**一支** PR(`status: pending_review`),不直接 commit 到 base branch(#2339)。與 `POST /tenants/batch` 相同**全有全無、一次 commit**:任一成員被拒就整批 422 `rejected`、不寫入;`results` 與 `summary` 只列呼叫者讀得到的成員,讀不到的成員被拒時同樣整批拒收。不存在的成員是 `skipped`,不使整批失敗;例外是 PR 模式下它已有待審 PR(或正在建立):同樣整批 422 `PENDING_PR_EXISTS` |
| `GET` | `/api/v1/views` | read(*,非 org-scoped) | 列出 saved view |
| `GET` `PUT` `DELETE` | `/api/v1/views/{id}` | read / write(*,非 org-scoped) | Saved view CRUD。view 沒有擁有者、不按租戶過濾,所以仍要求 `"*"` 權限([#2520](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2520));也不屬於任何組織,所以那條規則不能帶 `org-scope`,帶了一律 403;open mode 照舊可讀([#3160](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3160)) |

### Async / 事件

| Method | Path | 權限 | 說明 |
|--------|------|------|------|
| `GET` | `/api/v1/tasks/{id}` | read(限提交者) | Async task polling;task id 為 128-bit 隨機值,非提交者回與不存在相同的 404;結果以呼叫者當下的 RBAC 過濾 |
| `GET` | `/api/v1/prs` | read | Pending PR / MR 列表;不可讀的租戶自動隱藏,`?tenant=<id>` 依讀取租戶的規則驗 id(空值、`../x` 回 400),不可讀回空陣列;批次 PR/MR 須讀得到它涵蓋的每個租戶 |

### 聯邦(Federation)

讓租戶安全拉取**自己的** metrics 子集:平台維護白名單與每租戶子集,並簽發短效 token 供租戶向 read-path proxy 取數。

| Method | Path | 權限 | 說明 |
|--------|------|------|------|
| `GET` | `/api/v1/federation/policy` | read | 取得平台聯邦白名單(只有指標名、不點名租戶;租戶管理員挑自己的子集時要用) |
| `PUT` | `/api/v1/federation/policy` | admin(平台層級) | 更新白名單(新增 metric 會跑資料層 admission 檢查;軟性警告需 `force=true` + 理由才放行,理由記入該次寫入的 `state_write` 稽核事件 `notes`) |
| `POST` | `/api/v1/federation/tokens` | admin(對 body 的租戶) | 簽發短效 token(預設 4h);token 本體只在回應出現一次 |
| `GET` | `/api/v1/federation/tokens?tenant_id=<id>` | admin(對該租戶) | 列出該租戶未過期的 token 記錄(不含 token 本體) |
| `GET` | `/api/v1/federation/tokens/history?tenant_id=<id>` | admin(對該租戶) | 列出該租戶近期已撤銷或已過期的 token(新到舊;含結束時間、撤銷者),回 `best_effort: true`:盡力保存,不保證完整,也不是撤銷的證據。歷史 ConfigMap 不存在或沒有權限時回 503 `FEDERATION_NOT_CONFIGURED`,不影響簽發與撤銷 |
| `DELETE` | `/api/v1/federation/tokens/{id}` | admin(對該 token 的租戶) | 撤銷 token;最終一致,約 1–2 分鐘內隨設定同步生效。無權撤銷回與 token 不存在相同的 404 |
| `POST` | `/api/v1/federation/accounts/backfill` | admin(平台層級) | 替 conf.d 裡還沒有 `account_id` 的租戶一次配發(單一寫入);冪等,重跑不會配新號。回應列出這次配到號的租戶與已有號的租戶數。用途見 [tenant-log-query §2.1](../../docs/integration/tenant-log-query.md) |
| `GET` | `/api/v1/tenants/{id}/federation` | read | 取得該租戶的聯邦 metric 子集(讀 state store 的 `_federation.<id>.yaml`);無紀錄回空子集 |
| `PUT` | `/api/v1/tenants/{id}/federation` | admin | 更新該租戶的聯邦 metric 子集(需該租戶 admin;子集不得超出平台白名單);寫入 state store 的 `_federation.<id>.yaml` |
| `GET` | `/api/v1/tenants/{id}/federation/log-visibility` | read | 取得該租戶的日誌可見度選擇(讀 state store 的 `_log_visibility.<id>.yaml`);無紀錄回 `fields: null`,即平台預設的全部策展欄位;`selected_visible_fields` 是平台套用後每列會保留的欄位,tenant-api 不追蹤是否已套用 |
| `PUT` | `/api/v1/tenants/{id}/federation/log-visibility` | admin | 更新該租戶的日誌可見度選擇(需該租戶 admin;欄位只能從平台策展的可選欄位中挑,只會縮小不會擴大;`{"fields": null}` 回到預設,`fields` 鍵必填);由 Vector 的租戶投影在寫入時套用:log-projection 產生器下一次讀取時(預設每 30 秒)填進 Vector 設定,見 ADR-405 |

> 群組、saved view、聯邦白名單與子集、AccountID 帳本是 tenant-api 自己的紀錄,存在 state store(`--state-store`,見下方環境變數),**不在 conf.d、不產生 git commit 或 PR**([ADR-300](../../docs/adr/300-runtime-state-lives-in-a-configmap-state-store.md))。每次寫入記一筆結構化 `state_write` 事件(key、entity、author、notes)。寫入錯誤:持續撞上並行寫入回 409、store 連不上回 503(帶 `Retry-After`)、ConfigMap 將超過約 900 KiB 回 507。

> token 記錄存於 Kubernetes ConfigMap(由 Helm chart 預建)。濫用防線:每租戶同時最多 16 個有效 token + 每分鐘簽發上限,超出分別回 409 / 429。未設定簽章金鑰時,`/federation/tokens` 與 `/federation/accounts/backfill` 都不註冊。
>
> 已結束 token 的歷史([#4828](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4828))存在另一個 ConfigMap(`TA_FEDERATION_HISTORY_STORE`),不在 token store 裡:撤銷寫進 token store 之後才寫歷史,歷史寫入有逾時上限、失敗只記 warn 與計數,不影響撤銷或簽發的回應。保留期內可從歷史查回 token 屬於哪個租戶,但它與撤銷集是同一個寫入者寫的,**不能當證據**([ADR-406](../../docs/adr/406-detecting-a-silently-undone-federation-token-revocation.md))。

## 維運

### 限制與上限

| 項目 | 預設 | 可調 |
|------|------|------|
| 逐呼叫者限流 | 100 req/min | `TA_RATE_LIMIT_PER_MIN`(`0` 關閉) |
| Request body | 1 MB | `TA_MAX_BODY_BYTES` |
| Batch request body (tenants + groups) | 256 KiB | `TA_MAX_BATCH_BODY_BYTES` |
| 單一租戶文件 | 64 KiB | `TA_MAX_TENANT_DOC_BYTES` |
| 批次操作數 | 1–1000 / 次 | — |
| Search page_size | 1–500(預設 50) | — |
| Patch key / value 長度 | ≤ 256 / ≤ 1024 字元 | — |

### 限流回應格式

```json
{ "error": "rate limit exceeded for user@example.com; try again in 12s",
  "code": "RATE_LIMITED", "retry_after_s": 12 }
```

同步輸出 `Retry-After` header。不帶 query 的 `GET /health` / `/ready` / `/metrics` 永遠不限流;路徑以 chi 路由用的那一份比對,`/metric%73` 這類另一種拼法、其他方法(含 `HEAD`)與帶 query 的請求照常計數(#4799)。

錯誤回應的固定欄位之外，有些碼會在同一層帶自己的欄位（例如 `PENDING_PR_EXISTS` 的 `existing_pr_url`、`pr_number`）：每個碼可帶哪些欄位與型別宣告在 `internal/errcode/extra.go`，回應只送宣告過的欄位；新增欄位要先宣告，否則 `make error-contract` 失敗（[hardening §2.7](../../docs/api/tenant-api-hardening.md)）。

### 衝突語義

寫入時記錄 git HEAD;若 commit 的 parent 與寫入前 HEAD 不符(期間有外部 commit 落地)→ 回 409,呼叫者應 refresh 後重試。

state store 的寫入(群組、saved view、聯邦白名單與子集、AccountID 帳本)以 ConfigMap 的 `resourceVersion` 做 compare-and-swap:輸掉競爭會以最新內容重算後重試,重試用盡才回 409。

### 沒有 `_rbac.yaml` 時

未配置 `_rbac.yaml`、或檔內沒有任何規則時,所有端點拒絕存取(含讀取;ADR-305 §7,沒有 open mode)。單人 dev 也要放一份 `_rbac.yaml`,或用開發模式的驗證旁路(ADR-303)注入一個有規則對應的身分。

## 可觀測性

### Metrics(`/metrics`)

Prometheus 文字格式(`text/plain; version=0.0.4`)。「何時出現」寫「恆有」的,程序一起來就輸出(計數從 0 起);其餘只在條件成立時才有,沒有時整族不輸出。這張表由 `internal/handler/metrics_readme_parity_test.go` 對原始碼比對名稱、型別、label,對 `testdata/metrics.golden` 比對「值:」列出的 label 值。

| Metric | Type | 何時出現 | 用途 |
|--------|------|----------|------|
| `tenant_api_up` | Gauge | 恆有 | 值恆 1 |
| `tenant_api_uptime_seconds` | Gauge | 恆有 | 程序啟動至今秒數 |
| `tenant_api_requests_total` | Counter | 恆有 | API 請求總數 |
| `tenant_api_errors_total` | Counter | 恆有 | 回應狀態碼 ≥ 400 的請求數 |
| `tenant_api_writes_total{result}` | Counter | 恆有 | conf.d 的寫入嘗試數,依結果分。一次嘗試＝一次對 git／forge 的寫入動作:直接模式一次 commit,PR 模式一個分支加開 PR/MR;一個 batch(含 group batch、`?async=true` 的在 task 結束時記)不論幾個租戶都只算一次。`ok` = 2xx(含沒有變更);`conflict` = 409(repo 或租戶檔不在寫入需要的狀態,例如被同時改動、base hash 過期、租戶由別的檔宣告);`error` = 伺服器端失敗(5xx、429——直接寫入時 git／檔案失敗自 #1535 起回 500,也在此列——以及 forge token 權限不足回的 403、batch 已 commit 但沒收尾乾淨的 409 `committed: true`——這一種其實已寫入)。請求本身不合法、權限不足、被 route generator 判定有 findings 的 4xx 不算;client 斷線(請求自身的 context 已取消)後失敗的嘗試也不算(仍成功的照記 `ok`;逾時 `DeadlineExceeded` 是伺服器端的,照記 `error`)。async batch 的 task panic 不算(由 `TenantApiAsyncTaskPanicked` 涵蓋)。groups／views／federation 這些 state store 紀錄不是 conf.d,不算。值:`conflict` / `error` / `ok`(告警 `TenantApiWriteErrorsHigh`) |
| `tenant_api_rate_limit_rejections_total` | Counter | 恆有 | 被逐呼叫者限流擋下的請求數;限流關閉時恆 0 |
| `tenant_api_rate_limit_active_callers` | Gauge | 恆有 | 滾動視窗內仍有請求的呼叫者數(背景 sweeper 控管記憶體);限流關閉(`TA_RATE_LIMIT_PER_MIN=0`)時恆為 0。告警 `TenantApiReadHANeeded` 取它的 7 天平均,判斷讀寫拆分是否該重啟(ADR-304) |
| `tenant_api_federation_orphaned_tokens` | Gauge | 恆有 | 租戶已不在 conf.d、卻仍有效的聯邦 token 記錄數;非 0 照 [租戶下架 runbook](../../docs/internal/tenant-offboarding-runbook.md) 處理 |
| `tenant_api_federation_orphaned_subset_files` | Gauge | 恆有 | 已不在 conf.d、仍在 state store 留有 federation subset 紀錄的租戶數(名稱寫 files,實際按租戶計) |
| `tenant_api_federation_orphan_unread_files` | Gauge | 恆有 | orphan detector 最近一次讀到 conf.d 的那輪,讀不出租戶的檔數(threshold-exporter 拒收的租戶檔、讀不到或特殊檔、列不出的目錄、不會被走進的目錄 symlink)。非 0 時那一輪不判孤兒(被藏住的可能是活著的租戶),上面兩個 gauge 停在最後一次有判的那輪(還沒判過就是 0);修好這些檔後歸 0(#4609)。例外:只改權限(`chmod 000` 之類)、先前讀過的租戶檔,mtime 與大小不變;mtime 已超過 2 秒保護窗時,掃描可能沿用上次讀到的宣告而不重讀,這個 gauge 仍是 0、照常判定——它的租戶照舊算活著,不會被判成孤兒(mtime 還在保護窗內時會重讀,讀不到就照上面算進這個 gauge);重啟或檔案內容一改就會讀到(#4458) |
| `tenant_api_federation_token_history_write_errors_total` | Counter | 恆有 | 已結束 token 歷史的寫入失敗、逾時或 panic 次數(各記一筆 warn log)。撤銷與簽發不受影響;歷史可能少了那一筆——逾時的那次寫入仍可能在背景完成,所以這裡記的是「沒確認寫成」,不是「一定缺」([#4828](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4828)) |
| `tenant_api_federation_token_history_writes_skipped_total` | Counter | 恆有 | 因歷史 ConfigMap 不存在或 tenant-api 沒有權限而略過的歷史寫入次數。累計值,修好之後不會歸 0:非 0 只表示啟動以來曾經略過,要看現在是否仍未啟用,看它是否還在增加 |
| `tenant_api_federation_token_history_dropped_total{end_reason}` | Counter | 恆有 | 因該類筆數上限被擠掉的歷史筆數(撤銷與過期各自計上限),以及整份歷史超過約 900 KiB 時為了留在 ConfigMap 上限內裁掉的筆數(先裁最舊的過期紀錄,過期的裁完才裁撤銷);超過保留期自然淘汰的不算。值:`expired` / `revoked` |
| `tenant_api_scope_denied_total{axis}` | Counter | 恆有 | 被範圍擋下的決定數:某條規則匹配呼叫者與租戶(寫入面還要授予所求權限),但它的 environments/domains 或 `org-scope` 沒過、且沒有其他規則授予。值:`metadata` / `metadata_write` / `org` / `org_write`(`metadata` 是 list 面,`org` 涵蓋 list 與 read-by-id)。list 面每次列表對每個被藏起來的租戶各記一次,升級後或改標記後的跳升才是要看的訊號 |
| `tenant_api_config_reload_failures_total{component}` | Counter | 恆有 | 該設定重載解析失敗次數(失敗時沿用上一份正確設定)。值:`RBAC` / `federation-policy` / `groups` / `tenantorg` / `views` |
| `tenant_api_config_last_reload_successful{component}` | Gauge | 恆有 | 該設定最後一次重載是否成功;0 = 目前正用舊設定,或該 manager 沒接上 reload observer(起始值為 0「尚未確認」,接線時回放初次載入結果)。值:`RBAC` / `federation-policy` / `groups` / `tenantorg` / `views` |
| `tenant_api_policy_available` | Gauge | 恆有 | 1 = 產生器容器能判定寫入:scrape 時讀它的 `/v1/status`,`ready` 為真(部署端 policy 檔可用、有 da-read 與 da-guard、產生器不比 policy 要求的版本舊),且映像給鍵的判決、`capabilities` 含 `render`(#4570:每筆寫入都要 conf.d 切片);0 = 不能,或狀態讀不到(容器不可達),此時所有會改變檔案內容的寫入都回 503(告警 `TenantApiPolicyUnavailable`;只缺 `render` 時寫入同樣回 503,reason `generator_too_old`)。不再反映 repo 裡的 `_domain_policy.yaml`,也不再「沿用上一份可用內容」(#2903) |
| `tenant_api_async_task_panics_total` | Counter | 恆有 | 非同步批次(`?async=true`)的工作 panic 的次數;該 task 標為 `failed`(`error` 不帶 panic 內容),panic 與堆疊依 task id 寫進 log,worker 繼續處理後續 task。應維持 0(告警 `TenantApiAsyncTaskPanicked`) |
| `tenant_api_store_unreadable_entries{reason}` | Gauge | conf.d 掃描成功過一次之後 | tenant-api 自己那份 conf.d 裡伺服器讀不了、git 也記錄不了的項目數,依 walker 的 reason 分:`special_file`(設定檔名的 FIFO／socket／裝置檔)、`read_error`、`walk_error`、`stat_error`(例如權限不足;懸空、迴圈、路徑中段不是目錄這類無法解析的 symlink 不算)。scrape 時由 tenant-api 自己掃 conf.d(只分類、不解析內容,兩次之間有最短間隔,不會卡在 FIFO 上)。**還沒有任何一次掃描成功前不輸出**(未知不等於 0);之後掃描失敗時沿用上一次成功的值。非 0 時每一筆寫入都回 500 `TENANT_STORE_FAULT`;應維持 0(告警 `TenantApiStoreUnreadable`) |
| `tenant_api_store_scan_last_success_timestamp_seconds` | Gauge | conf.d 掃描成功過一次之後 | 上一列那次成功掃描的 unix 秒數;掃描失敗時不前進。tenant-api 在跑、這個值卻不存在或久未前進(超過規則設定的閾值)時,上一列的值不可信(告警 `TenantApiStoreScanStale`) |
| `tenant_api_base_sync_last_success_timestamp_seconds` | Gauge | PR／MR 寫回模式 | tenant-api 本地的設定 repo 上次確認與遠端 base 分支一致的 unix 秒數;0 = 啟動後還沒成功過。久未前進時讀取 API 回的可能是舊內容(每筆寫入自己先抓遠端的 base);原因看 log 的 `not brought up to the remote base`(告警 `TenantApiBaseSyncStale`) |
| `tenant_api_builtin_defaults_info{digest}` | Gauge | 恆有 | 這個 tenant-api 編譯進去的內建預設值表（平台出貨即啟用的閾值與平台值，寫入檢查與 `/effective` 墊在根層 `_defaults.yaml` 之下，[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)），值恆 1;`digest` 是表的摘要,與 threshold-exporter 的 `da_config_builtin_defaults_info` 同一種算法。與平台規則包帶的摘要不同持續 30 分鐘時觸發 `BuiltinDefaultsDigestMismatch`([#3831](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3831));tenant-api 較新時,靠內建層的寫入會通過檢查、exporter 卻不送那些列 |
| `tenant_api_dev_auth_bypass_active` | Gauge | 恆有 | 1 = `--dev-bypass-auth` 開著(僅限本機開發,正式環境須為 0) |
| `tenant_api_human_socket_up` | Gauge | 恆有 | 1 = 提供 API 的 Unix socket 回應了 readiness 自我探測 |
| `tenant_api_forge_circuit_state{provider}` | Gauge | PR／MR 寫回模式 | forge 斷路器狀態:0 = closed、1 = half-open、2 = open(forge 故障,寫入回 503) |
| `tenant_api_forge_pr_conflicts{provider}` | Gauge | PR／MR 寫回模式,tracker 同步過一次後 | 上次同步時處於 merge conflict 的 PR／MR 數 |
| `tenant_api_generator_rejections_total{reason}` | Counter | 恆有 | 產生器容器沒能判定而拒收的寫入數(`GENERATOR_REJECTED`／可重試的 `GENERATOR_BUSY`,#2903、#3202);全部未寫入。值:`deadline` / `memory` / `incomplete` / `git_read` / `busy` / `too_large` / `invalid_request` / `mismatch` / `no_time` / `normalized` / `key_verdict_no_time` / `key_verdict_deadline` / `key_verdict_memory` / `key_verdict_error` / `key_verdict_platform_file` / `render_config` / `unshippable`;`key_verdict_*` 是產生器放行、但鍵的判決沒判完而拒收的(ADR-205 §5),其中 `key_verdict_no_time`、`key_verdict_deadline` 可重試;`render_config`、`unshippable` 是要求產生器一併回傳 conf.d 切片時,render 設定檔被 da-guard 拒收、或樹切不成 ConfigMap 切片(#4570),都不可重試 |
| `tenant_api_generator_scrape_success` | Gauge | 恆有 | 1 = 這次 scrape 讀到產生器容器自己的 `/metrics` 並附在輸出最後(它只有 Unix socket,由 tenant-api 轉出:`da_generator_*`,含版本 `da_generator_build_info`、判定峰值記憶體 `da_generator_judgement_peak_rss_bytes`,告警 `GeneratorJudgementMemoryNearLimit` 讀它);0 = 這次讀取失敗(逾時 2 秒、連不上或讀取錯誤皆是),不附 |

### Request 對應

進到 router 的每筆 request 回 `X-Request-ID`(由 tenant-api 自行產生,不讀客戶傳入的值,#4798;net/http 路由前自己回的 400/431 沒有)。後端用結構化 JSON log 輸出,每行帶 `request_id`,5xx 升為 WARN;回報問題時附上此 id 即可 grep 後端 log。`TA_LOG_LEVEL` 控制 verbosity:設 `warn` 只留 5xx 的 request 行、`error` 一行不留,此時 2xx/4xx 的 id 查不到 request log 行(其他 WARN/ERROR 記錄仍可能帶它)。

## 設定

### 環境變數

預設欄寫的是**沒設這個變數時的實際值**;`(空)` = 空字串,意義寫在說明欄。每個設定(旗標、環境變數、型別、預設、說明)只在設定宣告表 `cmd/server/settings.go` 宣告一次,旗標的預設值與 `--help` 由它產生;本表由 `cmd/server/env_readme_parity_test.go` 對該表比對:變數名單兩向一致、預設值逐一相符。

⛔ **不認得的 `TA_*` 變數拒絕啟動**([ADR-203 §12](../../docs/adr/203-conf-d-is-parsed-once.md)):server 與 `state`／`config` 子命令解析完旗標後檢查環境,`TA_` 開頭卻不是本版會讀的變數(清單即設定宣告表裡的 `TA_*` 變數;表外的程式碼——含 `internal/`——不讀 `TA_*` 變數,由 `TestNoSettingIsReadOutsideTheTable` 守住)時點名並以結束碼 2 退出,與不認得的旗標相同。這通常表示映像比 Helm chart 舊。Kubernetes 為 Service 注入的變數不在此限，只放行這幾種確切形狀：`*_SERVICE_HOST`、`*_SERVICE_PORT[_<名稱>]`、`*_PORT_<n>_<TCP|UDP|SCTP>[_ADDR|_PORT|_PROTO]`，以及值是 `tcp://…` 這類的單獨 `*_PORT`（所以 `TA_METRICS_PORT=9090` 這種設定名照樣拒收）。

**基本**

| 變數 | 預設 | 說明 |
|------|------|------|
| `TA_CONFIG_DIR` | `/conf.d` | 租戶 YAML 目錄 |
| `TA_GIT_DIR` | (空) | Git repository 根目錄;空 = 同 `TA_CONFIG_DIR` |
| `TA_STATE_STORE` | (空) | **必填**。tenant-api 自己的紀錄（群組、saved views、federation 白名單與子集、AccountID 帳本）存放處：`configmap`（Kubernetes，正式環境）或 `dir`（單機，**僅供開發與 try-local**，見 [dir 模式的外部寫入者](#dir-模式的外部寫入者必須拿-flock)）。不放在 conf.d（[ADR-300](../../docs/adr/300-runtime-state-lives-in-a-configmap-state-store.md)） |
| `TA_STATE_CONFIGMAP` | `tenant-api-state` | `configmap` 模式的 ConfigMap 名稱（Helm chart 預建） |
| `TA_STATE_NAMESPACE` | (空) | 上述 ConfigMap 所在 namespace;空 = pod 自身 namespace |
| `TA_STATE_DIR` | (空) | `dir` 模式的目錄，必須在 `TA_CONFIG_DIR` 之外。⛔ 外部程序改其中檔案前必須先對 `$TA_STATE_DIR/.lock` 取得 exclusive flock，否則與 tenant-api 的寫入重疊時會被靜默覆蓋（窗口短且不可預測；[#1535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1535)） |
| `TA_RBAC_PATH` | (空) | `_rbac.yaml` 路徑;**不設**(且不帶 `--rbac`)= 拒絕所有存取。⛔ 設成空字串或只有空白、或 `--rbac=` 一律**拒絕啟動**([#2491](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2491)) |
| `TA_ADDR` | `:8080` | HTTP listen address |
| `TA_RECIPE_PREVIEW_SOCKET` | (空) | [recipe-preview](../recipe-preview/README.md) 容器的 Unix socket(ADR-305 §5);`POST /api/v1/tenants/{id}/recipe-preview` 授權後問它。空 = 那條路由回 `503 PREVIEW_NOT_CONFIGURED`。容器必須以同一個 uid 執行 |
| `TA_GENERATOR_SOCKET` | (空) | **必填**。產生器容器(`da-tools generator-service`)的 Unix socket;每筆會改變 conf.d 內容的寫入 commit 前都問它(ADR-203,#2903)。不設或只有空白就**拒絕啟動**。產生器必須以同一個 uid 執行、讀同一個 git repo |
| `TA_DEPLOY_POLICY` | (空) | 部署端 policy 檔(產生器 `--policy` 的同一份,唯讀掛載)的路徑;tenant-api 算它的 sha256 核對產生器判定時用的是同一份。空 = 產生器也不帶 `--policy`(兩邊須一致,否則寫入回 429 `mismatch`) |
| `TA_HUMAN_SOCKET` | (空) | **必填**:提供 API 的 Unix socket 路徑,同一個 pod 的 oauth2-proxy 把 `/api/` 轉到這裡;沒有就拒絕啟動。TCP(`TA_ADDR`)只有 `/health`、`/ready`、`/metrics` |
| `TA_LOG_LEVEL` | `info` | `debug` / `info` / `warn` / `error`;其他值當成 `info` |

**請求上限與逾時**

| 變數 | 預設 | 說明 |
|------|------|------|
| `TA_RATE_LIMIT_PER_MIN` | `100` | 逐呼叫者限流;`0` 關閉 |
| `TA_MAX_BODY_BYTES` | `1048576` | request body 上限(bytes) |
| `TA_MAX_BATCH_BODY_BYTES` | `262144` | **兩個**批次端點(`POST /tenants/batch`、`POST /groups/{id}/batch`)的 request body 上限(bytes)。比 `TA_MAX_BODY_BYTES` 緊,因為批次在持有 single-writer token 期間會把整個 body 反覆解析,超量會延遲其他租戶的寫入;group batch 更把同一個 patch 套用到每個成員。超量回 **413** (`code: PAYLOAD_TOO_LARGE`),訊息寫「at least N bytes」——只讀到 `limit+1`,精確長度結構上不可知 |
| `TA_MAX_TENANT_DOC_BYTES` | `65536` | 單一租戶文件的 parse 前上限(bytes)。量的是寫入路徑實際會解析的那份文件 —— 在合併路徑上那是**合併後的整份檔案**,不是請求裡的 patch |
| `TA_READ_TIMEOUT` / `TA_WRITE_TIMEOUT` / `TA_IDLE_TIMEOUT` | `15s` / `30s` / `60s` | HTTP server timeout(大批次 + 慢 git push 時可調高 write timeout)。已結束 token 歷史的單次寫入逾時是 5 秒與 write timeout 的四分之一取小,一次撤銷最多等兩次歷史寫入,不會吃掉超過一半的 write timeout |

**寫回(Git／PR／MR)**

| 變數 | 預設 | 說明 |
|------|------|------|
| `TA_WRITE_MODE` | `direct` | `direct` / `pr-github` / `pr-gitlab`。⛔ 前後空白先 trim,trim 後須逐字等於這三個之一(舊別名 `pr` 自 [#1594](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1594) 起不接受);大小寫敏感,不符者(含 `DIRECT`、打錯字、`--write-mode=` 空值、`TA_WRITE_MODE` 設成空字串)一律**拒絕啟動**,不會退回 `direct`;不設才是 `direct`([開發規範 §14](../../docs/internal/dev-rules.md)) |
| `TA_WRITES_NOT_DELIVERED` | `false` | `true` 表示沒有任何流程會把這台的寫入送到 threshold-exporter(Helm chart 的 `direct` 模式由 chart 設定)。`GET /api/v1/me` 會帶 `writes_not_delivered: true`,Portal 就不提供寫了也不會生效的維護／靜默操作 |
| `TA_WRITE_QUEUE_DEPTH` | `5` | 排在進行中那筆寫入後面、可等待的寫入數;再多的直接拒絕。`0` = 不排隊 |
| `TA_GIT_BASE_BRANCH` | `main` | PR／MR 模式的 base branch:讀取跟著它、變更從它開分支、PR／MR 以它為目標(設定 repo 的預設 branch 不是 `main` 時要設) |
| `TENANT_API_GIT_TIMEOUT` | `60s` | 單一 git 指令的期限(⚠️ 前綴是 `TENANT_API_`,不是 `TA_`) |
| `TA_GIT_FETCH_TIMEOUT` | `5s` | PR 寫入前在寫入鎖內 fetch 基準 branch 的期限;forge 變慢時快速回 503、放掉鎖 |
| `TA_GITHUB_TOKEN` / `TA_GITHUB_REPO` / `TA_GITHUB_API_URL` | (空) | GitHub PR 模式:token 與 repo(`owner/repo`)必填;API URL 供 Enterprise |
| `TA_GITLAB_TOKEN` / `TA_GITLAB_PROJECT` / `TA_GITLAB_API_URL` | (空) | GitLab MR 模式:token 與 project(`group/project` 或數字 ID)必填;API URL 供自託管 |
| `GIT_COMMITTER_NAME` / `GIT_COMMITTER_EMAIL` | (空) | service account 身分;空時 fallback 到 author |

**聯邦**

| 變數 | 預設 | 說明 |
|------|------|------|
| `TA_FEDERATION_KEY` | (空) | 簽發聯邦 token 的私鑰 PEM 路徑;空 = 聯邦 token 端點不註冊 |
| `TA_FEDERATION_STORE` | `tenant-federation-store` | 存放聯邦 token 記錄的 ConfigMap 名稱(Helm chart 預建) |
| `TA_FEDERATION_NAMESPACE` | (空) | 上述 ConfigMap 所在 namespace;空 = pod 自身 namespace |
| `TA_FEDERATION_TOKEN_TTL` | `4h` | 聯邦 token 效期 |
| `TA_FEDERATION_HISTORY_STORE` | `tenant-federation-history` | 存放已結束(撤銷／過期)token 歷史的 ConfigMap 名稱,與 `TA_FEDERATION_STORE` 同一個 namespace(Helm chart 預建);不存在或沒有權限時歷史功能停用、端點回 503,其餘照常 |
| `TA_FEDERATION_HISTORY_RETENTION` | `168h` | token 結束後在歷史裡保留多久。過了保留期的紀錄 API 不再回傳,但要等下一次歷史寫入才從 ConfigMap 刪掉;沒有寫入的期間,直接讀 ConfigMap 仍看得到它們(含 email) |
| `TA_FEDERATION_HISTORY_MAX_REVOKED` | `500` | 歷史最多保留幾筆撤銷紀錄(全部租戶合計,保留最新的) |
| `TA_FEDERATION_HISTORY_MAX_EXPIRED` | `500` | 歷史最多保留幾筆過期紀錄;與撤銷分開計,過期再多也擠不掉撤銷紀錄 |
| `TA_FEDERATION_PROMETHEUS_URL` | (空) | tenant-api 查詢的 Prometheus／VictoriaMetrics base URL(chart:`tenantApi.prometheusUrl`)。設了才有 `/tenants/{id}/versions`、`/tenants/{id}/metrics` 與聯邦准入檢查;空 = 前兩者回 503、不做准入檢查 |
| `TA_FEDERATION_HEARTBEAT_INTERVAL` | `5m` | 撤銷證據通道的存活 heartbeat 間隔;須遠小於 reconciler 的 30m 視窗 |

**身分與 RBAC**

| 變數 | 預設 | 說明 |
|------|------|------|
| `TA_OAUTH2_PROXY_CONFIG` | (空) | 同一個 pod 的 oauth2-proxy 所用的結構化設定檔(`--alpha-config`)路徑;tenant-api 讀其中的 `injectRequestHeaders` 決定 email、group 與各 claim 由哪個 header 帶來,形狀不符即拒絕啟動(見「身分 header 由 oauth2-proxy 設定檔決定」)。server **必填**;`config check` 可省略(不讀額外 claim) |

**本機開發(⛔ 不得用於正式環境)**

| 變數 | 預設 | 說明 |
|------|------|------|
| `TA_DEV_BYPASS_AUTH` | `false` | Unix socket 上的請求沒有身分、且 `Host` 是本機名稱(`localhost`、`*.localhost`、`127.0.0.0/8`、`::1`)時注入開發身分(身分物件,不是 header;TCP 不受影響;其他 `Host` 回 401,擋 DNS rebinding);在 Kubernetes 內啟動會 panic([ADR-303](../../docs/adr/303-dev-auth-bypass.md)) |
| `TA_DEV_BYPASS_EMAIL` | `dev@local` | 注入的身分 email |
| `TA_DEV_BYPASS_GROUPS` | `demo-admins` | 注入的 IdP group(逗號分隔;須在 `_rbac.yaml` 對得到租戶) |

時間長度(Go duration,如 `30s`、`5m`)與整數設定的值**不能用就拒絕啟動**,不會退回預設:解析不了(含 `65536x` 這種數字開頭的字串)、負值、不允許 `0` 的設定給 `0`(兩個 body 上限、單一租戶文件上限、git 與 fetch 逾時、歷史保留筆數),或 `TA_WRITE_QUEUE_DEPTH` 超過 `10000`,都以結束碼 1 退出並點名變數、值與預設。未設或只有空白 = 預設。同名旗標在命令列給負值或範圍外的值,與不認得的旗標同樣以結束碼 2 退出。⚠️ 先前這些值印 WARN 後退回預設,負的逾時則照收。

布林開關(上表預設為 `false` 的那幾支)的值是同名 flag 的**預設值**,一律以 `strconv.ParseBool` 解讀——與命令列走的是同一支解析器。接受 `1` / `t` / `T` / `TRUE` / `true` / `True` / `0` / `f` / `F` / `FALSE` / `false` / `False`;未設或只有空白 = 維持該 flag 自己的預設;**其餘任何值一律啟動失敗**,不會靜默退成 false——這幾支開關決定某道檢查跑不跑,打錯字若退成 false 就與「刻意關掉」無法區分([#1599](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1599))。⚠️ **`yes` / `on` 在 #1599 之前被當成 true,現已改為啟動失敗**;`t` / `T` 則相反,過去被靜默當成 false,現在是 true。

### RBAC YAML

```yaml
groups:
  - name: platform-admins
    tenants: ["*"]
    permissions: [read, write, admin]

  - name: db-operators
    tenants: ["db-a-*", "db-b-*"]
    permissions: [read, write]

  - name: viewers
    tenants: ["*"]
    permissions: [read]
```

每條規則的 `permissions` 至少要有一個值,且只能是 `read`、`write`、`admin`(大小寫須相符)。不寫、寫成 null 或空清單、或含其他值(例如 `readonly`)都是**載入錯誤**:啟動即 FATAL,hot-reload 則保留 last-good 並記 WARN。⚠️ **breaking**:先前這類規則照常載入、什麼都不授予,卻仍算命中呼叫者——列表端點會因此把該規則 `tenants` 涵蓋的租戶列給他,而以 id 讀取同一個租戶卻回 403。`docs/schemas/rbac.schema.json` 同樣拒收這些寫法。

上例的 `db-operators` 只拿得到 `db-a-*`、`db-b-*` 兩組租戶:`/tenants`、`/groups`、`/prs`、`/events` 等列表端點的路由閘門只要求**至少對一個租戶**有讀取權([#2520](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2520);先前要求 `tenants: ["*"]`,這類規則一律 403),列表內容由 handler 逐租戶過濾。閘門只看呼叫者自己的規則:規則列了不存在的租戶也過得了、拿到空列表,所以 200 / 403 不透露租戶存在與否;帶 `org-scope` 的規則在呼叫者沒有該 claim 時不算數。沒有規則(或沒有 `_rbac.yaml`)時一律拒絕。仍要求 `"*"` 的:views、`PUT /federation/policy`、`POST /federation/accounts/backfill`、`/audit/...`,而且這幾支的 handler 都要求那條 `"*"` 規則不帶 `org-scope`([#3160](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3160))。`/me` 只要求身分、不看授權:它只回呼叫者自己命中的規則,沒有任何授權(含零條規則的 MED-8)也回 200 與空的授權摘要。

支援以環境 / 域 metadata 做進一步過濾(細節見 `internal/rbac/` 註解)。三條範圍軸(metadata 讀、metadata 寫、org)**一律強制,沒有 shadow 模式**(ADR-305 §7):**沒標記該 metadata 的租戶**在限制該欄位的規則下**不可見、不可寫**;被擋下的決定計入 `tenant_api_scope_denied_total`。升級前以 `tenant-api config check` 對 `_rbac.yaml`、`_tenant_orgs.yaml` 與租戶設定樹列出「有範圍限制的規則 × 未標記的租戶」並補齊標記;它只讀設定、結果不依流量。

⚠️ 上述 `environments[]` / `domains[]` 在 #1597 之前**只約束 list 可見性**——一條 `environments: [dev]` 的規則,可以 PUT 一個它在清單裡根本看不到的 prod 租戶。#1597 把**同一條軸接上寫入平面**,並且是**兩處**判定:寫入前的租戶現況(pre-state),以及寫入後租戶會有的 metadata(post-state)——後者擋的是「一次寫入就把租戶改標到自己 scope 外」這條繞路。post-state 對 PUT 讀的是 body 提議的 `_metadata`;對 `POST /tenants/batch` 與 `POST /groups/{id}/batch`,凡 patch 寫到 `_profile` 的 op(#2830 之後它會決定 environment / domain;batch 不能寫 `_metadata`,見 #2859),讀的是租戶檔現況先疊同一租戶在本批中排在它前面的 op、再疊該 op 之後的結果,不通過時該筆回 `error`、整批不寫入(422)。PR 模式下,pod 本機樹只在啟動時同步、可能落後,所以本機樹上的判定只能提早拒絕;**權威判定在寫入鎖內、以 PR 分支所依據的最新 origin base 再做一次**,pre-state 與 post-state 都判,PUT 與 batch 皆然(#2857)。不通過時 PUT 回 403 `FORBIDDEN`(帶 `tenant_id`)、batch 回 422 該筆結果 `code: FORBIDDEN`(整批不寫),都不開 PR、不留分支。這次判定一律執行;被擋下時 `{axis="metadata_write"}` 只在最新 base 算出的 environment/domain 與本機判過的不同時才多記一筆(同一筆寫入不重複計數,org 軸不重記)。base 上的租戶檔讀不了時不當成越權,由後續的合併與驗證回它本來的錯誤。org 軸同樣以最新 base 的 `_tenant_orgs.yaml` 判定(讀不了時 PUT 回 500 `CONFIG_DECODE_ERROR`,batch 整批回 422、該筆結果 `code: CONFIG_DECODE_ERROR`);batch 的逐筆訊息不帶 op 索引;`POST /groups/{id}/batch` 的結果只列呼叫者讀得到的成員,讀不到的成員被拒時不具名(仍整批拒收)。

寫入平面的 metadata 軸計入 `tenant_api_scope_denied_total{axis="metadata_write"}`,與 list 平面的 `{axis="metadata"}` 分開。讀取平面(read-by-id)不綁 metadata 軸,故 `PermRead` 的 403 訊息刻意不提 environments/domains 這條建議——指向一個轉不動的旋鈕正是要避免的事。

⛔ **環境與 domain 標記只有平台管理員能變更**(ADR-305 §7):標記決定哪些規則的 `environments` / `domains` 涵蓋這個租戶,所以不論上述 scope 軸判定如何,一筆寫入若會**變更**租戶的 environment 或 domain(新增、修改、刪除都算;值不變不算;比的是上面同一套 metadata 讀法讀出的值,所以經 `_profile` 改到也算,建立一個帶標記的新租戶也算),而呼叫者不是平台管理員(一條 `tenants: ["*"]`、授予 `admin`,且不帶 `org-scope`、`environments`、`domains` 的規則;帶任一範圍限制的 `"*"` admin 都不算——標記決定其他規則涵蓋哪些租戶,只限部分環境的 admin 若能改,就能把租戶交給目的環境的每條規則),就拒絕:`PUT /tenants/{id}`(以及共用同一判定序列的 `/diff`、`/validate`)回 403 `FORBIDDEN`;`POST /tenants/batch` 與 `POST /groups/{id}/batch` 是該筆結果 `code: FORBIDDEN`、整批 422 不寫入。PR 模式同樣在寫入鎖內以最新 origin base 上的租戶檔再判一次是否變更(base 上讀不出標記時沿用本機樹判過的值),不通過時不開 PR、不留分支。

org 軸(租戶→組織,`_tenant_orgs.yaml`;ADR-305 §7)獨立於 metadata 軸,作用於 org-scoped 規則的**三個**判定面——list 可見性(P4a)、per-tenant 寫入 / admin 授權(含 federation token 簽發,P4b)、與 read-by-id 單租戶讀取(P4c)。沒掛 org 的租戶在 org-scoped 規則下不可見、不可寫;被擋下的決定計入 `{axis="org"}`(read/visibility 面:list + read-by-id/collection)與 `{axis="org_write"}`(寫入面)。⚠️ 標記租戶前須確認 org claim 確實送達 tenant-api,否則該租戶對 org-scoped 規則立即不可見。

### RBAC match 規則(claims-aware)

`_rbac.yaml` 規則可加選配的 `match:` 區塊(ADR-305 §7)。**沒有 `match:` 的規則行為完全不變**——`name` 即比對的 IdP group(同一條求值路徑的退化情形,非新分支);有 `match:` 時 `name` 變成純標籤 / 稽核識別:

```yaml
groups:
  - name: platform-admins        # 無 match:name 即比對的 IdP group(既有行為)
    tenants: ["*"]
    permissions: [read, write, admin]

  - name: org-4821-operators     # 有 match:name 只是標籤
    match:
      groups: [operators]        # OR-within:命中其一即可
      claims:
        org: [ORG-4821]          # claim key → 允許值清單(OR-within)
    tenants: ["*"]
    permissions: [read, write]
```

求值語意:**條件種類之間 AND**(`groups` 條件與每一個 claim key 條件都要成立)、**同一條件清單內 OR**(命中其一即可)。claim 比對是**精確字串相等**(tenants 的 `*` / prefix pattern 語意不外溢到 claims)。多規則命中時 permissions / scope 取**聯集**(與既有行為一致)。`match.groups` 與 `match.claims` 擇一即可(純 claim 規則 / 純 group 規則皆合法)。

Fail-closed 護欄:

- principal **缺少**規則引用的 claim、或值不在允許清單 → 該規則不命中(缺 claim fail-closed)。
- **空的 `match: {}`**(或條件全空)→ 載入錯誤(空 match ≠ match-all)。
- **null 的 `match:`**(裸 `match:`、`match: null`、或子條件全被註解掉)→ 載入錯誤:此形式在結構上與「沒有 `match:`」無法區分,若放行會靜默退化成 legacy group-name 規則、丟失 claim 收斂,故一律 fail-loud(要 legacy 行為就整段移除 `match:` key)。
- `match.claims` 引用 **oauth2-proxy 設定檔沒有注入**的 claim → 載入錯誤(沒有 header 帶的 claim 在執行期永遠不可能命中——沉默的死規則必須 fail-loud)。

⚠️ **嚴格解析(breaking-for-invalid-configs)**:`_rbac.yaml` 改以 strict mode 解析——**未知欄位(如 `mach:` 打錯字)是載入錯誤**,不再被靜默忽略(靜默忽略會讓 match 規則退化成比作者意圖更寬的 group-name 規則 = 提權面)。合法的既有 config 完全不受影響;無效 config **啟動即 FATAL**,hot-reload 則**保留 last-good** 並記 WARN。

⚠️ **遷移警語**:把既有規則「改寫」成 match 規則等於**立即收窄**(原本靠 name 命中的使用者若不滿足新條件會馬上失去存取)。建議先**並行新增** match 規則、確認命中面後再撤舊規則。

**Namespace 誠實界線**(單一 trusted-hop MVP):claim key 即命名空間單位——部署**不得**把兩個不同上游來源對映到同一個 claim key(平台無從區分);真正的 issuer namespace 待 JWT 驗簽(ADR-305「考慮過的替代方案」：驗證使用者的 JWT access token)時由 `iss` 天然提供。

### RBAC 組織範圍(org-scope,身分綁定;LD-6 P4)

規則可加選配的 `org-scope: <claimKey>`,把該規則的租戶範圍**限縮到「使用者身分裡那個經驗證的組織 claim,落在該租戶所屬組織清單」的租戶**——組織清單來自平台管理層維護的 `_tenant_orgs.yaml`(admin-only、非租戶自屬性),以租戶 ID 反查。**一條規則涵蓋所有組織**,範圍由使用者身分動態決定(不在規則裡寫死組織代碼):

```yaml
# _rbac.yaml
groups:
  - name: 組織維運
    match:
      groups: [operators]
    org-scope: org-code        # 限縮到「使用者 org-code ∈ 該租戶組織清單」的租戶
    permissions: [read, write]

# _tenant_orgs.yaml(平台管理層維護,admin-only,無寫入 API,GitOps/管理員直改)
tenant_orgs:
  team-alpha-01: [ORG-4821]              # 屬單一組織
  team-alpha-02: [ORG-4821, ORG-5533]    # 1:N,屬多個組織
  team-beta-01:  []                       # 已建但未指派(unlabeled)
```

- **opt-in**:沒有 `org-scope:` 的規則不受 org 軸影響(如平台管理員 `tenants: ["*"]` 照樣看全部、不受影響)。`org-scope:` 引用的 claim **必須由 oauth2-proxy 設定檔注入**,否則載入錯誤。
- **fail-closed**:使用者無該 org claim、或 org 不在租戶清單 → 該規則不命中;**未指派組織(空清單)的租戶**在 org-scoped 規則下不可見、不可寫(升級前以 `tenant-api config check` 列出)。
- **判定面涵蓋(P4a+P4b+P4c)**:org 軸作用於 list 可見性(`GET /api/v1/tenants`,P4a)、per-tenant 寫入 / admin 授權(PUT tenant、custom-alerts、batch、group batch、federation token 簽發 / 清單 / 撤銷,P4b)、與 read-by-id 單租戶讀取(GET `/{id}`、`/effective`、`/metrics`、`/federation`、POST `/diff`、`/validate`、`/recipe-preview`,P4c),外加 group 成員 / PR / task 清單的 collection 讀取過濾(P4c);三面同一套判定,不存在「list 藏、寫入開、直讀開」的中間態。read-by-id 的 org gate 在 rbac middleware(handler 讀檔前),故 cross-org 與不存在同回 403(不洩漏存在性)。
- **設定變更順序**:先落 `_tenant_orgs.yaml`(補齊 org 對應)、後落引用 org-scope 的 `_rbac.yaml`——兩者是各自 hot-reload 的檔,反序會有一個輪詢窗內 org-scoped 規則對尚未標記的租戶全 deny(fail-closed、非洩漏,但徒增 would-deny 噪音)。
- `_tenant_orgs.yaml` 走 strict 解析(typo=載入錯誤),org **僅**從此檔以租戶 ID 反查、**絕不**讀租戶自己的 `_metadata`(組織是授權邊界、非租戶可改屬性)。

### 身分 header 由 oauth2-proxy 設定檔決定

tenant-api 信任哪些 header,由同一個 pod 的 oauth2-proxy 實際使用的結構化設定檔決定,不另設名單([ADR-305 §2](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md))。helm chart 把同一份檔案掛進兩個容器,以 `--oauth2-proxy-config`(或 `TA_OAUTH2_PROXY_CONFIG`)指給 tenant-api;tenant-api 啟動時讀其中的 `injectRequestHeaders`:取 `email` claim 的 header 是 email、取 `groups` 的是 group,其餘每個 header 帶一個以 claim 名稱為 key 的額外 claim。`GET /api/v1/me` 回應的 `claims` 欄位就是這些額外 claim;`_rbac.yaml` 的 `match.claims` 與 `org-scope:` 以同一個 claim 名稱引用它們(見上節「RBAC match 規則」)。

oauth2-proxy 會先清除 client 帶來的同名 header 再注入,所以這些 header 不能被 client 偽造;同一個 claim 有多個值時 oauth2-proxy 以逗號接成一行——group 依逗號拆開,額外 claim 原樣當作一個值比對(多值 claim 因此不會命中單一值條件,fail-closed)。空值不會成為 claim;同名 header 出現多行時該 claim 拒載並記警告。

只接受意義不含糊的設定檔,其餘一律拒絕啟動(`config check --kind oauth2-proxy` 判定這份檔時拒絕為 exit 1;`--kind rbac|scope` 經 `--oauth2-proxy-config` 讀到不合格的檔時為 exit 2,因為 server 用它根本不會啟動):

- 每個注入的 header 恰好一個值,且取自一個 session claim:不加前綴(`prefix`)、不轉成 basic auth、不用固定值(`secretSource`)、不保留 client 值(`preserveRequestValue: true`)、不關閉 header 名稱正規化(`InsecureSkipHeaderNormalization: true`)。
- `email` 與 `groups` 各恰好由一個 header 注入;其他 claim 至多一個 header,且不得是 token 或時間戳(`access_token`、`id_token`、`refresh_token`、`created_at`、`expires_on`)。header 名只用英數與單個 `-`(oauth2-proxy 清除 client 值時把 `_` 當成 `-`,Go 不會),且不得是 `Host`、hop-by-hop header(`Connection` 等,oauth2-proxy 轉送前會移除)、一般 client 與 kubelet probe 都會送的 `User-Agent`／`Accept`／`Accept-Encoding`(TCP 對身分 header 回 400,probe 會全失敗),或 `Content-Length`、`Content-Type`、`Cookie`、`Authorization`。
- oauth2-proxy 會先展開設定檔裡的環境變數參照、且不分大小寫比對欄位名稱,所以**檔案含 `$`**、或欄位名稱不是 oauth2-proxy 的拼法,一律拒絕;YAML anchor／alias／merge key 與多文件檔也拒絕。

email 與 group 的 header 名照設定檔,不限 `X-Forwarded-Email`／`X-Forwarded-Groups`:request log 與 rate limit 讀的是解析後的身分物件,不讀 header。server 沒有設定檔就不啟動;本機試用與契約測試也經 oauth2-proxy(見「兩個 listener」)。

### 兩個 listener

連線來自哪個 listener 決定身分來源([ADR-305 §2、§3](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)):

- **Unix socket**(`--human-socket`／`TA_HUMAN_SOCKET`,必填):整套 API。身分只在這裡、只由一處從 header 建立,rate limit、request log、RBAC 與開發旁路都讀那個身分物件。
- **TCP**(`--addr`／`TA_ADDR`):只有 `GET /health`、`/ready`、`/metrics`,路徑精確比對(`/health/`、`/api/v1/health` 都不算),其餘路徑 404,這三條路徑用 GET 以外的方法回 405(附 `Allow` header);帶任何身分 header(`X-Forwarded-Email`、`X-Forwarded-Groups`,以及設定檔注入的 email、group 與 claim header)的請求不論路徑一律 400,讓仍把身分轉送到 8080 的舊設定立刻失敗。

開發旁路(`--dev-bypass-auth`)只在 Unix socket 上作用:oauth2-proxy 以全路徑免登入執行時沒有任何 session,也就不注入身分 header(client 帶來的同名 header 照樣被清掉),由旁路注入開發身分。旁路只服務 `Host` 是本機名稱的請求:別的網站把自己的網域改解析到 `127.0.0.1`(DNS rebinding)後,瀏覽器送來的 `Host` 仍是那個網域,旁路不補身分,回 401([ADR-303](../../docs/adr/303-dev-auth-bypass.md) §決策 第 5 層)。本機試用(`try-local/`)與契約測試(`tests/contract/`)都是這個拓樸。

`tenant-api config check --kind oauth2-proxy FILE` 以 server 的同一個解析函式判定設定檔,印出 email、group 與各 claim 的 header,或拒絕的理由。

**GitHub provider 不提供額外 claim**:oauth2-proxy 只有 OIDC 類的 provider(含 GitLab)會從簽章 token 取出額外 claim,GitHub provider 不會。所以 GitHub 部署的授權範圍只能由 group 決定——`org-scope:` 與 `match.claims` 在這類部署沒有 claim 可比對,一律不命中(ADR-305 §7)。

## 寫回模式

| 模式 | 行為 | 適用 |
|------|------|------|
| `direct` | 直接 `git commit`，**不 push** | 與 exporter 共用同一棵樹的環境（try-local）；chart 部署下寫入送不到 exporter，confDir 用預設 emptyDir 時重啟即失，需 `writeBack.directAcknowledgeNotDelivered=true` 才肯 render（#2855） |
| `pr-github` | 建 feature branch + GitHub PR | GitHub.com / Enterprise |
| `pr-gitlab` | 建 feature branch + GitLab MR | GitLab.com / 自託管 |

PR 模式啟動時會驗證 token + 連線;失敗只印 WARN(後續開 PR 會回 503)。分支名是 `tenant-api/<租戶>/<UTC 秒>-<12 位十六進位亂數>`(批次 `tenant-api/batch/<UTC 秒>-<亂數>`);分支推不上 origin(被拒、連不上、逾時)時回 503 `GIT_PUSH_FAILED` + `Retry-After`、不開 PR,可直接重試;push 逾時但遠端已收下、或無法確定 PR 有沒有開成(逾時、5xx)時,origin 可能留下沒有 PR 的分支,需人工清理;平台明確拒絕開 PR 時會自動刪掉分支([#1724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1724),詳見 [hardening §5.5](../../docs/api/tenant-api-hardening.md))。範例:

```bash
# GitHub Enterprise
export TA_WRITE_MODE=pr-github
export TA_GITHUB_TOKEN=...                # 需 contents:write + pull_requests:write
export TA_GITHUB_REPO=org/config-repo
export TA_GITHUB_API_URL=https://github.internal.example.com/api/v3

# GitLab 自託管
export TA_WRITE_MODE=pr-gitlab
export TA_GITLAB_TOKEN=...                # 需 api scope
export TA_GITLAB_PROJECT=infra/alerting-config
export TA_GITLAB_API_URL=https://gitlab.internal.example.com
```

## 部署

Kubernetes 的安裝指令與完整導引(Helm values、oauth2-proxy、PR 寫回、HA)見 [平台工程師指南 §部署 tenant-api](../../docs/getting-started/for-platform-engineers.md#部署-tenant-api--da-portaltenant-manager)。

values 必須設 `writeBack.mode`(沒有預設值,不設 chart 就不 render;#2855),PR 模式另需 `gitRepoUrl`、`writeBack.github.repo`(或 `writeBack.gitlab.project`)與 `writeBack.token.secretName`,欄位說明見 chart 的 `values.yaml`。

Chart 會建立:Deployment + oauth2-proxy sidecar、Service、RBAC ConfigMap、NetworkPolicy、PDB。

conf repo 不能依賴 git 的 filter／diff／merge driver(git-lfs、git-crypt 都是):tenant-api 跑 git 時讀得到的設定(repo、global、system、include、`GIT_CONFIG_*`)裡有 `filter.*.clean/smudge/process`、`diff.*.textconv/command`、`merge.*.driver` 任一個就拒絕啟動,啟動後才出現則拒絕寫入與預覽;repo 的 hooks 照常執行。原因與排查見 [hardening §3.11](../../docs/api/tenant-api-hardening.md)([#3175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3175))。

對外入口：設 `ingress.enabled=true` 與 `ingress.hosts` 會多建一個 Ingress（預設關閉，#2027）。後端固定是 Service 的 `http` port（→ oauth2-proxy :4180），**不可設定**——internal port 8080 只有 `/health`、`/ready`、`/metrics`，帶身分 header 回 400，不經 Ingress 對外（GHSA-3g2h-rf85-5rrv）；oauth2-proxy 一律渲染，沒有關掉它的開關（[ADR-305](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §6），values 仍設定 `oauth2Proxy.enabled` 即拒絕 render。

本機 Docker(**僅 Linux**:下面把主機上的 Unix socket bind-mount 進容器,macOS／Windows 的 Docker Desktop 在 VM 裡跑容器,主機的 socket 接不過去——請改用 [try-local](../../try-local/README.md))。從 repo root build,因 go.mod 需 threshold-exporter 模組。tenant-api 需要產生器服務(`TA_GENERATOR_SOCKET`,#2903):conf.d 要是 git repo,產生器與 tenant-api 同一個 uid;完整步驟見 [QUICKSTART](QUICKSTART.md) 路徑 A,或直接用 [try-local](../../try-local/README.md)(compose 已含產生器容器)。

```bash
docker build -t tenant-api -f components/tenant-api/Dockerfile .
# 產生器服務(要有 da-guard、da-read、da-crdecode,取得方式見 QUICKSTART):
python3 scripts/tools/ops/generator_service.py --socket "$(pwd)/gen/generator.sock" \
  --repo "$(pwd)/conf.d" --config-subdir . --work-dir "$(pwd)/gen/work" &
# TA_STATE_*：群組、views、federation 設定與 AccountID 帳本存在 conf.d 之外（必填，#2856）
# API 只在 Unix socket 上(TA_HUMAN_SOCKET),由同一個 oauth2-proxy 設定檔決定身分 header;
# 完整的 oauth2-proxy + socket 拓樸見 try-local/docker-compose.yaml。
docker run -p 8080:8080 --user "$(id -u):$(id -g)" -v "$(pwd)/conf.d:/conf.d" \
  -e TA_GENERATOR_SOCKET=/run/da-generator/generator.sock -v "$(pwd)/gen:/run/da-generator" \
  -e TA_HUMAN_SOCKET=/run/ta-human/human.sock -v "$(pwd)/sock:/run/ta-human" \
  -e TA_OAUTH2_PROXY_CONFIG=/etc/oauth2-proxy/oauth2-proxy.yaml -v "$(pwd)/oauth2-proxy:/etc/oauth2-proxy:ro" \
  -e TA_STATE_STORE=dir -e TA_STATE_DIR=/state -v "$(pwd)/state:/state" tenant-api
```

Smoke test(TCP 只有這三條):

```bash
curl -s localhost:8080/health
curl -s localhost:8080/metrics
```

### state store 的備份與還原

tenant-api 自己的紀錄（群組、saved views、federation 白名單與子集、AccountID 帳本）在 state store 裡，一份就是完整快照，匯出不需要工具（[#2884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2884)）：

```bash
# Kubernetes（configmap 模式）
kubectl -n tenant-api get configmap tenant-api-state -o yaml > tenant-api-state-backup.yaml
# 單機（dir 模式）：複製整個 TA_STATE_DIR
cp -a /state ./tenant-api-state-backup
```

⛔ **不要用 `kubectl apply`（或把目錄複製回去）還原。** 備份之後才配發的 AccountID 不在備份裡，`next_account_id` 也會倒退，下一個要 logs token 的租戶就拿到同一個 id——它讀得到前一個租戶還在保留期內的 log（[ADR-405](../../docs/adr/405-tenants-query-their-own-logs-on-the-platform.md)）。還原後的帳本格式完全正常；擋住它的是 AccountID 高水位（見下）：帳本倒退到上一次配發之前時，運行中的 pod 拒絕配發、重啟的 pod 拒絕啟動，直到用 `state restore` 合併回去。

還原一律用同一個 binary 的子命令，在 tenant-api 的 pod 裡跑（沿用 pod 的 ServiceAccount 與 `TA_*` 設定，不新增網路端點；Helm chart 凡有 `TA_*` 對應的設定（store 的 `TA_STATE_STORE`／`TA_STATE_CONFIGMAP`、federation 的 `TA_FEDERATION_KEY`／`TA_FEDERATION_STORE`／`TA_FEDERATION_NAMESPACE` 等）一律以環境變數傳，`kubectl exec` 起的子命令才讀得到與 server 相同的設定）：

```bash
# 先看會改什麼（不寫入）
kubectl -n tenant-api exec -i deploy/tenant-api -c tenant-api -- \
  tenant-api state restore --from - --dry-run --keys _groups.yaml,_views.yaml < tenant-api-state-backup.yaml
# 確認後去掉 --dry-run 再跑一次
```

- `--from`：`kubectl get configmap ... -o yaml` 或 `-o json` 的輸出檔、dir 模式的目錄，或 `-` 讀標準輸入。備份至少要有一筆紀錄、且每個 key 都是 tenant-api 的 state 紀錄；其他 ConfigMap（例如 `threshold-config`、federation token store）或 conf.d 目錄會被拒絕（rc 1），不會被當成空備份「還原成功」。
- **帳本（`_account_registry.yaml`）一律合併、不覆蓋**：配發取「現行帳本、備份、仍有效的 logs token」三者聯集；`next_account_id` 取現行、備份加上安全邊際、聯集中最大 id + 1、AccountID 高水位 + 1 四者最大，只升不降。同一租戶在兩處的 id 不同、或同一個 id 屬於兩個租戶時，整次還原拒絕（rc 1）、什麼都不寫，並列出衝突。帳本不能列在 `--keys`。
- **安全邊際**（`--account-id-margin N`，預設 conf.d 租戶數的兩倍、至少 10000）：加在備份的 `next_account_id` 上。帳本與 federation token store 一起從同一份備份還原時（預設兩者在同一個 namespace），備份之後配發的 id 沒有任何地方記得，只能整段跳過；邊際就是跳過的長度。加在備份上，所以同一份備份以同樣的邊際還原兩次，第二次不會再變（租戶數變動使預設邊際改變時，會再往上跳，計數器仍只升不降）。conf.d 讀不到時要明示 `--account-id-margin`。
- **`--no-backup`**：不讀備份，只合併現行帳本、有效 logs token 與高水位。用在帳本空白、高水位還在（重新安裝）而 tenant-api 拒絕啟動時。需要啟用 federation（高水位與 token 都在 federation token store）；不能與 `--from`、`--keys`、`--account-id-margin` 並用。
- **其他紀錄只有列在 `--keys` 才整筆覆蓋**；沒列的會印在「not restored」一行。
- 啟用 federation（設了 `TA_FEDERATION_KEY`）時會讀 federation token store 取有效 logs token 的 `account_id` 與 AccountID 高水位；讀不到就拒絕還原。
- dir 模式下伺服器與子命令以檔案鎖（flock）序列化寫入，伺服器運行中也可以還原。
- 結束碼：0 完成（或 dry run 完成）、1 拒絕或失敗、2 用法錯誤。
- **AccountID 高水位**（[#2928](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2928)）：配發過的最大 AccountID 另記在 federation token store ConfigMap 的 annotation `tenant-api.vibe/account-id-high-water`（旁邊的 `…-base` 記下預留當時帳本的 `next_account_id`），不在 `tenant-api-state` 裡，所以蓋回舊備份不會讓它倒退。每次配發先預留高水位、再寫帳本，配發前比對：
  - `next_account_id` 高於高水位：正常；高水位落後（升級後第一次啟動）就補齊。
  - 介於 base 與高水位之間：上一次預留沒寫進帳本（寫入失敗，或剛好那一次寫入被蓋回），跳過整段，記一筆 `account_id_high_water_skip` WARN。Backfill 一批算一次預留，失敗時整批跳過。
  - 低於 base：帳本倒退到更早的狀態，拒絕配發（HTTP 500，Backfill 即使沒有要配發的租戶也拒絕）、開機時拒絕啟動，指示跑 `state restore`。已有 id 的租戶照常取得原 id。

  ⚠️ 升級後第一次啟動以當下帳本為基準。能改 token store ConfigMap 的人也能改小高水位，這部分交給叢集 RBAC。
- 啟用 federation 時，tenant-api 開機會比對有效 logs token 與帳本：token 的 `account_id` ≥ `next_account_id`、或與帳本對該租戶的配發不一致，就拒絕啟動並列出不一致的 token。帳本被舊備份蓋回時就是這個形狀；用 `state restore` 以同一份備份重做還原即可把這些 id 併回。此時 pod 起不來（CrashLoopBackOff），`kubectl exec` 進不去；改用 `kubectl debug` 複製一個只跑 `sleep` 的 pod（沿用同一個 ServiceAccount、`TA_*` 環境變數與掛載），等它 Ready 後再 `kubectl exec` 進去跑子命令。⛔ 不要把備份檔直接導進 `kubectl debug` 的標準輸入來跑子命令：它收不到輸入結尾，什麼都不寫，而 `kubectl` 可能仍以 0 結束（[#5237](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5237)）。

  ```bash
  POD=$(kubectl -n tenant-api get pod -l app.kubernetes.io/name=tenant-api -o name | head -1)
  # --profile=restricted：預設 profile 會加 SYS_PTRACE，在 enforce restricted 的 namespace 會被擋（#1018）
  kubectl -n tenant-api debug "$POD" --copy-to=tenant-api-restore --container=tenant-api --profile=restricted -- sleep 3600
  kubectl -n tenant-api wait --for=condition=Ready pod/tenant-api-restore --timeout=120s
  # 先看會改什麼（不寫入）
  kubectl -n tenant-api exec -i tenant-api-restore -c tenant-api -- \
    tenant-api state restore --from - --dry-run < tenant-api-state-backup.yaml
  # 確認後再真的寫
  kubectl -n tenant-api exec -i tenant-api-restore -c tenant-api -- \
    tenant-api state restore --from - < tenant-api-state-backup.yaml
  # 寫入之後：刪掉複本，重啟 tenant-api（不必等 CrashLoopBackOff 的下一次重試）
  kubectl -n tenant-api delete pod tenant-api-restore
  kubectl -n tenant-api rollout restart deploy/tenant-api
  ```

⚠️ 已知限制：帳本與 federation token store 一起被還原成同一份舊備份時，高水位與 token 紀錄也一樣舊，只剩安全邊際擋著：備份之後配發的 id 數超過邊際，之後的配發**可能重發它們**（跨租戶 log 洩漏）。備份越新，需要的邊際越小；預期配發量大時調高 `--account-id-margin`。

### 已有租戶的平台第一次啟用 federation

AccountID 帳本不存在、而 conf.d 已有租戶時，tenant-api 拒絕啟動：它分不出「第一次啟用」與「帳本遺失」，後者直接配發會把別的租戶用過的 id 再發一次（跨租戶 log 洩漏）。第一次啟用時，用 `tenant-api state init-registry` 明示建立空帳本（[#5236](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5236)）。

⛔ **以前啟用過 federation 的平台不要用它，要用上一節的 `state restore`。** 帳本與 federation token store 一起遺失時，這個指令看不出以前配發過，租戶會拿到新的 id，查不到自己的舊 log。

1. 以 `federation.enabled=true` 做 `helm upgrade`（簽章金鑰要先建好）。不要加 `--wait`：pod 這時會進入 CrashLoopBackOff，log 裡的 FATAL 提到 `init-registry`。從這時到第 2 步做完，tenant-api 停止服務。
2. 在複製出來的 pod 裡建立帳本：

   ```bash
   POD=$(kubectl -n tenant-api get pod -l app.kubernetes.io/name=tenant-api -o name | head -1)
   kubectl -n tenant-api debug "$POD" --copy-to=tenant-api-init --container=tenant-api --profile=restricted -- sleep 3600
   kubectl -n tenant-api wait --for=condition=Ready pod/tenant-api-init --timeout=120s
   # 先看會寫什麼（不寫入），確認後再真的寫
   kubectl -n tenant-api exec tenant-api-init -c tenant-api -- tenant-api state init-registry --dry-run
   kubectl -n tenant-api exec tenant-api-init -c tenant-api -- tenant-api state init-registry
   kubectl -n tenant-api delete pod tenant-api-init
   kubectl -n tenant-api rollout restart deploy/tenant-api
   kubectl -n tenant-api rollout status deploy/tenant-api --timeout=180s
   ```

先空裝、再經 Git 加入租戶的平台，pod 重啟前還在跑，但配發一律回 500；直接 `kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state init-registry` 即可，不用複製 pod。

- **起始值**：`next_account_id` 是 1000 加上 `state restore` 的預設安全邊際（conf.d 租戶數的兩倍、至少 10000），所以第一個 id 不低於 11000。不從 1000 開始，是因為下面的檢查不能證明以前沒配發過。
- **拒絕條件**（結束碼 1，什麼都不寫）：帳本有內容（不論能不能解析，所以重跑一次也會拒絕）、conf.d 還留著舊位置的 `_account_registry.yaml`、有 AccountID 高水位、有效的 logs token 帶著 `account_id`、federation token store 讀不到、conf.d 有讀不出租戶的檔。
- 沒有啟用 federation（`TA_FEDERATION_KEY` 未設）是用法錯誤，結束碼 2；完成或 dry run 完成是 0。

### 讀出 state 與檢查管理設定：`state show`、`config check`

工具（`offboard_tenant`、`generate_tenant_metadata` 的 `--state`）要的是 tenant-api 自己讀出來的 state，不是 ConfigMap 原文（[ADR-203 §12](../../docs/adr/203-conf-d-is-parsed-once.md)）。`state show` 把每筆紀錄交給 server 用的同一個解析函式，印成一份 JSON（`schema: tenant-api.state-show/v1`）：

```bash
# 線上：讀 pod 設定的 store（唯讀；store 不存在算讀不到，不當成空的）
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
# 備份：不需要 store 設定
docker run -i --rm <部署中的 tenant-api 映像> state show --from - < tenant-api-state-backup.yaml > state.json
```

- 每筆紀錄是 `{"key", "record", "problem"}`，`record`（解碼結果，欄位名與紀錄的 YAML 相同）與 `problem` 恰有一個不是 null。`problem.kind`：`unreadable`（parse-tree 判為讀不了）或 `rejected`（解碼或該紀錄的檢查拒收）。store 沒有的紀錄不列。
- 不讀執行中 server 的熱重載快照：熱重載失敗時 server 保留上一版，讀快照會把壞掉的紀錄藏起來。
- 結束碼：0 已印出（包括帶 problem 的紀錄）、1 store 或備份讀不到、2 用法錯誤。

`config check --kind rbac|tenant-orgs FILE|-` 以 server 讀 `_rbac.yaml`／`_tenant_orgs.yaml` 的同一個解析函式判定，印出 `{"schema": "tenant-api.config-check/v1", "kind", "config", "problem"}`；RBAC 另依 `--oauth2-proxy-config`（或 `TA_OAUTH2_PROXY_CONFIG`）設定檔注入的 claim 檢查；`--kind oauth2-proxy` 判定那份設定檔本身。空檔讀得了（空設定）。結束碼：0 讀得了、1 拒收、2 用法錯誤或輸入打不開。

`config check --kind scope --config-dir DIR [--rbac PATH] [--tenant-orgs PATH] [--oauth2-proxy-config PATH]` 是升級前的範圍軸離線檢查（[ADR-305 §7](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）：同時讀 RBAC 設定（預設 `DIR/_rbac.yaml`）、組織對應（預設 `DIR/_tenant_orgs.yaml`；這個預設檔不存在時與 server 相同，視為所有租戶都沒有組織）與 `DIR` 下的租戶設定，對每條範圍軸列出「有範圍限制的規則 × 該規則套得到、卻不會授予的租戶」：沒有標記的租戶，以及標記讀不到的租戶（server 的租戶清單在任何限制 environments 或 domains 的規則下都不列出它）。各範圍軸一律強制，所以每一筆都是升級後該規則不再授予的租戶。

- 判定與 server 相同：租戶清單與每個租戶的環境、domain 用 `GET /api/v1/tenants` 的同一個讀法取得；規則套不套得到用同一個租戶 pattern 比對；`environments`／`domains` 非空而租戶該欄為空、或規則有 `org-scope` 而租戶在組織對應裡沒有任何組織（不在檔內與列了空清單都算），即為未標記。已標記但不在規則允許範圍內的租戶不在此列。
- 印出一份 JSON（`schema: tenant-api.scope-check/v1`）：`findings` 每筆是 `{axis, rule, rule_index, tenant, reason}`，`axis` 為 `environment`／`domain`／`org`，`reason` 為 `unlabeled`（補標記）或 `metadata_unknown`（標記讀不到，要修租戶檔）；`tenant_problems` 僅供參考，列出所有環境與 domain 讀不到的租戶（`reason` 是該列的 `config_error`，或 `metadata_incomplete`），不影響結束碼——這種租戶只在被限制規則涵蓋時才影響授權，那時它已是一筆 finding；`config_problems` 列出 server 會拒收的 RBAC 設定、組織對應或租戶清單（例如同一租戶有兩個檔）；另有 `summary`。結果只依設定、不依流量，各清單已排序。
- 結束碼：0 沒有 finding 也沒有 config problem、1 有 finding 或 config problem、2 用法錯誤或輸入打不開（`DIR` 或 RBAC 設定不存在、明確指定的 `--tenant-orgs` 不存在）。
- 有 `org-scope` 的規則需要以 `--oauth2-proxy-config`（或 `TA_OAUTH2_PROXY_CONFIG`）指向部署用的 oauth2-proxy 設定檔，否則它引用的 claim 沒有 header 注入，RBAC 設定會像在 server 一樣被拒收。
- **升級前用要升級到的新版 image 跑**，讓判定與新版 server 一致，例如 `docker run --rm -v "$PWD/conf.d:/conf.d:ro" <新版 tenant-api 映像> config check --kind scope --config-dir /conf.d`。CI 對 repo 內的範例設定（`try-local/seed/conf.d`）也跑它。

### Vector 的租戶日誌投影設定：`log-projection`

`log-projection` 寫出 Vector 的租戶日誌投影設定（[ADR-405](../../docs/adr/405-tenants-query-their-own-logs-on-the-platform.md)、[#4212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4212)）：把 `helm/vector` 產生的樣板填上要投影的租戶。一個租戶要投影，須**同時**滿足：帳本（`_account_registry.yaml`）有它的 AccountID，且它的 conf.d 設定寫了 `_log_projection: enable`（租戶檔、根目錄平台檔的 `tenants:`，或租戶引用的 profile；租戶檔優先）。帳本替每個租戶配號、退租也不收回，所以「有號碼」不等於「要投影」。三份輸入各由它唯一的讀者判讀：帳本與可見度紀錄用 server 的解析函式（同 `state show`），conf.d 用 exporter 的載入器。

- `log-projection render --config-dir DIR --state-from FILE|DIR|- --template FILE [--out FILE]`：讀一次 conf.d 目錄與 state 備份（`--state-from` 收的與 `state show --from` 相同），寫到 `--out` 或 stdout。結束碼：0 已寫出、1 有輸入不能用（不寫任何東西）、2 用法錯誤。
- `log-projection run --template FILE --out-configmap NAME [--out-namespace NS] [--confd-index NAME [--confd-namespace NS] | --config-dir DIR] [--state-store ...] [--interval 30s] [--metrics-addr :9599]`，加上 server 的 `--state-*` 旗標：每 `--interval`（預設 30s）讀一次輸入，讓輸出 ConfigMap（`--out-configmap`，須已存在；`--out-namespace` 預設是 Pod 自己的 namespace）與輸入一致。conf.d 讀自 `--confd-index` 這個索引 ConfigMap 列出的每個 ConfigMap（ADR-207 的切片；索引與對這些名字的唯讀權限由 threshold-exporter chart 的 `logProjectionReader` 產生），或讀 `--config-dir` 目錄。`helm/vector` 以獨立的單副本 Deployment 跑它。
  - 輸出 ConfigMap 的 data key `vector.yaml` 是設定、`accounts.json` 是號碼紀錄，註記 `dynamic-alerting.io/log-projection-config-hash` 是設定的雜湊（樣板的 `__DA_CONFIG_HASH__` 填的也是它：設定 SHA-256 的前 16 個 hex）。寫入是對讀到的 resourceVersion 做 Update（compare-and-swap），讀取後有別人改過就被 API server 拒絕；結果與已存的相同就不寫。權限只需要對輸入 ConfigMap 的 `get`，以及對輸出 ConfigMap 的 `get`、`update`。
  - 讀不到或不能用的輸入（帳本或可見度紀錄損壞；有租戶開了旗標，state 裡卻沒有帳本；conf.d 有檔案解析不了或讀不了；輸出 ConfigMap 讀不到或其中的 `accounts.json` 損壞）不寫任何東西，上一份照舊生效；只有輸出還沒有任何設定、又沒有可用的輸入時，才寫出不含任何租戶的樣板（只有平台副本）。
  - 寫過的每一組「租戶 → AccountID」記在輸出 ConfigMap 的 `accounts.json`（只增不減、與設定同一次寫入，存在 API server，重啟後仍在）。結果裡某租戶的號碼與記錄不同，或某個號碼記錄上屬於別的租戶，整次結果拒收：帳本從不改號也不重發，出現這兩種情形代表讀到的不是帳本。
  - `_log_projection` 只認 `enable`、`disable`（與 null）；其他寫法（`Enable`、`true`）不投影，記一筆 `flag_unread`。旗標開著、帳本卻還沒有號碼的租戶記 `no_account`；租戶 id 不符租戶 id 規則的（conf.d 的載入器不擋）記 `tenant_id_invalid`，它的 id 不會寫進 Vector 的設定（Vector 會在解析前展開 `$NAME`）。
  - Metrics 在 `--metrics-addr`（預設 `:9599`）的 `/metrics`：`da_log_projection_last_success_timestamp_seconds`、`_projected_tenants`、`_unprojected_tenants{reason}`、`_read_failures_total{source}`（`state`、`confd`、`output`）、`_refused_total{reason}`（`account_changed`、`render`、`too_large`）、`_output_bytes`／`_output_limit_bytes`（結果放進輸出 ConfigMap 後的大小，以 API server 的算法計；超過上限即以 `too_large` 拒收、不送出）、`_writes_total`、`_write_failures_total`、`_empty_fallback`、`_config_info{config_hash}`（輸出 ConfigMap 裡那份設定的雜湊；Vector 端以 `vector_projection_config_info` 回報自己跑的那份，兩者比對確認載入）。

### dir 模式的外部寫入者必須拿 flock

`dir` 模式**只供開發與 try-local**；正式環境用 `configmap` 模式：tenant-api 以 ConfigMap 的 `resourceVersion` 做樂觀並行控制，讀取之後若紀錄被別人改過，它的寫入會被 API server 拒絕、重讀後再套用，不會蓋掉別人的修改。

`dir` 模式每筆紀錄是 `TA_STATE_DIR` 下的一個檔案。tenant-api 寫入時先對 **`$TA_STATE_DIR/.lock`** 取得 exclusive `flock(2)`，在鎖內重讀紀錄、套用變更、以暫存檔加 rename 寫回，才釋放鎖。這把鎖是 **advisory**：只擋同樣去拿它的程序。因此：

- ⛔ **沒拿鎖就改檔，與 tenant-api 的寫入重疊時會被靜默覆蓋。** tenant-api 在鎖內才讀紀錄，所以只有落在它某次寫入「讀取 → rename 寫回」之間的外部修改會被蓋掉；這個窗口很短、何時出現無法預測，不能拿「試過沒事」當安全。被蓋掉時它寫回的是「它讀到的內容加上它的變更」——你的修改不見了，API 照樣回成功，log 也沒有任何警告。
- **拿了同一把鎖再讀改寫，修改會保留**：tenant-api 等你釋放鎖後才讀紀錄，以你寫入的內容為基礎。`tenant-api state restore` 就是這樣與運行中的伺服器並存的。例外：聯邦白名單／子集的 PUT 是整筆取代，見下方限制。

外部寫入者（腳本、手動修改）的規則：

1. 對 `$TA_STATE_DIR/.lock` 取得 exclusive flock，**涵蓋整段讀取→修改→寫回**；只在寫回那一下拿鎖不夠。
2. 寫回時用同目錄下以 `.` 開頭的暫存檔再 `mv`：tenant-api 的讀取（API 讀取、週期重載）不拿鎖，直接覆寫檔案可能讓它讀到寫了一半的內容。
3. 不要刪除或替換 `.lock` 本身：flock 鎖的是那個檔案，換掉之後雙方各鎖各的，互斥就不存在了。

```bash
# 例：在 try-local 的 state volume 上改一筆紀錄。compose 專案名是 da-try-local，volume 實名帶前綴；
# --user 必須是 tenant-api 的 uid（try-local 為 10001），見下方限制。alpine 的 busybox flock 用的是 flock(2)
docker run --rm --user 10001:10001 -v da-try-local_tenant-api-state:/state alpine:3.20 \
  flock /state/.lock sh -c 'sed "s/old/new/" /state/_views.yaml > /state/.edit && mv /state/.edit /state/_views.yaml'
```

限制：

- ⛔ `.lock` 與紀錄檔必須是 tenant-api 的 uid 讀寫得到的。以 root 跑外部寫入者時，若 `.lock` 還不存在，flock(1) 會以 root 建一個 0644 的 `.lock`，之後 tenant-api 開它（`O_RDWR`）會 permission denied，**每一次 state 寫入都回 503**；紀錄檔同理（寫回的檔案若 tenant-api 讀不到，讀取與寫入都失敗）。用 tenant-api 的 uid 跑，或事後 `chown`。
- 鎖只在同一台主機、同一個檔案系統上互斥；非 Unix 平台（以及 AIX、Solaris）的 build 不拿 flock，該處 tenant-api 只有行程內互斥。
- 拿鎖防的是「並行讀改寫遺失其中一方」。API 本身就是整筆取代的寫入（例如 `PUT /api/v1/federation/policy`、`PUT /api/v1/tenants/{id}/federation`）照語意以請求內容蓋掉整筆紀錄，與有沒有拿鎖無關。
- 群組、views、聯邦白名單在 tenant-api 內有快照。快照只在兩種時候更新：同類紀錄經 API 寫入之後（群組寫入只重載群組，views、白名單同理），以及週期重載（`--reload-interval`，預設 30s；內容的 SHA-256 沒變就不重新解析）。外部修改在那之前不會反映到這些 API 的讀取結果。外部寫入了無法解析的 YAML 時，週期重載只記 WARN（與 reload-failure 指標）、保留舊快照；而該紀錄的 API 寫入（群組、views）會因為解析不了現存內容而失敗（500 `CONFIG_DECODE_ERROR`），直到有人把檔案修好。
- try-local 的 `seed/state-seed.sh` 不拿鎖，因為它在 tenant-api 啟動**之前**執行，沒有並行的寫入者。

## 開發

```bash
go test ./... -race          # 全測試 + race detector
golangci-lint run            # lint
go build -o tenant-api ./cmd/server
```

PR 合併前以 repo 層 `make pr-preflight` 統一把關。

## 延伸閱讀

- **跑起來**:[QUICKSTART.md](QUICKSTART.md) ·  **整套體驗**:[`try-local/`](../../try-local/)(portal 改 config → 本服務 commit → exporter 熱重載 → 告警)
- **角色指南**:[平台工程師](../../docs/getting-started/for-platform-engineers.md) · [領域專家](../../docs/getting-started/for-domain-experts.md) · [租戶](../../docs/getting-started/for-tenants.md)
- **版本歷程**:[CHANGELOG.md](../../CHANGELOG.md) · 版號線 `tenant-api/v*` → `ghcr.io/vencil/tenant-api` image + Helm chart
- **設計與 API 深度**:[架構與設計](../../docs/architecture-and-design.md) · [API 文件](../../docs/api/README.md)
