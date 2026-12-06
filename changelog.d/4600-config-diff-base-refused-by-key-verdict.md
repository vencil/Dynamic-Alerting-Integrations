---
section: Fixed
topic: config-diff
issues: [4600]
created: 2026-12-06T15:23:30+00:00
---
- **config-diff 點名 base 側這一版拒收的設定（tools；[#4600](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4600)）**：main 上留著已移除的欄位（例如 `_metadata.db_type`）時，兩支渲染程式都不讀它，遷移 PR 把它改成新寫法，報告就寫成「`_expected_exporters`: `[]` → `["mariadb"]`」，看不出 base 側原本已經以舊寫法宣告。現在 config-diff 對 base 側另跑同一版 `da-guard key-verdict`，把擋下整棵樹的判決（與 validate-config 同一條規則；根目錄 `_policies` 讀不了也算）列在新的「Base Side Settings This Version Refuses」一節，並附上本報告裡有變更的租戶；JSON 多 `base_refused` 與 `views.base_verdict`。比較照常進行、結束碼不變；`key-verdict` 沒有交出判決時結束碼 2。
