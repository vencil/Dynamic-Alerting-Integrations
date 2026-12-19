---
section: Changed
topic: rule-packs
issues: [4899]
created: 2026-12-19T10:46:17+00:00
---
- **參考驗證補上 Oracle checkpoint 卡住的等待時間面，確認由 `OracleHighWaitTime` 涵蓋（rule-packs；[#4899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4899)）**：`oracle-reference.yaml` 新增第 9 條：同一個 checkpoint-incomplete-stall 故障在 `oracledb_wait_time_seconds_total`（Configuration 類）上的序列，由未讀過規則與門檻的獨立 SME 依 Oracle 行為推導。五個變體都由 `OracleHighWaitTime` 接住、一段響到底；只看 active session 的第 8 條仍不響（`for: 5m` 每次排空就重置），`known_false_negatives` 改記為「由 wait time 路徑涵蓋」。出貨規則不變。第 8 條照 SME 回讀意見修正敘述，整份改回 `readback_signed_off: true`。
