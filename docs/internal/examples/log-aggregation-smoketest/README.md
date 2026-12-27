---
title: "Log aggregation smoke-test fixtures"
tags: [internal, examples, observability]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---

# Log aggregation smoke-test fixtures

在實驗叢集裡起一個假的 SIEM，確認日誌會同時送到 VictoriaLogs 與 SIEM，而且 SIEM 掛掉時 VictoriaLogs 不受影響。接真正的 SIEM 見 [平台日誌 runbook §7](../../platform-log-aggregation-runbook.md#7-接-siemcompliance-fan-out)。

⛔ **不要部署到正式環境**：假 SIEM 沒有任何認證。

| 檔案 | 用途 |
|---|---|
| `mock-siem.yaml` | 假 SIEM：一支小 HTTP server，每收到一筆就印一行。附一條 NetworkPolicy，放行 `vector` namespace 連進來 |
| `vector-phase3-values.yaml` | `helm/vector` 的覆寫：來源改成 Prometheus 的日誌（有穩定流量），並加上送往假 SIEM 的 sink |

## 跑法

⚠️ 測試期間（第 3 到第 6 步）Vector 只收 Prometheus 的日誌，gateway 稽核列與撤銷證據都停收；拖太久會響 `FederationRevocationEvidenceChannelDown`。做完立刻執行第 6 步。

```sh
# 1) 前提：helm/victorialogs 與 helm/vector 已裝好
helm list -n monitoring | grep victorialogs
helm list -n vector | grep vector

# 2) 起假 SIEM
kubectl apply -f docs/internal/examples/log-aggregation-smoketest/mock-siem.yaml
kubectl wait -n monitoring --for=condition=ready pod -l app.kubernetes.io/name=mock-siem --timeout=60s

# 3) 讓 Vector 也送一份過去。--reuse-values 保留既有設定（例如日誌庫帳密）
helm upgrade vector ./helm/vector -n vector --reuse-values \
  -f docs/internal/examples/log-aggregation-smoketest/vector-phase3-values.yaml

# 4) 假 SIEM 收到了嗎
kubectl logs -n monitoring -l app.kubernetes.io/name=mock-siem --tail=5 \
  | grep SIEM_RECV   # 期望看到 log_type=prometheus_query_log tenant_id=... msg_len=...

# 5) 停掉 SIEM，Vector 應該照常運作
kubectl scale -n monitoring deploy/mock-siem --replicas=0
sleep 30
kubectl get pod -n vector -l app.kubernetes.io/name=vector    # Running，RESTARTS=0

# 隔一會兒跑兩次，VictoriaLogs 的筆數應該持續增加。
# 經 vmauth 容器打 pod 內 loopback 上的 VictoriaLogs，不需帳密
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/select/logsql/query?query=_time:1d+%7C+stats+count%28%29+as+n&limit=1'

# 6) 清乾淨
kubectl delete -f docs/internal/examples/log-aggregation-smoketest/mock-siem.yaml
helm history vector -n vector        # 找出第 3 步之前的 REVISION
helm rollback vector <REVISION> -n vector
```
