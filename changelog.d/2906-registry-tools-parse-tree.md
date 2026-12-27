---
section: Changed
topic: confd-family
issues: [2906]
breaking: true
created: 2026-10-20T12:00:00+00:00
---
- **⚠️ Breaking：`check_threshold_registry --regen` 寫任何檔前先判定所有生成面（tools；[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）**：`--regen` 改成先算好 registry 文字與所有生成面、判定完 conf.d 檔（由 `da-guard write` 判與寫，見 #3206 的片段）；被拒或改到 conf.d 而沒有 da-guard 時，registry 與生成面一個檔都不寫、結束碼 2（過去先寫 registry、再逐檔寫生成面，只檢查 PyYAML 能否解析）；檢查模式不變。
