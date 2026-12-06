---
section: Changed
topic: da-guard
issues: [4535]
created: 2026-12-05T14:01:45+00:00
---
- **`da-guard key-verdict` 的 effective 讀取改用自己那次 walk，不再把整棵樹再讀一次（da-tools；[#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)）**：鍵的判決原本讀完 served 那一份之後，為了 effective 又把 `--config-dir` 整棵樹重新走訪、解碼一次；現在 effective 直接從同一次 walk 算出（`config.EffectiveTreeFromScan`），產生器容器每筆租戶寫入的判定時間與 key-verdict 的峰值記憶體都下降，輸出逐位元組不變。同一次執行裡兩份讀取讀到不同的樹這種情況因此不會再發生：walk 之後才改動的樹不會進到判決，`key-verdict` 照常回 `0` 並回答它走訪到的那棵樹；facts 那次 walk 與判決的 walk 之間樹被改動，仍然點名這次變動並回 `2`。
