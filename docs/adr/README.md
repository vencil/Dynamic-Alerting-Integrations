---
title: "架構決策記錄 (ADR)"
tags: [adr, architecture]
audience: [platform-engineers]
version: v2.9.0
lang: zh
---

# 架構決策記錄 (ADR)

> **Language / 語言：** **中文 (Current)** | [English](./README.en.md)

本目錄收錄 Multi-Tenant Dynamic Alerting 平台的架構決策記錄 (Architecture Decision Records)。每份 ADR 記錄特定設計決策的背景、選項評估與長期影響。

## 快速導讀

初次接觸？依你的需求選讀：

- **告警怎麼來、怎麼被擋下**：[103 嚴重度去重與租戶靜默](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)、[106 告警系統怎麼發現自己掛了](./106-alerting-plane-self-liveness.md)、[107 維護期間的告警](./107-alerts-during-planned-maintenance-and-operations.md)
- **租戶想自己加告警、或同一個閾值依版本分開**：[105 自訂告警引擎](./105-custom-alert-engine.md)、[102 版本感知閾值](./102-version-aware-thresholds-via-a-version-label.md)、[110 共用資料庫的分區怎麼歸屬](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)
- **設定檔怎麼組織、改了會影響誰、怎麼送到叢集**：[200 conf.d 目錄分層](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)、[201 預設值逐層繼承](./201-conf-d-defaults-are-inherited-level-by-level.md)、[203 設定只解析一次](./203-conf-d-is-parsed-once.md)、[207 拆成不可變 ConfigMap](./207-configuration-split-into-immutable-configmaps.md)
- **Portal 上的修改寫到哪裡、誰能改**：[301 租戶設定寫回 Git](./301-tenant-api-writes-tenant-config-back-to-git.md)、[300 執行期狀態](./300-runtime-state-lives-in-a-configmap-state-store.md)、[304 只有一個寫者](./304-tenant-api-has-exactly-one-writer.md)、[305 呼叫端身分](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)
- **準備部署：ConfigMap 還是 Operator、單叢集還是多叢集**：[403 Operator 整合路徑](./403-operator-native-integration-path.md)、[401 多叢集部署](./401-multi-cluster-deployment.md)、[402 租戶映射](./402-tenant-mapping-topologies.md)
- **租戶要拿回自己的指標、查自己的日誌**：[404 拉回指標](./404-tenants-pull-their-own-metrics-back.md)、[405 查日誌](./405-tenants-query-their-own-logs-on-the-platform.md)、[406 token 撤銷被撤回怎麼發現](./406-detecting-a-silently-undone-federation-token-revocation.md)
- **改規則包或效能時要過哪些量測**：[109 故障注入驗證](./109-fault-injection-validation-of-alert-rules.md)、[502 夜跑效能監測](./502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md)、[503 接受帳本](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md)
- **改 Portal 樣式**：[500 樣式規則](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)

## ADR 索引

> 自動產生：`scripts/tools/dx/generate_adr_index.py` 從各 ADR 的 frontmatter 與 `## 狀態` 區塊渲染，依主題分組；狀態前的符號由狀態名推導，ADR 裡不必寫。改了 ADR 後跑 `make adr-index`。每份 ADR 的背景、選項與取捨，請直接讀該檔。

## 新增 ADR

```bash
make adr-new TOPIC=<主題> TITLE="<英文標題>" TITLE_ZH="<中文標題>"
```

編號依主題分段，區段與已發出的最大編號記在 [`topics.yaml`](topics.yaml)：`alerting` 100–199（告警規則與通知）、`config` 200–299（設定樹與交付）、`tenant-api` 300–399、`deployment` 400–499（部署、多叢集與租戶聯邦）、`engineering` 500–599（Portal 與工程流程）。`make adr-new` 取該主題的下一號、寫好中英兩份骨架，並更新 ADR 索引、planning index 與 doc-map。編號**不重用**：ADR 刪除或合併後，它的編號也不再發出；`adr-index-check` 會擋兩種情況：`topics.yaml` 的水位比比較基準低，以及某個編號在比較基準上沒有任何 ADR、卻不大於那邊的水位（等於重新發出一個合併或退役過的號碼；100 以下是停用的舊編號，不再新增）。比較基準是分支與 `$LINT_DIFF_BASE`（未設時 `origin/$GITHUB_BASE_REF`，再退回 `origin/main`）的 merge base；分支落後 main 時，main 之後才發出又退役的號碼不在那個 base 上，本機檢查擋不到，要先合入最新的 main。

pre-commit 的 `adr-index-check` 檢查：

- 一個編號只有一份 ADR；
- 檔名是 `<編號>-<英文標題主句的 slug>.md`（主句到第一個後接空白的冒號、逗號或分號、前後有空白的破折號，或左括號為止）；改了英文標題而 slug 跟著變時，跑 `make adr-move FROM=ADR-n TO=ADR-n`，它依新標題改檔名並改寫引用（檔案要先 `git add`），再跑它最後印出的重產指令；
- 中英兩份都在；
- `## 狀態` 只有一行：`**Accepted**（2026-12-20）`，被取代時可接 `→ ADR-NNN`。修訂直接改進它影響的段落，經過記在 git 與 CHANGELOG；
- frontmatter `status:`、`## 狀態`、英文版 `## Status` 是同一個狀態（frontmatter 用小寫的 `proposed`／`accepted` 等值）。

`adr-section-refs` 檢查整個 repo：寫了 `ADR-NNN` 而沒有那份 ADR，或指到它沒有的小節，都會被擋；`CHANGELOG.md` 保留當時的編號，整個檔不檢查（`changelog.d/` 的片段會檢查）。

<!-- ADR_INDEX_START -->
**告警規則與通知（100–199）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-100 | [gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定](./100-gauge-ratio-recipe.md) | ✅ Accepted |
| ADR-101 | [change recipe — gauge 在一段時間內的變化量，以差值或比例判定](./101-change-recipe.md) | ✅ Accepted |
| ADR-102 | [版本感知閾值——同一個閾值以 version 標籤依版本分開，沒宣告的版本退回 default](./102-version-aware-thresholds-via-a-version-label.md) | ✅ Accepted |
| ADR-103 | [通知層抑制——嚴重度去重與租戶靜默](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) | ✅ Accepted |
| ADR-104 | [跨域路由設定檔與域策略](./104-cross-domain-routing-profiles-and-domain-policies.md) | ✅ Accepted |
| ADR-105 | [自訂告警引擎——租戶選 recipe、填參數，平台編成告警規則](./105-custom-alert-engine.md) | ✅ Accepted |
| ADR-106 | [告警平面自我存活性 — 讓告警系統能偵測自己的死亡](./106-alerting-plane-self-liveness.md) | ✅ Accepted |
| ADR-107 | [計畫性維護與運維作業期間的告警 — 不建抑制子系統，也不建機器呼叫的靜音入口](./107-alerts-during-planned-maintenance-and-operations.md) | ✅ Accepted |
| ADR-108 | [租戶自訂告警跨租戶查詢隔離 — 編譯期邊界中和為主、評估期 ruler 隔離延後](./108-cross-tenant-query-isolation-for-tenant-custom-alerts.md) | ✅ Accepted |
| ADR-109 | [告警規則的故障注入驗證：遷移驗證，也是出貨 rule pack 的回歸量測](./109-fault-injection-validation-of-alert-rules.md) | ✅ Accepted |
| ADR-110 | [共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) | ✅ Accepted |
| ADR-111 | [端點探測——由 blackbox_exporter 探測租戶端點，出貨的規則包判定](./111-endpoint-probes.md) | ✅ Accepted |

**設定樹與交付（200–299）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-200 | [conf.d/ 目錄分層 + 混合模式 + 遷移策略](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) | ✅ Accepted |
| ADR-201 | [conf.d 預設值逐層繼承、租戶檔只寫差異，並以雙雜湊判斷變更影響了誰](./201-conf-d-defaults-are-inherited-level-by-level.md) | ✅ Accepted |
| ADR-202 | [tenant id 合法字元集的單一來源](./202-single-source-for-the-legal-tenant-id-character-set.md) | ✅ Accepted |
| ADR-203 | [conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判](./203-conf-d-is-parsed-once.md) | ✅ Accepted |
| ADR-204 | [config-diff 改為比較渲染結果](./204-config-diff-compares-rendered-output.md) | ✅ Accepted |
| ADR-205 | [沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告](./205-keys-no-reader-reads-are-judged-by-measurement.md) | ✅ Accepted |
| ADR-206 | [依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘](./206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md) | ✅ Accepted |
| ADR-207 | [設定拆成多個不可變 ConfigMap，以滾動重啟換設定](./207-configuration-split-into-immutable-configmaps.md) | ✅ Accepted |

**tenant-api（300–399）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-300 | [執行期狀態放在 ConfigMap state store，不寫回 Git](./300-runtime-state-lives-in-a-configmap-state-store.md) | ✅ Accepted |
| ADR-301 | [tenant-api 把租戶設定寫回 Git，可選直接 commit 或開 PR](./301-tenant-api-writes-tenant-config-back-to-git.md) | ✅ Accepted |
| ADR-302 | [Multi-Tenant Grouping Architecture](./302-multi-tenant-grouping-architecture.md) | ✅ Accepted |
| ADR-303 | [開發用驗證旁路的五層防線](./303-dev-auth-bypass.md) | ✅ Accepted |
| ADR-304 | [tenant-api 的寫入只能有一個寫者，讀取可以水平擴展](./304-tenant-api-has-exactly-one-writer.md) | ✅ Accepted |
| ADR-305 | [tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) | ✅ Accepted |

**部署、多叢集與租戶聯邦（400–499）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-400 | [OCI Registry 替代 ChartMuseum](./400-oci-registry-over-chartmuseum.md) | ✅ Accepted |
| ADR-401 | [多叢集部署](./401-multi-cluster-deployment.md) | ✅ Accepted |
| ADR-402 | [租戶映射拓撲 (1:1, N:1)](./402-tenant-mapping-topologies.md) | ✅ Accepted |
| ADR-403 | [Operator-Native 整合路徑](./403-operator-native-integration-path.md) | ✅ Accepted |
| ADR-404 | [租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點](./404-tenants-pull-their-own-metrics-back.md) | ✅ Accepted |
| ADR-405 | [租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束](./405-tenants-query-their-own-logs-on-the-platform.md) | ✅ Accepted |
| ADR-406 | [偵測聯邦 token 撤銷被偷偷撤回 — 以叢集外的日誌對帳為主](./406-detecting-a-silently-undone-federation-token-revocation.md) | ✅ Accepted |

**Portal 與工程流程（500–599）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-500 | [Portal 樣式只用 design token、主題只認 `[data-theme]`，既有違規以 ESLint 只減不增](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md) | ✅ Accepted |
| ADR-501 | [計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生](./501-one-source-for-planning-items.md) | ✅ Accepted |
| ADR-502 | [夜跑效能監測改用成對交錯量測，取代跨夜滑動錨點](./502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) | ✅ Accepted |
| ADR-503 | [刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md) | ✅ Accepted |

<!-- ADR_INDEX_END -->

---

## 相關文件

- [`docs/architecture-and-design.md`](../architecture-and-design.md) — 完整架構設計
- [`docs/getting-started/for-platform-engineers.md`](../getting-started/for-platform-engineers.md) — 平台工程師快速入門
