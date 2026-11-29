---
section: Changed
topic: ci
issues: [3756]
created: 2026-11-28T20:00:00+08:00
---
- **`guard-defaults-impact` 與 `config-diff-advisory` 的觸發清單改由量測產生（ci；[#3756](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3756)）**：兩支 advisory 原本手寫列出工具程式碼，清單已經漂了：Go 整個 package 一起編譯，`pkg/config` 卻只列了 9 支檔。現在兩支都改成 traced workflow，`on.pull_request.paths` 只手寫主題集合（`**/_*` 那組；`<CONF_D>/**`），其餘由 atime 量測產生，job 最後一步斷言讀到的檔都在清單內。`workflow_path_filter.py` 新增 `data=` 宣告，寫在 `path-trace` 區塊的 BEGIN 行：宣告的 glob 底下的讀取不會列入清單，assert 一律接受，用在會隨 PR 改變的 conf.d tenant 檔；宣告若蓋到已提交的 trace 量到的檔，或名稱層認定的程式碼（`.py`／`.go`、`.github/` 底下、`go:embed` 目錄），`generate` 與 `--check` 都會失敗，不會把它從清單剪掉；`record`／`merge` 則在剔除的讀取曾出現在已提交的 trace 時拒絕寫入；第一次錄製時沒有 trace 可對照，名稱層以外的檔擋不住。job 列過的目錄（`go:embed` 目錄、以 glob 讀的 `rule-packs/`）改寫成 `<dir>/*`，新增進去的檔也會觸發。其餘四支 traced workflow 的量測早於這項紀錄，等重錄前暫列 `LISTINGS_NOT_RECORDED`。⚠️ 兩支的觸發次數照實增加，也不再限定 PR 的目標分支是 `main`。
