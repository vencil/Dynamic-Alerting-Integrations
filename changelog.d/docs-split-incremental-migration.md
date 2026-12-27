---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-28T00:10:00+08:00
---

- **文件：漸進式遷移 Playbook 拆成兩頁並重寫（docs、portal；[#5234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5234)）**：遷移步驟改寫成[改用平台閾值：步驟](docs/migrate-to-platform-thresholds.md)，拿掉重複的部署步驟、虛構的成效報告與兩份互相矛盾的時間表。升級前的檢查與退回設定移到[升級平台版本與退回設定](docs/integration/upgrade-and-rollback.md)，整批退回改成用一個 PR 一次還原 `conf.d/`，不再要求逐個 PR 反序 revert。舊頁 `docs/scenarios/incremental-migration-playbook.md` 的網址會變成 404。[VictoriaMetrics 頁](docs/integration/victoriametrics-integration.md)的換過來步驟補上切換通知、退回與關掉 Prometheus 前各要確認什麼；英文文件站側欄原本顯示中文的約三十個項目補上翻譯，並加測試擋住再漏。
