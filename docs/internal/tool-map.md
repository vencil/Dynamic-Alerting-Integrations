---
title: "工具導覽 (Tool Map)"
tags: [tooling, navigation, internal]
audience: [maintainers, ai-agent]
lang: zh
---

# 工具導覽 (Tool Map)

> 本表由 `generate_tool_map.py --generate` 自動產生。
> da-tools CLI 對應的子命令見 [cli-reference.md](../cli-reference.md)。

## 運維工具（da-tools CLI 封裝）

| 工具 | 用途 |
|------|------|
| `alert_correlate.py` | 告警關聯分析引擎（離線 CLI 模式）。 |
| `alert_quality.py` | 警報品質評估工具。 |
| `analyze_rule_pack_gaps.py` | Rule Pack gap analysis for custom rules. |
| `assemble_config_dir.py` | Sharded GitOps Assembly Tool — merge multiple conf.d/ sources into one config-dir. |
| `backtest_threshold.py` | Backtest threshold changes against historical Prometheus data. |
| `baseline_discovery.py` | Baseline Discovery 工具。 |
| `batch_diagnose.py` | Post-cutover multi-tenant health report. |
| `blind_spot_discovery.py` | Scan Prometheus targets and cross-reference tenant configs |
| `byo_check.py` | BYO Prometheus & Alertmanager integration verification. |
| `cardinality_forecasting.py` | 基數預測工具（§5.8）。 |
| `check_alert.py` | Check Prometheus alert state for a specific tenant. |
| `config_diff.py` | What a conf.d change does, for GitOps PR review (ADR-204). |
| `config_history.py` | Config Snapshot & History tracker. |
| `cutover_tenant.py` | 切換一個租戶的 migrated 規則。 |
| `da_assembler.py` | da-assembler — Lightweight ThresholdConfig CRD → YAML renderer. |
| `deprecate_rule.py` | 規則/指標下架工具。 |
| `diagnose.py` | Quick health check for a tenant's MariaDB and monitoring stack. |
| `drift_detect.py` | Cross-Cluster Configuration Drift Detection |
| `explain_keys.py` | `da-tools explain-keys`: per tenant, who reads each key and what it does. |
| `explain_route.py` | Routing merge pipeline debugger (ADR-104). |
| `federation_check.py` | Multi-cluster federation integration verification. |
| `federation_keygen.py` | federation JWT 簽章金鑰的生成 / 輪替工具。 |
| `generate_alertmanager_routes.py` | Generate Alertmanager route + receiver + inhibit config from tenant YAML. |
| `generate_rule_pack_split.py` | Split Rule Packs into edge (Part 1) and central (Parts 2+3) YAML files. |
| `generator_service.py` | `da-tools generator-service`: judges conf.d writes for tenant-api (ADR-203 §3). |
| `gitops_check.py` | local conf.d structure check. |
| `grafana_import.py` | Grafana dashboard import via ConfigMap sidecar. |
| `guard_dispatch.py` | `da-tools guard` Python entrypoint. |
| `init_project.py` | Bootstrap a Dynamic Alerting integration in a customer repo. |
| `lint_custom_rules.py` | Custom Rule deny-list linter。 |
| `migrate_builtin_defaults.py` | migrate-builtin-defaults — remove copies of the platform's built-in thresholds. |
| `migrate_credentials.py` | find receiver credentials written out in conf.d and |
| `migrate_rule.py` | 把一個租戶的傳統 Prometheus 規則原樣遷移成 migrated 規則（#4226）。 |
| `migrate_to_operator.py` | migrate-to-operator — Migrate ConfigMap-based rules to Operator CRD format. |
| `notification_tester.py` | Multi-channel notification connectivity testing. |
| `offboard_tenant.py` | 安全的 Tenant 下架工具。 |
| `onboard_platform.py` | Reverse-analyze existing configs for Dynamic Alerting onboarding. |
| `operator_check.py` | Verify Prometheus Operator CRD deployment status. |
| `operator_generate.py` | operator-generate — Generate the Prometheus Operator CRD YAML of the dynamic alerting stack. |
| `parser_dispatch.py` | `da-tools parser` Python entrypoint. |
| `patch_config.py` | Patch one tenant's threshold in a local conf.d. |
| `policy_engine.py` | Policy-as-Code 引擎（Path A — 內建 DSL）。 |
| `policy_opa_bridge.py` | OPA (Open Policy Agent) bridge for tenant config policy evaluation. |
| `rule_pack_diff.py` | Rule Pack version diff for upgrade audits. |
| `runtime_audit.py` | Git rule-packs ↔ Prometheus runtime reconciliation (#747). |
| `scaffold_tenant.py` | Interactive tenant config generator for Dynamic Alerting. |
| `shadow_verify.py` | Shadow Monitoring readiness and convergence verification. |
| `silencer_drift_check.py` | Alertmanager silence drift auditor. |
| `state_reconcile.py` | Migration State directory reconciliation. |
| `threshold_govern.py` | 閾值治理報告（唯讀，#656；ADR-305 §4 移除寫入路徑）。 |
| `threshold_recommend.py` | 閾值推薦引擎。 |
| `validate_config.py` | One-stop configuration validation. |
| `validate_migration.py` | Shadow Monitoring 驗證工具：比對 legacy 與 migrated 的告警集合。 |
| `verify_shared_rules.py` | do the shared alert rules answer as the original ones do? |
| `validate_all.py` | Unified validation entry point for all documentation and config validation tools. |

## DX / 自動化工具

| 工具 | 用途 |
|------|------|
| `add_frontmatter.py` | Add YAML front matter to documentation files for MkDocs/Docusaurus integration. |
| `adr_refs.py` | open a new ADR, move every reference of an ADR, or rename one of its sections. |
| `agent_output_metrics.py` | Measure PR bodies and their evidence blocks; a ruler, not a gate. |
| `analyze_bench_history.py` | Aggregate bench-record nightly history into per-benchmark stats. |
| `axe_lite_static.py` | Axe-lite: static WCAG heuristics for JSX files (Phase .a0 Day 5 verification). |
| `bench_verdict.py` | Turn a benchstat comparison into the bench gate's verdict (shared core). |
| `check_advisory_patched_versions.py` | every advisory's `patched_versions` names a version that exists (#1269). |
| `compile_custom_alerts.py` | Compile Custom Alert recipes → rule-packs/recipes/examples/rule-pack-custom-alerts.yaml. |
| `converge_status.py` | Judge whether a multi-round fix chain is converging, from its ROUNDS.jsonl ledger. |
| `coverage_delta.py` | Per-file + total coverage delta between two runs. |
| `describe_tenant.py` | Describe effective tenant config — as the exporter's resolver answers it. |
| `diag_pr_ci.py` | PR CI auto-diagnostic CLI (issue #446). |
| `doc_coverage.py` | 文件覆蓋率 Dashboard |
| `gen_adr_checks.py` | an ADR's list of checks, generated from the code. |
| `gen_agent_adapters.py` | Generate the per-vendor agent adapters from the neutral .agents/ SSOT (TRK-361). |
| `gen_am_duration_json.py` | Generate am-duration.json from the tenant-config schema (#2711). |
| `gen_cicd_workflow_json.py` | Generate cicd-workflow.json, the portal wizard's workflow, from `da-tools init` (#5209). |
| `gen_recipe_contract.py` | Generate the recipe copies from the one contract. |
| `gen_tenant_id_json.py` | Generate tenant-id.json from the tenant-config schema (ADR-202 §2). |
| `gen_test_infra_table.py` | Generate the test-helper table of docs/internal/test-map.md from the helpers' docstrings. |
| `generate_adr_index.py` | Auto-render the ADR index tables. |
| `generate_alert_coverage.py` | 告警覆蓋率基準與監控範圍的文件表格產生器 |
| `generate_alert_reference.py` | Auto-generate ALERT-REFERENCE.md from Rule Pack YAML files. |
| `generate_byo_rulepack_table.py` | BYO Prometheus 規則包表產生器（#1267） |
| `generate_changelog.py` | Changelog fragments (changelog.d/), and the format of commit subjects. |
| `generate_chart_values.py` | Generate each Helm chart's VALUES.md, the table of its values, from values.yaml. |
| `generate_crd_schemas.py` | vendor the CRD JSON Schemas that the doc gate validates against. |
| `generate_datools_command_docs.py` | da-tools 命令依旅程階段分組的文件產生器（#4777） |
| `generate_doc_map.py` | 文件導覽自動生成 |
| `generate_metric_labels.py` | the label names each chart's Go source declares |
| `generate_planning_index.py` | Auto-render the unified planning index. |
| `generate_platform_data.py` | 共用平台資料產生器 |
| `generate_portal_reference.py` | 互動工具總覽頁的工具表、Portal 術語表資料與 CLI 互動場命令目錄的產生器 |
| `generate_rule_pack_readme.py` | Generate rule-packs/README.md from actual YAML rule pack files. |
| `generate_rule_pack_stats.py` | Rule Pack 統計單一來源產生器 |
| `generate_rule_packs_chart.py` | Generate helm/rule-packs/files/ — what the rule-packs chart installs. |
| `generate_rulepack_configmaps.py` | Generate k8s/03-monitoring/configmap-rules-<pack>.yaml from rule-packs/. |
| `generate_rulepack_derived.py` | Write the parts of a tenant rule-pack alert that are derived from its labels (#3309). |
| `generate_tenant_fixture.py` | Synthetic tenant fixture generator — produce N-tenant conf.d/ for benchmark & integration testing. |
| `generate_tenant_metadata.py` | 租戶元資料產生器 — 讀 exporter 整天實際發出的值（da-guard served-values），推斷 owner、tier、routing_channel；expected_exporters 只取 `_expected_exporters` 宣告值。 |
| `generate_tool_map.py` | 工具導覽自動生成 |
| `independent_review.py` | does this change need an independent review, and has it had one? |
| `inject_waveform.py` | fault-waveform 注入執行器（ADR-109 決策層驗證） |
| `measure_judgement_budget.py` | Measure generator-container judgements against ADR-203 §3's budget or the supported size (#3206, #3354). |
| `migrate_conf_d.py` | Migrate flat conf.d/ to hierarchical domain/region/env/ layout. |
| `migrate_ssot_language.py` | SSOT 語言切換遷移工具 (DORMANT, S#101 policy lock) |
| `pair_bench_ratio.py` | Turn one night's PAIRED benchmark run into per-benchmark ratios (ADR-502). |
| `paired_trend_watch.py` | Judge a series of PAIRED nightly runs for a sustained regression (ADR-502). |
| `pr_preflight.py` | PR Preflight Check — branch 收尾前的自動化檢查。 |
| `release_notes.py` | what changed since the previous release (ADR-505). |
| `release_plan.py` | may main be released now, and under which number (ADR-505). |
| `release_publish.py` | the only thing in release.yaml that publishes (ADR-505). |
| `render_soak_diff.py` | v2.8.0 readiness harness: chaos soak result renderer. |
| `renovate_fixup.py` | Finish a Renovate third-party image or Prometheus PR: write the follow-on edits it cannot (#3799). |
| `reword_chain.py` | 批次改寫 commit chain 的 subject line（preserve tree + author/committer date） |
| `run_chaos_soak.py` | v2.8.0 readiness harness: compressed-time chaos soak runner. |
| `scaffold_lint.py` | generate a new pre-commit lint script from template. |
| `scan_dep_manifests.py` | scan the repo's dependency manifests for known vulnerabilities (#5009). |
| `scan_image_platforms.py` | the nightly scan of an image we pull, one platform at a time (#4657). |
| `squash_merge.py` | squash-merge a PR from the shell, unless its checks are stale. |
| `stale_overlap_status.py` | post squash_merge.py's stale-overlap verdict as a PR status. |
| `stamp_release.py` | write the release version over the placeholder (ADR-504). |
| `sync_counts.py` | 把文件裡寫死的計數寫回與來源一致 |
| `sync_schema.py` | Generate the reserved `_` key lists from the one registry. |
| `tenant_verify.py` | Verify a tenant's effective config — print merged_hash and source_hash. |
| `toolchain_fixup.py` | Finish a Renovate toolchain PR: recompute each bumped pin's sha256 and its mirrors (#5052). |
| `verify_diff.py` | diff-scoped Python test selector (rule mapping + fail-closed; testing-ROI W6-E MVP) |
| `waveform_compile.py` | fault-waveform pack 驗證 / 回讀 / 物化編譯器（ADR-109 決策層驗證） |
| `waveform_score.py` | temporal-match + episode 對帳 + catch-rate 報告器（ADR-109） |
| `workflow_timeouts.py` | Compare each CI job's timeout-minutes with how long it really runs. |

## 文件 Lint / CI 工具

| 工具 | 用途 |
|------|------|
| `check_ad_hoc_git_scripts.py` | Ad-hoc Windows shell script guard (L1 pre-commit hook). |
| `check_admin_config_schema.py` | validate tenant-api admin meta-config YAML against JSON Schemas. |
| `check_adr_section_refs.py` | an ADR section reference must name a section that exists. |
| `check_ai_file_refs.py` | AI-file reference gate — product docs cite no agent file, product code cites no agent-file rule (#5041). |
| `check_alert_for_floor.py` | Alert `for` floor: a tenant alert waits at least 1m, one that reads a tenant threshold at least 2m (#5089). |
| `check_aria_references.py` | Static JSX ARIA reference closure validator (Phase .a0 Day 5 verification). |
| `check_bat_ascii_purity.py` | - L1 guard for pitfall #45 (CJK-in-.bat). |
| `check_bilingual_annotations.py` | check_bilingual_annotations.py |
| `check_bilingual_content.py` | 雙語內容一致性 lint |
| `check_bilingual_structure.py` | ZH/EN 文件結構同步 lint |
| `check_blocker_tracking_open.py` | blocker 與暫時豁免要指向開著的票（#4534、#4887）。 |
| `check_build_completeness.py` | da-tools 映像出貨集合的完整性檢查。 |
| `check_changelog_no_tbd.py` | Detect TBD/TODO placeholders in CHANGELOG (Self-review Gap A.c). |
| `check_chart_package_contents.py` | assert what a packaged Helm chart .tgz actually contains (#1755). |
| `check_chart_pull_surface.py` | Every chart we TELL customers to pull must be a chart we actually push. |
| `check_chart_ship_surface.py` | a shipping chart's root files must be declared SHIP or .helmignore'd (#1755). |
| `check_chart_version_bump.py` | a git-only chart's version must name one package (#1269). |
| `check_cli_contract.py` | 文件裡教人抄的 da-tools 命令 ↔ 活的 argparse 契約（#1379 / TRK-370）。 |
| `check_cli_coverage.py` | CLI 命令覆蓋率檢查 |
| `check_cli_default_drift.py` | cli-reference 的「預設值」欄 vs argparse 的實際 default。 |
| `check_cluster_identity.py` | rules keep `da_cluster` wherever they keep an identity label (#4097). |
| `check_codename_gate.py` | Layer 2 glossary-driven codename gate (#469). |
| `check_codename_leak.py` | Block internal codenames from leaking to user-facing files. |
| `check_confd_schema.py` | validate conf.d tenant YAML + _defaults.yaml + _routing_profiles.yaml against their JSON Schemas (#880). |
| `check_configmap_mount_completeness.py` | Guard: every `configmap-rules-*.yaml` must be mounted into Prometheus. |
| `check_critical_tier_twins.py` | Critical-tier twin gate — every declared `<base>_critical` tier has exactly one critical alert, and it is the warning alert's twin (#3658). |
| `check_cross_ns_url_consistency.py` | cross-namespace service-URL consistency lint (#1004) |
| `check_datools_version_literals.py` | no hardcoded ``vX.Y.Z`` in what da-tools ships. |
| `check_dev_bypass_manifest.py` | ADR-303 Layer 4 (deploy-time guard). |
| `check_dev_rules_enforcement.py` | detect doc-drift in dev-rules.md. |
| `check_devcontainer_dep_parity.py` | one list per Python package set, and the dev container has CI's. |
| `check_devrules_size.py` | Dev-rules 尺寸上限檢查。 |
| `check_doc_datools_cmds.py` | documented `da-tools` binary-wrapper subcommands |
| `check_doc_k8s_refs.py` | docs must reference k8s manifests and Go code accurately. |
| `check_doc_links.py` | 文件間交叉引用一致性檢查 |
| `check_doc_quotes.py` | a declared quote in docs/ must match its source line for line (#1558). |
| `check_docs_site_loads.py` | the built docs site loads no third-party file unpinned (#4918). |
| `check_engagement_disclosure.py` | Engagement-disclosure gate — block "active engagement" assertions in the PUBLIC repo. |
| `check_env_bool_parsers.py` | mechanical part of dev-rules §14 (narrow). |
| `check_eslint_suppressions.py` | the portal ESLint ratchets may only go down (#4292, #4404, #4887). |
| `check_exporter_capture.py` | check_exporter_capture — a rule pack reads only what its real, pinned exporter serves. |
| `check_exporter_queries.py` | check_exporter_queries — a rule pack reads only what its query-exporter config serves. |
| `check_flaky_registry.py` | Validate `flaky-tests.yaml` schema + expire_at. |
| `check_git_only_first_party_pins.py` | a chart installed from the repo pins only released first-party images (#4483). |
| `check_go_fmt.py` | gofmt -s -l over the staged .go files; any unformatted file fails the commit (#2583). |
| `check_ha_threshold_aggregation.py` | HA-max invariant lint: `user_threshold` must be aggregated with `max`. |
| `check_hardcode_tenant.py` | Detect hardcoded tenant literals in PromQL label selectors (Rule #2). |
| `check_head_blob_hygiene.py` | Inspect committed HEAD blobs for corruption. |
| `check_helm_values_secrets.py` | Container/k8s IaC SAST, Layer 3. |
| `check_hub_badge_drift.py` | refuse numbers written into the Hub's counts. |
| `check_hub_registry.py` | what the Hub reads from tool-registry.yaml is complete and public. |
| `check_iac_helm.py` | Container/k8s IaC SAST, Layer 2 (Helm templates). |
| `check_iac_vibe_rules.py` | Container/k8s IaC SAST, Layer 1 (Dockerfile). |
| `check_image_caveats.py` | Image-caveat gate — docs that say "the published image is still older" must expire. |
| `check_image_pin_capability.py` | a pinned da-tools image must actually CONTAIN the program the workload runs. |
| `check_includes_sync.py` | Check that Chinese and English include snippets stay in sync. |
| `check_jsx_i18n.py` | JSX 工具 i18n 完整性 lint |
| `check_jsx_linecount.py` | Flag portal JSX files grown too large to audit (issue #152). |
| `check_jsx_loader_compat.py` | Detect JSX-loader-incompatible module syntax (named exports / non-allowlist imports / require() calls). |
| `check_k8s_manifests.py` | Container/k8s IaC SAST, Layer 4 (raw k8s manifests). |
| `check_ksm_version_allowlist.py` | KSM version-allowlist invariant lint (ADR-102 partial-misconfig defense). |
| `check_lint_exemptions.py` | every entry of lint-exemptions.toml still means something (#4887). |
| `check_lint_toolchain_fit.py` | meta-lint: stop reinventing ESLint/stylelint. |
| `check_log_egress_policy.py` | #566 batch D (T4-1/T4-2) egress allowlist gate. |
| `check_makefile_targets.py` | 自動化入口與 DX 工具聯動檢查 |
| `check_md_yaml_drift.py` | Markdown 內 YAML 範例與 Schema 漂移偵測 |
| `check_metadata_annotations.py` | Tenant metadata reaches alerts through annotations only, never a join (#3483). |
| `check_metric_group_pairs.py` | Metric-group upgrade-pair gate — every X/XCritical alert pair must carry a shared `metric_group` label (TRK-339 WS2a / #1200; bug #1199). |
| `check_open_encoding.py` | text-I/O hygiene: encoding= on open()/subprocess, newline= on text writes. |
| `check_orphan_docs.py` | 孤兒文件偵測 |
| `check_orphan_lint.py` | orphan / dead-lint detector (#717; supersedes #456 residue). |
| `check_orphan_recordings.py` | Orphan recording-rule gate — every recording rule must have a consumer somewhere in the platform (TRK-339 WS2a / #1200). |
| `check_path_metadata_consistency.py` | Refuse (with --ci) a conf.d/ hierarchical path that contradicts `_metadata`. |
| `check_percent_render_pinned.py` | check_percent_render_pinned — a percent-rendered annotation must be pinned by a firing test. |
| `check_pint.py` | Prometheus rule linting (pint engine + thin Vibe wrapper). |
| `check_pipestatus_errexit.py` | PIPESTATUS read where errexit and pipefail are on and never relaxed (TRK-382 / #1845). |
| `check_planning_status_sync.py` | CI-time PR-trailer ↔ frontmatter sync check (warn-only). |
| `check_playbook_freshness.py` | Playbook 知識退火檢查工具。 |
| `check_playwright_rtl_drift.py` | Detect React Testing Library API names in Playwright specs. |
| `check_portal_asset_shipping.py` | runtime-loaded portal assets must ship in the da-portal image. |
| `check_portal_audience_enum.py` | portal `audience` values must come from a closed vocabulary. |
| `check_portal_bundle_size.py` | Portal dist bundle size budget gate. |
| `check_pr_scope_drift.py` | PR scope drift 偵測（pr-preflight 級）。 |
| `check_property_coverage.py` | Property-pilot coverage drift detector. |
| `check_repo_name.py` | Prevent wrong repository name in source files. |
| `check_retire_drift.py` | RETIRE-ordering hard gate (#869 design item 7; matrix Gap #2). |
| `check_retired_keys_not_taught.py` | a retired threshold key is not taught anywhere (#1200). |
| `check_routing_profiles.py` | Lint routing profiles and domain policies (ADR-104). |
| `check_rulepack_header_history.py` | Rule-pack comment gate: no delivery history in pack, registry and recipe comments. |
| `check_scheduled_failure_report.py` | a scheduled workflow that fails says so. |
| `check_scrape_reachability.py` | Scrape-face reachability gate — every rule-consumed leaf metric must be admitted by at least one scrape job (TRK-340 / #1203, epic #1200 WS2b S6). |
| `check_session_guard_liveness.py` | PreToolUse session-guard 可執行性 gate（#824 方案 B）。 |
| `check_single_writer_invariant.py` | Single-writer invariant lint for the tenant-api write plane (ADR-304). |
| `check_skip_a11y_justification.py` | Require ticket-justification for `skipA11y: true` in E2E specs (TD-039). |
| `check_structure.py` | Project structure enforcement. |
| `check_subprocess_timeout.py` | flag subprocess calls without explicit timeout. |
| `check_tenant_api_comment_history.py` | tenant-api Go comments carry no delivery history. |
| `check_threshold_observed_map.py` | Drift-guard for the threshold observed-map (#719). |
| `check_threshold_reachability.py` | Threshold-key reachability, and the producer policy (TRK-337, #3924). |
| `check_threshold_registry.py` | Threshold-registry gate — schema + self-consistency + generated-surface freshness + header-prose membership (TRK-339 WS1a / #1200). |
| `check_threshold_unit_sanity.py` | Threshold unit-sanity gate — the value-range validation #992 promised and nobody built. |
| `check_tool_registry_jsx_parity.py` | every tool-registry.yaml entry must have a backing .jsx file (and vice versa). |
| `check_trk_index_coverage.py` | 被引用的 TRK 必須出現在 planning SSOT 的索引裡。 |
| `check_undefined_tokens.py` | Detect JSX/CSS/HTML references to --da-* tokens not defined in design-tokens.css (with --report-orphans discovery mode). |
| `check_unpinned_deps.py` | block unpinned dependency-acquisition in CI/build. |
| `check_vmalert_coverage.py` | check_vmalert_coverage — rule-pack alert FIRING-decision coverage baseline guard. |
| `check_window_x_no_fallback.py` | Forbid module-scope `const X = window.__X;` no-fallback reads (dev-rules.md §S6). |
| `check_workflow_git_push_permissions.py` | guard against a silently no-op `git push`. |
| `check_workload_closure_drift.py` | The workload closure is defined once; make every copy of it prove it agrees. |
| `detect_sed_damage.py` | Detect sed -i damage on staged files. |
| `fix_file_hygiene.py` | Fix file hygiene issues: strip null bytes and ensure EOF newline. |
| `lint_html_doc_links.py` | Raw HTML doc-link validator for MkDocs output. |
| `lint_jsx_syntax.py` | Parse every portal source file the way the portal build does. |
| `lint_tool_consistency.py` | 互動工具一致性驗證 |
| `trufflehog_to_sarif.py` | convert trufflehog JSON findings to SARIF 2.1.0 |
| `validate_docs_versions.py` | 文件版號與計數一致性檢查 |
| `validate_mermaid.py` | Mermaid 圖渲染驗證 |

## 共用函式庫

- `scripts/tools/_lib_adr_refs.py`：How the repository cites an ADR, parsed in one place.
- `scripts/tools/_lib_adr_topics.py`：ADR numbering and status conventions, read in one place.
- `scripts/tools/_lib_atomic_write.py`：Atomic write helper shared by the regen tools (Trap #60, #2082, #2128).
- `scripts/tools/_lib_checks.py`：The checklist report the ``*-check`` / ``*-verify`` tools print.
- `scripts/tools/_lib_cluster_identity.py`：Which cluster a Prometheus says it is in — `global.external_labels.da_cluster`.
- `scripts/tools/_lib_compat.py`：Cross-platform compatibility helpers for Dynamic Alerting CLI tools.
- `scripts/tools/_lib_confd.py`：Single answer to "what is in a conf.d/ directory".
- `scripts/tools/_lib_confedit.py`：a Python tool's change to conf.d files, made by Go (ADR-203 §2).
- `scripts/tools/_lib_constants.py`：Domain constants for Dynamic Alerting platform.
- `scripts/tools/_lib_consumer_read.py`：A file outside conf.d, read the way its consumer reads it (ADR-203 §12, #3206).
- `scripts/tools/_lib_delegated_metrics.py`：What the shipped rule packs do not watch: the metric families whose alerts
- `scripts/tools/_lib_doc_yaml_inventory.py`：The one inventory of the YAML code blocks in docs/**/*.md (ADR-203 §12, #3416).
- `scripts/tools/_lib_engine.py`：Engine detection layer: did the external engine actually give a verdict? (#3611)
- `scripts/tools/_lib_exitcodes.py`：Canonical exit-code contract for da-tools CLI tools (#452).
- `scripts/tools/_lib_exporter_presence.py`：Exporter kind → presence metric, read from the threshold registry, and the rules made from it (#3771, #4097).
- `scripts/tools/_lib_godispatch.py`：Shared dispatcher for da-tools subcommands that wrap a Go binary.
- `scripts/tools/_lib_i18n.py`：The CLI language and the one way a tool picks its text by it.
- `scripts/tools/_lib_input.py`：Which files a value the caller gave selects, and the bytes read from them (#3446).
- `scripts/tools/_lib_io.py`：File I/O and YAML helpers for Dynamic Alerting platform.
- `scripts/tools/_lib_key_verdict.py`：The shared verdict on "does any reader read this key" (ADR-205), as
- `scripts/tools/_lib_kubectl.py`：Run kubectl: the one place that starts it, for reads and writes (#3207, #3210, #3539).
- `scripts/tools/_lib_label.py`：`safe_label`: neutralise control characters in a value before it is printed.
- `scripts/tools/_lib_makefile.py`：The one reader of this repo's Makefile: the files make reads, their text, and make's rule database.
- `scripts/tools/_lib_metric_sources.py`：Where each metric a rule reads comes from — and whether a Prometheus Operator install has that source.
- `scripts/tools/_lib_multiline.py`：Which conf.d fields may hold more than one line, and what every other field refuses.
- `scripts/tools/_lib_output.py`：The output entry points: every write to an output path goes through here.
- `scripts/tools/_lib_pack_catalog.py`：The rule-pack catalog (rule-packs/pack-catalog.yaml), read and checked.
- `scripts/tools/_lib_parse_cache.py`：the conf.d reader of the routing tools, with a cache.
- `scripts/tools/_lib_parse_tree.py`：read `da-guard parse-tree`'s document (ADR-203 §2).
- `scripts/tools/_lib_partition_owner.py`：Partition ownership of a shared database: the join the rule packs are written with (#4391, #4581, ADR-110).
- `scripts/tools/_lib_paths.py`：The one judgement of a path the caller gave (#3276).
- `scripts/tools/_lib_policy_rules.py`：Policy-as-Code rules as written: read, checked, and refused when unreadable.
- `scripts/tools/_lib_portal_bundle.py`：The repo files the portal's production bundle ships, as esbuild reports them (#4402).
- `scripts/tools/_lib_portal_pages.py`：The portal host pages and the scripts and stylesheets each one loads (#4984).
- `scripts/tools/_lib_prometheus.py`：HTTP and Prometheus query helpers for Dynamic Alerting platform.
- `scripts/tools/_lib_prompt.py`：The one read of an interactive answer from stdin, and the questions on it.
- `scripts/tools/_lib_redact.py`：Which config fields hold a credential, and how a report prints them.
- `scripts/tools/_lib_registry.py`：Does an image ref resolve? Asked of its registry through the distribution v2 API (#3611).
- `scripts/tools/_lib_shadow_report.py`：The shadow-monitoring documents: the migration mapping migrate-rule writes,
- `scripts/tools/_lib_site_pages.py`：The site pages that live outside ``docs/`` (#4251).
- `scripts/tools/_lib_tenant_state.py`：Read tenant-api's state records as tenant-api reads them (#2883, ADR-203 §12).
- `scripts/tools/_lib_tenant_uniqueness.py`：Does this ARTIFACT declare one tenant twice? The measurement.
- `scripts/tools/_lib_tenant_values.py`：Per-tenant values from Go: /metrics via da-guard served-values, /effective via da-guard effective.
- `scripts/tools/_lib_tool_fault.py`：The one record of "an external program of this process did not run" (#3862).
- `scripts/tools/_lib_toolchain.py`：Read toolchain/<tool>.env — the one place a pinned tool's version and checksum are written.
- `scripts/tools/_lib_toolcount.py`：Which files under scripts/tools/ are tools.
- `scripts/tools/_lib_validation.py`：Validation and parsing helpers for Dynamic Alerting platform.
- `scripts/tools/_lib_write_check.py`：a writer's check of the tree it writes into (#3206).
- `scripts/tools/_lib_yaml_strict.py`：Strict YAML reading: a duplicate mapping key is an error (#2123).
- `scripts/tools/ops/_federation_revocation_reconciler.py`：Federation revocation reconciler — ADR-406 §偵測主體 detective control (#924).
- `scripts/tools/ops/_grar_merge.py`：Routing-config merging + tenant substitution + receiver building.
- `scripts/tools/ops/_grar_parse.py`：Configuration loading + parsing for generate_alertmanager_routes.
- `scripts/tools/ops/_grar_render.py`：Output rendering + Alertmanager ConfigMap operations.
- `scripts/tools/ops/_grar_routes.py`：Route generation: tenant routes, override expansion, enforced routes, inhibit rules.
- `scripts/tools/ops/_grar_validate.py`：URL / domain / schema validation for generate_alertmanager_routes.
- `scripts/tools/ops/_gsvc_child.py`：The judgement process of ``generator_service`` (#2901, ADR-203 §3).
- `scripts/tools/ops/_gsvc_proto.py`：Request checks, result frames and the parse-cache store of generator_service.
- `scripts/tools/ops/_init_ci_common.py`：Pieces both generated CI pipelines share: which paths trigger them, the
- `scripts/tools/ops/_init_ci_github.py`：The GitHub Actions workflow `da-tools init --ci github|both` writes
- `scripts/tools/ops/_init_ci_gitlab.py`：The GitLab CI pipeline `da-tools init --ci gitlab|both` writes
- `scripts/tools/ops/_init_confd_content.py`：The conf.d/ files `da-tools init` writes: `_defaults.yaml` and one
- `scripts/tools/ops/_init_confd_tree.py`：What the existing conf.d/ already declares (#1942), read through
- `scripts/tools/ops/_init_deploy.py`：The deploy-side files: `environments/prod/values.yaml`, and for
- `scripts/tools/ops/_init_dry_run.py`：`--dry-run`: print what a run would write, and why, without writing.
- `scripts/tools/ops/_init_dupkey.py`：How init describes a YAML file that repeats a key (#4111).
- `scripts/tools/ops/_init_generate.py`：`run_init`: write every file of one run, conf.d/ first in one da-guard
- `scripts/tools/ops/_init_gitlab_root.py`：Reading the customer's own root `.gitlab-ci.yml` (#1357): whether it already
- `scripts/tools/ops/_init_lang.py`：The language `da-tools init` speaks to the operator: 'zh' or 'en'.
- `scripts/tools/ops/_init_layout.py`：Where `da-tools init` puts things: every output-relative path it writes or
- `scripts/tools/ops/_init_ownership.py`：The `.da-init.yaml` marker and its file ledger (issue 1465): which files
- `scripts/tools/ops/_init_pins.py`：Image and chart pins that `da-tools init` writes into a customer's repo.
- `scripts/tools/ops/_init_plan.py`：What one `da-tools init` run writes: the table of generated artifacts, the
- `scripts/tools/ops/_init_precommit.py`：The `.pre-commit-config.da.yaml` snippet `da-tools init` writes.
- `scripts/tools/ops/_init_prompts.py`：The interactive questions `da-tools init` asks. Every read goes through
- `scripts/tools/ops/_init_summary.py`：The summary printed after a run: what was written, what was skipped, and
- `scripts/tools/ops/_init_validate.py`：Checks on the answers before anything is written: tenant names (ADR-202),
- `scripts/tools/ops/_observed_map_lib.py`：Shared SoT extractor for the threshold observed-map (#719).
- `scripts/tools/ops/_registry_lib.py`：threshold-registry SoT loader / validator / query lib (TRK-339 WS1a / #1200).
- `scripts/tools/ops/_render_diff.py`：Render both sides of a config change and compare what they render to (ADR-204).
- `scripts/tools/ops/_rule_checkup.py`：What stands in the way of turning per-tenant copies of alert rules into one
- `scripts/tools/ops/_rule_packs_generated.py`：GENERATED from rule-packs/threshold-registry.yaml and pack-catalog.yaml — DO NOT EDIT.
- `scripts/tools/ops/_rule_running.py`：Whether the shared rules, running beside the originals in one Prometheus,
- `scripts/tools/ops/_rule_share.py`：Per-tenant copies of alert rules turned into one shared set (ADR-112,
- `scripts/tools/ops/_rule_verify.py`：Whether the shared rules answer as the original ones do (ADR-112 §5).
- `scripts/tools/ops/_threshold_alerts.py`：Which alerts read a threshold key — looked up in the rule packs, not guessed.
- `scripts/tools/dx/_cli_catalog.py`：da-tools CLI 互動場的命令目錄，讀自 da-tools 本身
- `scripts/tools/dx/_github_repo.py`：This repository on GitHub (#5079).
- `scripts/tools/dx/_recipe_preview.py`：recipe would-fire preview core (#657).
- `scripts/tools/dx/_waveform_lib.py`：fault-waveform pack 合成核心（ADR-109 決策層驗證，純函式庫）
- `scripts/tools/lint/_iac_warn_baseline.py`：the Layer 1 WARN register and its generated table (#3863).
- `scripts/tools/lint/_lint_exemptions.py`：the one in-repo place a lint finding is excused (#4887).
- `scripts/tools/lint/_lint_helpers.py`：Shared utilities for lint tools.
- `scripts/tools/lint/_rule_tree.py`：Rule-tree reader — what alerting rules this repo actually ships.
- `scripts/tools/lint/_rule_tripwire.py`：Coverage tripwire: rule-shaped YAML outside the rule-source declaration (#3438).
- `scripts/tools/lint/_rulepack_sync.py`：Rule-pack copy comparison: the normalisation the rule-pack copy guards share.
- `scripts/tools/lint/_shipped_set.py`：The files the da-tools image ships, computed.
- `scripts/tools/lint/_version_patterns.py`：Version pattern registry for validate_docs_versions.py
- `scripts/_lib.sh`：Shell scenario/benchmark 共用
