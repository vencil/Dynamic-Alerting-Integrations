# threshold-exporter 快速試用

> 把 YAML 裡的閾值變成 Prometheus 指標；改一個數字、存檔就生效，不用重啟。需要 Go（版本見 [`app/go.mod`](app/go.mod)）。

在 `components/threshold-exporter/` 執行：

```sh
(cd app && go build -o ../threshold-exporter .)
./threshold-exporter --config-dir ./config/conf.d      # 監聽 :8080，用 --listen 改
```

另開一個終端機：

```sh
curl -s localhost:8080/metrics | grep -E 'metric="(cpu|memory)".*tenant="db-a"'
```

```
user_threshold{component="container",metric="cpu",severity="warning",tenant="db-a"} 70
user_threshold{component="container",metric="memory",severity="warning",tenant="db-a"} 85
```

`cpu` 的 70 來自 [`config/conf.d/db-a.yaml`](config/conf.d/db-a.yaml)；`memory` 這個租戶沒設，所以用平台內建的 85。

**改一個數字**：把 `db-a.yaml` 的 `container_cpu` 改成 `"60"` 存檔，等 30 秒內（`--reload-interval`）再執行一次 `curl`，值就變了。

## 接下來

- 設定怎麼寫、怎麼部署：[threshold-exporter README](README.md)
- 端點、旗標、指標：[REFERENCE](REFERENCE.md)
- 正式環境：[`threshold-exporter` chart](../../helm/threshold-exporter/README.md)
- 看閾值觸發告警的完整過程：[try-local](../../try-local/README.md)
