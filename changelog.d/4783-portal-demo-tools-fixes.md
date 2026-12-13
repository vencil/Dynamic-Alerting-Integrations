---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T07:13:56+00:00
---
- **portal 示範工具：連結與指令都指向真的東西（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：入門總覽的 6 個工具連結改走 `jsx-loader.html?component=`（原本的 `<tool>.html` 在 da-portal 會被靜默退回 Hub），Deployment Wizard 的兩個連結不再跳出 Pages 的 base path；不存在的 `da-tools alert-create`、`guard defaults-impact --pr`、`make verify-release VERSION=` 換成真實指令。
