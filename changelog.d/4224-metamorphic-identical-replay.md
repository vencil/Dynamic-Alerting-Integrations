---
section: Changed
topic: ci
issues: [4224]
created: 2026-12-03T01:00:00+00:00
---
- **叢集標籤重播測試不再重跑「與原測試一模一樣」的重播（[#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)）**：`tests/rulepacks/test_cluster_metamorphic.py` 對每支 rule-pack promtool 測試以一個／兩個叢集各重播一次。檔內沒有任何以叢集為範圍的 series 或告警時，重播出來的文件就是原測試本身，而原測試已由必要檢查 `Lint Rule Packs` 跑過。現在逐次比對，相同就略過並寫明原因，不列清單：檔案日後多了叢集範圍的 series，重播就會不同、自動恢復執行。本機量測：112 支中 21 支屬此情形（含最慢的一支，單次重播 59 s），整檔 444 s → 240 s。另加守衛：重播後與原測試不同的檔案須佔過半，以免重播邏輯失效時這條略過把所有案例都吃掉。
