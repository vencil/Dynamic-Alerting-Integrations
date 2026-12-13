---
section: Changed
topic: da-tools
issues: []
created: 2026-12-13T05:34:11+00:00
---
- **`da-tools scaffold` 執行時的輸出跟著 `DA_LANG` 走**：互動流程的每個提問、非互動模式與 `--from-onboard` 的進度行、`--catalog` 與各拒收訊息，在 `DA_LANG=en` 下改印英文（以前只有 `--help` 會換語言，其餘一律中文）；寫出的檔案（`scaffold-report.txt`、conf.d 檔頭註解）不隨語言變。選 DB 類型改用與 `da-tools init` 同一支多選：可輸入編號或名稱、清單列出名稱，空白照舊重問。拒收訊息（空白租戶名、不支援的 DB、缺 `--db`）改印到 stderr。`da-tools init` 單選題的「(預設)」與重問句在 `DA_LANG=zh` 下也改說中文。
