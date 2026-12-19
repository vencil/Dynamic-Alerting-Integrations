---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-19T04:16:04+00:00
---
- **tenant-api chart 不再複製 binary 的預設值（helm；[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`tenantApi.reloadInterval`、`tenantApi.server.timeouts.{read,write,idle}`、`maxBodyBytes`、`maxBatchBodyBytes`、`maxTenantDocBytes` 的預設改為空字串，空值不傳給容器、由 tenant-api 套用自己的預設（數值不變，見 `components/tenant-api/README.md`）。預設安裝升級時 tenant-api 容器的 env 與 args 少了這幾項，pod 會滾動一次；有自行設定的值照舊傳入。
