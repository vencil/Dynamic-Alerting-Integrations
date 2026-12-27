# da-portal chart

> English: [README.en.md](README.en.md)

把互動工具當靜態網頁提供：不登入、沒有 API、不轉送請求。適合只要離線工具，或網路隔離的環境。

⚠️ **要登入、要管理租戶，請改裝 [`tenant-api`](../tenant-api/README.md)**。它的 pod 已經帶了同一個畫面。這個 chart 裡要用 API 的工具會顯示離線提示。

全部參數見 [VALUES.md](VALUES.md)。

## 安裝

```bash
helm install da-portal oci://ghcr.io/vencil/charts/da-portal --version 0.0.0-dev -n monitoring
kubectl -n monitoring port-forward svc/da-portal 8080:80
```

`--version` 請填 [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 上的版號；原始碼裡 `-dev` 結尾的是佔位值，裝不起來。

⚠️ v2.9.0 沒有發布這個 chart。下一次發布前請 clone 本 repo，改用 `./helm/da-portal`，並[自己 build 映像](../../components/da-portal/README.md#自己-build)，推到叢集拉得到的映像庫，再用 `image.repository`、`image.tag` 指過去。repo 裡的 chart 不能配 v2.9.0 映像，nginx 會啟動失敗。 <!-- image-caveat: v2.9.0 -->

開 `http://localhost:8080/`。要長期提供，自己加 Ingress 或 LoadBalancer，並把該控制器的 namespace 列進 `networkPolicy.allowedNamespaces`。

## 換成自己的資料

ConfigMap 裡的 `.json`、`.yaml`、`.yml` 會取代映像裡直接放在 `/assets/` 下的同名檔；沒放的檔照用映像的。其他格式（例如 CSS）與子目錄裡的檔換不掉。

```bash
kubectl -n monitoring create configmap da-portal-custom --from-file=platform-data.json
helm upgrade --install da-portal oci://ghcr.io/vencil/charts/da-portal --version 0.0.0-dev -n monitoring \
  --set customData.enabled=true --set customData.configMapName=da-portal-custom
```

## 排障

| 現象 | 原因與處理 |
|---|---|
| 工具顯示示範資料或離線提示 | 正常，這個 chart 沒有 API |
| 連不到 | 來源的 namespace 不在 `networkPolicy.allowedNamespaces` |
| 換了 ConfigMap 但畫面沒變 | 檔名要和 `/assets/` 底下的一樣，而且只能是 `.json`、`.yaml`、`.yml` |
| `helm upgrade` 說參數不存在 | 舊版的登入相關參數（`oauth2Proxy`、`ingress` 等）已移除，改用 `tenant-api` |
