---
section: Added
topic: ci
issues: [4534]
created: 2026-12-05T12:37:14+00:00
---
- **threshold registry 的 blocker 必須指向開著的票，由排程與關票事件檢查（ci；[#4534](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4534)）**：`blocker.tracking` 與 `default_exception.tracking` 定義為「負責拿掉它的那張開著的 issue」，證據寫在 `reason`；`retired_keys` 的 tracking 仍是出處，不受此限。新增 `check_blocker_tracking_open.py` 與 workflow `blocker-tracking-open.yaml`：每天排程掃描、關票事件提早掃描；票關了（不分 completed／not_planned）、是 PR、被轉移或刪除都算違規，查不到 GitHub 時回 rc 2 不當通過。關票事件只在被關的票上留言、不自動 reopen；排程失敗開或更新一張追蹤票。不是 PR 檢查：repo 外的關票不會讓無關的 PR 轉紅。公開來源已查盡、拿不掉的 `unmeasured` blocker（`oracle_hard_parse_time_percent`、`oracle_pga_usage_percent`、`redis_replication_lag`、`kafka_under_replicated_partitions`）集中由 [#4707](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4707) 承接。
