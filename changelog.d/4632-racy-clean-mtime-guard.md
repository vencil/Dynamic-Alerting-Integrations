---
section: Fixed
topic: exporter
issues: [4632]
created: 2026-12-07T00:00:00+00:00
---
- **在 mtime 保護窗內讀到的檔，下一次掃描一定再讀一次，不再永久沿用可能過期的內容（exporter／tenant-api 的 conf.d 掃描；[#4632](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4632)）**：mtime 解析度粗的檔案系統上，同一個 mtime tick 內改寫成同樣大小的檔，stat 完全不變（git 所謂的 racily clean）。之前若掃描恰好在改寫前、保護窗（`TreeScanMtimeGuard`，2s）內讀到舊內容，保護窗過後的掃描只比 stat，就會一直沿用舊的 hash 與租戶宣告，直到檔案再改或重啟。現在這類讀取會標成 `ReadInsideGuard`，下一次掃描先重讀。保護窗內的掃描本來就會讀檔（fast-path 不適用），所以相對於修正前，每次變更只多出一次讀取，也就是過了保護窗後的第一次掃描，之後照常走 fast-path。為了讓「只多一次」成立，exporter 的 watch tick 判定沒有變更時，會把這次掃描收成下一次的 prior（原本只有 commit 會換 prior，被標記的檔會每個 tick 都重讀到下次 commit；decode 模式首次載入前整棵樹剛寫入，等於全樹）。沒有時鐘的掃描無法判斷讀取時的檔齡，一律視為保護窗內讀取。正式環境裡兩條會串接 prior 的掃描（exporter 的 watch、tenant-api 的 writer）都有帶時鐘，所以只有 mtime 還在保護窗內就被讀到的檔才會多讀這一次。
