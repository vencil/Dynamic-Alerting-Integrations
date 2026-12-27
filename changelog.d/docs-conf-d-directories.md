---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T14:20:00+00:00
---
- **conf.d 分目錄的三頁併成一頁**：`scenarios/multi-domain-conf-layout`、`flat-to-conf-d-cutover-decision`、`manage-at-scale`（中英）改寫成[把 conf.d 分成目錄](docs/integration/conf-d-directories.md)，範例輸出都是實際執行的結果。舊頁說 `migrate_conf_d.py` 會把共同的值抽到各層 `_defaults.yaml` 並改檔名，其實它只搬檔案。新頁補上舊頁沒寫的代價：放在子目錄的租戶，管理介面只能看、不能改。查一個值來自哪一層改用 `da-tools explain-keys`，不需要 repo。舊網址會變成 404。
