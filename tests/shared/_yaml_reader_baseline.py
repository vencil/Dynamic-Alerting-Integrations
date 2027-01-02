"""The registered PyYAML reading points under `scripts/` — the baseline of
`test_yaml_reader_boundary.py` (ADR-203 §12, step 12, #3206).

⛔ DEBT ONLY SHRINKS. A new row in `DEBT` is refused in review: a new reader of
a file with a Go consumer asks that consumer's reading instead. Nothing
mechanical stops the row — the gate only keeps every row equal to what the
scan finds — so review is the gate here.

Key: (repo path, qualname of the enclosing def/class or "<module>"); the
count is how many references to a PyYAML entry that scope holds (see the
gate's docstring for what counts).

* `ALLOWED`: only Python reads the file (no Go consumer). Value:
  (count, what it reads and why no Go program does).
* `DEBT`: the file has a Go consumer, and the point moves to that consumer's
  reading (`Reading`). Value: (count, Reading). A point that reads files of
  several kinds is filed under the one with a Go consumer; between two with
  Go consumers, the earlier letter (A before D before E), whose migration
  the later steps wait on. (The F row came in with the gate's reach, #4111:
  helm/ was not scanned before; it is no new reader.)

Whether a point reads strictly is not this baseline's question: every
reading is strict, with no exception list (#4111, D1), and
`test_yaml_strict_only.py` refuses a lax one anywhere outside
`_lib_yaml_strict`.
"""
from __future__ import annotations

import enum


class Reading(enum.Enum):
    """Where a DEBT point moves (ADR-203 §12)."""

    A = "da-read prometheus-rules"   # Prometheus rule files (rulefmt)
    B = "da-read prometheus"         # prometheus.yml (config.Load)
    C = "da-read alertmanager"       # Alertmanager config (config.Load)
    D = "da-crdecode"                # Kubernetes manifests, Helm values / charts
    E = "da-guard parse-tree"        # conf.d-shaped text
    # #4111: tenant-api's account registry (internal/federation/account).
    # Cleared by #4164: the projection gate reads `tenant-api state show`'s
    # JSON, which an init-container of tenant-api's image prints.
    F = "tenant-api account registry"


def debt_by_class() -> "dict[Reading, list[tuple[str, str]]]":
    """DEBT keys by the reading they move to, every `Reading` present."""
    out: "dict[Reading, list[tuple[str, str]]]" = {r: [] for r in Reading}
    for key, (_, reading) in sorted(DEBT.items()):
        out[reading].append(key)
    return out


ALLOWED = {
    ('scripts/tools/_lib_adr_topics.py', 'adr_title'):
        (1, 'the title in ADR frontmatter under docs/adr; only the ADR tools read it'),
    ('scripts/tools/_lib_adr_topics.py', 'parse_topics'):
        (2, 'docs/adr/topics.yaml (ADR number ranges), read and re-read after a trial edit; only the ADR tools read it'),
    ('scripts/tools/_lib_adr_topics.py', 'parse_reading'):
        (1, 'the reading order in docs/adr/topics.yaml; only the ADR tools read it'),
    ('scripts/tools/dx/generate_adr_index.py', 'parse_adr'):
        (2, 'ADR frontmatter under docs/adr; the ADR index generator is its only reader'),
    ('scripts/tools/dx/generate_planning_index.py', '_discover_flaky_tests'):
        (1, 'the flaky-test registry, a repo data file read only by CI scripts'),
    ('scripts/tools/dx/generate_planning_index.py', '_safe_yaml_load'):
        (1, "planning-item frontmatter in the repo's own docs; only the index generator reads it"),
    ('scripts/ops/ci_image_mirror.py', '_load'):
        (1, "rule-packs/threshold-registry.yaml (read only by Python tools) and the federation-e2e docker compose files (read by compose-go); no Go consumer in this repo. The deployed refs it also needs come from discover_refs (da-crdecode)"),
    ('scripts/ops/ci_lint_hooks.py', '_yaml'):
        (1, '.pre-commit-config.yaml, tests/lint/precommit-ci-ledger.yaml and .github/workflows/*, read only by pre-commit, GitHub Actions and Python tests'),
    ('scripts/ops/ci_flake_retry.py', 'load_registry'):
        (1, 'the flaky-test registry, a repo data file read only by CI scripts'),
    ('scripts/ops/main_red_report.py', 'watched_workflows'):
        (2, 'GitHub workflows (the detector and the ones it watches); read by GitHub Actions, no Go consumer'),
    ('scripts/ops/required_checks_drift.py', 'main'):
        (1, '.github/required-checks.yaml, the required-check list; read by CI scripts and tests only, no Go consumer'),
    ('scripts/ops/workflow_path_filter.py', 'parse_workflow'):
        (1, 'a GitHub workflow; read by GitHub Actions, no Go consumer'),
    ('scripts/tools/dx/_waveform_lib.py', 'load_pack'):
        (1, "a waveform pack, the repo's own test-signal input read only by the waveform tools"),
    ('scripts/tools/dx/sync_counts.py', '_count_precommit_hook_stages'):
        (1, '.pre-commit-config.yaml, read only by pre-commit (Python)'),
    ('scripts/tools/dx/gen_agent_adapters.py', 'load_model_tiers'):
        (1, '.agents/model-tiers.yaml, role tier -> vendor model (#5022); the agent-adapter generator is its only reader'),
    ('scripts/tools/dx/generate_changelog.py', 'parse_fragment'):
        (1, 'changelog.d fragment frontmatter; only the changelog tool reads it'),
    ('scripts/tools/dx/release_notes.py', 'released_digest'):
        (1, "rule-packs/threshold-registry.yaml at the released commit, from git; the repo's own registry read only by Python tools"),
    ('scripts/tools/dx/generate_crd_schemas.py', 'run'):
        (1, "SOURCES.yaml, the generator's own list of upstream CRD URLs"),
    ('scripts/tools/dx/generate_chart_values.py', 'rows'):
        (1, "each chart's values.yaml, for its comments and line numbers; Helm, its Go consumer, gives neither"),
    ('scripts/tools/dx/pr_preflight.py', '_soft_fail_check_names'):
        (1, 'GitHub workflows; read by GitHub Actions, no Go consumer'),
    ('scripts/tools/dx/release_plan.py', 'required_on_main'):
        (1, '.github/required-checks.yaml, the list of checks a release waits for; no Go consumer'),
    ('scripts/tools/dx/verify_diff.py', 'load_rules'):
        (1, "verify_diff_rules.yaml, this tool's own rule file"),
    ('scripts/tools/dx/waveform_score.py', 'load_tolerances'):
        (1, "the waveform scorer's own tolerance file"),
    ('scripts/tools/lint/check_chart_pull_surface.py', 'registry_and_owner'):
        (1, '.github/workflows/release.yaml; read by GitHub Actions, no Go consumer'),
    ('scripts/tools/lint/check_cli_contract.py', 'load_baseline'):
        (1, "the CLI-contract baseline ledger, this lint's own data"),
    ('scripts/tools/lint/check_codename_leak.py', '_compose_yaml'):
        (1, "a YAML data file the portal fetches (fetchPageData) and the tool registry the build publishes, read by the browser / js-yaml only: the lint composes their node tree to scan the string scalars (#4570, #4850)"),
    ('scripts/tools/lint/check_cross_ns_url_consistency.py', 'load_config'):
        (1, "this lint's own config data file"),
    ('scripts/tools/dx/workflow_timeouts.py', 'load_specs'):
        (1, 'GitHub workflows (their jobs, names and timeout-minutes); read by GitHub Actions, no Go consumer'),
    ('scripts/tools/dx/renovate_fixup.py', '_yaml'):
        (1, 'the federation-e2e and try-local docker compose files (read by compose-go) and the nightly-image-scan workflow (read by GitHub Actions); no Go consumer in this repo'),
    ('scripts/tools/lint/check_cross_ns_url_consistency.py', 'scan_compose'):
        (1, "try-local/docker-compose.yaml, read by docker compose (compose-go); da-tools ships no compose reading"),
    ('scripts/tools/lint/check_devcontainer_dep_parity.py', '_load_yaml'):
        (1, '.github/workflows/ and .github/actions/; read by GitHub Actions, no Go consumer'),
    ('scripts/tools/lint/check_flaky_registry.py', 'main'):
        (1, 'the flaky-test registry, a repo data file read only by CI scripts'),
    ('scripts/tools/lint/check_image_pin_capability.py', '_StrictLoader'):
        (1, "a Helm template with its Go actions cut out, text this gate makes and no consumer reads; "
            "strict PyYAML refuses the duplicate key two {{ if }}/{{ else }} branches leave"),
    ('scripts/tools/lint/check_image_pin_capability.py', 'load_all_strict'):
        (1, "a Helm template with its Go actions cut out, text this gate makes and no consumer reads; "
            "strict PyYAML refuses the duplicate key two {{ if }}/{{ else }} branches leave"),
    ('scripts/tools/lint/check_log_egress_policy.py', 'lint_chart'):
        (1, 'a Vector config read by Vector (Rust); no Go consumer and no da-tools reading'),
    ('scripts/tools/lint/check_orphan_recordings.py', '_load_yaml'):
        (1, "the observed-map (scripts/tools/metric_observed_map.yaml), the repo's own threshold "
            "data read only by Python tools; the rule files and Grafana ConfigMaps this lint also "
            "reads go through da-read / da-crdecode"),
    ('scripts/tools/dx/_cli_catalog.py', 'capture_in_child'):
        (1, "JSON, not YAML: what this module's own child process prints"),
    ('scripts/tools/dx/generate_portal_reference.py', 'load_registry'):
        (1, "docs/assets/tool-registry.yaml, the repo's own tool catalogue"),
    ('scripts/tools/lint/check_portal_audience_enum.py', '_check_registry'):
        (1, "docs/assets/tool-registry.yaml, the repo's own tool catalogue"),
    ('scripts/tools/lint/check_hub_registry.py', 'main'):
        (1, "docs/assets/tool-registry.yaml, the repo's own tool catalogue"),
    ('scripts/tools/lint/check_percent_render_pinned.py', '_load_yaml'):
        (1, "promtool unit-test fixtures under tests/rulepacks (their rule_files and the "
            "exp_annotations keys of firing cases, #978; promtool reads them in CI and no "
            "da-read reading covers that format) and this lint's own baseline; the rule "
            "packs go through da-read prometheus-rules"),
    ('scripts/tools/lint/check_property_coverage.py', 'main'):
        (1, "the property-test coverage manifest, this lint's own data"),
    ('scripts/tools/lint/check_scheduled_failure_report.py', 'load_workflow'):
        (1, 'GitHub workflows; read by GitHub Actions, no Go consumer'),
    ('scripts/tools/lint/check_tool_registry_jsx_parity.py', 'load_registry'):
        (1, "docs/assets/tool-registry.yaml, the repo's own tool catalogue"),
    ('scripts/tools/lint/check_exporter_queries.py', 'load_queries'):
        (1, "rule-packs/exporters/*.yaml, query-exporter's own config (#3833): its only "
            "consumer is query-exporter, a Python program — no Go reader to ask"),
    ('scripts/tools/lint/check_vmalert_coverage.py', '_load_yaml'):
        (1, "promtool unit-test fixtures under tests/rulepacks (only their alert_rule_test "
            "alertnames are taken, to count coverage; promtool reads them in CI and no da-read "
            "reading covers that format) and this lint's own baseline; the rule packs go "
            "through da-read prometheus-rules"),
    ('scripts/tools/lint/check_workflow_git_push_permissions.py', 'scan_workflow'):
        (1, 'GitHub workflows; read by GitHub Actions, no Go consumer'),
    ('scripts/tools/lint/check_workload_closure_drift.py', 'main'):
        (1, "the workload-closure pin file, this lint's own data"),
    ('scripts/tools/ops/_grar_validate.py', 'load_policy_document'):
        (1, 'the routing policy (--policy); its reader is the generator itself (Python), tenant-api only hashes it'),
    ('scripts/tools/ops/_init_dupkey.py', '_duplicate_key_in'):
        (1, "the customer repo's root .gitlab-ci.yml, re-read only to name its repeated key (#4111); no Go consumer"),
    ('scripts/tools/ops/_init_gitlab_root.py', '_classify_root_file'):
        (2, "the customer repo's CI files (GitHub workflow, GitLab CI, pre-commit), read by those CI systems; no Go consumer"),
    ('scripts/tools/ops/_init_gitlab_root.py', '_gitlab_root_includes'):
        (1, "the customer repo's .gitlab-ci.yml, read by GitLab CI; no Go consumer"),
    ('scripts/tools/ops/_init_ownership.py', '_read_ownership'):
        (1, "the customer repo's .da-init.yaml (issue 1465 file ledger), written and read only by init; no Go consumer"),
    ('scripts/tools/ops/_init_summary.py', '_precommit_root_relative_paths'):
        (1, "the customer repo's .pre-commit-config.yaml, read only by pre-commit (Python)"),
    ('scripts/tools/ops/_init_summary.py', '_root_relative_ci_paths'):
        (1, "the customer repo's GitHub workflows, read by GitHub Actions; no Go consumer"),
    ('scripts/tools/ops/_observed_map_lib.py', 'load_observed_map'):
        (1, "the observed-map, the repo's own threshold data read only by Python tools"),
    ('scripts/tools/ops/_registry_lib.py', 'load_registry'):
        (1, "rule-packs/threshold-registry.yaml, the repo's own registry read only by Python tools"),
    ('scripts/tools/dx/generate_alert_coverage.py', 'main'):
        (1, "docs/assets/alert-coverage.yaml, the repo's own coverage baseline read only by this generator"),
    ('scripts/tools/_lib_pack_catalog.py', 'read_pack_catalog'):
        (1, "rule-packs/pack-catalog.yaml, the repo's own rule-pack catalog read only by Python tools"),
    ('scripts/tools/ops/validate_migration.py', 'load_mapping'):
        (1, 'the migration mapping migrate-rule writes (#4227), a migration input read only by Python tools'),
    # #3445: `_lib_input.document` reads a declared input file (`decode_bytes`,
    # which parses YAML for a YAML declaration only); each call is a point.
    ('scripts/tools/ops/alert_correlate.py', 'main'):
        (1, "the alerts file (--input), read through _lib_input.document as JSON (#3445): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/analyze_rule_pack_gaps.py', '_main'):
        (1, "--tenant-config, read through _lib_input.document as text (#3797): no YAML is parsed in Python, da-guard parse-tree reads it"),
    ('scripts/tools/ops/cutover_tenant.py', '_run'):
        (1, "cutover-readiness.json (--readiness-json), read through _lib_input.document as JSON (#3445): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/federation_keygen.py', 'main'):
        (1, "the JWKS to rotate into (--existing-jwks), read through _lib_input.document as JSON (#3445): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/grafana_import.py', 'main'):
        (1, "a Grafana dashboard (--dashboard), read through _lib_input.document as JSON (#3445): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/grafana_import.py', 'import_dashboard'):
        (1, "a dashboard file of --dashboard-dir, read by _lib_input.decode_bytes as JSON (#4064): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/grafana_import.py', 'verify_dashboards'):
        (1, "a dashboard held in a ConfigMap, read by _lib_input.decode_bytes as JSON (#4064): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/state_reconcile.py', '_decode_state'):
        (1, "a state file of --state-dir, read by _lib_input.decode_bytes as JSON (#4064): the scan reads names, no YAML is parsed"),
    ('scripts/tools/_lib_doc_yaml_inventory.py', 'chart_threshold_config_keys'):
        (1, "the threshold-exporter chart's values.schema.json, read by _lib_input.decode_bytes as JSON (#4477): only its thresholdConfig key names are read, no YAML is parsed"),
    ('scripts/tools/ops/config_history.py', '_load_history'):
        (1, "the history index beside --config-dir (.da-history/history.json), read by _lib_input.decode_bytes as JSON (#4694): no YAML is parsed"),
    ('scripts/tools/ops/config_history.py', '_snapshot_copy'):
        (1, "a snapshot's copy of a conf.d file, read by _lib_input.decode_bytes as text (#4694) to diff its lines: no YAML is parsed"),
    ('scripts/tools/lint/check_eslint_suppressions.py', 'read_baseline'):
        (1, "the portal ESLint directive baseline (tools/portal/eslint-directive-baseline.json), read by _lib_input.decode_bytes as JSON (#4887): no YAML is parsed"),
    ('scripts/tools/dx/stale_overlap_status.py', '_read'):
        (1, "GitHub's REST answer (`gh api`), read by _lib_input.decode_bytes as JSON (#4930): no YAML is parsed"),
    ('scripts/tools/dx/squash_merge.py', 'only_review_is_red'):
        (1, "GitHub's REST answer (`gh api`), read by _lib_input.decode_bytes as JSON: no YAML is parsed"),
    ('scripts/tools/dx/independent_review.py', '_rules'):
        (1, "a rule pack at a commit (`git show`), read by _lib_input.decode_bytes to count the rules a PR changes: this tool's own count, nothing deployed reads it"),
    ('scripts/tools/ops/lint_custom_rules.py', 'main'):
        (1, "the custom-rule lint policy (--policy), this tool's own input"),
    ('scripts/tools/ops/rule_pack_diff.py', 'main'):
        (1, "--from and --to, read through _lib_input.documents as text (#4040): no YAML is parsed in Python, da-read prometheus-rules reads them"),
    ('scripts/tools/ops/runtime_audit.py', 'RuntimeAuditor._load_runtime'):
        (1, "a saved /api/v1/rules answer (--runtime-json), read through _lib_input.document as JSON (#3445): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/scaffold_tenant.py', 'run_from_onboard'):
        (1, "onboard-hints.json (--from-onboard), read through _lib_input.document as JSON (#3445): the scan reads names, no YAML is parsed"),
    ('scripts/tools/ops/shadow_verify.py', 'judge_inputs'):
        (1, 'the prefix-mapping file (YAML), the readiness JSON and the report CSV (text), migration inputs read only by Python tools'),
    # #3797: the G1 `file` / Python-read `reader` inputs, declared documents now.
    ('scripts/tools/_lib_tenant_state.py', 'load_state'):
        (2, "`tenant-api state show` JSON (--state), read through _lib_input.document as text (#3797), then _lib_input.decode_bytes as JSON (#4693): no YAML is parsed in Python"),
    ('scripts/tools/ops/_grar_render.py', 'load_base_config_file'):
        (1, "the base Alertmanager config by path (a library caller's), read through _lib_input.document as text (#3797): no YAML is parsed in Python, da-read alertmanager reads it"),
    ('scripts/tools/ops/explain_keys.py', '_main'):
        (1, "the expected verdicts (--assert), read through _lib_input.document as JSON (#3797): no YAML is parsed"),
    ('scripts/tools/ops/explain_route.py', 'main'):
        (1, "the base Alertmanager config (--base-config), read through _lib_input.document as text (#3797): no YAML is parsed in Python, da-read alertmanager reads it"),
    ('scripts/tools/ops/generate_alertmanager_routes.py', '_run'):
        (1, "the base Alertmanager config (--base-config), read through _lib_input.document as text (#3797): no YAML is parsed in Python, da-read alertmanager reads it"),
    ('scripts/tools/ops/_grar_validate.py', 'resolve_policy'):
        (1, 'the deployment policy (--policy); its reader is the generator itself (Python), tenant-api only hashes it'),
    ('scripts/tools/ops/migrate_rule.py', 'main'):
        (2, "the rule file (input_file), read through _lib_input.document as text (#4040): no YAML is parsed in Python, da-read prometheus-rules reads it; "
            "and the self-lint's --policy (#4226), decoded as lint_custom_rules.POLICY_DOCUMENT, the custom-rule lint's own policy that only Python reads"),
    ('scripts/tools/ops/verify_shared_rules.py', 'main'):
        (1, "the series list (--series), read through _lib_input.document as JSON: no YAML is parsed"),
    ('scripts/tools/ops/verify_shared_rules.py', '_onboard_files'):
        (1, "onboard's shared-rules.csv, decoded as CSV: no YAML is parsed in Python, da-read prometheus-rules reads the rule file beside it"),
    ('scripts/tools/ops/onboard_platform.py', 'main'):
        (2, "--alertmanager-config and --scrape-config, read through _lib_input.document as text (#3797): no YAML is parsed in Python, da-crdecode and da-read read them"),
    ('scripts/tools/ops/operator_check.py', 'load_mount_list'):
        (1, "generate-routes --secret-mounts-out's list (--secret-mounts), read through _lib_input.document as JSON (#3797): no YAML is parsed"),
    ('scripts/tools/ops/policy_engine.py', '_main'):
        (1, "a standalone policy file (--policy), read through _lib_input.document as text (#3797): no YAML is parsed in Python, da-guard parse-tree reads it"),
    ('scripts/tools/ops/lint_custom_rules.py', 'builtin_policy'):
        (1, "#4099 the custom-rule lint's built-in policy (.github/custom-rule-policy.yaml, shipped in the image), decoded as a --policy is; only Python reads it"),
    ('scripts/tools/ops/validate_config.py', '_main'):
        (1, "a standalone policy file (--policy-dsl), read through _lib_input.document as text (#3797): no YAML is parsed in Python, da-guard parse-tree reads it"),
    ('scripts/tools/ops/silencer_drift_check.py', 'main'):
        (1, "an amtool silence dump (--silences-file), read through _lib_input.document as JSON (#3445): the scan reads names, no YAML is parsed"),
    ('scripts/tools/validate_all.py', '_check_inputs'):
        (1, ".pre-commit-config.yaml, read only by pre-commit (Python): each check's files:/exclude: decide what --smart/--watch run (#4570)"),
}

DEBT: dict = {}
