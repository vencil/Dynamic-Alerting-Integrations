---
section: Changed
topic: ci
issues: [4224]
created: 2026-12-01T22:00:00+00:00
---
- **必要的 Python 測試改切成 4 片（[#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)）**：Go 建置快取上線後，Python 分片仍是 PR 的關鍵路徑。最近 15 次成功 run，三片的 pytest p50 為 924／1195／1001 s，其餘 job 最長約 520 s；拖慢的不是單一支大測試，而是許多中型測試剛好被 hash 分到同一片。現改切 4 片，每次 push 多一個 job。合併 coverage 時應收到的檔案數是 N 的第二份副本，`tests/ops/test_ci_pytest_shards.py` 改為要求它與 matrix 的 N 一致。
