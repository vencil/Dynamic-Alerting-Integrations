---
title: "架構決策記錄 (ADR)"
tags: [adr, architecture]
audience: [platform-engineers]
lang: zh
---

# 架構決策記錄 (ADR)

> **Language / 語言：** **中文 (Current)** | [English](./README.en.md)

本目錄收錄 Multi-Tenant Dynamic Alerting 平台的架構決策記錄 (Architecture Decision Records)。每份 ADR 記錄特定設計決策的背景、選項評估與長期影響。

## 閱讀主線

第一次來，先看[一個閾值的旅程](./threshold-journey.md)：跟著一個數字從設定檔走到通知，認得每一篇在講哪一段。接著照下面的順序讀：從「租戶是什麼」走到「告警送到誰手上」，再到怎麼改設定、怎麼部署、租戶怎麼拿回自己的資料。只想了解某一塊，就從那一段開始，每篇都能單獨讀懂。編號只用來指認某一篇，不代表先後；已經知道要找哪一篇，直接查後面的索引。

> 自動產生：順序與各段說明寫在 [`topics.yaml`](topics.yaml) 的 `reading:`，改了跑 `make adr-index`。文件站的側欄與「上一頁／下一頁」也照這個順序。

<!-- ADR_READING_START -->
### 1. 租戶與設定

平台上的每件事都掛在「租戶」底下，所以從這裡開始：監控資料怎麼歸到某個租戶、租戶的名字怎麼取。接著是租戶的設定檔放在哪個目錄、上層的預設值怎麼繼承下來，最後是這些檔案由誰讀。

1. [ADR-402 租戶映射拓撲 (1:1, N:1)](./402-tenant-mapping-topologies.md)
2. [ADR-202 tenant id 合法字元集的單一來源](./202-single-source-for-the-legal-tenant-id-character-set.md)
3. [ADR-200 conf.d/ 目錄分層 + 混合模式 + 遷移策略](./200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)
4. [ADR-201 conf.d 預設值逐層繼承、租戶檔只寫差異，並以雙雜湊判斷變更影響了誰](./201-conf-d-defaults-are-inherited-level-by-level.md)
5. [ADR-203 conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判](./203-conf-d-is-parsed-once.md)

### 2. 設定變成告警

設定讀進來之後，閾值要和實際的指標比較才會變成告警。先看平台內建的閾值怎麼分得更細（依版本、依共用資料庫的分區），再看平台沒有內建的告警怎麼由租戶自己加：先讀自訂告警引擎，再讀它的兩種樣板，以及它怎麼保證租戶讀不到別人的資料。最後一篇是從外面探測端點。

1. [ADR-102 版本感知閾值——同一個閾值以 version 標籤依版本分開，沒宣告的版本退回 default](./102-version-aware-thresholds-via-a-version-label.md)
2. [ADR-110 共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶](./110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md)
3. [ADR-105 自訂告警引擎——租戶選 recipe、填參數，平台編成告警規則](./105-custom-alert-engine.md)
4. [ADR-100 gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定](./100-gauge-ratio-recipe.md)
5. [ADR-101 change recipe — gauge 在一段時間內的變化量，以差值或比例判定](./101-change-recipe.md)
6. [ADR-108 租戶自訂告警跨租戶查詢隔離 — 編譯期邊界中和為主、評估期 ruler 隔離延後](./108-cross-tenant-query-isolation-for-tenant-custom-alerts.md)
7. [ADR-111 端點探測——由 blackbox_exporter 探測租戶端點，出貨的規則包判定](./111-endpoint-probes.md)
8. [ADR-112 既有的告警規則編成一套共用規則，以 namespace 認租戶](./112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.md)

### 3. 告警送到人

告警觸發不等於要吵人。這一段依序回答：哪些通知該合併或靜默、剩下的送到哪裡、計畫性維護期間怎麼辦，以及整套告警系統自己掛掉時誰來通知。

1. [ADR-103 通知層抑制——嚴重度去重與租戶靜默](./103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md)
2. [ADR-104 跨域路由設定檔與域策略](./104-cross-domain-routing-profiles-and-domain-policies.md)
3. [ADR-107 計畫性維護與運維作業期間的告警 — 不建抑制子系統，也不建機器呼叫的靜音入口](./107-alerts-during-planned-maintenance-and-operations.md)
4. [ADR-106 告警平面自我存活性 — 讓告警系統能偵測自己的死亡](./106-alerting-plane-self-liveness.md)

### 4. 從畫面改設定

前面的設定都是檔案；這一段是不碰檔案、從 Portal 或 API 修改時發生的事。先看修改寫到哪裡（設定回 Git，操作紀錄放叢集），再看為什麼同時只能有一個寫者、怎麼確認是誰在改，以及開發時怎麼略過登入。最後是一次對一批租戶操作的群組。

1. [ADR-301 tenant-api 把租戶設定寫回 Git，可選直接 commit 或開 PR](./301-tenant-api-writes-tenant-config-back-to-git.md)
2. [ADR-300 執行期狀態放在 ConfigMap state store，不寫回 Git](./300-runtime-state-lives-in-a-configmap-state-store.md)
3. [ADR-304 tenant-api 的寫入只能有一個寫者，讀取可以水平擴展](./304-tenant-api-has-exactly-one-writer.md)
4. [ADR-305 tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分](./305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)
5. [ADR-303 開發用驗證旁路的五層防線](./303-dev-auth-bypass.md)
6. [ADR-302 Multi-Tenant Grouping Architecture](./302-multi-tenant-grouping-architecture.md)

### 5. 部署與擴展

知道它怎麼運作之後，再看怎麼裝起來：套件從哪裡拿、規則以 ConfigMap 還是 Operator 交付、設定怎麼送進叢集，最後是一個平台怎麼管好幾個叢集。

1. [ADR-400 OCI Registry 替代 ChartMuseum](./400-oci-registry-over-chartmuseum.md)
2. [ADR-403 Operator-Native 整合路徑](./403-operator-native-integration-path.md)
3. [ADR-207 設定拆成多個不可變 ConfigMap，以滾動重啟換設定](./207-configuration-split-into-immutable-configmaps.md)
4. [ADR-401 多叢集部署](./401-multi-cluster-deployment.md)

### 6. 租戶拿回自己的資料

前面是資料進平台，這一段是資料給回租戶：把指標拉回自家系統、在平台上查日誌。兩者都靠平台簽發的 token，所以最後一篇講 token 撤銷後又被人偷偷恢復時怎麼發現。

1. [ADR-404 租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點](./404-tenants-pull-their-own-metrics-back.md)
2. [ADR-405 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束](./405-tenants-query-their-own-logs-on-the-platform.md)
3. [ADR-406 偵測聯邦 token 撤銷被偷偷撤回 — 以叢集外的日誌對帳為主](./406-detecting-a-silently-undone-federation-token-revocation.md)

### 7. 附錄：平台維護者

開發這個平台本身才需要的決策，使用或部署平台可以略過。先是設定工具怎麼判斷對錯，再來是告警規則怎麼驗證、Portal 樣式、計畫追蹤，以及效能怎麼監測。

1. [ADR-204 config-diff 改為比較渲染結果](./204-config-diff-compares-rendered-output.md)
2. [ADR-205 沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告](./205-keys-no-reader-reads-are-judged-by-measurement.md)
3. [ADR-206 依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘](./206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md)
4. [ADR-109 告警規則的故障注入驗證：遷移驗證，也是出貨 rule pack 的回歸量測](./109-fault-injection-validation-of-alert-rules.md)
5. [ADR-500 Portal 樣式只用 design token、主題只認 `[data-theme]`，既有違規以 ESLint 只減不增](./500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)
6. [ADR-501 計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生](./501-one-source-for-planning-items.md)
7. [ADR-502 夜跑效能監測改用成對交錯量測，取代跨夜滑動錨點](./502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md)
8. [ADR-503 刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測](./503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md)
9. [ADR-504 所有發布物共用一個日期版號，建置時才蓋上](./504-releases-share-one-date-version-that-is-stamped-at-build-time.md)
10. [ADR-505 只從 main 發布，核准一次才寫出正式內容](./505-releases-are-published-from-main-behind-one-approval.md)

<!-- ADR_READING_END -->

## ADR 索引（照編號查閱）

> 自動產生：`scripts/tools/dx/generate_adr_index.py` 從各 ADR 的 frontmatter 與 `## 狀態` 區塊渲染，依主題分組；狀態前的符號由狀態名推導，ADR 裡不必寫。改了 ADR 後跑 `make adr-index`。每份 ADR 的背景、選項與取捨，請直接讀該檔。

## 新增 ADR

```bash
make adr-new TOPIC=<主題> TITLE="<英文標題>" TITLE_ZH="<中文標題>"
```

編號依主題分段，區段與已發出的最大編號記在 [`topics.yaml`](topics.yaml)：`alerting` 100–199（告警規則與通知）、`config` 200–299（設定樹與交付）、`tenant-api` 300–399、`deployment` 400–499（部署、多叢集與租戶聯邦）、`engineering` 500–599（Portal 與工程流程）。`make adr-new` 取該主題的下一號、寫好中英兩份骨架，並更新 ADR 索引、planning index 與 doc-map；它也把新 ADR 接進閱讀主線（同主題編號最大的那一篇後面），位置不合適就在 `topics.yaml` 的 `reading:` 搬動那一行。編號**不重用**：ADR 刪除或合併後，它的編號也不再發出；`adr-index-check` 會擋兩種情況：`topics.yaml` 的水位比比較基準低，以及某個編號在比較基準上沒有任何 ADR、卻不大於那邊的水位（等於重新發出一個合併或退役過的號碼；100 以下是停用的舊編號，不再新增）。比較基準是分支與 `$LINT_DIFF_BASE`（未設時 `origin/$GITHUB_BASE_REF`，再退回 `origin/main`）的 merge base；分支落後 main 時，main 之後才發出又退役的號碼不在那個 base 上，本機檢查擋不到，要先合入最新的 main。

pre-commit 的 `adr-index-check` 檢查：

- 一個編號只有一份 ADR；
- 檔名是 `<編號>-<英文標題主句的 slug>.md`（主句到第一個後接空白的冒號、逗號或分號、前後有空白的破折號，或左括號為止）；改了英文標題而 slug 跟著變時，跑 `make adr-move FROM=ADR-n TO=ADR-n`，它依新標題改檔名並改寫引用（檔案要先 `git add`），再跑它最後印出的重產指令；
- 中英兩份都在；
- 每份 ADR 在閱讀主線（`topics.yaml` 的 `reading:`）恰好出現一次；
- `## 狀態` 只有一行：`**Accepted**（2026-12-20）`，被取代時可接 `→ ADR-NNN`。修訂直接改進它影響的段落，經過記在 git 與 CHANGELOG；
- 章節照同一個順序、用同樣的節名：狀態 → 決策摘要 →（名詞，選填）→ 背景 → 決策 → 後果與已知限制 → 考慮過的替代方案 → 相關；某一篇自己的節放在〈決策〉之後、〈相關〉之前；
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
| ADR-112 | [既有的告警規則編成一套共用規則，以 namespace 認租戶](./112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.md) | ✅ Accepted |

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
| ADR-504 | [所有發布物共用一個日期版號，建置時才蓋上](./504-releases-share-one-date-version-that-is-stamped-at-build-time.md) | ✅ Accepted |
| ADR-505 | [只從 main 發布，核准一次才寫出正式內容](./505-releases-are-published-from-main-behind-one-approval.md) | ✅ Accepted |

<!-- ADR_INDEX_END -->

---

## 相關文件

- [`docs/architecture-and-design.md`](../architecture-and-design.md) — 完整架構設計
- [`docs/getting-started/for-platform-engineers.md`](../getting-started/for-platform-engineers.md) — 平台工程師快速入門
