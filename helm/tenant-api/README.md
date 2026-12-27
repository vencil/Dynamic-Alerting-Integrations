# tenant-api chart

> English: [README.en.md](README.en.md)

部署 tenant-api 與它的登入、管理畫面。所有對外流量都經 oauth2-proxy 登入後才到 API。

- **安裝步驟**：[平台工程師指南：部署 tenant-api](../../docs/getting-started/for-platform-engineers.md#部署-tenant-api--da-portaltenant-manager)
- **全部參數**：[VALUES.md](VALUES.md)
- **誰能看、誰能改**：[RBAC](../../components/tenant-api/RBAC.md)
- **備份、還原、啟用聯邦**：[OPERATIONS](../../components/tenant-api/OPERATIONS.md)

## 安裝前要知道

- ⛔ **chart 發布前，從 repo 安裝要自己指定四個映像**：repo 裡的 chart 只寫佔位版號，不改就拉不到映像。[tenant-api](../../components/tenant-api/README.md#開發)、[da-tools](../../components/da-tools/README.md)、recipe-preview、[portal](../../components/da-portal/README.md#自己-build) 要自行 build，分別用 `image`、`generator.image`、`recipePreview.image`、`portal.image` 指過去（recipe-preview 也可以設 `recipePreview.enabled: false`）。portal 不能用 v2.9.0 映像，nginx 會啟動失敗。 <!-- image-caveat: v2.9.0 -->
- **`writeBack.mode` 必填**，不設就 render 失敗。正式環境用 `pr-github` 或 `pr-gitlab`；`direct` 的寫入只留在 pod 裡，不會送到 exporter。
- **先在 Git 或 Google 等身分提供者建好 OAuth app**，並把 `oauth2-proxy-secrets` 換成真的值；chart 建的是佔位內容。
- **副本數固定為 1**：tenant-api 以單一寫入者保證 commit 順序。
- **NetworkPolicy 不能關**，關掉會 render 失敗。
- **拼錯的參數不一定會被擋下**：最上層與 `writeBack`、`rbac`、`oauth2Proxy`、`confDir` 等區塊的錯字會讓安裝失敗，`tenantApi`、`ingress`、`resources` 等區塊裡的錯字則會被忽略（範圍見 `values.schema.json`）。

## 最常改的參數

| 參數 | 什麼時候改 |
|---|---|
| `gitRepoUrl` | 放 conf.d 的 Git repo；PR 模式必填，要用 `https://` |
| `confDir.configSubdir` | 設定放在 repo 的子目錄時必填；`da-tools init` 產生的 repo 填 `conf.d` |
| `writeBack.mode`、`writeBack.token` | 選寫回方式，並指定放 token 的 Secret |
| `oauth2Proxy.provider`、`oauth2Proxy.redirectUrl` | 換成你的身分提供者與網址 |
| `rbac` | 指派群組與權限 |
| `ingress` | 讓瀏覽器連得到 |
| `tenantApi.prometheusUrl` | 要在畫面上查指標與試算自訂告警時 |
| `federation.enabled` | 讓租戶拉回自己的指標時 |

## pod 裡有什麼

| 容器 | 做什麼 |
|---|---|
| `oauth2-proxy` | 登入，並把身分帶給 API；瀏覽器唯一的入口 |
| `tenant-api` | API 本身，只在 pod 內的 socket 收 API 請求 |
| portal | 管理畫面的靜態檔 |
| generator | 每次寫入前檢查整棵 conf.d |
| recipe-preview | 試算自訂告警會不會觸發，可關（`recipePreview.enabled`） |
