---
title: "Federation Chargeback Aggregator Runbook"
tags: [internal, runbook, observability, federation, chargeback]
audience: [platform-engineer, sre, finance]
lang: zh
---

# Federation Chargeback Aggregator Runbook

每天算出每個租戶用了多少 Prometheus 查詢資源，寫成 CSV 給財務。這頁教你啟用、讀報表、驗證沒被改過、排障。

```
Prometheus query log → Vector → VictoriaLogs（log_type=prometheus_query_log）→ 每日 CronJob → CSV（PVC）
```

**為什麼不用 gateway 的請求數計費**：`tenant_federation_requests_total` 只數次數，掃 10 萬筆 series 的查詢和掃 10 筆的各算一次。真正的成本在 Prometheus 自己的 query log，每筆查詢都有掃描的樣本數與執行時間。

| 我要 | 跳到 |
|---|---|
| 啟用 | [§1](#1-啟用) |
| 讀報表、確認沒被改過 | [§2](#2-讀-csv-並驗證) |
| 看懂 `platform` 那一列 | [§3](#3-用量怎麼歸給租戶) |
| 沒資料、Job 失敗 | [§4](#4-排障) |
| 調頻率、保留期、容量 | [§5](#5-容量與頻率) |

## 1. 啟用

前提：[平台日誌管線](platform-log-aggregation-runbook.md)（`helm/victorialogs` ＋ `helm/vector`）已裝好。

```sh
# 1) 打開 Prometheus 的 query log（預設關閉）。先把
#    k8s/03-monitoring/configmap-prometheus.yaml 裡 query_log_file 那行的 # 拿掉
kubectl apply -f k8s/03-monitoring/configmap-prometheus.yaml
#    等約一分鐘讓設定檔同步進 pod，再重新載入，不用重啟
kubectl port-forward -n monitoring svc/prometheus 9090:9090 &
curl -X POST http://localhost:9090/-/reload
curl -s http://localhost:9090/metrics | grep '^prometheus_engine_query_log_enabled'
#    期望是 1；還是 0 就是設定檔還沒同步，過一會兒再 reload 一次

# 2) 讓 Vector 也收 Prometheus 的日誌
helm upgrade vector ./helm/vector -n vector --reuse-values \
  --set 'additionalSources[0].name=prometheus_query_log' \
  --set 'additionalSources[0].extraLabelSelector=app=prometheus'

# 3) 裝 CronJob。日誌庫預設強制認證，先照平台日誌 runbook §1.2 建好
#    chargeback-aggregator 的 Secret，再指名它；沒指名會收到 401。
#    不要加 --wait：PVC 多半要等第一個 pod 出現才會綁定，--wait 會等到逾時。
helm install chargeback ./helm/chargeback-aggregator -n monitoring \
  --set victorialogs.auth.existingSecret=<Secret 名稱>
```

確認 query log 進了日誌庫：

```sh
# 經 vmauth 容器打 pod 內 loopback 上的 VictoriaLogs，不需帳密；能 exec 進 pod 才碰得到
kubectl exec -n monitoring deploy/victorialogs -c vmauth -- \
  wget -qO- 'http://127.0.0.1:9429/select/logsql/query?query=_time:1h%20log_type%3Aprometheus_query_log&limit=2'
# 期望看到 _stream={app="prometheus",k8s_namespace="monitoring",log_type="prometheus_query_log",...}
# 以及 params.query、samples_scanned、exec_time_s
```

立刻跑一次：

```sh
helm upgrade chargeback ./helm/chargeback-aggregator -n monitoring \
  --reuse-values --set manualJob.enabled=true
kubectl wait -n monitoring --for=condition=complete job/chargeback-aggregator-manual --timeout=120s
kubectl logs -n monitoring job/chargeback-aggregator-manual
# 期望最後一行：OK: wrote /reports/chargeback-YYYY-MM-DD.csv (N tenants, sha256=…); …
```

## 2. 讀 CSV 並驗證

跑完的 Job 不能再 `exec`，所以起一個一次性的 pod 掛上同一個 PVC。下面這支會印出今天的 CSV、驗證雜湊、再列出歷次紀錄：

```sh
kubectl run vfy --rm -i --restart=Never --image=busybox:1.36 \
  --overrides='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"v","image":"busybox:1.36","securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}},"workingDir":"/reports","command":["sh","-c","cat chargeback-'$(date -u +%F)'.csv; sha256sum -c chargeback-'$(date -u +%F)'.csv.sha256; cat manifest.jsonl"],"volumeMounts":[{"name":"r","mountPath":"/reports"}]}],"volumes":[{"name":"r","persistentVolumeClaim":{"claimName":"chargeback-aggregator-reports"}}]}}' \
  -n monitoring
# 期望：chargeback-YYYY-MM-DD.csv: OK
```

| 檔案 | 內容 |
|---|---|
| `chargeback-YYYY-MM-DD.csv` | `tenant_id,samples_scanned,exec_time_s,queries,window_hours,generated_at`。⚠️ `exec_time_s` 是**秒**（`0.000052` ＝ 52 微秒），不要當成毫秒算錢 |
| `chargeback-YYYY-MM-DD.csv.sha256` | 該 CSV 的雜湊，`sha256sum -c` 格式 |
| `manifest.jsonl` | 每次執行加一行雜湊，不隨保留期刪除。同一天重跑會有多行 |

**驗證結果是 `FAILED`**：CSV 被改過。對照 `manifest.jsonl`：同一天有多行，可能是重跑；只有一行而雜湊跟 `.csv.sha256` 不同，就是被改。

⚠️ 這只能**看出**被改，不能**防止**被改：有 PVC 寫入權的人可以三個檔一起改。需要不可變保存時，交給 SIEM（[平台日誌 runbook §7.3](platform-log-aggregation-runbook.md#73-責任分界與-buffer-取捨)）。

## 3. 用量怎麼歸給租戶

Prometheus query log 本身不帶租戶。federation-proxy 會在查詢裡注入 `{tenant="X"}`，Vector 從查詢字串把 X 抽出來。

| 查詢來源 | CSV 的 `tenant_id` |
|---|---|
| 租戶經 federation 查 | 該租戶 |
| 平台自己的規則與告警計算 | `platform`（就算查詢裡有租戶也一樣） |
| 平台人員手動查、沒帶租戶 | `platform` |

`platform` 是平台自身負載，**不可**放進客戶帳單。

## 4. 排障

| 症狀 | 原因 | 處置 |
|---|---|---|
| CSV 只有 `platform` | 沒有 federation 查詢進來 | 確認 federation-gateway 與 federation-proxy 在跑 |
| `ChargebackQueryLogOff` 在響；或 Job 失敗，log 是 `no Prometheus query log in the last 24h` | query log 沒開，或日誌沒進日誌庫 | 查 `prometheus_engine_query_log_enabled`：0 就照 [§1](#1-啟用) 第 1 步打開；1 就檢查第 2 步的 Vector 設定。沒記到的那段時間補不回來 |
| Job 失敗，log 是 `no row of it is valid JSON` | 回應的不是日誌庫，多半是中間的代理 | 看 log 裡 `skipping malformed row` 後面的內容，檢查 `victorialogs.url` |
| Job 失敗，錯誤是 401 | 沒帶帳密或密碼不同 | 照[平台日誌 runbook §1.2](platform-log-aggregation-runbook.md#12-消費端認證vmauth) 修，下一次 Job 自動生效 |
| Job 失敗，連不上日誌庫 | URL 改了，或 NetworkPolicy 擋住 | `helm get values chargeback -n monitoring`；看 `kubectl logs job/chargeback-…` |
| `helm install` 卡在 PVC Pending | 用了 `--wait` | 拿掉 `--wait` 重裝 |

## 5. 容量與頻率

預設值見 `helm/chargeback-aggregator/values.yaml`。

- **不要改成每小時跑**：報表檔名只有日期，每次執行都覆寫當天的檔，一天只會剩最後一小時的帳。流量大（例如超過 100 個租戶）時調高 `resources`；真的要更細的頻率，得先改 chart 裡腳本的檔名。
- **保留期** `output.retentionDays`：至少涵蓋帳單爭議期，通常 30–90 天。
- **PVC** `output.pvcSize`：約每列 100 bytes × 每日列數 × 保留天數。

chart 的設計與限制見 [`helm/chargeback-aggregator/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/chargeback-aggregator/README.md)。
