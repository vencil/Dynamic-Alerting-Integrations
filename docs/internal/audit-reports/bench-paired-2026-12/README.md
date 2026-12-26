# 夜跑成對量測的 89 夜比值（2026-09-26 至 12-24）

[ADR-502](../../../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) 用這份資料定下夜跑的門檻（§待決 5、證據 4），[#5156](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5156) 也用它判斷該不該換參考版本。夜跑的 artifact 只保留 90 天，所以收進 repo。

```bash
# 印出 ADR 引用的數字，模型寫在檔頭
python3 -I docs/internal/audit-reports/bench-paired-2026-12/reproduce.py

# 用正式的判定工具重播同一份資料
python3 scripts/tools/dx/paired_trend_watch.py --dataset docs/internal/audit-reports/bench-paired-2026-12
```

`nights.json` 每夜一列：run id、main 的 commit、CPU 型號、exporter 產品目錄的 git tree（`app_tree`，相同代表兩夜的程式碼相同）、每支測試比參考版本慢幾 %。

- **來源**：`bench-record.yaml` 在 main 上排程執行的 `bench-paired.json`，比值換成百分比、保留三位小數。整段期間的參考版本都是 `exporter/v2.9.0`。
- **沒有收測試碼差異**（`workload_drift`、`workload_digest`）。重播時這兩欄顯示 `absent-in-schema-v1`，是因為沒封存，不是當夜沒量。
