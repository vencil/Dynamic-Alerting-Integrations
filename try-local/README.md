# Try it locally — Dynamic Alerting in one command

> Spin up the whole platform on your laptop and watch a real alert fire. No Kubernetes, no cloud, no signup. / 一鍵在本機跑起整套平台，看著一個真實告警亮紅燈。

```bash
cd try-local
cp .env.example .env
docker compose up -d
```

> ℹ️ 首次啟動會從原始碼 **build tenant-api**（~1 分鐘）。⛔ 這裡原本寫的理由「它依賴的 `--dev-bypass-auth`（讓瀏覽器免 oauth2-proxy 也能登入）尚未發佈成 published image」**已經不成立**——該 flag 自 `tenant-api/v2.9.7` 起就在 published image 裡（[#1337](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1337) 更正了 `docker-compose.yaml` 裡的同一句，漏掉這裡）。仍從原始碼 build 的**真正**理由是：換成 published image 會改變這個 demo 實際跑的東西（auth 路徑、架構、首啟時間），刻意不與 pin 一起動。threshold-exporter 也從原始碼 build（#4260）：它讀的 `seed/conf.d` 跟著本 checkout 的設定格式走，用 published image 讀，格式一變就讀不出租戶。之後的啟動會重用已 build 的 image——⚠️ **更新 checkout（`git pull`）或改了 tenant-api／exporter 原始碼後，一律用 `docker compose up -d --build` 重建**：`seed/conf.d` 是即時掛載，沒重建的舊 exporter 讀新格式會跳過租戶、閾值消失，招牌告警不觸發。`make clean-local` 只清 volume，不清 image，清完仍要 `--build`。da-portal 用 published image。

> ⏱️ **TTV：< 1 分鐘**（核心雙星 ~10 秒起）· 🟢 **摩擦：只需 Docker**（Windows 需 WSL2 + Docker Desktop）。

Give it ~1 minute, then open:

| 產品 | 開這個 | 你會看到 |
|---|---|---|
| **Tenant Manager**（da-portal） | <http://localhost:8081> | 2 個 demo 租戶 + 一個預存的 Saved View；改租戶閾值按 Save 會落一個**真實 git commit** |
| **Tenant API**（經 oauth2-proxy） | <http://localhost:8080/api/v1/me> | file-based 設定 API（commit-on-write）；API 只在 tenant-api 的 Unix socket 上、經 pod 內 oauth2-proxy 進來（[ADR-305](../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §2）。tenant-api 自己的 port <http://localhost:8083/health> 只有 `/health`、`/ready`、`/metrics` |
| **產生器容器**（generator） | （無對外 port） | tenant-api 每筆寫入 commit 前問它整棵 conf.d 是否過得了 `generate-routes --validate --strict`（[#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)）；以 repo root 為 context、從 `generator/Dockerfile` build（Python + PyYAML、git、da-guard、da-crdecode、da-read；三支都從本 checkout 的 Go 建置，[#3530](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3530)），跑本 checkout 的 `scripts/tools`；與 tenant-api 同 uid（10001）、共用 socket volume |
| **Prometheus** | <http://localhost:9090/alerts> | `MariaDBHighConnectionsCritical` **正在 firing**（紅燈） |
| **Alertmanager** | <http://localhost:9093> | 同一個 firing 告警，路由到 null receiver |

背後還有 **threshold-exporter**（把 config 變成 `user_threshold` 指標）和 **pushgateway**（裝載 seed 推進去的合成 DB 指標）。

還有 **Grafana**（<http://localhost:3000>）—— 這是「Act 2」：正式生產環境用的**聯邦撤銷安全儀表板**，在本機用合成資料點亮（資料是 demo，儀表板與門檻是真的）。詳見下方 [Act 2](#act-2企業安全縱深聯邦撤銷儀表板)。

> ℹ️ 這裡的租戶只來自 `try-local/seed/conf.d`。kind 上的 `make component-deploy` 部署的是另一棵：整棵開發樹 `components/threshold-exporter/config/conf.d`，含 `examples/` 的 `es-prod`、`mongo-prod`、`redis-prod`（預期行為，與客戶端切整棵 `CONFDIR` 相同；見 [threshold-exporter README](../components/threshold-exporter/README.md)）。

驗證整條鏈是否正常：

```bash
make smoke-local      # 需要 make + curl + jq；無 make 時：bash try-local/smoke.sh
```

完整清理（含匿名 volume，第二次啟動乾淨無殘留）：

```bash
make clean-local      # 無 make 時：docker compose down -v --remove-orphans
```

---

## 4 個產品、3 種角色（誰用什麼）

這套 stack 一次帶出 4 個可獨立採用的產品，分屬不同角色：

```mermaid
graph LR
    A([Tenant]) -->|UI 操作| B(da-portal)
    B -->|Payload| C(tenant-api)
    C -->|Git Commit| D[(Text / YAML Configs)]
    E([Platform Engineer]) -->|維運 / 部署| C
    E -->|熱重載| F(threshold-exporter)
    D --> F
    G([Domain Expert]) -->|CI 攔截| H(da-tools)
    H -. 驗證 .-> D
```

> **協作閉環**：Tenant 透過 **da-portal** 發起變更 → Platform Engineer 以 Git / 純文字安全落地（**tenant-api** + **threshold-exporter**）→ Domain Expert 用 **da-tools** 在 CI 守監控預算（cardinality budget）。

- **Tenant** → **da-portal**（瀏覽器調閾值 / Saved View）· [QUICKSTART](../components/da-portal/QUICKSTART.md)
- **Platform Engineer** → **tenant-api** + **threshold-exporter**（設定 API / 部署 / 熱重載）· QUICKSTART：[tenant-api](../components/tenant-api/QUICKSTART.md) · [threshold-exporter](../components/threshold-exporter/QUICKSTART.md)
- **Domain Expert** → **da-tools**（CI 護欄 / 遷移 / scaffold）· [QUICKSTART](../components/da-tools/app/QUICKSTART.md)

---

## 兩種跑法

**① 完整 stack**（上面那個）— 8 個長駐服務（含 Grafana）+ 2 個 one-shot seed + 1 個持續 mock seed，能看到 live 告警紅燈，外加 Act 2 的聯邦撤銷安全儀表板。

**② 只跑核心雙星**（Tenant Manager，不含監控）：

```bash
docker compose up da-portal tenant-api
```

只起 portal + tenant-api（外加一個秒退的 git-init one-shot，與 tenant-api 寫入要問的產生器服務）。打開 <http://localhost:8081>，瀏覽 2 個租戶、改一個租戶的閾值按 **Save** —— 然後在 host 上看 seed 設定 repo 多了一個真實 commit：

```bash
git -C try-local/seed/conf.d log --oneline
```

這就是「設定即 GitOps」最直接的體感：UI 一按 = 一個 commit。

Saved View 與群組不在 conf.d：它們是 tenant-api 自己的紀錄，存在 named volume `tenant-api-state`（state store），不產生 commit。示範用的 Saved View 放在 `seed/state/`，tenant-api 每次啟動前把 volume 裡**還沒有**的紀錄複製進去（`seed/state-seed.sh`），所以你改過的 view 重開後仍在；`make clean-local` 會連 volume 一起清掉，下次啟動回到示範內容。⚠️ 這個 volume 用的是 tenant-api 的 `dir` 模式（只供開發與 try-local，正式環境用 `configmap` 模式）：tenant-api 運行中要從外部改裡面的檔案，必須以 tenant-api 的 uid（10001）對 `/state/.lock` 取得 exclusive flock、涵蓋整段讀改寫，否則與 tenant-api 的寫入重疊時會被**靜默覆蓋**（窗口短且不可預測）。這個 volume 的實名是 `da-try-local_tenant-api-state`。規則與範例見 [tenant-api README §dir 模式的外部寫入者必須拿 flock](../components/tenant-api/README.md#dir-模式的外部寫入者必須拿-flock)（[#1535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1535)）。

## 看點

- **紅燈在哪**：告警狀態看 Prometheus `:9090/alerts` 和 Alertmanager `:9093` —— **portal 不顯示 live 告警**（它管設定，不管告警路由）。
- **為什麼會 fire**：seed 往 pushgateway 推了 `mysql_global_status_threads_connected{tenant="db-demo"}=190` 與 `mysql_global_variables_max_connections=200`，連線使用率 95% 超過 `db-demo` 設定的 critical 閾值 90% → DB rule pack 的 critical 規則在 `for` 時間（約 2 分鐘）後觸發。
- **設計概念展示**：第二個租戶 `cache-demo` 開了 silent_mode + severity dedup，會產生 v2.8.0 的 **Sentinel Alert**（`severity:none`）。兩支 sentinel 角色不同：`TenantSilentWarning` 是 Silent Mode 的 notification inhibit 來源；`TenantSeverityDedupEnabled` 只是**狀態面**（AM UI / Grafana 顯示該租戶已啟用 dedup），不參與抑制。
- **Severity Dedup 在哪看**：在 `db-demo` 上——它的 warning（閾值 50%）與 critical（90%）被同一個 95% 同時點著、且同屬 `metric_group: mysql_connection_usage_percent`，故 `:9093` 可見 warning 被 critical 抑制（`Inhibited`）、critical 照常紅燈。這正是「TSDB 兩筆都留、只抑制通知」的設計（見 [`docs/design/config-driven.md` §2.8](../docs/design/config-driven.md)）。

## Act 2：企業安全縱深（聯邦撤銷儀表板）

> MariaDB 紅燈是主秀；這是**紅燈背後的企業級安全縱深**——想看就看，是邀請，不是必看。

多租戶聯邦（ADR-404/ADR-406）讓租戶跨叢集互信。隨之而來的攻擊面：一個帶著合法 Service Account 身分、具寫入權的行為者，可能**偷偷抹掉一筆撤銷紀錄**（un-revoke），讓一個「已撤銷但還沒過期」的 token 復活。這種竄改連 workload identity 稽核都看不到——所以需要一個**對帳器（reconciler）**持續比對「離線撤銷日誌 vs. 線上撤銷集合」，任何缺口就亮燈。這就是 **ADR-406 的 tamper-evidence 控制**。

打開 **Grafana**：<http://localhost:3000>

- 首頁是一張**demo 說明卡**（先說清楚：這裡是合成資料），點卡片裡的連結進 **Federation Revocation Reconciler** 儀表板。
- 健康時全部 calm-green：**Tamper status** ✓ Clean、**Reconciler freshness** ✓ Fresh（活的綠色鋸齒，不是 stale）、**Gateway fail-open** ✓ OK、**Coverage integrity** ✓ Intact。
- 下方的 chaos-scenario 時序圖展示「壞掉長怎樣」（staleness 爬過 1800s、events dropped 上升、tamper > 0）——這裡保持平坦，因為 mock 只發健康的靜止值。

> 🧪 **資料是合成的，儀表板是真的**：`mock-reconciler` 這個小容器每 ~15s 往 pushgateway 推 6 個平台級指標（`last_reconcile_ts` 每次都設成 now，才不會讓 freshness 假性變紅）。**但那張儀表板 JSON 是 production 的正本**——直接從 `k8s/03-monitoring/federation-revocation-dashboard.json` **唯讀掛載**進來，門檻與 alert 對齊都跟正式環境一模一樣，沒有為 demo 改一個字。真正的對帳器（`helm/federation-reconciler`）要接 VictoriaLogs 從真實撤銷日誌算出這些數字——那需要 Kubernetes，不在這個一鍵 laptop demo 範圍內。細節見 **ADR-406**。

### 🔴 Break it（earned-red：你自己觸發，看它偵測）

看健康的綠燈很安心，但**看它抓到壞事**才過癮。這是 Act 2 的互動環節：**由你注入一次竄改**，然後看對帳器 ~15s 內把它揪出來亮紅燈。因為紅燈是你按出來的（Falco `event-generator` 的思路），所以這是「原來偵測長這樣」的興奮，不是「出事了」的驚慌。

```bash
make chaos-tamper     # 💥 注入 headline：一筆已撤銷 token 被偷偷復活（un-revoke）
# → 打開 http://localhost:3000，~15s 內 Tamper status 從 ✓ Clean 翻成 🔴 CRITICAL
#   （freshness / coverage / gateway 仍是綠的——只有 tamper 在尖叫）
make chaos-heal       # ✅ 復原：移除旗標 → 下一次 push (~15s) 全部回到 calm-green
```

**運作原理**（不新增服務、不開新攻擊面）：`chaos.sh` 只把一個「情境字」寫進 `seed/.demo-mode`；`mock-reconciler` loop 每次推送前讀這個旗標，就發出對應的壞值，所以紅燈會**一直停住**直到你 heal。為什麼用「loop 監看旗標」而不是「單發一次壞值」——單發會被 loop 下一次 ~15s 的健康推送蓋掉、閃一下又變綠。旗標檔是 runtime 產物（已 gitignore；`make clean-local` 也會清掉，避免殘留的 tamper 旗標嚇到下次 `up`）。

完整情境集（headline 以外的走 script，不進 Makefile 以免膨脹）：

```bash
bash try-local/chaos.sh <tamper|stale|drift|failopen|heal>
```

| 指令 | 亮哪個燈 | 情境（合成） |
|---|---|---|
| `chaos.sh tamper` | 🔴 **Tamper status** CRITICAL | 一筆「已撤銷但未過期」的 token 復活（un-revoke） |
| `chaos.sh stale` | 🔴 **Reconciler freshness** Stale + fail-closed rate() 爬升 | 對帳器停擺（上次成功 ~2000s 前 > 1800s 門檻） |
| `chaos.sh drift` | 🟡 **Coverage integrity** + 侵蝕率 | 撤銷日誌 schema 漂移，數列解析失敗（`events_dropped` > 0） |
| `chaos.sh failopen` | 🟡 **Gateway fail-open** | Gateway 讀不到撤銷集合、沿用前一份（此後的撤銷不生效；冷啟動的 worker 不執行任何撤銷）（降級，非被攻破） |
| `chaos.sh heal` | ✅ 全部回綠 | 移除旗標 → 健康預設 |

> 🧪 同樣的誠實框架：這些全是**合成的注入**，用來展示「壞掉長怎樣 + 偵測怎麼亮」。儀表板 JSON、門檻、alert 對齊仍是 production 正本，一個字都沒為 demo 改。

## 關於身分（dev-only auth bypass）

try-local 與 production 同一個拓樸（[ADR-305](../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §3）：API 只在 tenant-api 的 Unix socket 上，前面是 oauth2-proxy，兩者讀同一份結構化設定檔（`oauth2-proxy/oauth2-proxy.yaml`，與 Helm chart render 的是同一種檔）。差別只在登入：這裡的 oauth2-proxy 對所有請求免登入（`--trusted-ip` 涵蓋所有來源位址），所以沒有 session、不注入身分 header（client 自己帶的同名 header 照樣被清掉），由 tenant-api 的 `--dev-bypass-auth`（**僅限本機**）在 socket 上注入一個 dev 身分物件（`dev@local` / `demo-admins`），瀏覽器才打得開 Tenant Manager。旁路只替 `Host` 是本機名稱的請求補身分（`localhost`、`localhost` 底下的名稱如 `app.localhost`、`127.0.0.1`、`[::1]`）：用區網 IP 或自訂的 hosts 名稱開 portal 會拿到 401。這是為了擋 DNS rebinding——別的網站把自己的網域改解析到 `127.0.0.1` 後，瀏覽器會把它當成同源，但送來的 `Host` 仍是那個網域（ADR-303 §決策 第 5 層；`smoke.sh` 的 2d 檢查它）。portal 經這個 oauth2-proxy 呼叫 API；recipe-preview 沒有網路埠，只在與 tenant-api 共用 volume 的 Unix socket 上服務，由 tenant-api 授權後才問它（ADR-305 §5）。

同一個網頁也可能操作本機的其他服務，所以：Grafana 的匿名使用者只有 Viewer（看儀表板，不能改儀表板或用 Explore），且只回應 `localhost`，用 `127.0.0.1:3000` 開會被轉到 `localhost:3000`；Prometheus 不開 lifecycle API，改了設定用 `docker compose kill -s SIGHUP prometheus` 重載；只有 portal 與 oauth2-proxy 同一個網路，其他服務連不到 API（`smoke.sh` 的 2e 與 `tests/ops/test_trylocal_rebinding.py` 檢查）。Alertmanager 的 silence 與 Pushgateway 的寫入沒有開關，這類網頁仍能改動它們的 demo 資料；Chrome 的 Local Network Access 會在網頁連本機前先問你。

tenant-api 自己的 port（`EXPOSE_API_PROBE_PORT`，預設 8083）只有 `/health`、`/ready`、`/metrics`；打 API 會 404，帶身分 header 會 400。

> ⚠️ 這個 flag 嚴禁進 production：在 Kubernetes 內啟動會直接 panic，且 lint 禁止它出現在本 repo 的 helm／k8s manifest。細節見 ADR-303。

`demo-admins` 在 `seed/conf.d/_rbac.yaml` 對應 `tenants: ["*"]` 與 `admin`，也就是平台管理員（群組名在兩邊對不上時 Tenant Manager 看不到任何租戶；群組、租戶標記這類平台層級畫面還要求管理員；`docker-compose.yaml` 的 `TA_DEV_BYPASS_GROUPS` 與這份檔案由 `tests/ops/test_trylocal_rbac_bypass_groups.py` 綁在一起）。因此 `/api/v1/me` 回的 `accessible_tenants` 是 `["*"]`；想看到 2 個租戶清單請打 `GET /api/v1/tenants`（這也是 portal Tenant Manager 顯示的來源）。

## Port 衝突

所有 port 只綁 `127.0.0.1`（本機限定）—— dev-bypass 會為無 header 的請求注入 **admin** 身分，故刻意不對 LAN 開放（避免同網段他人取得寫入/commit 權）。改 compose 的 port binding 從別台裝置連，瀏覽器會拿到 401（`Host` 不是本機名稱），但 `curl -H 'Host: localhost'` 之類能自填 `Host` 的程式仍拿得到 admin 身分——所以不要改。

預設用 3000 / 8080 / 8081 / 8083 / 9090 / 9091 / 9093。若被占用，編輯 `.env`（從 `.env.example` 複製來的）改任一 `EXPOSE_*_PORT` 後重啟：

```bash
make clean-local && docker compose up -d
```

## Windows / WSL2（必讀）

- Windows 使用者**必須**用 **WSL2 + Docker Desktop（WSL2 backend）**。
- **不要**從原生 Windows 路徑（`C:\...`）跑 —— bind mount 行為不保證。把 repo clone 到 **WSL2 檔案系統內**（如 `~/…`）再跑。
- 本 stack 多用匿名 volume，tenant-api 的 state store 是 named volume `tenant-api-state`。tenant-api 的 bind mount 是 `seed/conf.d`（read-write，用來承接 portal Save 的 git commit）與唯讀的 `seed/`（給 tenant-api 啟動時複製示範 state）；其他服務另有各自的設定檔掛載，見 `docker-compose.yaml`。
- seed 會在 `seed/conf.d` 內 `git init`（runtime 產生的 `.git/` 已被 `.gitignore` 忽略）。Save 會改到這些被追蹤的 YAML —— `make clean-local` 後用 `git checkout try-local/seed/conf.d` 可還原 demo 初始狀態。

## 排錯

| 症狀 | 處理 |
|---|---|
| `docker compose up` 拉不到 image | image 在 `ghcr.io/vencil/*`；確認網路可達 ghcr.io。exporter/portal 目前是 amd64-only，Apple Silicon 會以 emulation 跑（較慢；原生多架構見 #463）。tenant-api 從源碼 build，為主機原生 arch。 |
| `:9090/alerts` 一直沒紅燈 | 給它 ~3 分鐘（recording rule 的 `interval` 加規則的 `for`）。仍沒有就 `docker compose logs seed-metrics prometheus`。 |
| 紅燈本來有、後來消失了 | pushgateway 是記憶體型（無持久化）—— 若單獨重啟它，seed 推的合成值會消失。重推：`docker compose up -d seed-metrics`。 |
| portal 開了但 API 502 | tenant-api 還在起；稍等。確認 `docker compose ps` 中 tenant-api 是 running。 |
| `make smoke-local` 說找不到 jq | 安裝 `jq`（smoke 需要 curl + jq）。 |

## 想試 da-tools（CLI）？

對 seed 設定跑一次護欄檢查（cardinality / schema；seed 樹上有路由時 da-guard 回 exit 4——自 #2904 起路由交給 `generate-routes --validate --strict`）：

```bash
docker run --rm -v "$PWD/seed/conf.d:/conf.d:ro" \
  ghcr.io/vencil/da-tools:${TOOLS_TAG:-v2.8.0} guard defaults-impact --config-dir /conf.d
```

> 🪟 **Git Bash（MSYS）使用者**：前面加 `MSYS_NO_PATHCONV=1`，否則容器內路徑 `/conf.d` 會被改寫成 Windows 路徑（在 WSL2 下不會發生）。

> 想完整動手跑 CLI 工作流（init → 閾值 → 路由 → blast radius）？→ [Hands-on Lab](../docs/scenarios/hands-on-lab.md)（`⏱️ 30–45 min`，da-tools 深度教學）。這是 try-local（1 分鐘看產品）的下一層深度。

## Next Step：上 Production（Kubernetes）

try-local 跑順了、看對胃口 —— 下一步是評估正式部署到 Kubernetes：

- **Helm charts** → [`helm/`](../helm/)（`da-portal` / `tenant-api` / `threshold-exporter`；da-tools 是 CLI image，無 chart）
- **按角色入門**（接你剛試的那個產品的下一步）：
    - **Tenant**（剛在 da-portal 調閾值的你）→ [閾值配置與自助管理](../docs/getting-started/for-tenants.md)
    - **Platform Engineer** → [架構部署與運維](../docs/getting-started/for-platform-engineers.md)
    - **Domain Expert** → [Rule Pack 客製與品質治理](../docs/getting-started/for-domain-experts.md)
- **接上既有 Prometheus** → [BYO Prometheus](../docs/integration/byo-prometheus-integration.md) · [Prometheus Operator](../docs/integration/prometheus-operator-integration.md)

> ⚠️ try-local 用的免登入 oauth2-proxy + `--dev-bypass-auth` + `127.0.0.1`-only binding 是**本機限定**捷徑；production 由 oauth2-proxy 登入後經 Unix socket 注入身分、Helm values 控管（見 [ADR-303](../docs/adr/303-dev-auth-bypass.md)）。

