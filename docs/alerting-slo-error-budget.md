---
title: "告警門檻與錯誤預算"
description: "用 SLO 決定告警該設多嚴，以及怎麼用 slo_burn_rate 設定"
tags: [best-practices, alerting, sre, slo]
audience: [sre, domain-expert, tenant]
version: v2.9.0
lang: zh
---
# 告警門檻與錯誤預算

> **Language / 語言：** **中文（當前）** | [English](./alerting-slo-error-budget.en.md)
>
> 給已經知道[該對什麼告警](alerting-design-fundamentals.md)、接下來要決定門檻的團隊。只想要設定範例，直接看[在平台上設定](#在平台上設定)。

憑感覺設門檻，太鬆會漏掉問題，太緊會半夜一直被叫醒。比較好的做法是先決定**可以容許多少錯誤**，再看**錯誤累積得有多快**。

| 名詞 | 意思 | 例子 |
|---|---|---|
| SLI | 好的請求占全部的比例 | 成功的請求 ÷ 全部請求 |
| SLO | SLI 的目標 | 30 天內 99.9% 成功 |
| 錯誤預算 | 目標容許的錯誤量 | 0.1% × 30 天，約 43 分鐘完全中斷 |
| 燃燒率（burn rate） | 預算用掉的速度 | 1 倍代表剛好在 30 天用完 |

## 1. 選指標

- 每個重要的使用流程挑 2～3 個就好。
- 寫清楚什麼算「好」：請求成功、300 毫秒內回應，或資料不超過 10 分鐘舊。
- 分母排除不是你造成的錯誤，例如使用者送錯參數的 4xx。

## 2. 訂目標

- **從實際表現開始**：查過去 28～30 天的 SLI。實際是 99.94%，就先訂 99.9%。
- **不要訂 100%**：那代表不能有任何變更。每多一個 9，成本都會大幅增加，使用者卻很難分辨。
- **跑一兩個月後再調整。**
- 目標高到 99.999% 時，30 天的預算只有 26 秒，告警來不及反應。這種等級要靠漸進部署等設計。

預算用完時要不要暫停發布，請產品、開發、維運**事先**講好。工具只能告訴你剩多少。

## 3. 用燃燒率告警

直接寫「錯誤率超過 0.1% 就告警」會一直響；把時間拉長，又會太晚知道。改看燃燒的速度，並分成兩級：

| | 條件 | 燃燒率（30 天） | 看哪兩段時間 | 怎麼處理 |
|---|---|---|---|---|
| 快速燃燒 | 1 小時用掉 2% 預算 | 14.4 倍 | 1 小時與 5 分鐘 | 馬上處理 |
| 緩慢燃燒 | 6 小時用掉 5% 預算 | 6 倍 | 6 小時與 30 分鐘 | 今天處理 |

- **兩段時間都要超過才響。** 長的確認不是短暫抖動，短的讓問題結束後告警很快停止。
- **倍數跟著預算的天數變。** 倍數 ＝ 用掉的比例 × 預算總時數 ÷ 觀察時數，例如 0.02 × 720 ÷ 1 ＝ 14.4。改成 28 天就是 13.44 與 5.6。
- **流量很低時會誤判。** 5 分鐘只有 2 個請求、錯 1 個，錯誤率就是 50%，所以還要加上錯誤數的下限。

做法來自 [SRE Workbook](https://sre.google/workbook/alerting-on-slos/)。原書把緩慢燃燒也列為要立刻通知，這裡降一級，讓剛開始的團隊比較好適應。

## 在平台上設定

寫一段 `slo_burn_rate` 就會產生上面的兩級告警，不必寫 PromQL：

```yaml
_custom_alerts:
  - recipe: slo_burn_rate
    name: checkout_availability
    metric: checkout_requests_errors_total        # 錯誤的計數
    denominator_metric: checkout_requests_total   # 全部的計數
    objective: "99.9"                             # 目標（百分比，要加引號）
    slo_period: 30d                               # 28d 或 30d，預設 30d
```

快速燃燒的嚴重度是 critical，緩慢燃燒是 warning。之後改 `objective` 只是換數字，不會改變規則。

- **流量低的服務**：`min_events`（預設 10）是 5 分鐘內的錯誤數下限，超過才會響。緩慢燃燒的下限是它的 6 倍，看 30 分鐘。所以每分鐘錯誤一直不到 2 個時，兩級都不會響。這種服務可以調低 `min_events`，並盡量讓所有租戶用同一個值；或用探測增加流量，或把幾個小服務合起來算。
- **只支援成功率。** 延遲與新鮮度的做法見 [recipe 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/recipes/README.md)。
- **只要單純的錯誤比例告警**，用 `ratio` 這個 recipe。
- **資源類的閾值**不需要 SLO，用 [`da-tools threshold-recommend`](cli-reference.md#threshold-recommend) 依歷史資料建議。

延伸閱讀：[Google SRE Book 第 4 章](https://sre.google/sre-book/service-level-objectives/)、[SRE Workbook：訂 SLO](https://sre.google/workbook/implementing-slos/)、iThome 鐵人賽的中文介紹（[上](https://ithelp.ithome.com.tw/articles/10392776)、[下](https://ithelp.ithome.com.tw/articles/10392778)）。
