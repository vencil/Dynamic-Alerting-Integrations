---
section: Removed
topic: da-tools
issues: [4519]
created: 2026-12-05T12:46:53+00:00
---
- **⚠️ Breaking：刪除 `metric-dictionary.yaml`，`analyze-gaps` 與 `onboard` 改由 rule pack 推導（da-tools；[#4519](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4519)）**：字典是 rule pack 的手寫副本，只在指標名稱層面比對，同一指標不同 label 的告警分不出來。`analyze-gaps` 移除 `--metric-dictionary`，不再做名稱的模糊比對：每個 `custom_` 指標列出平台 rule pack 裡讀它的告警、各自比對的門檻鍵、單位與平台預設值；JSON 的 `best_match_pack`／`golden_name`／`confidence`／`match_type`／`recommendation` 改為 `tier`／`pack`／`coverage`（`read`、`pack-only`、`none`）／`platform_alerts`；`custom_X_critical` 與帶維度的鍵依原始指標 X 查，rule pack 讀不到時 rc 2。`onboard` 的 CSV 欄位 `dict_match` 改名為 `platform_alerts`（`告警(鍵 …)`；沒有告警讀時 `none`，讀不到時 `unknown`，無法解析的規則留空）。`metric-dictionary-check` 一併移除。帶 `--metric-dictionary` 的呼叫拿掉該旗標即可。
