---
title: "文件導覽 (Documentation Map)"
tags: [documentation, navigation, internal]
audience: [maintainers, ai-agent]
version: v2.9.0
lang: zh
---

# 文件導覽 (Documentation Map)

> 本表由 `generate_doc_map.py --generate` 自動產生，供 AI Agent 與開發者快速查找文件位置。

| 文件 | 受眾 | 內容 |
|------|------|------|
| `docs/adr/001-severity-dedup-via-inhibit.md` (.en.md) | Platform Engineers | ADR-001: 嚴重度 Dedup 採用 Inhibit 規則 |
| `docs/adr/002-oci-registry-over-chartmuseum.md` (.en.md) | Platform Engineers | ADR-002: OCI Registry 替代 ChartMuseum |
| `docs/adr/003-sentinel-alert-pattern.md` (.en.md) | Platform Engineers | ADR-003: Sentinel Alert 模式 |
| `docs/adr/004-federation-central-exporter-first.md` (.en.md) | Platform Engineers | ADR-004: Federation 架構——中央 Exporter 優先 |
| `docs/adr/005-projected-volume-for-rule-packs.md` (.en.md) | Platform Engineers | ADR-005: 投影卷掛載 Rule Pack |
| `docs/adr/006-tenant-mapping-topologies.md` (.en.md) | Platform Engineers | ADR-006: 租戶映射拓撲 (1:1, N:1) |
| `docs/adr/007-cross-domain-routing-profiles.md` (.en.md) | Platform Engineers | ADR-007: 跨域路由設定檔與域策略 |
| `docs/adr/008-operator-native-integration-path.md` (.en.md) | Platform Engineers | ADR-008: Operator-Native 整合路徑 |
| `docs/adr/009-tenant-manager-crud-api.md` (.en.md) | Platform Engineers, developers | ADR-009: Tenant Manager CRUD API 架構 |
| `docs/adr/010-multi-tenant-grouping.md` (.en.md) | Platform Engineers, developers | ADR-010: Multi-Tenant Grouping Architecture |
| `docs/adr/011-pr-based-write-back.md` (.en.md) | Platform Engineers, developers | ADR-011: PR-based Write-back 模式 |
| `docs/adr/012-colorblind-hotfix-structured-severity-return.md` (.en.md) | frontend-developers, design-system-maintainers | ADR-012: threshold-heatmap 色盲補丁 — 結構化 severity 返回值 |
| `docs/adr/013-component-health-token-density-metric.md` (.en.md) | frontend-developers, Platform Engineers, maintainers | ADR-013: 元件健康 Tier 評分，與 Tailwind 色票的每檔計數 baseline |
| `docs/adr/014-wizard-arbitrary-value-token-migration.md` (.en.md) | frontend-developers, maintainers | ADR-014: wizard.jsx design token 遷移採 Option A（Tailwind arbitrary value 全改寫） |
| `docs/adr/015-data-theme-single-track-dark-mode.md` (.en.md) | frontend-developers, designers, maintainers | ADR-015: 全面改用 `[data-theme]` 單軌 dark mode，移除 Tailwind `dark:` 變體 |
| `docs/adr/016-conf-d-directory-hierarchy-mixed-mode.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-016: conf.d/ 目錄分層 + 混合模式 + 遷移策略 |
| `docs/adr/017-defaults-yaml-inheritance-dual-hash.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-017: _defaults.yaml 多層繼承與雙雜湊熱重載 |
| `docs/adr/018-profile-as-directory-default.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-018: Profile-as-Directory-Default |
| `docs/adr/019-planning-ssot.md` | Platform Engineers, contributors, ai-agents | ADR-019: 計畫追蹤的單一來源 — 各條目自帶 frontmatter，索引自動產生 |
| `docs/adr/020-tenant-federation.md` | Platform Engineers, contributors | ADR-020: 租戶把自己的指標拉回自家系統 — 用現成的標籤注入代理，不自寫端點 |
| `docs/adr/021-tenant-log-query-federation.md` | Platform Engineers, contributors | ADR-021: 租戶在平台上查自己的日誌 — 平台只管查詢授權，日誌進入端另以契約約束 |
| `docs/adr/022-dev-auth-bypass-four-layer-containment.md` | Platform Engineers, contributors | ADR-022: tenant-api Dev-Auth Bypass — Local-Dev Identity Substitute, Five-Layer Containment |
| `docs/adr/023-write-plane-single-writer-invariant.md` | Platform Engineers, contributors | ADR-023: tenant-api 的寫入只能有一個寫者，讀取可以水平擴展 |
| `docs/adr/024-version-aware-threshold-via-dimensional-label.md` (.en.md) | Platform Engineers, contributors, SREs | ADR-024: 宣告式 Dimensional 告警引擎 — Version-Aware Thresholds + Custom Alerts |
| `docs/adr/025-alerting-plane-self-liveness.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-025: 告警平面自我存活性 — 讓告警系統能偵測自己的死亡 |
| `docs/adr/026-node-maintenance-liveness-suppression.md` | Platform Engineers, SREs | ADR-026: Node/Cluster 維護告警抑制 — 不需要子系統 |
| `docs/adr/027-tenant-api-caller-identity.md` (.en.md) | Platform Engineers, contributors | ADR-027: tenant-api 的呼叫端身分只在自己的 pod 內建立，網路上不轉送人類身分 |
| `docs/adr/028-federation-revocation-tamper-evidence.md` | Platform Engineers, 安全合規, SREs | ADR-028: 偵測聯邦 token 撤銷被偷偷撤回 — 以叢集外的日誌對帳為主 |
| `docs/adr/029-custom-alert-cross-tenant-query-scoping.md` | Platform Engineers, 安全合規, SREs | ADR-029: 租戶自訂告警跨租戶查詢隔離 — 編譯期邊界中和為主、評估期 ruler 隔離延後 |
| `docs/adr/030-decision-layer-migration-validation.md` | Platform Engineers, contributors | ADR-030: 告警遷移驗證：注入人造故障，量新規則接住多少 |
| `docs/adr/031-slo-burn-rate-recipe.md` | Platform Engineers, SREs, domain-experts | ADR-031: slo_burn_rate recipe — 宣告式 SLO 告警編譯 |
| `docs/adr/032-paired-interleaved-bench-measurement.md` | Platform Engineers, contributors | ADR-032: 夜跑效能監測改用成對交錯量測，取代跨夜滑動錨點 |
| `docs/adr/033-ops-execution-plane-interface.md` | Platform Engineers, SREs | ADR-033: 與運維執行平面的協同介面 — MariaDB 計畫性作業 |
| `docs/adr/034-legal-value-as-fallback.md` | Platform Engineers, SREs, contributors | ADR-034: 合法值不得同時當作無法辨識時的 fallback |
| `docs/adr/035-tenant-id-single-source.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-035: tenant id 合法字元集的單一來源 |
| `docs/adr/036-single-parser-effective-config.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-036: conf.d 只解析一次：YAML 由 Go 讀，路由與 policy 由產生器判 |
| `docs/adr/037-config-diff-compares-rendered-output.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-037: config-diff 改為比較渲染結果 |
| `docs/adr/038-unread-keys-judged-by-readers.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-038: 沒有讀取端讀的鍵以實測判定，保留鍵由一份登錄表宣告 |
| `docs/adr/039-bench-acceptance-ledger.md` (.en.md) | Platform Engineers, contributors | ADR-039: 刻意付出的效能成本寫進 repo 裡的接受帳本，由 bench 閘門核對實測 |
| `docs/adr/040-partition-owner-join.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-040: 共用資料庫的分區由資料庫擁有者交給其他租戶，規則評估時以 join 移轉租戶 |
| `docs/adr/041-explicit-instant-for-time-dependent-config.md` (.en.md) | Platform Engineers, contributors | ADR-041: 依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘 |
| `docs/adr/042-immutable-configmap-shards.md` (.en.md) | Platform Engineers, SREs, contributors | ADR-042: 設定拆成多個不可變 ConfigMap，以滾動重啟換設定 |
| `docs/adr/100-gauge-ratio-recipe.md` (.en.md) | Platform Engineers, SREs, domain-experts | ADR-100: gauge_ratio recipe — 兩個 gauge 的當下比值，逐實例或以租戶總和判定 |
| `docs/adr/101-change-recipe.md` (.en.md) | Platform Engineers, SREs, domain-experts | ADR-101: change recipe — gauge 在一段時間內的變化量，以差值或比例判定 |
| `docs/alerting-best-practices.md` (.en.md) | SREs, Platform Engineers | Actionable 之後：從告警決策到自動化動作的冪等光譜 |
| `docs/alerting-design-fundamentals.md` (.en.md) | SREs, Domain Experts (DBA), Tenants | 告警該響之前：從資源飽和到症狀導向的告警設計 |
| `docs/alerting-slo-error-budget.md` (.en.md) | SREs, Domain Experts (DBA), Tenants | 多嚴才算嚴：用 SLO 與錯誤預算決定告警門檻 |
| `docs/api/README.md` (.en.md) | Platform Engineers, SREs | Threshold Exporter API Reference |
| `docs/api/tenant-api-hardening.md` (.en.md) | platform-ops, sre, security | Tenant API Hardening (v2.8.0) |
| `docs/architecture-and-design.md` (.en.md) | Platform Engineers, SREs, decision-maker | 架構與設計 — 動態多租戶警報平台技術白皮書 |
| `docs/benchmarks.md` (.en.md) | Platform Engineers, SREs, decision-maker | 性能基準 (Performance Benchmarks) |
| `docs/cheat-sheet.md` (.en.md) | All | da-tools Quick Reference |
| `docs/cli-reference.md` (.en.md) | Platform Engineers, SREs, DevOps, Tenants | da-tools CLI Reference |
| `docs/cross-tenant-configmap-hardening.md` (.en.md) | Platform Engineers, SREs, 安全合規 | 跨租戶 ConfigMap 硬化基線（operator RBAC + off-cluster 稽核） |
| `docs/custom-rule-governance.md` (.en.md) | Platform Engineers | 多租戶客製化規則治理規範 (Custom Rule Governance Model) |
| `docs/design/config-driven.md` (.en.md) | Platform Engineers, DevOps | Config-Driven 架構設計 — 三態配置、動態路由、Tenant API |
| `docs/design/high-availability.md` (.en.md) | Platform Engineers, DevOps | 高可用性 (HA) 設計 — 副本、PDB、防雙倍計算 |
| `docs/design/README.md` (.en.md) | Platform Engineers, DevOps | 設計深潛導覽 — 架構 spoke 文件 |
| `docs/design/recipe-would-fire-preview.md` (.en.md) | Platform Engineers, Domain Experts (DBA), SREs | Recipe 預覽設計 — 填完當場確認告警會不會觸發 |
| `docs/design/roadmap-future.md` (.en.md) | Platform Engineers, DevOps | 未來擴展路線 — K8s Operator、Design System、Auto-Discovery 等 |
| `docs/design/rule-packs.md` (.en.md) | Platform Engineers, DevOps | Rule Packs 與 Projected Volume 架構 |
| `docs/design/runtime-canary.md` (.en.md) | Platform Engineers, SREs | Runtime Canary 設計 — 自訂告警編譯管線的端到端活性保證 |
| `docs/getting-started/decision-matrix.md` (.en.md) | Platform Engineers | Deployment Decision Matrix |
| `docs/getting-started/for-decision-makers.md` (.en.md) | decision-maker | 決策者 / 主管評估指南 |
| `docs/getting-started/for-domain-experts.md` (.en.md) | Domain Experts (DBA) | Domain Expert (DBA) 快速入門指南 |
| `docs/getting-started/for-platform-engineers.md` (.en.md) | Platform Engineers | Platform Engineer 快速入門指南 |
| `docs/getting-started/for-tenants.md` (.en.md) | Tenants | Tenant 快速入門指南 |
| `docs/getting-started/README.md` | All | 快速入門 — 角色導引 |
| `docs/glossary.md` (.en.md) | All | 術語表 |
| `docs/governance-security.md` (.en.md) | Platform Engineers, 安全合規 | 治理、稽核與安全合規 |
| `docs/grafana-dashboards.md` (.en.md) | Platform Engineers, SREs, DevOps | Grafana Dashboard 導覽 |
| `docs/index.md` (.en.md) | All | Dynamic Alerting Platform — 首頁 |
| `docs/integration/alerting-plane-self-liveness.md` (.en.md) | Platform Engineers | 告警平面自我存活性 — Watchdog + 外部 Dead-Man's-Switch（Operator 指南） |
| `docs/integration/byo-alertmanager-integration.md` (.en.md) | Platform Engineers, SREs | BYO Alertmanager 整合指南 |
| `docs/integration/byo-prometheus-integration.md` (.en.md) | Platform Engineers, SREs | Bring Your Own Prometheus (BYOP) — 現有監控架構整合指南 |
| `docs/integration/deployment-sizing.md` (.en.md) | Platform Engineers, SREs, DevOps | 部署容量規劃指南 |
| `docs/integration/federation-integration.md` (.en.md) | Platform Engineers | Federation Integration Guide |
| `docs/integration/gitlab-ce-sso.md` (.en.md) | Platform Engineers, SREs | GitLab CE SSO 整合指南 |
| `docs/integration/gitops-deployment.md` (.en.md) | Platform Engineers, DevOps | GitOps 部署指南 |
| `docs/integration/operator-alertmanager-integration.md` (.en.md) | Platform Engineers | Operator Alertmanager 整合指南 |
| `docs/integration/operator-gitops-deployment.md` (.en.md) | Platform Engineers | Operator GitOps 部署指南 |
| `docs/integration/operator-prometheus-integration.md` (.en.md) | Platform Engineers | Operator Prometheus 整合指南 |
| `docs/integration/operator-shadow-monitoring.md` (.en.md) | Platform Engineers | Operator Shadow Monitoring 策略 |
| `docs/integration/prometheus-operator-integration.md` (.en.md) | Platform Engineers | Prometheus Operator 整合手冊（Hub） |
| `docs/integration/README.md` (.en.md) | Platform Engineers, SREs, DevOps | 整合指南導覽 — 依你現有的監控架構選讀 |
| `docs/integration/synthetic-probe-interop.md` (.en.md) | Platform Engineers, SREs | 合成探測對接 (Synthetic-Probe Interop) — 用你現有的探測器驗證端到端投遞 |
| `docs/integration/tenant-federation.md` | Platform Engineers, SREs | Tenant Federation Integration Guide |
| `docs/integration/tenant-log-query.md` | Platform Engineers, SREs | Tenant Log Query Integration Guide |
| `docs/integration/troubleshooting-checklist.md` (.en.md) | SREs, on-call, Platform Engineers, migration-engineers | Troubleshooting Checklist |
| `docs/integration/victoriametrics-integration.md` (.en.md) | Platform Engineers, SREs, vm-operators | VictoriaMetrics 整合指南 |
| `docs/interactive-tools.md` (.en.md) | All | 互動式工具 |
| `docs/migration-engine.md` (.en.md) | Platform Engineers, DevOps | AST 遷移引擎架構 |
| `docs/migration-guide.md` (.en.md) | Tenants, DevOps, Platform Engineers, SREs | Migration Guide — 遷移指南 |
| `docs/migration-toolkit-installation.md` (.en.md) | Platform Engineers, SREs, customer-ops | Migration Toolkit 安裝指南（da-tools / da-guard） |
| `docs/scenarios/alert-routing-split.md` (.en.md) | Platform Engineers | 場景：同一 Alert、不同語義 — Platform/NOC vs Tenant 雙視角通知 |
| `docs/scenarios/flat-to-conf-d-cutover-decision.md` (.en.md) | platform-ops, sre | Flat → conf.d/ Cutover Decision Guide |
| `docs/scenarios/gitops-ci-integration.md` (.en.md) | Platform Engineers | 場景：GitOps CI/CD 整合指南 |
| `docs/scenarios/hands-on-lab.md` (.en.md) | Platform Engineers, Tenants | 動手實驗：從零到生產告警 |
| `docs/scenarios/incremental-migration-playbook.md` (.en.md) | Platform Engineers, SREs | 場景：漸進式遷移 Playbook |
| `docs/scenarios/manage-at-scale.md` (.en.md) | Platform Engineers, operator, DevOps | 場景：千租戶規模管理 |
| `docs/scenarios/multi-cluster-federation.md` (.en.md) | Platform Engineers | 場景：多叢集聯邦架構 — 中央閾值 + 邊緣指標 |
| `docs/scenarios/multi-domain-conf-layout.md` (.en.md) | Platform Engineers, operator, DevOps | 場景：多域名階層式配置 — conf.d/ 目錄結構重構（v2.7.0） |
| `docs/scenarios/multi-system-migration-playbook.md` (.en.md) | Platform Engineers, SREs, architects | Multi-System Migration Playbook |
| `docs/scenarios/README.md` | All | 場景指南導覽 |
| `docs/scenarios/shadow-audit.md` (.en.md) | Platform Engineers, Tenants | 場景：Shadow Audit — 告警品質評估 |
| `docs/scenarios/shadow-monitoring-cutover.md` (.en.md) | Platform Engineers, SREs, DevOps, Tenants | 場景：Shadow Monitoring — 從告警健康評估到全自動切換 |
| `docs/scenarios/staged-adoption-guide.md` (.en.md) | Platform Engineers, SREs, tenant-admins | Staged Rule Adoption Lifecycle |
| `docs/scenarios/tenant-lifecycle.md` (.en.md) | All | 場景：租戶完整生命週期管理 |
| `docs/scenarios/verified-scenarios.md` (.en.md) | Platform Engineers, SREs, decision-maker | 驗證場景與平台行為 (Verified Scenarios) |
| `docs/scenarios/version-aware-thresholds.md` (.en.md) | tenant-admins, Platform Engineers, SREs | Version-Aware Thresholds — 版本感知閾值使用攻略 |
| `docs/schemas/migration-state.md` | Platform Engineers, SREs, automation | Migration State Schema (.da/migration-state.json) |
| `docs/schemas/README.md` | Platform Engineers, Tenants | JSON Schema Reference |
| `docs/shadow-monitoring-sop.md` (.en.md) | SREs, Platform Engineers | Shadow Monitoring SRE SOP |
| `docs/troubleshooting.md` (.en.md) | Platform Engineers, SREs, Tenants | 故障排查與邊界情況 |
| `docs/vcs-integration-guide.md` | Platform Engineers | VCS 整合指南 — GitHub / GitLab / 自託管實例 |
| `docs/internal/doc-map.md` | AI Agent | 本文件（文件導覽總表） |
| `docs/internal/tool-map.md` | AI Agent | 工具導覽（自動生成） |
| `docs/schemas/tenant-config.schema.json` | All | Tenant YAML JSON Schema（VS Code 自動補全） |
| `rule-packs/README.md` | All | Rule Pack 目錄 + optional 卸載 |
| `rule-packs/ALERT-REFERENCE.md (.en.md)` | Tenants, SREs | Alert 含義 + 建議動作速查 |
| `k8s/03-monitoring/dynamic-alerting-overview.json` | SRE | Grafana Dashboard |
