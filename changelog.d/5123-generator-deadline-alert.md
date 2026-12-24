---
section: Added
topic: rule-packs
issues: [5123]
created: 2026-12-23T22:00:00+00:00
---
- **新告警 `GeneratorJudgementNearDeadline`（[#5123](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5123)）**：產生器容器的寫入判定（含排隊）用掉時間預算一半以上時發 warning，在寫入因時間不夠被拒之前先通知；容器啟動後的第一次判定沒有快取，不算；一小時沒有判定就解除。告警需要產生器新增的計數器 `da_generator_judgement_runs_total`，搭配沒有它的舊映像時不會響。同時更正 `da_config_reload_trigger_total` 的說明：它計的是就地重載時判為有變更的租戶數，沒有 `reason="forced"` 這個值，以重啟 pod 換設定時不會累計。
