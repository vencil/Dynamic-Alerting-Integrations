---
title: "同一份程式碼在 16 台機器上的效能量測"
tags: [audit-report, benchmark, perf-trend, measurement, adr]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
---

# 同一份程式碼在 16 台機器上的效能量測

[ADR-502](../../../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) 證據 2、3 的資料。要核對那兩節的數字時看這裡。

```bash
python3 -I docs/internal/audit-reports/bench-xmachine-2026-08/reproduce.py
```

不需要網路，也不讀 repo 的其他檔案。

| 檔案 | 內容 |
|---|---|
| `shard_meta.csv` | 每台機器一列，共 16 列：CPU 型號、核心數、Go 版本、執行檔 SHA-256 |
| `measurements.csv` | 768 列 = 16 台 × 6 輪 × 2 側 × 4 支測試；`ns_per_op_median` 是該次執行 5 個樣本的中位數 |
| `reproduce.py` | 印出 ADR 引用的數字 |

## 怎麼來的

2026-08 在 GitHub Actions 派發一次（[run 31872791407](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/31872791407)，main 的 `931f952c`）。每台各自編譯同一份原始碼，兩側跑同一個執行檔，每輪輪流由哪一側先跑，每支測試 1 秒。所以任兩個數字的真值比都是 1.000，偏離就是量測誤差。`reproduce.py` 發現執行檔 SHA-256 不一致時會以結束碼 2 拒絕輸出。

## 引用前先知道

- **同機與跨機要取同一組機器來比。** 跨機比較需要同型號的其他機器至少兩台，16 台裡只有 12 台符合。`reproduce.py` 兩種都印，ADR 用的是同樣 12 台的那一組。
- **樣本少**：48 個樣本點，只派發過一次。
- **量到的是噪音下限**：兩側是同一個執行檔；夜跑兩側是不同版本，噪音更大。
- **量的是量測誤差，不是誤關票的比例。**
