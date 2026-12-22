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

- **理解核心設計**：[001 通知層抑制](./001-severity-dedup-via-inhibit.md) + [008 Operator-Native 整合路徑](./008-operator-native-integration-path.md) — 告警怎麼被擋下、Rule Pack 怎麼進到 Prometheus
- **準備部署**：[008 Operator 整合路徑](./008-operator-native-integration-path.md) — ConfigMap vs Operator CRD 雙路徑選擇
- **多叢集需求**：[004 Federation](./004-federation-central-exporter-first.md) + [006 租戶映射](./006-tenant-mapping-topologies.md) — Federation 架構與拓撲
- **管理平面**：[009 租戶設定寫回 Git](./009-tenant-manager-crud-api.md) + [300 執行期狀態](./300-runtime-state-lives-in-a-configmap-state-store.md) — 頁面上的修改寫到哪裡、要不要審核
- **千租戶 Scale / Config 管理**：[010 Multi-Tenant Grouping](./010-multi-tenant-grouping.md) + [016 conf.d/ 目錄分層](./016-conf-d-directory-hierarchy-mixed-mode.md) + [017 繼承引擎 + dual-hash](./017-defaults-yaml-inheritance-dual-hash.md) — 千租戶 config 組織與 hot-reload
- **Frontend 品質治理**：[013 元件健康度 + 色票每檔計數 baseline](./013-component-health-token-density-metric.md) + [014 Wizard token 遷移](./014-wizard-arbitrary-value-token-migration.md) + [015 data-theme 單軌 dark mode](./015-data-theme-single-track-dark-mode.md)
- **Accessibility 修補**：[012 threshold-heatmap 色盲補丁](./012-colorblind-hotfix-structured-severity-return.md)
- **客戶導入管線**：[018 Profile-as-Directory-Default](./018-profile-as-directory-default.md) — conf.d/ 的 default vs override 邊界（原為 Profile Builder 而寫，該 library 已退役）

## ADR 索引

> 自動產生：`scripts/tools/dx/generate_adr_index.py` 從各 ADR 的 frontmatter 與 `## 狀態` 區塊渲染，依主題分組；狀態前的符號由狀態名推導，ADR 裡不必寫。改了 ADR 後跑 `make adr-index`。每份 ADR 的背景、選項與取捨，請直接讀該檔。

## 新增 ADR

```bash
make adr-new TOPIC=<主題> TITLE="<英文標題>" TITLE_ZH="<中文標題>"
```

編號依主題分段，區段與已發出的最大編號記在 [`topics.yaml`](topics.yaml)：`alerting` 100–199（告警規則與通知）、`config` 200–299（設定樹與交付）、`tenant-api` 300–399、`deployment` 400–499（部署、多叢集與租戶聯邦）、`engineering` 500–599（Portal 與工程流程）。`make adr-new` 取該主題的下一號、寫好中英兩份骨架，並更新 ADR 索引、planning index 與 doc-map。編號**不重用**：ADR 刪除或合併後，它的編號也不再發出；`adr-index-check` 會擋兩種情況：`topics.yaml` 的水位比比較基準低，以及某個編號在比較基準上沒有任何 ADR、卻不大於那邊的水位（等於重新發出一個合併或退役過的號碼；100 以下的號碼一律不再新增）。比較基準是分支與 `$LINT_DIFF_BASE`（未設時 `origin/$GITHUB_BASE_REF`，再退回 `origin/main`）的 merge base；分支落後 main 時，main 之後才發出又退役的號碼不在那個 base 上，本機檢查擋不到，要先合入最新的 main。

pre-commit 的 `adr-index-check` 對 100 以上的 ADR 檢查：

- 一個編號只有一份 ADR；
- 檔名是 `<編號>-<英文標題的 slug>.md`，改了英文標題而 slug 跟著變時，跑 `make adr-move FROM=ADR-n TO=ADR-n`，它依新標題改檔名並改寫引用（檔案要先 `git add`）；
- 中英兩份都在；
- `## 狀態` 只有一行：`**Accepted**（2026-12-20）`，被取代時可接 `→ ADR-NNN`。修訂直接改進它影響的段落，經過記在 git 與 CHANGELOG；
- frontmatter `status:`、`## 狀態`、英文版 `## Status` 是同一個狀態（frontmatter 用小寫的 `proposed`／`accepted` 等值）。

100 以下的舊編號 ADR 只檢查第一項與最後一項，重編後全部適用。

<!-- ADR_INDEX_START -->
**告警規則與通知（100–199）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-100 | [gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定](./100-gauge-ratio-recipe.md) | ✅ Accepted |
| ADR-101 | [change recipe — gauge 在一段時間內的變化量，以差值或比例判定](./101-change-recipe.md) | ✅ Accepted |

**tenant-api（300–399）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-300 | [執行期狀態放在 ConfigMap state store，不寫回 Git](./300-runtime-state-lives-in-a-configmap-state-store.md) | ✅ Accepted |

**待重編（舊編號）**

| ADR | 標題 | 狀態 |
|-----|------|------|
| ADR-001 | [通知層抑制——嚴重度去重與租戶靜默](./001-severity-dedup-via-inhibit.md) | ✅ Accepted |
| ADR-002 | [OCI Registry 替代 ChartMuseum](./002-oci-registry-over-chartmuseum.md) | ✅ Accepted |
| ADR-004 | [多叢集部署](./004-federation-central-exporter-first.md) | ✅ Accepted |
| ADR-006 | [租戶映射拓撲 (1:1, N:1)](./006-tenant-mapping-topologies.md) | ✅ Accepted |
| ADR-007 | [跨域路由設定檔與域策略](./007-cross-domain-routing-profiles.md) | ✅ Accepted |
| ADR-008 | [Operator-Native 整合路徑](./008-operator-native-integration-path.md) | ✅ Accepted |
| ADR-009 | [tenant-api 把租戶設定寫回 Git，可選直接 commit 或開 PR](./009-tenant-manager-crud-api.md) | ✅ Accepted |
| ADR-010 | [Multi-Tenant Grouping Architecture](./010-multi-tenant-grouping.md) | ✅ Accepted |
| ADR-012 | [threshold-heatmap 色盲補丁 — 結構化 severity 返回值](./012-colorblind-hotfix-structured-severity-return.md) | ✅ Accepted |
| ADR-013 | [元件健康 Tier 評分，與 Tailwind 色票的每檔計數 baseline](./013-component-health-token-density-metric.md) | ✅ Accepted |
| ADR-014 | [wizard.jsx design token 遷移採 Option A（Tailwind arbitrary value 全改寫）](./014-wizard-arbitrary-value-token-migration.md) | ✅ Accepted |
| ADR-015 | [全面改用 `[data-theme]` 單軌 dark mode，移除 Tailwind `dark:` 變體](./015-data-theme-single-track-dark-mode.md) | ✅ Accepted |
| ADR-016 | [conf.d/ 目錄分層 + 混合模式 + 遷移策略](./016-conf-d-directory-hierarchy-mixed-mode.md) | ✅ Accepted |
| ADR-017 | [_defaults.yaml 多層繼承與雙雜湊熱重載](./017-defaults-yaml-inheritance-dual-hash.md) | ✅ Accepted |
| ADR-018 | [Profile-as-Directory-Default](./018-profile-as-directory-default.md) | ✅ Accepted |
| ADR-019 | [計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生](./019-planning-ssot.md) | ✅ Accepted |
| ADR-020 | [租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點](./020-tenant-federation.md) | ✅ Accepted |
| ADR-021 | [租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束](./021-tenant-log-query-federation.md) | ✅ Accepted |
| ADR-022 | [開發用驗證旁路的五層防線](./022-dev-auth-bypass-four-layer-containment.md) | ✅ Accepted |
| ADR-023 | [tenant-api 的寫入只能有一個寫者，讀取可以水平擴展](./023-write-plane-single-writer-invariant.md) | ✅ Accepted |
| ADR-024 | [宣告式 Dimensional 告警引擎 — Version-Aware Thresholds + Custom Alerts](./024-version-aware-threshold-via-dimensional-label.md) | ✅ Accepted |
| ADR-025 | [告警平面自我存活性 — 讓告警系統能偵測自己的死亡](./025-alerting-plane-self-liveness.md) | ✅ Accepted |
| ADR-026 | [計畫性維護與運維作業期間的告警 — 不建抑制子系統，也不建機器呼叫的靜音入口](./026-node-maintenance-liveness-suppression.md) | ✅ Accepted |
| ADR-027 | [tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分](./027-tenant-api-caller-identity.md) | ✅ Accepted |
| ADR-028 | [偵測聯邦 token 撤銷被偷偷撤回 — 以叢集外的日誌對帳為主](./028-federation-revocation-tamper-evidence.md) | ✅ Accepted |
| ADR-029 | [租戶自訂告警跨租戶查詢隔離 — 編譯期邊界中和為主、評估期 ruler 隔離延後](./029-custom-alert-cross-tenant-query-scoping.md) | ✅ Accepted |
| ADR-030 | [告警遷移驗證：注入人造故障，量新規則接住多少](./030-decision-layer-migration-validation.md) | ✅ Accepted |
| ADR-031 | [slo_burn_rate recipe — 宣告式 SLO 告警編譯](./031-slo-burn-rate-recipe.md) | ✅ Accepted |
| ADR-032 | [夜跑效能監測改用成對交錯量測，取代跨夜滑動錨點](./032-paired-interleaved-bench-measurement.md) | ✅ Accepted |
| ADR-034 | [合法值不得同時當作無法辨識時的 fallback](./034-legal-value-as-fallback.md) | ✅ Accepted |
| ADR-035 | [tenant id 合法字元集的單一來源](./035-tenant-id-single-source.md) | ✅ Accepted |
| ADR-036 | [conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判](./036-single-parser-effective-config.md) | ✅ Accepted |
| ADR-037 | [config-diff 改為比較渲染結果](./037-config-diff-compares-rendered-output.md) | ✅ Accepted |
| ADR-038 | [沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告](./038-unread-keys-judged-by-readers.md) | ✅ Accepted |
| ADR-039 | [刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測](./039-bench-acceptance-ledger.md) | ✅ Accepted |
| ADR-040 | [共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶](./040-partition-owner-join.md) | ✅ Accepted |
| ADR-041 | [依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘](./041-explicit-instant-for-time-dependent-config.md) | ✅ Accepted |
| ADR-042 | [設定拆成多個不可變 ConfigMap，以滾動重啟換設定](./042-immutable-configmap-shards.md) | ✅ Accepted |

<!-- ADR_INDEX_END -->

---

## 相關文件

- [`docs/architecture-and-design.md`](../architecture-and-design.md) — 完整架構設計
- [`docs/getting-started/for-platform-engineers.md`](../getting-started/for-platform-engineers.md) — 平台工程師快速入門
