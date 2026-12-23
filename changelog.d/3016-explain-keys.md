---
section: Added
topic: da-tools
issues: [3016, 4077]
created: 2026-10-16T09:30:00+00:00
---
- **`da-tools explain-keys`：逐鍵說明租戶設定，並可用 `--assert` 放進自己的 CI（[ADR-205](docs/adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §9）**：對每個租戶列出每個 key 的來源層與檔案、哪些讀取端讀它（exporter 實測，其他讀取端依保留鍵登錄表在該層的宣告，適用的 `_policies` 規則以 `target` 指名的 key 算 Policy-as-Code 讀了，萬用字元不算）、判決（`read`／`unread`）與等級、`disable` 的作用（effective／noop）與寫下的值（每鍵欄位與 findings 同 `da-guard key-verdict`，含 `dead_entries`，[#4077](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4077)），依整天判（[#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)）；平台檔或 profile 的同一個問題只列一筆。`--assert <file>` 與預期結果比對，不同即結束碼 1；`--json` 輸出 `da-tools.explain-keys/v3`。判決來自新的共用判決函式（`scripts/tools/_lib_key_verdict.py`），之後的閘門都呼叫它。需要 da-guard（映像內建）。
