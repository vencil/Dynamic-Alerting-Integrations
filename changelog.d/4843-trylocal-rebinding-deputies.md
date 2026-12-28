---
section: Changed
topic: tenant-api
issues: [4843]
breaking: true
created: 2026-12-15T17:00:00+00:00
---
- **⚠️ breaking：try-local 的其他服務不再能替 DNS rebinding 的網頁轉送請求（[#4843](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4843)）**：匿名 Admin 的 Grafana 能建帶 `Host: localhost:8080` 標頭的資料來源，把任意請求轉給 oauth2-proxy，繞過 ADR-303 §決策 第 5 層拿到開發管理員身分（已實測）。改為：Grafana 匿名角色 `Viewer`，`Host` 不是 `localhost` 的頁面一律 301（`/api/health` 除外）（`GF_SERVER_ENFORCE_DOMAIN`，`GF_SERVER_ROOT_URL` 跟著 `EXPOSE_GRAFANA_PORT`）；新增 `api` 網路，只有 oauth2-proxy 與 da-portal；Prometheus 拿掉 `--web.enable-lifecycle`。`tests/ops/test_trylocal_rebinding.py` 守住 socket volume 與網路的成員、禁 `network_mode`／`volumes_from`／`env_file`，`smoke.sh` 加 2e。影響：匿名使用者不能改儀表板或用 Explore；`127.0.0.1:3000` 轉到 `localhost:3000`；重載 Prometheus 改用 `docker compose kill -s SIGHUP prometheus`。Alertmanager 的 silence 與 Pushgateway 的寫入沒有開關，仍開著（只影響 demo 資料）。
