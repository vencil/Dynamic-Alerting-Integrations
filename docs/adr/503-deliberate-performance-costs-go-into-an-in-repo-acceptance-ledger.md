---
title: "ADR-503: 刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測"
tags: [adr, benchmark, ci, perf-regression]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-503
tracking_kind: adr
status: accepted
domain: dx
created_at: 2026-10-31
updated_at: 2026-12-25
---

# ADR-503: 刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測

> **Language / 語言：** **中文 (Current)** | [English](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.en.md)

## 狀態

**Accepted**（2026-10-31）

## 決策摘要

**刻意付出的效能成本，在引入它的同一個 PR 裡，寫進 `.github/bench-accepted.toml`。兩道效能閘門（PR 上與合併後，見〈背景〉）只採用「這次變更新增的紀錄」，並拿實測值核對紀錄宣告的上限。**

## 背景

bench 閘門有兩道，共用同一套判定，都只在變更碰到 threshold-exporter 的非測試 Go 程式碼、Go 模組檔或量測工具本身時才跑：

- **PR 上**：PR head 對 merge-base。只提供資訊，不擋 merge；draft PR 不跑。
- **合併後**：main 上這次 push 的最後一個 commit 對它的上一個 commit。退化就開一張票，只有同一個 commit 重跑後不再判為退化時才自動關。

有些退化是刻意的：為了正確性多做一次解碼、結構多一個欄位。若取捨只寫在 PR 留言，合併後那道閘門讀不到，會再開一張票；真正的取捨重跑幾次都不會消失，票就要有人看過再手動關。

## 決策

`.github/bench-accepted.toml` 的一筆紀錄寫四件事：哪幾支 benchmark（完整名稱，不接受正則）、哪個指標（`sec/op`、`B/op` 或 `allocs/op`）、允許的上限（百分比）、一句理由。選填的 `issue` 放退化票的號碼，事後補宣告時用。現行帳本裡的一筆（理由說的是：寫入檢查做的合併現在也包含內建層，多了 11 個鍵）：

```toml {.quote src=".github/bench-accepted.toml"}
[[accepted]]
benches = ["BenchmarkMergeParsedPlatform_1000_Cached"]
metric = "allocs/op"
max_delta_pct = 8
reason = "寫入檢查的合併也墊內建層（#3832），多 11 個鍵；根層讀不讀得了改用已快取的解碼，不再每次重解"
```

閘門用 benchstat（Go 的 benchmark 比對工具）標出退化的列：統計上顯著，而且至少 +5%。每一列再照下表判定：

| 這次新增的紀錄 | 判定 | 閘門怎麼做 |
|---|---|---|
| 沒有吻合的紀錄 | 退化 | PR 上留言並貼 `perf-regression` label；合併後開票 |
| 名稱與指標吻合，實測 ≤ 上限 | 已接受 | 不貼 label、不開票，只在執行摘要列出 |
| 名稱與指標吻合，實測 > 上限 | 退化 | 同第一列，並寫出宣告的上限與實測值 |

- 名稱與指標都要對上：宣告 `allocs/op` 的紀錄，蓋不住同一支 benchmark 的 `B/op` 退化。吻合多筆時採最寬的上限。
- 扣掉已接受的列之後只剩 `sec/op` 時，閘門會再獨立量一輪，兩輪都標到的才算退化。
- 執行環境不穩、這次量測不可信時，結果是「無法判定」，不留言也不開票，要重跑。

### 範例

上面那筆紀錄由這次變更新增，benchstat 只標出一列（以下數字是示意）。實測 +6.50%，在上限 +8% 內，`bench_verdict.py verdict` 輸出（節錄）：

```text
regression_basis=accepted
regression=false
accepted<<__ACCEOF__
MergeParsedPlatform_1000_Cached-4   8.000k ± 0%   8.520k ± 0%  +6.50% (p=0.002 n=6)  [declared ≤ +8%: 寫入檢查的合併也墊內建層（#3832），多 11 個鍵；根層讀不讀得了改用已快取的解碼，不再每次重解]
__ACCEOF__
```

同一筆紀錄，實測若是 +9.20%（節錄）：

```text
regression_basis=deterministic
regression=true
over_bound<<__OVEREOF__
MergeParsedPlatform_1000_Cached-4   8.000k ± 0%   8.736k ± 0%  +9.20% (p=0.002 n=6)  [declared ≤ +8% in .github/bench-accepted.toml]
__OVEREOF__
```

### 「這次新增的紀錄」怎麼算

取比較範圍兩端 commit 上的帳本，留下「頭端有、基端沒有」的紀錄。

| 閘門 | 基端 | 頭端 |
|---|---|---|
| PR 上 | merge-base（PR 從 main 分出去的那個 commit） | PR head |
| 合併後，單一 commit 的 push | 上一個 commit | 這個 commit |
| 合併後，一次 push 多個 commit | push 之前的 main | push 之後的 main |

兩筆紀錄的 benchmark 集合、指標、上限都相同，就是同一筆。所以調整格式、改寫理由或補上 `issue`，不會讓舊紀錄重新生效；放寬上限、改指標或增減 benchmark 則是新的接受，要重新 review。

檔案裡不寫 commit SHA，紀錄屬於哪個 commit 由 git 決定，squash 之後照樣成立。revert 引入成本的 PR 時，紀錄跟著程式碼一起移除。

### 誰能接受、怎麼守住帳本

- **接受就是合併帶有這筆紀錄的 PR。** 帳本檔在 CODEOWNERS 指定了 owner，改動它會請 owner review；分支保護沒有要求核准，所以這是請求，不是機械擋下。
- **壞掉的帳本讓判定步驟失敗。** 不是合法 TOML、有未知欄位、缺必填欄位或型別不對時，結束碼是 2，不會當成沒有紀錄，也不會當成全部接受。
- **名稱必須對得到程式碼。** 每個 benchmark 名稱要在 threshold-exporter 的測試裡剛好定義一處，否則 CI 的 Python 測試轉紅。改名或移除 benchmark 後留下的紀錄因此會被發現；同名兩處也不行，因為閘門比對時只看名稱。
- **從 0 開始的增加蓋不住。** 本來不配置記憶體、現在配置，算不出百分比，判定視為無上限的增加，任何上限都不適用。

## 後果與已知限制

- **作者要估上限。** `B/op` 與 `allocs/op` 在同一份輸入下幾乎不變，照 PR 上量到的數字抓一點餘裕即可；`sec/op` 有噪音，要寬一些。PR 與合併後的比較基準可能不同，開票的是後者，所以上限要能涵蓋兩者。
- **事後補宣告要人工關票。** 在後續的 PR 新增紀錄（可填 `issue`），合併後在票上附紀錄連結並關票。
- **一次 push 多個 commit 時，只量最後一個。** 整次 push 新增的紀錄都算數，但中間 commit 的退化沒有被量到。
- **sub-benchmark（`b.Run` 產生的 `BenchmarkX/case`）無法宣告。** threshold-exporter 目前沒有這種 benchmark，出現時要擴充名稱規則。
- **每次都低於 5%、累積起來很大的漂移，沒有逐夜的自動偵測。** 夜跑的配對判定只寫執行摘要，不開票也不讀帳本。平台發版後的比對（`bench-gate-release.yaml`，對前一個平台版本，|Δ| ≥ 10% 且 p < 0.05）會報告這類退化，但不擋發版。

## 尚未決定

| 項目 | 什麼時候決定 |
|---|---|
| **`B/op`、`allocs/op` 的累積預算**：比較 main 與固定的參考版本，抓每次都低於門檻的累積漂移 | 夜跑已在輸出的 `deterministic` 欄位記錄兩側中位數與比值，只記錄、不判定。累積至少四週、量出真實的夜間噪音後再定。設計要避開一個問題：若預期值用「上限的連乘」，接受過的上限會變成之後的退化可以花用的額度 |
| **PR 上對沒宣告的 `B/op`、`allocs/op` 退化改為擋 merge** | 帳本上線滿四週，且期間每次被標的這類退化都能用帳本解掉時，由 owner 決定 |
| **換參考版本時帳本怎麼處理** | 與累積預算一起決定。預算若要開票，必須守住 [ADR-502](502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) 的要求：換參考版本不得關閉尚未結案的效能票 |
| **`sec/op` 分成高低兩群的 benchmark 要不要獨立一類**：`BenchmarkIncrementalLoad_1000_OneFileChanged` 同一天的比值量到 +3.98% 與 +30.38%（[#1497](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1497)），兩輪剛好都落在高的一群時，閘門會標出不存在的退化 | 任一道閘門只憑 `sec/op` 標出它、第二輪也標到時（輸出為 `regression_basis=timing-replicated`），依那兩輪的數字決定獨立一類，或把它的 `sec/op` 寫進帳本 |

## 考慮過的替代方案

| 做法 | 沒採用的原因 |
|---|---|
| issue 上的 label | 不進版控、不能綁上限、revert 時不會跟著消失 |
| commit 訊息的 trailer（例如 `Perf-Accepted:`） | squash 訊息在 merge 當下才寫，review 時看不到；多筆紀錄不好寫 |
| 外部服務的「一鍵確認」 | 紀錄不在 repo 裡，無法隨程式碼審查與 revert |
| 接受之後自動把基準重設為新值 | 等於靜默吸收：之後再退化一次，看起來像沒事 |
| 只寫 benchmark 名稱，不寫上限 | 更大的退化會被整個蓋掉 |
| 用正則指定 benchmark | 可能蓋到沒打算接受的 benchmark；改名時也不會被發現 |

## 相關

- 帳本：`.github/bench-accepted.toml`（檔頭有欄位說明）
- 判定：`scripts/tools/dx/bench_verdict.py`；量測與呼叫：`scripts/bench/bench_gate_compare.sh`
- 兩道閘門：`.github/workflows/bench-gate-pr.yaml`、`.github/workflows/bench-attrib-main.yaml`
- 測試與帳本檢查：`tests/dx/test_bench_verdict.py`
- [ADR-502](502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md)：夜跑成對交錯量測
