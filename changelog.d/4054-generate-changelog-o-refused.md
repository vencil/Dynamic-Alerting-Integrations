---
section: Fixed
topic: tools
issues: [4054]
created: 2026-12-10T10:05:00+08:00
---
- **⚠️ `generate_changelog.py` 只在生成草稿時收 `-o`（[#4054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4054)）**：`--assemble`、`--fragments`、`--lint`、`--check`、`--check-consumed` 配 `-o` 改為結束碼 `2` 並點名 `-o` 與該模式；以前收下旗標卻不寫檔、結束碼照舊（`--assemble` 是 `0`）。要保存組裝結果請改用 stdout 重導。
