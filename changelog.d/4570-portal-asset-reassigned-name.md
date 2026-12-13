---
section: Fixed
topic: ci
issues: [4570]
created: 2026-12-13T22:30:00+00:00
---
- **portal 資產出貨檢查只追 `const` 宣告的識別字（lint；[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`check_portal_asset_shipping.py` 過去把 `let p = '/assets/a.json'; p = …; fetch(p)` 當成載入 `a.json`，實際載入的檔沒出貨也看不到。現在只有整個檔案裡唯一一個 `const <名稱> =` 宣告會被追到值（語言保證它不會再被賦值）；以 `let`／`var` 宣告的名稱一律判讀不出、結束碼 2，需改成 `const`、改寫或列入豁免。`docs/assets/jsx-loader.html` 的 `distUrl` 已改為 `const`。
