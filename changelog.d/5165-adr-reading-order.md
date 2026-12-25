---
section: Changed
topic: docs
issues: [5165]
created: 2026-12-25T07:43:12+00:00
---
- **ADR 有了閱讀主線，不再照編號讀（docs；[#5165](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5165)）**：ADR 總覽與文件站側欄改成七段，從「租戶與設定」走到「租戶拿回自己的資料」，每段開頭說明為什麼接著讀這幾篇；依編號查閱的索引表仍在。文件站每頁底部多了「上一頁／下一頁」，ADR 照主線順序走。順序寫在 `docs/adr/topics.yaml` 的 `reading:`，每份 ADR 要恰好出現一次，`make adr-new` 會自動接上。中文站的介面文字改為繁體。
