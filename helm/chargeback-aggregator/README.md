# chargeback-aggregator chart

> English: [README.en.md](README.en.md)

每天算出每個租戶用了多少 Prometheus 查詢資源，寫成一份 CSV：掃描的樣本數、執行時間、查詢次數。

- **全部參數**：[VALUES.md](VALUES.md)
- **啟用步驟、讀報表、排障**：[chargeback runbook](../../docs/internal/chargeback-aggregator-runbook.md)

資料來自 Prometheus 的 query log，不是 gateway 的請求數。請求數把大查詢和小查詢都算一次，不能拿來計費。

```
Prometheus query log → vector → victorialogs → 每日 CronJob → PVC 上的 CSV
```

## 安裝

先裝好 [`victorialogs`](../victorialogs/README.md)，打開 Prometheus 的 query log（預設關閉），並讓 [`vector`](../vector/README.md) 收它，步驟都在 runbook。統計區間內一筆 query log 都沒有時，Job 會失敗，不會寫出空報表。

```bash
helm install chargeback ./helm/chargeback-aggregator -n monitoring \
  --set victorialogs.auth.existingSecret=victorialogs-chargeback-aggregator
```

不要加 `--wait`：磁碟要等第一次執行才會綁定。想立刻跑一次，加 `--set manualJob.enabled=true`。

## 最常改的參數

| 參數 | 什麼時候改 |
|---|---|
| `schedule`、`windowHours` | 改執行時間或統計區間 |
| `output.retentionDays`、`output.pvcSize` | 報表要留更久時 |
| `victorialogs.url` | 日誌庫在別的 namespace 時；`networkPolicy.victorialogsNamespaceLabel` 要一起改，[`victorialogs`](../victorialogs/README.md) 那邊的 `auth.consumers` 也要替 `chargeback-aggregator` 補上 `from.namespace`，否則連線會被擋 |

## 限制

- 報表裡 `tenant=platform` 是平台自己的查詢（告警規則、維運人員），**不要向客戶收費**。
- 只算用量，不算金額。
- 每天一次，不是即時的。
- 日誌庫不是用這個 repo 的 chart 裝的，或不在 9428 埠時，把 `networkPolicy.enabled` 設成 `false`，自己寫規則。
