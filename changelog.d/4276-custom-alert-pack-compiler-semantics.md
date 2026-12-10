---
section: Added
topic: da-tools
issues: [4276]
created: 2026-12-10T00:45:00+00:00
---
- **自訂告警規則包標頭記錄編譯器版本與語意等級（da-tools；[#4276](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4276) 後續）**：`compile-custom-alerts` 產生的 `rule-pack-custom-alerts.yaml` 檔頭多兩行：`# Compiler: da-guard <版本>` 與 `# Custom-alert semantics: <N>`。recipe_id 不變而編譯後語意改變時，等級會升；`--check` 讀到低於本版等級（或沒有記錄）的包，會明說「用本版 da-tools 重新編譯」，讀到較新的包則要求改用較新的 da-tools、不建議重新產生；寫入時覆蓋較新的包只印警告。⚠️ 升級後第一次 `--check` 會因檔頭多出這兩行而要求重新編譯一次；只有版本行不同不算漂移。
