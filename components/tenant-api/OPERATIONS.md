# tenant-api 維運操作

> 給維運 tenant-api 的平台工程師：備份還原、第一次啟用聯邦、檢查設定與狀態。這些動作都用 tenant-api 同一個執行檔的子命令。安裝見[平台工程師指南](../../docs/getting-started/for-platform-engineers.md)，元件介紹見 [README](README.md)。

| 我要… | 看哪節 |
|---|---|
| 備份或還原群組、saved view、聯邦設定與 AccountID 帳本 | [state store 的備份與還原](#state-store-的備份與還原) |
| 在已經有租戶的平台上打開聯邦 | [已有租戶的平台第一次啟用 federation](#已有租戶的平台第一次啟用-federation) |
| 升級前檢查權限設定會不會擋掉誰、把狀態讀成 JSON | [讀出 state 與檢查管理設定](#讀出-state-與檢查管理設定state-showconfig-check) |
| 把平台日誌依租戶投影給 Vector | [Vector 的租戶日誌投影設定](#vector-的租戶日誌投影設定log-projection) |
| 用腳本改單機模式的狀態檔 | [dir 模式的外部寫入者必須拿 flock](#dir-模式的外部寫入者必須拿-flock) |

## state store 的備份與還原

tenant-api 自己的紀錄（群組、saved views、federation 白名單與子集、AccountID 帳本）在 state store 裡，一份就是完整快照，匯出不需要工具：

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
- **AccountID 高水位**：配發過的最大 AccountID 另記在 federation token store ConfigMap 的 annotation `tenant-api.vibe/account-id-high-water`（旁邊的 `…-base` 記下預留當時帳本的 `next_account_id`），不在 `tenant-api-state` 裡，所以蓋回舊備份不會讓它倒退。每次配發先預留高水位、再寫帳本，配發前比對：
  - `next_account_id` 高於高水位：正常；高水位落後（升級後第一次啟動）就補齊。
  - 介於 base 與高水位之間：上一次預留沒寫進帳本（寫入失敗，或剛好那一次寫入被蓋回），跳過整段，記一筆 `account_id_high_water_skip` WARN。Backfill 一批算一次預留，失敗時整批跳過。
  - 低於 base：帳本倒退到更早的狀態，拒絕配發（HTTP 500，Backfill 即使沒有要配發的租戶也拒絕）、開機時拒絕啟動，指示跑 `state restore`。已有 id 的租戶照常取得原 id。

  ⚠️ 升級後第一次啟動以當下帳本為基準。能改 token store ConfigMap 的人也能改小高水位，這部分交給叢集 RBAC。
- 啟用 federation 時，tenant-api 開機會比對有效 logs token 與帳本：token 的 `account_id` ≥ `next_account_id`、或與帳本對該租戶的配發不一致，就拒絕啟動並列出不一致的 token。帳本被舊備份蓋回時就是這個形狀；用 `state restore` 以同一份備份重做還原即可把這些 id 併回。此時 pod 起不來（CrashLoopBackOff），`kubectl exec` 進不去；改用 `kubectl debug` 複製一個只跑 `sleep` 的 pod（沿用同一個 ServiceAccount、`TA_*` 環境變數與掛載），等它 Ready 後再 `kubectl exec` 進去跑子命令。⛔ 不要把備份檔直接導進 `kubectl debug` 的標準輸入來跑子命令：它收不到輸入結尾，什麼都不寫，而 `kubectl` 可能仍以 0 結束。

  ```bash
  POD=$(kubectl -n tenant-api get pod -l app.kubernetes.io/name=tenant-api -o name | head -1)
  # --profile=restricted：預設 profile 會加 SYS_PTRACE，在 enforce restricted 的 namespace 會被擋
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

## 已有租戶的平台第一次啟用 federation

AccountID 帳本不存在、而 conf.d 已有租戶時，tenant-api 拒絕啟動：它分不出「第一次啟用」與「帳本遺失」，後者直接配發會把別的租戶用過的 id 再發一次（跨租戶 log 洩漏）。第一次啟用時，用 `tenant-api state init-registry` 明示建立空帳本。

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

## 讀出 state 與檢查管理設定：`state show`、`config check`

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

## Vector 的租戶日誌投影設定：`log-projection`

`log-projection` 寫出 Vector 的租戶日誌投影設定（[ADR-405](../../docs/adr/405-tenants-query-their-own-logs-on-the-platform.md)）：把 `helm/vector` 產生的樣板填上要投影的租戶。一個租戶要投影，須**同時**滿足：帳本（`_account_registry.yaml`）有它的 AccountID，且它的 conf.d 設定寫了 `_log_projection: enable`（租戶檔、根目錄平台檔的 `tenants:`，或租戶引用的 profile；租戶檔優先）。帳本替每個租戶配號、退租也不收回，所以「有號碼」不等於「要投影」。三份輸入各由它唯一的讀者判讀：帳本與可見度紀錄用 server 的解析函式（同 `state show`），conf.d 用 exporter 的載入器。

- `log-projection render --config-dir DIR --state-from FILE|DIR|- --template FILE [--out FILE]`：讀一次 conf.d 目錄與 state 備份（`--state-from` 收的與 `state show --from` 相同），寫到 `--out` 或 stdout。結束碼：0 已寫出、1 有輸入不能用（不寫任何東西）、2 用法錯誤。
- `log-projection run --template FILE --out-configmap NAME [--out-namespace NS] [--confd-index NAME [--confd-namespace NS] | --config-dir DIR] [--state-store ...] [--interval 30s] [--metrics-addr :9599]`，加上 server 的 `--state-*` 旗標：每 `--interval`（預設 30s）讀一次輸入，讓輸出 ConfigMap（`--out-configmap`，須已存在；`--out-namespace` 預設是 Pod 自己的 namespace）與輸入一致。conf.d 讀自 `--confd-index` 這個索引 ConfigMap 列出的每個 ConfigMap（ADR-207 的切片；索引與對這些名字的唯讀權限由 threshold-exporter chart 的 `logProjectionReader` 產生），或讀 `--config-dir` 目錄。`helm/vector` 以獨立的單副本 Deployment 跑它。
  - 輸出 ConfigMap 的 data key `vector.yaml` 是設定、`accounts.json` 是號碼紀錄，註記 `dynamic-alerting.io/log-projection-config-hash` 是設定的雜湊（樣板的 `__DA_CONFIG_HASH__` 填的也是它：設定 SHA-256 的前 16 個 hex）。寫入是對讀到的 resourceVersion 做 Update（compare-and-swap），讀取後有別人改過就被 API server 拒絕；結果與已存的相同就不寫。權限只需要對輸入 ConfigMap 的 `get`，以及對輸出 ConfigMap 的 `get`、`update`。
  - 讀不到或不能用的輸入（帳本或可見度紀錄損壞；有租戶開了旗標，state 裡卻沒有帳本；conf.d 有檔案解析不了或讀不了；輸出 ConfigMap 讀不到或其中的 `accounts.json` 損壞）不寫任何東西，上一份照舊生效；只有輸出還沒有任何設定、又沒有可用的輸入時，才寫出不含任何租戶的樣板（只有平台副本）。
  - 寫過的每一組「租戶 → AccountID」記在輸出 ConfigMap 的 `accounts.json`（只增不減、與設定同一次寫入，存在 API server，重啟後仍在）。結果裡某租戶的號碼與記錄不同，或某個號碼記錄上屬於別的租戶，整次結果拒收：帳本從不改號也不重發，出現這兩種情形代表讀到的不是帳本。
  - `_log_projection` 只認 `enable`、`disable`（與 null）；其他寫法（`Enable`、`true`）不投影，記一筆 `flag_unread`。旗標開著、帳本卻還沒有號碼的租戶記 `no_account`；租戶 id 不符租戶 id 規則的（conf.d 的載入器不擋）記 `tenant_id_invalid`，它的 id 不會寫進 Vector 的設定（Vector 會在解析前展開 `$NAME`）。
  - Metrics 在 `--metrics-addr`（預設 `:9599`）的 `/metrics`：`da_log_projection_last_success_timestamp_seconds`、`_projected_tenants`、`_unprojected_tenants{reason}`、`_read_failures_total{source}`（`state`、`confd`、`output`）、`_refused_total{reason}`（`account_changed`、`render`、`too_large`）、`_output_bytes`／`_output_limit_bytes`（結果放進輸出 ConfigMap 後的大小，以 API server 的算法計；超過上限即以 `too_large` 拒收、不送出）、`_writes_total`、`_write_failures_total`、`_empty_fallback`、`_config_info{config_hash}`（輸出 ConfigMap 裡那份設定的雜湊；Vector 端以 `vector_projection_config_info` 回報自己跑的那份，兩者比對確認載入）。

## dir 模式的外部寫入者必須拿 flock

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
