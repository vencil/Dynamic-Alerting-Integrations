---
section: Changed
topic: try-local
issues: [1011]
created: 2026-12-16T18:00:00+00:00
---
- **try-local 的 Unix socket 拓樸對齊 tenant-api chart，並由測試鎖住（[#1011](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1011)）**：三條 socket（API 的 human socket、generator、recipe-preview）在 try-local 與 chart 各自手寫，先前已不一致——撥號端（tenant-api 撥 generator／recipe-preview、oauth2-proxy 撥 tenant-api）在 try-local 是可寫掛載，generator 的 socket 目錄不在記憶體裡。現在三個撥號端都改成唯讀掛載、generator 的 socket 目錄改為 tmpfs（與另兩條相同，uid 10001、mode 0770），generator 服務也明寫 `user: "10001:10001"`。新測試 `tests/helm/test_trylocal_socket_topology_parity.py` 從 `helm template` 的輸出與 compose 檔各自解析出每條 socket 的服務端、撥號端、掛載者與唯讀與否、目錄是否在記憶體、兩端是否同 uid，兩邊不同就紅；期望值全部取自 chart，不寫在測試裡。Service 名稱、port 與 compose 的 network alias 不在比對範圍：API 只走 socket，alias 只為釘住的 portal 映像而存在，兩邊沒有共同契約。
