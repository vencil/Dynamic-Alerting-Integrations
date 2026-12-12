---
section: Fixed
topic: exporter
issues: []
created: 2026-12-12T04:31:03+00:00
---
- **debounce 視窗剛觸發時再來的變更不再多跑一次空 reload（exporter）**：conf.d 變更恰好落在「視窗已到期、reload 還沒開始」的空檔時，舊行為會把已觸發的計時器重新上膛，於是多跑一次沒有任何變更原因的 reload，`da_config_debounce_batch_size` 也多記一筆 0。現在這筆變更直接併入即將執行的那次 reload。
