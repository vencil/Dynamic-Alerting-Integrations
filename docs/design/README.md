---
title: "設計深潛導覽 — 架構 spoke 文件"
tags: [design, architecture, navigation]
audience: [platform-engineer, devops]
version: v2.9.0
lang: zh
---

# 設計深潛導覽

> **Language / 語言：** **中文（當前）** | [English](./README.en.md)

本目錄是 [架構與設計](../architecture-and-design.md)（hub）的**深潛 spoke 文件**。每份聚焦單一設計面向，適合已掌握整體概念、想深入某一塊的讀者。

> **建議讀法：** 先讀 [架構與設計](../architecture-and-design.md) 取得全景，再依興趣深潛以下任一 spoke。想看「**為什麼**這樣設計」的決策脈絡，去 [ADR 索引](../adr/README.md)。

## Spoke 文件

| 文件 | 聚焦 | 何時來這裡 |
|------|------|-----------|
| [Config-Driven 架構設計](config-driven.md) | 三態配置、動態路由、Tenant API、SHA-256 熱重載 | 想了解「YAML 如何驅動全鏈路」 |
| [conf.d 讀寫規格](conf-d-reading-and-writing.md) | 解析結果 JSON、讀不了的寫法、寫入驗證流程、錯誤碼與上限 | 要改讀寫 conf.d 的程式，或查 tenant-api 為什麼拒收一筆寫入 |
| [conf.d 切片規格](conf-d-configmap-shards.md) | 切片的切法、路徑編碼、權限、舊切片回收與告警處理 | 要改切片或解碼的程式、處理 `ConfigShardsNotOwned`，或手動清理切片 |
| [共用資料庫分區移轉規格](shared-database-partitions.md) | `_partition_owners` 的欄位與錯誤條件、`db_name` 取值、join 運算式、四條告警何時響 | 要宣告共用資料庫的 tablespace 歸屬，或處理 `PartitionOwner*` 告警 |
| [自訂告警規格](custom-alerts.md) | 租戶的 `_custom_alerts` 怎麼宣告、寫入與驗證，各 recipe 的條件、門檻與可用的值，相關告警何時觸發 | 要寫或除錯自訂告警，或改 recipe 的程式 |
| [租戶日誌隔離與投影規格](tenant-log-isolation.md) | 稽核列怎麼進租戶分區、gateway 擋下哪些日誌查詢、AccountID 怎麼配發與還原：判準、欄位、預設值與範例 | 要維運或改動租戶日誌查詢、日誌投影或 AccountID 配發 |
| [租戶指標聯邦規格](tenant-metrics-federation.md) | 租戶把自己的指標拉回自家系統時，token、白名單收錄、gateway、proxy 與稽核的欄位、數值、判定表與告警門檻 | 要維運或改動 federation 的 gateway、proxy、token 或白名單 |
| [多叢集同租戶規格](multi-cluster-tenants.md) | 同一個租戶跑在多個叢集時，叢集身分、規則寫法、存在判定、各告警與 recipe 的逐叢集語意，以及已知的誤報與漏報 | 租戶跑在多個叢集，或要寫、改以租戶 exporter 序列為輸入的規則 |
| [conf.d 繼承與合併規格](conf-d-inheritance.md) | `null` 與 `"disable"` 在各層的結果、主要頂層鍵由誰讀、雙雜湊怎麼算、路由設定的限制、內建層的寫法與版本落差 | 要寫或除錯 `_defaults.yaml` 的繼承，或改合併與雜湊的程式 |
| [高可用性 (HA) 設計](high-availability.md) | 副本、PodDisruptionBudget、防雙倍計算 | 規劃生產級 HA 部署 |
| [Rule Packs 與 Projected Volume 架構](rule-packs.md) | 規則包獨立部署、零 PR 衝突、按需評估 | 想了解各 Rule Pack 如何隔離交付 |
| [告警涵蓋範圍與覆蓋率基準](alert-coverage.md) | 監控範圍、委派給 kube-prometheus 的部分、各技術的失效模式與缺口 | 想知道哪些故障會響、哪些還不會 |
| [未來擴展路線](roadmap-future.md) | K8s Operator、Design System、Auto-Discovery | 想了解中長期演進方向 |

## 下一步

- 想看決策理由（trade-off / 替代方案）？→ [ADR 索引](../adr/README.md)
- 想動手部署？→ [整合指南](../integration/README.md) · [Platform Engineer 快速入門](../getting-started/for-platform-engineers.md)
- 想看實測數據？→ [性能基準](../benchmarks.md)
