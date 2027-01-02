---
title: "性能基準 (Performance Benchmarks)"
tags: [performance, benchmarks]
audience: [platform-engineer, sre, decision-maker]
lang: zh
---
# 性能基準 (Performance Benchmarks)

> **Language / 語言：** | **中文（當前）** | [English](./benchmarks.en.md)

這頁回答三件事：能撐多少租戶、告警多久會到、記憶體與 CPU 要抓多少。

**所有數字都是合成資料的實測，不是客戶環境的數字，也不是 SLA。** 表格由量測結果檔產生，條件寫在各表下方。

## 先看結論

| 你的問題 | 答案 | 詳細 |
|---|---|:-:|
| 能撐多少租戶？ | 用 4 顆 CPU 量到 2,500 個租戶，規則評估沒有漏過，資料庫全部停機時也一樣；只給 2 顆時，全部停機可能會漏 | [§1](#1-規模能撐多少租戶) |
| 加租戶會變慢嗎？ | 會，但規則數不變；同樣的告警，比每個租戶複製一套規則快得多 | [§1.1](#11-平台規則規則數固定評估時間隨租戶數增加) |
| 告警多久會到？ | 主要看你設的間隔與等待時間，和租戶數關係很小 | [§2](#2-速度告警多久會到) |
| 記憶體與 CPU 要抓多少？ | 先看實測表，接上自己的 exporter 後再校準 | [§3](#3-容量怎麼-sizing) |
| 長時間執行會洩漏記憶體嗎？ | 60 分鐘壓力測試沒有發現洩漏 | [§4](#4-穩定長時間會洩漏記憶體嗎) |

---

## 1. 規模：能撐多少租戶？

### 1.1 平台規則：規則數固定，評估時間隨租戶數增加

一條規則涵蓋所有租戶，所以新增租戶不會新增規則。每次評估要處理的資料會變多，時間與記憶體仍會增加。

<!-- RULE_SCALE_BENCH_START -->

| 情境 | 規則數 | 評估時間 | 最慢群組 | Prometheus CPU | Prometheus 記憶體 |
|---|---:|---:|---:|---:|---:|
| 2 租戶 | 541 | 84 ms | 8 ms | 0.01 顆 | 123 MiB |
| 100 租戶 | 541 | 301 ms | 36 ms | 0.03 顆 | 199 MiB |
| 500 租戶 | 541 | 1,167 ms | 157 ms | 0.13 顆 | 491 MiB |
| 1,000 租戶 | 541 | 2,694 ms | 349 ms | 0.29 顆 | 913 MiB |
| 2,500 租戶 | 541 | 6,771 ms | 1,016 ms | 0.77 顆 | 2,319 MiB |
| 500 租戶，資料庫全部停機 | 541 | 3,122 ms | 731 ms | 0.34 顆 | 533 MiB |
| 2,500 租戶，資料庫全部停機 | 541 | 18,924 ms | 4,216 ms | 1.88 顆 | 2,647 MiB |

| 100 租戶，同樣的告警 | 規則數 | 評估時間 | Prometheus CPU | Prometheus 記憶體 |
|---|---:|---:|---:|---:|
| 一套規則共用（本平台） | 114 | 82 ms | 0.01 顆 | 193 MiB |
| 每個租戶複製一套 | 11,400 | 1,023 ms | 0.10 顆 | 236 MiB |

同樣的告警，共用一套的規則數是逐租戶複製的 1/100，評估快約 12 倍，記憶體少約 18%。

量測條件：2026-12-30，Prometheus 3.17.0，4 顆 CPU（x86_64），評估間隔 15 秒（同參考部署；規則包另訂間隔的群組照原樣），每個情境跑 3 次取中位數，每次啟動 10 分鐘後才取樣。每個租戶都有 MariaDB、Redis、PostgreSQL 與 Kubernetes 的監控資料，共 291 條序列（只含規則會讀的指標，真實 exporter 通常送得更多）。評估時間是所有規則群組耗時的總和；群組會並行，實際等待時間較短。CPU 是取樣期間 Prometheus 平均用掉的核數，含抓取。

<!-- RULE_SCALE_BENCH_END -->

表格由 [`rule-scale-bench.json`](assets/rule-scale-bench.json) 產生，不要手改；重跑用 `make bench-rule-scale`。

- **怎麼看餘裕**：最慢群組的時間要小於評估間隔，否則會漏掉評估。
- **2,500 個租戶請給 Prometheus 至少 4 顆 CPU**：同一天只給 2 顆 CPU，資料庫全部停機量了兩次，其中一次漏掉評估；沒有停機時量兩次都沒漏。
- **這次的數字偏低**：停機情境每個租戶少算一則 Redis 告警；而且啟動 10 分鐘就開始取樣，有些規則要讀過去 1 小時的資料。用 1,000 租戶另外量，取樣 41 分鐘的評估時間比第 10 分鐘高約 28%。工具已經修正，數字等下次重跑時更新。
- **絕對時間只能當量級**：量測用的雲端主機速度會變，同一個情境的三次結果最多差約 1.6 倍。
- **沒用到的規則包可以留著**：沒有對應 exporter 時沒有資料可算，評估幾乎不花時間，不需要挑選規則包。

### 1.2 租戶自訂告警：規則數隨告警種類增加

租戶自訂的告警也共用規則，但只限「同指標、同 recipe、同參數形狀」。

| 情況 | 規則數 |
|---|---|
| 更多租戶宣告同一種告警 | 不變 |
| 有人宣告新的一種（例如不同指標） | 增加一組 |

- **估容量時**：看全平台有幾種不同的自訂告警，不是有幾個租戶。
- **上限**：每個租戶最多 20 列閾值（`slo_burn_rate` 一條算兩列）。全平台的規則總數目前沒有上限。
- **只替有宣告的租戶記錄資料**：其他租戶就算送出同一個指標，也不會多出序列。

設計理由見 [ADR-105](adr/105-custom-alert-engine.md)。

### 1.3 載入設定要多久

<!-- CONFIG_LOAD_BENCH_START -->

| 1,000 個租戶 | 時間 | 什麼時候發生 |
|---|---:|---|
| 載入整個設定目錄 | 112–170 ms | Pod 啟動時一次 |
| 輪詢一次，設定沒變 | 2.3–4.2 ms | 每次輪詢（預設 30 秒一次） |
| 改一個租戶檔後重新載入 | 13–25 ms | 直接掛載設定目錄時，每次變更 |

2026-12-23 到 2026-12-26 共 4 次夜間 CI 的中位數，取最低到最高。CI 每晚分到的機器不同，所以是範圍。

<!-- CONFIG_LOAD_BENCH_END -->

用 chart 部署時，設定變更會滾動重啟 Pod（[ADR-207](adr/207-configuration-split-into-immutable-configmaps.md)），不會遇到第三列。

---

## 2. 速度：告警多久會到？

```mermaid
flowchart LR
    A["指標超過閾值"] --> B["Prometheus 抓取<br/>抓取間隔"]
    B --> C["規則評估<br/>評估間隔"]
    C --> D["持續超過才觸發<br/>規則的 for"]
    D --> E["Alertmanager 合併通知<br/>group_wait"]
    E --> F["收到通知"]
```

正式環境的時間，大約是圖上這四段等待的總和。各告警的 `for` 見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)。

平台本身要花多少時間，用下面的量測看。測試把等待調到很短：輪詢設定、抓取與評估都是 5 秒，沒有 `for`，`group_wait` 是 0 秒。

<!-- E2E_LATENCY_BENCH_START -->

| 從事情發生到收到通知 | 一半的情況 | 95% 的情況 | 99% 的情況 |
|---|---:|---:|---:|
| 1,000 租戶：改了設定，告警觸發 | 4.7 s | 5.0 s | 5.0 s |
| 5,000 租戶：改了設定，告警觸發 | 4.7 s | 5.0 s | 5.0 s |
| 1,000 租戶：指標恢復，告警解除 | 4.7 s | 5.0 s | 5.0 s |
| 5,000 租戶：指標恢復，告警解除 | 4.8 s | 5.4 s | 5.8 s |

2026-12-27 在 GitHub Actions 各量 30 輪（[1,000](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/52074696594)、[5,000](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/52074698243)）。

<!-- E2E_LATENCY_BENCH_END -->

- **租戶數是 5 倍，告警觸發的時間幾乎不變**：時間大多花在等 5 秒的間隔。
- **沒有涵蓋的部分**：測試只載入一條規則，也不含通知服務（Slack、PagerDuty 等）自己的延遲。規則多時的評估時間看 [§1.1](#11-平台規則規則數固定評估時間隨租戶數增加)。
- **要把延遲寫進合約**：先用你自己的設定重量，做法見 [Benchmark Playbook](internal/benchmark-playbook.md#端到端告警延遲)。

這是告警路徑的規模。tenant-api 寫入設定另有支援規模，見 [CLI 參考](cli-reference.md)的「支援規模」。

---

## 3. 容量：怎麼 sizing？

**Prometheus 記憶體與 CPU**：以 [§1.1 的實測表](#11-平台規則規則數固定評估時間隨租戶數增加)為起點。用量主要取決於租戶 exporter 送出的序列數，接上真實 exporter 後，用自己的 `prometheus_tsdb_head_series` 校準。CPU 要以全部停機時的用量估，會比平時高。

**threshold-exporter**：每個租戶送出的 `user_threshold` 序列數約等於它生效的閾值數；用 `count by(tenant) (user_threshold)` 查實際值。

記憶體與 CPU 要給多少，見 [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.md#要給多少記憶體與-cpu)。

### Alertmanager 記憶體

平常用得很少，要照「所有租戶的資料庫同時停機」估。上限不夠時，Alertmanager 會在停機當下被終止並反覆重啟：通知會晚到，已經送過的會再送，本來該被抑制的 warning 也會送出去。

| 租戶數 | 平常 | 全部停機的峰值 | 建議的 `resources.limits.memory` |
|---:|---:|---:|---|
| 250 | 25 MiB | 104 MiB | 256Mi（參考部署的預設） |
| 500 | 41 MiB | 183 MiB | 256Mi（參考部署的預設） |
| 1,000 | 64 MiB | 364 MiB | 512Mi |
| 2,500 | 129 MiB | 886 MiB | 1.5Gi |

- **開啟 `--auto-gomemlimit`**（Alertmanager 0.35 起）：用量到上限的 90% 時會加緊回收記憶體。參考部署已經開啟。單獨開它不夠：500 租戶給 128Mi，開了之後 3 次仍有 1 次被終止（沒開則是 3 次都被終止）。
- **通知管道較多時要再往上加**：測試裡每個租戶只有一個 webhook，同時有 9 則告警。webhook 連不上時峰值也會升高，500 租戶是 215 MiB。
- **CPU**：200m 在每個規模都送得完；2,500 租戶給 500m，最後一則通知早約 10 秒送到。

2027-01-01 用 Alertmanager 0.35.1 實測，資料是合成的；峰值取至少 3 次裡最高的。500 租戶以上的建議值都實際跑過：沒有被終止，通知全部送達，沒有重送。

---

## 4. 穩定：長時間會洩漏記憶體嗎？

沒有發現洩漏。2026-05 以 1,000 個租戶連續測 60 分鐘，每 15 秒改一次設定，存活的物件數與 goroutine 數都沒有增加。

**向作業系統取得的記憶體會慢慢上升，這是正常的**：Go 會暫時留著用過的記憶體，不立刻歸還。測試中讓 Go 更積極地回收，上升就幾乎消失。

數據與可以調的設定見 [Benchmark Playbook](internal/benchmark-playbook.md#memory-characteristics-under-reload-pressure-459)。

---

## 5. 這些數字怎麼來的

| 數字 | 怎麼量 | 結果存在 |
|---|---|---|
| 規則評估、Prometheus CPU 與記憶體（§1.1） | `make bench-rule-scale` 啟動真正的 Prometheus 與 threshold-exporter | [`rule-scale-bench.json`](assets/rule-scale-bench.json) |
| 載入設定的時間（§1.3） | 每晚在 CI 上跑的 Go benchmark | [`latency-bench.json`](assets/latency-bench.json) |
| 告警多久會到（§2） | 在 CI 上跑完整鏈路，到收到 webhook 為止 | [`latency-bench.json`](assets/latency-bench.json) |
| Alertmanager 記憶體（§3） | 在有記憶體上限的容器裡跑真正的 Alertmanager，一次送進全部停機的告警 | 本頁 §3 |
| 記憶體洩漏（§4） | `make soak-readiness` | [Benchmark Playbook](internal/benchmark-playbook.md#memory-characteristics-under-reload-pressure-459) |

- **不要跨機器比較時間**：同一份程式在不同機器上可以差很多，§1.3 的範圍就是例子。
- **怎麼防止變慢**：修改 threshold-exporter 程式的 PR，會在同一台機器上和修改前的版本比。明顯變慢時會在 PR 上留言並貼標籤，不會擋下合併。
- **看自己環境的數字**：exporter 提供掃描與重新載入的指標，見[exporter 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/README.md#監看-exporter)。

重跑步驟與量測上的注意事項見 [Benchmark Playbook](internal/benchmark-playbook.md)。
