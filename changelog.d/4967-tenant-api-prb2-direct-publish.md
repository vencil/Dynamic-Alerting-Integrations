---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-18T21:00:00+00:00
---
- **tenant-api：直寫單筆改成先 commit、再寫服務中的租戶檔（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`PUT /tenants/{id}`、custom-alerts `PUT` 等直寫單筆，在暫時 index 裡用 `git add`（從暫存工作樹）建 blob，eol、`.gitattributes` 與 `core.fileMode` 的處理和批次相同，順序是 index、compare-and-swap、最後才寫工作樹，與批次相同。exporter 掃描或不拿鎖的讀取不會再看到沒 commit 的內容；寫入失敗時租戶檔完全不動。已發布但工作樹沒跟上時照樣回成功，由下次寫入或重啟收尾。publish marker 只剩一種格式，舊版留下的照樣收尾。錯誤碼與 HTTP 狀態不變（`index.lock` 被占用仍是 503）。
