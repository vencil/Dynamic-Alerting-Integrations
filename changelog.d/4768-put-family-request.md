---
section: Changed
topic: tenant-api
issues: [4768]
breaking: true
created: 2026-12-13T05:43:57+00:00
---
- **⚠️ breaking：tenant-api 的 `/diff`、`/validate` 與 `PUT /tenants/{id}` 讀同一份 request（tenant-api；[#4768](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4768)）**：`/diff` 的 body 一律是租戶 YAML，不再收 `{"proposed":...}` JSON 信封。兩個預覽都照 `PUT` 判 `X-DA-Base-Hash`：過期時 `/diff` 回 409 `CONFLICT` 加 `current_source_hash`，`/validate` 回 `valid: false` 加 `code: CONFLICT`（只在直寫模式；PR 模式的 `/validate` 不判雜湊，回 `not_judged: pr_mode`）；看到遮罩預覽的呼叫者帶它回 403。`X-DA-Base-Hash` 出現兩行以上回 400（以前取第一行）。
