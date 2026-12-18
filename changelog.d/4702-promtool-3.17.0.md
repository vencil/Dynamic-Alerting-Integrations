---
section: Security
topic: security-supply-chain
issues: [4702]
created: 2026-12-18T02:00:00+00:00
---
- **promtool 升到 3.17.0，recipe-preview 的 Trivy 豁免登記簿撤除（[#4702](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4702)）**：3.17.0 以 go1.27.4、x/net 0.63.0 建置，清掉 CVE-2026-116591 與 CVE-2026-78661；後者是 `components/recipe-preview/.trivyignore.yaml` 唯一的豁免，登記簿與其 OpenVEX 一併刪除，CI 與夜間掃描不再掛它（空登記簿會被摘要器拒絕）。豁免治理說明改由 `components/da-tools/.trivyignore.yaml` 承載。其餘 12 月 Go 標準庫 CVE 經 govulncheck 判定可達，不能豁免，要等上游以 Go 1.27.5 重建。dev container、CI、docs-ci、nightly-vm-replay 與 recipe-preview 映像同步改用 3.17.0。
