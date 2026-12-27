---
title: "決策者 / 主管評估指南"
tags: [getting-started, evaluation]
audience: [decision-maker]
version: v2.9.0
lang: zh
---
# 決策者 / 主管評估指南

> **Language / 語言：** **中文 (Current)** | [English](./for-decision-makers.en.md)

> 一頁看懂：解決什麼商業問題、帶來什麼價值、適不適合你、成熟度如何、下一步去哪。技術細節在各角色指南，這裡只給決策資訊。

## 解決什麼商業問題

多租戶監控規模化時，傳統做法是「每個租戶手寫一套告警規則」——100 個租戶 ≈ 數千條規則。後果：

- **人力成本**：平台團隊變成告警瓶頸，每個新告警 / 調整都排隊等人寫 PromQL。
- **風險**：規則一多就漂移，產生噪音或盲區，on-call 疲勞。
- **擴張卡關**：租戶數一上去，規則維護與 Prometheus 資源成本線性爆炸。

## 帶來的價值（每條附證據）

| 面向 | 價值 | 證據 |
|---|---|---|
| **成本** | 一套規則管所有租戶，新增租戶不加規則；同樣的告警，評估比逐租戶複製規則更快 | [性能基準](../benchmarks.md) |
| **速度** | 規則包已涵蓋的指標，新租戶只需一個 YAML 檔，不必寫規則 | [Tenant 指南](for-tenants.md) |
| **去瓶頸** | 租戶自助定義自己的告警（免 PromQL），平台團隊退出日常告警迴路 | [Tenant 指南](for-tenants.md) · [ADR-105](../adr/105-custom-alert-engine.md) |
| **可靠** | 千租戶實證 + readiness soak（無記憶體洩漏）；端到端告警延遲在 1000→5000 租戶近乎持平 | [性能基準](../benchmarks.md) |
| **信任** | 每條交付路徑 cosign keyless 簽 + SBOM，可離線驗（金融 / 政府 / 軍工） | [Migration Toolkit](../migration-toolkit-installation.md) |

> **想估自己的效益**：用[採用效益試算器](../assets/jsx-loader.html?component=roi-calculator)填入租戶數、規則包數與現有工時，當場算出省下的維護工時。結果是模型推估，不是客戶實測。

## 這適合誰

- **適合**：多租戶（資料庫 / 服務）監控、想要 GitOps 全程可追蹤、想讓租戶自助又不失控、跨團隊或跨叢集規模化。
- **不適合**：單租戶或極小規模（規則少時 O(M) 優勢不明顯）、不在 Prometheus 生態。

## 成熟度與信任

- **生產就緒**：規則引擎、租戶自助告警、GitOps 寫入平面 —— 千租戶實證、CI 多道閘門、supply-chain provenance。
- **可部署但非 GA**：Tenant Federation（跨叢集）為可部署基礎，部分能力（如讀寫高可用）仍在路線圖。
- **開放治理**：每個架構取捨都有 ADR 記錄理由與否決的替代方案；版本歷程見 [CHANGELOG](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/CHANGELOG.md)。

## 下一步

1. 快速判斷適配 → [決策矩陣](decision-matrix.md)
2. 看實證數字 → [性能基準](../benchmarks.md)
3. 在筆電上試跑（只需 Docker，免 Kubernetes）→ [在本機試用](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)
4. 交給技術團隊評估 → [Platform Engineer 入門](for-platform-engineers.md)
