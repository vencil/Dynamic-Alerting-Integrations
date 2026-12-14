---
section: Changed
topic: da-tools
issues: []
created: 2026-12-12T19:10:00+00:00
---
- **`batch-diagnose`、`threshold-recommend`、`threshold-govern` 改為批次讀取，輸出不變（da-tools）**：`batch-diagnose` 整棵 conf.d 只交給 da-guard 解析一次（原本每個租戶多一次），四個 Prometheus 查詢各送一次、不帶租戶過濾，再依列上的 `tenant` 標籤分給各租戶；MariaDB Pod 改用一次 `kubectl get pods -A -l app=mariadb` 列出，這需要跨 namespace 列 Pod 的權限，沒有時自動退回逐 namespace 讀取。`threshold-recommend`／`threshold-govern` 同一個 observed series 把多個租戶合成一個 `tenant=~"…"` 範圍查詢（每批大小見 #4764 那條）；百分位仍在 client 端計算。批次查詢失敗時退回逐租戶查詢（Prometheus 不回應時例外，見 #4764 那條），報告、`--json` 與退出碼都與過去相同；只指定一個租戶時的請求不變。
