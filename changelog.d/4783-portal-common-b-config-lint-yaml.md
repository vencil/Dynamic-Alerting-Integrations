---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T10:43:37+00:00
---
- **Config Lint 改用 portal 共用的 YAML 讀取，貼上 `_defaults.yaml` 不再把平台區塊當租戶（da-portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：Config Lint 原本用一支手寫的逐行解析器，帶引號或行尾註解的 `group_wait`／`repeat_interval` 讀不懂只好略過；現在與其他頁一樣以 YAML 讀取，`'2s'` 與 `2s` 得到同樣的判斷。把 conf.d 的 `_defaults.yaml` 整份貼進來時，`state_filters`、`dimensions`、`defaults` 等平台區塊原本被當成租戶並報「租戶 id 不合規則」，現在改為一則說明這是平台預設檔、這頁不檢查那些區塊。
