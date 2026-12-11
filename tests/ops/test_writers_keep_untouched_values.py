#!/usr/bin/env python3
"""A tool that rewrites a conf.d file leaves the values it did not touch
as the exporter read them (#2220).

`deprecate_rule --execute` (Step 1 `_defaults.yaml` carriers, Step 2 tenant
files) and `patch_config` (the tenant's file of a local conf.d) delete or
set ONE key of a file. Through `safe_load` + `safe_dump` every other unquoted
value was retyped on the way: `010` → `8`, `12:30` → `750`, `0x1F` → `31`,
`yes` → `true`, `2099-01-01T00:00:00Z` → `2099-01-01 00:00:00+00:00` — and
the exporter's value moved with it (10 → 8, 12 → 750, a maintenance window
closed). Since #3206 both send only the change to `da-guard write`, which
edits the yaml.v3 node tree; the PyYAML rewrite layer that #2220 first fixed
this in is deleted (ADR-036 step 11), and with it this file's tests of that
layer — what stays pins the tools.

⛔ The oracle is the exporter, not a Python reader: `da-guard served-values`
(what /metrics serves) before and after the write must be the same except
for the one key the tool was asked to change. Typed fields
(`defaults` float64, `max_metrics_per_tenant` int, `min_events` strictInt,
`_routing` bools) are in the tree because the obvious other fix — keep every
scalar as a string — would quote them, and the exporter then refuses the
whole file (`parse_failed`, which `load_served_values` raises on).

No `go` → skip with the reason; `VIBE_REQUIRE_GO=1` (CI's python-tests-run)
makes a missing `go` a failure instead.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import _lib_tenant_values as tv
import deprecate_rule
import patch_config as pc
from _go_build import go_build_argv  # #3425: 建置旗標的單一來源，與出貨同形
import _lib_parse_cache
from _go_refusal import assert_refused, go_refused  # noqa: E402  (#3206)

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "components" / "threshold-exporter" / "app"
DEPRECATE = Path(deprecate_rule.__file__).resolve()
AT = "2026-09-28T12:00:00Z"
_HAS_GO = shutil.which("go") is not None
_REQUIRE_GO = os.environ.get("VIBE_REQUIRE_GO") == "1"
needs_go = pytest.mark.skipif(
    not _HAS_GO, reason="go not on PATH: cannot build da-guard, the oracle "
    "these tests compare against (set up Go, or VIBE_REQUIRE_GO=1 to fail "
    "instead)")

# ── the tree ─────────────────────────────────────────────────────────────
#
# One tenant per file, so patch_config rewrites one file per tenant. Every tenant carries `mysql_slave_lag`, so
# deprecate_rule's Step 2 rewrites every file.

_DEFAULTS = """\
# platform carrier
defaults:
  mysql_connections: 80
  mysql_slave_lag: 30
  mysql_threads_running: 010
  container_cpu: 80.5
max_metrics_per_tenant: 500
_routing_defaults:
  receiver:
    type: email
    to: [dba@example.com]
    send_resolved: true
  group_wait: 30s
"""

_TENANT_BODIES = {
    # tenant id (as the exporter reads it) → (key as written, body lines)
    "t-oct": ("t-oct", "    mysql_connections: 010\n"),
    "t-clock": ("t-clock", "    mysql_connections: 12:30\n"),
    "t-hex": ("t-hex", "    mysql_connections: 0x1F\n"),
    "t-yes": ("t-yes", "    mysql_connections: 70\n    _severity_dedup: yes\n"),
    "t-quoted": ("t-quoted", "    mysql_connections: '010'\n"),
    "t-typed": ("t-typed", """\
    mysql_connections: 70
    _state_maintenance:
      target: enable
      expires: 2099-01-01T00:00:00Z
      reason: plain-timestamp
    _metadata:
      owner: team-a
      tier: 1
    _routing:
      receiver:
        type: webhook
        url: https://t.example.com/hook
        send_resolved: false
      group_wait: 30s
    _custom_alerts:
      - recipe: slo_burn_rate
        name: avail
        metric: err_total
        denominator_metric: req_total
        objective: "99.9"
        min_events: 20
"""),
    "010": ("010", "    mysql_connections: 60\n"),
}

# Source text that must survive every rewrite (file → lines).
_KEPT_LINES = {
    "t-oct": ["mysql_connections: 010"],
    "t-clock": ["mysql_connections: 12:30"],
    "t-hex": ["mysql_connections: 0x1F"],
    "t-yes": ["_severity_dedup: yes"],
    "t-quoted": ["mysql_connections: '010'"],
    "t-typed": ["expires: 2099-01-01T00:00:00Z", "tier: 1", "min_events: 20",
                "send_resolved: false"],
    "010": ["  010:"],
}


def _tenant_text(tid: str) -> str:
    key, body = _TENANT_BODIES[tid]
    return f"tenants:\n  {key}:\n{body}    mysql_slave_lag: 20\n"


def _multi_file() -> dict[str, str]:
    files = {"_defaults.yaml": _DEFAULTS}
    files.update({f"{tid}.yaml": _tenant_text(tid) for tid in _TENANT_BODIES})
    return files


def _write_tree(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return root


def _read_tree(root: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(root.iterdir())}


# ── the oracle ───────────────────────────────────────────────────────────

def test_go_present_when_required():
    """Fail-closed: in a job that requires go, a missing go would silently
    skip every exporter-oracle test below."""
    if _REQUIRE_GO:
        assert _HAS_GO, "VIBE_REQUIRE_GO=1 but `go` is not on PATH"


@pytest.fixture(scope="module")
def da_guard(tmp_path_factory):
    out = tmp_path_factory.mktemp("da-guard") / "da-guard"
    env = dict(os.environ)
    env.setdefault("GOTOOLCHAIN", "auto")
    subprocess.run(go_build_argv(APP, "./cmd/da-guard", out), env=env, check=True,
                   timeout=600)
    return str(out)


def _served(conf_d: Path, da_guard: str) -> dict:
    """{tenant: (values, severities, unserved, dropped)} as /metrics serves
    it. A file the exporter cannot decode raises (`parse_failed`)."""
    got = tv.load_served_values(conf_d, at=AT, binary=da_guard)
    return {t: (v.values, v.severities, v.unserved, v.dropped)
            for t, v in got.items()}


_SECTIONS = ("values", "severities", "unserved", "dropped")


def _changes(expected: dict, got: dict) -> list[str]:
    """Every `tenant.section.key: expected -> got` that differs (readable red)."""
    out = []
    for t in sorted(set(expected) | set(got)):
        if t not in got or t not in expected:
            out.append(f"{t}: {'missing after' if t not in got else 'new'}")
            continue
        for name, a, b in zip(_SECTIONS, expected[t], got[t]):
            for k in sorted(set(a) | set(b)):
                if a.get(k) != b.get(k):
                    out.append(f"{t}.{name}.{k}: {a.get(k)!r} -> {b.get(k)!r}")
    return out


def _minus(served: dict, key: str, tenants=None) -> dict:
    """`served` with `key` gone from every section of `tenants` (all: None)."""
    out = {}
    for t, sections in served.items():
        if tenants is None or t in tenants:
            sections = tuple({k: v for k, v in s.items() if k != key}
                             for s in sections)
        out[t] = sections
    return out


# ── deprecate_rule --execute ─────────────────────────────────────────────

@needs_go
def test_deprecate_rule_changes_only_the_deprecated_key(tmp_path, da_guard):
    d = _write_tree(tmp_path / "conf.d", _multi_file())
    before = _served(d, da_guard)
    p = subprocess.run([sys.executable, str(DEPRECATE), "mysql_slave_lag",
                        "--config-dir", str(d), "--execute"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    after_text = _read_tree(d)
    # Every file was rewritten (the precondition of this test meaning anything).
    assert all("mysql_slave_lag" not in t for t in after_text.values()), after_text
    assert _changes(_minus(before, "mysql_slave_lag"), _served(d, da_guard)) == []
    for tid, lines in _KEPT_LINES.items():
        for line in lines:
            assert line in after_text[f"{tid}.yaml"], (tid, after_text[f"{tid}.yaml"])
    for line in ("mysql_threads_running: 010", "container_cpu: 80.5",
                 "max_metrics_per_tenant: 500", "send_resolved: true"):
        assert line in after_text["_defaults.yaml"], after_text["_defaults.yaml"]


# ── patch_config (a local conf.d since #4477) ────────────────────────────

def _patched(tmp_path: Path, files: dict[str, str], tid: str, key: str,
             value: str) -> dict[str, str]:
    """*files* as a conf.d under *tmp_path*, *tid*'s *key* patched to
    *value* by patch-config in place: every file's text after."""
    root = _write_tree(tmp_path / "patched", files)
    doc = pc.patch(str(root), tid, key, value, dry_run=False)
    assert doc["written"], doc
    return {name: (root / name).read_text(encoding="utf-8") for name in files}


@needs_go
@pytest.mark.parametrize("tid", sorted(_TENANT_BODIES))
def test_patch_config_changes_only_the_patched_key(tmp_path, da_guard, da_guard_env, tid):
    files = _multi_file()
    key = "mysql_threads_running"
    before = _served(_write_tree(tmp_path / "before", files), da_guard)
    written = _patched(tmp_path, files, tid, key, "50")
    after = _served(_write_tree(tmp_path / "after", written), da_guard)
    assert _changes(_minus(before, key, {tid}),
                    _minus(after, key, {tid})) == []
    assert after[tid][0][key] == 50.0
    # The rewritten file: what was not patched is written as it was read; the
    # new value is a canonical decimal, so da-guard write writes it as a number
    # (#3206; it was `'50'`, a quoted string, while PyYAML wrote the text).
    rewritten = f"{tid}.yaml"
    for line in _KEPT_LINES[tid]:
        assert line in written[rewritten], written[rewritten]
    assert f"{key}: 50\n" in written[rewritten], written[rewritten]


# ── a file the non-rewrite read refuses is not rewritten either ──────────
#
# `=` resolves to `!!value` and `<<` (as a value) to `!!merge`; SafeConstructor
# has no constructor for either, so deprecate_rule's scan names the file
# unreadable (rc 1) and patch_config's pre-#2220 reader refused it (rc 2). The
# rewrite read must agree — before the #2220 review it read them as RawPlain
# and deprecate_rule deleted the key and rewrote a file its own scan had
# called unreadable. Expected rc / "untouched" are what main (7b992d8b) does.

_UNREADABLE = ["=", "<<"]


def _unreadable_tenant(bad: str) -> str:
    return (f"tenants:\n  t1:\n    mysql_slave_lag: 20\n"
            f"    _metadata: {{owner: {bad}}}\n")


@pytest.mark.parametrize("where", ["tenant", "defaults"])
@pytest.mark.parametrize("bad", _UNREADABLE)
def test_deprecate_rule_does_not_rewrite_a_file_its_scan_cannot_read(
        tmp_path, bad, where):
    files = {"_defaults.yaml": "defaults:\n  mysql_slave_lag: 30\n",
             "t.yaml": _unreadable_tenant(bad)}
    if where == "defaults":
        files["_defaults.yaml"] += f"_metadata: {{owner: {bad}}}\n"
    d = _write_tree(tmp_path / "conf.d", files)
    target = "t.yaml" if where == "tenant" else "_defaults.yaml"
    p = subprocess.run([sys.executable, str(DEPRECATE), "mysql_slave_lag",
                        "--config-dir", str(d), "--execute"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    # ADR-036 §2 (#2906): the scan is parse-tree's. yaml.v3 reads `=` as a
    # string, and the rewrite is da-guard write's (#3206): the key goes, the
    # `=` stays as written (rc 0; it was rc 1 while PyYAML, which cannot
    # construct `=`, produced the text). A plain `<<` value is outside
    # parse-tree's closed list, so the tree is one the exporter cannot
    # serve: the shared conf.d refusal, nothing written.
    if bad == "=":
        assert go_refused(d) == [], files
        assert p.returncode == 0, p.stdout + p.stderr
        text = (d / target).read_text(encoding="utf-8")
        assert "mysql_slave_lag" not in text and "_metadata: {owner: =}" in text, text
        return
    assert_refused(p.returncode, p.stderr, [target])
    assert "(tag_not_allowed: " in p.stderr, p.stderr
    assert (d / target).read_text(encoding="utf-8") == files[target]


@pytest.mark.parametrize("bad", _UNREADABLE)
def test_patch_config_refuses_a_file_its_reader_cannot_read(tmp_path, bad):
    """Run as its own process (the CLI), so that no process-global import
    in this worker can mask the refusal (a `!!value` constructor once
    registered on the global `yaml.SafeLoader`, #2335)."""
    root = _write_tree(tmp_path / "conf.d", {"_defaults.yaml": "defaults:\n  m: 1\n",
                                             "t.yaml": _unreadable_tenant(bad)})
    before = (root / "t.yaml").read_text(encoding="utf-8")
    p = subprocess.run([sys.executable, str(Path(pc.__file__).resolve()), "--config-dir",
                        str(root), "t1", "mysql_slave_lag", "5"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=60)
    # ADR-036 §2 (#2906): the read is parse-tree's. yaml.v3 reads `=` as a
    # string, and the rewrite is da-guard write's (#3206), so the key is
    # patched (it was refused while PyYAML, which cannot construct `=`,
    # produced the text). A plain `<<` value is outside parse-tree's closed
    # list (tag_not_allowed): the tree is refused, nothing written.
    if bad == "=":
        assert p.returncode == 0, p.stdout + p.stderr
        assert "mysql_slave_lag: 5" in (root / "t.yaml").read_text(encoding="utf-8")
        return
    assert p.returncode == 2 and "tag_not_allowed" in p.stderr, p.stdout + p.stderr
    assert (root / "t.yaml").read_text(encoding="utf-8") == before


def test_patch_config_writes_a_typed_severity_value_as_a_string(tmp_path, da_guard_env):
    """`70:critical` typed on the CLI is not canonical decimal: it goes to
    da-guard write as a string and is written double-quoted (#3206; PyYAML
    wrote it plain), and reads back as that same string — typed again, it
    is a no-op."""
    written = _patched(tmp_path, _multi_file(), "t-clock", "mysql_connections", "70:critical")
    assert 'mysql_connections: "70:critical"\n' in written["t-clock.yaml"]
    assert "mysql_slave_lag: 20\n" in written["t-clock.yaml"]
    again = pc.patch(str(tmp_path / "patched"), "t-clock", "mysql_connections",
                     "70:critical", dry_run=False)
    assert (again["changed"], again["status"]) == (False, "no-op"), again


def test_deprecate_rule_still_names_a_scalar_defaults_by_its_yaml_type(tmp_path):
    """The refusal names the type yaml.v3 gives it (`!!int`, from parse-tree,
    ADR-036 §2), not `RawPlain`. A scalar `defaults:` is servable only in a
    subtree carrier, so this is the `--subtree` reading: the subtree's
    reader cut from the root's index (#3206)."""
    (tmp_path / "_defaults.yaml").write_text("defaults:\n  cpu: 1\n", encoding="utf-8")
    (tmp_path / "team").mkdir()
    (tmp_path / "team" / "_defaults.yaml").write_text("defaults: 5\n", encoding="utf-8")
    with _lib_parse_cache.session():
        _lib_parse_cache.subtree_reader(tmp_path / "team", tmp_path)
        [(_p, ok, msg, _r)] = deprecate_rule.remove_from_all_defaults(
            "mysql_slave_lag", str(tmp_path / "team"))
    assert not ok and "（!!int）" in msg, msg
