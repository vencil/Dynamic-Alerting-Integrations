---
section: Changed
topic: tenant-api
issues: [4628]
created: 2026-12-07T00:00:00+00:00
---
- **寫入面的 scope 判斷改從宣告租戶的那個檔讀標記，與列表一致（tenant-api；[#4628](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4628)）**：宣告在子目錄、共用檔，或根目錄只有空殼的租戶，federation 管理（token 簽發／撤銷、policy、log visibility）、群組成員、憑證遮罩與寫入的範圍 gate，原本一律把它當成未標記，限制環境或 domain 的規則因此拒絕，即使它的標記相符；而列表與離線的 `config check --kind scope` 都讀得到它的標記。現在各個面用同一個函式決定標記讀自哪個檔：根目錄以它命名的檔有宣告它就讀那個檔，否則讀 exporter 認定宣告它的檔裡它自己的區塊（`/metrics` 的讀法）。以它命名的檔讀不到或無法解析時，標記一律當成讀不到，不改讀別的檔，免得另一個檔的作者趁原檔壞掉時替它決定範圍。需要找宣告檔時，每一次判定最多走一次 conf.d（Writer 的有上限走訪；2500 個租戶在帶前次掃描時約 11ms）；一個請求若判定多次（群組的更新與刪除會在狀態鎖內再判一次，寫入衝突重試時再判），每次各走一次，涉及的租戶若根目錄以它命名的檔都宣告了它，就完全不走（只有空殼的仍要走）；走訪失敗時當成未標記。
