---
section: Fixed
topic: tools
issues: [4250]
created: 2026-12-01T19:32:08+00:00
---
- **再十支寫多個檔的工具，寫第一個之前先確認每個檔都寫得進去（[#4250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4250) 第五批）**：`plan_race_shards fetch-timings`、`add_frontmatter`、`generate_doc_map --generate`、`generate_tool_map --generate`、`check_doc_links --fix-anchors`、`check_frontmatter_versions --fix`、`check_includes_sync --fix`、`check_repo_name --fix`、`check_threshold_registry --regen`（非 conf.d 的生成面與整檔生成物）、`config_history snapshot` 原本在迴圈裡逐一寫入，寫前沒有任何判斷；最後一個檔唯讀、或是目錄時，前面的已改寫才以 rc 2 結束。現在整批判過才寫第一個，這種情況下所有檔都不動；寫前不讀目標的 `plan_race_shards`、兩支地圖產生器與 `--regen` 遇到 FIFO 也一樣（其餘會先讀目標，FIFO 仍卡在讀取）。`config_history` 的 index 寫不進去時也不再留下 `snap-N/`，沒有任何檔的空快照也不再建立空的 `snap-N/`。同一個檔有兩個名字（hard link）時只讀、只改寫一次。哪些檔會寫、`flag` 與權限位都不變。上述工具的進度行改在全部寫完後才印。
