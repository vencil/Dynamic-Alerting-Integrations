---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T08:03:20+00:00
---
- **threshold-exporter 要給多少記憶體與 CPU，改用實測值**：原本的「部署容量規劃」頁刪除，內容移到 chart 的 README（中英文）。舊表的記憶體建議太低：約 5,000 個租戶照舊表給 256Mi 會因記憶體不足而重啟；1,000 個租戶又有兩個 Prometheus 時，chart 預設的 128Mi 也不夠。新表依閾值序列數給記憶體、`goMemLimit` 與 CPU；已照舊表設定的請重新對照。另外，用 Docker 執行 da-tools 的說明縮短，先給可以照貼的 shell 函式。
