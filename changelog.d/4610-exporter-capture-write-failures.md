---
section: Fixed
topic: ci
issues: [4610]
created: 2026-12-07T00:30:00+08:00
---
- **exporter capture 寫不出檔時不再讀成 finding（ci；[#4610](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4610)）**：`exporter_capture_runtime.sh` 的 rc 1 代表 capture 結果不符，但工作目錄、jar 或 registry 設定寫不出來，或清理失敗時，它原本也以 rc 1 結束；kafka 的 consumer 失敗則以 docker 的結束碼收場。driver 的設定檔寫不出來或 driver 函式失敗時，參數少了一截也照跑：在 stub 下 rc 0。scrape 檔寫不出來時，被說成 exporter 沒回報。現在這些情況一律 rc 2 並點名；清理失敗不改變結束碼。`make exporter-capture-jars` 寫入、替換、刪除失敗時改為 rc 2 並點名。原本 rc 1 不在契約裡。jar 的位置若是目錄，原本會把下載檔搬進去、以 rc 0 結束卻沒有 jar，現在會換成 jar。
