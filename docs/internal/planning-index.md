---
title: "Planning Index — Discovery-based Backlog View"
tags: [internal, dx, planning, derived-view]
audience: [contributors, ai-agents]
version: v2.9.0
lang: zh
---

# Planning Index — Discovery-based Backlog View

> **本文件為 derived view，由 `scripts/tools/dx/generate_planning_index.py` 自動產生。**
>
> 修改 status / pr_ref 等請改 source file（各 backlog `.md` 的 frontmatter / 嵌入式 yaml block、`flaky-tests.yaml`、code 內 `// TECH-DEBT(id=...)` 註解）。改完跑 `make planning-index` 重新渲染；pre-commit drift gate `planning-index-check` 會擋 stale 表。
>
> Source 與 namespace 政策見 [ADR-501](../adr/501-one-source-for-planning-items.md)；legacy ID → TRK 對映見 [`planning-id-mapping.md`](planning-id-mapping.md)。
>
> 本檔由 `scripts/tools/dx/generate_planning_index.py` 寫入；不要手動編輯哨點之間的內容。

## 索引

<!-- PLANNING_INDEX_START -->
### in-progress (3)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `TRK-006` | dx | TRK-006: Skip budget CI gate | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-010` | dx | TRK-010: Flake 自動重試 CI Policy（不是盲目全域 retry） | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-336` | dx | TRK-336: 補齊本地 gate 覆蓋（CI-only / 單邊 gate 執行點判準） | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |

### accepted (37)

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

### proposed (15)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `TRK-001` | dx | TRK-001: `check_noqa_hygiene.py` — noqa/nosec 必要性驗證 | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-002` | dx | TRK-002: `make test-impact` — 變更影響測試自動縮減 | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-003` | dx | TRK-003: Pre-commit hook CI gate | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-004` | dx | TRK-004: Lint tool self-test framework（negative fixtures） | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-005` | dx | TRK-005: `check_test_isolation.py` — 測試隔離驗證 | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-007` | dx | TRK-007: Lint test coverage 補齊（18 支缺測試） | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-008` | dx | TRK-008: CI ignore 文件化與 test-map 更新 | docs | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-009` | dx | TRK-009: Coverage source 一致性 lint | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-012` | dx | TRK-012: ADR / 內部連結檔名一致性 Lint | docs | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-013` | dx | TRK-013: Spoke 文件 Freshness Gate（防「空頭支票」） | docs | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-014` | dx | TRK-014: FUSE-side Git Write 防護 Wrapper | ops | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-015` | dx | TRK-015: Session 起手式 PATH+PATHEXT Smoke Test | ops | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-016` | dx | TRK-016: CHANGELOG 計數一致性 Lint（tool count / JSX count / hook count） | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-017` | dx | TRK-017: Desktop Commander 長命令 Watchdog Wrapper | ops | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-018` | dx | TRK-018: `engineering:testing-strategy` Skill 驅動的測試設計還債 | ci | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |

### done (2)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `TRK-011` | dx | TRK-011: Fake-Clock 注入（根因修復 Go 時間相依測試） | exporter | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |
| `TRK-3541` | tech-debt | TRK-3541: nightly race 依上一晚各 package 耗時分片 | ci | #3552, 3575, 3582 | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |

### superseded (1)

| ID | Kind | Title | Domain | PR | Source |
|----|------|-------|--------|------|--------|
| `TRK-3180` | tech-debt | TRK-3180: da-guard 窮舉矩陣測試在 -race 下太貴，讓矩陣本身變便宜 | exporter | — | [docs/internal/dx-tooling-backlog.md](../internal/dx-tooling-backlog.md) |


<!-- PLANNING_INDEX_END -->

## 資料來源

| Source | 偵測方式 | 預期 entry 形態 |
|--------|----------|----------------|
| `docs/**/*.md` top-of-file frontmatter | `---` 區塊含 `tracking_kind:` 欄 | 整個檔案視為一個 planning item（典型用法：每個 ADR、每份獨立 spec） |
| `docs/**/*.md` 嵌入式 YAML | H2/H3 heading 後緊接 \`\`\`yaml ... \`\`\` 區塊含 `tracking_kind:` | 一份檔案多個 entry（典型用法：`dx-tooling-backlog.md` / `frontend-quality-backlog.md` 等批次清單）|
| `flaky-tests.yaml` 頂層 list | 每個 dict 含 `tracking_kind:` | flaky test 升級為正式追蹤項目時用 |
| Code-comment 註解 | `// TECH-DEBT(id=TRK-042, status=in-progress, tracking_kind=tech-debt)` 或 `# TECH-DEBT(...)`，逗號分隔 key=value | 直接埋在程式碼內的 inline tech-debt |

## 為什麼是 derived view（不是 SSOT）

SSOT 永遠在 source（各 backlog / yaml / code），index 是 grep + render 的快照。修改某 entry 的 `status:` 必須改 source；index 只是 review-friendly 的快查表。pre-commit hook 把這個 invariant 機械化擋住：source 改了沒重新 render 就 fail。

## 關聯

- [ADR-501 §第二層（自動發現的索引產生器）](../adr/501-one-source-for-planning-items.md) — 本工具的 design rationale
- [`planning-id-mapping.md`](planning-id-mapping.md) — legacy ID → TRK 對映表
- [`dev-rules.md` §P1](dev-rules.md) — commit trailer 規範
- [issue #379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/379) — Planning SSOT system implementation epic（本工具為 chunk 2a）
