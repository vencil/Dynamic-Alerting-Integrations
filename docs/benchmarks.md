---
title: "性能基準 (Performance Benchmarks)"
tags: [performance, benchmarks]
audience: [platform-engineer, sre, decision-maker]
version: v2.9.0
lang: zh
---
# 性能基準 (Performance Benchmarks)

> **Language / 語言：** | **中文（當前）** | [English](./benchmarks.en.md)

> **受眾**：Platform Engineer / SRE（主）、企業決策者、Domain Expert（DBA/Infra）、租戶技術窗口
>
> **相關文件**：[架構與設計](architecture-and-design.md) · 量測細節與踩坑 [Benchmark Playbook](internal/benchmark-playbook.md)

**如何讀**（讀者隨時可切換，且常多人同看一份）：

| 你是… | 先看 | 想深入再看 |
|---|---|---|
| 企業決策者 | TL;DR、[§3 容量](#3-容量怎麼-sizing) | [§5 可信度](#5-量測方法與可信度) |
| 租戶技術窗口 | TL;DR、[§1.2 自訂告警成本](#12-租戶自訂告警的成本另一條曲線) | [§2 速度](#2-速度告警多久-fire) |
| Platform / SRE | 全部 | — |
| Domain Expert（DBA/Infra） | [§1 規模](#1-規模能撐多少租戶)、[§5 方法](#5-量測方法與可信度) | [§4 穩定](#4-穩定長時間會-leak-嗎) |

> **多人同看**：先共享 **TL;DR + §1 規模 + §2 速度**（人人都懂的結論），再各自下鑽到自己關心的段落。本文件由淺入深排序——讀到語氣變「平台深入」處，非平台讀者即可停。

---

## TL;DR — 你需要的數字

| 你的問題 | 答案 | 出處 |
|---|---|:-:|
| **1000 個租戶能跑嗎？** | ✅ 冷啟動 **112 ms**、穩態 reload **1.3 ms** | [§1](#1-規模能撐多少租戶) |
| **規則評估會隨租戶數變慢嗎？** | 規則數不變，評估時間隨租戶數增加；同樣的告警，比逐租戶複製規則快得多 | [§1](#1-規模能撐多少租戶) |
| **告警多久 fire？** | 抓取間隔＋評估間隔＋規則的 `for`＋Alertmanager 的 `group_wait`；租戶數幾乎不影響 | [§2](#2-速度告警多久-fire) |
| **記憶體怎麼估？** | 先看實測表格，再依你的序列數校準 | [§3](#3-容量怎麼-sizing) |
| **長時間 reload 會 leak 嗎？** | ✅ 無 goroutine / 物件洩漏（60 分鐘 sustained 壓力驗證） | [§4](#4-穩定長時間會-leak-嗎) |

這些是**現行（v2.9.0）有效基線**：核心 scale 與 soak 已在本版同機重驗無回歸；端到端基線於前版建立。規則評估與記憶體的量測日期與條件寫在各自的表格下方。每個 PR 會自動比對 exporter 的效能（見 [§5](#5-量測方法與可信度)）。

---

## 1. 規模：能撐多少租戶？

### 1.1 平台規則：規則數固定，評估時間隨租戶數增加

**逐租戶的做法**：每個租戶一份規則，租戶數乘以規則數就是總規則數。

**本平台**：用向量匹配（`group_left`）讓 **1 條規則涵蓋所有租戶**。新增租戶不會新增規則；一次評估要處理的租戶資料變多，所以評估時間仍會增加；同樣的告警，比逐租戶複製規則快得多。

<!-- RULE_SCALE_BENCH_START -->

| 情境 | 規則數 | 評估時間 | 最慢群組 | Prometheus 記憶體 |
|---|---:|---:|---:|---:|
| 2 租戶 | 533 | 56 ms | 5 ms | 126 MiB |
| 100 租戶 | 533 | 202 ms | 39 ms | 214 MiB |
| 500 租戶 | 533 | 800 ms | 168 ms | 522 MiB |
| 1,000 租戶 | 533 | 1,591 ms | 364 ms | 913 MiB |
| 2,500 租戶 | 533 | 6,222 ms | 1,322 ms | 2,108 MiB |
| 500 租戶，資料庫全部停機 | 533 | 2,812 ms | 648 ms | 496 MiB |
| 2,500 租戶，資料庫全部停機 | 533 | 34,084 ms | 6,017 ms | 2,848 MiB |

| 100 租戶，同樣的告警 | 規則數 | 評估時間 | Prometheus 記憶體 |
|---|---:|---:|---:|
| 一套規則共用（本平台） | 113 | 41 ms | 189 MiB |
| 每個租戶複製一套 | 11,300 | 696 ms | 234 MiB |

同樣的告警，共用一套的規則數是逐租戶複製的 1/100，評估快約 17 倍，記憶體少約 19%。

量測條件：2026-12-26，Prometheus 3.17.0，2 顆 CPU（x86_64），評估間隔 15 秒（同參考部署），每個情境跑 3 次取中位數。每個租戶都有 MariaDB、Redis、PostgreSQL 與 Kubernetes 的監控資料，共 291 條序列（只含規則會讀的指標，真實 exporter 通常送得更多）。評估時間是所有規則群組耗時的總和；群組會並行，實際等待時間較短。

<!-- RULE_SCALE_BENCH_END -->

表格由 [`rule-scale-bench.json`](assets/rule-scale-bench.json) 產生，不要手改；重跑用 `make bench-rule-scale`。

- **怎麼看餘裕**：最慢群組的時間要小於評估間隔，否則會漏掉評估。
- **沒用到的規則包可以留著**：沒有對應 exporter 時沒有資料可算，評估幾乎不花時間，不需要挑選規則包。

**冷啟動與穩態 reload**（1000-租戶實測）：

| 路徑 | 100 租戶 | **1000 租戶** | 含意 |
|---|---:|---:|---|
| **冷啟動全量載入** | 3.2 ms | **112 ms**（~112 µs/租戶，線性） | Pod 啟動 / 全量重建一次 |
| **穩態 reload（無變更）** | ~129 µs | **1.30 ms** | reload ticker 每次成本（預設 30 s） |
| **單檔變更 reload** | 628 µs | ~6.3 ms（線性外推） | 客戶 commit 單一 tenant.yaml |
| **目錄掃描雜湊** | 128 µs | 1.30 ms | mtime guard 帶來 4.6× 加速 |

**穩態 reload 比冷啟動便宜 86×**——階層掃描 + 雙雜湊 + mtime guard 三層優化的合併效果。production 預設 reload 間隔 30 s，每次成本 ≈ 間隔的 0.0043%。

> 上表絕對值是在固定參考環境量測的基準；不同量測機的絕對時間會浮動 ~1.5×。本平台用**同機相對比對**驗證版本間無回歸（細節與最近一次比對見 [§5](#5-量測方法與可信度)），而非跨環境硬比絕對值。

### 1.2 租戶自訂告警的成本（另一條曲線）

平台規則的 O(M) 保證是對「平台 authored 的規則」成立。**租戶自訂告警**（v2.9.0 起）走另一條成本路徑，同樣刻意守住規模：

- **新增一種自訂告警 = 1 條跨租戶共用規則**，不是每租戶一條。編譯器把「同指標、同 recipe、同參數形狀」的所有租戶宣告，編成**單一**規則（規則數 = 不同的「告警形狀」數，不乘租戶數）。
- **成本誠實**：這條保證**只對「同指標共用」成立**——不同指標必然產生不同規則，所以規則總數隨**自訂告警的種類**增長、不隨租戶數。由每租戶上限（預設 20 種）封頂，防單一租戶灌爆。
- **給租戶**：你寫 YAML recipe、不碰 PromQL；而且不會因為你新增告警就拖慢整個平台。
- **給 Platform Engineer**：規則總數 = O(告警種類)、非 O(租戶數 × 告警種類)；容量規劃對「自訂告警種類數」估算，每租戶上限 + 全域規則數預算（規劃中）為護欄。
- **錄製序列跟著宣告數走**：每個形狀的指標端錄製規則（`custom:metric:*`，以及 forecast 的 base、`slo_burn_rate` 的各窗比值與壞事件數）只錄**宣告了這個形狀的租戶**，剛好也送出同一指標、但沒宣告的租戶不錄。穩態下錄製序列數 = 宣告租戶數 ×（每個宣告租戶的條數），與送出指標的租戶數無關；例外是 forecast 的 base 的過渡期：租戶停止宣告後，它的 base 還會再錄最多 1 小時（契約的 lookback 下限）。實測：50 個租戶送出指標（每租戶 2 個實例），其中 2 個宣告 `threshold`、raw 模式 `forecast`、`slo_burn_rate` 三個形狀，指標端共錄 **20** 條序列（每個宣告租戶 10 條：`custom:metric` 6、`custom:fcinst` 2、`custom:bad` 2）；若每個送出指標的租戶都錄，會是 500 條。送出指標的租戶增為 100 個時仍是 20 條。

詳 [ADR-105 §向量化編譯](adr/105-custom-alert-engine.md)。

---

## 2. 速度：告警多久 fire？

端到端量測涵蓋完整鏈路：`conf.d/` 寫入 → exporter reload → Prometheus 觸發 → Alertmanager 派送 → webhook 收件。量測在一個多服務容器堆疊上跑、用統計嚴謹的方式聚合（n=30 + bootstrap 95% 信賴區間）。

**1000-租戶基線**（[GHA run](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/24951460457)）：

| 量測 | P50 | P95 | P99 |
|---|---:|---:|---:|
| **告警 fire 延遲** | **4748.5 ms** | **4953.95 ms** | **4977.88 ms** |

**5000-租戶基線**（[GHA run](https://github.com/vencil/Dynamic-Alerting-Integrations/actions/runs/24955478536)）：

| 量測 | P50 | P95 | P99 |
|---|---:|---:|---:|
| **告警 fire 延遲** | **4763.5 ms** | **4971.55 ms** | **4984.07 ms** |

> 這是告警路徑（threshold-exporter）的規模。tenant-api 寫入路徑（產生器容器）有自己的支援規模，見 [CLI 參考](cli-reference.md)「支援規模」。

**租戶數放大 5 倍，延遲幾乎不變**——延遲來自抓取與評估的間隔，不是 exporter 的掃描時間。

> ⚠️ 這是平台自己的延遲，不是正式環境收到通知的時間。量測時抓取與評估間隔都是 5 秒，告警沒有 `for`，Alertmanager 的 `group_wait` 是 0 秒。正式環境要再加上你的間隔設定、該告警的 `for`（各告警的值見 [告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.md)）與 `group_wait`。

> 客戶導入若需 SLA 合約用的延遲數字，可對客戶實際 fixture 形狀重新校準（±30% gate）後再 promote 為合約數字。校準流程見 [Benchmark Playbook](internal/benchmark-playbook.md#端到端告警延遲)。

---

## 3. 容量：怎麼 sizing？

**Prometheus 記憶體**：以 [§1.1 的實測表](#11-平台規則規則數固定評估時間隨租戶數增加)為起點。用量主要取決於租戶 exporter 送出的序列數，接上真實 exporter 後，用自己的 `prometheus_tsdb_head_series` 校準。

**threshold-exporter**：每個租戶送出的 `user_threshold` 序列數約等於它生效的閾值數；用 `count by(tenant) (user_threshold)` 查實際值。

記憶體與 CPU 要給多少，見 [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.md#要給多少記憶體與-cpu)。

---

## 4. 穩定：長時間會 leak 嗎？

**結論先講**：60 分鐘 sustained reload 壓力下**記憶體安全、無洩漏**——goroutine 持平、reference-held 物件持平，RSS 有界且遠低於典型 pod limit。

最近一次（v2.9.0，乾淨量測機、60 分鐘 / 15 s reload、239 次 reload）：RSS 完全持平（**+0.0%**）、`heap_objects` −1.0%、goroutine 持平。

下表是一次更深入的四指標基線（production GC 預設模式）。其 `sys_bytes +12.4%` 與上面 +0.0% 的差異，純粹來自量測機與 GC 壓力的浮動——兩次都判定「有界、無洩漏」；保留這張表是因為它的 `heap_idle` 漲幅正好示範「為什麼 heap_idle 上升不是 leak」：

| 指標 | 起 | 迄 | 漂移 | 判定 |
|---|---:|---:|---:|:-:|
| `go_goroutines`（goroutine 洩漏偵測） | 10 | 9 | −10% | ✅ 無洩漏 |
| `go_memstats_heap_objects`（reference-held 洩漏） | 192,404 | 187,351 | −2.6% | ✅ 無洩漏 |
| `go_memstats_sys_bytes`（RSS proxy） | 35.0 MiB | 39.3 MiB | +12.4% | ✅ 有界（39 MiB ≪ 100–500 MiB pod limit） |
| `go_memstats_heap_idle_bytes` | 11.5 MiB | 17.4 MiB | +52% | ℹ️ Go 運行時特徵（見下） |

**判讀（confidence-first）**：

- ✅ **記憶體安全**：`sys_bytes` 穩定停在 39 MiB，**遠低於** 典型 k8s pod limit（100–500 MiB）。
- ✅ **無洩漏**：`heap_objects` 持平（−2.6%）證實沒有 reference-held 洩漏；goroutine 也維持（10→9）。
- ℹ️ **`heap_idle +52%` 不是 leak**：那是 Go GC 在極端壓力（15 s reload 間隔）下保留 OS pages 的 scavenger 預設策略。平行對照組（積極 GC 模式）同指標僅 **+0.1%**，反證這是 GC pacing 行為而非洩漏。

> **真實場景**：production 的 reload 頻率通常是 hours-to-days（config 變更），不是 15 s。實際成長率預估比此壓力測試慢 **10–100×**，上述 heap_idle 現象在客戶環境**不會發生**。針對 reload 頻率極高的部署，v2.9.0 已提供記憶體釋放 lever（`--free-os-mem-after-reload`，預設關閉，見 [#459](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/459)）。

---

## 5. 量測方法與可信度

**自動化回歸閘門**：每個 PR 都會對 merge-base 自動量測效能，統計上顯著的退化會在 PR 上留言並貼 `perf-regression` 標籤，合併後仍在就開追蹤票；它不擋 merge。

**絕對值的版本溯源**：headline 的絕對值（如冷啟動 112 ms）是在固定**參考環境**量測的歷史基準；同一份 code 在不同量測機上的絕對時間會浮動 ~1.5×。因此版本間「有沒有回歸」**用同機相對比對**判定，而非跨環境硬比絕對值。最近一次（v2.9.0 exporter/loader 重構後）同機比對冷啟動：上一版 code **172 ms** vs 本版 **169 ms**，效能持平、無回歸。

**統計要求**：

| 量測類型 | 設定 |
|---|---|
| Go micro-bench（§1） | `-count=5 -benchtime=3s`，取中位數 |
| 端到端 fire-through（§2） | n=30，bootstrap 95% 信賴區間 |
| 規則評估與記憶體（§1.1、§3） | 每個情境重啟 Prometheus，跑多輪取中位數；次數寫在表格下方 |
| Soak（§4） | 60 分鐘，跳過 30 s warmup，漂移 =（迄 − 起）/ 起 × 100% |

**量測環境**：單節點容器（Intel Core 7 240H、Go 1.26.2 linux/amd64），合成 fixture（每租戶含多個 metric threshold，涵蓋 scheduled override 與 regex dimensional）。端到端用貼近真實的長尾租戶分佈 fixture。

**production 可觀測性 metrics**（觀察 reload 行為）：

- `da_config_scan_duration_seconds`（histogram）
- `da_config_reload_trigger_total{reason}`（counter）
- `da_config_defaults_change_noop_total`（counter，cosmetic edits）
- `da_config_defaults_shadowed_total`（counter，override-shadowed defaults）
- `da_config_blast_radius_tenants_affected{reason,scope,effect}`（histogram）

完整方法論與量測踩坑：[Benchmark Playbook](internal/benchmark-playbook.md)。

---

## 6. 性能沿革（歷史，可選讀）

效能隨版本演進的關鍵節點——評估「平台成熟度」時可參考，日常使用不必細讀：

| 版本 | 關鍵優化 | 量化影響 |
|---|---|---|
| **v2.2.0** | 扁平 `conf.d/` + 逐檔 SHA-256 + mtime guard | 100-租戶冷啟動 **3.2 ms** 基線 |
| **v2.5.0** | 多租戶分群 + Saved Views（API 層，per-tenant 效能不變） | — |
| **v2.7.0** | 階層掃描 + 雙雜湊 + 階層狀態載入（[ADR-200](adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) / [ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md)） | **1000-租戶冷啟動 112 ms；穩態 reload 比冷啟動便宜 86×** |
| **v2.8.0** | 端到端告警觸發量測 + 每-PR 效能回歸閘門 + 60 分鐘 readiness soak | 1000/5000-租戶 SLO 基線；每-PR 統計回歸守門 |
| **v2.9.0** | 自訂告警向量化編譯 + exporter/loader 重構（behavior-preserving） | 核心 scale 無回歸（同機控制確認）；租戶自訂告警 = O(告警種類)、非 O(租戶數) |

**遷移影響**：`conf.d/` schema 向後相容。扁平 layout 直接可用，階層 layout 為 opt-in（在子目錄放 `_defaults.yaml` 即自動啟用）。客戶不需重寫 tenant YAML。

---

## 7. 進一步閱讀

| 內容 | 文件 |
|---|---|
| **完整 micro-bench 數字 / 合成 fixture 產生 / pytest-benchmark** | [Benchmark Playbook §Engineering Reference Benchmarks](internal/benchmark-playbook.md#engineering-reference-benchmarks) |
| **1000-租戶各路徑完整 baseline**（incremental / 掃描雜湊系列） | [Benchmark Playbook §1000 租戶合成基線](internal/benchmark-playbook.md#1000-租戶合成基線) |
| **量測踩坑 & ops**（port-forward 穩定性 / 輸出隔離 / wrapper script） | [Benchmark Playbook §踩坑記錄 Lessons Learned](internal/benchmark-playbook.md#踩坑記錄-lessons-learned) |
| **回歸閘門 CI 機制**（Tier 1 / override label / sharding） | `.github/workflows/bench-gate-pr.yaml` |
| **架構與 ADR 引用** | [架構與設計](architecture-and-design.md) · [ADR-200](adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) · [ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) |

### 本文件數字 ↔ 對應 benchmark（要重跑時用）

| 本文件用語 | 對應 benchmark / 量測來源 |
|---|---|
| 冷啟動全量載入（§1） | `FullDirLoad`（Go micro-bench） |
| 穩態 reload（無變更）（§1） | `IncrementalLoad_NoChange` + mtime guard |
| 單檔變更 reload（§1） | `IncrementalLoad_OneFileChanged` |
| 目錄掃描（§1） | `ScanDirTree_*_Cold`（全讀＋hash＋tenant 宣告 parse）／`ScanDirTree_*_Warm`（mtime fast-path，stat-only） |
| 規則評估與記憶體（§1.1） | `make bench-rule-scale`（結果檔 `docs/assets/rule-scale-bench.json`） |
| 端到端告警 fire（§2） | `make bench-e2e`（5-anchor harness，`bench-e2e-record.yaml`） |
| Soak 漂移（§4） | `run_chaos_soak.py`（雙軌 GOGC=20 / GOGC=100） |
| 自訂告警指標端錄製序列（§1.2） | `tests/dx/test_custom_alerts_promtool.py::test_metric_side_series_grow_with_declarations_not_emitters`（promtool） |
| 回歸閘門 | `bench-gate-pr.yaml`（Tier 1） |
