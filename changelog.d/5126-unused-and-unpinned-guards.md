---
section: Changed
topic: tools
issues: [5126]
created: 2026-12-24T19:20:00+00:00
---
- **拿掉一道沒有東西可查的守衛，補齊另外三處（開發工具；[#5126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5126)）**：
  - 移除 pre-commit 的 `account-registry-monotonic` 與 `check_account_registry_monotonic.py`：它守的帳本檔早已移到 tenant-api 的 state store，本 repo 沒有這個檔。帳本倒退由 tenant-api 自己擋：發過的最大編號另外記錄，帳本比它舊時跳過那些編號或拒絕配發。
  - 開發用驗證旁路（ADR-303）的部署檔掃描改看 `helm/`、`k8s/` 底下除了 `README.md` 以外的所有檔案，以前只看 `.yaml`／`.yml`，漏掉 `.tpl` 等。啟動時的 WARN 與在 Kubernetes 內中止，新增執行 `main` 的測試。
  - 追蹤項目的 `pr_ref` 寫成清單或物件時，`generate_planning_index.py` 與 `check_planning_status_sync.py` 以 rc 2 拒絕並指出是哪一項；以前會照收，兩個號碼以上的清單之後永遠比不中 PR 號碼。
