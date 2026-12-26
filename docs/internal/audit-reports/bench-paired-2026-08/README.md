# 夜跑成對量測的 6 夜比值（2026-08-16 至 08-21）

`paired_trend_watch.py` 的固定測試資料，也是 [ADR-502](../../../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) 的重播範例。`tests/dx/test_paired_trend_watch.py` 用它確認判定結果沒變，所以不要追加或修改；新的夜要另開目錄。

```bash
python3 scripts/tools/dx/paired_trend_watch.py --dataset docs/internal/audit-reports/bench-paired-2026-08
```

`nights.json` 是 6 夜 × 22 支（20 支 benchmark 加 2 支對照測試），數值是「main 比參考版本慢幾 %」，每夜附 run id、commit、CPU 型號與測試碼差異。參考版本是 `exporter/v2.9.0`（`3fd96b51`）。

## 引用前先知道

- 單位是比值，不能和每夜的絕對耗時（ns/op）放在一起算。
- 只有 6 夜，不足以談誤報率；要談用 [89 夜那份](../bench-paired-2026-12/README.md)。
- 08-20 的 CPU 型號是 `null`：當時沒有取回，不是那台機器沒有這個資訊。
- 測試裡的預期值來自另一支獨立寫的分析腳本，不是 `paired_trend_watch.py` 自己的輸出。測試轉紅時先查程式，不要拿新輸出去改預期值。
