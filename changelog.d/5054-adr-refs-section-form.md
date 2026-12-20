---
section: Added
topic: lint
issues: [5054]
created: 2026-12-20T16:20:00+08:00
---
- **ADR 引用統一用 `§` 形式，並新增搬移引用的 `adr-refs` 工具（dx；[#5054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5054)）**：`check_adr_section_refs` 把 `ADR-NNN` 後面緊接 `Decision 9`、`決策 4`、`contract 6`、`point 7`、`item 8`、`第 7 點`、`section 9`、`#6`、`Capability B` 這類寫法列為違規，提示改寫成 `ADR-NNN §小節`（清單項目寫 `§小節 item N`／`第 N 點`）；repo 內既有的這類引用已全部改成指向現行小節，包含 recipe 副本裡指向已不存在段落的 ADR-024 生命週期引用（改指 `§8`）。新工具 `scripts/tools/dx/adr_refs.py`（`make adr-move`、`make adr-rename-section`）與 lint 共用同一個引用解析器：`move` 把一份 ADR 的所有引用（`ADR-NNN`、小節、`adr-check` 標記、中英檔案連結）改指另一份，目標不存在時改檔名、存在時刪除來源並檢查每個小節與錨點都還有對應；`rename-section` 改小節標題並同步改寫引用與錨點；兩者都支援 `--dry-run`，寫入後列出要重產的衍生檔。`CHANGELOG.md` 已發布的段落不改。
