---
section: Added
topic: dx
issues: [5054]
created: 2026-12-20T22:00:00+08:00
---
- **ADR 編號依主題分段，新增 `make adr-new`（dx；[#5054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5054)）**：`docs/adr/topics.yaml` 記五個主題的編號區段（`alerting` 100–199、`config` 200–299、`tenant-api` 300–399、`deployment` 400–499、`engineering` 500–599）與各自已發出的最大編號。`make adr-new TOPIC=<主題> TITLE="<英文標題>" [TITLE_ZH=…]`（`adr_refs.py new`）取下一號、寫中英骨架，並重產 ADR 索引、planning index 與 doc-map。編號不重用：`adr-index-check` 擋下同一個編號有兩份 ADR、比現存 ADR 編號低的水位，以及比 diff base（`$LINT_DIFF_BASE`，否則 `origin/$GITHUB_BASE_REF`，否則 `origin/main`，取它與 HEAD 的 merge base）低的水位或被刪掉的主題，以及 diff base 上已無 ADR 持有、卻不大於那邊水位的編號（重新發出合併或退役過的號碼；100 以下一律不再新增）；diff base 解析不到時以 exit 2 擋下。這支 hook 改由 CI 的 Lint job 執行。100 以上的 ADR 另檢查：編號在某主題區段內、檔名由英文標題推導、中英兩份都在、`## 狀態` 只有一行（`**Accepted**（YYYY-MM-DD）`，可接 `→ ADR-NNN`）。`make adr-move` 搬到 100 以上的編號時，檔名改用英文標題的 slug，並把該主題的水位推到這個編號；來源檔案沒有被 git 追蹤時拒絕；`FROM` 與 `TO` 同號時，依改過的英文標題改檔名並改寫引用。ADR 索引依主題分組，100 以下的舊編號列在最後；拿掉版本欄；狀態前的符號改由狀態名推導，不再讀 ADR 裡寫的符號（ADR-018、ADR-030 原寫 🟢，索引改顯示 ✅）。
