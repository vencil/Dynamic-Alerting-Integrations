---
section: Added
topic: dx
issues: [5054]
created: 2026-12-20T22:00:00+08:00
---
- **ADR 編號依主題分段，新增 `make adr-new`（dx；[#5054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5054)）**：`docs/adr/topics.yaml` 記五個主題的編號區段（`alerting` 100–199、`config` 200–299、`tenant-api` 300–399、`deployment` 400–499、`engineering` 500–599）與各自已發出的最大編號。`make adr-new TOPIC=<主題> TITLE="<英文標題>" [TITLE_ZH=…]`（`adr_refs.py new`）取下一號、寫中英骨架並更新索引；編號不重用，`adr-index-check` 擋下比基準版本（`$LINT_DIFF_BASE`，否則 PR 的 base branch，否則 `HEAD`）低、或比現存 ADR 編號低的水位。100 以上的 ADR 另檢查：編號在某主題區段內、檔名由英文標題推導、中英兩份都在、`## 狀態` 只有一行（`**Accepted**（YYYY-MM-DD）`，可接 `→ ADR-NNN`）。ADR 索引依主題分組，100 以下的舊編號列在最後；拿掉版本欄；狀態前的符號改由狀態名推導，不再讀 ADR 裡寫的符號（ADR-018、ADR-030 原寫 🟢，索引改顯示 ✅）。
