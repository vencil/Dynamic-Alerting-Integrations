---
section: Fixed
topic: tools
issues: [4250]
created: 2026-11-29T02:10:00+00:00
---
- **只改寫有變動檔案的四支產生器，寫第一個之前也先確認每個要改的檔都寫得進去（[#4250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4250) 第二批）**：`generate_rule_pack_stats --generate`、`generate_byo_rulepack_table --generate`、`validate_docs_versions --fix` 與 `gen_adr_checks --write` 原本會先讀完、算完所有目標，再逐一寫入有變動的檔；後面某個檔是本行程不能寫的唯讀檔時，前面的已改寫才以 rc 2 結束。現在只把會變的檔交給 `write_repo_artifacts`，整批判過才寫第一個，這種情況下所有檔都不動，錯誤訊息改為「not writable by this process」。`--check` 等只讀模式不變。同一個檔的兩個名字（symlink、hard link）只讀一次，兩個語言的修改都會保留。`generate_rule_pack_stats` 的統計片段與原檔的位元組、權限位都相同時不再重寫，改印「is up to date」；只差 CRLF 或權限位的仍會改寫成 LF、0644。只有寫的當下才遇得到的失敗（磁碟滿、`ulimit -f`）仍可能留下前面已寫的檔，訊息會列出「already written, not rolled back」。
