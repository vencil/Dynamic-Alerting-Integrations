---
section: Added
topic: rule-packs
issues: [1182, 4900]
created: 2026-12-04T17:53:55+00:00
---
- **參考驗證每支 PR 都跑，結果逐筆對紀錄（rule-packs；[#1182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1182)）**：CI 的 Lint Rule Packs job 起一個釘版 vmsingle，把 `tests/rulepacks/reference-validation/` 的每個故障函式庫注入、以 candidate 規則重播，逐筆比對 `outcome-baseline.yaml`：每條序列響了哪些告警、何時第一次開火、解除後又重響幾次、最長一段響多久，必叫的是命中還是漏接，任何一筆不同就紅並點名。每個漏接與每條從不響的告警都要在同一檔寫原因，原因不再成立也紅。波形雜訊的亂數改以「故障類別＋第幾次出現」為鍵，同一函式庫裡別的故障類別增刪不再改動既有故障的樣本。
