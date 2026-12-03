---
section: Changed
topic: tools
issues: [4264]
created: 2026-12-02T17:33:09+00:00
---
- **PromQL 不再以掃文字的方式讀取，並有守門擋住新增（tools；[#4264](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4264)）**：`compile-custom-alerts` 的磁碟前置提醒改依編譯出的規則實際讀的 metric 判斷，名稱只是「含有」`container_fs_`／`kubelet_volume_stats_` 的 metric 不再觸發；`exporter-capture-check` 的 presence selector 改由語法樹取 metric 名稱，`{__name__="x"}` 寫法不再讓它崩潰。新增測試 `tests/shared/test_promql_text_boundary.py`：追蹤 PromQL 原文（規則的 `expr`、送進 da-read 的值）流進 regex、`in`、`split` 等文字掃描的位置，凍結名單外新增一處就紅。
