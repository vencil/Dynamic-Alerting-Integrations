---
section: Changed
topic: tenant-api
issues: [4623]
breaking: true
created: 2026-12-07T00:30:54+00:00
---
- **⚠️ breaking：`GET /tenants` 與 `GET /tenants/{id}` 涵蓋 exporter 服務的每個租戶（tenant-api；[#4623](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4623)）**：根目錄沒有以它命名之檔案的租戶——宣告在子目錄、與其他租戶共用一檔、或在以別的 id 命名的檔裡——原本在列表上看不到，`GET` 回 404，portal 因此看不到 exporter 正在服務的租戶。現在列表多出這些列，`GET` 回唯讀的 effective 結果，帶 `managed_by: "git"` 與新的 `git_managed_reason: "no_own_file"`。欄位與 metadata 取自宣告檔裡它自己的區塊，`resolved_thresholds` 是 exporter 完整載入的結果（含子目錄 `_defaults.yaml` 的串接，最多 30 秒舊）；取不到時（快照建不起來，或寫入佔住樹時手上那份已超過 30 秒）欄位不出現，不回 `[]`；根目錄的空殼由別的檔服務時也一樣，不再回會被讀成「沒有閾值」的 `[]`。還沒有任何一次載入完成時，列表只列根目錄檔案的列，不往根目錄以下走，因此暫時沒有這些列。根目錄有以它命名的檔、但那個檔沒宣告它（空殼、`id_mismatch`）時，同樣改從真正宣告它的檔取值。根目錄的租戶檔照舊各一列，寫入面不變（這類租戶的寫入回 409 `TENANT_DECLARED_ELSEWHERE`）。寫入面的 scope 判斷讀它們的標記與列表相同，見 [#4628](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4628)。
