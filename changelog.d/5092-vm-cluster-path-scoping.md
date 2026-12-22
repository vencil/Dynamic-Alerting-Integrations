---
section: Security
topic: federation
issues: [5092]
created: 2026-12-22T17:00:00+00:00
---
- **federation-gateway 的 `vm-cluster` 模式可讀到其他帳號的指標（helm；federation-gateway chart 0.13.0；[#5092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5092)）**：`/api/v1/` 以外的路徑原樣送到 vmselect，持有合法 token 的租戶可用 `/select/<別的帳號>/…` 或 `/select/multitenant/…` 讀到別人的指標，也能列出所有帳號。現在只轉送改寫過的 `/api/v1/` 路徑，其他一律 403；`/api/v1/rules`、`alerts`、`notifiers` 也回 403，因為 vmselect 設了 `-vmalert.proxyURL` 時會不帶帳號轉給 vmalert。租戶 id 不是 1–4294967295 的十進位整數（例如 `multitenant`、`0`、`db-a`）也回 403。只影響 `mode: vm-cluster`；⚠️ 用這個模式的部署請儘快升級，直接打 `/select/…` 的查詢要改用 `/api/v1/…`。
