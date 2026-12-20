"""DA_LANG bilingual ``--help`` behavioral contract gate.

THE CONTRACT
------------
``docs/internal/dev-rules.md`` §9（i18n 三層架構）Layer 3 mandates: Python CLI
tools (``scripts/tools/**``) switch their argparse help strings via
``detect_cli_lang()`` (env order ``DA_LANG`` > ``LC_ALL`` > ``LANG``; explicit
``DA_LANG`` always wins — pinned by tests/shared/test_property_tools.py).
The observable form of that contract, per bilingual tool:

    DA_LANG=zh_TW.UTF-8 <tool> --help   → exit 0, output contains CJK
    DA_LANG=en_US.UTF-8 <tool> --help   → exit 0, output != the zh output

WHY THIS FILE EXISTS
--------------------
The bilingual help contract (dev-rules §9 L3) is enforced here by running
``--help``, not only by reading the source: a source check (does it mention
``detect_cli_lang`` / ``_HELP``?) cannot tell whether the switch still works.
What runs for which tool is under SCOPE below.

SCOPE — corpus and its four-way partition
-----------------------------------------
Corpus = ``collect_tools()`` imported from ``test_tool_exit_codes.py``
(single source of truth — ops/dx/lint ``*.py``, no ``_``-prefixed libs).
Every tool is in exactly ONE bucket; a NEW tool that names itself in no
allowlist below lands in the BILINGUAL bucket by default and must therefore
either really implement bilingual help or add itself (with a reason) to an
allowlist — there is no silent escape (``test_partition_is_exact``).

* BILINGUAL (derived complement, 37 — all pass; repair queue empty) — the
  behavioral assertions above run per tool.
* ``ENGLISH_ONLY`` (142) — dx convention: non-customer-facing internal tools
  may ship English-only help. RATCHET: shrink-only — the gate runs each one
  under ``DA_LANG=zh`` and turns RED the moment its help gains CJK, forcing
  the entry OUT of the allowlist and INTO the bilingual contract.
* ``CHINESE_ONLY_HELP`` (28) — help text is Chinese(-mixed) with NO
  ``detect_cli_lang`` wiring at all: single-language by construction, legal
  under the ZH-primary SSOT policy (dev-rules §9b) for internal tooling.
  RATCHET: the gate asserts the wiring stays absent — the moment one of
  these adopts ``detect_cli_lang`` it must graduate to BILINGUAL.
* ``KNOWN_BROKEN_BILINGUAL`` (0) — repair queue for tools that have the
  wiring but whose ``--help`` does not respond to it. Now EMPTY: its sole
  entry (runtime_audit.py) had its help routed through i18n() and graduated
  to BILINGUAL. Entries are xfail(strict) so a fix forces de-listing.

COST DESIGN (why not a blind full-matrix sweep)
-----------------------------------------------
Subprocess budget = 2×|BILINGUAL| + 1×|ENGLISH_ONLY| + 1×|CHINESE_ONLY|
= 2×37 + 141 + 28 = 243 (vs 376 already spent by test_tool_exit_codes).
The allowlists are known-conclusion sets: one zh-help run suffices to verify
"still no CJK" / "still has CJK" — an en-side run there would prove nothing
this gate asserts. The CHINESE_ONLY wiring ratchet is a source-text check
(zero subprocesses).

HONEST BOUNDARIES
-----------------
* The en output is asserted *different from zh*, NOT CJK-free — bilingual
  content purity is a different lint's jurisdiction, not this gate's.
* Only ``--help`` is gated. Runtime-message i18n (a tool may wire
  ``detect_cli_lang`` for its report strings as well as its help — as
  operator_check.py does since #1560, which took it out of ENGLISH_ONLY) is
  out of scope here.
* Windows hosts: children print CJK safely because tests/conftest.py forces
  ``PYTHONIOENCODING=utf-8`` into the inherited env (session autouse).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

from test_tool_exit_codes import collect_tools

ALL_TOOLS = collect_tools()
BY_NAME = {t.name: t for t in ALL_TOOLS}

# CJK Unified Ideographs (U+4E00–U+9FFF) — presence marks a zh help string.
CJK_RE = re.compile(r"[一-鿿]")

TIMEOUT_S = 20

ZH = "zh_TW.UTF-8"
EN = "en_US.UTF-8"


def _run_help(tool_name: str, lang: str) -> subprocess.CompletedProcess:
    """Run ``<tool> --help`` with DA_LANG=<lang>.

    ``detect_cli_lang`` early-returns on an explicit zh/en ``DA_LANG``
    prefix (it beats LC_ALL/LANG), so the host locale needs no scrubbing.
    PYTHONIOENCODING=utf-8 is inherited from the conftest session fixture.
    """
    env = dict(os.environ)
    env["DA_LANG"] = lang
    return subprocess.run(
        [sys.executable, str(BY_NAME[tool_name]), "--help"],
        capture_output=True, timeout=TIMEOUT_S, env=env,
    )


def _stdout(proc: subprocess.CompletedProcess) -> str:
    return proc.stdout.decode("utf-8", "replace")


# ═══════════════════════════════════════════════════════════════════════════
# ENGLISH_ONLY allowlist — name → one-line reason. Shrink-only ratchet.
# ═══════════════════════════════════════════════════════════════════════════
_R_OPS = ("ops tool authored with English-only help; bilingual wiring never "
          "added")
_R_DX = "dx internal tool (not customer-facing) — English-only per dx convention"
_R_LINT = "lint/CI gate (dev-internal) — English-only per dx convention"
_R_LINT_RT = ("lint tool with detect_cli_lang wired for runtime messages "
              "only; --help body is English-only")

ENGLISH_ONLY: dict[str, str] = {
    # ── scripts/tools/ops ──────────────────────────────────────────────
    "analyze_rule_pack_gaps.py": _R_OPS,
    "assemble_config_dir.py": _R_OPS,
    "backtest_threshold.py": _R_OPS,
    "batch_diagnose.py": _R_OPS,
    "blind_spot_discovery.py": _R_OPS,
    "byo_check.py": _R_OPS,
    "config_diff.py": _R_OPS,
    "cutover_tenant.py": _R_OPS,
    "da_assembler.py": _R_OPS,
    "federation_check.py": _R_OPS,
    "federation_keygen.py": _R_OPS,
    "generate_alertmanager_routes.py": _R_OPS,
    # #2901: a long-running service the chart starts with fixed flags, never
    # run by hand; its answers are HTTP JSON, not prose.
    "generator_service.py": "container service started by the chart, not an operator CLI; English-only help",
    "grafana_import.py": _R_OPS,
    "lint_custom_rules.py": _R_OPS,
    "onboard_platform.py": _R_OPS,
    "patch_config.py": _R_OPS,
    "rule_pack_diff.py": _R_OPS,
    "shadow_verify.py": _R_OPS,
    "silencer_drift_check.py": _R_OPS,
    "state_reconcile.py": _R_OPS,
    # ── scripts/tools/dx ───────────────────────────────────────────────
    "add_frontmatter.py": _R_DX,
    "adr_refs.py": _R_DX,
    "agent_output_metrics.py": _R_DX,
    "analyze_bench_history.py": _R_DX,
    "bench_verdict.py": _R_DX,
    "axe_lite_static.py": _R_DX,
    "bump_playbook_versions.py": _R_DX,
    "check_aria_references.py": _R_LINT,
    "compile_custom_alerts.py": _R_DX,
    "coverage_delta.py": _R_DX,
    "converge_status.py": _R_DX,
    "coverage_gap_analysis.py": _R_DX,
    "describe_tenant.py": _R_DX,
    "diag_pr_ci.py": _R_DX,
    "doc_coverage.py": _R_DX,
    "gen_adr_checks.py": _R_DX,
    "gen_agent_adapters.py": _R_DX,
    "gen_recipe_contract.py": _R_DX,
    "gen_tenant_id_json.py": _R_DX,
    "generate_adr_index.py": _R_DX,
    "generate_planning_index.py": _R_DX,
    "gen_am_duration_json.py": _R_DX,
    "gen_test_infra_table.py": _R_DX,
    "generate_alert_reference.py": _R_DX,
    "generate_changelog.py": _R_DX,
    "generate_crd_schemas.py": _R_DX,
    "generate_nav.py": _R_DX,
    "generate_platform_data.py": _R_DX,
    "generate_rule_pack_readme.py": _R_DX,
    "generate_rulepack_configmaps.py": _R_DX,
    "generate_rulepack_derived.py": _R_DX,
    "generate_tenant_fixture.py": _R_DX,
    "generate_tenant_metadata.py": _R_DX,
    "measure_judgement_budget.py": _R_DX,
    "migrate_conf_d.py": _R_DX,
    "pair_bench_ratio.py": _R_DX,
    "paired_trend_watch.py": _R_DX,
    "render_soak_diff.py": _R_DX,
    # #3799: maintainer runs it on a Renovate PR branch; output is file paths,
    # image refs and the go/make commands it runs.
    "renovate_fixup.py": _R_DX,
    # #5052: maintainer runs it on a Renovate toolchain PR branch; output is
    # pin keys, URLs and file paths.
    "toolchain_fixup.py": _R_DX,
    "reword_chain.py": _R_DX,
    "run_chaos_soak.py": _R_DX,
    "scaffold_lint.py": _R_DX,
    "sync_schema.py": _R_DX,
    "tenant_verify.py": _R_DX,
    # #4999: maintainer reads CI job durations against their caps; output is
    # a table of workflow file, job id and minutes.
    "workflow_timeouts.py": _R_DX,
    # ── scripts/tools/lint ─────────────────────────────────────────────
    "check_account_registry_monotonic.py": _R_LINT,
    "check_ad_hoc_git_scripts.py": _R_LINT,
    "check_admin_config_schema.py": _R_LINT,
    "check_adr_section_refs.py": _R_LINT,
    "check_bat_ascii_purity.py": _R_LINT,
    "check_bilingual_annotations.py": _R_LINT,
    "check_bilingual_content.py": _R_LINT,
    "check_changelog_no_tbd.py": _R_LINT,
    "check_changelog_tag_parity.py": _R_LINT,
    "check_cli_coverage.py": _R_LINT,
    "check_cli_default_drift.py": _R_LINT,
    "check_cli_contract.py": _R_LINT,
    "check_codename_gate.py": _R_LINT,
    "check_codename_leak.py": _R_LINT,
    "check_commit_scope_doc.py": _R_LINT,
    "check_confd_schema.py": _R_LINT,
    "check_configmap_mount_completeness.py": _R_LINT,
    "check_cross_ns_url_consistency.py": _R_LINT,
    "check_datools_version_literals.py": _R_LINT,
    "check_dev_bypass_manifest.py": _R_LINT,
    "check_dev_rules_enforcement.py": _R_LINT,
    "check_devrules_size.py": _R_LINT,
    "check_doc_datools_cmds.py": _R_LINT,
    "check_docs_site_loads.py": _R_LINT,
    "check_doc_k8s_refs.py": _R_LINT,
    "check_doc_links.py": _R_LINT,
    "check_doc_quotes.py": _R_LINT,
    "check_env_bool_parsers.py": _R_LINT,
    "check_eslint_suppressions.py": _R_LINT,
    "check_flaky_registry.py": _R_LINT,
    "check_frontmatter_versions.py": _R_LINT,
    "check_go_fmt.py": _R_LINT,
    "check_ha_threshold_aggregation.py": _R_LINT,
    "check_hardcode_tenant.py": _R_LINT,
    "check_head_blob_hygiene.py": _R_LINT,
    "check_helm_values_secrets.py": _R_LINT,
    "check_hub_badge_drift.py": _R_LINT,
    "check_iac_helm.py": _R_LINT,
    "check_iac_vibe_rules.py": _R_LINT,
    "check_includes_sync.py": _R_LINT,
    "check_jsx_loader_compat.py": _R_LINT,
    "check_k8s_manifests.py": _R_LINT,
    "check_ksm_version_allowlist.py": _R_LINT,
    "check_leftouterjoin_enrichment.py": _R_LINT,
    "check_lint_toolchain_fit.py": _R_LINT,
    "check_log_egress_policy.py": _R_LINT,
    "check_md_yaml_drift.py": _R_LINT,
    "check_open_encoding.py": _R_LINT,
    "check_orphan_docs.py": _R_LINT,
    "check_orphan_lint.py": _R_LINT,
    "check_path_metadata_consistency.py": _R_LINT,
    "check_pint.py": _R_LINT,
    "check_pipestatus_errexit.py": _R_LINT,
    "check_planning_status_sync.py": _R_LINT,
    "check_playwright_rtl_drift.py": _R_LINT,
    "check_portal_audience_enum.py": _R_LINT,
    "check_hub_registry.py": _R_LINT,
    "check_portal_bundle_size.py": _R_LINT,
    "check_pr_scope_drift.py": _R_LINT,
    "check_property_coverage.py": _R_LINT,
    "check_repo_name.py": _R_LINT,
    "check_retire_drift.py": _R_LINT,
    "check_routing_profiles.py": _R_LINT_RT,
    "check_rulepack_header_history.py": _R_LINT,
    "check_scheduled_failure_report.py": _R_LINT,
    "check_session_guard_liveness.py": _R_LINT,
    "check_single_writer_invariant.py": _R_LINT,
    "check_skip_a11y_justification.py": _R_LINT,
    "check_structure.py": _R_LINT,
    "check_subprocess_timeout.py": _R_LINT,
    "check_tenant_api_comment_history.py": _R_LINT,
    "check_threshold_observed_map.py": _R_LINT,
    "check_tool_registry_jsx_parity.py": _R_LINT,
    "check_undefined_tokens.py": _R_LINT,
    "check_unpinned_deps.py": _R_LINT,
    "check_vmalert_coverage.py": _R_LINT,
    "check_cluster_identity.py": _R_LINT,
    "check_jsx_linecount.py": _R_LINT,
    "check_window_x_no_fallback.py": _R_LINT,
    "check_workflow_git_push_permissions.py": _R_LINT,
    "check_workload_closure_drift.py": _R_LINT,
    "detect_sed_damage.py": _R_LINT,
    "fix_file_hygiene.py": _R_LINT,
    "lint_html_doc_links.py": _R_LINT,
    "lint_jsx_syntax.py": _R_LINT,
    "lint_tool_consistency.py": _R_LINT,
    "trufflehog_to_sarif.py": _R_LINT,
    "validate_mermaid.py": _R_LINT,
    # ── scripts/tools (top level) ─────────────────────────────────────
    # In the corpus since #1642 widened collect_tools() to the top level; it
    # is the runner behind `make lint-docs` and the required check
    # `Drift Detection (validate_all.py)`, absent from da-tools' COMMAND_MAP,
    # never invoked by a customer. Its help was English-only all along — the
    # question was simply never asked because no gate enumerated the file.
    "validate_all.py": _R_DX,
}

# ═══════════════════════════════════════════════════════════════════════════
# CHINESE_ONLY_HELP — CJK help, NO detect_cli_lang wiring (single-language by
# construction; legal for internal tooling under ZH-primary SSOT, §9b).
# Graduation path: adopting detect_cli_lang turns the wiring ratchet red →
# remove the entry here, the tool then falls into BILINGUAL enforcement.
# ═══════════════════════════════════════════════════════════════════════════
_R_ZH = ("Chinese-only help, no detect_cli_lang wiring — internal tool under "
         "ZH-primary SSOT (dev-rules §9b)")

CHINESE_ONLY_HELP: dict[str, str] = {
    # ── scripts/tools/ops ──────────────────────────────────────────────
    "baseline_discovery.py": _R_ZH,
    "check_alert.py": _R_ZH,
    "deprecate_rule.py": _R_ZH,
    "migrate_rule.py": _R_ZH,
    "offboard_tenant.py": _R_ZH,
    "validate_migration.py": _R_ZH,
    # ── scripts/tools/dx ───────────────────────────────────────────────
    "bump_docs.py": _R_ZH,
    "generate_byo_rulepack_table.py": _R_ZH,
    "generate_datools_command_docs.py": _R_ZH,
    "generate_doc_map.py": _R_ZH,
    "generate_rule_pack_stats.py": _R_ZH,
    "generate_tool_map.py": _R_ZH,
    "inject_waveform.py": _R_ZH,
    "migrate_ssot_language.py": _R_ZH,
    "pr_preflight.py": _R_ZH,
    "scan_component_health.py": _R_ZH,
    "verify_diff.py": _R_ZH,  # upstream #1156 (rebase r4): 中文-only help, no wiring
    "waveform_compile.py": _R_ZH,
    "waveform_score.py": _R_ZH,
    # ── scripts/tools/lint ─────────────────────────────────────────────
    "check_bilingual_structure.py": _R_ZH,
    "check_build_completeness.py": _R_ZH,
    "check_jsx_i18n.py": _R_ZH,
    "check_makefile_targets.py": _R_ZH,
    "check_playbook_freshness.py": _R_ZH,
    "validate_docs_versions.py": _R_ZH,
}

# ═══════════════════════════════════════════════════════════════════════════
# KNOWN_BROKEN_BILINGUAL — real wiring bugs, DELIBERATELY NOT FIXED in the
# gate-landing wave (fixing help output is a behavior change owned by the
# PM). xfail(strict): once fixed, the XPASS turns this gate red and forces
# the entry's removal — the list can only shrink.
# ═══════════════════════════════════════════════════════════════════════════
# Repair queue is now EMPTY: runtime_audit.py's argparse help was routed
# through its existing i18n() table (DA_LANG-responsive), so it graduated to
# full BILINGUAL enforcement. A future genuine wiring bug would be listed here
# with a phenomenon description + xfail(strict); the count pin below (<=0)
# forces that addition to be a deliberate, reviewed bump.
KNOWN_BROKEN_BILINGUAL: dict[str, str] = {}

# Derived complement: everything not explicitly allowlisted must behave
# bilingually. A brand-new tool lands here by default — no silent escape.
BILINGUAL = sorted(
    n for n in BY_NAME
    if n not in ENGLISH_ONLY and n not in CHINESE_ONLY_HELP
)

_BILINGUAL_PARAMS = [
    pytest.param(
        n,
        marks=pytest.mark.xfail(reason=KNOWN_BROKEN_BILINGUAL[n], strict=True),
    ) if n in KNOWN_BROKEN_BILINGUAL else n
    for n in BILINGUAL
]


# ═══════════════════════════════════════════════════════════════════════════
# Meta-tests — keep the partition honest
# ═══════════════════════════════════════════════════════════════════════════
def test_no_duplicate_tool_basenames():
    """The partition is keyed by basename; a collision would make it ambiguous."""
    names = [t.name for t in ALL_TOOLS]
    dupes = sorted({n for n in names if names.count(n) > 1})
    assert not dupes, (
        f"duplicate tool basenames across ops/dx/lint break name-keyed "
        f"classification: {dupes}"
    )


def test_partition_is_exact():
    """allowlists ∪ derived-bilingual == corpus, pairwise disjoint, no stale names.

    This is the no-silent-escape guarantee: a new tool that is in no
    allowlist is BILINGUAL by definition and immediately subject to the
    behavioral assertions below.
    """
    corpus = set(BY_NAME)
    for label, listed in (
        ("ENGLISH_ONLY", ENGLISH_ONLY),
        ("CHINESE_ONLY_HELP", CHINESE_ONLY_HELP),
        ("KNOWN_BROKEN_BILINGUAL", KNOWN_BROKEN_BILINGUAL),
    ):
        stale = sorted(set(listed) - corpus)
        assert not stale, (
            f"{label} names tool(s) that no longer exist "
            f"(renamed/removed — clean the list): {stale}"
        )

    overlap = sorted(set(ENGLISH_ONLY) & set(CHINESE_ONLY_HELP))
    assert not overlap, f"tool(s) in BOTH allowlists (pick one): {overlap}"

    misplaced = sorted(
        set(KNOWN_BROKEN_BILINGUAL)
        & (set(ENGLISH_ONLY) | set(CHINESE_ONLY_HELP))
    )
    assert not misplaced, (
        f"KNOWN_BROKEN_BILINGUAL entries must NOT also be allowlisted "
        f"(they are broken *bilingual* tools): {misplaced}"
    )

    assert BILINGUAL, "derived bilingual set is empty — partition is broken"
    # Set identity: derived ∪ allowlists == corpus (tautological given the
    # derivation, asserted anyway as a guard against future refactors).
    assert set(BILINGUAL) | set(ENGLISH_ONLY) | set(CHINESE_ONLY_HELP) == corpus


def test_allowlists_shrink_only_count_pin():
    """Count pin：讓「shrink-only」成為機械保證而非慣例（W5 盲審 F1）。

    沒有這個 pin，新工具作者把純英文 help 的工具直接加進 ENGLISH_ONLY
    就能靜默繞過雙語 enforcement（gate 全綠、名單無聲成長）。pin 之後
    任何成長都必須顯式 bump 這裡的數字——這正是想要的 review 摩擦；
    縮減（工具畢業成雙語）不需 bump。
    """
    # pin 137: back DOWN from 139. check_image_pin_capability.py and
    # check_portal_asset_shipping.py were briefly allowlisted when they landed
    # (#1240 / #1241) and have since graduated to the bilingual contract — the
    # direction this ratchet exists to encourage. Re-tightening rather than
    # leaving the pin at 139 matters: unclaimed headroom lets the NEXT
    # English-only tool slip in without the explicit, reviewed bump the
    # docstring above promises.
    # pin 138: bumped from 137 for pair_bench_ratio.py (#1441 / TRK-359), the
    # ADR-032 nightly paired-ratio tool. Same class as its sibling
    # analyze_bench_history.py, already here: a dx CLI invoked only by
    # bench-record.yaml, never by a customer. Worth recording HOW it got here —
    # it was not written English-only on purpose, it was written with an
    # English docstring that had one Chinese fragment (`§待決 5`) left in it,
    # and this gate's ratchet is what surfaced the inconsistency. The fragment
    # is now English; the tool is English-only by decision rather than by
    # accident.
    # pin 139: bumped from 138 for converge_status.py (TRK-360), the
    # multi-round convergence ledger reader. Same class as coverage_delta.py
    # already here: a dx CLI invoked by `make converge-status` and by agents
    # mid-session, never by a customer. English-only by decision — its whole
    # output is stop-rule verdicts quoted from in-repo issue numbers, and the
    # protocol it serves (the vibe-converge skill) carries the Chinese prose.
    # pin 140: bumped from 139 for gen_agent_adapters.py (TRK-361), the
    # neutral-SSOT → per-vendor adapter generator. Same class as the sibling
    # generate_* tools already here: a dx CLI invoked by `make agent-adapters`
    # and by a pre-commit drift gate, never by a customer. Its whole output is
    # file paths and a drift verdict.
    # pin 141: bumped from 140 for check_workload_closure_drift.py (TRK-359,
    # ADR-032 PR-A), the lint that stops the workload-closure helper list in
    # bench-workload-effect.yaml from silently diverging from its SSOT in
    # .github/bench-reference.yaml. Same class as the 81 sibling lints already
    # here: a pre-commit/CI gate, never invoked by a customer. Its whole output
    # is two file paths and an agree/disagree verdict. ⛔ Recorded as a
    # deliberate choice, not a default: scripts/tools/lint/ is 81 English-only
    # to 0 bilingual, so wiring detect_cli_lang() here would have made this the
    # lone exception in its own directory rather than the start of a trend.
    # pin 142: bumped from 141 for paired_trend_watch.py (TRK-359, ADR-032
    # PR-B1), the paired-measurement trend verdict. Same class as the two
    # siblings already here — pair_bench_ratio.py produces the nightly's ratios
    # and analyze_bench_history.py judges the absolute series; this judges the
    # paired one. A dx CLI invoked by bench-record.yaml and by a maintainer
    # replaying an archival dataset, never by a customer, and its output is a
    # GitHub step summary that sits directly beneath the existing English one
    # that job already writes.
    # ⛔ Worth recording what is NOT claimed by this entry: the tool's rendered
    # SUMMARY is not CJK-free. It quotes ADR section names (`§待決 5`) as
    # identifiers, exactly as analyze_paired.py does and as review accepted on
    # #1498, and it carries TWO verbatim Chinese quotations from the ADR, both
    # glossed in English inline so they stay checkable against their Chinese
    # source without being opaque to a reader who cannot read it:
    # `不判定也不關票` in the gap-handling note, and `無法評估`/`無發現` in the
    # could-not-judge section. (This comment said "one" until review counted
    # them — the second only renders when that section is non-empty, which the
    # frozen dataset never triggers.)
    # Only `--help` is this gate's jurisdiction, and that is English.
    # pin 143: bumped from 142 for check_cli_default_drift.py (#1556), the
    # cli-reference default-column ↔ argparse-defaults gate. Same class as the
    # `_R_LINT` siblings it sits beside: a lint wired to the `Drift Detection`
    # required check and to `make lint-docs`, never invoked by a customer.
    # ⛔ A choice, not a default — `scripts/tools/lint/` is English-only across
    # the board, so wiring detect_cli_lang() here would make it the lone
    # exception in its own directory rather than the start of a trend. Its
    # output is `[DRIFT] <file>:<line> <cmd> <flag>` plus a five-bucket count
    # line: identifiers and numbers.
    # pin 144: bumped from 143 for check_env_bool_parsers.py (ADR-034), the
    # gate that stops a hand-rolled env-to-bool parser from coming back after
    # #1624 removed the last one in the repo. Same class as the `_R_LINT`
    # siblings it sits beside: a pre-commit/CI gate, never invoked by a
    # customer, and its whole output is a file:line, the offending literals,
    # and a pointer to strconv.ParseBool.
    # ⛔ A choice, not a default — `scripts/tools/lint/` is English-only across
    # the board, so wiring detect_cli_lang() here would make it the lone
    # exception in its own directory rather than the start of a trend. The same
    # reasoning the check_workload_closure_drift.py and check_cli_default_drift.py
    # entries already record.
    # pin 145: bumped from 144 for write_baseline_marker.py (TRK-371 / #1635),
    # which writes the `bench-baseline.rows` completeness marker. Same class as
    # the three ADR-032 siblings already here — pair_bench_ratio.py,
    # analyze_bench_history.py and paired_trend_watch.py: a dx CLI invoked from
    # bench-record.yaml's two baseline steps and nowhere else, never by a
    # customer. Its entire output is one `baseline rows: N (marker: <path>)`
    # line and `::error::` refusals addressed to an Actions log.
    # ⛔ Recorded as a decision, not a default. `scripts/tools/dx/` is
    # overwhelmingly English-only and the three tools this one is wired
    # between are all in this list, so wiring detect_cli_lang() here would make
    # it the lone bilingual exception inside its own ADR-032 tool family. Same
    # reasoning the paired_trend_watch.py and check_workload_closure_drift.py
    # entries already record.
    # ⚠️ Worth recording HOW this entry got here: not by design review but by
    # this gate turning the PR red. The tool was written without anyone asking
    # the bilingual question, and the ratchet is what forced the question to be
    # answered explicitly — which is the behaviour the ratchet exists for.
    # pin 146: bumped from 145 for analyze_probe.py (TRK-373 / #1731), the probe
    # summary whose computation used to exist twice — inline in
    # bench-probe-write-latency.yaml and in the bench-probe-2026-09 audit
    # directory. A dx CLI invoked by that workflow's Summarize step and by a
    # maintainer recomputing the archived report, never by a customer.
    # ⛔ A decision, not a default: `scripts/tools/dx/` is overwhelmingly
    # English-only and the sibling this one sits beside (analyze_bench_history.py)
    # is already here, so wiring detect_cli_lang() would make it the lone
    # bilingual exception in its own family.
    # ⚠️ What this entry does NOT claim: the tool's rendered OUTPUT is far from
    # CJK-free. Its CI renderer is almost entirely Chinese — that text moved here
    # verbatim from the workflow heredoc it replaced, and dev-rules §9c forbids
    # translating only the lines a change happens to touch. Only `--help` is this
    # gate's jurisdiction, and that is English.
    # ⚠️ Worth recording HOW this entry got here: not by design review but by this
    # gate turning the PR red. The bilingual question was never asked while the
    # tool was being written; the ratchet is what forced it to be answered.
    # pin 147: bumped from 146 for validate_all.py (#1642). Not a new tool —
    # the corpus grew: collect_tools() now walks the top level of
    # scripts/tools/, so the runner behind the required check `Drift
    # Detection (validate_all.py)` is enumerated for the first time and this
    # gate asked the bilingual question of it for the first time. Same class
    # as the dx CLIs already here: invoked by `make lint-docs` and docs-ci,
    # never by a customer; its --help was English-only before #1642 and is
    # unchanged. ⛔ A decision, not a default — wiring detect_cli_lang() into
    # a 30-flag internal runner would make it the lone bilingual exception
    # among the tools it drives.
    # pin 148: bumped from 147 for check_cli_contract.py (#1379). Same class as
    # check_cli_default_drift.py beside it: a `scripts/tools/lint/` gate wired
    # to Drift Detection, `make lint-docs` and pre-commit, never invoked by a
    # customer; that directory is English-only across the board.
    # pin 149: bumped from 148 for agent_output_metrics.py (agent-harness
    # plan PR-A): a dx measurement CLI for maintainers, never customer-facing.
    # pin 150: bumped from 149 for generate_crd_schemas.py (#1353), which
    # re-vendors the upstream CRD schemas that `check_md_yaml_drift.py
    # --check crd` validates documentation against. Same class as the sibling
    # generate_* tools already here: a dx CLI invoked by `make crd-schemas`,
    # never by a customer, whose whole output is file paths and a drift
    # verdict. ⛔ A deliberate choice, not a default — its consumer is a
    # scripts/tools/lint/ gate, and that directory is English-only across the
    # board, so wiring detect_cli_lang() here would make the generator speak a
    # language the thing it feeds never does.
    # pin 151: bumped from 150 for check_pipestatus_errexit.py (TRK-382 /
    # #1845), the pre-commit gate for a PIPESTATUS read under errexit+pipefail.
    # Same class as the `_R_LINT` siblings it sits beside: a pre-commit/CI gate,
    # never invoked by a customer, whose output is file:line and a counts line.
    # ⛔ A choice, not a default — `scripts/tools/lint/` is English-only across
    # the board. ⚠️ Found the way write_baseline_marker.py's entry records: this
    # gate turned the PR red; the author had not run tests/shared/ locally.
    # pin 152: bumped from 151 for bench_verdict.py (#3468), the bench gate's
    # single benchstat reader. Same class as pair_bench_ratio.py and
    # analyze_bench_history.py beside it: a dx CLI invoked only by
    # scripts/tools/ops/bench_gate_compare.sh inside CI, never by a customer;
    # its output is GitHub step outputs and ::notice:: lines, which the three
    # bench workflows render in English. ⚠️ Found the same way as
    # check_pipestatus_errexit.py: this gate turned the PR red.
    # pin 151: lowered from 152 when write_baseline_marker.py was deleted
    # together with the absolute-ns/op trend watchdog it fed (ADR-032 §6
    # withdrawn). The ratchet follows the corpus down as well as up.
    # pin 152: bumped from 151 for check_adr_section_refs.py (ADR-027 §9
    # item 8), the gate that an `ADR-NNN §<section>` reference names a
    # section that exists. Same class as the `_R_LINT` siblings: a pre-commit
    # gate, never invoked by a customer; its output is path:line plus the
    # section it could not find.
    # pin 153: bumped from 152 for gen_adr_checks.py (#1040), the generator
    # that writes an ADR's list of checks from the marker comments in the
    # tests (docs/internal/test-map.md, "ADR 檢查標記"). Same class
    # as gen_agent_adapters.py beside it: a dx regen CLI run by the
    # `adr-checks-drift` pre-commit hook and CI, never by a customer; its
    # output is the paths it rewrote or would rewrite. ⚠️ Found the same way
    # as check_pipestatus_errexit.py: this gate turned the PR red.
    # pin 154: bumped from 153 for check_docs_site_loads.py (#4918), the
    # check that the built docs site loads no third-party file unpinned. Same
    # class as the `_R_LINT` siblings: run by mkdocs_strict_check.sh (docs-ci,
    # pre-push), never by a customer; its output is page: URL: reason.
    # pin 156: bumped from 154 for generate_adr_index.py and
    # generate_planning_index.py — not new tools: #5021 moved them from
    # scripts/dx/ (outside this gate's population) into scripts/tools/dx/.
    # Same class as gen_adr_checks.py: dx regen CLIs run by `make adr-index`
    # / `make planning-index` and their pre-commit drift hooks, never by a
    # customer; their output is the drift diff or the paths they rewrote.
    # pin 156: lowered from 156 to 155 when analyze_probe.py was deleted
    # together with bench-probe-write-latency.yaml, its only caller (#5052);
    # raised back to 156 for adr_refs.py (#5054), which moves every
    # reference of an ADR to another and renames a section with its
    # references. Same class as gen_adr_checks.py: a dx CLI run by
    # `make adr-move` / `make adr-rename-section` while editing docs/adr,
    # never by a customer; its output is the paths it rewrote or would.
    assert len(ENGLISH_ONLY) <= 156, (
        f"ENGLISH_ONLY grew to {len(ENGLISH_ONLY)} (pin=156). Adding an "
        "English-only tool is allowed but must be an explicit, reviewed "
        "decision — bump this pin in the same commit and justify it."
    )
    # pin 27: lowered from 28 when check_design_token_usage.py was deleted
    # (#4404: its rules moved to ESLint). 28 was bumped from 27 for
    # generate_byo_rulepack_table.py (#1267), a dx
    # regen CLI whose help is Chinese like its sibling generate_rule_pack_stats.py
    # — same class, same allowlist. (27 was itself bumped from 26 for
    # verify_diff.py, an upstream Chinese-only-help dx CLI added by #1156.)
    assert len(CHINESE_ONLY_HELP) <= 27, (
        f"CHINESE_ONLY_HELP grew to {len(CHINESE_ONLY_HELP)} (pin=27). "
        "New tools should be bilingual (dev-rules §9); bump only with "
        "explicit justification."
    )
    # pin 0: repair queue emptied (runtime_audit.py graduated to BILINGUAL).
    # A future known-broken tool must be a deliberate, reviewed bump.
    assert len(KNOWN_BROKEN_BILINGUAL) <= 0, (
        f"KNOWN_BROKEN_BILINGUAL grew to {len(KNOWN_BROKEN_BILINGUAL)} "
        "(pin=0). This list is a repair queue, not an escape hatch — "
        "fix the tool instead of listing it."
    )


# ═══════════════════════════════════════════════════════════════════════════
# The gate — bilingual tools must actually switch on DA_LANG
# ═══════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("tool_name", _BILINGUAL_PARAMS)
def test_bilingual_help_responds_to_da_lang(tool_name):
    """DA_LANG=zh help carries CJK; DA_LANG=en help differs from it."""
    zh_proc = _run_help(tool_name, ZH)
    assert zh_proc.returncode == 0, (
        f"{tool_name}: --help under DA_LANG={ZH} exited "
        f"{zh_proc.returncode}\nstderr: "
        f"{zh_proc.stderr.decode('utf-8', 'replace')[:300]}"
    )
    zh_out = _stdout(zh_proc)
    assert CJK_RE.search(zh_out), (
        f"{tool_name}: DA_LANG={ZH} --help contains no CJK — the bilingual "
        f"contract (dev-rules §9 L3) is not implemented. Either wire "
        f"detect_cli_lang() into the help strings, or explicitly allowlist "
        f"the tool in ENGLISH_ONLY with a one-line reason.\n"
        f"stdout[:200]: {zh_out[:200]!r}"
    )

    en_proc = _run_help(tool_name, EN)
    assert en_proc.returncode == 0, (
        f"{tool_name}: --help under DA_LANG={EN} exited "
        f"{en_proc.returncode}\nstderr: "
        f"{en_proc.stderr.decode('utf-8', 'replace')[:300]}"
    )
    en_out = _stdout(en_proc)
    assert en_out != zh_out, (
        f"{tool_name}: --help output is IDENTICAL under DA_LANG=zh and "
        f"DA_LANG=en — detect_cli_lang() wiring exists in name only (or was "
        f"silently disconnected). If this is a newly-discovered wiring bug, "
        f"register it in KNOWN_BROKEN_BILINGUAL with a phenomenon "
        f"description; do not allowlist a bilingual tool as English-only."
    )


@pytest.mark.parametrize("tool_name", sorted(ENGLISH_ONLY))
def test_english_only_allowlist_ratchet(tool_name):
    """Shrink-only ratchet: an allowlisted tool whose help gains CJK must
    graduate OUT of ENGLISH_ONLY and into the bilingual contract."""
    proc = _run_help(tool_name, ZH)
    assert proc.returncode == 0, (
        f"{tool_name}: --help under DA_LANG={ZH} exited {proc.returncode}\n"
        f"stderr: {proc.stderr.decode('utf-8', 'replace')[:300]}"
    )
    out = _stdout(proc)
    assert not CJK_RE.search(out), (
        f"{tool_name} is allowlisted ENGLISH_ONLY but its zh --help now "
        f"contains CJK — it has (at least partially) gone bilingual. Remove "
        f"it from ENGLISH_ONLY so the behavioral contract applies "
        f"(allowlist only ever shrinks).\n"
        f"first CJK context: "
        f"{out[max(0, CJK_RE.search(out).start() - 40):CJK_RE.search(out).start() + 40]!r}"
    )


@pytest.mark.parametrize("tool_name", sorted(CHINESE_ONLY_HELP))
def test_chinese_only_help_stays_unwired(tool_name):
    """Chinese-only tools: help really is CJK, and the tool stays wiring-free.

    The wiring check is the graduation tripwire: the moment one of these
    imports detect_cli_lang it claims to be bilingual — move it to the
    BILINGUAL bucket (delete its entry here) so the behavioral contract
    applies. Source check costs zero subprocesses.
    """
    source = BY_NAME[tool_name].read_text(encoding="utf-8")
    assert "detect_cli_lang" not in source, (
        f"{tool_name} is registered CHINESE_ONLY_HELP but now references "
        f"detect_cli_lang — it claims bilingual support. Remove it from "
        f"CHINESE_ONLY_HELP so test_bilingual_help_responds_to_da_lang "
        f"enforces the real behavior."
    )
    proc = _run_help(tool_name, ZH)
    assert proc.returncode == 0, (
        f"{tool_name}: --help under DA_LANG={ZH} exited {proc.returncode}\n"
        f"stderr: {proc.stderr.decode('utf-8', 'replace')[:300]}"
    )
    assert CJK_RE.search(_stdout(proc)), (
        f"{tool_name} is registered CHINESE_ONLY_HELP but its help contains "
        f"no CJK anymore — reclassify it (ENGLISH_ONLY with a reason, or "
        f"bilingual)."
    )
