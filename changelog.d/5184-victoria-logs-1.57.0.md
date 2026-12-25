---
section: Security
topic: security-supply-chain
issues: [5184]
created: 2026-12-25T14:30:00+00:00
---
- **victorialogs chart 0.7.9：VictoriaLogs 升到 v1.57.0（Renovate [#5184](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/5184)）**：上游修正瀏覽器跨站請求可觸發刪除與維護端點的問題（GHSA-xf94-7395-3395）。values 的鍵不變。
  ⚠️ 自己呼叫 VictoriaLogs API 的腳本要留意：`/delete/stop_task` 只收 POST；磁碟快滿、儲存轉為唯讀時，寫入端點改回 503（原本是 429）。`vl_http_request_duration_seconds` 在 `/select/*` 開始計入排隊時間，負載高時數值會變大。
