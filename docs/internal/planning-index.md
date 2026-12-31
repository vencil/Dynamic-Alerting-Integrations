---
title: "追蹤項目索引"
tags: [internal, dx, planning, derived-view]
audience: [contributors, ai-agents]
lang: zh
---

# 追蹤項目索引

全 repo 的追蹤項目與 ADR，依狀態分組，未完成的在前。想知道「現在有什麼在進行」看這裡。

**兩個標記之間的表由程式產生，不要手改。** 要改狀態，改「Source」欄那個檔的 frontmatter，再跑 `make planning-index`；忘了跑，pre-commit 的 `planning-index-check` 會擋。項目怎麼登記、欄位有哪些值見 [ADR-501](../adr/501-one-source-for-planning-items.md)；舊編號查[對照表](planning-id-mapping.md)。

<!-- PLANNING_INDEX_START -->
### accepted (39)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `ADR-100` | adr | ADR-100: gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定 | exporter | — | [docs/adr/100-gauge-ratio-recipe.md](../adr/100-gauge-ratio-recipe.md) |
| `ADR-101` | adr | ADR-101: change recipe — gauge 在一段時間內的變化量，以差值或比例判定 | exporter | — | [docs/adr/101-change-recipe.md](../adr/101-change-recipe.md) |
| `ADR-102` | adr | ADR-102: 版本感知閾值——同一個閾值以 version 標籤依版本分開，沒宣告的版本退回 default | threshold-exporter | — | [docs/adr/102-version-aware-thresholds-via-a-version-label.md](../adr/102-version-aware-thresholds-via-a-version-label.md) |
| `ADR-103` | adr | ADR-103: 通知層抑制——嚴重度去重與租戶靜默 | exporter | — | [docs/adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md](../adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md) |
| `ADR-104` | adr | ADR-104: 跨域路由設定檔與域策略 | tenant-api | — | [docs/adr/104-cross-domain-routing-profiles-and-domain-policies.md](../adr/104-cross-domain-routing-profiles-and-domain-policies.md) |
| `ADR-105` | adr | ADR-105: 自訂告警引擎——租戶選 recipe、填參數，平台編成告警規則 | threshold-exporter | — | [docs/adr/105-custom-alert-engine.md](../adr/105-custom-alert-engine.md) |
| `ADR-106` | adr | ADR-106: 告警平面自我存活性 — 讓告警系統能偵測自己的死亡 | observability | — | [docs/adr/106-alerting-plane-self-liveness.md](../adr/106-alerting-plane-self-liveness.md) |
| `ADR-107` | adr | ADR-107: 計畫性維護與運維作業期間的告警 — 不建抑制子系統，也不建機器呼叫的靜音入口 | k8s | — | [docs/adr/107-alerts-during-planned-maintenance-and-operations.md](../adr/107-alerts-during-planned-maintenance-and-operations.md) |
| `ADR-108` | adr | ADR-108: 租戶自訂告警跨租戶查詢隔離 — 編譯期邊界中和為主、評估期 ruler 隔離延後 | threshold-exporter | — | [docs/adr/108-cross-tenant-query-isolation-for-tenant-custom-alerts.md](../adr/108-cross-tenant-query-isolation-for-tenant-custom-alerts.md) |
| `ADR-109` | adr | ADR-109: 告警規則的故障注入驗證：遷移驗證，也是出貨 rule pack 的回歸量測 | rule-packs | — | [docs/adr/109-fault-injection-validation-of-alert-rules.md](../adr/109-fault-injection-validation-of-alert-rules.md) |
| `ADR-110` | adr | ADR-110: 共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶 | exporter | — | [docs/adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md](../adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) |
| `ADR-111` | adr | ADR-111: 端點探測——由 blackbox_exporter 探測租戶端點，出貨的規則包判定 | rule-packs | — | [docs/adr/111-endpoint-probes.md](../adr/111-endpoint-probes.md) |
| `ADR-200` | adr | ADR-200: conf.d/ 目錄分層 + 混合模式 + 遷移策略 | exporter | — | [docs/adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md](../adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md) |
| `ADR-201` | adr | ADR-201: conf.d 預設值逐層繼承、租戶檔只寫差異，並以雙雜湊判斷變更影響了誰 | exporter | — | [docs/adr/201-conf-d-defaults-are-inherited-level-by-level.md](../adr/201-conf-d-defaults-are-inherited-level-by-level.md) |
| `ADR-202` | adr | ADR-202: tenant id 合法字元集的單一來源 | platform | — | [docs/adr/202-single-source-for-the-legal-tenant-id-character-set.md](../adr/202-single-source-for-the-legal-tenant-id-character-set.md) |
| `ADR-203` | adr | ADR-203: conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判 | platform | — | [docs/adr/203-conf-d-is-parsed-once.md](../adr/203-conf-d-is-parsed-once.md) |
| `ADR-204` | adr | ADR-204: config-diff 改為比較渲染結果 | platform | — | [docs/adr/204-config-diff-compares-rendered-output.md](../adr/204-config-diff-compares-rendered-output.md) |
| `ADR-205` | adr | ADR-205: 沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告 | platform | — | [docs/adr/205-keys-no-reader-reads-are-judged-by-measurement.md](../adr/205-keys-no-reader-reads-are-judged-by-measurement.md) |
| `ADR-206` | adr | ADR-206: 依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘 | exporter | — | [docs/adr/206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md](../adr/206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.md) |
| `ADR-207` | adr | ADR-207: 設定拆成多個不可變 ConfigMap，以滾動重啟換設定 | exporter | — | [docs/adr/207-configuration-split-into-immutable-configmaps.md](../adr/207-configuration-split-into-immutable-configmaps.md) |
| `ADR-300` | adr | ADR-300: 執行期狀態放在 ConfigMap state store，不寫回 Git | tenant-api | — | [docs/adr/300-runtime-state-lives-in-a-configmap-state-store.md](../adr/300-runtime-state-lives-in-a-configmap-state-store.md) |
| `ADR-301` | adr | ADR-301: tenant-api 把租戶設定寫回 Git，可選直接 commit 或開 PR | tenant-api | — | [docs/adr/301-tenant-api-writes-tenant-config-back-to-git.md](../adr/301-tenant-api-writes-tenant-config-back-to-git.md) |
| `ADR-302` | adr | ADR-302: Multi-Tenant Grouping Architecture | tenant-api | — | [docs/adr/302-multi-tenant-grouping-architecture.md](../adr/302-multi-tenant-grouping-architecture.md) |
| `ADR-303` | adr | ADR-303: 開發用驗證旁路的五層防線 | tenant-api | — | [docs/adr/303-dev-auth-bypass.md](../adr/303-dev-auth-bypass.md) |
| `ADR-304` | adr | ADR-304: tenant-api 的寫入只能有一個寫者，讀取可以水平擴展 | tenant-api | — | [docs/adr/304-tenant-api-has-exactly-one-writer.md](../adr/304-tenant-api-has-exactly-one-writer.md) |
| `ADR-305` | adr | ADR-305: tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分 | tenant-api | — | [docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) |
| `ADR-400` | adr | ADR-400: OCI Registry 替代 ChartMuseum | helm | — | [docs/adr/400-oci-registry-over-chartmuseum.md](../adr/400-oci-registry-over-chartmuseum.md) |
| `ADR-401` | adr | ADR-401: 多叢集部署 | exporter | — | [docs/adr/401-multi-cluster-deployment.md](../adr/401-multi-cluster-deployment.md) |
| `ADR-402` | adr | ADR-402: 租戶映射拓撲 (1:1, N:1) | exporter | — | [docs/adr/402-tenant-mapping-topologies.md](../adr/402-tenant-mapping-topologies.md) |
| `ADR-403` | adr | ADR-403: Operator-Native 整合路徑 | k8s | — | [docs/adr/403-operator-native-integration-path.md](../adr/403-operator-native-integration-path.md) |
| `ADR-404` | adr | ADR-404: 租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點 | tenant-api | — | [docs/adr/404-tenants-pull-their-own-metrics-back.md](../adr/404-tenants-pull-their-own-metrics-back.md) |
| `ADR-405` | adr | ADR-405: 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束 | tenant-api | — | [docs/adr/405-tenants-query-their-own-logs-on-the-platform.md](../adr/405-tenants-query-their-own-logs-on-the-platform.md) |
| `ADR-406` | adr | ADR-406: 偵測聯邦 token 撤銷被偷偷撤回 — 以叢集外的日誌對帳為主 | tenant-api | — | [docs/adr/406-detecting-a-silently-undone-federation-token-revocation.md](../adr/406-detecting-a-silently-undone-federation-token-revocation.md) |
| `ADR-500` | adr | ADR-500: Portal 樣式只用 design token、主題只認 `[data-theme]`，既有違規以 ESLint 只減不增 | portal | — | [docs/adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md](../adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md) |
| `ADR-501` | adr | ADR-501: 計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生 | docs | — | [docs/adr/501-one-source-for-planning-items.md](../adr/501-one-source-for-planning-items.md) |
| `ADR-502` | adr | ADR-502: 夜跑效能監測改用成對交錯量測，取代跨夜滑動錨點 | dx | — | [docs/adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md](../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) |
| `ADR-503` | adr | ADR-503: 刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測 | dx | — | [docs/adr/503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md](../adr/503-deliberate-performance-costs-go-into-an-in-repo-acceptance-ledger.md) |
| `ADR-504` | adr | ADR-504: 所有發布物共用一個日期版號，建置時才蓋上 | — | — | [docs/adr/504-releases-share-one-date-version-that-is-stamped-at-build-time.md](../adr/504-releases-share-one-date-version-that-is-stamped-at-build-time.md) |
| `ADR-505` | adr | ADR-505: 只從 main 發布，核准一次才寫出正式內容 | — | — | [docs/adr/505-releases-are-published-from-main-behind-one-approval.md](../adr/505-releases-are-published-from-main-behind-one-approval.md) |

### proposed (1)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `ADR-112` | adr | ADR-112: 既有的告警規則編成一套共用規則，以 namespace 認租戶 | — | — | [docs/adr/112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.md](../adr/112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.md) |


<!-- PLANNING_INDEX_END -->
