---
section: Fixed
topic: rule-packs
issues: [5411]
breaking: true
created: 2027-01-01T14:10:00+00:00
---
- **Oracle 的等待時間改取最忙的 exporter，並寫明怎麼連 CDB root（rule-packs；[#5411](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5411)）**：`tenant:oracle_wait_time:rate5m` 原本把租戶的所有 exporter 相加，同時連 PDB 與 CDB root 時會算兩次。**設了 `oracle_wait_time_rate`、且有多個 Oracle exporter（RAC、多個資料庫）的租戶，值會變小，請重新校準門檻**。升級前的歷史是舊算法，`da-tools threshold-recommend` 與 `backtest` 的 `--lookback`（預設 `7d`）要只涵蓋升級後的時間，否則建議值偏高；只有一個 exporter 的不受影響。**已經連 CDB root 的，請換上新的 `rule-packs/exporters/oracle.yaml`，再執行 `ALTER USER c##<帳號> SET CONTAINER_DATA=ALL CONTAINER=CURRENT`**：少了它，session 與 process 數不含 PDB 的，也不報錯；先授權而沒換檔，PGA 查詢會失敗。root 看不到 PDB 的 tablespace，每個 PDB 仍要各自一個 exporter。
