# da-portal (v2.9.0)

<!-- 標題版號 = 最後 released portal tag。release 收尾切 portal 線時由
     `make bump-docs PORTAL=<ver>`（scripts/tools/dx/bump_docs.py 的 da-portal 規則）
     連同下方 helm --version 與 image tag 一起改，不要手改。 -->

> 💡 **只想把元件跑起來看看？** → **[QUICKSTART.md](QUICKSTART.md)**（`docker run` 一行、≤ 2 分鐘看到一整套互動工具）。本篇 README 是給**部署 / 維運 portal 的人**看的進階配置與 packaging **參考**。

把 Dynamic Alerting 的 **瀏覽器互動工具**（Hub + Wizard + Tenant Manager + Self-Service Portal）封進一顆 nginx-alpine image，供內網 / air-gapped 環境離線使用。工具在 CI 端用 **esbuild 預先 build 成 ESM bundle**，image 只負責靜態服務——不在 runtime 做任何 build。

**Companion 文件：** [helm chart](../../helm/da-portal/) · [Interactive Tools Hub](../../docs/interactive-tools.md) · [tool-registry.yaml（工具 SSOT）](../../docs/assets/tool-registry.yaml) · [architecture-and-design](../../docs/architecture-and-design.md)

---

## 這個 portal 服務誰？

da-portal 把告警/維運能力封成瀏覽器工具，給三種角色。**各角色的上手步驟都有專屬指南**，本 README 不重複（只負責部署 / packaging 參考）：

| 角色 | 在 portal 做什麼 | 上手指南 |
|------|------------------|----------|
| **Tenant（租戶）** | 自助調閾值、存 / 套用 Saved View、預覽自己會收到的告警 | [for-tenants](../../docs/getting-started/for-tenants.md) |
| **Platform Engineer / SRE** | 為租戶除錯、規劃容量、驗證四層路由、lint 設定 | [for-platform-engineers](../../docs/getting-started/for-platform-engineers.md) |
| **Domain Expert** | 把監控知識落成 Rule Pack、在 CI 守 cardinality 預算 | [for-domain-experts](../../docs/getting-started/for-domain-experts.md) |

> **誰會讀這份 README？** 是**部署 / 自架 portal** 的人（碰 Dockerfile、Helm、nginx.conf、`docker run`）。Tenant 等終端使用者用的是「已部署好的 portal UI」，請走上方角色指南。

---

## 1. What & Why

- **Source（輸入）** — `docs/assets/tool-registry.yaml` 是唯一的工具清單：每筆的 `file:` 指向 `tools/portal/src/` 下的工具 JSX，build 為每筆產生一個 entry，Hub 與 loader 讀它的 metadata（title / audience / journey_phase），Hub 另讀它的 `icons:`（卡片圖示）與 `roles:`（首屏角色入口與各角色的主任務）
- **Build** — `make portal-build` 跑 [esbuild](../../tools/portal/build.mjs)，把 registry 的每個工具 bundle 成 ESM 檔輸出到 `docs/assets/dist/<key>.js`，寫出頁面讀的 `docs/assets/dist/tool-registry.json`，並以同一批原始檔產生 Tailwind CSS `docs/assets/dist/tailwind.css`（建置時產生，不再由瀏覽器載入 Tailwind，見 [ADR-500](../../docs/adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)）。**每個消費端自己 build**：image 的 `portal-build` stage、Pages 部署、Smoke／visual baseline 都從 `tools/portal/` 現場 build；dist 是 build 產物，不在 git 裡（[#3738](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3738)）。測試走 `make test-portal`（Vitest）
- **Image（輸出）** — 一顆 nginx-alpine，COPY 進 Hub（`docs/interactive/`）+ `portal-build` stage 建出的 bundle（落在 `/assets/dist/`）+ 共享 assets；瀏覽器直接載入 ESM bundle，**runtime 不做 build / transpile**
- **為什麼是「預先 build + 靜態服務」** — 1) 內網 / air-gapped 場景不能在 runtime 跑 npm；2) build 在 image build／部署流程裡完成，跑起來的 image 與部署端零 Node 依賴；3) image 純靜態 → 不需 secret、不需 runtime config
- **不載入任何 CDN** — React、ReactDOM 與 lucide 圖示都打包在工具 bundle 裡（esbuild，版本取自 `tools/portal` 的 lockfile），image 照原樣就能在 air-gapped 環境跑，不需要額外下載任何前端檔案
- **不做的事** — 不在 runtime build；不持久化（無 state，資料來自 mount 的 JSON）；不轉送任何請求（不 proxy 到 tenant-api、Prometheus 或其他元件，見下方「需要登入的 portal」）

> **Hub UX 細節**（工具的分類、journey-phase、search）見 [docs/interactive-tools.md](../../docs/interactive-tools.md)。本 README 只負責 operator quick-reference。

> **各版變更**見 [CHANGELOG.md](../../CHANGELOG.md)（未發布的在 [`changelog.d/`](../../changelog.d/)），本 README 不另列。

---

## 2. Quick Start

### Docker（單機 / air-gapped）

```bash
# 1. Build image（從 repo root，因為 COPY 來源是 docs/ 與 tools/；
#    工具 bundle 由 Dockerfile 的 portal-build stage 從 tools/portal/ 現場 build）
make portal-image                                  # 預設 tag: ghcr.io/vencil/da-portal:v2.9.0
# 或：docker build -t ghcr.io/vencil/da-portal:v2.9.0 -f components/da-portal/Dockerfile .

# 2. Run
docker run -p 8080:80 ghcr.io/vencil/da-portal:v2.9.0
# 開瀏覽器：http://localhost:8080  →  Hub
```

> image 的 `portal-build` stage 自己 build bundle，所以 build image 前不必先 `make portal-build`；本機 `docs/assets/dist/` 不會進 build context（`.dockerignore`）。dist 不進 git，改過工具 source 只 commit source。只是要跑 published image，直接 `docker run` 即可，無需以上 build 步驟。

### Helm（K8s，純靜態）

```bash
helm install da-portal \
  oci://ghcr.io/vencil/charts/da-portal --version 2.9.0 \
  -n monitoring --create-namespace
```

da-portal chart 只有純靜態部署：一個 nginx 容器，沒有登入、沒有 Ingress、不轉送任何請求。

### 需要登入的 portal（Tenant Manager 等打 API 的工具）

用 tenant-api chart：同一顆 image 以 portal 容器跑在 tenant-api 的 pod 裡，前面是 tenant-api 的 oauth2-proxy，`/api/` 送 tenant-api、其餘送 portal（[ADR-305 §5](../../docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)）。整個部署只有一個 oauth2-proxy、一個 Ingress。

詳 [helm/da-portal/README.md](../../helm/da-portal/README.md)。

---

## 3. Architecture

### 兩條交付路徑

| 路徑 | 服務內容 | 用途 |
|------|----------|------|
| **公開文件站**（mkdocs / GitHub Pages） | serve 整個 `docs/` 樹（Hub + `docs/assets/dist/` + assets） | 線上試玩 / 文件 |
| **da-portal Docker image**（本元件） | nginx 把 Hub + dist + assets 封進 image | 自架 / air-gapped / Helm 部署 |

兩者載入的都是從 `tools/portal/` 現場 build 出來的 ESM bundle（URL 都是 `/assets/dist/`）：Pages 部署在 `mkdocs build` 前先 build，image 由 `portal-build` stage build。差別只在誰來做靜態服務。

### 瀏覽器端載入流程

```
┌─────────────────────────────────────────────────────────────────────┐
│ Browser                                                             │
│  ├─ /interactive/index.html     ── Hub（工具卡片 + search）          │
│  ├─ /assets/jsx-loader.html     ── 載入工具 + platform-data + theme  │
│  └─ /assets/dist/<tool>.js      ── 預先 build 的 ESM bundle（esbuild）│
└─────────────────────────────────────────────────────────────────────┘
              │ static asset GET
              ▼
┌──────────────────────────┐
│ nginx (this image)       │
│  - serve docs/...        │
│  - CSP / HSTS headers    │
│  - 未知路徑轉回 Hub      │
│  - /healthz K8s probe    │
│  - tenants/simulate: 501 │
└──────────────────────────┘
```

登入後的 portal（tenant-api chart）：瀏覽器 → oauth2-proxy → `/api/` 經 pod 內 Unix socket 到 tenant-api、其餘到同 pod 的 portal 容器；portal 容器只讀 chart 自帶的 nginx 設定，同樣不轉送。

關鍵點：

- **最終 image 不含 build 工具** — bundle 在 `portal-build` stage（node）建好，最終 nginx stage 只 `COPY --from=portal-build` 成品 + `apk del nginx-module-image-filter nginx-module-xslt`（移掉靜態 server 用不到的模組與它們拉進來的依賴）+ libavif 殘留檢查（CVE-2025-48174 mitigation）
- **工具是 esbuild ESM bundle** — source 在 `tools/portal/src/`，`make portal-build` 產 `docs/assets/dist/`；瀏覽器直接 import，**不在瀏覽器端 transpile**
- **全部同源** — `jsx-loader.html` 只載入同源檔案：`platform-data.json`、`dist/tailwind.css` 與工具 bundle；React／ReactDOM／lucide 圖示都在 bundle 裡，CSP 的 `script-src` 不放行任何第三方來源
- **不轉送** — `nginx.conf` 沒有任何 `proxy_pass`、不讀身分 header（ADR-305 §5；`tests/shared/test_portal_image_nginx_conf.py` 守）
- **三種部署一份設定** — 安全標頭只寫在 [`security-headers.conf`](security-headers.conf)（image 把它放在 `/etc/nginx/da-portal/`，`nginx.conf` 以 `include` 載入）；快取規則、未知路徑轉回 Hub、`/healthz`、敏感檔阻擋與 simulate 501 只寫在 [`nginx.conf`](nginx.conf) 的 `# >>> portal-shared:` 區塊。`helm/da-portal` 與 `helm/tenant-api` 的 portal 容器帶的是生成副本，改了來源要照檔頭指令重生（`tests/shared/test_portal_nginx_single_source.py` 在副本不一致時紅）
- **網址一律落在 Hub** — `/` 與 `/interactive/` 回 Hub；其他沒有檔案的網址（含 `/assets/dist/` 這類目錄）以 `302` 轉到 `/` 並保留查詢字串，不就地回 Hub 的 HTML（頁面以相對路徑載入自己的檔案，三層以上的網址或資源目錄下會全部 404，[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）。轉址的 `Location` 是相對網址（`absolute_redirect off`）
- **頁面檔案沒載入會提示** — Hub 與 `jsx-loader.html` 最先載入的守衛 script 看到自己頁面的檔案載入失敗（例如滾動更新時請求落到另一版的 Pod），就顯示「入口網站可能剛更新」與重新整理連結，不自行重新載入；守衛本身沒載入時由 `design-tokens.css` 延遲顯示；提示固定在頁底（`tests/e2e/portal-asset-notice.spec.ts`）
- **simulate 不代理**（[#2125](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2125)）— `POST /api/v1/tenants/simulate` 由 threshold-exporter 提供、不在 tenant-api，本 image 與 Helm chart 都**不**代理它：`location = /api/v1/tenants/simulate` 固定回 `501` + `{"code":"SIMULATE_NOT_PROVIDED",...}`，simulate-preview 工具據此顯示「此部署不提供模擬預覽」

---

## 4. Customization（不重 build，只 mount）

### 改工具資料 / 引導流程

```bash
docker run -p 8080:80 \
  -v ./my-platform-data.json:/usr/share/nginx/html/assets/platform-data.json \
  -v ./my-flows.json:/usr/share/nginx/html/assets/flows.json \
  -v ./my-tool-registry.json:/usr/share/nginx/html/assets/dist/tool-registry.json \
  ghcr.io/vencil/da-portal:v2.9.0
```

| Mount 檔 | 用途 | 來源 |
|----------|------|------|
| `platform-data.json` | Rule Pack catalog（DB / 中介軟體 / runtime defaults） | `make platform-data` 產 |
| `flows.json` | Guided Flows（onboarding 等順序步驟） | hand-edited |
| `dist/tool-registry.json` | Hub 卡片與自訂流程的工具清單（title / audience / journey_phase），以及 Hub 的 `icons` 與 `roles`；只能隱藏或改寫 image 裡已 build 的工具，不能新增；拿掉 `roles` 時 Hub 不顯示角色入口、直接列出全部工具 | 從 image 內的同名檔改起（`make portal-build` 由 `docs/assets/tool-registry.yaml` 產生） |
| `design-tokens.css` | 主題 CSS 變數（色 / 間距 / 字 / 明暗主題） | hand-edited，CI 跑 `check_undefined_tokens.py` |

### 改 nginx.conf

```bash
docker run -p 8080:80 \
  -v ./custom-nginx.conf:/etc/nginx/conf.d/default.conf \
  ghcr.io/vencil/da-portal:v2.9.0
```

範本見 [`nginx.conf`](nginx.conf)。要沿用 image 的安全標頭，在 `server` 區塊裡寫 `include /etc/nginx/da-portal/security-headers.conf;`（範本就是這樣寫）。⚠️ 這個檔只在 v2.9.0 之後的 image 裡；搭配 v2.9.0（含）以前的 image 時 nginx 會因找不到檔案而啟動失敗，請改用該版 tag 的 `nginx.conf` 當範本。⚠️ location 裡不要加 `add_header`：nginx 會因此不送 server 層的整組安全標頭（CSP、nosniff 等）。⚠️ 自行加 `proxy_pass` 把請求轉給 tenant-api 不會帶身分：tenant-api 只在自己 pod 內的 Unix socket 上接受身分（ADR-305 §1）。

---

## 5. Image Details

| Property | Value |
|----------|-------|
| Base image | nginx-alpine（版本以 [`Dockerfile`](Dockerfile) 的 `FROM` 為準） |
| Health check | `GET /healthz`（`HEALTHCHECK --interval=30s --timeout=3s`，probe 走 127.0.0.1） |
| Listen port | 80 |
| User | `nginx`（non-root；K8s `securityContext.runAsNonRoot: true` 友好） |
| Build | 多階段：`portal-build` stage（node）從 `tools/portal/` build bundle，最終 nginx stage 只 `COPY` 成品 |

### Security headers

每個回應都帶 Content-Security-Policy、Strict-Transport-Security、X-Frame-Options（`DENY`）、X-Content-Type-Options（`nosniff`）、Referrer-Policy、Permissions-Policy；確切值以 [`security-headers.conf`](security-headers.conf) 為準。v2.9.0 之後的 image，CSP 不允許 inline script 與 style（`script-src 'self'; style-src 'self'`），頁面與工具 bundle 也都沒有；v2.9.0（含）以前的 image 仍允許 `'unsafe-inline'`。兩個 chart 的生成副本暫時保留 `script-src` 與 `style-src` 的 `'unsafe-inline'`：chart 可能搭配還有 inline script 的舊版 image；等帶這個檔的 portal 版本發布後，chart 改為 include image 內的檔案（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）。

> portal 不載入任何第三方 URL，所以 CSP 只放行同源；允許清單由 `tests/shared/test_portal_third_party_origins.py` 的 `_CDN_URLS` 管（目前為空），新增第三方來源是要經過 review 的決定。

---

## 6. Environment Variables

image 不讀任何環境變數來改變行為：listen port 固定 80（K8s 以 Service 對映，或 mount 自己的 nginx 設定），可變項（工具資料、工具清單、主題 tokens）一律走 volume mount（§4）。

---

## 7. Develop（加 / 改一個工具）

工具原始碼、build、測試與新增工具的步驟見 [`tools/portal/README.md`](../../tools/portal/README.md)；共用模組見 [`_common/README.md`](../../tools/portal/src/interactive/tools/_common/README.md)；寫作守則與其 lint 見 [`docs/internal/jsx-multi-file-pattern.md`](../../docs/internal/jsx-multi-file-pattern.md)。本 README 不重複。

---

## 8. Troubleshooting

| 症狀 | 可能原因 | 解法 |
|------|---------|------|
| Hub 載入後工具白屏 / 404 | image 沒含 `/assets/dist/`（舊 / 自建 image，或 `portal-build` stage 被改掉） | 確認 image 的 `/usr/share/nginx/html/assets/dist/` 有 bundle；用 repo 的 Dockerfile 重 build |
| Tenant Manager 顯示的是示範租戶（`prod-mariadb-01` 等） | `/api/v1/tenants/search` 非 2xx（含 401／403）或連不上，**且** `platform-data.json` 缺或是空的（有內容時改顯示那份靜態資料） | 純靜態部署（本 image 單跑、da-portal chart）沒有後端，demo mode 為 expected；登入後的 portal（tenant-api chart）則確認 tenant-api 跑著且 RBAC 有 read 權限 |
| 工具顯示舊資料 | 掛載的 `platform-data.json` 過舊 | `make platform-data` 重產 + 重 mount |
| `var(--da-*)` 顯示為 fallback 色 | 用了未定義的 token | 跑 `python3 scripts/tools/lint/check_undefined_tokens.py`，補 `design-tokens.css` |

---

## 9. Related Documentation

- [Interactive Tools Hub 使用指南](../../docs/interactive-tools.md)
- [Tool Registry SSOT](../../docs/assets/tool-registry.yaml) — 工具 metadata
- [Design Tokens](../../docs/assets/design-tokens.css) — 主題系統 CSS 變數
- [Helm Chart README](../../helm/da-portal/README.md) — 純靜態部署
- [架構與設計](../../docs/architecture-and-design.md)
- [Dev Rules](../../docs/internal/dev-rules.md) — JSX 寫作守則 + 開發規範

---

## 10. 版號策略

da-portal 走自己的發布線（`portal/v*` tag 產出 image 與 Helm chart）。各發布線的 tag 清單以 [`release.yaml`](../../.github/workflows/release.yaml) 的 `on.push.tags` 為準，流程見 [`github-release-playbook.md`](../../docs/internal/github-release-playbook.md)。

---

> **回報問題** — Issue tracker：<https://github.com/vencil/Dynamic-Alerting-Integrations/issues>。若是工具載入 / API 呼叫問題，請附 (1) 瀏覽器 console log，(2) `curl -I http://<portal>/assets/dist/<tool>.js` 結果，(3) 登入後的 portal：`kubectl -n tenant-api logs deploy/tenant-api -c oauth2-proxy --tail 50`。
