---
section: Changed
topic: alertmanager-routing
issues: [4535]
breaking: true
created: 2026-12-06T14:00:00+00:00
---
- **⚠️ Breaking：路由產生器寫出的 YAML 改用 libyaml（alertmanager-routing；[#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)）**：`alertmanager.yml`、`alertmanager.base.yml` 與包住兩者的 ConfigMap（`--output-alertmanager`、`--output-configmap`、`--apply`、`--validate` 組裝的那份）一律以 libyaml 的 emitter 寫出。值不變，位元組可能不同：較長的雙引號字串折行時，不再把折點的空白寫成 `\ `。升級後第一次重新產生，GitOps 裡生成的檔可能出現一次格式 diff。沒有 libyaml 的 PyYAML 回 2（`libyaml_missing`），不退回純 Python emitter；所有官方 PyYAML wheel（含 da-tools 映像用的 musllinux）都內含 libyaml。
