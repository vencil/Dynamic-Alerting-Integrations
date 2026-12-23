---
section: Added
topic: rule-packs
issues: [5123]
created: 2026-12-23T22:00:00+00:00
---
- **新告警 `GeneratorJudgementNearDeadline`（[#5123](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5123)）**：產生器容器的寫入判定（含排隊）用掉時間預算一半以上、且一小時內至少兩次判定時發 warning，在寫入因時間不夠被拒之前先通知；剛重啟、沒有快取的那一次不會誤報，一小時內寫入不到兩次的部署偵測不到。同時更正 `da_config_reload_trigger_total` 的說明：它計的是就地重載時判為有變更的租戶數，沒有 `reason="forced"` 這個值，以重啟 pod 換設定時不會累計。
