---
section: Changed
topic: tools
issues: [4206]
created: 2026-12-04T17:00:00+00:00
---
- **`describe-tenant --format json` 的文件改由 `run()` 寫出（tools；[#4206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4206)）**：原本工具自己 `print` 文件，現在交回 `Report`，與其他 `--json` 工具同一條路。各模式的 stdout 位元組與結束碼不變（預設、`--show-sources`、`--diff`、`--what-if`、`--all`，含重複宣告時的 `1`）。⚠️ 行為改變只在寫 stdout 失敗時：文件與結尾換行原本分兩次寫，文件已送出、只有換行撞上讀端離開時會回 `2`，現在兩者一次寫完（讀端在文件送出前離開仍是 `2`）；stdout 滿了（如 `/dev/full`）原本是 crash（`unexpected internal error`），現在 stderr 點名 `cannot write to stdout`，結束碼仍為 `2`。dx 的 `--json` 閘門同時補上「stdout 非空 ⇔ 交回 Report」與 crash 路徑兩項斷言。
