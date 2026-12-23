"""Mutation-test pilot runner for Go-side pure functions across two
modules:
  - `components/threshold-exporter/app/pkg/config` (the parse/merge
    primitives — the original round-1/2 scope), and
  - `components/tenant-api/internal/rbac` + `.../federation/token`
    (the RBAC / identity permission-evaluation core — round 4, the
    LD-6 security main battleground).

Each is a separate Go module (its own go.mod), so a mutation declares
which `module` it targets (GO_MODULES); that key selects BOTH the base
dir for its `target_file` and the cwd `go test` runs from.

Mirrors the design of `_mutation_pilot.py` (Python pilot, 67/70
caught at 31 functions per #333). Underscored prefix → pytest does
NOT collect this module; it's a re-runnable research artifact, not
part of the test suite.

Why hand-crafted vs `gremlins.dev` / `go-mutesting`
---------------------------------------------------

Same rationale as the Python pilot:

  - Avoid adding a dev-only Go dependency for a pilot whose value
    is the methodology demo + the catalog of MEANINGFUL mutations.
  - Hand-crafted mutations focus on constants / operators / control
    flow that map to real bug classes (off-by-one in time-window
    boundary, missing nil check, swapped merge priority). Auto
    mutators produce many equivalent-mutant noise.
  - Output of this script is the audit's reproducible evidence.

Targets
-------

MODULE "exporter" — `pkg/config/parse.go`
  - parseHHMM         — pure HH:MM parser, range-checked (6 muts)
  - windowContains    — same/cross-midnight branch (3 muts; was matchTimeWindow)
  - clampDurationLogf — routing timing guardrail over Alertmanager's
                        model.ParseDuration (#2490; 2 muts)

MODULE "exporter" — `pkg/config/hierarchy.go`
  - mergeInto         — ADR-201 inheritance, _metadata skip, nil-delete (3 muts)
  - extractDefaultsBlock — pulls `defaults:` sub-tree, falls back to root (1 mut)

MODULE "tenant-api" — `internal/rbac/rbac.go` (LD-6 permission core)
  - permCovers        — permission hierarchy admin⊇write⊇read (2 muts)
  - tenantMatches     — tenant wildcard/prefix matcher + "**" fail-open backstop (2 muts)
  - validTenantPattern— pattern allowlist that keeps "**" out of the matcher (2 muts)
  - scopeSetPasses    — org-axis set membership (3 muts)
  - scopeFieldPasses  — metadata-axis field match (1 mut)
  - metadataMatches   — pure env/domain membership (1 mut)

MODULE "tenant-api" — `internal/rbac/context.go`
  - parseForwardedGroups — X-Forwarded-Groups splitter, empty-entry drop (1 mut)

MODULE "tenant-api" — `internal/rbac/identity.go`
  - ResolveIdentity   — headers become identity only on the UDS listener (ADR-305 §2) (1 mut)

MODULE "tenant-api" — `internal/proxyconfig/proxyconfig.go`
  - parseHeader       — oauth2-proxy injectRequestHeaders entry (ADR-305 §2) (2 muts)

MODULE "tenant-api" — `internal/federation/token/manager.go`
  - audienceFor       — capability→JWT audience (cross-plane replay guard) (1 mut)

Total: 31 mutations across 15 functions (15 exporter + 16 tenant-api).

Kill targets, exporter: the in-package pkg/config tests (parse_test.go
for parseHHMM / windowContains / clampDurationLogf, inheritance_test.go for
mergeInto / extractDefaultsBlock) and the parent `package main` tests that
reach the same primitives through the loader (golden-parity tests). The
runner uses `go test ./...` from `app/` so both halves run.

Kill targets, tenant-api: the round-3-reorganised rbac test files
(match_eval_test.go for tenantMatches/permCovers, org_scope_test.go for
scopeSetPasses, metadata_scope_test.go for scopeFieldPasses/metadataMatches,
principal_test.go for parseForwardedGroups, proxyconfig_test.go for
parseHeader) and the
token manager_test.go for audienceFor. These are in-package tests, so
the runner scopes to `./internal/rbac/...` / `./internal/federation/token/...`.
Every tenant-api mutation models a permission-WIDENS-unexpectedly (fail-open)
bug class — the direction that leaks access — not a narrowing one.

Run history
-----------

  PR #348 (initial): 12/14 caught (~86%). 2 survivors:
    - parseHHMM: drop hour lower bound — REAL gap
    - parseHHMM: drop outer TrimSpace — equivalent (see below)

  #349 (gap closure): expects 14/15 caught (~93%). Closes the
  hour-lower-bound gap by adding "-5:00" / "12:-5" cases to
  TestParseHHMM, plus adds a symmetric "drop minute lower bound"
  mutation that the new test cases also cover. The outer-TrimSpace
  mutation is now KNOWN-EQUIVALENT and stays as a documented
  noise-bin entry — no test can kill it without overspecifying
  redundant trimming behavior the inner `strings.TrimSpace(parts[i])`
  already provides.

  Round 4 (ROI refactor, tenant-api scope): adds 15 mutations across
  9 RBAC/identity/token pure functions, all modelling a fail-open
  (permission-widens) bug class. Each was injection-verified in the Dev
  Container against `go test ./internal/rbac/...` /
  `./internal/federation/token/...`: mutation red -> revert green, all
  15 caught (0 survivors, 0 known-equivalent). Combined catalog: 30
  mutations, 29 caught + 1 known-equivalent survivor (the exporter
  outer-TrimSpace entry).

Usage
-----

  # In Dev Container (preferred — Go toolchain available):
  make dc-run CMD="python tests/shared/_go_mutation_pilot.py"

  # Local (requires Go installed at /usr/local/go or PATH):
  python tests/shared/_go_mutation_pilot.py [--target FUNC]

The runner expects to be invoked from the repo root. For each mutation it
runs `go test <test_target>` from the target's module root (module_dir):
`components/threshold-exporter/app/` for exporter entries,
`components/tenant-api/` for tenant-api entries.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
GO_APP_DIR = REPO_ROOT / "components" / "threshold-exporter" / "app"
TENANT_API_DIR = REPO_ROOT / "components" / "tenant-api"

# Module key → module root dir. The root is BOTH the base for a mutation's
# target_file AND the cwd `go test` runs from (each is its own Go module with
# its own go.mod, so the test package selector is resolved relative to it).
# "exporter" stays the default so every pre-round-4 catalog entry — which
# omits the module field — keeps resolving against threshold-exporter/app
# byte-identically. Round 4 (ROI refactor) adds the "tenant-api" module to
# cover the RBAC/identity pure functions (LD-6 security core).
GO_MODULES: dict[str, Path] = {
    "exporter": GO_APP_DIR,
    "tenant-api": TENANT_API_DIR,
}


@dataclass
class Mutation:
    target_file: str        # source file relative to the module root (module_dir)
    test_target: str        # `go test` package selector (relative to module_dir)
    label: str              # short description
    old: str                # exact string to find
    new: str                # replacement
    fn_name: str            # which target function
    # Which Go module the target lives in (key into GO_MODULES). Defaults to
    # "exporter" so existing entries stay unchanged; tenant-api entries set it
    # explicitly. Governs BOTH target_file resolution and the `go test` cwd.
    module: str = "exporter"
    # Primary kill test OBSERVED red when this mutation was injection-verified
    # (rot-triage attribution: when a rename/refactor drifts the catalog, this
    # names where to look). Guarded by test_mutation_catalog.py's kill-test
    # lane: a non-None name must exist as `func <name>(` in a *_test.go under
    # the test_target scope, so a renamed kill test fails at PR time instead
    # of the attribution silently rotting in a comment. None = not (yet)
    # attributed: pre-round-4 exporter entries were verified per run history
    # at package level, so only those whose docstring/run-history names a
    # specific test carry one. Attribution only — the package-scope
    # test_target, not this field, decides what the runner executes.
    kill_test: str | None = None
    # True = documented equivalent mutation (survives by construction, no
    # behavioral test can kill it without overspecifying the impl). Known
    # equivalents do NOT fail the run — see main()'s exit contract.
    known_equivalent: bool = False

    def module_dir(self) -> Path:
        """Root dir of the Go module this mutation targets (base for
        target_file resolution AND the `go test` cwd)."""
        return GO_MODULES[self.module]

    def apply(self) -> None:
        path = self.module_dir() / self.target_file
        with open(path, encoding="utf-8", newline="") as f:
            src = f.read()
        if self.old not in src:
            raise ValueError(
                f"old_string not found in {self.target_file}: {self.label}"
            )
        if src.count(self.old) > 1:
            raise ValueError(
                f"old_string ambiguous (>1 match) in {self.target_file}: {self.label}"
            )
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(src.replace(self.old, self.new))

    def revert(self, original: str) -> None:
        path = self.module_dir() / self.target_file
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(original)


# ── Mutation catalog ──────────────────────────────────────────────────

MUTATIONS: list[Mutation] = [
    # ── parseHHMM (parse.go) ─────────────────────────────────────────
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="parseHHMM: drop hour upper bound (h>23 accepted)",
        fn_name="parseHHMM",
        old="if err != nil || h < 0 || h > 23 {",
        new="if err != nil || h < 0 {",
    ),
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="parseHHMM: drop minute upper bound (m>59 accepted)",
        fn_name="parseHHMM",
        old="if err != nil || m < 0 || m > 59 {",
        new="if err != nil || m < 0 {",
    ),
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="parseHHMM: drop hour lower bound (h<0 accepted, e.g. -5)",
        fn_name="parseHHMM",
        old="if err != nil || h < 0 || h > 23 {",
        new="if err != nil || h > 23 {",
        # #349 gap closure added the "-5:00" case to TestParseHHMM
        # specifically to kill this (former survivor) mutation.
        kill_test="TestParseHHMM",
    ),
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="parseHHMM: drop minute lower bound (m<0 accepted, e.g. 12:-5)",
        fn_name="parseHHMM",
        old="if err != nil || m < 0 || m > 59 {",
        new="if err != nil || m > 59 {",
        # #349 gap closure added the "12:-5" case to TestParseHHMM together
        # with this symmetric mutation.
        kill_test="TestParseHHMM",
    ),
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="parseHHMM: drop format split check (single-token input passes)",
        fn_name="parseHHMM",
        old='if !found {\n\t\treturn 0, 0, fmt.Errorf("invalid HH:MM format: %q", s)\n\t}',
        # `&& false`, not a bare `false`: `found` must stay used or the
        # mutant fails to compile, which kills nothing (#3502: SplitN became
        # strings.Cut). A missing colon is then refused only by the empty
        # minute, so TestParseHHMM pins the format error's own wording.
        new='if !found && false {\n\t\treturn 0, 0, fmt.Errorf("invalid HH:MM format: %q", s)\n\t}',
        kill_test="TestParseHHMM",
    ),
    # NOTE: known equivalent mutation. The function applies
    # `strings.TrimSpace` again on each part after the split
    # (`strings.TrimSpace(hh)` / `mm`; #3502 moved SplitN to strings.Cut), so the outer
    # TrimSpace is redundant — removing it doesn't change behavior
    # for any leading/trailing-whitespace input. Kept in the catalog
    # as a documented equivalent so future readers don't try to
    # "close" it by adding a redundant test.
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="parseHHMM: drop outer TrimSpace (KNOWN EQUIVALENT — inner TrimSpace covers it)",
        fn_name="parseHHMM",
        old="s = strings.TrimSpace(s)\n\t// strings.Cut",
        new="// strings.Cut",
        # Inner strings.TrimSpace(parts[i]) already trims each token, so the
        # outer TrimSpace is redundant for any whitespace-padded input.
        known_equivalent=True,
    ),
    # ── matchTimeWindow → windowContains (parse.go) ──────────────────
    # The window test moved into windowContains (#2115 (c)), which the
    # at-instant reading and ScheduledValue.DaySegments share.
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="windowContains: invert same-day end-bound (< → <=)",
        fn_name="windowContains",
        old="return minute >= start && minute < end",
        new="return minute >= start && minute <= end",
    ),
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="windowContains: invert cross-midnight branch (or → and)",
        fn_name="windowContains",
        old="return minute >= start || minute < end",
        new="return minute >= start && minute < end",
    ),
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="windowContains: swap branch condition (always cross-midnight)",
        fn_name="windowContains",
        old="if start <= end {",
        new="if start > end {",
    ),
    # ── clampDuration (parse.go) ─────────────────────────────────────
    # #2490: parsePromDuration (and its two mutations) went with the switch
    # to Alertmanager's own parser.
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="clampDuration: keep an invalid value instead of dropping it",
        fn_name="clampDurationLogf",
        old="ignoring\", param, value, tenant, err)\n\t\treturn \"\"",
        new="ignoring\", param, value, tenant, err)\n\t\treturn value",
    ),
    Mutation(
        target_file="pkg/config/parse.go",
        test_target="./...",
        label="clampDuration: drop the lower-bound clamp",
        fn_name="clampDurationLogf",
        old="if d < bounds[0] {",
        new="if false {",
    ),
    # ── mergeInto (hierarchy.go) ─────────────────────────────────────
    Mutation(
        target_file="pkg/config/hierarchy.go",
        test_target="./...",
        label="mergeInto: drop _metadata skip (override _metadata leaks into base)",
        fn_name="mergeInto",
        # #2386: the skip reads mergeDroppedKeys (`_metadata`), which
        # config.MergeDroppedKeys exports to da-guard.
        old='if mergeDroppedKeys[k] {\n\t\t\tcontinue\n\t\t}',
        new='if false {\n\t\t\tcontinue\n\t\t}',
    ),
    Mutation(
        target_file="pkg/config/hierarchy.go",
        test_target="./...",
        # #1339: this branch used to delete unconditionally, which made
        # /effective report a threshold as gone while collector.go kept
        # emitting the platform default for it. Widening the guard back to
        # `true` reinstates exactly that regression, so it is the mutation a
        # test suite must kill.
        label="mergeInto: widen nil-delete back to every key (threshold null wrongly drops the inherited default)",
        fn_name="mergeInto",
        old='if strings.HasPrefix(k, "_") {\n\t\t\t\tdelete(result, k)\n\t\t\t}',
        new="if true {\n\t\t\t\tdelete(result, k)\n\t\t\t}",
    ),
    Mutation(
        target_file="pkg/config/hierarchy.go",
        test_target="./...",
        label="mergeInto: skip recursive merge for nested maps (override replaces wholesale)",
        fn_name="mergeInto",
        # Drop the entire `if overrideMap, ok := ...` scope. Code falls
        # through to the existing `result[k] = deepCopyValue(v)` line,
        # which is the "always overwrite" semantic — same Go syntax,
        # different runtime behavior. (The previous version of this
        # mutation just stubbed the outer if to `if false`, leaving an
        # unused `overrideMap` reference inside that triggered a Go
        # compile error — that's a "caught for the wrong reason" false
        # positive.)
        old="if overrideMap, ok := v.(map[string]any); ok {\n\t\t\tif baseMap, ok2 := result[k].(map[string]any); ok2 {\n\t\t\t\tmergeInto(baseMap, overrideMap)\n\t\t\t\tcontinue\n\t\t\t}\n\t\t}\n\t\tresult[k] = deepCopyValue(v)",
        new="result[k] = deepCopyValue(v)",
    ),
    # ── extractDefaultsBlock (hierarchy.go) ──────────────────────────
    Mutation(
        target_file="pkg/config/hierarchy.go",
        test_target="./...",
        label="extractDefaults: return nil instead of root fallback (no `defaults:` key → nil)",
        fn_name="extractDefaultsBlock",
        old='if inner, ok := defaultsWrapper(m); ok {\n\t\treturn inner\n\t}\n\treturn m',
        new='if inner, ok := defaultsWrapper(m); ok {\n\t\treturn inner\n\t}\n\treturn nil',
    ),

    # ══════════════════════════════════════════════════════════════════════
    # MODULE "tenant-api" — RBAC / identity permission core (round 4)
    #
    # Every entry below models a FAIL-OPEN bug class: the mutation makes the
    # gate grant access it should refuse (a widened permission, a defeated
    # scope axis, an accepted malformed pattern, a cross-plane audience). The
    # opposite direction (accidental narrowing) is a correctness bug too but
    # not the one that leaks tenant data, so it is deliberately not the focus.
    # ══════════════════════════════════════════════════════════════════════

    # ── permCovers (rbac.go) — permission hierarchy admin ⊇ write ⊇ read ──
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="permCovers: write check accepts a read-only grant (read→write privesc)",
        fn_name="permCovers",
        # bug class: a read-only rule would satisfy a write gate — the caller
        # mutates data with read credentials. Kill: TestPermCovers
        # "read not covers write".
        old="return grant == PermWrite || grant == PermAdmin",
        new="return grant == PermRead || grant == PermWrite || grant == PermAdmin",
        kill_test="TestPermCovers",
    ),
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="permCovers: admin check accepts a write grant (write→admin privesc)",
        fn_name="permCovers",
        # bug class: a write rule would satisfy an admin gate — tenant operator
        # gains platform-admin actions. Kill: TestPermCovers
        # "write not covers admin".
        old="return grant == PermAdmin",
        new="return grant == PermAdmin || grant == PermWrite",
        kill_test="TestPermCovers",
    ),

    # ── tenantMatches (rbac.go) — tenant wildcard/prefix matcher ──────────
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="tenantMatches: drop malformed-prefix backstop (\"**\" fails open onto platform gate)",
        fn_name="tenantMatches",
        # bug class: without the backstop a rule with tenants ["**"] collapses
        # to prefix "*" and HasPrefix("*","*")==true, so the rule matches the
        # platform-scope "*" gate query while granting zero real per-tenant
        # access — a fail-open inconsistency. Kill: TestTenantMatches
        # "double-star vs platform gate does not fail open".
        old='if prefix == "" || strings.Contains(prefix, "*") {\n\t\t\t\tcontinue\n\t\t\t}',
        new="if false {\n\t\t\t\tcontinue\n\t\t\t}",
        kill_test="TestTenantMatches",
    ),
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="tenantMatches: prefix match uses HasSuffix instead of HasPrefix (wrong tenants match)",
        fn_name="tenantMatches",
        # bug class: a "db-a-*" rule would match by suffix, granting unrelated
        # tenants whose id ENDS with the literal — matching semantics inverted.
        # Kill (observed at injection): TestReverseAccessReport_SmokeHappyPath.
        # TestTenantMatches' "prefix match" row also pins this semantic, but
        # under this mutation the test binary panic-aborts first (index panic
        # in TestReverseAccessReport_ModesAndRedact, reverse_smoke_test.go),
        # so the smoke test is the red actually seen before the abort.
        old="if strings.HasPrefix(tenantID, prefix) {",
        new="if strings.HasSuffix(tenantID, prefix) {",
        kill_test="TestReverseAccessReport_SmokeHappyPath",
    ),

    # ── validTenantPattern (rbac.go) — the allowlist keeping "**" out ─────
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="validTenantPattern: accept repeated-\"*\" patterns (\"**\"/\"*a*\" pass validation)",
        fn_name="validTenantPattern",
        # bug class: validateConfig would accept "**" at load, which then reaches
        # tenantMatches and (per the entry above) fails open onto platform gates.
        # Kill: TestValidateConfig_TenantPatterns "double star rejected".
        old='return false // repeated "*"',
        new='return true // repeated "*"',
        kill_test="TestValidateConfig_TenantPatterns",
    ),
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="validTenantPattern: accept blank/whitespace exact id (empty tenant pattern valid)",
        fn_name="validTenantPattern",
        # bug class: a blank tenant entry would pass validation as a valid exact
        # id — an authoring mistake silently accepted rather than failing loud.
        # Kill: TestValidateConfig_TenantPatterns "empty entry rejected".
        old="return strings.TrimSpace(pat) != \"\"",
        new="return true",
        kill_test="TestValidateConfig_TenantPatterns",
    ),

    # ── scopeSetPasses (rbac.go) — org-axis set membership (ADR-305 §7) ──
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="scopeSetPasses: unlabeled tenant passes (org scope defeated, the exact leak)",
        fn_name="scopeSetPasses",
        # bug class: an org-unlabeled tenant would be granted, so org-scope
        # grants every unassigned tenant to every caller — the leak org-scope
        # exists to prevent. Kill: TestScopeSetPasses (unlabeled → false).
        old="return false // unlabeled tenant: no org to match",
        new="return true // unlabeled tenant: no org to match",
        kill_test="TestScopeSetPasses",
    ),
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="scopeSetPasses: caller with no org claim matches a LABELED tenant (fail-open)",
        fn_name="scopeSetPasses",
        # bug class: a caller carrying no org claim would still match a labeled
        # tenant — no basis to match, yet granted. Kill: TestScopeSetPasses
        # (labeled + no caller claim → false).
        old="return false // caller carries no org claim: no basis to match",
        new="return true // caller carries no org claim: no basis to match",
        kill_test="TestScopeSetPasses",
    ),
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="scopeSetPasses: org membership test inverted (== → !=; non-member matches)",
        fn_name="scopeSetPasses",
        # bug class: the caller's org value would match every tenant org it is
        # NOT a member of. Kill: TestScopeSetPasses (labeled non-member → false).
        old="if o == userOrgVal {",
        new="if o != userOrgVal {",
        kill_test="TestScopeSetPasses",
    ),

    # ── scopeFieldPasses (rbac.go) — metadata-axis field match ────────────
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="scopeFieldPasses: unlabeled tenant passes on a restricted field (fail-open)",
        fn_name="scopeFieldPasses",
        # bug class: an env/domain-unlabeled tenant would stay visible, so the
        # metadata scope filter never hides anything. Kill: TestScopeFieldPasses
        # (unlabeled on restricted → false).
        old="return false // unlabeled tenant on a restricted field",
        new="return true // unlabeled tenant on a restricted field",
        kill_test="TestScopeFieldPasses",
    ),

    # ── metadataMatches (rbac.go) — pure env/domain membership ────────────
    Mutation(
        target_file="internal/rbac/rbac.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="metadataMatches: membership test inverted (== → !=; non-members match)",
        fn_name="metadataMatches",
        # bug class: a tenant whose env/domain is NOT in the allow-list would
        # pass the filter — the restriction becomes an anti-restriction. Kill:
        # TestMetadataMatches "value not in allowList".
        old="if allowed == value {",
        new="if allowed != value {",
        kill_test="TestMetadataMatches",
    ),

    # ── parseForwardedGroups (context.go) — group header splitter ─────────
    Mutation(
        target_file="internal/rbac/context.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="parseForwardedGroups: keep empty group entries (empty group name enters the subject set)",
        fn_name="parseForwardedGroups",
        # bug class: an empty group "" would enter the caller's group set —
        # e.g. an absent X-Forwarded-Groups header splits to [""] — so any
        # config shape whose effective matched name is empty (groupSet[""])
        # would match every request. Defense-in-depth framing: this is ONE
        # layer of a two-layer guard — the config layer independently rejects
        # a blank match.groups entry at load (validateConfig, pinned by
        # TestValidateConfig_Branches), so full fail-open via THAT shape needs
        # both layers wrong. The parser-layer invariant stands on its own:
        # the subject set must never contain manufactured empty names,
        # regardless of what config shapes could consume them. Kill:
        # TestHeaderResolver_NoGroups (absent header must yield 0 groups).
        old='if g != "" {\n\t\t\tgroups = append(groups, g)\n\t\t}',
        new="if true {\n\t\t\tgroups = append(groups, g)\n\t\t}",
        kill_test="TestHeaderResolver_NoGroups",
    ),

    # ── ResolveIdentity (identity.go) — ADR-305 §2 listener decides ───────
    Mutation(
        target_file="internal/rbac/identity.go",
        test_target="./internal/rbac/...",
        module="tenant-api",
        label="ResolveIdentity: read identity headers on a TCP-stamped request",
        fn_name="ResolveIdentity",
        # bug class: a request that arrived on the network listener would have
        # its headers read as identity — anyone who can reach port 8080 could
        # claim any caller. Kill: TestResolveIdentity_IgnoresHeadersOnTCP.
        old="if l, stamped := ListenerFromContext(r.Context()); stamped && l != ListenerUDS {",
        new="if l, stamped := ListenerFromContext(r.Context()); stamped && l != ListenerUDS && false {",
        kill_test="TestResolveIdentity_IgnoresHeadersOnTCP",
    ),

    # ── parseHeader (proxyconfig.go) — ADR-305 §2 identity-header shape ──
    Mutation(
        target_file="internal/proxyconfig/proxyconfig.go",
        test_target="./internal/proxyconfig/...",
        module="tenant-api",
        label="parseHeader: accept preserveRequestValue: true (client value kept)",
        fn_name="parseHeader",
        # bug class: oauth2-proxy would keep the client's own copy of an
        # identity header next to the injected value, so a client could send
        # its own email or groups. Kill: TestLoad_RefusesAmbiguousShapes
        # "preserve-request-value.yaml".
        old="} else if keep {",
        new="} else if keep && false {",
        kill_test="TestLoad_RefusesAmbiguousShapes",
    ),
    Mutation(
        target_file="internal/proxyconfig/proxyconfig.go",
        test_target="./internal/proxyconfig/...",
        module="tenant-api",
        label="parseHeader: drop header-name charset guard ('_' names read differently)",
        fn_name="parseHeader",
        # bug class: oauth2-proxy strips a client's copy treating '_' as '-',
        # Go does not, so a name with '_' is read differently by the two.
        # Kill: TestParse_Refusals "underscore name".
        old="if !headerNameRe.MatchString(name) {",
        new="if false {",
        kill_test="TestParse_Refusals",
    ),

    # ── audienceFor (federation/token/manager.go) — cross-plane replay ────
    Mutation(
        target_file="internal/federation/token/manager.go",
        test_target="./internal/federation/token/...",
        module="tenant-api",
        label="audienceFor: logs token gets the metrics audience (cross-plane replay)",
        fn_name="audienceFor",
        # bug class: a logs-plane token would be signed with the metrics
        # audience, so it could be replayed against the metrics proxy (the exact
        # confusion the distinct audience exists to prevent). Kill:
        # manager_test.go logs-plane `aud == audienceLogs` assertion.
        old="if c == CapLogs {\n\t\treturn audienceLogs\n\t}",
        new="if c == CapLogs {\n\t\treturn audienceMetrics\n\t}",
        kill_test="TestIssueLogs_EmbedsAccountIDAndLogsAudience",
    ),
]


def _go_executable() -> str:
    """Locate `go` on PATH; fail fast with helpful error otherwise."""
    go = shutil.which("go")
    if not go:
        sys.stderr.write(
            "ERROR: `go` not on PATH. Run inside Dev Container:\n"
            "  make dc-run CMD=\"python tests/shared/_go_mutation_pilot.py\"\n"
        )
        sys.exit(2)
    return go


#: One mutant's kill suite, past go test's own -timeout (which exits 1).
SESSION_TIMEOUT_S = 360


def run_tests(test_target: str, cwd: Path) -> tuple[int | None, str]:
    """Run `go test` against the package from cwd (the target's module root);
    return (returncode, output_tail); returncode is None past SESSION_TIMEOUT_S.

    cwd is the mutation's module_dir — each Go module (threshold-exporter/app,
    tenant-api) has its own go.mod, so the package selector must be resolved
    from that module's root, not a single hard-coded app dir.
    """
    go = _go_executable()
    # The exporter `./...` runs the full suite (parent `package main` + nested
    # pkg/config); the tenant-api entries scope to `./internal/rbac/...` etc.
    # The exporter integration tests use fsnotify debounce loops, so allow
    # several minutes per mutation.
    cmd = [go, "test", test_target, "-count=1", "-timeout", "180s"]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, cwd=str(cwd),
            timeout=SESSION_TIMEOUT_S, encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        return None, ""
    tail_lines = (proc.stdout + proc.stderr).splitlines()[-3:]
    return proc.returncode, " | ".join(tail_lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--target",
        help="Filter to mutations whose fn_name contains this substring",
    )
    args = parser.parse_args()

    selected = [m for m in MUTATIONS if not args.target or args.target in m.fn_name]
    if not selected:
        # A typo'd --target used to yield "0/0 caught" + rc 0 — a silent
        # no-op that looks green. Make it a hard, explained error instead.
        print(
            f"ERROR: --target {args.target!r} matched no mutation fn_name "
            f"(catalog has {len(MUTATIONS)} mutations; check the spelling "
            f"against MUTATIONS[].fn_name)",
            file=sys.stderr,
        )
        return 2
    # Count the DISTINCT modules of the selected set — a --target filter can
    # narrow the run to one module, and printing the full GO_MODULES count
    # there would misreport the run's actual scope.
    n_modules = len({m.module for m in selected})
    print(f"Running {len(selected)} Go mutations across {n_modules} module(s)\n")

    results: list[tuple[Mutation, str]] = []
    for i, m in enumerate(selected, 1):
        path = m.module_dir() / m.target_file
        with open(path, encoding="utf-8", newline="") as f:
            original = f.read()

        try:
            m.apply()
        except ValueError as e:
            # Catalog rot (old_string drifted from source) — record AND print
            # per-item, so a rotted entry is visible in the run log instead of
            # being silently skipped (pre-2026-07 fail-open behavior).
            results.append((m, f"SETUP-FAIL: {e}"))
        else:
            try:
                rc, tail = run_tests(m.test_target, m.module_dir())
                if rc is None:
                    results.append((m, f"TIMEOUT: kill suite ran past {SESSION_TIMEOUT_S}s"))
                elif rc == 0:
                    results.append((m, f"SURVIVED (rc=0) :: {tail[:160]}"))
                elif rc == 1:
                    results.append((m, f"CAUGHT (rc=1) :: {tail[:160]}"))
                else:
                    # `go test` rc other than 0/1 (e.g. 2) = the runner
                    # itself failed — bad package selector, toolchain error —
                    # so the kill suite never ran. Bin with SETUP-FAIL, same
                    # catalog-rot class as a stale old_string. (A mutation
                    # that merely breaks compilation still exits 1 and stays
                    # a "caught for the wrong reason" case — see the
                    # mergeInto recursive-merge mutation's note.)
                    results.append((m, (
                        f"SETUP-FAIL: test runner rc={rc} — kill suite did "
                        f"not run (stale test_target? toolchain error) "
                        f":: {tail[:160]}"
                    )))
            finally:
                m.revert(original)

        print(f"[{i:2d}/{len(selected)}] {m.fn_name}: {m.label[:60]}")
        print(f"      → {results[-1][1]}\n")

    # Summary
    caught = sum(1 for _, v in results if v.startswith("CAUGHT"))
    survivors = [(m, v) for m, v in results if v.startswith("SURVIVED")]
    equivalent = [(m, v) for m, v in survivors if m.known_equivalent]
    new_survivors = [(m, v) for m, v in survivors if not m.known_equivalent]
    setup_fails = [(m, v) for m, v in results if v.startswith("SETUP-FAIL")]
    timeouts = [(m, v) for m, v in results if v.startswith("TIMEOUT")]
    print(
        f"\n=== SUMMARY: {caught}/{len(results)} caught, "
        f"{len(survivors)} survived "
        f"({len(equivalent)} known-equivalent, {len(new_survivors)} NEW), "
        f"{len(setup_fails)} setup-failures, {len(timeouts)} timeouts ===\n"
    )

    if equivalent:
        print("KNOWN-EQUIVALENT SURVIVORS (documented noise bin, not failures):")
        for m, _ in equivalent:
            print(f"  - {m.fn_name}: {m.label}")
    if new_survivors:
        print("NEW SURVIVING MUTATIONS (real test gaps — close the gap or "
              "document equivalence via known_equivalent=True):")
        for m, _ in new_survivors:
            print(f"  - {m.fn_name}: {m.label}")
    if setup_fails:
        print("SETUP FAILURES (catalog rot — re-anchor the entry's old=/new= "
              "to the current source, or re-point a stale test reference):")
        for m, v in setup_fails:
            print(f"  - {m.fn_name}: {m.label}\n      {v}")
    if timeouts:
        print(f"TIMEOUTS (the kill suite did not finish in {SESSION_TIMEOUT_S}s, so "
              "there is no verdict — a slow runner or a hung test, not catalog rot):")
        for m, v in timeouts:
            print(f"  - {m.fn_name}: {m.label}\n      {v}")

    # Exit contract (actionable-red): 1 ONLY on a real signal — a NEW
    # (non-equivalent) survivor, catalog rot or a hung kill suite. Known
    # equivalents keep the nightly green so red always deserves investigation.
    if new_survivors or setup_fails or timeouts:
        return 1
    return 0


def cli() -> int:
    """main(), with a crash as rc 2: Python's own rc for an uncaught exception
    is 1, which is this script's rc for a finding."""
    try:
        return main()
    except Exception:  # noqa: BLE001 — any crash, whatever its type
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(cli())
