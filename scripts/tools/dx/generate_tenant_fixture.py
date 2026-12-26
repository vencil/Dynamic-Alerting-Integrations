#!/usr/bin/env python3
"""Synthetic tenant fixture generator — produce N-tenant conf.d/ for benchmark & integration testing.

Usage:
    python3 scripts/tools/dx/generate_tenant_fixture.py --count 100 --output /tmp/fixture-100
    python3 scripts/tools/dx/generate_tenant_fixture.py --count 1000 --layout hierarchical
    python3 scripts/tools/dx/generate_tenant_fixture.py --count 2000 --layout flat --with-defaults
    python3 scripts/tools/dx/generate_tenant_fixture.py --count 500 --layout hierarchical --with-defaults

Supported counts: any positive integer; common benchmarks are 100, 500, 1000, 2000.

Layout modes:
    flat         — All tenant YAML files in a single conf.d/ directory (legacy pattern)
    hierarchical — Grouped by domain/region/env subdirectories with _defaults.yaml at each level

Every tree has a root _defaults.yaml that DECLARES every threshold key a
generated tenant can write (#3489): `optional_overrides:` lists every metric
of METRIC_TEMPLATES and the synthetic-v2 `extra_threshold_NN` keys, and
`dimensions:` declares, for each of those metrics, every label a generated
dimensional key uses (`db`, `queue`, …, and `<label>_re` for a regex
matcher). A declaration is not a default: it makes the exporter read a key
a tenant writes (the shared key verdict, ADR-205) and serves no row for a
tenant that does not. Without it every generated threshold key is read by
nothing — and `da-guard write` refuses to write a tenant file that adds such
a key, whatever tool asks.

Beside it, `_routing_profiles.yaml` defines every profile a generated tenant
may name in `_routing_profile`.

The --with-defaults flag still means what it did: platform-wide threshold
VALUES — a `defaults:` block in the root _defaults.yaml and, in the
hierarchical layouts, a _defaults.yaml at each domain level. `--extra-defaults`
keys go to the root `defaults:` with or without it (they used to be dropped
without it: there was no root file to carry them).

The files are written by Go (ADR-203 §2, #3206): the generated data goes to
ONE `da-guard write` batch, which writes the YAML text, judges the whole tree
once (every file read back by `da-guard parse-tree` at its path, a reader
reading it, holding exactly what was generated) and writes all of them or
none. A refusal, or no usable da-guard ($DA_GUARD_BINARY / PATH), is exit 2
with nothing written but the output directory itself.
"""
import argparse
import math
import os
import random
import sys
from pathlib import Path
from typing import Any

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_io import ensure_dir, exit_on_output_write_error, output_write  # noqa: E402  (#1789, #3982)
from _lib_validation import output_dir_type  # noqa: E402  (#3982)
from _lib_validation import (  # noqa: E402  (#3457)
    is_threshold_number_text, threshold_number, threshold_trim)

# ⛔ The predicate that decides whether a key can live under `defaults:` at all,
# imported from the module that owns it rather than respelled here (#1412). A
# fourth hand-copy of `not key.endswith("_critical") and "{" not in key` is how
# the contract this gate polices drifts in the first place.
sys.path.insert(0, os.path.join(str(_THIS_DIR), "..", "ops"))
from _registry_lib import is_flat_key  # noqa: E402

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DOMAINS = ["finance", "logistics", "healthcare", "retail", "media", "infra", "analytics", "iot"]
REGIONS = ["us-east", "us-west", "eu-central", "eu-west", "ap-northeast", "ap-southeast"]
ENVIRONMENTS = ["prod", "staging", "dev"]
DB_TYPES = ["postgresql", "mariadb", "redis", "mongodb"]
TIERS = ["gold", "silver", "bronze"]
OWNERS = [
    "platform-team", "dba-team", "sre-team", "app-team-alpha",
    "app-team-bravo", "data-engineering", "ml-platform", "security-ops",
]
RECEIVER_TYPES = ["webhook", "slack", "email", "teams", "pagerduty"]

#: The labels a generated dimensional key uses (`_gen_dimensional_key`); the
#: root `dimensions:` declares each, and `<label>_re` for a regex matcher,
#: for every metric a tenant can write (`_root_declarations`).
DIMENSION_LABELS = ["db", "queue", "table", "schema", "cluster"]

#: synthetic-v2's size padding: plain threshold keys, declared in the root
#: `optional_overrides:` like the templates (#3489). They were
#: `_extra_threshold_NN`, a `_` key the reserved-key registry does not list —
#: read by no reader in any layer.
EXTRA_THRESHOLD_KEYS = [f"extra_threshold_{i:02d}" for i in range(5)]

# Metric templates for threshold generation
METRIC_TEMPLATES = {
    "postgresql": [
        "pg_stat_activity_count",
        "pg_replication_lag_seconds",
        "pg_database_size_bytes",
        "pg_locks_count",
        "pg_stat_bgwriter_buffers_alloc",
    ],
    "mariadb": [
        "mysql_global_status_threads_connected",
        "mysql_global_status_slow_queries",
        "mysql_global_status_aborted_connects",
        "mysql_slave_status_seconds_behind_master",
    ],
    "redis": [
        "redis_memory_used_bytes",
        "redis_connected_clients",
        "redis_rejected_connections_total",
        "redis_keyspace_hits_total",
    ],
    "mongodb": [
        "mongodb_connections_current",
        "mongodb_opcounters_query",
        "mongodb_mem_resident",
        "mongodb_repl_oplog_window_seconds",
    ],
}

# Routing profiles
#: The `_silent_mode` values a generated tenant may carry: silencing targets
#: only. tests/dx/test_generate_tenant_fixture.py keeps them within the tenant
#: schema's silentMode enum (#3227).
SILENT_MODE_TARGETS = ["warning", "critical", "all"]
ROUTING_PROFILES = ["default", "high-priority", "noc-escalation", "silent-hours", "business-hours-only"]


def _seed_rng(seed: int) -> random.Random:
    """Create a seeded RNG for reproducible fixtures."""
    return random.Random(seed)


def _written_number_text(value: "int | float") -> str:
    """The text the conf.d writer spells *value* with under `defaults:`
    (`_lib_confedit.number_value`: `float_text`). Raises ValueError for
    a number the edit contract cannot carry."""
    import _lib_confedit  # noqa: PLC0415
    (text,) = _lib_confedit.number_value(value).values()
    return text


def _is_edit_int(value: int) -> bool:
    """Whether the edit contract takes *value* as an int (at most 18
    characters, a sign counted)."""
    import _lib_confedit  # noqa: PLC0415
    return _lib_confedit.is_canonical_int(str(value))


def _gen_threshold_value(rng: random.Random) -> int | str:
    """Generate a random threshold value in various formats.

    A plain threshold is an ``int``: it goes to `da-guard write` as an int
    and is written unquoted (yaml.v3 ``!!int``); a ``str`` here would be
    written as a double-quoted ``!!str``."""
    fmt = rng.choice(["scalar", "scalar", "scalar", "severity", "disable"])
    if fmt == "scalar":
        return rng.randint(50, 100000)
    elif fmt == "severity":
        val = rng.randint(100, 50000)
        sev = rng.choice(["warning", "critical"])
        return f"{val}:{sev}"
    else:
        return "disable"


def _gen_scheduled_threshold(rng: random.Random) -> dict:
    """Generate a scheduled threshold with time-window overrides."""
    return {
        "default": _gen_threshold_value(rng),
        "overrides": [
            {
                "window": f"{rng.randint(0, 12):02d}:00-{rng.randint(13, 23):02d}:00",
                "value": _gen_threshold_value(rng),
            }
        ],
    }


def _gen_dimensional_key(rng: random.Random, metric: str) -> str:
    """Generate a dimensional threshold key like metric{label='value'}."""
    label = rng.choice(DIMENSION_LABELS)
    if rng.random() < 0.3:
        return f'{metric}{{{label}=~"temp.*"}}'
    else:
        val = rng.choice(["orders", "users", "payments", "inventory", "sessions", "logs"])
        return f'{metric}{{{label}="{val}"}}'


def _gen_receiver(rng: random.Random, tenant_id: str) -> dict:
    """Generate a routing receiver configuration.

    Every credential is a Secret reference (`{secret: {key: …}}`, the
    tenant's own Secret), never a literal: the generator refuses a literal
    under --validate (#1560, `credential_plaintext`), so a tree with one
    is not one a customer can run, and `measure_judgement_budget.py` stops
    before Alertmanager's loader on it (#3354).
    `test_a_synthetic_v2_tree_passes_the_generators_validate` holds the two
    together."""
    rtype = rng.choice(RECEIVER_TYPES)
    base: dict[str, Any] = {"type": rtype}
    if rtype == "webhook":
        base["url"] = f"https://hooks.example.com/{tenant_id}/alerts"
        base["send_resolved"] = rng.choice([True, False])
    elif rtype == "slack":
        base["api_url"] = {"secret": {"key": "slack-api-url"}}
        base["channel"] = f"#alerts-{tenant_id}"
        base["send_resolved"] = True
    elif rtype == "email":
        base["to"] = [f"alerts-{tenant_id}@example.com"]
        base["smarthost"] = "smtp.example.com:587"
        base["from"] = "alerting@example.com"
    elif rtype == "teams":
        base["webhook_url"] = {"secret": {"key": "teams-webhook-url"}}
        base["send_resolved"] = True
    elif rtype == "pagerduty":
        base["routing_key"] = {"secret": {"key": "pagerduty-routing-key"}}
        base["severity"] = "critical"
    return base


def _gen_routing(rng: random.Random, tenant_id: str) -> dict:
    """Generate routing configuration for a tenant."""
    routing: dict[str, Any] = {
        "receiver": _gen_receiver(rng, tenant_id),
        "group_by": rng.sample(["alertname", "severity", "pack", "namespace"], k=rng.randint(1, 3)),
        "group_wait": f"{rng.choice([30, 60, 120])}s",
        "group_interval": f"{rng.choice([1, 3, 5])}m",
        "repeat_interval": f"{rng.choice([1, 4, 12, 24])}h",
    }
    # 20% chance of override
    if rng.random() < 0.2:
        routing["overrides"] = [
            {
                "alertname": rng.choice(["HighMemoryUsage", "ReplicationLag", "SlowQueries"]),
                "receiver": _gen_receiver(rng, tenant_id),
            }
        ]
    return routing


def _gen_tenant_config(rng: random.Random, tenant_id: str, kind: str) -> dict:
    """Generate a single tenant's configuration."""
    config: dict[str, Any] = {}

    # _metadata
    config["_metadata"] = {
        "owner": rng.choice(OWNERS),
        "tier": rng.choice(TIERS),
        "environment": rng.choice(ENVIRONMENTS),
        "region": rng.choice(REGIONS),
        "domain": rng.choice(DOMAINS),
        "tags": rng.sample(["critical-path", "batch-job", "real-time", "legacy", "migration"], k=rng.randint(1, 3)),
    }
    # _expected_exporters (#4097): the exporter kind this tenant runs.
    config["_expected_exporters"] = [kind]

    # _routing_profile (30% chance)
    if rng.random() < 0.3:
        config["_routing_profile"] = rng.choice(ROUTING_PROFILES)

    # _routing (70% chance — some inherit from profile)
    if rng.random() < 0.7:
        config["_routing"] = _gen_routing(rng, tenant_id)

    # Thresholds — pick 2-5 metrics from the kind's pool
    metrics = METRIC_TEMPLATES.get(kind, METRIC_TEMPLATES["postgresql"])
    chosen_metrics = rng.sample(metrics, k=min(rng.randint(2, 5), len(metrics)))
    for m in chosen_metrics:
        # 80% scalar, 15% scheduled, 5% dimensional
        r = rng.random()
        if r < 0.80:
            config[m] = _gen_threshold_value(rng)
        elif r < 0.95:
            config[m] = _gen_scheduled_threshold(rng)
        else:
            config[_gen_dimensional_key(rng, m)] = _gen_threshold_value(rng)

    # Operational modes (sparse)
    if rng.random() < 0.05:
        config["_silent_mode"] = rng.choice(SILENT_MODE_TARGETS)
    if rng.random() < 0.03:
        config["_state_maintenance"] = {
            "target": "enable",
            "expires": "2026-12-31T00:00:00Z",
            "reason": "Scheduled maintenance window",
        }
    if rng.random() < 0.1:
        # enable/disable are the only values ResolveSeverityDedup (resolve.go) and
        # generate_alertmanager_routes.py act on — the old ["auto","manual","disable"]
        # list mirrored a bogus schema enum and made every generated fixture emit
        # values the exporter would WARN about and fall back to enable on.
        config["_severity_dedup"] = rng.choice(["enable", "disable"])

    return config


def _root_declarations() -> dict:
    """What the root `_defaults.yaml` declares for every tree (#3489): each
    threshold key a generated tenant can write in `optional_overrides:`, and
    each dimensional label it can use under `dimensions:` — so the exporter
    reads every key the generator writes. No value: values are
    --with-defaults' (`_gen_defaults_yaml`). Draws nothing from the RNG, so
    a seed gives the tenants it always gave."""
    metrics = [m for dbt in DB_TYPES for m in METRIC_TEMPLATES[dbt]]
    labels = DIMENSION_LABELS + [f"{label}_re" for label in DIMENSION_LABELS]
    return {"optional_overrides": metrics + EXTRA_THRESHOLD_KEYS,
            "dimensions": {m: list(labels) for m in metrics}}


def _routing_profiles_file() -> tuple[str, dict]:
    """`_routing_profiles.yaml`, defining every profile a tenant may name: a
    reference to one that is not there fails the generator's --validate.
    Draws nothing from the RNG, so every seed keeps its values."""
    return "_routing_profiles.yaml", {"routing_profiles": {
        name: {"receiver": {"type": "webhook", "url": f"https://webhook.example.com/{name}"},
               "group_wait": "30s", "repeat_interval": "4h"}
        for name in ROUTING_PROFILES}}


def _root_defaults_file(rng: random.Random, with_defaults: bool,
                        extra_defaults: dict[str, int | float] | None) -> dict:
    """The root `_defaults.yaml`: the platform `defaults:` block when
    --with-defaults is given (`_gen_defaults_yaml`, drawn from rng as it
    always was) or only the --extra-defaults keys otherwise, then the
    declarations every tree carries (`_root_declarations`)."""
    if with_defaults:
        out = _gen_defaults_yaml(rng, extra_defaults=extra_defaults)
    elif extra_defaults:
        out = _gen_defaults_yaml(rng, extra_defaults=extra_defaults, thresholds=False)
    else:
        out = {}
    out.update(_root_declarations())
    return out


def _gen_defaults_yaml(
    rng: random.Random,
    kinds: list[str] | None = None,
    extra_defaults: dict[str, int | float] | None = None,
    *,
    thresholds: bool = True,
) -> dict:
    """Generate a _defaults.yaml content.

    NOTE: the exporter's `_defaults.yaml` parser only accepts numeric
    (float64) values for the `defaults:` block — scheduled-threshold
    strings ("17838:critical") and "disable" sentinels are valid only
    in tenant override files. If those forms appear in defaults, the
    parser rejects the entire file with `cannot unmarshal !!str into
    float64`, which silently drops every default and breaks downstream
    tenant overrides that depend on key-presence-in-defaults validation
    (see the exporter's `config keys no row of this exporter reads` line).
    Always emit ints/floats here.

    `extra_defaults` (v2.8.0 Phase B Track A A6): caller-supplied
    additional numeric defaults that get merged into the block. Use case:
    bench harness orchestrator wants to register `bench_trigger=50` so
    bench-run-N tenants' overrides pass the unknown-key check. The flag
    replaces the inline-Python YAML rewrite that bench_e2e_run.sh
    previously did post-staging (which surfaced the cycle-3 bug). All
    values must be numeric (same contract as the rest of the block).

    `thresholds=False`: the block holds the `extra_defaults` only, nothing
    drawn from rng (the root file without --with-defaults).
    """
    defaults: dict[str, Any] = {"defaults": {}}
    all_kinds = (kinds or DB_TYPES) if thresholds else []
    for dbt in all_kinds:
        metrics = METRIC_TEMPLATES.get(dbt, [])
        for m in metrics[:3]:  # top 3 metrics per db type as defaults
            # Numeric-only — see docstring above for rationale.
            defaults["defaults"][m] = rng.randint(50, 100000)
    if extra_defaults:
        for k, v in extra_defaults.items():
            # ⛔ The SHAPE check, and it is separate from the numeric one below
            # on purpose: a `<base>_critical` or dimensional `key{…}` name with a
            # perfectly numeric value is the failure this refuses. Under
            # `defaults:` the resolver never looks at `<base>_critical`
            # (`resolveCriticalRows` keys off `defaults[<base>]`), and a
            # dimensional key is served only once `dimensions:` declares its
            # labels (#2031 / #3475), which this tool does not write — so either
            # key is not served and NOTHING says so here: no parse error, no
            # series. #1218 is that
            # failure in a customer-facing producer; #1412 is this path, which
            # copies caller-supplied names straight through and was invisible to
            # the reachability gate that exists to catch it.
            if not is_flat_key(k):
                raise ValueError(
                    f"--extra-defaults key {k!r} cannot live under `defaults:`: "
                    f"a `_critical` suffix is inert there (the resolver reads "
                    f"the critical tier from tenant overrides keyed on "
                    f"`defaults[<base>]`), and a `key{{label=…}}` key is served "
                    f"only when the root `dimensions:` declares its labels, "
                    f"which this tool writes for its own metric templates "
                    f"only — either way the intended row is not served. "
                    f"Put the base key in `defaults:` and the tier in a "
                    f"`<tenant>.yaml` override. (#1218 / #1412 / #3478)"
                )
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                raise ValueError(
                    f"--extra-defaults value {k}={v!r} is not numeric; "
                    f"_defaults.yaml parser rejects non-numeric values "
                    f"(cycle-6 RCA, archive §S#37d)"
                )
            defaults["defaults"][k] = v
    return defaults


# The output flag, named in every write error under it. `main` passes
# `None` instead when `-o/--output` was not given (#1789): the fallback
# path is derived in-repo, and naming a flag the operator never typed
# sends them to the wrong place.
OUTPUT_FLAG = "-o/--output"


def generate_flat(
    count: int,
    output_dir: Path,
    with_defaults: bool,
    seed: int,
    extra_defaults: dict[str, int | float] | None = None,
    flag: str | None = OUTPUT_FLAG,
) -> None:
    """Generate a flat conf.d/ layout. `extra_defaults` is appended to
    the root `_defaults.yaml` only (not cascaded; see _gen_defaults_yaml
    docstring)."""
    rng = _seed_rng(seed)
    ensure_dir(output_dir, flag=flag)  # #3982: the directory entry

    files: list[tuple[str, dict]] = [
        ("_defaults.yaml", _root_defaults_file(rng, with_defaults, extra_defaults)),
        _routing_profiles_file()]

    for i in range(count):
        kind = DB_TYPES[i % len(DB_TYPES)]
        domain = DOMAINS[i % len(DOMAINS)]
        tid = f"{domain}-{kind}-{i:04d}"
        tenant_config = {"tenants": {tid: _gen_tenant_config(rng, tid, kind)}}
        files.append((f"{tid}.yaml", tenant_config))

    _confirm_and_write(output_dir, files)
    print(f"✅ Generated {count} tenant files (flat) in {output_dir}")


def generate_hierarchical(
    count: int,
    output_dir: Path,
    with_defaults: bool,
    seed: int,
    extra_defaults: dict[str, int | float] | None = None,
    flag: str | None = OUTPUT_FLAG,
) -> None:
    """Generate a hierarchical conf.d/ layout: domain/region/env/tenant.yaml.

    `extra_defaults` (if given) lands on the ROOT `_defaults.yaml` only so
    every tenant inherits the key without having to repeat it at each
    cascading level. Use case: bench harness `bench_trigger` registration.
    """
    rng = _seed_rng(seed)
    ensure_dir(output_dir, flag=flag)  # #3982: the directory entry

    # Distribute tenants across domain/region/env
    slots: list[tuple[str, str, str]] = []
    for d in DOMAINS:
        for r in REGIONS:
            for e in ENVIRONMENTS:
                slots.append((d, r, e))

    tenants_per_slot = max(1, count // len(slots))
    remainder = count - tenants_per_slot * len(slots)

    idx = 0
    files: list[tuple[str, dict]] = []
    domain_kinds: dict[str, list[str]] = {}
    for slot_i, (domain, region, env) in enumerate(slots):
        if idx >= count:
            break
        n = tenants_per_slot + (1 if slot_i < remainder else 0)

        for j in range(n):
            if idx >= count:
                break
            kind = DB_TYPES[idx % len(DB_TYPES)]
            tid = f"{domain}-{kind}-{idx:04d}"
            tenant_config = {"tenants": {tid: _gen_tenant_config(rng, tid, kind)}}
            # Override metadata to match directory
            tenant_config["tenants"][tid]["_metadata"]["domain"] = domain
            tenant_config["tenants"][tid]["_metadata"]["region"] = region
            tenant_config["tenants"][tid]["_metadata"]["environment"] = env
            files.append((f"{domain}/{region}/{env}/{tid}.yaml", tenant_config))
            domain_kinds.setdefault(domain, []).append(kind)
            idx += 1

    # The root declarations always; the platform values (root and domain
    # levels) with --with-defaults.
    files.append(("_defaults.yaml", _root_defaults_file(rng, with_defaults, extra_defaults)))
    files.append(_routing_profiles_file())
    if with_defaults:
        files.extend(_domain_defaults(rng, domain_kinds))

    _confirm_and_write(output_dir, files)
    print(f"✅ Generated {idx} tenant files (hierarchical) in {output_dir}")
    print(f"   Structure: {len(DOMAINS)} domains × {len(REGIONS)} regions × {len(ENVIRONMENTS)} envs")


def _zipfian_sizes(count: int, alpha: float, max_size: int, rng: random.Random) -> list[int]:
    """Sample `count` integers from a discrete Zipf-like distribution.

    Returns a list of "tenant size multipliers" in the range [1, max_size]
    drawn so that low values dominate (most tenants are small) and high
    values are rare (few tenants are large). `alpha` controls skew; higher
    alpha = sharper drop-off. Synthetic-v2 uses alpha=1.5 by design choice:
    close to real ops distribution where
    a small fraction of tenants accumulate disproportionate threshold
    overrides while the long tail is near-default.

    Implementation note: uses the inverse-CDF method on a normalized
    discrete distribution rather than `random.zipfian` (3.12+) so this
    keeps working on older Python in CI. We cap by max_size to bound
    test fixture YAML size — true Zipf has unbounded support.
    """
    weights = [1.0 / ((i + 1) ** alpha) for i in range(max_size)]
    total = sum(weights)
    cdf = []
    running = 0.0
    for w in weights:
        running += w / total
        cdf.append(running)
    out = []
    for _ in range(count):
        u = rng.random()
        # bisect-style: find smallest index with cdf >= u
        for size_idx, threshold in enumerate(cdf):
            if u <= threshold:
                out.append(size_idx + 1)
                break
        else:
            out.append(max_size)
    return out


def _power_law_depths(count: int, alpha: float, max_depth: int, rng: random.Random) -> list[int]:
    """Sample `count` integers in [0, max_depth] from a power-law tail.

    Returns _metadata block depth multipliers — most tenants get 0
    (flat metadata), a long tail get nested overlays. Distinct from
    Zipf because here the mass is concentrated at 0; only rare tenants
    deserve depth >= 1. `alpha` higher = more flat tenants. Synthetic-v2
    uses alpha=2.0 by default (long tail).
    """
    out = []
    for _ in range(count):
        # Sample depth from power-law: P(d) ∝ 1 / (d+1)^alpha for d in [0, max_depth].
        # Inverse-CDF closed form is messy; just sample-reject from CDF table.
        weights = [1.0 / ((d + 1) ** alpha) for d in range(max_depth + 1)]
        total = sum(weights)
        u = rng.random()
        running = 0.0
        for d, w in enumerate(weights):
            running += w / total
            if u <= running:
                out.append(d)
                break
        else:
            out.append(max_depth)
    return out


def generate_synthetic_v2(
    count: int,
    output_dir: Path,
    with_defaults: bool,
    seed: int,
    extra_defaults: dict[str, int | float] | None = None,
    flag: str | None = OUTPUT_FLAG,
) -> None:
    """Generate a synthetic-v2 hierarchical fixture with skewed distributions.

    Layered on top of `generate_hierarchical` (same domain/region/env tree)
    but with two realistic-ops skews:

      1. Zipfian tenant size — most tenants override 1-2 thresholds; a
         small fraction (~5-10%) override 5-10. Implementation: sample
         a "size multiplier" in [1, 6] via Zipf alpha=1.5 and replicate
         the threshold dict that many times (up to the available metric
         template count) to vary YAML body size.
      2. Power-law _metadata overlay depth — sampled in [0, 3] via
         power-law alpha=2.0, and its draws are still made, but nothing
         is written for it any more (#3591): the nested `_overlay_l<N>`
         blocks were `_metadata` fields TenantMetadata does not know, which
         the exporter drops and the shared key verdict refuses
         (value_unread). Keeping the draws keeps every other value a seed
         gives as it was, so a bench baseline stays comparable.

    Why these specific distributions: they push the inheritance graph
    + merged_hash compute through a non-uniform input that better
    surfaces tail-latency in the e2e harness measurement. Uniform
    fixtures (synthetic-v1, PR #59) hide variance because every tenant
    looks alike.
    """
    rng = _seed_rng(seed)
    ensure_dir(output_dir, flag=flag)  # #3982: the directory entry

    slots: list[tuple[str, str, str]] = []
    for d in DOMAINS:
        for r in REGIONS:
            for e in ENVIRONMENTS:
                slots.append((d, r, e))

    tenants_per_slot = max(1, count // len(slots))
    remainder = count - tenants_per_slot * len(slots)

    # Sample skew distributions up-front for the full tenant set.
    sizes = _zipfian_sizes(count, alpha=1.5, max_size=6, rng=rng)
    depths = _power_law_depths(count, alpha=2.0, max_depth=3, rng=rng)

    idx = 0
    files: list[tuple[str, dict]] = []
    domain_kinds: dict[str, list[str]] = {}
    for slot_i, (domain, region, env) in enumerate(slots):
        if idx >= count:
            break
        n = tenants_per_slot + (1 if slot_i < remainder else 0)

        for j in range(n):
            if idx >= count:
                break
            kind = DB_TYPES[idx % len(DB_TYPES)]
            tid = f"{domain}-{kind}-{idx:04d}"
            tenant_config = {"tenants": {tid: _gen_tenant_config(rng, tid, kind)}}
            tenant_config["tenants"][tid]["_metadata"]["domain"] = domain
            tenant_config["tenants"][tid]["_metadata"]["region"] = region
            tenant_config["tenants"][tid]["_metadata"]["environment"] = env

            # Zipfian: replicate threshold dict to grow YAML body.
            # _gen_tenant_config produces a base set of threshold keys; we
            # add `extra_threshold_NN` keys (declared at the root) to reach
            # the desired multiplier.
            size_mult = sizes[idx]
            for extra_i in range(size_mult - 1):
                extra_key = EXTRA_THRESHOLD_KEYS[extra_i]
                tenant_config["tenants"][tid][extra_key] = _gen_threshold_value(rng)

            # Power-law overlay depth: the draws the nested `_overlay_l<N>`
            # blocks took, made and discarded (#3591; see the docstring), so
            # the values drawn after them are what a seed always gave.
            for _ in range(depths[idx]):
                rng.choice(["business-hours", "off-hours", "24x7"])
                rng.choice(TIERS)

            files.append((f"{domain}/{region}/{env}/{tid}.yaml", tenant_config))
            domain_kinds.setdefault(domain, []).append(kind)
            idx += 1

    files.append(("_defaults.yaml", _root_defaults_file(rng, with_defaults, extra_defaults)))
    files.append(_routing_profiles_file())
    if with_defaults:
        files.extend(_domain_defaults(rng, domain_kinds))

    _confirm_and_write(output_dir, files)
    print(f"✅ Generated {idx} tenant files (synthetic-v2) in {output_dir}")
    print(f"   Skew: Zipf alpha=1.5 (sizes 1-6), power-law alpha=2.0 (overlay depths 0-3, drawn but not written)")
    print(f"   Distribution: sizes p50={sorted(sizes)[len(sizes)//2]} p99={sorted(sizes)[int(len(sizes)*0.99)] if len(sizes)>1 else sizes[0]}; depths p50={sorted(depths)[len(depths)//2]} p99={sorted(depths)[int(len(depths)*0.99)] if len(depths)>1 else depths[0]}")


def _domain_defaults(rng: random.Random,
                     domain_kinds: dict[str, list[str]]) -> list[tuple[str, dict]]:
    """The `<domain>/_defaults.yaml` of every domain that holds a tenant, in
    `DOMAINS` order (the order the RNG is drawn in).

    A domain's db types are taken in `DB_TYPES` order — the root
    `_defaults.yaml`'s order. They were `list(set(...))`, whose order follows
    the per-process string hash: the same seed gave different keys and values
    from one run to the next."""
    out = []
    for domain in DOMAINS:
        if domain in domain_kinds:
            present = set(domain_kinds[domain])
            kinds_in_domain = [d for d in DB_TYPES if d in present]
            out.append((f"{domain}/_defaults.yaml",
                        _gen_defaults_yaml(rng, kinds_in_domain)))
    return out


def _confirm_and_write(output_dir: Path, files: list[tuple[str, dict]]) -> None:
    """Write every ``(root-relative path, data)`` of one run under
    *output_dir* through ONE `da-guard write` batch (ADR-203 §2: only Go
    writes conf.d; #3206 step 10c-2): the data goes as typed values
    (`_lib_confedit.data_value`, key order as generated), Go writes the
    text, judges the whole tree once — every file read back by
    `parse-tree` at its path, a reader reading it, holding exactly *data* —
    and writes all of them or none. A refusal, a value with no type the
    contract carries (``inf``), da-guard's caller error or no usable
    da-guard ends the run with rc 2 (EXIT_CALLER_ERROR) and no file
    written; a write that stopped part-way is rc 2 naming the files left
    in place.

    The refusal, caller-error and part-way messages are
    `_lib_confedit.write_all_or_exit`'s, shared with every conf.d writer."""
    import _lib_confedit  # noqa: PLC0415
    batch = []
    for rel, data in files:
        try:
            batch.append((rel, _lib_confedit.data_value(data)))
        except ValueError as exc:
            _die(f"{rel}: {exc} — nothing was written")
    _lib_confedit.write_all_or_exit(
        output_dir, [_lib_confedit.create_entry(rel, content) for rel, content in batch],
        tool="generate_tenant_fixture")


def _die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(EXIT_CALLER_ERROR)


@exit_on_output_write_error
def main() -> None:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Generate synthetic tenant fixtures for benchmark & integration testing.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--count", "-n", type=int, required=True,
        help="Number of tenants to generate (common: 100, 500, 1000, 2000)",
    )
    parser.add_argument(
        "--layout", "-l", choices=["flat", "hierarchical", "synthetic-v2"], default="flat",
        help="Directory layout mode (default: flat). 'synthetic-v2' is hierarchical layout with Zipf+power-law skews (the default e2e-bench fixture).",
    )
    parser.add_argument(
        "--output", "-o", type=output_dir_type(), default=None,  # #3982: `-` names no dir
        help="Output directory (default: tests/fixtures/synthetic-<count>-<layout>/conf.d)",
    )
    parser.add_argument(
        "--with-defaults", action="store_true",
        help="Add platform-wide threshold default values: a `defaults:` block in the root "
             "_defaults.yaml (always written, declaring every generated key) and, in the "
             "hierarchical layouts, a _defaults.yaml per domain",
    )
    parser.add_argument(
        "--seed", type=int, default=42,
        help="Random seed for reproducible output (default: 42)",
    )
    parser.add_argument(
        "--extra-defaults",
        action="append",
        default=[],
        metavar="KEY=NUMERIC",
        help=(
            "Append a numeric default to the root _defaults.yaml's `defaults:` "
            "(with or without --with-defaults). "
            "Repeat for multiple keys (e.g. --extra-defaults bench_trigger=50). "
            "v2.8.0 Phase B Track A A6: replaces the inline-YAML rewrite "
            "that bench_e2e_run.sh did post-staging (cycle-3 RCA). A value "
            "must be a number the exporter reads as a threshold (finite, "
            "decimal, at most 20 digits; so not 1_000, 0x1F, nan or inf) "
            "AND one this tool can write: the file spells a number in plain "
            "decimal, or as 1.0e+22 when plain decimal would have more than "
            "20 digits. 1e3 is written 1000.0, 1e22 1.0e+22, 1e-25 1.0e-25 "
            "and 99999999999999999999 1.0e+20 (the float64 it is to the "
            "exporter); a value refused is exit 2."
        ),
    )
    args = parser.parse_args()

    extra_defaults: dict[str, int | float] = {}
    for spec in args.extra_defaults:
        if "=" not in spec:
            parser.error(f"--extra-defaults expects KEY=NUMERIC, got {spec!r}")
        key, raw = spec.split("=", 1)
        key = key.strip()
        # Trimmed as the exporter trims a threshold (#3457): str.strip() also
        # takes U+001C to U+001F, which the exporter keeps.
        raw = threshold_trim(raw)
        if not key:
            parser.error(f"--extra-defaults key is empty in {spec!r}")
        # The exporter's own grammar of a threshold number (#3457): int() and
        # float() also read `1_000`, `nan` and `inf`, which the exporter
        # does not serve as a default.
        number = threshold_number(raw)
        if number is None:
            parser.error(
                f"--extra-defaults {spec!r}: value must be a finite decimal number of at "
                f"most 20 digits, with an optional exponent (the exporter serves nothing "
                f"else as a default — cycle-6 RCA)"
            )
        # An integer stays an int (the identity the _defaults parser most
        # often expects); `1.5`, `1e3` and the like are floats.
        value = int(raw) if raw.lstrip("+-").isdecimal() and raw.isascii() else number
        # An int past the edit contract's 18 characters is written as the
        # float it is to the exporter (number_value's rule), so it is stored
        # as that float: the file is generated with data_value, which would
        # refuse the int (#3866).
        if isinstance(value, int) and not _is_edit_int(value):
            value = float(value)
        # What the writer will spell it as must be a threshold number too: the
        # edit contract writes plain decimal or, past 20 digits, 1.0e+22 (#3866).
        try:
            written = _written_number_text(value)
        except ValueError as e:
            parser.error(f"--extra-defaults {spec!r}: {e}")
        if not is_threshold_number_text(written):
            parser.error(
                f"--extra-defaults {spec!r}: {raw} would be written to _defaults.yaml as "
                f"{written}, which is not a threshold number (at most 20 digits), so the "
                f"exporter would serve no default for {key}"
            )
        extra_defaults[key] = value

    if args.output:
        output_dir = Path(args.output)
        out_flag: str | None = OUTPUT_FLAG
    else:
        repo_root = Path(__file__).resolve().parent.parent.parent.parent
        output_dir = repo_root / "tests" / "fixtures" / f"synthetic-{args.count}-{args.layout}" / "conf.d"
        # Derived in-repo, not operator argv — there is no flag to send them to.
        out_flag = None

    # #1789: the "already populated?" pre-check is wrapped TOO, even though it
    # only READS. It runs before every write site, so it is where an
    # `-o/--output` naming an existing FILE actually dies — `iterdir()` on a
    # regular file raises NotADirectoryError, which reached the operator as a
    # traceback at rc=1 while every wrapped write site below sat unreached
    # (measured). The verb says what the block does: nothing is being written
    # here yet.
    with output_write(output_dir, flag=out_flag, action="inspect"):
        already_populated = output_dir.exists() and any(output_dir.iterdir())
    if already_populated:
        print(f"⚠️  Output directory {output_dir} already exists and is not empty.")
        print(f"   Use a different --output or remove it first.")
        sys.exit(EXIT_CALLER_ERROR)

    # `_gen_defaults_yaml` raises ValueError on an `--extra-defaults` key or
    # value that cannot live under `defaults:`; since #3489 every layout writes
    # the root `_defaults.yaml`, so every run can reach it — a caller error
    # (exit 2), not a traceback.
    try:
        if args.layout == "flat":
            generate_flat(
                args.count, output_dir, args.with_defaults, args.seed,
                extra_defaults=extra_defaults or None, flag=out_flag,
            )
        elif args.layout == "synthetic-v2":
            generate_synthetic_v2(
                args.count, output_dir, args.with_defaults, args.seed,
                extra_defaults=extra_defaults or None, flag=out_flag,
            )
        else:
            generate_hierarchical(
                args.count, output_dir, args.with_defaults, args.seed,
                extra_defaults=extra_defaults or None, flag=out_flag,
            )
    except ValueError as exc:
        _die(f"--extra-defaults: {exc}")

    # Summary stats
    file_count = sum(1 for _ in output_dir.rglob("*.yaml"))
    total_size = sum(f.stat().st_size for f in output_dir.rglob("*.yaml"))
    print(f"   Files: {file_count} YAML")
    print(f"   Size:  {total_size / 1024:.1f} KB")


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
