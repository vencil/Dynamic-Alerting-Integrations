---
section: Changed
topic: helm
issues: [5234]
created: 2026-12-27T09:14:41+00:00
---
- **threshold-exporter chart 的預設記憶體上限由 128Mi 改成 256Mi，並自動設定 `GOMEMLIMIT`**：約 1,000 個租戶又有兩個 Prometheus 抓取時，舊預設值會因記憶體不足而重啟。`exporter.goMemLimit` 沒填時，chart 取 `resources.limits.memory` 的 75%，調高上限時會跟著變；要關掉就設成 `off`。⚠️ 升級後每個 Pod 的記憶體上限多 128Mi；namespace 有 ResourceQuota 時請先確認額度。有開 `configValidation` 的，檢查用的 CronJob 記憶體依同一個上限推算，會由 512Mi 變成 1024Mi，request 也一樣。
