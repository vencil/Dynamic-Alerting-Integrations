---
section: Changed
topic: ci
issues: []
created: 2026-12-31T23:54:20+00:00
---
- **vmalert 一致性檢查從 `Lint Rule Packs — run` 拆成獨立 job（ci）**：它是該 job 最慢的一步，拆開後與其餘規則檢查同時跑，也不必等映像鏡像。必要檢查 `Lint Rule Packs` 的名稱不變，改為兩個 job 都成功才通過；檢查內容與判準不變。安裝 vmutils 的步驟收成 `scripts/ops/install_vmutils.sh`，PR 與夜間的 workflow 共用。
