---
section: Fixed
topic: portal
issues: [4898]
created: 2027-01-02T07:36:37+00:00
---
- **入口網站：螢幕閱讀器會念出操作結果，焦點不再掉出畫面（portal；[#4898](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4898)）**：租戶管理器的搜尋失敗、搜尋後剩幾個租戶、選取了幾個租戶，原本都不會念出，現在會。Federation token 對話框在簽發、輪替、撤銷之後，焦點移到結果上；撤銷前的確認會念出是哪一個 token。維護／靜默對話框套用後，焦點移到「關閉」。首頁按「換角色」後，焦點回到角色選擇。租戶管理器有了標題，可以用標題跳段；裝飾符號不再念出，卡片上相鄰的字不再連在一起。
