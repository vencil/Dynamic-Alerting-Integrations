# da-portal 快速試用

> 在瀏覽器裡試算閾值、測 PromQL、檢查設定。只需要 Docker。

```sh
docker run --rm -p 8080:80 \
  --add-host tenant-api.monitoring.svc.cluster.local:127.0.0.1 \
  ghcr.io/vencil/da-portal:v0.0.0-dev
```

`--add-host` 只有 v2.9.0 映像需要，少了它容器會啟動失敗。 <!-- image-caveat: v2.9.0 -->

打開 <http://localhost:8080>。大多數工具只在瀏覽器裡執行，不需要後端。有哪些工具見[互動工具](../../docs/interactive-tools.md)。

⚠️ 租戶管理與儲存檢視需要 tenant-api，單獨執行時只會看到示範資料或離線提示。要試這些功能，先按 Ctrl-C 停掉上面的容器，再用 try-local：

```sh
cd try-local
docker compose up oauth2-proxy    # 第一次會先 build
```

一樣打開 <http://localhost:8080>。

## 接下來

- 部署與設定：[da-portal README](README.md)
- 正式環境，含租戶管理：[`tenant-api` chart](../../helm/tenant-api/README.md)
- 正式環境，只要離線工具：[`da-portal` chart](../../helm/da-portal/README.md)
