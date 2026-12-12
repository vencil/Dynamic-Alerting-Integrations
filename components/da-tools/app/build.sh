#!/usr/bin/env bash
# ── da-tools Container Build Script ─────────────────────────────────
#
# Assembles the Docker build context by copying tool scripts from
# scripts/tools/ into a temporary directory, then builds the image.
#
# Usage:
#   ./build.sh              # Build with default tag (da-tools:dev)
#   ./build.sh v0.1.0       # Build with specific version tag
#
# The build context layout:
#   app/
#   ├── Dockerfile
#   ├── entrypoint.py
#   ├── VERSION
#   └── tools/              ← copied from scripts/tools/
#       ├── _lib_python.py           (shared library)
#       ├── check_alert.py
#       ├── diagnose.py
#       ├── batch_diagnose.py
#       ├── baseline_discovery.py
#       ├── validate_migration.py
#       ├── backtest_threshold.py
#       ├── migrate_rule.py
#       ├── scaffold_tenant.py
#       ├── onboard_platform.py
#       ├── offboard_tenant.py
#       ├── deprecate_rule.py
#       ├── migrate_builtin_defaults.py
#       ├── cutover_tenant.py
#       ├── blind_spot_discovery.py
#       ├── lint_custom_rules.py
#       ├── config_diff.py
#       ├── generate_alertmanager_routes.py
#       ├── validate_config.py
#       ├── analyze_rule_pack_gaps.py
#       ├── patch_config.py
#       ├── alert_quality.py
#       ├── policy_engine.py
#       └── cardinality_forecasting.py
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
TOOLS_SRC="$PROJECT_ROOT/scripts/tools"

ASSEMBLE_ONLY=false
TAG="dev"
for arg in "$@"; do
    case "$arg" in
        --assemble-only) ASSEMBLE_ONLY=true ;;
        *) TAG="$arg" ;;
    esac
done
IMAGE_NAME="da-tools:$TAG"

# ── Assemble build context ──────────────────────────────────────────
echo "▸ Assembling build context..."
rm -rf "$SCRIPT_DIR/tools"
mkdir -p "$SCRIPT_DIR/tools"

# Copy only the tools we package (not test scripts or other artifacts)
TOOL_FILES=(
    # Shared library (imported by multiple tools)
    _lib_python.py
    # Prometheus API tools (portable)
    ops/check_alert.py
    ops/diagnose.py
    ops/batch_diagnose.py
    ops/baseline_discovery.py
    ops/validate_migration.py
    ops/backtest_threshold.py
    ops/cutover_tenant.py
    ops/blind_spot_discovery.py
    # #924 / ADR-028 — revocation-reconciler daemon (runs as a Deployment via
    # direct invoke; exempt from COMMAND_MAP, see _lint_helpers.BUILD_EXEMPT).
    ops/_federation_revocation_reconciler.py
    ops/alert_quality.py
    ops/alert_correlate.py
    # Config generation tools
    ops/generate_alertmanager_routes.py
    # v2.8.0 PR-3a — generate_alertmanager_routes split into 5 helpers
    # (validate / merge / parse / routes / render). All re-exported from
    # the main file so existing entrypoint.py / test imports work
    # unchanged. See scripts/tools/ops/_grar_*.py module docstrings.
    ops/_grar_validate.py
    ops/_grar_merge.py
    ops/_grar_parse.py
    ops/_grar_routes.py
    ops/_grar_render.py
    ops/explain_route.py
    ops/validate_config.py
    ops/analyze_rule_pack_gaps.py
    ops/patch_config.py
    # File system tools (offline)
    ops/migrate_rule.py
    ops/config_diff.py
    # #1516 (ADR-037) — renders both conf.d trees (da-guard served-values and
    # generate_alertmanager_routes.py, run beside it) and compares the renders;
    # imported by ops/config_diff, which ImportErrors without it.
    ops/_render_diff.py
    # Reads the rule packs (REPO_DATA_FILES below) to name the alerts a
    # threshold key reaches; shared by config_diff and patch_config --diff.
    ops/_threshold_alerts.py
    ops/scaffold_tenant.py
    # D-A PR-3 — the threshold half of scaffold_tenant.RULE_PACKS, generated
    # from rule-packs/threshold-registry.yaml (the image has no repo tree to
    # read the YAML from); top-level import of scaffold_tenant.py.
    ops/_rule_packs_generated.py
    # #1310 — threshold-registry loader lib; top-level import of
    # scaffold_tenant.py (is_flat_key and the registry predicates the
    # onboarding tools share). Stdlib-only
    # at import time (pyyaml / jsonschema are optional-guarded), so it is safe
    # to bundle; check_build_completeness.py enforces this pairing.
    ops/_registry_lib.py
    ops/onboard_platform.py
    ops/offboard_tenant.py
    ops/deprecate_rule.py
    ops/migrate_builtin_defaults.py
    ops/lint_custom_rules.py
    # #2744 — validate-config's json_schema row CALLS this module's verdict
    # (ops/validate_config.py check_json_schema); without it beside the tool
    # the row is WARN "not checked". Library here, not a da-tools command
    # (_lint_helpers.BUILD_EXEMPT). Imports _lib_io, _lib_parse_cache,
    # _lib_parse_tree, _lib_exitcodes (all below) and jsonschema (Dockerfile).
    lint/check_confd_schema.py
    # v2.0.0 quality & governance tools
    ops/policy_engine.py
    ops/policy_opa_bridge.py
    ops/cardinality_forecasting.py
    ops/notification_tester.py
    ops/threshold_recommend.py
    ops/threshold_govern.py
    # #719 — shared observed-map extractor lib; top-level import of
    # threshold_recommend.py (threshold_govern.py imports threshold_recommend
    # → transitive). Ships together with ops/metric_observed_map.yaml (below).
    ops/_observed_map_lib.py
    ops/byo_check.py
    ops/federation_check.py
    ops/grafana_import.py
    ops/shadow_verify.py
    ops/init_project.py
    # W3b: init_project.py split by concern; it is the CLI and imports these
    # siblings (each module docstring says what it owns).
    ops/_init_lang.py
    ops/_init_pins.py
    ops/_init_layout.py
    ops/_init_dupkey.py
    ops/_init_confd_content.py
    ops/_init_ci_common.py
    ops/_init_ci_github.py
    ops/_init_ci_gitlab.py
    ops/_init_gitlab_root.py
    ops/_init_deploy.py
    ops/_init_precommit.py
    ops/_init_prompts.py
    ops/_init_validate.py
    ops/_init_confd_tree.py
    ops/_init_plan.py
    ops/_init_ownership.py
    ops/_init_generate.py
    ops/_init_summary.py
    ops/_init_dry_run.py
    ops/config_history.py
    ops/gitops_check.py
    ops/drift_detect.py
    # v2.8.0 #405 Cat A — Migration State reconciliation
    ops/state_reconcile.py
    # v2.8.0 #405 Cat D — Rule Pack version diff for upgrade audits
    ops/rule_pack_diff.py
    # v2.8.0 #405 Cat B — AM silence drift auditor (offline, eats amtool dump)
    ops/silencer_drift_check.py
    # #3016 — ADR-038 decision 9: `da-tools explain-keys` (per-key verdict)
    ops/explain_keys.py
    # #2901 — ADR-036 §3 generator container service and its two helpers
    # (the judgement process; request checks / result frames / cache store).
    ops/generator_service.py
    ops/_gsvc_child.py
    ops/_gsvc_proto.py
    # v2.3.0 Operator-native tools
    ops/operator_generate.py
    ops/operator_check.py
    # #747 runtime reconciliation (read-only Git rule-packs ↔ Prometheus runtime)
    ops/runtime_audit.py
    # v2.6.0 Migration tools
    ops/migrate_to_operator.py
    # #1560 ⑤-a — receiver credentials written out in conf.d → Secret references
    ops/migrate_credentials.py
    # v2.3.0 Federation tools
    ops/generate_rule_pack_split.py
    # ADR-020 §Token (#518) — federation JWT signing-key generation / rotation
    ops/federation_keygen.py
    # v2.8.0 Phase .c C-12 — Dangling Defaults Guard dispatcher
    # (shells out to the `da-guard` Go binary; see scripts/tools/ops/guard_dispatch.py)
    ops/guard_dispatch.py
    # v2.8.0 Phase .c C-8 PR-2 — PromRule parser dispatcher
    # (shells out to the `da-parser` Go binary; see scripts/tools/ops/parser_dispatch.py)
    ops/parser_dispatch.py
    # v2.8.0 Phase .b Track A A5 — tenant verify (B-4 rollback checklist)
    # tenant_verify imports ConfDScanner from describe_tenant (transitive
    # dep); both ship together. See scripts/tools/dx/tenant_verify.py
    # docstring + planning Track A A5.
    #
    # IMPORTANT: `describe_tenant.py` is intentionally **shipped but NOT
    # registered** in entrypoint.py COMMAND_MAP. Customers can still
    # invoke it via `python /app/describe_tenant.py ...` inside the
    # image, but `da-tools describe-tenant ...` is not supported. This
    # is the chosen design tradeoff — describe_tenant is a v2.7.0
    # internal tool that we don't yet want to commit as a stable
    # public CLI surface (its arg shape may change). Promotion to
    # public command happens via a future entrypoint.py registration
    # PR; until then it's a transitive lib for tenant-verify only.
    dx/describe_tenant.py
    dx/tenant_verify.py
    # #4225 — compile a customer's conf.d `_custom_alerts` into a rule pack
    # (ADR-024 Capability B), through `da-guard compile-custom-alerts`.
    # Imports _lib_tenant_values (below) and check_rulepack_sync, a library
    # here (_lint_helpers.BUILD_EXEMPT) for --check's semantic compare.
    dx/compile_custom_alerts.py
    lint/check_rulepack_sync.py
    # Shared library sub-modules
    _lib_constants.py
    # #452 Track A — canonical 0/1/2 exit-code contract (EXIT_OK /
    # EXIT_VIOLATION / EXIT_CALLER_ERROR). Imported by ops/dx/lint tools
    # + _lib_godispatch. Stdlib-only; safe to bundle.
    _lib_exitcodes.py
    # #3822 — the one read of an interactive answer (an unreadable stdin is
    # rc 2, named); imported by ops/scaffold_tenant, ops/init_project,
    # ops/migrate_rule and ops/generate_alertmanager_routes. Imports
    # _lib_exitcodes (above).
    _lib_prompt.py
    # #1911 (conf.d family) — single answer to "what is in a conf.d/" (iter_config_files /
    # nested_yaml_warning). Imported by validate_config, _grar_parse and
    # every other tool that enumerates a tenant config dir; without it the
    # flat-layout image ImportErrors on startup. Stdlib-only; safe to bundle.
    _lib_confd.py
    _lib_validation.py
    # v2.8.0 — cross-platform compat helpers (try_utf8_stdout etc.)
    # Imported by state_reconcile / rule_pack_diff / silencer_drift_check.
    # Stdlib-only by design; safe to bundle without extra deps.
    _lib_compat.py
    _lib_prometheus.py
    # #4097 — the one reading of a Prometheus' cluster identity
    # (global.external_labels.da_cluster); imported by ops/federation_check,
    # ops/byo_check and ops/onboard_platform. Stdlib-only, no I/O.
    _lib_cluster_identity.py
    # #3207/#3210 — the one cluster reader (kubectl get -o json) of
    # ops/operator_check.py; #3539 — the one place kubectl is started, for
    # the writes too (grafana_import, cutover_tenant, _grar_render).
    # Stdlib + _lib_exitcodes + _lib_engine + _lib_label.
    _lib_kubectl.py
    # #3611 / #3539 — stdlib + _lib_label: locates and runs an external
    # engine and says whether it ran at all. Imported by _lib_kubectl (above).
    _lib_engine.py
    # #3276 — stdlib only: safe_label (re-exported by _lib_io), the one
    # judgement of a caller-given path (_lib_paths imports _lib_label), and
    # #4626's cuts of a peer's and a child's text (peer_text, printable_stderr).
    _lib_label.py
    _lib_paths.py
    # #3446 — stdlib only: what a caller-given value selects (`add_input` /
    # `selected` / `read_bytes`) and the one directory listing (`_list`);
    # imported by state_reconcile, migrate_to_operator and _lib_consumer_read.
    # Imports _lib_paths / _lib_label (above).
    _lib_input.py
    # #4064 — PyYAML only: the one strict YAML loader (a key given twice is an
    # error); imported lazily by _lib_input, re-exported by _lib_io.
    _lib_yaml_strict.py
    # #3662 — stdlib only: the one definition of validation-report.csv
    # (columns, timestamp format); written by validate, read by shadow-verify.
    _lib_shadow_report.py
    _lib_io.py
    # #4223 — stdlib + _lib_exitcodes + _lib_label only: the output entry
    # points (write_operator_output / write_repo_artifact / ensure_dir …),
    # imported by _lib_io (re-exported there) and _lib_atomic_write.
    _lib_output.py
    # #3107 — the one atomic writer (moved from dx/): _lib_output.write_repo_artifact
    # is its entry point; state-reconcile rewrites its manifest atomically.
    _lib_atomic_write.py
    # v2.10.0 (da-tools ROI r5) — CRD YAML writer shared by
    # ops/operator_generate.py + ops/migrate_to_operator.py (write_yaml_crd).
    # Writes through _lib_output's operator entry (above).
    _lib_yaml.py
    # v2.8.0 PR-2 — shared dispatcher for the Go-binary
    # subcommands (guard / parser). Imported by their
    # respective ops/*_dispatch.py shims.
    _lib_godispatch.py
    # #3862 — stdlib only: the one record of "da-guard / da-read /
    # da-crdecode did not run", imported by _lib_tenant_values,
    # _lib_parse_tree and _lib_consumer_read (below); the generator service
    # answers a judgement that has one 503 tool_fault.
    _lib_tool_fault.py
    # #2115 — per-tenant values as /metrics serves them (runs `da-guard
    # served-values`, shipped in this image). Imported by
    # blind_spot_discovery, analyze_rule_pack_gaps, policy_engine,
    # policy_opa_bridge and validate_config (#2115 0-B); without it the
    # flat-layout image ImportErrors on startup. Imports _lib_io,
    # _lib_exitcodes and ops/guard_dispatch (all above).
    _lib_tenant_values.py
    # #3016 — ADR-038's shared verdict on unread keys; imported by
    # ops/explain_keys. Imports _lib_confd, _lib_tenant_values (above) and
    # ops/policy_engine.
    _lib_key_verdict.py
    # #1516 — which receiver fields hold a credential and how a report
    # prints them; imported by ops/config_diff. Stdlib-only.
    _lib_redact.py
    # #1516 — reads `da-guard parse-tree`'s document (ADR-036 §2); imported
    # by ops/config_diff and _lib_parse_cache. Imports ops/guard_dispatch (above)
    # and _lib_consumer_read (below; the reader-binary env names, #3424).
    _lib_parse_tree.py
    # #2901 — the conf.d parse entry point + content-addressed cache; imported
    # by _lib_confd and ops/_grar_parse, so without it every conf.d reader
    # ImportErrors in the flat-layout image. Stdlib-only.
    _lib_parse_cache.py
    # #2906 — a conf.d writer's pre-write parse-tree confirmation (ADR-036
    # §2); imported by ops/da_assembler, ops/init_project, ops/scaffold_tenant
    # and dx/migrate_conf_d. Imports _lib_parse_tree (above).
    _lib_write_check.py
    # #3206 — a tool's change of an existing conf.d file, sent to `da-guard
    # edit` (ADR-036 §2: only Go writes conf.d); imported by ops/patch_config
    # and ops/deprecate_rule. Imports _lib_parse_tree (above).
    _lib_confedit.py
    # #2883 / ADR-036 §12 — reads `tenant-api state show`'s JSON (--state);
    # imported by ops/offboard_tenant. Standard library only.
    _lib_tenant_state.py
    # #3206 (ADR-036 §12) — a manifest or an Alertmanager config read the way
    # its consumer reads it (runs the da-crdecode / da-read binaries bundled
    # below); imported by ops/onboard_platform. Stdlib-only.
    _lib_consumer_read.py
    # #1595 D1b — the metric-family → source table and the Prometheus Operator
    # portability derivation; imported by ops/operator_generate and
    # ops/generate_rule_pack_split. Imports _lib_consumer_read (above).
    _lib_metric_sources.py
    # Data files
    # #719 — SoT map read by _observed_map_lib.py via same-dir lookup
    # (DEFAULT_MAP_PATH); without it load_observed_map() raises and
    # threshold-recommend / threshold-govern exit 2 (#3017), so it MUST ship
    # with the lib.
    ops/metric_observed_map.yaml
    # #4387 — read by _lib_metric_sources.declared_labels via same-dir lookup
    # (METRIC_LABELS_FILE); without it tenant_presence raises, so it MUST
    # ship with the lib.
    metric_labels.json
)

for f in "${TOOL_FILES[@]}"; do
    if [ ! -f "$TOOLS_SRC/$f" ]; then
        echo "✗ Missing: $TOOLS_SRC/$f" >&2
        exit 1
    fi
    cp "$TOOLS_SRC/$f" "$SCRIPT_DIR/tools/"
done

echo "  Copied ${#TOOL_FILES[@]} files from scripts/tools/"

# ── Data files that live OUTSIDE scripts/tools/ ─────────────────────
# TOOL_FILES entries resolve against $TOOLS_SRC, so anything the shipped
# tools read from elsewhere in the repo needs its own list. Paths here are
# PROJECT_ROOT-relative and land flat in the image, same as everything else.
#
# ⛔ #1494. `_grar_validate.py` reads the platform rules pack to derive the
# platform alert identities its tenant-silenceability guard probes. Without
# the pack the guard falls back to a 6-entry constant against a 41-entry
# pack (measured) — and that direction is fail-OPEN: an alert missing from
# the probe set is one nothing tests, so a tenant inhibit that would silence
# it reads as safe. The customer ran that degraded check silently. Pairing is
# enforced by REQUIRED_DATA_FILES in check_build_completeness.py.
#
# The rule packs below are read by `_threshold_alerts.py` to name the alerts
# a threshold key reaches (config-diff's Affected Alerts column, patch-config
# --diff). Without them the column says `unknown` rather than guessing. The
# list is every pack that references `alert_threshold:`; the test
# test_threshold_alerts.py pins it against rule-packs/, so a new pack that is
# not added here turns CI red instead of going silently unreported.
#
# ⛔ #2180. `_lib_validation.py` reads the tenant schema for the receiver
# URL / smarthost `pattern` (written once, in the schema). It fails closed
# when the file is absent — every generate-routes run with such a receiver
# would then stop — so the schema must ship beside it.
REPO_DATA_FILES=(
    # #2164 — validate-config's yaml_quoting row reads the conf.d JSON
    # Schemas (which fields are strings) beside the tool; paired with
    # validate_config.py by REQUIRED_DATA_FILES.
    docs/schemas/tenant-config.schema.json
    docs/schemas/platform-defaults.schema.json
    # #2245 — and _routing_profiles.yaml's schema ($refs the tenant one).
    docs/schemas/routing-profiles.schema.json
    # #3426 — _lib_consumer_read judges a PrometheusRule's shape against the
    # vendored CRD schema (unknown top-level fields, `spec`) and fails closed
    # without it.
    docs/schemas/crd/monitoring.coreos.com/PrometheusRule_v1.json
    k8s/03-monitoring/configmap-rules-platform.yaml
    rule-packs/rule-pack-clickhouse.yaml
    rule-packs/rule-pack-db2.yaml
    rule-packs/rule-pack-elasticsearch.yaml
    rule-packs/rule-pack-jvm.yaml
    rule-packs/rule-pack-kafka.yaml
    rule-packs/rule-pack-kubernetes.yaml
    rule-packs/rule-pack-mariadb.yaml
    rule-packs/rule-pack-mongodb.yaml
    rule-packs/rule-pack-nginx.yaml
    rule-packs/rule-pack-oracle.yaml
    rule-packs/rule-pack-postgresql.yaml
    rule-packs/rule-pack-rabbitmq.yaml
    rule-packs/rule-pack-redis.yaml
    # #4099 — the custom-rule lint's built-in policy is this file, not a copy
    # in the tool (lint_custom_rules.builtin_policy).
    .github/custom-rule-policy.yaml
)

for f in "${REPO_DATA_FILES[@]}"; do
    if [ ! -f "$PROJECT_ROOT/$f" ]; then
        echo "✗ Missing: $PROJECT_ROOT/$f" >&2
        exit 1
    fi
    cp "$PROJECT_ROOT/$f" "$SCRIPT_DIR/tools/"
done

echo "  Copied ${#REPO_DATA_FILES[@]} data file(s) from the repo tree"

# ── Parent-dir sys.path inserts are shipped as-is (#2313) ────────────
# Tools insert both their own dir and their parent dir on sys.path; the
# parent entry is what the repo's subdir layout needs. Copies are NOT
# rewritten here: in the flat image the parent entry points at /opt
# (only venv/ and da-tools/ live there), which is harmless, and the real
# risk — a module shadowed from that directory — is guarded behaviourally
# by tests/ops/test_image_flat_layout.py. A build-time source edit only
# made the shipped code differ from the code the tests exercised.

# ── Build bundled Go binaries (v2.8.0 C-8/C-11) ──────────────────────
# da-tools' `guard` / `parser` subcommands shell out to the
# da-guard / da-parser Go binaries (see the *_dispatch.py
# shims). Bundling them into the image keeps the container air-gapped
# friendly (no $PATH lookup outside the container, no extra install).
#
# #463 multi-arch: build BOTH linux/amd64 and linux/arm64 (per-arch
# suffix), so the Dockerfile can `COPY da-guard.${TARGETARCH}` and the
# image works natively on Apple Silicon. CGO_ENABLED=0 (set by
# scripts/ops/go_build.sh) cross-compiles on the amd64 builder with no libc /
# QEMU dependency.
#
# Local devs without Go on PATH get a clear "Go not found" error
# (rather than a cryptic Dockerfile COPY failure later). Production
# CI has Go via actions/setup-go in release.yaml.
EXPORTER_APP="$PROJECT_ROOT/components/threshold-exporter/app"
if [ ! -d "$EXPORTER_APP" ]; then
    echo "  ✗ threshold-exporter source not found at $EXPORTER_APP" >&2
    exit 1
fi
if ! command -v go >/dev/null 2>&1; then
    echo "  ✗ go not on PATH; install Go 1.26+ to bundle the binaries, or use prebuilt binaries from a tools/v* release" >&2
    exit 1
fi
DA_TOOLS_VERSION=$(cat "$SCRIPT_DIR/VERSION" | tr -d '[:space:]')
# #3206 (ADR-036 §12): da-crdecode reads Kubernetes manifests the way kubectl
# does; onboard_platform hands it the ConfigMap that holds alertmanager.yml.
echo "▸ Cross-compiling da-guard / da-parser / da-crdecode for amd64 + arm64..."
# The build flags (CGO_ENABLED=0, -trimpath, -ldflags "-s -w") are written in
# ONE place, scripts/ops/go_build.sh, which says why each one is there (#3425).
GO_BUILD="$PROJECT_ROOT/scripts/ops/go_build.sh"
for cmd in da-guard da-parser da-crdecode; do
    for arch in amd64 arm64; do
        sh "$GO_BUILD" -X "main.Version=v${DA_TOOLS_VERSION}" --goos linux --goarch "$arch" \
            "$EXPORTER_APP" "./cmd/${cmd}" "$SCRIPT_DIR/${cmd}.${arch}"
    done
    echo "  Built ${cmd}.{amd64,arm64} (DA_TOOLS_VERSION=v${DA_TOOLS_VERSION})"
done

# #3206 (ADR-036 §12): da-read reads a config with its consumer's own loader
# (`da-read alertmanager`: Alertmanager's config.Load, the amtool version
# below; `da-read prometheus` / `prometheus-rules`: Prometheus' config.Load
# and rulefmt, the deployed Prometheus' version). It is its own Go module,
# components/da-read, so those dependencies stay out of the exporter module;
# onboard_platform runs it.
DA_READ_APP="$PROJECT_ROOT/components/da-read"
if [ ! -d "$DA_READ_APP" ]; then
    echo "  ✗ da-read source not found at $DA_READ_APP" >&2
    exit 1
fi
for module_cmd in da-read; do
    for arch in amd64 arm64; do
        sh "$GO_BUILD" --goos linux --goarch "$arch" \
            "$DA_READ_APP" . "$SCRIPT_DIR/${module_cmd}.${arch}"
    done
    echo "  Built ${module_cmd}.{amd64,arm64}"
done

# ── Assemble-only mode (for CI — Buildx handles the docker build) ──
if [ "$ASSEMBLE_ONLY" = true ]; then
    echo "✓ Build context assembled (--assemble-only). tools/ kept for Buildx."
    exit 0
fi

# ── Build ───────────────────────────────────────────────────────────
echo "▸ Building $IMAGE_NAME..."
docker build -t "$IMAGE_NAME" "$SCRIPT_DIR"

# ── Cleanup temporary copies ────────────────────────────────────────
rm -rf "$SCRIPT_DIR/tools"
rm -f "$SCRIPT_DIR"/da-guard.* "$SCRIPT_DIR"/da-parser.* \
    "$SCRIPT_DIR"/da-crdecode.* "$SCRIPT_DIR"/da-read.*

echo "✓ Built: $IMAGE_NAME"
echo ""
echo "Quick test:"
echo "  docker run --rm $IMAGE_NAME --version"
echo "  docker run --rm -e PROMETHEUS_URL=http://host.docker.internal:9090 $IMAGE_NAME check-alert MariaDBHighConnections db-a"
