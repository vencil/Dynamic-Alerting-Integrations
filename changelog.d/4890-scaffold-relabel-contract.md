---
section: Changed
topic: tools
issues: [4890]
created: 2026-12-17T00:11:19+00:00
---
- **`scaffold --namespaces`（N:1）的 relabel 片段改成可直接接在共用 `tenant-exporters` job 末尾（tools；[#4890](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4890)）**：片段不再用 namespace 名單 `keep`：貼進所有租戶共用的 job 時，舊片段會丟掉其他租戶的 target，第二個租戶的片段也會丟掉第一個的。現在只做 namespace→tenant 對映，並以抓取契約的「標準尾段」結尾（`namespace`、`pod` 各一條 copy 加一條非空 `keep`，`diagnose` 靠它們找租戶的 Pod；定義與 lint 共用 `_lib_metric_sources.standard_tail`）；頭註寫明要接在 job 的 `tenant` 那一步之後。測試會把產生的片段併進 repo 的 job 跑 scrape 契約檢查，契約改了片段會一起紅。
