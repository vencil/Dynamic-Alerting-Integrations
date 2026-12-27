---
section: Added
topic: rule-packs
issues: [5089, 5115]
breaking: true
created: 2026-12-22T00:00:02+00:00
---
- **⚠️ breaking：kubernetes 規則包新增 9 條租戶工作負載告警，並修正 CPU／記憶體告警在部分安裝完全不響（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)、[#5115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5115)）**：清單見 `rule-packs/ALERT-REFERENCE.md`。**升級後會新收到告警**：Pod 未就緒、容器無法啟動、更新卡住、Job 失敗、HPA 到頂、PVC 沒有磁碟區、ResourceQuota 超過 90%、磁碟區超過 85%。刻意用滿的 quota 把 `quota_usage_percent` 寫成 `"disable"`；磁碟區的 critical 要寫 `volume_usage_percent_critical` 才會響。kube-state-metrics 沒設 `--metric-labels-allowlist` 時，容器 CPU、記憶體、CPU 節流告警原本一條都不會響，現在以沒有指定版本的門檻判斷，**這類安裝會開始收到它們**。內建預設值表換新：threshold-exporter、tenant-api 與 platform 規則包要一起升級，否則 `BuiltinDefaultsDigestMismatch` 會響。
