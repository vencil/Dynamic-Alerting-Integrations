---
section: Changed
topic: ci
issues: [4224]
created: 2026-11-28T10:20:00+00:00
---
- **`Lint Rule Packs` 的 vmalert parity 平行執行（[#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)）**：`tests/rulepacks/test_vm_alert_parity.py` 改以 `-n auto --dist worksteal` 執行，並讓每個 vmalert-tool 子行程以 `GOMAXPROCS=1` 執行（只設在子行程，不影響同一 job 裡的 `go build`）。vmalert-tool 的 Go runtime 多開執行緒並不會更快，只會白燒 CPU：最重的 fixture 單獨跑時，`GOMAXPROCS=1` 約 110 s，其他設定 171–229 s。少了這個限制，4 個 fixture 平行跑時彼此搶核，在 runner 上不比序列快。本機 4 核量測：預設序列 689 s，兩者並用 191 s。必要檢查的名稱與判準不變。
