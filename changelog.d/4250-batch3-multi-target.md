---
section: Fixed
topic: tools
issues: [4250]
created: 2026-11-29T03:42:37+00:00
---
- **又九支寫多個檔的產生器，寫第一個之前先確認每個檔都寫得進去（[#4250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4250) 第三批）**：`generate_alert_reference`、`generate_rulepack_configmaps`、`generate_rulepack_derived`、`generate_crd_schemas`、`generate_platform_data`、`sync_schema --update`（`gen_recipe_contract --update` 經由它寫）、`sync_tool_registry`、`gen_agent_adapters --generate` 與 `scaffold_lint` 原本寫入前只擋 FIFO、目錄、標準串流；最後一個要寫的檔是本行程不能寫的唯讀檔時，前面的已改寫才以 rc 2 結束。現在整批判過才寫第一個，這種情況下所有檔都不動、也不先建目錄，錯誤訊息依情況為「not writable by this process」（唯讀檔）或「takes no new file from this process」（目錄不收新檔），不再帶 errno。哪些檔會寫沒有改變：原本每次都寫的（ALERT-REFERENCE 兩份、ConfigMap、platform data 兩份、CRD lock、`scaffold_lint --force`）照舊每次都寫，原本只寫有變動的照舊只寫有變動的。`generate_alert_reference`、`sync_tool_registry`、`gen_agent_adapters` 與 `scaffold_lint` 的進度行改在全部寫完後才印；寫到一半才失敗（磁碟滿）時，錯誤訊息會列出「already written, not rolled back」。`gen_am_duration_json` 只寫一個檔，不在本批。
