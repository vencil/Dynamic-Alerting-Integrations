"""Tests for scripts/tools/dx/generate_tenant_fixture.py.

Coverage focus: synthetic-v2 distribution mode (B-1 Phase 2 calibration
baseline). Pre-existing flat / hierarchical layouts are exercised
indirectly via the bench fixtures and don't have dedicated tests yet.

Distribution assertions are statistical, not exact-value: we verify
shape (Zipf skew ratio, power-law long-tail mass) on a sample size
large enough that variance is bounded. Per S#32 lesson, prefer
invariant-based asserts over absolute equality where the underlying
process is randomized — even with a fixed seed, internal RNG layout
changes between Python versions could break exact-value asserts.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOL_PATH = REPO_ROOT / "scripts" / "tools" / "dx" / "generate_tenant_fixture.py"


@pytest.fixture(scope="module")
def fixture_module():
    """Load generate_tenant_fixture.py as a module without putting
    scripts/tools/dx/ on sys.path globally (avoids polluting import
    namespaces for sibling tests)."""
    spec = importlib.util.spec_from_file_location("generate_tenant_fixture", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["generate_tenant_fixture"] = mod
    spec.loader.exec_module(mod)
    return mod


# ============================================================
# Zipfian / power-law distribution helpers
# ============================================================


def test_zipfian_sizes_dominated_by_small_values(fixture_module):
    """Zipf alpha=1.5 should put most mass at size=1. We verify
    that >50% of sampled sizes are 1, and that sizes >= 4 are rare
    (<10%). Sample size 5000 → variance bounded enough that these
    inequalities hold across reasonable seed choices.
    """
    rng = fixture_module._seed_rng(42)
    sizes = fixture_module._zipfian_sizes(count=5000, alpha=1.5, max_size=6, rng=rng)

    p_small = sum(1 for s in sizes if s == 1) / len(sizes)
    p_large = sum(1 for s in sizes if s >= 4) / len(sizes)
    # Theoretical for Zipf alpha=1.5 / max_size=6: P(X=1)≈0.547, P(X>=4)≈0.154
    # Bounds chosen with ~30% slack on either side for sample-size jitter
    # (n=5000 → ~σ ≈ 0.7%; bounds at ±5% are safe).
    assert p_small > 0.5, f"size=1 should dominate; got {p_small:.3f}"
    assert p_large < 0.20, f"size>=4 should be a tail; got {p_large:.3f}"
    # All values within bounds.
    assert all(1 <= s <= 6 for s in sizes)


def test_zipfian_sizes_higher_alpha_more_skewed(fixture_module):
    """Increasing alpha should sharpen the drop-off — fewer large sizes."""
    rng_low = fixture_module._seed_rng(123)
    rng_high = fixture_module._seed_rng(123)
    low = fixture_module._zipfian_sizes(count=2000, alpha=1.0, max_size=10, rng=rng_low)
    high = fixture_module._zipfian_sizes(count=2000, alpha=2.5, max_size=10, rng=rng_high)
    p_high_at_low_alpha = sum(1 for s in low if s >= 5) / len(low)
    p_high_at_high_alpha = sum(1 for s in high if s >= 5) / len(high)
    assert p_high_at_high_alpha < p_high_at_low_alpha, (
        f"higher alpha should reduce p(size>=5): low_alpha={p_high_at_low_alpha:.3f} "
        f"high_alpha={p_high_at_high_alpha:.3f}"
    )


def test_power_law_depths_long_tail(fixture_module):
    """Power-law alpha=2.0 should put most mass at depth=0 with a
    long tail at higher depths. Verify >60% are 0 and depth=3 rare (<10%).
    """
    rng = fixture_module._seed_rng(42)
    depths = fixture_module._power_law_depths(count=5000, alpha=2.0, max_depth=3, rng=rng)

    p_zero = sum(1 for d in depths if d == 0) / len(depths)
    p_max = sum(1 for d in depths if d == 3) / len(depths)
    assert p_zero > 0.6, f"depth=0 should dominate; got {p_zero:.3f}"
    assert p_max < 0.10, f"depth=3 should be rare; got {p_max:.3f}"
    assert all(0 <= d <= 3 for d in depths)


def test_seeded_rng_reproducible(fixture_module):
    """Same seed → same output. Critical for benchmark reproducibility."""
    a = fixture_module._zipfian_sizes(
        count=100, alpha=1.5, max_size=6, rng=fixture_module._seed_rng(42)
    )
    b = fixture_module._zipfian_sizes(
        count=100, alpha=1.5, max_size=6, rng=fixture_module._seed_rng(42)
    )
    assert a == b


# ============================================================
# generate_synthetic_v2 end-to-end
# ============================================================


def test_synthetic_v2_creates_hierarchical_tree(fixture_module, tmp_path):
    """Output dir should mirror generate_hierarchical layout: tenants
    distributed across domain/region/env subdirectories."""
    out = tmp_path / "synthetic-v2"
    fixture_module.generate_synthetic_v2(count=144, output_dir=out, with_defaults=True, seed=42)

    domains = list((out).iterdir())
    assert len(domains) >= 8  # 8 DOMAINS expected (or fewer if count < slots)
    # _defaults.yaml at root.
    assert (out / "_defaults.yaml").exists()


def test_synthetic_v2_count_matches_request(fixture_module, tmp_path):
    """Generated tenant file count == --count, regardless of layout."""
    out = tmp_path / "synthetic-v2"
    fixture_module.generate_synthetic_v2(count=200, output_dir=out, with_defaults=False, seed=42)

    tenant_files = [
        p for p in out.rglob("*.yaml") if p.name != "_defaults.yaml"
    ]
    assert len(tenant_files) == 200


def test_synthetic_v2_yaml_has_extra_threshold_keys(fixture_module, tmp_path):
    """At least some tenants should have `extra_threshold_NN` keys
    from the Zipfian size>1 sample (#3489: `_extra_threshold_NN` until the
    padding became declared threshold keys — a `_` key the registry does not
    list is read by nothing). Sample size 500 ensures we hit
    at least a few size>=2 tenants under any reasonable seed.
    """
    out = tmp_path / "synthetic-v2"
    fixture_module.generate_synthetic_v2(count=500, output_dir=out, with_defaults=False, seed=42)

    # Read all tenant files and look for the marker key.
    found_extra = False
    for p in out.rglob("*.yaml"):
        if p.name == "_defaults.yaml":
            continue
        text = p.read_text(encoding="utf-8")
        if "extra_threshold_" in text:
            found_extra = True
            break
    assert found_extra, "expected at least one tenant with extra_threshold_NN key (Zipf size>1)"


def test_synthetic_v2_yaml_has_no_overlay_blocks(fixture_module, tmp_path):
    """#3591: no tenant carries a nested `_overlay_l<N>` block — a `_metadata`
    field TenantMetadata does not know, which the exporter drops and the
    shared key verdict refuses — although the power-law depth is still
    drawn (some tenants have depth>0 at this seed).
    """
    out = tmp_path / "synthetic-v2"
    fixture_module.generate_synthetic_v2(count=500, output_dir=out, with_defaults=False, seed=42)

    import random
    depths = fixture_module._power_law_depths(500, alpha=2.0, max_depth=3, rng=random.Random(0))
    assert any(depths), "the depth sample has no depth>0 tenant: the test would pass vacuously"
    found = [p.name for p in out.rglob("*.yaml") if "_overlay_l" in p.read_text(encoding="utf-8")]
    assert found == [], found[:5]


def test_synthetic_v2_seed_reproducible(fixture_module, tmp_path):
    """Same seed → byte-identical fixture trees."""
    a = tmp_path / "a"
    b = tmp_path / "b"
    fixture_module.generate_synthetic_v2(count=50, output_dir=a, with_defaults=True, seed=2026)
    fixture_module.generate_synthetic_v2(count=50, output_dir=b, with_defaults=True, seed=2026)

    files_a = sorted(p.relative_to(a) for p in a.rglob("*.yaml"))
    files_b = sorted(p.relative_to(b) for p in b.rglob("*.yaml"))
    assert files_a == files_b
    for rel in files_a:
        assert (a / rel).read_bytes() == (b / rel).read_bytes(), f"diverged: {rel}"


def test_synthetic_v2_different_seeds_produce_different_trees(fixture_module, tmp_path):
    """Different seeds → different fixture content (sanity: seeding works)."""
    a = tmp_path / "a"
    b = tmp_path / "b"
    fixture_module.generate_synthetic_v2(count=100, output_dir=a, with_defaults=False, seed=1)
    fixture_module.generate_synthetic_v2(count=100, output_dir=b, with_defaults=False, seed=2)

    # Concatenate all tenant YAML content from each tree; the totals
    # must differ (extremely unlikely both seeds collapse identically
    # to same Zipf+power-law samples by accident).
    blob_a = b"".join(sorted(p.read_bytes() for p in a.rglob("*.yaml")))
    blob_b = b"".join(sorted(p.read_bytes() for p in b.rglob("*.yaml")))
    assert blob_a != blob_b


# ── _gen_defaults_yaml numeric contract regression (cycle-6 RCA, PR #105) ──
#
# The exporter's _defaults.yaml parser only accepts numeric (float64) values
# in the `defaults:` block. Scheduled-threshold strings ("17838:critical")
# and "disable" sentinels are valid only in tenant override files. If those
# forms appear in defaults, the parser silently rejects the entire file
# (`cannot unmarshal !!str into float64`) — every default is dropped, and
# downstream tenant overrides serve nothing (`unread … (no_row)`).
#
# This was the root cause that took 6 RCA cycles to surface during B-1
# Phase 2 e2e harness rollout (planning archive §S#37d cycle-6 cause #1).
# The fix in PR #105 made `_gen_defaults_yaml` emit ints only; this test
# locks that contract so a future regression (e.g. someone adding a
# scheduled-form metric to METRIC_TEMPLATES + reusing the same generator)
# fails fast instead of silently breaking the e2e harness.

def test_gen_defaults_yaml_emits_only_numeric_values(fixture_module):
    """Every value in the `defaults:` block must be int/float — never
    str (scheduled threshold) or list/dict. Regression guard for cycle-6
    RCA; see archive §S#37d."""
    import random

    rng = random.Random(0xDEFA17)  # arbitrary fixed seed
    out = fixture_module._gen_defaults_yaml(rng)

    assert "defaults" in out, "result must have top-level 'defaults' key"
    defaults_block = out["defaults"]
    assert isinstance(defaults_block, dict), "'defaults' must be a dict"
    assert len(defaults_block) > 0, "defaults block must be non-empty"

    for key, value in defaults_block.items():
        assert isinstance(value, (int, float)) and not isinstance(value, bool), (
            f"_defaults.yaml value {key!r}={value!r} is type {type(value).__name__}; "
            f"must be numeric (cycle-6 RCA: parser drops file on str). "
            f"If you need scheduled or 'disable' sentinels, put them in tenant "
            f"override files, NOT in _defaults.yaml."
        )


def test_gen_defaults_yaml_with_kinds_subset_still_numeric(fixture_module):
    """Same numeric contract holds when caller passes a kinds subset
    (the cascading-defaults path used by hierarchical / synthetic-v2)."""
    import random

    rng = random.Random(0xDEFA18)
    out = fixture_module._gen_defaults_yaml(rng, kinds=["mysql", "redis"])

    defaults_block = out["defaults"]
    assert len(defaults_block) > 0, "defaults block must be non-empty for subset"
    for key, value in defaults_block.items():
        assert isinstance(value, (int, float)) and not isinstance(value, bool), (
            f"_defaults.yaml value {key!r}={value!r} is non-numeric"
        )


# ── --extra-defaults flag (Track A A6, replaces orchestrator inline-Python) ──

def test_gen_defaults_yaml_extra_defaults_appended(fixture_module):
    """Numeric extras are merged into the defaults block."""
    import random

    rng = random.Random(0xEEE)
    out = fixture_module._gen_defaults_yaml(
        rng, extra_defaults={"bench_trigger": 50, "another_metric": 1.5}
    )
    block = out["defaults"]
    assert block.get("bench_trigger") == 50
    assert block.get("another_metric") == 1.5


def test_gen_defaults_yaml_extra_defaults_rejects_string(fixture_module):
    """Non-numeric extras must be rejected (cycle-6 contract)."""
    import random

    rng = random.Random(0xEEF)
    with pytest.raises(ValueError, match="not numeric"):
        fixture_module._gen_defaults_yaml(
            rng, extra_defaults={"bad_key": "not-a-number"}
        )


def test_gen_defaults_yaml_extra_defaults_rejects_bool(fixture_module):
    """bool is a subclass of int but represents a different contract;
    the parser would coerce True→1 silently. Reject explicitly."""
    import random

    rng = random.Random(0xEF0)
    with pytest.raises(ValueError, match="not numeric"):
        fixture_module._gen_defaults_yaml(
            rng, extra_defaults={"bad_bool": True}
        )


# ---------------------------------------------------------------------------
# #1789: which flag the write error names
# ---------------------------------------------------------------------------
def test_a_blocked_output_dir_names_the_flag_the_operator_gave(
        fixture_module, tmp_path):
    """The normal case: `-o/--output` was typed, so the message names it."""
    from _lib_io import OutputWriteError

    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory\n", encoding="utf-8")
    with pytest.raises(OutputWriteError) as ei:
        fixture_module.generate_flat(1, blocker / "conf.d", False, 42)
    assert ei.value.flag == "-o/--output"
    assert "check the value given to -o/--output" in str(ei.value)


def test_the_default_output_dir_names_no_flag(fixture_module, tmp_path):
    """⛔ `-o/--output` NOT given ⇒ the path is derived in-repo, and telling
    the operator to "check the value given to -o/--output" would send them to
    a flag they never typed. `main` passes `flag=None` for that branch.

    A specific break that reddens this: hardcode `flag="-o/--output"` in
    `generate_flat` / `_write_yaml` again.
    """
    from _lib_io import OutputWriteError

    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory\n", encoding="utf-8")
    with pytest.raises(OutputWriteError) as ei:
        fixture_module.generate_flat(1, blocker / "conf.d", False, 42, flag=None)
    assert ei.value.flag is None
    assert "internal output path" in str(ei.value)


# ── `--extra-defaults` cannot smuggle an inert key in (#1412) ───────────────
#
# ⛔ The numeric guard next to this refusal answers a different question, and the
# gap between them is the whole finding: `mysql_connections_critical=90` is
# numeric, parses, and lands in `defaults:` — where the exporter never looks at
# it (`resolveCriticalRows` keys off `defaults[<base>]` from TENANT overrides;
# a dimensional key needs a `dimensions:` declaration this tool does not
# write, #3475). No parse error, no WARN, no series,
# which is #1218's silent failure reached through a caller-supplied name.
#
# ⚠️ Why the refusal is here rather than in `check_threshold_reachability`: this
# tool writes fixture trees that no face of that gate reads, so the gate could
# not see it — that is exactly what #1412 reported. Its census now exempts this
# module BY NAMING this refusal, so deleting these cells turns that exemption
# into a claim with nothing behind it.
import random  # noqa: E402


@pytest.mark.parametrize("key", [
    "mysql_connections_critical",
    "redis_memory_used_bytes_critical",
    "es_disk_usage_percent{index=main}",
])
def test_extra_defaults_refuses_a_key_that_is_inert_under_defaults(
    fixture_module, key,
):
    with pytest.raises(ValueError) as ei:
        fixture_module._gen_defaults_yaml(
            random.Random(7), ["mariadb"], extra_defaults={key: 90},
        )
    msg = str(ei.value)
    assert key in msg
    assert "inert" in msg
    assert "<tenant>.yaml" in msg, (
        "the refusal must name where the tier belongs instead; an error that "
        "only says no leaves the caller to guess"
    )


def test_extra_defaults_still_takes_an_ordinary_key(fixture_module):
    """The must-not-fire control: the refusal is about the shape, not the flag.

    A `_gen_defaults_yaml` that rejected every `extra_defaults` key would pass
    the cells above, and the bench harness (`bench_trigger=50`, the reason the
    flag exists) would break instead.
    """
    doc = fixture_module._gen_defaults_yaml(
        random.Random(7), ["mariadb"], extra_defaults={"bench_trigger": 50},
    )
    assert doc["defaults"]["bench_trigger"] == 50


def test_the_refusal_uses_the_registry_predicate_not_its_own_copy(fixture_module):
    """⛔ Imported, not respelled.

    `not key.endswith("_critical") and "{" not in key` already exists in
    `_registry_lib.is_flat_key`, and the exporter's `resolve.go` is
    what both describe. A fourth hand-copy is how the contract drifts: this
    asserts the module actually binds that function, so a future edit that
    inlines the predicate here fails instead of silently forking it.
    """
    assert fixture_module.is_flat_key.__module__ == "_registry_lib"


def test_generated_silent_mode_values_are_schema_words(fixture_module):
    """#3227: a generated tenant's `_silent_mode` is one the tenant schema
    takes (the schema's silentMode enum is pinned to the exporter's words)."""
    import json
    schema = json.loads((REPO_ROOT / "docs" / "schemas" / "tenant-config.schema.json")
                        .read_text(encoding="utf-8"))
    scalar = next(b["enum"] for b in schema["definitions"]["silentMode"]["oneOf"]
                  if b.get("type") == "string")
    choices = fixture_module.SILENT_MODE_TARGETS
    assert choices and set(choices) <= set(scalar), sorted(set(choices) - set(scalar))


# ── every generated key has a reader (#3489) ────────────────────────────


@pytest.mark.usefixtures("da_guard_env")
@pytest.mark.parametrize("with_defaults", [False, True])
@pytest.mark.parametrize("layout", ["flat", "hierarchical", "synthetic-v2"])
def test_every_generated_tenant_key_has_a_reader(fixture_module, tmp_path, layout, with_defaults):
    """`da-guard write` refuses a tenant file that adds a key no reader reads
    (#3489), so the generator declares every key it writes in the root
    `_defaults.yaml`. Judged here by the shared key verdict itself: the tree
    has a root platform file and no tenant key is unread at ERROR — nor at
    all, for a threshold key. A tree without the declarations is refused
    before this runs."""
    import _lib_key_verdict as kv
    out = tmp_path / "conf.d"
    gen = {"flat": fixture_module.generate_flat, "hierarchical": fixture_module.generate_hierarchical,
           "synthetic-v2": fixture_module.generate_synthetic_v2}[layout]
    gen(count=200, output_dir=out, with_defaults=with_defaults, seed=7,
        extra_defaults={"bench_trigger": 50})
    verdict = kv.judge_tree(out)
    rows = [v for vs in verdict.keys.values() for v in vs]
    assert len({v.tenant for v in rows}) == 200
    unread = [(v.tenant, v.key, v.severity, v.reason) for v in rows
              if v.verdict == kv.UNREAD and (v.severity == kv.ERROR or not v.key.startswith("_"))
              and v.reason != "disable_noop"]
    assert unread == [], unread[:10]


@pytest.mark.parametrize("with_defaults", [False, True])
def test_cli_extra_defaults_refusal_is_a_caller_error_not_a_traceback(
    tmp_path, with_defaults,
):
    """#3489 review: every layout writes the root `_defaults.yaml` now, so a
    bad `--extra-defaults` reaches `_gen_defaults_yaml`'s ValueError on every
    run — `main` must report it as a caller error (exit 2), never a
    traceback (exit 1), with or without `--with-defaults`."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    script = (Path(__file__).resolve().parents[2]
              / "scripts" / "tools" / "dx" / "generate_tenant_fixture.py")
    out = tmp_path / "conf.d"
    cmd = [sys.executable, str(script), "--count", "2", "--output", str(out),
           "--extra-defaults", "mysql_connections_critical=90"]
    if with_defaults:
        cmd.append("--with-defaults")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=120)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "Traceback" not in r.stderr, r.stderr
    assert "--extra-defaults" in r.stderr and "mysql_connections_critical" in r.stderr, r.stderr


def _fixture_cli(tmp_path, value):
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    script = (Path(__file__).resolve().parents[2]
              / "scripts" / "tools" / "dx" / "generate_tenant_fixture.py")
    out = tmp_path / "conf.d"
    cmd = [sys.executable, str(script), "--count", "2", "--output", str(out),
           "--extra-defaults", f"bench_trigger={value}"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=120)
    return r, out


@pytest.mark.parametrize("value", ["1_000", "nan", "inf", "-Infinity", "0x1F", "1e999",
                                   "123456789012345678901", "abc", ""])
def test_cli_extra_defaults_refuses_what_the_exporter_does_not_read(tmp_path, value):
    """#3457: the value is judged by the exporter's grammar of a threshold
    number, not by `int()` / `float()`, which read `1_000` (as 1000), `nan`
    and `inf` — values the exporter serves no default for."""
    r, out = _fixture_cli(tmp_path, value)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "Traceback" not in r.stderr, r.stderr
    assert "finite decimal number" in r.stderr, r.stderr
    assert not out.exists(), "nothing is written for a refused argument"


@pytest.mark.parametrize("value, written_as, number", [
    ("1e20", "1.0e+20", 1e20), ("1e22", "1.0e+22", 1e22), ("-1e22", "-1.0e+22", -1e22),
    ("1e-25", "1.0e-25", 1e-25), ("1.2345678901234567e-4", "1.2345678901234567e-4", 1.2345678901234567e-4),
    ("99999999999999999999", "1.0e+20", 1e20), ("1e300", "1.0e+300", 1e300)])
def test_cli_extra_defaults_writes_past_20_digits_in_the_exponent_form(tmp_path, value, written_as, number):
    """#3866: the exporter reads these (20 digits or fewer, with an
    exponent), and plain decimal would spell them with more than 20 digits.
    The writer spells them `1.0e+22` (a `.` in the mantissa, a signed
    exponent: a float to YAML 1.1 as well as 1.2), and the exporter serves
    the number meant. Before #3866 each of them was exit 2."""
    import json  # noqa: PLC0415
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    import yaml  # noqa: PLC0415
    r, out = _fixture_cli(tmp_path, value)
    assert r.returncode == 0, r.stdout + r.stderr
    text = (out / "_defaults.yaml").read_text(encoding="utf-8")
    assert f"  bench_trigger: {written_as}\n" in text, text
    got = yaml.safe_load(text)["defaults"]["bench_trigger"]
    assert type(got) is float and got == number, got  # PyYAML (YAML 1.1) reads a float
    sv = subprocess.run([os.environ["DA_GUARD_BINARY"], "served-values", "--config-dir", str(out)],
                        capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert sv.returncode == 0, sv.stderr
    tenants = json.loads(sv.stdout)["tenants"]
    assert tenants and all(t["values"]["bench_trigger"] == number for t in tenants.values()), tenants


def test_cli_extra_defaults_help_says_what_can_be_written():
    import os  # noqa: PLC0415
    import re  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    script = (Path(__file__).resolve().parents[2]
              / "scripts" / "tools" / "dx" / "generate_tenant_fixture.py")
    r = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True,
                       encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "200"},
                       timeout=120)
    text = re.sub(r"\s+", " ", r.stdout)
    assert r.returncode == 0
    assert "1e22 1.0e+22" in text and "99999999999999999999 1.0e+20" in text, text


def test_cli_extra_defaults_trims_as_the_exporter_trims(tmp_path):
    """U+001C is trimmed by `str.strip()` and not by the exporter: the value
    is not a number, and is refused rather than quietly cleaned."""
    r, out = _fixture_cli(tmp_path, "\x1c50")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "finite decimal number" in r.stderr, r.stderr
    assert not out.exists()


@pytest.mark.parametrize("value, written", [("50", 50), ("+50", 50), ("007", 7), ("1.5", 1.5), ("1e3", 1000.0),
                                            (".5", 0.5), (" 50 ", 50), ("1e18", 1e18)])
def test_cli_extra_defaults_takes_a_threshold_number(tmp_path, value, written):
    import yaml  # noqa: PLC0415
    r, out = _fixture_cli(tmp_path, value)
    assert r.returncode == 0, r.stdout + r.stderr
    doc = yaml.safe_load((out / "_defaults.yaml").read_text(encoding="utf-8"))
    got = doc["defaults"]["bench_trigger"]
    assert got == written and type(got) is type(written), got


# ── the generated tree is one the generator accepts (#3354) ─────────────


@pytest.mark.usefixtures("da_guard_env", "da_read_env")
def test_a_synthetic_v2_tree_passes_the_generators_validate(fixture_module, tmp_path):
    """`measure_judgement_budget.py` measures a judgement on a synthetic-v2
    tree; a judgement is complete only when the generator's
    `--validate --strict` gives a verdict AND has Alertmanager's loader read
    the config, which it skips once a finding blocks. A literal credential
    (`credential_plaintext`, #1560) is one, and it made every 5000-tenant
    measurement "not measured" with nothing red (#3354). Judged here by the
    generator itself, so a later blocking rule the fixture does not meet is
    caught the same way — and over every receiver type the fixture writes."""
    import subprocess  # noqa: PLC0415
    import yaml  # noqa: PLC0415
    out = tmp_path / "conf.d"
    fixture_module.generate_synthetic_v2(count=60, output_dir=out, with_defaults=True, seed=7)
    types = set()
    for f in out.rglob("*.yaml"):
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        for body in (doc.get("tenants") or {}).values():
            receiver = ((body or {}).get("_routing") or {}).get("receiver") or {}
            types.add(receiver.get("type"))
    assert set(fixture_module.RECEIVER_TYPES) <= types, sorted(types)
    tool = REPO_ROOT / "scripts" / "tools" / "ops" / "generate_alertmanager_routes.py"
    r = subprocess.run([sys.executable, str(tool), "--config-dir", str(out), "--validate", "--strict"],
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "ERROR" not in r.stdout + r.stderr, (r.stdout + r.stderr)[-3000:]
