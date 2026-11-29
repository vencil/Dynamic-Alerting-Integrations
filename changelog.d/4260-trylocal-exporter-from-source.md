---
section: Changed
topic: try-local
issues: [4260]
created: 2026-11-29T01:40:00+00:00
---
- ⚠️ **try-local 的 threshold-exporter 改為從原始碼建置，移除 `EXPORTER_TAG`（[#4260](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4260)）**：exporter 讀的 `try-local/seed/conf.d` 跟著本 checkout 的設定格式走，原本卻跑已發布的 v2.8.0 image。#4203 拿掉 seed 裡由內建層提供的閾值鍵之後，v2.8.0 把兩個租戶檔都當成無法解析而跳過，不輸出任何閾值，招牌的 critical 告警從此不觸發；所有容器都 healthy，nightly smoke 連紅一週。現在 exporter 與 tenant-api 一樣從同一份 checkout 建置，第一次 `docker compose up` 多一次 Go 建置；`.env.example` 的 `EXPORTER_TAG` 已移除，自己的 `.env` 裡留著它也不再有作用。由 `tests/ops/test_trylocal_compose_pins.py` 守住：掛 seed `conf.d` 的服務一律從本 checkout 建置。
