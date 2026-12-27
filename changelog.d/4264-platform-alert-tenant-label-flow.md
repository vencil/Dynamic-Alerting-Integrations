---
section: Fixed
topic: alertmanager-routing
issues: [4264]
breaking: true
created: 2026-11-28T16:28:29+00:00
---
- **平台告警帶不帶 `tenant` 改由 PromQL 語法樹判定，可能帶的就兩種都探測（generate-routes；[#4264](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4264)）**：「租戶不能靜音平台告警」守衛原本以 regex 找 `by (… tenant …)` 判斷平台告警觸發時帶不帶 `tenant`，認不出 `without (…)` 等保留 `tenant` 的寫法，會漏查（fail-open）。現在由 Prometheus parser 的 label flow 判定，同 ConfigMap 的 recording rule 一併追；只要不是確定丟掉 `tenant`，帶與不帶兩種 identity 都拿去探測，任一種被租戶觸發的 inhibit 靜音就擋下。repo 內各 conf.d 範例樹的產出不變。
