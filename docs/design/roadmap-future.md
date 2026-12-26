---
title: "未來擴展路線 — K8s Operator、Design System、Auto-Discovery 等"
tags: [architecture, roadmap, design]
audience: [platform-engineer, devops]
version: v2.9.0
parent: architecture-and-design.md
lang: zh
---
# 未來擴展路線

> **Language / 語言：** **中文 (Current)** | [English](./roadmap-future.en.md)

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

> ← [返回主文件](../architecture-and-design.md)

DX 工具改善追蹤見 [dx-tooling-backlog.md](../internal/dx-tooling-backlog.md)。

## 現況

- **已發布版本**：以 [CHANGELOG.md](../CHANGELOG.md) 最上方的版本條目為準，本頁不重抄版號或交付清單。合併了但還沒發布的變更在 repo 的 `changelog.d/` 片段。
- **下一版要做什麼**：見下方「下一版方向」一節，進度以 GitHub milestone 為準。

---

## v2.8.0 已交付

v2.7.0 奠定的 Scale Foundation I（`conf.d/` 階層 + `_defaults.yaml` 繼承 + dual-hash + `/effective`）+ 元件健壯化（Design Token 9 支 JSX + Component Health + dark mode ADR-500）+ 測試基礎設施（1000-tenant fixture + Blast Radius CI bot），在 v2.8.0 進化為**客戶導入 pipeline（部分出貨，見下）+ Scale 生產驗證 + 自動化收斂**。

### 客戶導入管線 ⚠️ 部分出貨

把客戶既有的 PromRule corpus 導入到本平台 conf.d/ 架構，`da-parser` / `da-guard` codify 為可離線執行的 Go binary，逐租戶遷移走 `da-tools migrate`。v2.8.0 一併出貨的 Profile Builder library 與 Batch PR（`da-batchpr`）從未接通：前者沒有 CLI，後者的兩個必填輸入沒有工具產生。兩者已於 2026-11-22 退役（[#4228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4228)，決策見 [#4211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4211)）。migrate-rule 改為把規則原樣遷移、只注入租戶隔離（[#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)），規則檔由抓取原始指標的那台 Prometheus 載入；新舊規則的影子比對在 [#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)，之後提升成平台規則或 `_custom_alerts` recipe 由人決定。

```
PromRule corpus → da-parser（分診）→ da-tools migrate（逐租戶）→ da-guard → conf.d/
```

- **`da-parser`**：dialect 偵測（prom / metricsql / ambiguous）+ VM-only 函數 allowlist（`vm_only_functions.yaml` 走 `go:embed`，CI freshness gate 偵測新版 metricsql 上游函數）+ `StrictPromQLValidator` + provenance header（`generated_by` / `source_rule_id` / `parsed_at` / `source_checksum`）。`prom_portable: bool` 旗標讓客戶遷入 VM 後仍能識別「可回 Prom」的子集 — anti-vendor-lock-in 具體承諾
- **`da-guard`**：Schema / Routing / Cardinality / Redundant-override 四層檢查（Routing 層自 [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) 起移交 route generator，da-guard 改報未判定、exit 4）；`.github/workflows/guard-defaults-impact.yml` 自動跑 + sticky PR comment（marker-based update vs create）+ artifact 14d retention

### Scale Foundation III + Tenant API hardening ✅

- 1000-tenant synthetic baseline land：`make benchmark-report` 17 benches × count=6 跑 nightly cron；mixed-mode flat+hierarchy benches 加入 trend tracking
- Tenant API hardening：rate limit per-pod + `X-Request-ID` middleware + tenant-scoped authz + body-content range validation（go-playground/validator + struct tags；patch key 依保留鍵登錄表判定，保留鍵的值由寫入關卡以 exporter 讀取函式判定，#3227）
- Mixed-mode duplicate tenant ID：WARN → typed `*DuplicateTenantError` hard error + state preservation invariant

### Server-side Search / Tenant Manager virtualization / Master Onboarding / Smart Views ✅

- **Server-side Search API** `GET /api/v1/tenants/search`：page_size cap 500 + closed-field free-text + RBAC-before-pagination + 30s TTL `tenantSnapshotCache`，p99 < 200ms @ 1000T
- **Tenant Manager JSX**：API-first 三層 priority chain（API → platform-data.json → DEMO）+ 429 retry-with-backoff + server-side `q` filter（debounced 300ms）+ URL state（`useTenantFilters`，全部篩選進 URL）+ self-written `useVirtualGrid`（`filtered.length > 50` 才 virtualize；客戶 500+ tenant DOM-freeze 在 server-cap 層解掉）
- **Master Onboarding Dual Entry**：Import Journey 5 步（install / parser / migrate / 放進 conf.d / guard）vs Wizard Journey 5 步（cicd-setup → deployment → alert-builder → routing-trace → tenant-manager 全 5/5 真 wizards）。之後併入入門精靈：「匯入既有 vs 全新」成為平台工程師的兩個目標
- **Tenant Manager × Wizard 整合**：TenantCard footer 三鈕（Alert / Route / Preview）deep link + `?tenant_id=` URL 參數預填 + 獨立 `simulate-preview.jsx` widget（4-state machine + 500ms debounce + AbortController）
- **Smart Views**：`useSavedViews` + `SavedViewsPanel` 接 v2.5.0 backend `/api/v1/views` CRUD；RBAC-aware（Save/Delete hidden when `canWrite=false`）

### Migration Toolkit packaging + supply-chain provenance ✅

- 三條交付路徑並行：(a) Docker pull `ghcr.io/vencil/da-tools` (b) Static binary linux/darwin/windows × amd64/arm64 共 6 archives (c) Air-gapped tar (`docker save` export)
- Layer 1 已交付：cosign keyless 簽（OIDC identity pinned）+ SBOM SPDX/CycloneDX 雙格式也加簽 + `make verify-release` 客戶一鍵驗
- Layer 2/3（GPG / Authenticode / HSM / FIPS / SLSA L2-3 / reproducible / in-toto）保留 customer-RFP-driven activation path，runbook 已寫
- 詳：[Migration Toolkit Installation](../migration-toolkit-installation.md) · [Release Signing Runbook](../internal/release-signing-runbook.md)

### ZH-primary SSOT policy lock ✅

v2.5.0 評估文 §7 原推薦切換 EN SSOT，pilot 工具於 `v2.7.0` 完成；v2.8.0 重新檢查前提後改變原計畫（[#145](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/145#issuecomment-4587136920)）：「open-source SSOT 該 EN」premise 從未被 actual contributor pool 驗證 → strong fail → 不執行 ZH→EN 全量遷移。Pilot 工具保留 dormant，trigger conditions 明確 codify（≥3 非中文母語 contributor / 客戶 RFP 顯式要求 EN / maintainer 主動 pivot international-positioning）。

### Policy-as-Code 自動化（各 PR 累積）✅

從「文字規範 → reviewer convention → AI 提醒」升級為 lint hook 自動攔截：`check_hardcode_tenant.py`（Rule #2 PromQL label selector）/ `check_dev_rules_enforcement.py`（dev-rules ↔ pre-commit 自動偵 drift）/ `check_subprocess_timeout.py`（Layer A，FATAL 已啟動）/ `check_jsx_loader_compat.py`（named-export / non-allowlist-import / require-call 三類）/ `check_playwright_rtl_drift.py`（RTL `getByDisplayValue` 系列在 Playwright spec）/ `check_undefined_tokens.py`（含 `--report-orphans` 模式）/ `check_changelog_no_tbd.py`（CHANGELOG placeholder）/ `check_ad_hoc_git_scripts.py`（Trap #54 enforcement）/ `scaffold_lint.py + make lint-extract`（5-kind template，下個 lint ~15 min）。56 hooks 共 39 auto + 14 manual + 3 pre-push。

---


## v2.9.0 已交付：生產級硬化 (Customer Hardening)

v2.9.0 的開發節奏由「功能堆疊」轉向「實戰硬化」，依首批導入客戶的反饋做品質磨光與穩定性驗證。交付內容見 [CHANGELOG.md](../CHANGELOG.md) 的 v2.9.0 與其後的 patch 條目；當時的任務清單留在 [v2.9.0 Milestone](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/1)。

---

## 下一版方向

**即時追蹤** — 開發任務、Bug 修正與進度一律看 GitHub Milestone，本頁不複製 issue 清單（避免文件與 issue 真相不一致）：

👉 **[v2.10.0 Milestone](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/3)** — 下一個要發布的版本

👉 **[v2.11.0 Milestone](https://github.com/vencil/Dynamic-Alerting-Integrations/milestone/4)** — v2.10.0 之後的工作

**v2.10.0 核心聚焦領域：**

- **租戶日誌聯邦** — Tenant Log Query 只在授權面整合、與日誌收集解耦（ADR-405）
- **HA 感知告警** — instance／cluster／quorum 分級，取代多副本 drain 造成的告警噪音
- **告警平面自我監控** — alerting-plane Watchdog 與外部 dead-man's switch（ADR-106），以及單一租戶 exporter 靜默時的偵測
- **租戶範圍的節點告警** — 節點 NotReady 時，通知在該節點上有 Pod 的租戶（pod → node → tenant）。節點與叢集元件本身的健康不在範圍內，委派給 kube-prometheus（見[告警涵蓋範圍](alert-coverage.md)）
- **既有能力兌現** — 租戶設定 schema 接上編輯器、would-fire 評估、門檻建議與分佈儀表板

---

## 探索方向（長期）

| 方向 | 前置條件 | 預期價值 |
|------|---------|---------|
| **Anomaly-Aware Dynamic Threshold** | ML 基礎設施（時序分析、季節性偵測） | 閾值從「人工設定」進化為「自動調適」。`_threshold_mode: adaptive` + `quantile_over_time`。靜態閾值作為安全下限（floor） |
| **Log-to-Metric Bridge** | Loki / Elasticsearch 整合 | 統一 log + metric 告警管理。推薦生態系解法：`Vector log_to_metric → Prometheus → 本平台`（平台自身的 gateway audit metrics 即用此法，#1278 D1；grok_exporter 與 mtail 上游皆已停擺） |
| **Multi-Format Export** | threshold registry 與 rule pack 的指標對照 | `da-tools export --format datadog/terraform` — 平台成為告警策略的抽象層 <!-- datools-cmd-ignore: roadmap 願景，尚未出貨 --> |
| **DynamicAlertTenant CRD** | Operator SDK + CRD versioning | 取代 ConfigMap + Directory Scanner（需重新評估 ADR-403 架構邊界） |
| **ChatOps 深度整合** | Slack/Teams Bot SDK | 雙向操作（查詢 tenant 狀態、觸發靜默模式） |
| **CI/CD Pipeline 狀態透傳** | PR write-back 穩定化 | PR/MR CI Status Check 回傳 Portal UI |
| **SRE Alert Tracker** | 告警生命週期模型設計 | 觸發 → 認領 → 調查 → 解決 → 事後分析 |

---

## 版本演進紀錄

| 版本 | 主題 | 里程碑 |
|------|------|--------|
| v2.9.0 | 租戶自助告警 (Custom Alerts) × 租戶聯邦 × 寫入平面韌性 | 完整內容見 CHANGELOG |
| v2.8.0 | 客戶導入管線 × 千租戶 Scale 驗證 × 自動化收斂 | `da-parser`／`da-guard`、1000-tenant baseline、Server-side Search、cosign 簽章與 SBOM |
| v2.7.0 | Scale Foundation × 元件健壯化 × 測試基礎設施 | 6 份新 ADR、`conf.d/` 階層 + `_defaults.yaml` 繼承、dual-hash hot-reload、`/effective` endpoint、Component Health 5-dim、Design Token 9 支 JSX |
| v2.6.0 | Operator × PR Write-back × Design System | ADR-301、GitLab MR、axe-core WCAG |
| v2.5.0 | Multi-Tenant Grouping × E2E Testing | Playwright 基礎、Saved Views |
| v2.4.0 | Tenant Management API × pkg/config | REST API RBAC、Portal UI |
| v2.3.0 | Operator Native Path × Rule Pack Split | ADR-403、federation-check、rule-pack-split |
| v2.2.0 | Adoption Pipeline × CLI 擴展 | init、config-history、gitops-check |
| v2.1.0 | Routing Profiles × Domain Policy | ADR-104、四層路由合併 |

完整版本歷程見 [CHANGELOG.md](../CHANGELOG.md)。
