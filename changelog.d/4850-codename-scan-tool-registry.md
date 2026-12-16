---
section: Changed
topic: ci
issues: [4850]
created: 2026-12-15T16:25:55+00:00
---
- **代號 lint 改掃工具 registry 發布出去的文字（lint；[#4850](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4850)）**：`codename-leak-check` 與 `codename-gate-check` 現在也讀 `docs/assets/tool-registry.yaml`，只讀 build 發布的部分（各工具的公開欄位與 `roles:`、`icons:` 兩段），欄位在執行時向 `registry-entries.mjs` 的 `publicRegistry` 取得，不另抄清單；`file:` 路徑與註解不掃。兩條 hook 的觸發範圍納入這份 YAML。`check_hub_registry.py` 對 tags 的內部代號規則移除，改由代號 lint 判斷；兩者涵蓋的形狀不同，tags 裡的 `c-3`、`s6b`、`#123`、小寫 `pr-12` 從此不再被擋（`TRK-N`、`ADR-N` 依詞彙表屬對外核可，本就不擋）。
