---
section: Changed
topic: tools
issues: [1560]
breaking: true
created: 2026-11-04T23:46:27+00:00
---
- **⚠️ BREAKING：receiver 憑證欄位接上 Secret 參照，Secret 名稱由租戶 id 推導（[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）**：webhook／Rocket.Chat `url`、Slack `api_url`、Teams `webhook_url`、PagerDuty 兩 key、email `auth_password`、webhook `http_config` 的認證欄位（basic_auth、authorization、bearer_token、tls_config.key、oauth2 三欄、header `secrets`），可寫 `{secret: {key}}`（`da-<tenant>`）或 `{secret: {shared, key}}`（policy `shared_secrets`，`fields` 寫完整欄位路徑）。產生器 render 成 `*_file: <root>/<secret-name>/<key>`，`<root>` 預設 `/etc/alertmanager/secrets`（`--secret-mount-root`）。`auth_password`、`http_config` 各欄在租戶的 receiver 只收自己的 Secret、在平台級 `_routing_enforced` 只收共用的，都要 `allowed_domains` 放行目的地、不經 `proxy_url`；`tls_config.key` 以外另需 `follow_redirects: false`。違反則該 receiver 不產出。BREAKING：secretRef 不收 `name`；`shared_secrets` 寫壞時 policy 不可用（結束碼 2）；repo 的 `watchdog-heartbeat` 改掛 `/etc/alertmanager/secrets/watchdog-heartbeat/`（固定路徑，不隨 `<root>`）。見 [通知路由與收件者](docs/integration/notification-routing.md#憑證放在-secret)。
