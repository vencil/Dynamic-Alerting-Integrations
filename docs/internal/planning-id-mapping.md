---
title: "Planning ID Mapping — Legacy → TRK Redirect"
tags: [internal, dx, planning, redirect]
audience: [contributors, ai-agents]
version: v2.9.0
lang: zh
---

# Planning ID Mapping — Legacy → TRK Redirect

> **本文件用途**：[ADR-501](../adr/501-one-source-for-planning-items.md) 把舊的 `TECH-DEBT-NNN` / `TD-NN` / `HA-NN` / `REG-NNN` 四個 namespace 統一為單一 `TRK-NNN`。本文是 **redirect 表**：當你在 commit / PR / 文件 / external citation 看到舊 ID，到這裡查對應的現代 `TRK-NNN`。
>
> **這不是 backlog**，只是 ID 翻譯表。Backlog 本體（current status / pr_ref / owner）放在各自 source frontmatter，最終透過 `scripts/tools/dx/generate_planning_index.py`（issue [#379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/379) chunk 2a）匯出 `planning-index.md`。

## Namespace 政策回顧

| Namespace | 用途 | v2.8.1-dx-interim 後狀態 |
|---|---|---|
| **TRK-NNN** | 統一 debt / regression / dx tracking | **唯一新增進入點**（v2.8.1+ 一律 TRK） |
| **ADR-NNN** | 架構設計決策史 | 保留（不參與本 mapping）|
| **S#NNN** | Sprint planning ledger | 保留（不參與本 mapping）|
| ~~`TECH-DEBT-NNN`~~ | (legacy) | 凍結；本表查對應 TRK |
| ~~`TD-NN`~~ | (legacy 簡寫) | 凍結；本表查對應 TRK |
| ~~`HA-NN`~~ | (legacy) | 凍結；本表查對應 TRK |
| ~~`REG-NNN`~~ | (legacy) | 凍結；本表查對應 TRK |

## 編號分區

為了讓 grep / review 一眼可辨原 namespace，TRK 編號採三段分區：

| 區段 | 來源 | 範例 |
|---|---|---|
| **TRK-001 ~ TRK-099** | `HA-N` 序列 | `HA-11` → `TRK-011` |
| **TRK-100 ~ TRK-199** | `REG-NNN` 序列 | `REG-004` → `TRK-104` |
| **TRK-200 ~ TRK-299** | `TECH-DEBT-NNN` / `TD-NN` 序列 | `TECH-DEBT-005` → `TRK-205`、`TD-022` → `TRK-222` |
| **TRK-300 ~ TRK-392** | post-migration 手工配號（已凍結，見下方 TRK-300+ 區段） | — |
| **TRK-1000 +** | **新條目：追蹤 issue 的號碼**（[ADR-501](../adr/501-one-source-for-planning-items.md)，#2106） | issue #2150 → `TRK-2150` |

> ⛔ TRK-001～392 的各區段全部凍結：區段裡的空號不是「下一個可用號」，不要補洞配號。

> `TECH-DEBT-NNN` 與 `TD-NN` 是同一個 namespace 的長短形（v2.7.x 之後簡寫為 `TD-`，數字編號連續），同號 alias 合併到同一個 TRK：`TECH-DEBT-022` ≡ `TD-022` → `TRK-222`。
>
> 字母 suffix（e.g. `TD-030a`, `TD-030z`, `TD-032e`）保留，遷移為 `TRK-230a`, `TRK-230z`, `TRK-232e`。

## Mapping 表

### HA-N → TRK-001 ~ 018（DX hardening / automation tracking）

SOT 在 [`dx-tooling-backlog.md`](dx-tooling-backlog.md)。

| Legacy | TRK | 主題 |
|---|---|---|
| HA-1 | TRK-001 | `check_noqa_hygiene.py` noqa/nosec 必要性驗證 |
| HA-2 | TRK-002 | `make test-impact` 變更影響測試自動縮減 |
| HA-3 | TRK-003 | Pre-commit hook CI gate |
| HA-4 | TRK-004 | Lint tool self-test framework（negative fixtures）|
| HA-5 | TRK-005 | `check_test_isolation.py` 測試隔離驗證 |
| HA-6 | TRK-006 | Skip budget CI gate |
| HA-7 | TRK-007 | Lint test coverage 補齊 |
| HA-8 | TRK-008 | CI ignore 文件化與 test-map 更新 |
| HA-9 | TRK-009 | Coverage source 一致性 lint |
| HA-10 | TRK-010 | Flake 自動重試 CI Policy |
| HA-11 | TRK-011 | Fake-Clock 注入（根因修復 Go 時間相依測試）|
| HA-12 | TRK-012 | ADR / 內部連結檔名一致性 Lint |
| HA-13 | TRK-013 | Spoke 文件 Freshness Gate |
| HA-14 | TRK-014 | FUSE-side Git Write 防護 Wrapper |
| HA-15 | TRK-015 | Session 起手式 PATH+PATHEXT Smoke Test |
| HA-16 | TRK-016 | CHANGELOG 計數一致性 Lint |
| HA-17 | TRK-017 | Desktop Commander 長命令 Watchdog Wrapper |
| HA-18 | TRK-018 | `engineering:testing-strategy` Skill 驅動的測試設計還債 |

### REG-NNN → TRK-101 ~ 199（產品 / portal regression registry）

> `known-regressions.md` 於 [Session #16 radical-delete policy phantom-deleted](../CHANGELOG.md)，REG 條目分散於各 PR commit / playbook 引用。

| Legacy | TRK | 主題 |
|---|---|---|
| REG-001 | TRK-101 | (reserved placeholder — 從未實際登錄) |
| REG-003 | TRK-103 | 互動版 changelog 頁缺 v2.1-v2.6 timeline（v2.8.0 resolved；該頁已刪除，版本歷程只在 [`CHANGELOG.md`](../CHANGELOG.md)）|
| REG-004 | TRK-104 | portal-safe hrefs：絕對根路徑 `href="/foo"` 在 portal sub-path 部署會 404；`assertNoAbsoluteRootHrefs` helper 防守 |

### TECH-DEBT-NNN / TD-NNN → TRK-201 ~ 299（platform tech debt）

| Legacy | TRK | 主題 |
|---|---|---|
| TECH-DEBT-001 | TRK-201 | (early-era debt tracking) |
| TECH-DEBT-002 | TRK-202 | (early-era) |
| TECH-DEBT-003 | TRK-203 | (early-era) |
| TECH-DEBT-005 | TRK-205 | palette 殘留導致 dark mode 斷層（ADR-500 cited）|
| TECH-DEBT-006 | TRK-206 | scrollable container axe-core a11y |
| TECH-DEBT-007 | TRK-207 | design-system token canonical 值校正（次要文字 `#475569`）|
| TECH-DEBT-008 | TRK-208 | form element accessible name CRITICAL violation |
| TECH-DEBT-009 | TRK-209 | (dev-rules 縮寫引用 `-009` — early-era) |
| TECH-DEBT-010 | TRK-210 | (early-era) known-regressions registry parser 相關 |
| TECH-DEBT-011 | TRK-211 | (dev-rules 縮寫引用 `-011` — Day 5 runtime axe a11y violation) |
| TECH-DEBT-012 | TRK-212 | (dev-rules 縮寫引用 `-012` — 同上) |
| TECH-DEBT-016 | TRK-216 | MetricCard subStyle 雙背景 dark mode |
| TECH-DEBT-017 | TRK-217 | WatchLoop time.Sleep flake → FakeClock 結構性修復（v2.8.0 PRs #363–#369）|
| TECH-DEBT-018 | TRK-218 | tenant-api async path 測試補洞（[issue #223](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/223)）|
| TECH-DEBT-019 | TRK-219 | tenant-api WebSocket hub housekeeping（含後續可被刪除的 dead-path 標記）|
| TECH-DEBT-020 | TRK-220 | Playwright axe-core a11y spec 從 6 條擴展到 23 條（[issue #225](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/225)；tenant-manager / saved-views 等多個面板的 WCAG 2.1 掃描皆屬此擴展）|
| TECH-DEBT-021 | TRK-221 | `make api-docs` Makefile target / tenant-api swag → OpenAPI spec pipeline（v2.8.0 [#226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/226)）|
| TECH-DEBT-022 ≡ TD-022 | TRK-222 | schemathesis 契約測試（[issue #231](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/231)）|
| TD-024 | TRK-224 | tenant-api taskmanager / authz 測試以 `pollUntilTerminal` 取代 50ms blind sleep（async terminal-state assertion）|
| TECH-DEBT-026 | TRK-226 | nightly Go race detector `-count=10`（[issue #235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/235)；`.github/workflows/nightly-race.yaml`）|
| TD-028 ≡ TECH-DEBT-028 | TRK-228 | `/api/v1/me` JSON wire shape nil-vs-empty-array drift（[issue #242](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/242)）|
| TD-029 ≡ TECH-DEBT-029 | TRK-229 | (historic alias slot; 0 current code refs — 保留供舊 PR / commit message 引用對應) |
| TD-030 ≡ TECH-DEBT-030 | TRK-230 | Portal ESM build + Vitest（[issue #247](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/247) Option C sweep）|
| TD-030a | TRK-230a | sub-PR a — foundation |
| TD-030b | TRK-230b | sub-PR b — first wave migration |
| TD-030c | TRK-230c | sub-PR c — `_common/components/` ESM exports（EmptyState、ErrorBoundary 等）|
| TD-030e | TRK-230e | sub-PR e — cicd-setup-wizard fixtures + generators ESM exports（後在 TD-030z 移除）|
| TD-030f | TRK-230f | sub-PR f — `AlertPreviewTab` / `glossary.jsx` ESM imports（jsx-loader `transformImports` 改寫為 window read）|
| TD-030z | TRK-230z | sub-PR z — `jsx-loader.html` 最終下架 |
| TD-031 | TRK-231 | (historic; 0 current code refs — 保留供舊 PR / commit message 引用對應) |
| TD-032 | TRK-232 | Portal E2E coverage push（v2.8.0 LL）|
| TD-032a | TRK-232a | sub-PR a — `check_portal_bundle_size.py` lint（post TD-030 Option C migration）|
| TD-032b | TRK-232b | sub-PR b — cicd-setup-wizard generators property + unit tests |
| TD-032c | TRK-232c | sub-PR c — Alert Noise Analyzer / Alert Simulator E2E smoke specs |
| TD-032d | TRK-232d | sub-PR d — Migration ROI Calculator / Migration Dry-Run Simulator E2E smoke specs |
| TD-032e | TRK-232e | sub-PR e — debug iteration |
| TD-033 | TRK-233 | PR-E rebuild ESM dist regression（chunk-split eval order）|
| TD-034 | TRK-234 | （配對 TRK-233 codify S6 規則）|
| TD-035 | TRK-235 | `skipA11y: true` debt 藏起來，audit 顯示 13/17 多餘 |
| TD-036 | TRK-236 | pre-commit hook（Plan C）擋 `^const \w+\s*=\s*window\.__\w+\s*;` |
| TD-037 | TRK-237 | pre-commit hook S6 — 禁 module-scope `const X = window.__X;` no-fallback reads（hook id `window-x-no-fallback-check`，entry `check_window_x_no_fallback.py`；TRK-236 為前身 draft "Plan C"，已收編於此 hook）|
| TD-038 | TRK-238 | Visual regression baseline 擴張 — Playwright `toHaveScreenshot` 5 staged baselines（Plan A 跨類別覆蓋）|
| TD-039 | TRK-239 | `check_dist_source_consistency.py`（#3738 隨 dist 移出 git 一併刪除）+ `check_skip_a11y_justification.py`（後者的 **docstring 仍寫 `TD-039`** — 它也是 `tool-map.md` 自動生成的來源；tool-map 因此沿用 `TD-039`。重寫 docstring 會牽動 `check_skip_a11y_justification.py` 的 `RE_JUSTIFICATION = r"//\s*skipA11y:\s*TD-\d+\b"` 正則 + 所有 E2E spec 內已存在的 `// skipA11y: TD-040 ...` 註解；留待 chunk 2b 引入新 lint 時一併處理）|
| TD-040 | TRK-240 | `// skipA11y: TD-040` justification ID（同上，docstring + 正則 + spec 註解整套留待 chunk 2b）|
| TD-042 ≡ TECH-DEBT-042 | TRK-242 | monorepo restructure — portal source 從 `docs/*` 遷至 `tools/portal/*`；`.pre-commit-config.yaml` file-hygiene exclude 也帶有此標（`check_dist_source_consistency.py` 曾帶，已於 #3738 刪除）|

### TRK-300+ — post-migration 新分配（無 legacy 對映）

> 此區段**不是 redirect**（無舊 ID 來源），而是 v2.8.1+ 直接以 `TRK-NNN` 新登錄的 tracking entry 索引。backlog 本體（status / owner / pr_ref）在各 issue body + frontmatter；本表給 `TRK ↔ GitHub issue` 快查。
>
> ⛔ **本表凍結在 TRK-392，不再新增列。** 新條目一律 `TRK-<issue 號>`（issue #2150 → `TRK-2150`），號碼本身就指向 issue，不需要登記，也不會撞號（[ADR-501](../adr/501-one-source-for-planning-items.md) §編號政策）。**不要**再看本表取「下一號」，也不要再加列：表上沒有的三位數新號、以及凍結時表上沒有的任何列（含補 legacy 區段的洞），都會被 `check_trk_index_coverage.py` 擋下。

| TRK | Issue | 主題 | Epic |
|---|---|---|---|
| TRK-300 | [#570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/570) | AI Tooling Hardening（epic：AI agent 與 Vibe 規則體系交界系統性問題收斂） | — |
| TRK-301 | [#571](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/571) | Plugin prune + CLAUDE.md skill 優先級宣告 | TRK-300 |
| TRK-302 | [#572](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/572) | High-freq feedback 提升進 CLAUDE.md root | TRK-300 |
| TRK-303 | [#573](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/573) | Adversarial self-review 第 6 lens — Mermaid / C4 drift | TRK-300 |
| TRK-304 | [#574](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/574) | Hook/Skill 邊界稽核矩陣（`hook-vs-skill-coverage.md`） | TRK-300 |
| TRK-305 | [#575](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/575) | `vibe-subagent-review` skill — IaC-aware blast radius（complements #448） | TRK-300 |
| TRK-306 | [#576](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/576) | `vibe-release` skill — extends #474 Layer 3 | TRK-300 |
| TRK-307 | [#577](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/577) | `audit_rules_drift.py` + 季度 cron（rule compaction） | TRK-300 |
| TRK-308 | [#578](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/578) | `vibe-brainstorm` skill（deferred → post-ADR-404） | TRK-300 |
| TRK-309 | [#579](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/579) | Upstream skill-system FR tracker（Anthropic / Cowork；backlog，無 milestone） | TRK-300 |
| TRK-310 | [#581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/581) | epic #570 收尾 — CLAUDE.md 瘦身 + 淨 token 核算 | TRK-300 |
| TRK-311 | [#592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/592) | Container SAST Layer 1 — Dockerfile（hadolint + Vibe wrapper + .dockerignore） | [#448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) |
| TRK-312 | [#593](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/593) | Container SAST Layer 2 — Helm template security（kube-linter dual-mode + rationale wrapper） | [#448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) |
| TRK-313 | [#594](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/594) | Container SAST Layer 3 — Helm values secret-shape lint | [#448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) |
| TRK-314 | [#595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/595) | Container SAST Layer 4 stub + CI integration + branch protection | [#448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) |
| TRK-315 | [#596](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/596) | Container SAST — hybrid-policy codify + consolidated baseline + epic closure | [#448](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/448) |
| TRK-316 | [#609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/609) | Tenant Log Query Federation — authz-plane-only, ingestion-decoupled（[ADR-405](../adr/405-tenants-query-their-own-logs-on-the-platform.md) 實作 epic, Phase 1 b → v2.10.0） | — |
| TRK-317 | [#670](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/670) | [Epic] GitOps 寫入平面 resilience hardening（ADR-304，PR [#669](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/669)） | — |
| TRK-318 | [#671](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/671) | WritePR 本地 base stale → 共享檔 silent data loss（鎖內 fetch 方案甲） | TRK-317 |
| TRK-319 | [#672](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/672) | Circuit Breaker GitHub secondary-rate-limit 403 盲點（`isForgeDegradation` 只判 5xx） | TRK-317 |
| TRK-320 | [#673](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/673) | 寫入鎖 load-shedding semaphore + context-aware 取得（消孤兒寫入） | TRK-317 |
| TRK-321 | [#674](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/674) | SSE sync-on-reconnect 前端契約（at-most-once 廣播缺口；Portal track, deferred；SSE 事件流已移除，[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)，前提不再存在） | — |
| TRK-322 | [#675](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/675) | SIGTERM 優雅關機 SSE shutdown 廣播（reconnect storm；Portal track, deferred；SSE 事件流已移除，[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)，前提不再存在） | — |
| TRK-323 | [#676](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/676) | （wontfix / not planned）special-file 左移驗證 — da-guard CI gate + handler 已覆蓋 | — |
| TRK-324 | [#677](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/677) | 幽靈副本：滾動更新交疊多寫者（Recreate now-fix / Lease deferred） | TRK-317 |
| TRK-325 | [#678](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/678) | 讀寫拆分部署（CQRS）+ read-only enforcement 模式（deferred、**已關閉**；RFC dup [#788](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/788)；re-trigger codify 成 alert `TenantApiReadHANeeded`（訊號為同時呼叫者數 `tenant_api_rate_limit_active_callers`，#4967），見 ADR-304 §讀寫拆分部署） | TRK-317 |
| TRK-326 | [#751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/751) | Custom-alert `for` divergence：`for` 納 recipe_id slug + schema enum（向量化靜默覆蓋 P0） | [#741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/741) |
| TRK-327 | [#936](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/936) | Raw-mode forecast 缺現值防抖動地板（anti-flap floor）— defer-with-trigger（Gemini Day-2 review；ratio 模式已有 `_FORECAST_CURRENT_BAND`，raw 模式 out-of-scope at GA） | [#741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/741) |
| TRK-328 | [#964](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/964) | VM parity gate count/time masking — rogue-check 只比 `(alert,direction)` 集合、漏既有分歧惡化成更多 failing assertion（gate-hardening；count-vs-time-vs-tolerance 設計取捨；defer-with-trigger 提議；#958 Gemini ext-review ①） | [#947](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/947) |
| TRK-329 | [#978](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/978) | percent-render 範式守門 — renderer↔fixture 耦合 lint + 慣例 codify（`*100`/`humanizePercentage` 混用防呆、防 8500% 誤渲染；defer-with-trigger；#975 Gemini ext-review 盲區①） | [#947](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/947) |
| TRK-330 | [#985](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/985) | `TenantHAReplicasDegraded` or-LHS masking — 兩臂 `max by(tenant)` label set 相同、SS+Deploy 同時降級只見 StatefulSet（不漏 page、傷 triage 可見度；修法＝`or` 前注入 `workload_kind` label + mutation 回歸案；#982 Gemini ext-review 點 B） | [#875](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/875) |
| TRK-331 | [#916](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/916) | threshold_recommend 覆蓋缺口：下界 metric 語意分流 + observed-map merge-preserve | [#721](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/721) |
| TRK-332 | [#1070](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1070) | SIGKILL 孤兒 `.tmp` 於 PVC 上累積 — boot-time stale-temp GC（defer-with-trigger；#1069 原子替換 review 揪出；emptyDir 部署自癒、PVC 才會累積；trigger＝conf.d 改用 PVC） | [#670](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/670) |
| TRK-333 | [#1092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1092) | `slo_burn_rate` recipe — 宣告式 SLO burn-rate 告警編譯 feature 線（ADR-105 §11；延後項的觸發條件也在該節） | — |
| TRK-334 | [#1098](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1098) | routes generator tenant 名無 charset 驗證 — parse 期 allowlist fail-loud（matcher 拼接 hardening；**已關閉**，剩餘範圍併入 [#2655](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2655)，由 [ADR-202](../adr/202-single-source-for-the-legal-tenant-id-character-set.md) 收斂：DNS-1123 單一規則、產生器所有模式非零退出） | — |
| TRK-335 | [#1127](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1127) | da-portal modal 關閉時未還原鍵盤焦點（WCAG 2.4.3 Focus Order）— 共用 `useModalFocusTrap` return-focus-on-close（**無 issue，直接以 PR 落地**；#1121 P7b review defer 出） | [#962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/962) |
| TRK-336 | [#1185](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1185) | 補齊本地 gate 覆蓋：CI-only 與單邊 gate 的執行點判準 + 四類確證缺口 | — |
| TRK-337 | [#1189](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1189) | 13 個閾值 key 結構上無法啟用 — `optional_overrides` 到不了 `Defaults`（gate＝`check_threshold_reachability.py`，KNOWN_UNWIRED exit-locked） | — |
| TRK-338 | [#1199](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1199) | ADR-103 severity-dedup 對 kubernetes pack 升級對失效 — 4 對 warning/critical 缺 `metric_group` → 雙發通知（gate＝`check_metric_group_pairs.py`，KNOWN_UNGROUPED exit-locked） | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-339 | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) | [Epic] Rule-Pack 統整治理 — 契約 SSOT × 可達性 × 閾值體質 × 驗證體質（WS1a registry gate、WS2a 孤兒/配對 gate 等 workstreams） | — |
| TRK-340 | [#1203](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1203) | scrape 面選不到 target：tenant-api ×4 + Alertmanager 守護者告警結構性 inert | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-341 | [#1204](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1204) | 12 個孤兒 recording rule — series 有值、無人消費（gate＝`check_orphan_recordings.py`，KNOWN_ORPHANS exit-locked；逐條 disposition 追修） | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-342 | [#1205](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1205) | platform-defaults 繼承路徑 `_custom_alerts` 無深層 schema — 裸 scalar 繞過 #1017 type 鎖 | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-343 | [#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211) | custom 子樹 delivery fail-silent ×2：page-mode 無 delivery 零警示＋fragment 模式缺 custom 子樹 | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-344 | [#1218](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1218) | `init_project` 產生的 `_defaults.yaml` 把 16 個 `*_critical` key 放進 `defaults:` — critical 層只認租戶 override，故該層告警全數不可開火＋每租戶 16 條無人消費的 series | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-345 | [#1219](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1219) | Defaults Impact Guard 從未檢查觸發它的檔案 — shallow clone 使 `git diff` fatal 被 `\|\| true` 吞掉、scope 靜默退回未改動目錄後貼綠（fail-open） | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-346 | [#1231](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1231) | `mysql_cpu` → `mysql_threads_running` 底層 key 改名 — owner 終審推翻 #992 ACCEPTED AS-IS（名字非病灶、但雙 series 並發／`_critical` 防線需實修） | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) |
| TRK-347 | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) | [Epic] ADR-406 federation 撤銷 tamper-evidence 偵測面 revalidation — 偵測鏈路從未端到端驗證（vibe-security-audit re-audit 收斂，5 子項） | — |
| TRK-348 | [#1234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1234) | 撤銷事件從未進入 VictoriaLogs — Vector 不 tail tenant-api，reconciler 恆對帳空集合、三告警恆綠（主控失效） | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) |
| TRK-349 | [#1235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1235) | revoked-set 解析契約：gateway（Lua）與 reconciler（Python）需 byte-exact 一致 + `token_id` charset 驗證（技術細節走私密 advisory） | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) |
| TRK-350 | [#1236](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1236) | `revoked.txt` missing 時 gateway fail-open 不發 log — `FederationGatewayRevocationLoadFailure` 抓不到 ADR 自己點名的攻擊（文件↔碼矛盾） | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) |
| TRK-351 | [#1237](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1237) | reconciler 兩支 LogsQL 查詢無來源限定 — 非權威來源可灌入假訊號（alert fatigue → 偵測失能） | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) |
| TRK-352 | [#1238](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1238) | `FederationRevocationTamperSuspected` `for:5m` 等於 reconcile interval（300s）＋gauge 每輪歸零 → 短窗 un-revoke 結構上不可 page | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) |
| TRK-353 | [#1250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1250) | `check_scrape_reachability` 的 `_up` 後綴 heuristic 誤判平台指標 — `channel_up` 拿不到 sibling 的可達性保護（回填：本列於 TRK-354 一併補上） | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) |
| TRK-354 | [#1269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1269) | 私密 advisory 的發布觸發點：修法已合入但刻意停在 draft 的決策紀錄＋兩個觸發條件＋發布前檢查（`vibe-release` Rule 4 為其自發火機制） | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) |
| TRK-355 | [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273) | 租戶告警也壓 `alert_source: tenant`，讓平台/租戶過濾兩側都是正向匹配（`defer-with-trigger`；#1270 review defer 出） | — |
| TRK-356 | [#1292](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1292) | 目錄層繼承的 `_custom_alerts` 在 exporter 端沒有資料平面 — Python 編譯器做 UNION 繼承、Go 兩個讀取點只吃 `Tenants[tenant]` ⇒ 整棵子樹的 custom 告警 `on(tenant) group_left` 永遠 join 空集合 | — |
| TRK-357 | [#1322](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1322) | 週期輪詢的 reconciler 抓不到短於一輪（300s）的 un-revoke — TRK-352 的鎖存讓「已取樣到的偵測」抵達人，但不改變是否取樣到；事件驅動偵測需同時放寬三道刻意收緊的權限（`defer-with-trigger`） | [#1238](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1238) |
| TRK-358 | [#1366](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1366) | 行尾政策守衛只是 pytest、不是 pre-commit hook — 忘記 `newline=` 本地全綠、要 push 後才從 CI 得知；併進結構相同的 `check_open_encoding.py`（pre-commit `open-encoding-audit` 加 `--strict-line-ending`，commit 當下擋；#1363 review defer 出，Trigger 1／2 成立後動工） | — |
| TRK-359 | [#1439](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1439) | [ADR-502](../adr/502-nightly-performance-monitoring-uses-paired-interleaved-measurement.md) 實作 — 夜跑效能監測改成對交錯量測（三段：量測管線 → 監測器改寫 → 遷移與驗收）；票內收斂六題待決與三個 ADR 未寫的阻塞點 | — |
| TRK-360 | [#1478](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1478) | 多輪修正收斂協議 —— `vibe-converge` skill + `dev/<scope>/ROUNDS.jsonl` 帳本 + `make converge-status`（decidability gate / 跨輪交接契約 / 面積預算 / 輪數上限 5；⚠️ **2026-08-26 修訂**：`CONVERGED` 已刪除且無替代，見 `references/derivation.md` §4.1／§4.2；由 #1411→#1457 六輪鏈的實測導出：三版述詞對同一個資訊上不可判的問題全掛、每輪插入:刪除 43:1〜53:1、作者自審 0 條）（**無 issue，直接以 PR 落地**） | — |
| TRK-361 | [#1481](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1481) | 跨 AI agent 中性 SSOT — `agents/{skills,roles}/` + `AGENTS.md`（AAIF 標準）成為單一真相源，`.claude/**` 降為 `gen_agent_adapters.py` 的生成物 + drift gate；用複製而非 symlink（Windows host 實測 symlink 壞，#1457）（**無 issue，直接以 PR 落地**） | — |
| TRK-362 | [#1485](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1485) | 吸收 superpowers 兩項缺口能力 —— 完成宣稱鐵律升為 always-on 規則（`AGENTS.md` / `CLAUDE.md`）、收 review 紀律進 `vibe-subagent-review`（take/reframe/reject + 修→回覆→resolve 三件套）；刻意不新增第 9 支 skill（**無 issue，直接以 PR 落地**） | — |
| TRK-363 | [#1545](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1545) | `flat_scanner.go` mtime guard 的 2 秒安全窗：批次寫入後每次 `IncrementalLoad` 重算**全部**檔案雜湊，實測 2.6×。⚠️ 開票當日已就地更正一句宣稱過頭的話——本票**不**解釋 #1497 的雙峰方向（補量的資料反駁它：污染更重的 `NoChange` 反而是全集最穩的一群）。缺陷仍在 | ADR-502 / #1497 |
| TRK-364 | [#1557](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1557) | `bench-canary/canary_test.go` 說 sleep canary 是 INFORMATIONAL ONLY 的那一句被多處散文引用，而該引用在 #1439 / TRK-359 的五輪盲審裡漂掉兩次（未標省略又改標點；修一處漏第三處）。修法是把每一處引用逐字釘回 Go 原始碼——去註解前綴扁平化後逐字 `in` 比對，⛔ **只釘這一句**，通用的「所有引用都要對得上來源」是 TRK-365。⚠️ **票內寫的「三處」在開工當下已經過期**：機械枚舉發現 #1536 併入後 `paired_trend_watch.py` 自己就有數處，另有中文改寫式引用從未被計入 ⇒ 站點清單由 `CITATIONS` 明列，每一處各自釘住。⛔ **最後一輪三份獨立盲審（機制／覆蓋稽核／爆炸半徑）導致把「巡邏」那一半整個刪掉**：原本另有一道掃全 repo 的枚舉守衛負責攔「沒登記的新引用站點」，但這個模組**所有**的環境缺陷都來自它（它要 shell out 到 git，分辨「沒有 checkout」與「git 因別的理由失敗」改了三次、每次都新開一個靜默 skip 的洞），它會對一般英文誤觸（往常改的 playbook 加一條無關條目就紅），而覆蓋稽核逐行突變顯示它幾乎沒有被驗到（拿掉命中掃描的任一迴圈、或任一觸發字串，整套仍綠）。失去的是「發現全新且從未登記的站點」，改為人工步驟（`git grep -inE "informational[ -]only" \| grep -i canary`）；票本身要修的「引用從原文漂走」仍然被守住。⛔ **本項最後一輪的結論是「散文才是主要缺陷來源」**：帳本 25 條 finding 有 15 條是散文，其中絕大多數是沒有機械 SSOT、靠記憶重述的數字，已一律從測試檔／CHANGELOG／PR body 刪除，改為可查的程式碼或可自己跑的重現指令。⚠️ **本列同時是補登**：TRK-364 這個號碼此前只活在 #1557 的標題裡，登記表在 TRK-362 與 TRK-369 之間是空的（TRK-363 / 365–368 仍是洞，屬 #1627 範圍） | TRK-359 |
| TRK-365 | [#1558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1558) | 通用「引用必須逐位元對得上來源」守衛：#1439 / TRK-359 的五輪盲審裡**九條修正有五條是同一類**——散文裡被反引號括起來、看起來像原文的字串與來源不符（引用不存在的輸出、漏尾綴、把 stderr 併進 stdout 的表、省略未標、同一句修一處漏另一處）。⛔ **需先 brainstorm 標註慣例，不可直接開工** | ADR-502 |
| TRK-366 | [#1564](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1564) | `converge_status.py` 的 `CONVERGED` 規則會在「什麼都沒審的記帳列」上誤判收斂，4 行帳本可重現。**已隨 [#1573](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1573) 刪除 `CONVERGED` 而消滅**（該票三個缺陷分別消滅／失去承重／被否決）| TRK-360 |
| TRK-367 | [#1571](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1571) | `bench-paired/v1` 是分裂版本：`pair_bench_ratio.py` ↔ `paired_trend_watch.py` 已知六個月沒跟到底，而唯一覆蓋它的測試是假綠的。⛔ 這不是「發現了沒人知道的 bug」——分裂本身早就寫在 `paired_trend_watch.py` 的註解裡，票追的是**沒有機制**這件事 | ADR-502 / TRK-359 |
| TRK-368 | [#1574](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1574) | 沒審任何東西的記帳列會燒掉 `ROUND-CAP` 的預算——**誠實記帳的人受罰**。#1564 的衍生問題，在該票三缺陷消滅後成為唯一沒消失且變 blocking 的一項。⇒ 已落地：只帶 `question` 的記帳列不再花預算 | TRK-360 |
| TRK-369 | [#1593](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1593) | 語言邊界：繁中規範管的是 AI 對人的輸出，repo 工具印給 operator 的字串沿用該工具既有慣例（`dev-rules.md` §9c + `CLAUDE.md` / `AGENTS.md` 措辭對齊）——#1244 的裁決解決了「不要只翻一半」卻沒寫下涵蓋範圍，於是同一條 finding 在每支動到 operator-visible 字串的 PR 上復發（最近一次 #1580）；⚠️ 觸發它的 path instruction 在 CodeRabbit **UI** 側，repo 改不到，故本條不宣稱能單獨終結（**無 issue，直接以 PR 落地**） | — |
| TRK-370 | [#1379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1379) | 客戶文件 ↔ da-tools CLI 契約閘門：產給客戶與教客戶抄的命令，沒有任何機制在驗它們符不符合 da-tools 自己的 argparse 宣告（旗標存在性、預設值、結束碼）。子票 #1380 / #1381 / #1513 / #1619 為內容修正，本條是守衛。⚠️ 本票標題原本掛 `TRK-359`，而那個號碼屬 ADR-502 夜跑對交錯量測（#1439）——本列即為改正 | — |
| TRK-371 | [#1635](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1635) | `bench-baseline.txt` 說不出自己完不完整，所以舊 watchdog 仍會因任何 job 失敗丟掉那一夜（ADR-502 / TRK-359 線；#1626 明白留下的 open gap）。⚠️ **本列是補登**：#1635 開票時把 ID 標為「Proposed，待 maintainer 對 planning SSOT 確認」，而該確認一直沒發生 —— 於是編號只活在 issue body 與交接文件裡，登記表最高停在 TRK-370。⛔ **本列的初稿有一句當場可證偽**：寫的是「#1623 沒有 TRK 編號」，而 #1623 的標題當時就寫著 `TRK-370:`。經盲審查 GitHub API 打掉，改記為下方 TRK-372 那條號碼衝突的處理 | — |
| TRK-372 | [#1623](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1623) | 一個消費者 job 崩掉，會把那一夜的資料從 watchdog 的未來視窗裡刪掉（ADR-502 / TRK-359 線；由 [#1626](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1626) 修一側、其 open gap 由 TRK-371 收尾）。⛔ **本列是一次號碼衝突的裁決紀錄，不只是補登**：#1623 建立於 2026-08-29T12:42Z、標題自掛 `TRK-370`（票內註明「Proposed ID，待 maintainer 對 planning SSOT 確認」，而該確認從未發生）；#1379 則在 **2h22m 後**（15:05Z，PR [#1628](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1628)）由 `TRK-359` 改名為 `TRK-370` 並登記進本表 ⇒ 兩張票同時自稱 TRK-370。⚠️ **裁決讓 #1623 改號而非 #1379，理由是「不讓已 merge 的歷史變假」**：TRK-370 在 #1379 意義下的引用包含**本表**與**已 merge 的 `63d9b03a`**（該 commit 存在的目的就是記錄那次指派）；在 #1623 意義下的引用則全在**未發布的 CHANGELOG `## [Unreleased]`** 內、可直接改。改 #1379 會讓一顆 merged commit 變成假話，改 #1623 不會。⇒ **只改 #1623 的標題，刻意不動它的 body**（GitHub API 取回的 body 帶 HTML entity，原樣寫回會打壞整張票的引號）。**TRK-372 因此已被佔用，新項目自 TRK-373 起** | — |
| TRK-373 | [#1731](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1731) | `bench-probe-write-latency.yaml` 的 Summarize inline python 與 `analyze_probe.py` 是同一份計算的**兩份拷貝**，無任何一致性機制。已知 4 處分歧（校準輪**歧義時的報告方式**——⚠️ 兩邊留下的列等價，早期把它寫成「辨識」差異不準；記錄比對錨定；相關係數最低輪數；NaN 字面呈現），由 [#1716](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1716) 的盲審找到。⭐ 四條的重現指令與兩邊各自的輸出寫在票內；其中前三條是跑出來的，第四條是讀格式化字串比對（票內已分開標注強度）。⚠️ 修法方向是**去重**不是加差分測試——測試只會把重複鎖死 | — |
| TRK-374 | [#1732](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1732) | [`bench-probe-2026-09/README.md`](audit-reports/bench-probe-2026-09/README.md) §四 的反事實 harness 從未被 commit、現已不存在 ⇒ 該節數字無法用該目錄的〈重算〉指令重現。房規先例是 `bench-trend-2026-08/counterfactual.py`。**依賴 TRK-373**：兩份拷貝分歧時「驗的是哪一份」才有答案。#1716 只收窄了宣稱，未補回驗證。⇒ **已落地**：`bench-probe-2026-09/counterfactual.py`，照先例形制、驅動真模組（`load` → `reject` → `render_ci` / `render_archive`），數字從工具**印出來的表**刮回來、不自己算相關係數。最關鍵的一項檢查是 §三 第二欄的直接證據：純 episode 下兩個分量的相關係數**都是約 +1.000**，sd 佔比卻一個只有幾個百分點、一個接近全部。⛔ **舊數字未重現、也沒有試**；新參數另選並印在輸出最前面，舊值與差異說明留在 README §四。⛔ **每一輪修法本身也盲審，每一輪都被打穿（含修法自己帶進來的新洞），最後再補一次整份檔案的盲審**——逐條 finding 與重現指令在 PR [#1795](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1795) 與 CHANGELOG，**本列刻意不重述**（本表的職責是 ID 翻譯，而同一段歷史寫三份已經對不上過一次）。⚠️ **兩個已知盲點不修只寫**：三種形狀都對 round total 單調 ⇒ `corr()` 換成別的保序統計量會整份全過；`level()` / `above()` 的加法偏移**補不了**——原始值從不被印出，而相關係數與 sd 都平移不變 ⇒ 對任何消費者都不可觀測。⇒ owner 裁決後**已接上 `tests/dx/test_counterfactual_harness.py`**：不只斷言跑得過（那會是沒東西能弄紅的綠），同時釘住判別式改壞 ⇒ rc 1、報表讀不出來 ⇒ rc 3 兩種紅分得開，各有對照格；`verify_diff` 在工具或 harness 任一被改時都會選到它。⚠️ 先例 `bench-trend-2026-08/` 仍無任何東西在跑 | — |
| TRK-375 | [#1733](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1733) | probe summary 對格式壞掉的輸入是裸 traceback 而非明確拒收；⛔ 其中一種發生在部分內容已 `tee` 進 `$GITHUB_STEP_SUMMARY` 之後 ⇒ Summary 頁顯示一份印到一半、外觀正常的表，**失敗看起來像成功**。併收跨列 `iters` 不一致不警告、`PROBETAIL` 死碼。⇒ **前兩項已落地**：`load()` 改容錯把壞記錄帶到 `reject()` 裁決、渲染改原子輸出（崩潰只印一行 `::error::`，不留半份）、`iters` 不一致改拒收並涵蓋 `--archive` 的跨檔池化路徑。⇒ **第三小項（`PROBETAIL` 死碼）亦已落地**：解析整段刪除，判準是四種輸入 × 兩種輸出模式逐位元相同；記錄本身仍由 Go 探針產生、仍在存檔裡，只是沒人讀，原處留註解說明下一個人該先加的是**消費者不是解析器**。⚠️ 票給的刪除理由（「會誤導後人」）在 #1731 留下 `DEAD as of writing` 註解後已不成立，改用「死碼要花維護成本」。⚠️ **票寫的行號（`yaml:278`、`py:65-67/127/232`）在 #1731 去重後全部過期**，且 workflow 的 inline python 已不存在——重新定位過。⚠️ **票寫「失敗看起來像成功」需要限定**：job 本來就是紅的（`set -o pipefail`），被騙的是只看 Summary 頁的讀者。⛔ **修正本身引入過兩個缺陷、由盲審逐輪抓到**：校準列缺陷誤拒（回歸）→ 豁免；豁免又造成靜默丟棄 → 具名說出；而那則警告一度印在 Markdown 圍籬內、自己不會渲染成 callout。⭐ 過程中砍掉一個純詞形變化的死分支（單複數）而不是為它養 fixture，並把一個被寫兩遍、分歧結構上觀測不到的述詞改成單一分流 | — |
| TRK-376 | [#1734](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1734) | `bench-probe-write-latency.yaml` 的 `PIPESTATUS` 註解技術理由錯誤（pipefail 下 `$?` 已是管線的失敗狀態），且它守的那三行在 `set -e` 下**是死碼**——探針真失敗時自訂的 `::error::` 永遠不會印。既有債，來自已合併的 [#1678](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1678)，不在 #1716 範圍。⇒ **已落地**：刪掉那段守衛與那句假註解，換成釘住「不要在這裡加 PIPESTATUS/rc 檢查」與「不要拿掉 `set -o pipefail`」的註解，重現指令寫在註解旁邊。⛔ **票裡給的替代寫法（把管線放進 `if !` 條件後讀 `PIPESTATUS[0]`）未採用**：探針成功而 `tee` 失敗時 `PIPESTATUS[0]` 是 **0** ⇒ 訊息說謊且 `exit 0` 讓 step **變綠**，正是 TRK-375 的形狀（重現指令見 CHANGELOG 該條目）。⚠️ **票裡與本列原文寫的「那三行是死碼」不完整，在此更正**：拿掉 `pipefail` 後那段守衛會醒 ⇒ 它只在 `pipefail` 存在時是死的，同時是一層冗餘後備；刪除移走了它，所以新註解把 `pipefail` 一併釘住。⛔ 未新增回歸測試，也不宣稱新增偵測力。同一形狀的第二個實例另開 [#1771](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1771) / TRK-381 | — |
| TRK-377 | [#1737](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1737) | 長期記憶的分層與可攜——把與機器/環境無關的 feedback（B 類跨 repo 認識論原則、C 類本 repo 領域知識）從本機 `~/.claude/**/memory/` 搬進 repo，讓雲端 session 與任何 clone 都拿得到。設計要點：B/C 走不同層（C 用路徑觸發的 nested `CLAUDE.md`、B 用 always-on 指標＋skill 觸發詞）；錨例採「留形狀、刪計數、考古降格成 `Traced To` 連結」三分法。前身 TRK-302（#572）已完整落地但驗收條件明寫封頂 4-6 條，是一次性 batch 而非常設機制。⚠️ 票內原寫的「四份重複」經 PR 1 實查**不成立**（那四處是同族不同規則），已於票內勘誤 | — |
| TRK-378 | [#1741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1741) | squash merge 附加 `Co-authored-by:` 時插入的空行劈開 trailer block，於是 `Refs:` / `Self-Review-Pass-2:` / `Resolves:` 在 `main` 上被 git 丟棄（掃最近 80 顆：70 顆受損，未受損的 10 顆恰好是 GitHub 沒附加 co-author 的那些——資料自帶對照組）。⛔ **作者側沒有寫錯**，劈開發生在 merge。而 `Validate Self-Review-Pass-2 trailer` 跑在 `pull_request`、量的是 merge 前的形狀 ⇒ **它驗的是一個接著會被 merge 摧毀的狀態**，結構上看不到。本票不預設要修：先量「有沒有任何消費端從 merged 之後的 main 讀 trailer」 | — |
| TRK-379 | [#1746](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1746) | 以 subprocess 呼叫工具的測試對 `coverage.py` **完全不可見**（它不追子行程），於是一支測試齊全的工具在 coverage 報表上讀作「從未被 import」——「量不到」被呈現成「量了沒事」。實測（[#1745](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1745) / TRK-373）：`analyze_probe.py` 248 statements，15 個 subprocess 測試 → `No data was collected`，2 個 in-process 測試 → 91.5%；而那 15 個的 intentional-break dogfood 是 8/8，**偵測力在、可見度是 0**。⚠️ 量法本身有坑：`--cov` 給**路徑**時連 in-process 測試都報 `never imported`（壞掉的儀器不是結果），要給**模組名**。⛔ 範圍未定：機械枚舉出 78 個測試檔用 `sys.executable`，但**不宣稱那是 78 個盲點**——另有 98 個檔直接 import，重疊多少沒量，真實受影響集合尚無人產生。⭐ in-process 進入點買到的不只是可見度：實測把 `main()` 改成回傳 `None`，**只有 in-process 那條抓到**（`sys.exit(None)` 即 exit 0，subprocess 介面結構上看不見回傳契約）。⛔ **本列是一次撞號的裁決紀錄**：本項最初也自稱 `TRK-378`，與 [#1741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1741) 相撞。配號當下機械枚舉本表得到「下一個可用 378」，那個讀數在當下為真，但 [#1742](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1742) 隨後把 378 登記給了 #1741。⚠️ **這正是 [#1627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1627) 在講的那個病**（表上有洞 / 讀數會過期 ⇒ 配號會撞），這次是踩在「讀數會過期」那一半。依本表 TRK-372 那列已立下的先例「不讓已 merge 的歷史變假」裁決改號的是本項：#1741 的 TRK-378 已隨 `009e638c` 進 main 並登錄本表，本項當時只存在於未推的 commit、未發布的 CHANGELOG 與該票標題 ⇒ **只改 #1746 的標題，刻意不動它的 body**（同 TRK-372 的處置） | — |
| TRK-380 | [#1757](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1757) | nested `CLAUDE.md` **只有 `Read` 工具會觸發，`Bash` 讀檔不會**（乾淨 subagent 2×2 探針量到），而這個限制原本**只記在 CHANGELOG**——一個歷史載體，決定「要不要推廣到第二棵子樹」時沒有人會去讀它 | TRK-377 |
| TRK-381 | [#1771](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1771) | `scripts/tools/ops/bench_wrapper.sh` 的 `GO_RC="${PIPESTATUS[0]}"` 區塊在該檔的 `set -euo pipefail` 之下**不可達**，那則 `[bench_wrapper] go test exited …` 訊息從來沒印過。TRK-376 / #1734 同一形狀的第二個實例。⇒ **已落地**：owner 裁決走**刪除 + 註解釘住**（不救活——`exit 1` 與逃出去的管線 rc 只在 `go test` 被 SIGKILL 的 **137** 上有差，救活反而有損）。⚠️ 原註解的機制寫錯了：pipefail 取的是**最右邊**的非零不是最左邊（實測 `(exit 5)\|(exit 0)\|(exit 7)\|(exit 0)` → rc 7），已更正。⛔ **「還有沒有第三個實例」仍然沒有機制，這一格與 #1734 相同**：本則落地後全樹真正的 `PIPESTATUS` 讀取點只剩 `weekly-fuzz.yaml` 與 `scripts/ops/run_hooks_sandbox.sh`，兩者都用 `set +e` 包住、是合法用法（重算：`git grep -n 'PIPESTATUS\[' -- '*.sh' '.github/workflows/*'`；⚠️ `bench_wrapper.sh` 那兩行命中是釘住 pipefail 的註解、不是讀取），但那是一次性讀數，下一個新檔不會被任何東西擋。[#1820](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1820) 曾附一支類別級守衛，**owner 裁決移出該 PR**（述詞經多輪對抗式盲審未收斂），改走 inline 豁免制另案處理 | — |
| TRK-382 | [#1845](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1845) | errexit＋pipefail 下讀 `PIPESTATUS`（TRK-376 / TRK-381 同形狀）改由機制守：`scripts/tools/lint/check_pipestatus_errexit.py`（pre-commit `pipestatus-errexit`）。⛔ 它是**檔案級文字判定**，不判可達性（那條路在 #1820 已被打死）；誤紅以行內 `# pipestatus-ok: <why>` 豁免接住，豁免理由無法驗證（#1443 的殘留，不宣稱解掉）。已知界線與兩個方向的測試在工具 docstring 與 `tests/lint/test_check_pipestatus_errexit.py` | — |
| TRK-383 | [#1984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1984) | 只被 subprocess 執行、沒有專屬測試的 pre-commit 閘門是不是活的——owner 裁決先做**存活探針**（只量、不補測試）：逐字跑各支的 pre-commit `entry:`，對種下的違規與合法輸入各量一次 rc。⚠️ 量到兩個不是「死」但與「閘門」字面不符的形狀：`check_open_encoding` 的 hook 當時只帶 `--ci`（設計上 warn-only），偵測到也回 0；`check_ad_hoc_git_scripts` 手動給不可解析的 `--diff-base` 時 `git diff` 失敗被吞成「OK」、rc 0（pre-commit 路徑走 `resolve_diff_base()` 會先驗 ref，不受影響）。後續：`check_open_encoding` 對 `scripts/`、`components/da-tools` 轉阻擋（[#1985](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1985)）；`check_ad_hoc_git_scripts` 另開 [#1987](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1987)；兩份 `open()` 判定器的分歧另開 [#1992](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1992)。探針的違規／合法輸入記在票上，供之後補行為測試時當 fixture | TRK-379 |
| TRK-384 | [#1987](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1987) | diff-only lint 用 `git diff --name-only` 列檔時，把 git 失敗或逾時吞成空清單 ⇒ 印 OK、回 0，「量不到」被呈現成「量了沒事」。顯式 `--diff-base` 會跳過 `resolve_diff_base` 的 ref 驗證，所以不存在的 ref 會直接走到這裡。同一個形狀共有三支：`check_ad_hoc_git_scripts`、`check_bat_ascii_purity`、`check_repo_name`，已改走共用的 `_lint_helpers.diff_changed_paths`，失敗時丟出 `DiffScanError`，由各自的 `main()` 轉成 rc 2。盲審另外抓到同一形狀的既有缺陷：git 會把非 ASCII 路徑加引號跳脫，於是這類檔名的違規被靜默放過；helper 改用 `-z` 一併修掉。逐行型的同族工具（走 `get_diff_added_lines`）在 git 失敗時會退回全檔掃描，判錯方向安全，不在本項範圍 | TRK-383 |
| TRK-385 | [#1992](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1992) | 「`open()` 必須帶 encoding」有兩份判定器，而且各錯一邊：pre-commit `open-encoding-audit` 只認 builtin `open`，會漏掉 `Path.open`；`test_sast.py::test_open_has_encoding` 把任何 `x.open(...)` 都算進去，會誤判 `os.open`、`tarfile.open`。owner 裁決走**寧可漏判**：只留 hook 的判定，刪掉 test_sast 那一份，並手修它獨有的那一個真違規。`Path.open`、`read_text`／`write_text` 因此沒有靜態判定在守，移交 TRK-386 | TRK-383 |
| TRK-386 | [#2005](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2005) | `read_text`／`write_text`／`Path.open` 沒帶 encoding 時，靜態判定（hook、ruff `PLW1514`）都看不到；從語法判定 receiver 型別是已經打死的方向。改用執行期 `EncodingWarning` 當判定依據，只擋產品程式碼；`subprocess(text=True)` 先不納管（owner 裁決）。閘門在 `tests/_encoding_gate.py`，只看得到測試走到的路徑；在子行程裡跑的程式不在內，觸發條件寫在該檔 docstring | TRK-385 |
| TRK-387 | [#2014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2014) | `reword_chain.py` 把 mapping 的最後一項當成新 HEAD，卻不檢查它是不是目標分支的 tip：只列要改的那幾顆時照樣改寫、回 0，後面的 commit 從分支上消失（只能靠 backup tag 救回）。改為在寫入任何 ref 之前比對目標分支的 tip，不符就 exit 2，`--dry-run` 亦同；`--branch ''` 與尚不存在的分支沒有東西會被丟掉，照舊放行。不採「自動把後面的 commit 補成 `-`」：那會替使用者擴大改寫範圍 | TRK-383 |
| TRK-388 | [#2023](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2023) | `check_doc_freshness --check` 把量不到年齡的文件算成新鮮：git 讀不到時間戳時記 unknown 但不影響結果；shallow clone 裡 `git log -1 -- <file>` 對最後修改在邊界之外的文件回邊界 commit，年齡被壓到 clone 深度。owner 裁決採**逐檔判斷**：最後修改的 commit 若列在 `.git/shallow` 就判 unknown，其餘照算；`--check` 有陳舊 exit 1，否則有 unknown exit 2。不採「只要 shallow 就 exit 2」：remote session 永遠是 shallow，會連量得到的文件都丟掉。其後 owner 裁決以年齡判定文件過時不成立，整支工具退役（[#1262](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1262)） | TRK-383 |
| TRK-389 | [#2024](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2024) | `check_ad_hoc_git_scripts` 與 `check_repo_name` 的 diff 掃描把 git 列出的路徑先做 `\` → `/` 替換再拆分。git 的路徑一律以 `/` 分隔，POSIX 上 `\` 是檔名的一般字元，於是根目錄的 `build\evil.bat`、`tests\x.md` 被當成略過目錄下的檔，`scripts\ops\_x.bat` 被當成 allowlist 目錄下的檔，違規靜默放過。改成只以 `/` 拆分；`check_bat_ascii_purity` 沒有這個替換，不在範圍內 | TRK-384 |
| TRK-390 | [#2025](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2025) | `diff_changed_paths` 用 `--diff-filter=AM` 列檔，路徑上仍有檔、狀態卻不是 A／M 的變動（改名 `R`、`diff.renames=copies` 下的複製 `C`、symlink 換成一般檔的 `T`）都被濾掉 ⇒ `git mv` 到違規位置（含搬移時一併改內容）三支 diff 掃描型 lint 都看不到。改用 `--diff-filter=d`：只排除刪除、不再列舉要保留的狀態。票面兩個修法（`--no-renames`、把 `R` 加進 filter）都仍是列舉，前者漏 `T`、後者漏 `C` 與 `T` | TRK-384 |
| TRK-391 | [#2059](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2059) | `lint-policy.md` 的 lint 數量、各類別的逐項清單與括號計數，以及 JS-toolchain grandfather 對照表，都沒有機制在對帳，工具一增減就漂。依減法原則刪掉，不改對：只留三類的定義與判定方式、少數不附數量的範例；要知道某支 lint 屬哪一類看它自己的 docstring，grandfather 集的 SoT 是 `check_lint_toolchain_fit.py` 的 `ALLOWLIST` | TRK-383 |
| TRK-392 | [#2060](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2060) | tenant-api gitops 測試在 `t.TempDir` 清理時間歇失敗：push 觸發 bare remote 的背景 git maintenance 仍在寫 `objects/` | — |

## 不在 mapping 範圍

- **`ADR-NNN`** — 架構決策 ID，依主題分段編號，號碼發出後不重用（規則見 [ADR 索引](../adr/README.md)），不改成 TRK
- **`S#NNN`** — sprint planning ledger，保留原 namespace（時序語意不同於 TRK）
- **`Trap #N`**（[`windows-mcp-playbook.md`](windows-mcp-playbook.md)）— 環境 trap catalogue，獨立 namespace
- **`pitfall #N`**（[`windows-mcp-playbook.md`](windows-mcp-playbook.md)）— 同上
## 引用慣例（v2.8.1+）

```
✅ commit trailer： Resolves: TRK-228（冒號不可省；內文與 PR 說明裡的字樣不檢查）
✅ 引用歷史記載: 依 source 原文保留（如 ADR-501 內的 TD-NN / HA-NN / REG-NN 字樣若是政策論述引用則照原樣）
⚠️ commit trailer 寫 `Resolves: TD-028` 不會被檢查：CI 直接忽略舊編號，沒有翻譯也沒有警告，請改寫成 `TRK-228`
```

## 影響的 lint / 工具

| 工具 | 狀態 |
|---|---|
| ~~`scripts/tools/lint/check_techdebt_drift.py`~~ | **已移除** — `known-regressions.md` 撤除後成 phantom no-op；繼任者 `check_planning_status_sync.py`（ADR-501 §第三層）已上線 |
| `scripts/tools/dx/generate_planning_index.py` | chunk 2a 新增，掃 frontmatter 產 `planning-index.md` |
| Pre-commit hooks | 暫不擋舊 ID（過渡期）；chunk 5 收編後正式 deprecate |

## CHANGELOG-archive 與 docs/internal/archive 不動

`CHANGELOG-archive.md`（repo root）+ `docs/internal/archive/` 的歷史敘述**不重寫**——pre-v2.2.0 引用作歷史保留，需要對應 TRK 時來查本表。

## 後續工作

本文件落地（chunk 1）之後：

- chunk 2a — `generate_planning_index.py`（產 `planning-index.md`）
- chunk 3 — 既有 backlog frontmatter migration（一律 TRK-NNN；TRK-392 之後改用追蹤 issue 號，見 ADR-501）
- chunk 2b — `check_planning_status_sync.py` + CI wire（讀 commit trailer `Resolves: TRK-NNN`，驗 frontmatter status）
- chunk 5 — CLAUDE.md 起手式收編 + dev-rules.md / commit-convention.md 強制 TRK

## 關聯

- [ADR-501](../adr/501-one-source-for-planning-items.md) — 本 mapping 的政策依據
- [issue #379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/379) — 本 mapping 是 chunk 1 deliverable
- [dev-rules.md §P1](dev-rules.md) — commit trailer 規範
- [dx-tooling-backlog.md](dx-tooling-backlog.md) — TRK-001~018 的 source
