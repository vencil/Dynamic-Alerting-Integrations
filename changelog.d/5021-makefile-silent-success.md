---
section: Fixed
topic: dx
issues: [5021]
created: 2026-12-19T14:42:49+00:00
---
- **Makefile 不再把失敗回報成成功（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：recipe 改用 `pipefail`（`.SHELLFLAGS := -o pipefail -c`），`make contract-test` 的 `pip install` 失敗不再被 `| tail` 吞掉。`make component-deploy` 等 pod ready 逾時改為非零退出（以前印 "Wait timed out" 後照樣 rc 0、還印 ✓）。`make trivy-scan-all` 沒裝 trivy、或某個映像掃描本身失敗時非零退出；CVE finding 照舊只印不擋。`make assembler-render` 改照 `DA_GUARD_BINARY`／`DA_CRDECODE_BINARY` 慣例：已設就用、不再每次重建。`make serve-docs` 拿掉無效的備援指令。
