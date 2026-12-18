---
section: Changed
topic: ci-pipeline
issues: [4958]
created: 2026-12-18T16:00:00+00:00
---
- **rule pack 改由與部署同版的 promtool 驗證，升版由 Renovate 一次帶齊（ci；[#4958](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4958)）**：`tests/preview/test_promtool_pin_parity.py` 要求每一份 promtool pin（ci.yml、docs-ci、nightly-vm-replay、dev container、recipe-preview 映像）都等於 `k8s/03-monitoring/deployment-prometheus.yaml` 部署的 Prometheus 版本；docs-ci 原本只比大版本的檢查併入這裡、改為完全同版。Renovate 把 Prometheus 映像與 da-read 的 Go module 拆成自己的 `Prometheus` 群組 PR，`make renovate-fixup` 依上游 `sha256sums.txt` 改寫各份 promtool 的版號與 sha256；cache key 改由部署檔推導，不再寫死版號。只有在升版的 PR 上，Lint Rule Packs 才另外比對 tarball 的 promtool 與映像的 `/bin/promtool` 是否逐位元相同（只比 linux-amd64；recipe-preview 出貨的 arm64 promtool 只驗 tarball 的 sha256）。這只保證平台參考部署的語意一致，不涵蓋 BYO 客戶自己的 Prometheus；BYO 的下限仍由 2.42 那道檢查守（#4929）。
