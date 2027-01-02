---
section: Added
topic: da-tools
issues: [5382]
created: 2026-12-31T23:30:00+00:00
---
- **`da-tools onboard --share-rules` 把各租戶相同的告警規則合成一套（da-tools；[#5382](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5382)）**：同一份 Helm chart 裝給很多 namespace 時，產出一份所有租戶共用的規則檔，閾值移到 conf.d，之後可以逐租戶調整。不能轉換的規則留在原處並列出原因，也可以用 `--keep` 指定要留下的；每條原規則都列出切換後該刪還是該留。漏了租戶條件的規則會補上，行為改變的地方逐條標出。重跑時若共用中的告警從輸入消失就拒絕產出，確定要結束時用 `--drop`。指標本身帶有 `tenant` 標籤時，原本的值改放在 `migrated_tenant`。namespace 和租戶 ID 不同名時用 `--config-dir` 查對照。新舊告警用 `da-tools verify-shared-rules` 比對。每條共用告警都帶 `da_migrated: "true"`，在租戶寫上 `_routing_migrated: active` 之前不會通知，所以可以先和舊規則並行。上線順序見 [CLI 參考](docs/cli-reference.md#onboard)。
