---
section: Changed
topic: portal
issues: [4839]
created: 2026-12-14T16:21:37+00:00
---
- **portal 三處改由資料推導（portal；[#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)）**：federation token 的「即將到期」改看每個 token 自己的壽命，剩不到三分之一才標（`issued_at` 缺或讀不懂就不標），短效 token 不再一發出就被標記。Hub 的「看所有角色的工具」改成網址的保留值 `?role=all`，選它、或以存下的「看全部」進站，網址都會寫上，分享出去對方看到的就是全部，不會被對方自己存的視圖取代；`check_hub_registry.py` 因此禁止角色取名 `all`，並要求每個角色有 `icon:`。入門精靈的角色選項改在 build 時由 `tool-registry.yaml` 的 `roles:` 注入，名稱與說明改用 registry 的寫法，與 Hub 一致；`journeys.js` 只留各角色的目標。
