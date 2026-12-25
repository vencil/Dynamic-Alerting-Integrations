---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T17:00:00+00:00
---
- **config-diff 的 ADR 只留決定與理由，表格搬到 CLI 參考（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：平台設定的載體表、各種情況在報告裡的寫法、渲染失敗時的結束碼與輸出範例，移到 [CLI 參考的 `config-diff` 節](docs/cli-reference.md#config-diff)，與那裡原本重複的長段落合併；[ADR-204](docs/adr/204-config-diff-compares-rendered-output.md) 連過去。沒有改任何行為。
