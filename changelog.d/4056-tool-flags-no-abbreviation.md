---
section: Changed
topic: da-tools
issues: [4056]
breaking: true
created: 2026-12-10T08:00:00+08:00
---
- **⚠️ Breaking：da-tools 與 `scripts/tools` 的旗標一律寫全名（[#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)）**：長旗標的前綴不再被當成那個旗標，寫成前綴是未識別參數（結束碼 `2`，stderr 點名）。之前 `waveform-score --redac` 會讓 `--redact` 生效，卻繞過它「不回顯參數值」的錯誤處理，把呼叫端的路徑印出來；`--output` 會被當成 `--output-dir` 而建出一個目錄。所有工具的 parser 改由同一個 `ToolArgumentParser` 建立（子命令的 parser 也是），並以 AST 守衛擋住直接建 `argparse.ArgumentParser`。升級時，靠縮寫的腳本與 CI 要改成全名：縮寫不再被接受，例如 `cutover --json` 要寫成 `--json-output`、`operator-check --c` 要寫成 `--ci`。
