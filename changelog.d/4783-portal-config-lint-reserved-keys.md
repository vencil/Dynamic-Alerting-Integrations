---
section: Changed
topic: portal
issues: [4783]
created: 2026-12-13T07:13:00+00:00
---
- **Config Lint 以保留鍵登錄表判定租戶裡的 `_` 鍵（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：租戶底下的 `_` 鍵改讀 `_common/data/reserved-keys.json`（由 `sync_schema.py` 從登錄表產生），不在清單內、也不在開放前綴（`_state_`）下的鍵報新規則 `unknown-reserved-key`（error），例如放錯層的 `_routing_defaults` 或拼錯的 `_silent_mod`。先前凡是 `_` 開頭一律略過、不出聲。
