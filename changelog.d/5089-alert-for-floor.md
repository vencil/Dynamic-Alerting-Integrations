---
section: Changed
topic: rule-packs
issues: [5089]
breaking: true
created: 2026-12-23T00:00:00+00:00
---
- **⚠️ breaking：租戶告警的 `for` 有了下限，31 條告警會晚一點響（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：讀租戶門檻的告警至少等 2 分鐘（連線數、複寫延遲、佇列深度、Kafka 落後、容器 CPU 與記憶體、死鎖等，原本 30 秒或 1 分鐘），其他租戶告警至少 1 分鐘（`MariaDBDown`、`MongoDBDown`、`PostgreSQLDown`、`RedisDown`、`*ClusterDown`、`ElasticsearchClusterRed`，原本 15 或 30 秒）。**告警條件成立不到這個時間（例如反覆的短暫斷線）就不再告警。**事件類告警（重啟、OOM、CrashLoop、連線被拒等）不變。下限由新的檢查 `alert-for-floor` 強制，例外寫在 `lint-exemptions.toml`。每條告警等多久，見 `rule-packs/ALERT-REFERENCE.md` 新增的 `for` 欄。
