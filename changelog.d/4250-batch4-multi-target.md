---
section: Fixed
topic: tools
issues: [4250]
created: 2026-12-01T15:14:28+00:00
---
- **再十支寫多個檔的工具，寫第一個之前先確認每個檔都寫得進去（[#4250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4250) 第四批）**：`add_t_parallel`、`route_metrics_through_field`、`use_get_metrics`、`workflow_path_filter generate`、`_lib_exporter_presence --write`、`bump_docs`（規則改寫與 CHANGELOG stub）、`bump_playbook_versions`、`renovate_fixup` 第 3 步的兩份 compose、`fix_file_hygiene` 與 `check_head_blob_hygiene --fix` 原本寫入前只擋 FIFO、目錄、標準串流；後面的檔唯讀時，前面的已改寫才以 rc 2 結束。現在整批判過才寫第一個，這種情況下所有檔都不動，錯誤訊息為「not writable by this process」或「takes no new file from this process」。`init_project` 的寫前檢查也改判可寫，唯讀的 `.da-init.yaml` 不再讓 conf.d 與其他檔先被改寫。哪些檔會寫、權限位與 CRLF 的處理都不變。上述工具的進度行（`wrote`、`fixed`、`✓` 等）改在全部寫完後才印；寫到一半才失敗時，錯誤訊息列出「already written, not rolled back」。`migrate_ssot_language` 與 `state_reconcile` 邊處理邊寫，不在本批。
