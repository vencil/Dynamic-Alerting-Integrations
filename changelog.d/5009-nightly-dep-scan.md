---
section: Added
topic: ci
issues: [5009]
created: 2026-12-19T12:00:00+00:00
---
- **每晚掃描依賴清單的已知漏洞（[#5009](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5009)）**：新的 `nightly-dep-scan.yaml` 以 Trivy 掃 repo 追蹤的 `go.mod`、`package-lock.json` 與 pip 釘版（含 `requirements/ci-constraints.txt`），結果寫進單一追蹤 issue（label `nightly-cve-deps`），沿用映像掃描的「只在出現新 finding 或掃描覆蓋變差時留言」規則。掃哪些檔以 `scripts/tools/dx/scan_dep_manifests.py` 的 `MANIFESTS` 為唯一清單，分 shipped（客戶會跑到的程式）與 toolchain（建置與測試用）兩種範圍；測試把它與 repo 實際追蹤的依賴檔對齊，新增的 go.mod 或 lockfile 不列入、也不寫明原因就會紅。夜間報表列出**所有嚴重度**（只算有修正版本的）；PR 閘門（下一個 PR）只擋 HIGH、CRITICAL，與發版閘門共用同一個 `SCAN_FILTER`。Trivy 只認得特定檔名，讀不到的清單在報告裡與「乾淨」無法區分，所以每份清單都要證明 Trivy 確實讀到了，否則該份算「未掃描」而不是零。
