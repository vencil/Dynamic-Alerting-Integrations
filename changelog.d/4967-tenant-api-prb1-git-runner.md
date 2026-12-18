---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-18T20:30:00+00:00
---
- **tenant-api：每筆寫入啟動的 git 子行程變少（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：direct 單筆寫入從 27 個降到 19 個，3 個租戶的批次從 41 個降到 30 個。repo 位置改成只向 git 問一次後快取；批次內同一個 serving 檔的乾淨檢查只做一次。git 呼叫收成單一執行器，唯讀呼叫一律帶 `--no-optional-locks` 且逾時不清鎖。GitHub 與 GitLab client 共用同一個 transport 與分頁上限常數。HTTP API、錯誤碼、metric 與設定都不變。
