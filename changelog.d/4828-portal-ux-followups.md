---
section: Fixed
topic: portal
issues: [4828]
created: 2026-12-14T00:08:59+00:00
---
- **portal 的六個既有 UX 問題（da-portal；[#4828](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4828)）**：租戶管理器的「刪除已存視圖」改成先在清單選定、再按「刪除」，用方向鍵瀏覽清單不再直接跳出刪除確認；「刪除」鈕的名稱帶出要刪的視圖。Hub 的語言鈕顯示要切換到的語言（「中文」／「EN」），名稱以看得到的字開頭；主題鈕的名稱跟著介面語言。Hub「構建自訂流程」的工具鈕是切換鈕（`aria-pressed`），至少 32px 高，觸控螢幕上 44px。Threshold Calculator 在 390px 寬不再左右捲動，顏色改用設計 token，淺色與深色主題都通過 AA 對比。工具載入失敗時（不存在或暫時連不上，loader 分不出這兩種），錯誤頁只寫工具名稱與這兩種可能，不再顯示 loader 嘗試的檔案路徑。Multi-Tenant Comparison 與 YAML Playground 的英文依數量寫 1 tenant／2 tenants，不再寫 tenant(s)。
