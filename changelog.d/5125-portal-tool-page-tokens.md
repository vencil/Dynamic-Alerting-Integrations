---
section: Fixed
topic: portal
issues: [5125]
created: 2026-12-24T21:00:00+00:00
---
- **工具頁與 Hub 用同一套顏色，並補上跳到主要內容的連結（portal；[#5125](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5125)）**：
  - 工具頁載入器自己寫死的色碼全部改用 `--da-*` token，頁面底色與 Hub 一致；錯誤訊息框在深色主題也換成深色。
  - 每個工具頁與導覽步驟的第一個 Tab 停駐點是「跳到主要內容」，略過步驟列與頁首直接到工具。以前只有 Hub 有。
  - 依賴關係圖選中的節點，標籤對比在兩個主題都達到 WCAG AA。
  - 移除沒有使用者的 toast 與主題圖示樣式。
