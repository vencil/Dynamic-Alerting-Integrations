# da-portal (v0.0.0-dev)

<!-- 標題版號、映像 tag 與 chart 版本在 main 上是佔位值，發版時由 stamp_release.py 填入。 -->

> 把瀏覽器互動工具包成一個靜態網站映像。離線可用，不需要資料庫、環境變數或外部 CDN。

本頁給**部署或客製這個網站的人**。想知道有哪些工具、怎麼用，看[互動工具總覽](../../docs/interactive-tools.md)。

| 你想要 | 看這裡 |
|---|---|
| 2 分鐘內打開來玩 | [QUICKSTART](QUICKSTART.md) |
| 裝到叢集 | [部署](#部署) |
| 換成自己的資料或主題 | [客製](#客製) |
| 新增或修改一個工具 | [`tools/portal/`](../../tools/portal/README.md) |

## 部署

先決定要不要登入：

| 需求 | 做法 |
|---|---|
| 管理租戶、改告警設定（要登入） | 裝 [`tenant-api` chart](../../helm/tenant-api/README.md)，它的 pod 已帶這個網站 |
| 只要離線工具 | 裝 [`da-portal` chart](../../helm/da-portal/README.md)，或直接跑容器 |

```bash
# 只要離線工具：Kubernetes
helm install da-portal \
  oci://ghcr.io/vencil/charts/da-portal --version 0.0.0-dev \
  -n monitoring --create-namespace

# 只要離線工具：Docker
docker run -p 8080:80 \
  --add-host tenant-api.monitoring.svc.cluster.local:127.0.0.1 \
  ghcr.io/vencil/da-portal:v0.0.0-dev
```

版號請填 [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 上的；原始碼裡 `-dev` 結尾的是佔位值，映像庫沒有。

⚠️ v2.9.0 有兩點不同：映像啟動時會找 tenant-api，所以上面多了 `--add-host`；chart 沒有發布，請 clone 本 repo 改用 `./helm/da-portal`，並[自己 build](#自己-build) 映像，推到叢集拉得到的映像庫，再用 `image.repository`、`image.tag` 指過去。repo 裡的 chart 不能配 v2.9.0 映像，nginx 會啟動失敗。 <!-- image-caveat: v2.9.0 -->

這個映像不登入，也不轉送任何請求。單獨執行時，Tenant Manager 等需要 API 的工具會顯示示範資料或離線提示。

## 客製

掛載檔案就能改，不必重新 build。檔案放在 `/usr/share/nginx/html/assets/` 底下：

| 檔案 | 改什麼 | 怎麼取得 |
|---|---|---|
| `platform-data.json` | 工具裡的規則包與預設值 | `make platform-data` |
| `flows.json` | 引導流程的步驟 | 手寫 |
| `dist/tool-registry.json` | 首頁列出哪些工具、文字、角色入口。只能隱藏或改寫，不能新增工具 | 從映像裡的同名檔改。v2.9.0 映像的檔名是 `tool-registry.yaml` <!-- image-caveat: v2.9.0 --> |
| `design-tokens.css` | 顏色、字型、間距 | 從映像裡的同名檔改 |

```bash
docker run -p 8080:80 \
  --add-host tenant-api.monitoring.svc.cluster.local:127.0.0.1 \
  -v ./my-platform-data.json:/usr/share/nginx/html/assets/platform-data.json \
  ghcr.io/vencil/da-portal:v0.0.0-dev
```

用 chart 部署時，`customData` 只能換前兩個檔。

要改 nginx 設定，把自己的檔案掛到 `/etc/nginx/conf.d/default.conf`，以[同版本的 `nginx.conf`](nginx.conf) 為範本：

- 保留 `include /etc/nginx/da-portal/security-headers.conf;`。這個檔在 v2.9.0 之後的映像才有。
- 不要在 `location` 裡加 `add_header`，nginx 會因此丟掉其他安全標頭。
- 不要自己加 `proxy_pass` 轉給 tenant-api。轉過去的請求沒有身分，要登入請用 `tenant-api` chart。

## 自己 build

```bash
make portal-image     # 從 repo 根目錄執行；工具在映像 build 時一併編譯
```

- 工具清單的唯一來源是 [`tool-registry.yaml`](../../docs/assets/tool-registry.yaml)，原始碼在 `tools/portal/src/`。
- 安全標頭只寫在 [`security-headers.conf`](security-headers.conf)。映像與兩個 chart 的 nginx 設定都 `include` 它，沒有副本。
- 發版：與其他元件一起、共用一個版號，見 [GitHub Release 操作手冊](../../docs/internal/github-release-playbook.md)。

## 排障

| 症狀 | 處理 |
|---|---|
| 首頁正常，工具白屏或 404 | 映像缺 `/assets/dist/`。用 repo 的 Dockerfile 重新 build |
| Tenant Manager 顯示 `prod-mariadb-01` 等示範租戶 | 離線時，確認 `platform-data.json` 有載入且裡面有租戶；有登入時，確認 tenant-api 在跑，且你有讀取權限。v2.9.0 映像離線時一律會混入示範租戶 <!-- image-caveat: v2.9.0 --> |
| 工具顯示舊資料 | 重新產生 `platform-data.json` 再掛載 |
| 頁面底部提示「入口網站可能剛更新」 | 重新整理。常見於滾動更新期間 |
| 「此部署不提供模擬預覽」 | 正常，模擬由 threshold-exporter 提供，這個網站不轉送 |

回報問題請附瀏覽器 console 紀錄，以及 `curl -I http://<網址>/assets/dist/<工具>.js` 的結果。
