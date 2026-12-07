---
section: Added
topic: tenant-api
issues: [3354]
created: 2026-12-04T12:00:00+00:00
---
- **產生器容器宣告自己支援的 conf.d 規模，並有指標、告警與每週量測守住它（[#3354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3354)）**：`generator_service.SUPPORTED_TENANTS`（2500 個租戶）是預設限制支援的規模，三條判準同時成立才算支援：記憶體上限下沒有一次判定被切斷（沒有寫入因記憶體回 422）、warm 判定（解析快取已滿）所需不超過判定期限的一半、cold 判定（剛啟動、沒有快取）所需不超過判定期限；「所需」是判定耗時加上容器保留給鍵的判決的時間。最先撐不住的是 warm 判定的時間（鍵的判決每筆寫入都讀整棵樹）；2500 為 CPU 慢三成的機器留了餘裕。`/metrics` 新增 `da_generator_tree_tenants`（最近一次判定讀到的樹有幾個租戶）與 `da_generator_supported_tenants`；兩者之比超過 0.8 持續 5 分鐘發新告警 `GeneratorTreeNearSupportedSize`（platform rule pack）。`measure_judgement_budget.py` 新增 `--criteria support`，在同一個判定程序裡接著量 cold 與 warm；⚠️ `--count` 的預設值改為 `SUPPORTED_TENANTS`（原本固定 5000）。動態連結（cgo）的 da-guard／da-read／da-crdecode 回 2 不量：其執行緒堆疊算進記憶體上限（[#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)）。新的每週 workflow `Generator Supported Scale` 在這個規模上跑同一個指令，不過或量不到都轉紅、排程執行時開 issue。CLI 參考的「支援規模」一句由 `make sync-counts` 照常數同步，`make version-check` 對帳。這是寫入路徑的規模，與告警路徑 threshold-exporter 量到的 5000 個租戶分開陳述。
