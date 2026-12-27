---
section: Changed
topic: portal
issues: []
created: 2026-12-27T05:50:00+00:00
---
- **術語表只剩一份，Portal 的術語表工具改由文件產生**：`docs/glossary` 全部改寫成白話短句，補上 Portal 原本獨有的詞，修正過時說法（例如影子比對比的是觸發的告警，不是數值；嚴重度去重不使用哨兵告警），刪除已退役或只給維護者看的條目。Portal 術語表現在有中文，條目由 24 增為 54。改 `docs/glossary` 後跑 `make portal-reference`。
