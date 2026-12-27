---
section: Changed
topic: exporter
issues: [4413]
breaking: true
created: 2026-12-02T00:00:00+00:00
---
- **⚠️ breaking（Go 內嵌使用者）：typed 設定一律以新拼寫為鍵，resolve 不再替手寫的設定轉換 #1231 舊拼寫（[#4413](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4413)）**：子樹 `_defaults.yaml` 的值寫進租戶時改照新拼寫為鍵，原寫法記在值上，與 #4253 解碼的做法一致；從此 `ThresholdConfig` 的 `Defaults`、`Tenants`、`Profiles` 只有新拼寫，下游拿掉了為舊拼寫寫的查找與轉換。對外輸出不變：`/metrics`、改名提醒、`da_config_deprecated_keys` 與照原寫法的命名都和先前相同。直接在 Go 裡組 `ThresholdConfig`、鍵用舊拼寫再交給 resolve 的程式，要改走 `ParseConfigFile` 解碼。
