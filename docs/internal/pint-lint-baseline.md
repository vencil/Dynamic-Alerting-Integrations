---
title: "Pint Lint Baseline — Prometheus rule static-analysis"
tags: [internal, lint, prometheus, rule-packs, ci]
audience: [platform-engineers, sre, contributors]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
status: active
domain: observability
created_at: 2026-06-15
updated_at: 2026-12-25
---

# Pint Lint Baseline — 告警規則的靜態檢查

改 rule pack 或告警規則，被 CI 的 `Lint Rule Packs` 擋下 pint 發現時看這裡。

**它抓什麼**：最重要的是 `alerts/template`。告警的 expr 在聚合時把某個 label 丟掉，template 卻還用到它，這個告警就會**永遠不觸發，而且沒有任何錯誤訊息**。

**本地跑**：`python3 scripts/tools/lint/check_pint.py --ci`

設定、掃描範圍與每條豁免的理由都寫在 repo 根目錄的 [`.pint.hcl`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.pint.hcl)，版號在 `toolchain/pint.env`。本頁只寫處理方式。

## 嚴重度與處置

| pint 嚴重度 | 處置 |
|---|---|
| Bug、Fatal（含規則檔語法錯誤） | 擋 PR |
| Warning、Information | 只印出來 |

## 被擋了怎麼辦

1. **先當成真的**：確認 template 用到的 label 在 expr 的 `by (...)` 裡還留著。
2. **確定是刻意的**：在 `.pint.hcl` 擴充 `match` 的規則名稱，或在該條規則加 `# pint disable alerts/template` 並寫理由。目前豁免的是名稱以 `ExporterAbsent` 結尾的告警：它們刻意丟掉 `tenant`，但 repo 規定每條規則都要帶這個 label。
3. ⛔ **不要關掉整個檢查**。

**結束碼 2** 表示 pint 沒跑成，不是規則有問題，見 [引擎缺席或沒跑成](iac-lint-baseline.md#引擎缺席或沒跑成一律-rc-2)。

## 改設定時要注意

- **新增掃描目錄要改兩處**：`.pint.hcl` 的 `parser.include` 與 `check_pint.py` 的 `_PINT_ARGS`。只改前者，pint 不會去讀，而且照樣是綠的。
- **不要加入 `configmap-rules-*.yaml`**：那是由 rule pack 生成的副本，同一個發現會報兩次。
- **規則條數有下限**（`check_pint.py` 的 `_MIN_PINT_ENTRIES`）：少讀到規則時 pint 照樣回 0，靠它發現。每次升 pint 版本都要重量；大量刪規則時也要改，做法在該處註解。

## 刻意不檢查的

| 檢查 | 原因 |
|---|---|
| `alerts/comparison` | 會把 `absent()` 類告警誤判成「永遠觸發」 |
| `promql/impossible` | 會把刻意的 `or vector(0)` 誤判成無用程式碼 |
| `rule/dependency` | 會誤判刻意分開的 recording 與 alerting 群組 |
| `alerts/annotation` | 驗不了 runbook 連結指到的檔案存在；改由 `tests/ops/test_generate_routes_orchestration.py` 檢查 |

前三項是全域關閉，代價是新規則真的犯這些錯（漏寫比較運算子、label 條件互斥）也抓不到。若實際漏掉過，改成只對特定規則名稱關閉，或在用到 `or vector(0)` 的那幾行加 `# pint disable promql/impossible`。
