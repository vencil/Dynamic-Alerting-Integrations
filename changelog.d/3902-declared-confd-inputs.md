---
section: Changed
topic: confd-family
issues: [3902, 2825]
breaking: true
created: 2026-11-15T10:30:00+08:00
---
- **⚠️ Breaking：`deprecate` 以 `--subtree` 取代 `--plane`／`--root-dir`；`backtest`、`opa-evaluate`、`offboard` 的 conf.d 輸入改為宣告、拒收時點名旗標（tools；[#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)）**：`deprecate` 的 `--config-dir` 一律給 conf.d 的 root，子樹改用相對路徑 `--subtree <DIR>`；舊寫法 `--config-dir <root>/team --plane subtree --root-dir <root>` 改成 `--config-dir <root> --subtree team`（舊旗標是用法錯誤，結束碼 2）。子樹模式下，載體在判定後消失不再被當成「本工具讀不了」繼續跑（結束碼 1），而是結束碼 2、點名 `--config-dir`。子樹由 root 的 parse-tree 與 key-refs 切出、不當成 root 判：子樹載體裡 root 不收的值（例如清單）不再讓舊名漏刪、或在寫入後報結束碼 2；哪一區 exporter 讀不讀改以 parse-tree 的 `rendered_by` 判，子目錄載體的 `optional_overrides` 不再列為殘留。`backtest --config-dir`／`--baseline`、`opa-evaluate --config-dir`、`offboard --config-dir` 不是可用的目錄、（前兩支）沒有任何 config 檔，或判定後被改動時，結束碼 2、一行點名旗標與路徑；`backtest` 的未執行報告 `reason` 由 `served_values_unavailable` 改為 `dir_not_found`／`dir_not_accessible`／`input_empty`／`input_changed`。`offboard --config-dir ''` 以前被當成目前目錄（結束碼 1），現在拒收。
