---
section: Changed
topic: tenant-federation
issues: []
breaking: true
created: 2026-12-26T08:00:00+08:00
---
- **⚠️ `da-tools fed-key` 的 `--namespace` 預設改為 `tenant-api`（原本是 `monitoring`）（ops）**：Pod 只掛得到自己 namespace 的 Secret，而標準安裝把 tenant-api 放在 `tenant-api`，照預設產生的金鑰它讀不到。tenant-api 裝在別的 namespace（包括 `monitoring`）的部署，要明確帶 `--namespace <tenant-api 所在的 namespace>`。
