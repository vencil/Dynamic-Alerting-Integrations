---
section: Changed
topic: ci
issues: [5085]
created: 2026-12-23T15:00:00+00:00
---
- **必要的 Python 測試由 4 片改 6 片，片數只寫在一處（[#5085](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5085)）**：片數原本在 `ci.yml` 寫了六次，靠測試比對各份是否一致。現在只寫在 matrix 清單，job 名稱與 `--shard=K/N` 讀 `strategy.job-total`；每片的計時檔記下自己是第幾片，`plan_pytest_shards.py merge` 由此確認 1..N 到齊，`--expect` 參數移除。
