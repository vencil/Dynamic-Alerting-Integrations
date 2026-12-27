# victorialogs chart

> English: [README.en.md](README.en.md)

平台日誌的集中存放處：單一 pod 的 VictoriaLogs，前面有 vmauth 檢查每個連線方的帳密與可用路徑。

- **全部參數**：[VALUES.md](VALUES.md)
- **整條日誌管線的部署順序、升級、排障**：[平台日誌 runbook](../../docs/internal/platform-log-aggregation-runbook.md)

## 誰寫、誰讀

```
各元件的 stdout → vector → victorialogs → Grafana、chargeback、gateway、reconciler
```

元件只寫 stdout，不直接送到這裡；日誌庫停機時不會拖累它們。

## 安裝

每個連線方一個 Secret，key 是 `password`，內容用十六進位、結尾不要換行。

```bash
for c in vector grafana chargeback-aggregator federation-gateway federation-reconciler; do
  kubectl -n monitoring create secret generic "victorialogs-$c" \
    --from-literal=password="$(openssl rand -hex 32)"
done

cat > secrets.yaml <<'EOF'
auth:
  existingSecrets:
    vector: victorialogs-vector
    grafana: victorialogs-grafana
    chargeback-aggregator: victorialogs-chargeback-aggregator
    federation-gateway: victorialogs-federation-gateway
    federation-reconciler: victorialogs-federation-reconciler
EOF
helm install victorialogs ./helm/victorialogs -n monitoring -f secrets.yaml
```

`auth.existingSecrets` 少填一個連線方就會 render 失敗，並列出缺哪個。首次安裝不檢查 Secret 是否真的存在，沒建的話 pod 會起不來；用 `helm upgrade` 升級時才會先檢查，Argo CD 這類離線 render 也不檢查。連線方那邊也要設同一組密碼，見各 chart 的 `victorialogs.auth.existingSecret`。

只想看 render 結果：`helm template ./helm/victorialogs --set persistence.enabled=false --set auth.mode=observe`。

## 端點

位址是 `http://victorialogs.<namespace>.svc:9428`：

| 用途 | 路徑 |
|---|---|
| Vector 寫入 | `/insert/elasticsearch/` |
| LogsQL 查詢 | `/select/logsql/query` |
| Grafana datasource | `/` |
| 不必帳密 | `/health`、`/ping`、`/metrics` |

## 最常改的參數

| 參數 | 什麼時候改 |
|---|---|
| `retentionPeriod`、`persistence.size` | 要留更久時一起調 |
| `auth.existingSecrets` | 必填，見上面 |
| `auth.consumers` | 有連線方裝在別的 namespace，或根本不裝它時；要整份重寫 |
| `search.maxQueryTimeRange` | 查詢範圍太短或太長時 |
| `networkPolicy.scrapers` | 你的 Prometheus 沒有 `app: prometheus` 這個 label 時 |
| `auth.checkSecretsOnUpgrade` | 部署帳號沒有讀 Secret 的權限時設 `false` |

## 限制

- 只有一個 pod，沒有備援；升級時會短暫中斷。
- 儲存內容可以被改，**不能當作法規要求的不可竄改紀錄**。需要時由 [`vector`](../vector/README.md) 另外送一份到 SIEM。
- `auth.mode: observe` 會讓沒帶帳密的請求全部通過，只在搬移舊部署時暫用。
