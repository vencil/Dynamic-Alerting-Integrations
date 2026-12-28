---
section: Fixed
topic: tenant-api
issues: [5198]
breaking: true
created: 2026-12-25T17:11:00+00:00
---
- **⚠️ Breaking：兩個鍵送出同一條 series 的寫入改為拒收（tenant-api、da-guard；[#5198](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5198)）**：租戶同時寫 `container_cpu: "90:critical"` 與 `container_cpu_critical` 時，exporter 的 `/metrics` 會對**所有**租戶回 500。tenant-api 與 `generate-routes --validate` 原本放行，只有 da-guard 主檢查擋得到。共用鍵判決現在報 `series_collision`（error），並在 `same_series_as` 點名其餘的鍵：tenant-api 的寫入回 400、同步批次回 422、非同步批次的任務以 failed 結束（兩個鍵都從 profile 繼承時也擋），`--validate` 結束碼 1（kind `key_series_collision`）。修法：只留一個鍵。da-guard 主檢查的 `metrics_not_gatherable` 現在一次點名所有時段的撞名，不再只報第一個時段。`da-guard key-verdict` 的文件格式升到 `v7`，da-tools 要與 da-guard 一起升級。exporter 行為不變。
