---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-19T04:16:04+00:00
---
- **tenant-api chart 不再複製 binary 的預設值（helm；[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`tenantApi.server.timeouts.{read,write,idle}`、`maxBodyBytes`、`maxBatchBodyBytes`、`maxTenantDocBytes` 的預設改為空字串，空值不傳給容器、由 tenant-api 套用自己的預設（數值不變，見 `components/tenant-api/README.md`）。預設安裝升級時 tenant-api 容器的 env 少了這幾項，pod template 因此改變，升級會重建 pod 一次（Recreate 策略下有一段停機），生效的數值不變；有自行設定的值照舊傳入。`tenantApi.reloadInterval` 仍保留 `30s`：它是容器唯一的 arg，而沒有 arg 時映像 CMD 的 `--addr`、`--config-dir` 會蓋掉 `TA_ADDR`、`TA_CONFIG_DIR`，因此 chart 改為拒絕空值。
