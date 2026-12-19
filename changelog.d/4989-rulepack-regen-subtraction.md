---
section: Changed
topic: rule-packs
issues: [4989]
created: 2026-12-19T07:10:00+00:00
---
- **rule pack 改完只要一個重生入口，計數與副本檢查各剩一份（rule-packs；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：新增 `make rulepack-regen`，依序重生 registry 生成面、presence 子句、maintenance 子句、ConfigMap 副本、rule-pack README、ALERT-REFERENCE、stats、BYO 表與 platform-data。README badge、rule-pack README、stats、BYO 表與 platform-data 的規則數改由同一份計數取得，只讀 `rule-packs/`，不再另讀 ConfigMap 副本。ConfigMap 副本的漂移改由 `rulepack-configmap-drift` 一支 hook 把關：移除 `rulepack-3copy-drift` hook 與 CI 的「Rule-pack copy sync」步驟（兩者比的是同一件事）；`scripts/tools/lint/check_rulepack_sync.py` 不再有命令列，改名為函式庫 `scripts/tools/lint/_rulepack_sync.py`。
