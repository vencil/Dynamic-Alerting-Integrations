---
title: "VictoriaMetrics 後端相容性：怎麼驗、怎麼升版"
tags: [internal, victoriametrics, testing, rule-packs]
audience: [maintainers, contributors]
version: v2.9.0
lang: zh
---

# VictoriaMetrics 後端相容性：怎麼驗、怎麼升版

出貨的規則在 VictoriaMetrics（VM）上要跟在 Prometheus 上算出一樣的結果。這頁說明哪些測試在守這件事、升 VM 版本時要做什麼、哪些情況測不到。決策背景見 [ADR-106](../adr/106-alerting-plane-self-liveness.md)。

| 我要 | 跳到 |
|---|---|
| 升 VM 版本 | [升版程序](#版本-pin-單一-ssot) |
| 在本機跑對照測試 | [本機跑](#本機跑-anchor) |
| 知道測試亮綠時**沒有**保證什麼 | [誠實 scope](#誠實-scope覆蓋邊界) |
| 多測一種寫法 | [加覆蓋](#加覆蓋) |

## 三支測試各守什麼

三支都用同一份 promtool 測試資料當 Prometheus 的標準答案。

| 測試（`tests/rulepacks/`） | 何時跑 | 守什麼 |
|---|---|---|
| `test_vm_alert_parity.py` | 每支 PR | 全部測試資料過 `vmalert-tool unittest`，即正式環境 vmalert 用的引擎。含 `for:` 與告警文字範本。未登記在 `vm_deviation_catalog.yaml` 的差異會失敗 |
| `test_vm_backend_parity.py`（anchor） | 改 VM 釘版時（CI 的 `VM Anchor Gate`） | 上一支用的記憶體引擎，跟真的 vmsingle 算出一樣的結果。這是引擎版本的性質，所以只在改版時重驗 |
| `test_vm_replay_staleness.py` | 每晚 | 資料中斷多久，VM 才判定「資料不見了」。執行中的 vmalert 用預設的 5 分鐘 step，和 Prometheus 一致；重播用 30 秒 step，會早很多，所以只記錄差多少。給使用者的說法見 [VM 整合](../integration/victoriametrics-integration.md) |

## 誠實 scope（覆蓋邊界）

測試亮綠**不代表**：

- **運營／資源等價**：測試只比對算出來的結果。一條正確但昂貴的規則（例如多維度 many-to-many join），在真的 vmsingle 上可能撞到 `-search.maxQueryDuration` 或 `-search.maxMemoryPerQuery` 而失敗，也就是該叫的告警沒叫。這要靠 pint 的查詢成本檢查、VM 的資源上限，與切換前的雙跑觀察。
- **`predict_linear` 跨資料中斷的外插**：還沒有測試涵蓋。

## 版本 pin 單一 SSOT

VM 的版本與雜湊只寫在 `toolchain/victoriametrics.env`。升版只改這個檔；要改哪些欄位、雜湊去哪裡取，照檔頭的說明。然後：

- PR 上 `VM Anchor Gate` 會起對應版本的 vmsingle 跑 anchor。它目前**不是必要檢查，紅了仍可合併**，所以升版 PR 要自己確認它是綠的。
- 漏改其中一項會怎樣：雜湊不符，下載驗證失敗；image digest 沒換，`test_engine_version_matches_pin` 失敗。

promtool 的釘版在 `toolchain/promtool.env`。它的版本會改變答案：Prometheus 3.0 起，剛好落在時間窗下界的樣本不再計入。已存在的 dev container 不會自動換版，要手動跑一次：

```bash
bash .devcontainer/install-tools.sh promtool
```

## 本機跑 anchor

```bash
(. toolchain/victoriametrics.env && docker run -d -p 8428:8428 \
  "victoriametrics/victoria-metrics:v$VICTORIAMETRICS_VERSION@$VICTORIAMETRICS_VMSINGLE_DIGEST" \
  -retentionPeriod=100y)
VM_PARITY_REQUIRE=1 VM_PARITY_ENDPOINT=http://localhost:8428 \
  pytest tests/rulepacks/test_vm_backend_parity.py
```

dev container 裡可以直接用 `/tmp/vm/victoria-metrics-prod`，不必起 docker。

| 坑 | 為什麼 |
|---|---|
| 一定要帶 `-retentionPeriod=100y` | 測試用固定的 2023 年時間。預設只保留 1 個月，樣本會被**靜默丟掉**：匯入回 204，卻查不到 |
| 要驗證時一定要設 `VM_PARITY_REQUIRE=1` | 沒設的話，連不上 VM 就跳過，看起來像通過 |
| 改測試時保留每個案例獨立的時間窗 | 案例共用同一台 VM，時間窗重疊會互相污染 |

## 加覆蓋

在 `test_vm_backend_parity.py` 的 `_CASES`（告警）或 `_EXPR_CASES`（數值）加一行。挑兩個引擎最可能算不一樣的寫法，不必求全。

anchor 比對標籤時，會先扣掉規則寫死的靜態標籤（例如 `severity`）。新案例的靜態標籤若也由 expr 產出，或是範本標籤卻不在 expr 的輸出裡，要一併調整比對邏輯。

## 為什麼不用現成的相容性測試工具

`prometheus/compliance` 的 `promql-compliance-tester` 跑的是固定題庫，不能放我們自己編譯出來的規則；它還要兩個連線中的端點並灌至少一小時資料。我們的風險在編譯出來的寫法，不在標準 PromQL，所以自己寫了薄薄一層，沿用既有的測試資料。
