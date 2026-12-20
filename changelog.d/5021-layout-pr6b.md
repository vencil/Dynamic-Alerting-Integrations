---
section: Changed
topic: dx
issues: [5021]
created: 2026-12-20T18:00:42+00:00
---
- **根目錄 Makefile 拆成 `make/*.mk`（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：約 1430 行的 Makefile 依主題分成 20 個 `make/*.mk`（Go binary 建置、cluster、效能基準、Dev Container、Windows 逃生門、conf.d 組裝與驗證、pre-tag、產生器、Rule Pack、lint、測試、portal、release 等），根 Makefile 只留共用設定、一張明確的 `include` 清單與 `help`。每個 target 的 prerequisite、recipe、`.PHONY` 與每個 Makefile 變數的值都與拆檔前相同（`assembler-render` 一行 recipe 註解改寫、`help` 的 grep 改法除外），`make -n` 逐 target 對照與 `make help` 輸出也相同。`help` 的 `grep` 加 `-h`，否則多檔時每行前面會多出檔名。新守衛 `tests/ops/test_makefile_split.py`：`make/` 下每個被 git 追蹤的 `.mk` 都要被 include、被 include 的每個檔都要是被追蹤的 `make/*.mk`、沒有 target 在兩處定義 recipe（make 只警告並沿用後者）。`workflow_path_filter.py generate` 對讀過 `Makefile` 的 job 一併列出 make 同時讀的 `make/*.mk`，四支以 Makefile 觸發的 workflow 改 `make/` 也會跑；`verify-diff` 對 `make/*.mk` 的變更選「引用 Makefile」的測試，不再整套全跑；`.gitattributes` 讓 `*.mk` 固定 LF。
