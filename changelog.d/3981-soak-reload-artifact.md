---
section: Fixed
topic: tools
issues: [3981]
created: 2026-12-02T02:39:45+00:00
---
- **`run_chaos_soak` 擾動 `--config-dir` 裡的 carrier 改為整檔替換，寫到一半失敗不再留下被截斷的設定檔（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）**：原本就地改寫，寫入中途失敗（例如 `ulimit -f`）時，輸入樹裡的 carrier 被截斷（實測 12043 → 4096 bytes），exporter 可能載入半份設定，該輪也被當成「沒有可寫的 carrier」略過。現在經 `write_repo_artifact`（保留檔案自己的權限位）：能整檔替換時，失敗後檔案維持原樣、換下一個 carrier；替換會改掉擁有者、拆開 hard link、或所在目錄放不下新檔時，照舊就地寫入（每輪印 WARN），這些情形中途失敗仍可能留下部分內容。群組換掉會改變誰能讀的 carrier（例如 0640）也照舊就地寫入（[#4456](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4456)）。寫入前先判斷，FIFO carrier 不再讓 soak 卡死，略過換下一個；非 UTF-8 的 carrier 原本讓整個 soak 以 `UnicodeDecodeError` 結束，現在也略過換下一個。
