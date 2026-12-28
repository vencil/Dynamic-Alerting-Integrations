---
section: Removed
topic: da-tools
issues: [4481]
breaking: true
created: 2026-12-04T16:41:47+00:00
---
- **⚠️ Breaking：`da-tools migrate` 每條告警都遷移，移除 `--no-dictionary`（da-tools；[#4481](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4481)）**：先前只讀一個指標、而 `metric-dictionary.yaml` 有黃金標準規則的告警不遷移，改叫使用者靠平台規則；但 60 條黃金規則中有 32 條的門檻鍵沒有平台預設值，租戶設定前不響，這類告警被丟掉後就沒有任何告警涵蓋，影子比對也看不到它。現在 migrate 不讀字典：平台 rule pack（threshold registry 宣告的那些）也讀同一個原始指標的告警，報告逐條列成事實——它比的門檻鍵、該鍵的平台預設值或「無平台預設，租戶設定前不響」、或「不比門檻」；要不要改用平台規則，影子比對之後由人決定。切換後兩邊同時啟用會各自送出。以 `severity="critical"` 讀基底鍵序列的告警，改歸到 `<鍵>_critical`（config-diff 的 Affected Alerts 同）。帶 `--no-dictionary` 的呼叫拿掉該旗標即可。
