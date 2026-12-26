---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-26T06:00:00+00:00
---
- **`da-tools fed-key` 在 da-tools 映像裡能用了**：映像原本沒有 `openssl` 指令，`fed-key` 一定以結束碼 2 失敗、產不出聯邦簽章金鑰。現在映像內含 `openssl`，發版前的映像冒煙檢查也會真的產一把金鑰（先前只跑 `--help`，看不出缺件）。v2.9.0 及更早的映像請改在 repo checkout 裡跑 `python3 scripts/tools/ops/federation_keygen.py`。金鑰輪替 runbook 同步補上：gateway 不在 tenant-api 的 namespace 時要設 `federation.store.namespace`；gateway 換完後要等舊 pod 消失，舊鑰簽的 token 才全部失效。
