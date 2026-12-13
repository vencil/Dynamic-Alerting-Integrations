---
section: Fixed
topic: ci
issues: [4570]
created: 2026-12-13T20:40:00+00:00
---
- **每週時鐘位移測試加跑 `-race`，用完即清掉位移過的 Go 工具鏈（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`weekly-clock-shift` 改以 `go test -race` 測每個 module（一條規則套全部，不再另抄 PR CI 各 module 的選擇）。複本建好並驗過之後，不論測試成敗，最後一步都以新的 `go_clock_shift.py cleanup` 刪掉 `patch` 複製出的約 240 MB GOROOT；`patch` 中途失敗留下的半份由 runner 清 `RUNNER_TEMP`。`cleanup` 只接受 `patch` 在暫存目錄下建的那種路徑（不跟 symlink），其餘一律 exit 2。
