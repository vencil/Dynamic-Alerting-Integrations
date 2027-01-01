---
section: Removed
topic: exporter
issues: [1231]
breaking: true
created: 2027-01-01T12:24:52+00:00
---
- **閾值鍵 `mysql_cpu` 不再讀取，改用 `mysql_threads_running`（exporter、da-guard、tenant-api；[#1231](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1231)）**：舊名稱會讓人以為是 CPU 使用率，它的值一直是同時執行的執行緒數。只有名稱變，數字不用改；`mysql_cpu_critical` 改成 `mysql_threads_running_critical`。`conf.d/` 每一層都要改，包含根目錄 `_defaults.yaml` 與 profile。還寫舊名稱的話，這條 MariaDB 告警不會照那個值響，`da-tools validate-config` 與 `da-guard key-verdict` 會判為錯誤並指出新名稱，tenant-api 則拒絕寫入檔裡還有舊名稱的租戶，改名後才能寫。v2027.1.0 兩個名稱都讀，可以先改設定再升級；從 v2.9.x 直接升級，設定、exporter 與規則包要一起換。自己寫的規則或儀表板若讀 `user_threshold{component="mysql",metric="cpu"}`，改成 `metric="threads_running"`。計算舊名稱數量的指標 `da_config_deprecated_keys` 一併移除。 `da-tools threshold-recommend --json` 不再有 `canonical_key`；直接讀 `da-guard` 輸出的程式：子命令 `key-spellings` 移除，`served-values`（v10）不再有 `legacy_twin`，兩者的 `key_checks`（`key-verdict` 為 v8）不再有 `replacement_head`。
