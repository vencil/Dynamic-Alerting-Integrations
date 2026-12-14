---
section: Added
topic: portal
issues: [4783, 4839]
created: 2026-12-13T18:20:13+00:00
---
- **租戶管理器補齊各物件的生命週期操作（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：群組可改名、加入選取的租戶、移除成員（附復原）；已存視圖可改名、覆寫前確認、標示目前套用的視圖，並支援 `?view=<id>` 深連結，刪除改走共用確認對話框並可復原；federation token 顯示剩餘時間（不足一天改以小時、不足一小時以分鐘顯示），剩不到該 token 自身壽命（簽發到到期）的三分之一時標「即將到期」，讀不到簽發時間就不標（[#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)），可輪替（簽發同類型新 token 後再決定撤銷舊的）；自訂告警編輯器有「放棄變更」、無變更時不能儲存、遇到 409 可在對話框內載入最新版本比對再決定，已提交但 tenant-api 尚未重載時顯示為已儲存；維護／靜默對話框可產生「提前解除」片段並說明到期與生效時間；租戶的新增與下線指向 `da-tools scaffold`／`da-tools offboard` 與租戶生命週期指南；卡片上無法得知的模式顯示「—」並說明原因。
