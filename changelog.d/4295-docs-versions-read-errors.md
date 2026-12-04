---
section: Fixed
topic: ci
issues: [4295]
created: 2026-12-03T17:16:46+00:00
---
- **`validate_docs_versions` 讀不到掃描範圍內的檔或版號來源檔時是結束碼 2 加一行（[#4295](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4295)）**：檢查階段與讀版號來源（`CLAUDE.md`、da-tools 的 `VERSION`、exporter 的 `Chart.yaml`）時原本遇到 FIFO 會卡住不返回、遇到非 UTF-8 是 `unexpected internal error`、遇到斷掉的 symlink 也是 traceback；雙語數字比對讀不到其中一份時則整對略過、什麼都不說。現在讀之前先擋非一般檔，讀取失敗或不是 UTF-8 都是 rc 2 加一行點名該檔；指向一般檔的 symlink（`docs/README-root*.md`）照常讀。⚠️ portal JSX 與 `tests/e2e/package.json` 讀不到時原本是點名該檔的 finding（`--ci` 下 rc 1），懸空的 `package.json` 還被說成「is missing」，現在也是 rc 2；JSX 不是 UTF-8 時原本以替代字元照讀，現在同樣是 rc 2。`package.json` 真的不存在、JSON 壞掉或版號不對仍是 finding。
