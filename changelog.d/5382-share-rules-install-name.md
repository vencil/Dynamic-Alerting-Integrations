---
section: Added
topic: da-tools
issues: [5382]
created: 2027-01-01T05:00:00+00:00
---
- **各租戶的安裝名稱不同時，`da-tools onboard --share-rules` 也能合成一條規則（da-tools；[#5382](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5382)）**：chart 把 Helm 安裝名稱寫進 `pod` 之類的條件時，原本每個名稱各留一條。現在名稱會寫進規則檔的租戶清單，共用規則從資料取出名稱來比對。告警文字或標籤用到名稱時，告警會多一個 `migrated_install` 標籤。從資料看不出名稱到哪裡為止的條件仍各留一條。說明見 [CLI 參考](docs/cli-reference.md#onboard)。
