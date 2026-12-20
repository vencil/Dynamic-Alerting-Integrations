---
section: Changed
topic: dx
issues: [5021]
created: 2026-12-20T18:00:42+00:00
---
- **根目錄 Makefile 拆成 `make/*.mk`（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：約 1430 行的 Makefile 依主題分成 20 個 `make/*.mk`，根 Makefile 只留共用設定、明確的 `include` 清單與 `help`。每個 target 的 prerequisite、recipe 與 Makefile 變數值都與拆檔前相同，`make -n` 逐 target 與 `make help` 輸出也相同。`make help` 原本漏掉名稱含數字的 7 個 target（`bench-e2e`、`test-e2e` 等），現已列出。新守衛 `tests/ops/test_makefile_split.py`：被追蹤的 `make/*.mk` 與被 include 的檔一一對應、沒有 target 在兩處定義 recipe、沒有變數在定義它的檔被 include 前就被讀（include 順序錯時 `*-build` prerequisite 會無聲變空）、每個 `## ` target 在 `make help` 恰好出現一次。以 Makefile 觸發的 workflow 改 `make/` 也會跑；`verify-diff` 對 `make/*.mk` 只選引用 Makefile 的測試；`*.mk` 固定 LF。
