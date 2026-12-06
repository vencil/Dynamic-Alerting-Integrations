---
section: Fixed
topic: tools
issues: [4492]
created: 2026-12-06T03:16:34+00:00
---
- **給 da-guard 用的暫存目錄建不出來時，改為一行說明（tools；[#4492](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4492)）**：磁碟滿、`ulimit -f`、TMPDIR 不可寫時，`check_md_yaml_drift`、`check_threshold_unit_sanity`、`check_threshold_reachability`、`analyze_rule_pack_gaps --tenant-config`、`policy_engine --policy`、`check_account_registry_monotonic`、`assemble_config_dir --check`、`da_assembler --render-cr --dry-run`（`--config-dir` 還不存在時）與 `patch_config` 原本印 traceback 加「unexpected internal error」或「crashed」；現在說「cannot create a temporary directory for `da-guard …`」，並記為 da-guard 的工具故障（`exec_failed`）。`check_threshold_reachability` 找不到 da-guard 時也改說「da-guard did not answer」。結束碼仍是 2。
