---
section: Changed
topic: exporter
issues: [4570]
created: 2026-12-12T06:49:25+00:00
---
- **`make benchmark ARGS=--under-load` 改以 ADR-207 切片部署合成租戶（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：原本 patch `threshold-config`，chart 不再產生它之後無法運作。現在複製 `CONFDIR`、加入 `synth-NNNN.yaml`、以 `da-guard confd-split` 切片、server-side apply，再 `helm upgrade --reuse-values`；清理時重新部署 `CONFDIR` 的切片，並刪除只屬於注入的切片。Deployment 掛載的切片與 `CONFDIR` 切出的不同、或 `CONFDIR` 已宣告 `synth-*` 租戶時拒跑（結束碼 `1`，叢集不動）；`CONFDIR` 含絕對 symlink、解析後離開樹的 symlink、或 FIFO／socket／裝置檔時也拒跑（結束碼 `2`）；清理時若 Deployment 掛的既非注入也非原切片（之後部署了別的設定）也拒絕，不覆寫它。報表的 `reload_latency_s` 改為從注入開始（含切片與 rollout）到 exporter 自己的 target 上每個合成租戶都有注入後抓到的樣本（比對到小數秒），與舊數字不可比；90 秒內等不到時為 `null`。
