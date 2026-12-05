---
section: Changed
topic: ci
issues: [1182]
created: 2026-12-04T16:44:27+00:00
---
- **VictoriaMetrics 的釘版只在 `tests/rulepacks/vm_engine_version`（ci；[#1182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1182)）**：vmutils 與 vmsingle tarball 的 SHA-256、vmsingle image 的 digest 都在該檔，ci.yml、nightly-vm-replay.yaml、vm-anchor-on-pin-change.yml 讀它組出名稱、自己不寫值；升版只改這一個檔。nightly 那兩道比對手同步副本的執行期檢查移除，改由 `tests/shared/test_vm_engine_pin.py` 每支 PR 擋副本；digest 是否為該版仍由 anchor 的 `test_engine_version_matches_pin` 驗。
