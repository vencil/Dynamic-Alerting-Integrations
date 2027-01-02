"""check_exporter_capture.py — a pack's raw selectors against real /metrics scrapes (#3833).

Pinned contracts
----------------
1. STATIC: every registry pack is in exactly one of `exporters:`, `queries:`,
   COVERED_ELSEWHERE, UNVERIFIED. A pack in none fails (a new pack cannot be
   added unchecked and unlisted); a pack that is checked AND listed fails (the
   ledger only shrinks); a row for a pack the registry does not have fails.
   kubernetes, oracle and db2 are covered by a stated rule, not by omission.
2. A selector is served when Prometheus' own matcher selects a captured
   series (da-read): the family name alone is not enough — a matcher that
   matches nothing is a finding, and it says which of the three it is (family
   in no capture / label on no series / no series matches) and where the
   family was seen.
3. `A or B` is served by either side; the side nothing serves must be under
   `unchecked_alternatives`, and a stale entry there fails.
4. Every capture serves a presence selector.
5. The captures given are exactly the ones the registry entry asks for, and a
   file that is not a scrape is exit 2, not a finding.
6. The committed pack against a scrape of the pinned exporter
   (tests/lint/fixtures/exporter_capture/, taken from postgres_exporter
   v0.21.1 on PostgreSQL 16.15 — see its README) has no finding; without the
   registry's flag, or with the pack reading only the old lag name, it has.

⚠️ What this does NOT cover: that the fixture scrapes are what the pinned
IMAGES serve — only the CI job (scripts/ops/exporter_capture_runtime.sh) runs
those. The fixtures are a reduced copy of a local run, kept so the checker's
logic is tested where docker is not.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
import _registry_lib as registry_lib  # noqa: E402
import _lib_tenant_read  # noqa: E402
import check_exporter_capture as cec  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "exporter_capture"
DOC = registry_lib.committed_registry_doc()


# ── 1. the static half ─────────────────────────────────────────────────────

def test_every_registry_pack_is_checked_covered_or_listed() -> None:
    assert cec.coverage_problems(DOC) == []
    assert cec.driver_problems(DOC) == []


def test_the_three_ways_of_being_covered_are_each_in_use() -> None:
    """Not by omission: each pack's coverage is one stated thing."""
    packs = DOC["packs"]
    assert "postgresql" in registry_lib.pack_exporters(DOC)
    assert {p for p, m in packs.items() if m.get("queries")} == {"oracle", "db2"}
    assert set(cec.COVERED_ELSEWHERE) == {"kubernetes"}
    assert set(packs) == (set(registry_lib.pack_exporters(DOC)) | {"oracle", "db2"}
                          | set(cec.COVERED_ELSEWHERE) | set(cec.UNVERIFIED))


def _doc(**edits) -> dict:
    doc = copy.deepcopy(DOC)
    for pack, meta in edits.items():
        if meta is None:
            del doc["packs"][pack]
        else:
            doc["packs"].setdefault(pack, {}).update(meta)
    return doc


def test_a_pack_neither_checked_nor_listed_fails() -> None:
    doc = _doc()
    del doc["packs"]["postgresql"]["exporters"]          # out of the structured field …
    problems = cec.coverage_problems(doc)                # … and (already) not in the ledger
    assert len(problems) == 1 and "'postgresql' is not checked" in problems[0]
    new = cec.coverage_problems(_doc(newpack={"display": "x", "exporter": "x"}))
    assert len(new) == 1 and "'newpack' is not checked" in new[0]


def test_a_ledger_row_for_a_checked_pack_fails() -> None:
    problems = cec.coverage_problems(DOC, unverified={**cec.UNVERIFIED, "postgresql": "still listed"})
    assert len(problems) == 1 and "STALE-EXEMPTION" in problems[0] and "'postgresql'" in problems[0]
    queries = cec.coverage_problems(DOC, unverified={**cec.UNVERIFIED, "db2": "still listed"})
    assert len(queries) == 1 and "'db2'" in queries[0]
    covered = cec.coverage_problems(DOC, covered={**cec.COVERED_ELSEWHERE, "postgresql": "x"})
    assert len(covered) == 1 and "'postgresql'" in covered[0]


def test_a_ledger_row_for_no_pack_or_without_a_reason_fails() -> None:
    assert any("not a registry pack" in p for p in
               cec.coverage_problems(DOC, unverified={**cec.UNVERIFIED, "gone": "x"}))
    unchecked = _doc()
    del unchecked["packs"]["postgresql"]["exporters"]
    assert any("has no reason" in p for p in
               cec.coverage_problems(unchecked, unverified={**cec.UNVERIFIED, "postgresql": " "}))


def test_a_driver_without_exporters_and_exporters_without_a_driver_fail(tmp_path) -> None:
    drivers = ROOT / "scripts/ops/exporter_capture"
    doc = _doc()
    del doc["packs"]["postgresql"]["exporters"]
    assert any("postgresql.sh is a driver for a pack without" in p
               for p in cec.driver_problems(doc, drivers))
    doc = _doc(newpack={"exporters": DOC["packs"]["postgresql"]["exporters"]})
    assert any("'newpack' has `exporters:` but no driver" in p for p in cec.driver_problems(doc, drivers))


# ── the registry gate: `exporter:` is derived from `exporters:` ────────────

def test_the_exporter_line_is_the_entries_names() -> None:
    assert registry_lib.exporters_problems(DOC) == []
    doc = _doc(postgresql={"exporter": "some other text"})
    assert any("exporter is 'some other text'" in p for p in registry_lib.exporters_problems(doc))
    doc = _doc(postgresql={"unchecked_alternatives": [{"metric": "pg_x", "reason": "r"}]})
    del doc["packs"]["postgresql"]["exporters"]
    assert any("without exporters" in p for p in registry_lib.exporters_problems(doc))
    doc = _doc(postgresql={"unchecked_alternatives": [{"metric": "mysql_x", "reason": "r"}]})
    assert any("under none of the pack's metric_prefixes" in p
               for p in registry_lib.exporters_problems(doc))


def test_the_schema_refuses_an_unpinned_or_unknown_shaped_entry() -> None:
    assert registry_lib.validate_registry(DOC) == []
    entry = DOC["packs"]["postgresql"]["exporters"][0]
    for edit in ({"digest": "sha256:abc"}, {"tag": "latest tag"}, {"flags": ["collector.x"]},
                 {"states": []}, {"server": {"image": "postgres", "tag": "16"}}, {"note": "x"}):
        bad = _doc(postgresql={"exporters": [{**entry, **edit}]})
        assert registry_lib.validate_registry(bad), edit
    no_flags = {k: v for k, v in entry.items() if k != "flags"}
    assert registry_lib.validate_registry(_doc(postgresql={"exporters": [no_flags]}))
    # `config:` lines: one line each, no edge whitespace — the runtime reads a
    # plan line with `read`, which would strip it and write a file that is not
    # the registry's line (#3833); a trailing newline (a YAML `|` block) is
    # refused too, though Python's `$` matches before one
    assert registry_lib.validate_registry(DOC) == []
    rabbit = DOC["packs"]["rabbitmq"]["exporters"][0]
    for config in ([], ["a = 1 "], [" a = 1"], ["a = 1\n"], ["a = 1\nb = 2"], ["a = 1", "a = 1"]):
        bad = _doc(rabbitmq={"exporters": [{**rabbit, "config": config}]})
        assert registry_lib.validate_registry(bad), config


def test_every_state_of_a_multi_state_entry_names_its_identity() -> None:
    entry = DOC["packs"]["postgresql"]["exporters"][0]
    assert set(entry["identity"]) == set(entry["states"])
    one = {**entry, "identity": {"primary": entry["identity"]["primary"]}}
    assert any("gives no identity for ['replica']" in p
               for p in registry_lib.exporters_problems(_doc(postgresql={"exporters": [one]})))
    stray = {**entry, "identity": {**entry["identity"], "standby": {"metric": "pg_x", "value": 1}}}
    assert any("identity names ['standby']" in p
               for p in registry_lib.exporters_problems(_doc(postgresql={"exporters": [stray]})))


@pytest.mark.parametrize("flag", ["--es.uri", "--es.uri=http://localhost:9200"])
def test_flags_may_not_also_set_the_address_flag(flag) -> None:
    """The capture passes `address_flag` the server's address; the same flag
    in `flags:` would reach the exporter twice and the docs as two values."""
    entry = DOC["packs"]["elasticsearch"]["exporters"][0]
    assert entry["address_flag"] == "--es.uri"
    doc = _doc(elasticsearch={"exporters": [{**entry, "flags": [flag]}]})
    assert any("would get it twice" in p for p in registry_lib.exporters_problems(doc))
    ok = _doc(elasticsearch={"exporters": [{**entry, "flags": ["--es.uri.extra"]}]})
    assert not any("twice" in p for p in registry_lib.exporters_problems(ok))


def test_a_bare_double_dash_and_an_address_flag_do_not_mix() -> None:
    """The address goes after the flags: past a bare `--` it is no option."""
    entry = DOC["packs"]["elasticsearch"]["exporters"][0]
    doc = _doc(elasticsearch={"exporters": [{**entry, "flags": ["--", "--x=1"]}]})
    assert any("bare `--`" in p for p in registry_lib.exporters_problems(doc))
    assert not any("bare `--`" in p for p in registry_lib.exporters_problems(DOC))


_ENTRY = DOC["packs"]["postgresql"]["exporters"][0]


def test_an_entry_without_a_server_is_the_server_itself() -> None:
    """No `server:` — the image serves /metrics itself (ClickHouse): valid,
    the plan names no server to start, and the header says what was checked."""
    entry = DOC["packs"]["clickhouse"]["exporters"][0]
    assert "server" not in entry
    assert registry_lib.validate_registry(DOC) == []
    plan = cec.plan_lines(DOC, "clickhouse")
    assert not any(line.startswith("server ") for line in plan), plan
    assert f"flag --" in plan
    text = "\n".join(registry_lib.render_exporter_capture_lines(DOC, "clickhouse"))
    assert "核對對象：映像本身" in text and "-- --prometheus.endpoint=/metrics" in text
    with_server = {**entry, "server": DOC["packs"]["postgresql"]["exporters"][0]["server"]}
    assert "server " in "\n".join(cec.plan_lines(_doc(clickhouse={"exporters": [with_server]}), "clickhouse"))


@pytest.mark.parametrize("exporters", [
    *([{k: v for k, v in _ENTRY.items() if k != field}]
      for field in ("flags", "digest", "states", "name")),
    [{**_ENTRY, "identity": [{"metric": "pg_replication_is_replica", "value": 0}]}],
    [{**_ENTRY, "identity": {"replica": {"metric": "pg_x", "value": "1"}}}],
    [{**_ENTRY, "flags": [1]}],
    [{**_ENTRY, "states": [["primary"], "replica"]}],
    [{**_ENTRY, "server": {"image": "postgres", "tag": "16"}}],
    ["not an entry"],
    True,
], ids=lambda e: repr(e)[:40])
def test_a_malformed_entry_is_a_schema_message_not_a_crash(exporters) -> None:
    """Everything derived from `exporters:` runs after the schema in the same
    pass; a shape the schema reports must not turn the run into an exception
    (exit 2) that hides every message."""
    doc = _doc(postgresql={"exporters": exporters})
    assert registry_lib.validate_registry(doc)
    assert registry_lib.render_exporter_capture_lines(doc, "postgresql") == []
    registry_lib.exporters_problems(doc)
    registry_lib.pack_exporters(doc)
    for spec in registry_lib.surface_specs(doc):
        assert spec["id"]


def test_the_pack_header_states_version_flags_and_states() -> None:
    entry = DOC["packs"]["postgresql"]["exporters"][0]
    text = "\n".join(registry_lib.render_exporter_capture_lines(DOC, "postgresql"))
    for want in (entry["name"], entry["tag"], entry["digest"], *entry["flags"],
                 entry["server"]["tag"], *entry["states"], "pg_replication_lag"):
        assert want in text, want
    unchecked = _doc()
    del unchecked["packs"]["postgresql"]["exporters"]
    assert registry_lib.render_exporter_capture_lines(unchecked, "postgresql") == []
    header = (ROOT / registry_lib.pack_rule_file("postgresql")).read_text(encoding="utf-8")
    assert text in header


def test_the_pack_header_names_an_address_flag_as_a_start_flag() -> None:
    """`address_flag:` is a flag every deployment sets (#3833): the header that
    says which flags the rules need must not read 「全用預設值」 without it."""
    flagged = [(p, e) for p, entries in registry_lib.pack_exporters(DOC).items()
               for e in entries if e.get("address_flag")]
    assert flagged, "no pack has an address_flag for this test to bite"
    for pack, e in flagged:
        text = "\n".join(registry_lib.render_exporter_capture_lines(DOC, pack))
        assert f"{e['address_flag']}=<伺服器位址>" in text, pack


# ── the exposition reader ──────────────────────────────────────────────────

def test_parse_exposition_reads_names_labels_and_escapes() -> None:
    text = ('# HELP a x\n# TYPE a gauge\na 1\n'
            'b{l="v",m="q\\"uo\\\\te\\nnl"} 2.5 1700000000000\n'
            'c_bucket{le="+Inf"} 3\n\n')
    assert cec.parse_exposition(text) == [
        ("a", {}, 1.0), ("b", {"l": "v", "m": 'q"uo\\te\nnl'}, 2.5), ("c_bucket", {"le": "+Inf"}, 3.0)]
    # an escape other than backslash, quote and newline is kept as written,
    # as Prometheus keeps it
    assert cec.parse_exposition('t{a="x\\ty"} 1\n') == [("t", {"a": "x\\ty"}, 1.0)]
    assert cec.series_text("b", {"m": 'q"uo\\te\nnl', "l": "v"}) == 'b{l="v",m="q\\"uo\\\\te\\nnl"}'
    with pytest.raises(cec.CannotRun):
        cec.parse_exposition("<html>not a scrape</html>\n")


@pytest.mark.parametrize("line", ["x NaN", "x +Inf", "x -Inf", "x 1e-3", "x .5", 'x{a="1",} 2',
                                  "x nan", "x Infinity", "x -INF", 'x{a="\\t"} 1',
                                  'x{ a = "1" , b="" } 2 1700000000000', "x{} 0"])
def test_parse_exposition_takes_every_value_and_label_spelling_of_the_format(line) -> None:
    assert len(cec.parse_exposition(line + "\n")) == 1


@pytest.mark.parametrize("line", ["pg_up not-a-number", "pg_up{broken} 1", 'pg_up{a="1" b="2"} 1',
                                  'pg_up{a="1"}{b="2"} 1', "pg_up 1_0", 'pg_up{a=1} 1', "pg_up"])
def test_a_line_that_is_not_a_sample_makes_the_capture_not_a_scrape(line) -> None:
    """Not a series that serves `pg_up`: exit 2, the file is not a scrape."""
    with pytest.raises(cec.CannotRun, match="not a /metrics sample line"):
        cec.parse_exposition(line + "\n")


def test_the_captures_must_be_the_ones_the_entry_asks_for(tmp_path) -> None:
    scrape = tmp_path / "s.prom"
    scrape.write_text("pg_up 1\n", encoding="utf-8")
    want = ["0:primary", "0:replica"]
    assert sorted(cec.read_captures([f"0:primary={scrape}", f"0:replica={scrape}"], want)) == want
    for specs in ([f"0:primary={scrape}"], [f"0:primary={scrape}", f"0:other={scrape}"],
                  [f"0:primary={scrape}", f"0:primary={scrape}"], ["0:primary"]):
        with pytest.raises(cec.CannotRun):
            cec.read_captures(specs, want)
    empty = tmp_path / "e.prom"
    empty.write_text("# HELP only\n", encoding="utf-8")
    with pytest.raises(cec.CannotRun, match="no sample line"):
        cec.read_captures([f"0:primary={empty}", f"0:replica={scrape}"], want)
    with pytest.raises(cec.CannotRun, match="cannot read"):
        cec.read_captures([f"0:primary={tmp_path / 'missing'}", f"0:replica={scrape}"], want)


# ── 2–4. findings, on a small synthetic pack ───────────────────────────────

_SYNTH_DOC = {"packs": {"demo": {
    "metric_prefixes": ["demo_"], "presence": ["demo_up"]}}}


def _findings(tmp_path, exprs: list[str], captures: dict[str, str], **meta) -> list[str]:
    rules = "".join(f"      - record: 'r:rule{i}'\n        expr: '{e}'\n" for i, e in enumerate(exprs))
    pack = tmp_path / "rule-pack-demo.yaml"
    pack.write_text("groups:\n  - name: g\n    rules:\n" + rules, encoding="utf-8")
    doc = copy.deepcopy(_SYNTH_DOC)
    doc["packs"]["demo"].update(meta)
    return cec.capture_findings(
        "demo", doc, {cid: cec.parse_exposition(text) for cid, text in captures.items()},
        rule_pack=pack)


_UP = "demo_up 1\n"


def test_a_served_selector_and_a_foreign_one_are_no_finding(tmp_path, da_read_env) -> None:
    out = _findings(tmp_path,
                    ['sum(rate(demo_total{mode=~"a|b"}[5m])) / on() user_threshold{x="y"}',
                     "tenant:other:record > 0",
                     # a label the series lacks is "" to Prometheus
                     'demo_total{shard=""}', 'demo_total{shard!="1"}', 'demo_total{shard=~"|1"}'],
                    {"0:a": _UP + 'demo_total{mode="b"} 1\n'})
    assert out == []


def test_each_kind_of_missing_is_named_with_where_the_family_was_seen(tmp_path, da_read_env) -> None:
    out = _findings(
        tmp_path,
        ["demo_gone", 'demo_total{mode="zzz"}', 'demo_total{shard="1"}', 'rate(demo_total{mode!~".*"}[5m])'],
        {"0:a": _UP + 'demo_total{mode="b"} 1\n', "0:b": _UP})
    assert len(out) == 4, out
    assert "rule r:rule0 reads demo_gone — the family demo_gone is in no capture (0:a, 0:b)" in out[0]
    assert ('rule r:rule1 reads demo_total{mode="zzz"} — no series of demo_total matches the matchers; '
            "the family was seen in 0:a") in out[1]
    assert "no series of demo_total carries the label shard; the family was seen in 0:a" in out[2]
    assert 'reads demo_total{mode!~".*"}[5m]' in out[3]


def test_a_series_in_any_one_capture_serves_the_selector(tmp_path, da_read_env) -> None:
    captures = {"0:a": _UP, "0:b": _UP + 'demo_lag{role="standby"} 3\n'}
    assert _findings(tmp_path, ['demo_lag{role="standby"}'], captures) == []


def test_or_is_served_by_either_side_and_the_other_must_be_listed(tmp_path, da_read_env) -> None:
    captures = {"0:a": _UP + "demo_new 1\n"}
    alt = [{"metric": "demo_old", "reason": "the older name"}]
    expr = ["max by(tenant) (demo_new or demo_old)"]
    assert _findings(tmp_path, expr, captures, unchecked_alternatives=alt) == []
    unlisted = _findings(tmp_path, expr, captures)
    assert len(unlisted) == 1 and "reads demo_old as one side of an `or`" in unlisted[0]
    # neither side served: both are findings, and the listed entry excuses nothing
    neither = _findings(tmp_path, ["demo_x or demo_old"], captures, unchecked_alternatives=alt)
    assert sum("is in no capture" in f for f in neither) == 2
    # `and` / arithmetic need both sides
    both = _findings(tmp_path, ["demo_new / demo_old"], captures)
    assert len(both) == 1 and "reads demo_old — the family demo_old is in no capture" in both[0]


def test_a_stale_unchecked_alternative_fails(tmp_path, da_read_env) -> None:
    alt = [{"metric": "demo_old", "reason": "the older name"}]
    served = _findings(tmp_path, ["demo_new or demo_old"],
                       {"0:a": _UP + "demo_new 1\ndemo_old 1\n"}, unchecked_alternatives=alt)
    assert len(served) == 1 and "STALE-EXEMPTION" in served[0]
    unread = _findings(tmp_path, ["demo_new"], {"0:a": _UP + "demo_new 1\n"}, unchecked_alternatives=alt)
    assert len(unread) == 1 and "STALE-EXEMPTION" in unread[0]


def test_an_or_side_whose_family_is_captured_but_not_selected_is_a_finding(tmp_path, da_read_env) -> None:
    """The exemption is for a family no capture has. A captured family that
    the matchers miss is a wrong selector, listed or not."""
    alt = [{"metric": "demo_old", "reason": "the older name"}]
    captures = {"0:a": _UP + 'demo_new 1\ndemo_old{role="primary"} 1\n'}
    out = _findings(tmp_path, ['demo_new or demo_old{role="standby"}'], captures,
                    unchecked_alternatives=alt)
    assert any('reads demo_old{role="standby"} as one side of an `or` — no series of demo_old '
               "matches the matchers; the family was seen in 0:a" in f for f in out), out
    # … and the entry excuses nothing, so it is stale too
    assert any("STALE-EXEMPTION" in f for f in out), out


def test_the_scrape_job_is_on_every_captured_series(tmp_path, da_read_env) -> None:
    """Prometheus adds `job` at scrape time; the liveness rules select it
    (`redis_up{job="tenant-exporters"}`). A capture is read as that job's
    scrape: the contract's job matches, another does not, and a `job` the
    exporter itself exposes is `exported_job`, not the target's."""
    from _lib_metric_sources import TENANT_EXPORTER_JOB
    captures = {"0:a": _UP + 'demo_x{job="from-exporter"} 1\n'}
    assert _findings(tmp_path, [f'demo_up{{job="{TENANT_EXPORTER_JOB}"}}'], captures) == []
    assert _findings(tmp_path, ['demo_x{exported_job="from-exporter"}'], captures) == []
    other = _findings(tmp_path, ['demo_up{job="something-else"}'], captures)
    assert len(other) == 1 and "no series of demo_up matches the matchers" in other[0], other
    assert cec.as_scraped({"job": "x", "a": "1"}) == {"exported_job": "x", "a": "1",
                                                     "job": TENANT_EXPORTER_JOB,
                                                     "tenant": cec.SCRAPED_TENANT}
    # an `exported_job` the exporter exposes itself is kept, whatever the
    # label order; the exposed `job` moves one prefix further
    for exposed in ({"job": "x", "exported_job": "keep"}, {"exported_job": "keep", "job": "x"}):
        assert cec.as_scraped(exposed) == {"exported_job": "keep", "exported_exported_job": "x",
                                           "job": TENANT_EXPORTER_JOB,
                                           "tenant": cec.SCRAPED_TENANT}, exposed
    # an exposed `instance` / `tenant` is the exporter's, not the target's
    own = {"0:a": _UP + 'demo_x{instance="exp-own", tenant="t"} 1\n'}
    for sel in ('demo_x{instance="exp-own"}', 'demo_x{tenant="t"}'):
        assert len(_findings(tmp_path, [sel], own)) == 1, sel
    assert _findings(tmp_path, ['demo_x{exported_instance="exp-own", exported_tenant="t"}'], own) == []


def test_the_scrape_tenant_is_present_with_no_known_value(tmp_path, da_read_env) -> None:
    """Every tenant scrape config writes `tenant` (the scrape contract): a
    captured series carries it, value unknown. `tenant!=""` and `tenant=~".+"`
    select it; a selector naming a tenant does not, and `instance` — which the
    contract leaves to Prometheus — still selects nothing."""
    captures = {"0:a": _UP + "demo_x 1\n"}
    for sel in ('demo_x{tenant!=""}', 'demo_x{tenant=~".+"}', "demo_x"):
        assert _findings(tmp_path, [sel], captures) == [], sel
    for sel in ('demo_x{tenant="db-a"}', 'demo_x{tenant=""}', 'demo_x{instance!=""}'):
        assert len(_findings(tmp_path, [sel], captures)) == 1, sel


def test_a_selector_without_a_metric_name_is_judged(tmp_path, da_read_env) -> None:
    """`{mode="x"}` could select the exporter's series, so it is answered for."""
    captures = {"0:a": _UP + 'demo_total{mode="b"} 1\n'}
    assert _findings(tmp_path, ['{mode="b"}'], captures) == []
    out = _findings(tmp_path, ['{mode="zzz"}'], captures)
    assert len(out) == 1 and 'reads {mode="zzz"} — no series of any capture matches' in out[0], out


def test_every_capture_must_serve_a_presence_selector(tmp_path, da_read_env) -> None:
    out = _findings(tmp_path, ["demo_new"], {"0:a": _UP + "demo_new 1\n", "0:b": "demo_new 1\n"})
    assert len(out) == 1 and "capture 0:b serves none of the pack's presence selectors" in out[0]


def test_a_presence_selector_names_its_metric_by_its_parse_tree(tmp_path, da_read_env) -> None:
    """#4264: the presence metric is read off the parse tree, not the text —
    `{__name__="demo_up"}` names demo_up as `demo_up` does."""
    out = _findings(tmp_path, ["demo_new"], {"0:a": _UP + "demo_new 1\n", "0:b": "demo_new 1\n"},
                    presence=['{__name__="demo_up"}'])
    assert len(out) == 1 and "capture 0:b serves none of the pack's presence selectors" in out[0], out


def test_a_pack_without_prefixes_cannot_be_judged(tmp_path, da_read_env) -> None:
    with pytest.raises(cec.CannotRun, match="metric_prefixes"):
        _findings(tmp_path, ["demo_new"], {"0:a": _UP}, metric_prefixes=[])


# ── 6. the committed pack against scrapes of the pinned exporter ───────────

def _fixture(name: str) -> list:
    return cec.parse_exposition((FIXTURES / name).read_text(encoding="utf-8"))


def _pinned(flagged: bool = True) -> dict:
    suffix = "" if flagged else ".no-flags"
    return {"0:primary": _fixture(f"postgresql.primary{suffix}.prom"),
            "0:replica": _fixture(f"postgresql.replica{suffix}.prom")}


def test_the_postgresql_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    assert cec.capture_findings("postgresql", DOC, _pinned()) == []


def test_without_the_registrys_flags_two_rules_have_no_series(da_read_env) -> None:
    """The flags in the registry entry are load-bearing: scrapes of the same
    exporter started without them lack those two collectors' series."""
    assert DOC["packs"]["postgresql"]["exporters"][0]["flags"] == [
        "--collector.postmaster", "--collector.database_wraparound"]
    out = sorted(cec.capture_findings("postgresql", DOC, _pinned(flagged=False)))
    assert len(out) == 2, out
    for finding, (rule, family) in zip(out, (
            ("PostgreSQLRecentRestart", "pg_postmaster_start_time_seconds"),
            ("tenant:pg_xid_age:ratio", "pg_database_wraparound_age_datfrozenxid"))):
        assert (f"rule {rule} reads {_lib_tenant_read.platform_selector(family)} — the family {family} is in no capture "
                "(0:primary, 0:replica)") in finding


def test_a_capture_filed_under_the_wrong_state_is_a_finding(da_read_env) -> None:
    """The registry's identity: a primary's scrape filed as the replica's
    passes every selector, and is still not a scrape of a replica."""
    swapped = {"0:primary": _fixture("postgresql.primary.prom"),
               "0:replica": _fixture("postgresql.primary.prom")}
    out = cec.capture_findings("postgresql", DOC, swapped)
    assert out == ["capture 0:replica is not of the state replica: its identity "
                   "pg_replication_is_replica 1 is not in it (pg_replication_is_replica: 0)"], out


def test_the_redis_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    """redis_exporter v1.97.0 with its defaults serves every name the pack
    reads (fixtures: see their README), its liveness rule's
    `redis_up{job="tenant-exporters"}` included — the job is the scrape's."""
    captures = {"0:primary": _fixture("redis.primary.prom"), "0:replica": _fixture("redis.replica.prom"),
                "0:cluster": _fixture("redis.cluster.prom"), "0:sentinel": _fixture("redis.sentinel.prom")}
    assert cec.capture_findings("redis", DOC, captures) == []
    swapped = {**captures, "0:primary": captures["0:replica"], "0:replica": captures["0:primary"]}
    out = cec.capture_findings("redis", DOC, swapped)
    assert sorted(f.split(":")[0] + ":" + f.split(":")[1].split()[0] for f in out) == [
        "capture 0:primary", "capture 0:replica"], out


def test_the_mariadb_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    """mysqld_exporter v0.21.0 with its default collectors serves every name
    the pack reads — the semi-sync names off the primary, the slave_status
    ones off the replica (fixtures: see their README) — and a primary's scrape
    filed as the replica's, or the other way round, fails on identity."""
    captures = {"0:primary": _fixture("mariadb.primary.prom"), "0:replica": _fixture("mariadb.replica.prom"),
                "0:galera": _fixture("mariadb.galera.prom"),
                "1:primary": _fixture("mariadb.mysql84-primary.prom"),
                "1:replica": _fixture("mariadb.mysql84-replica.prom")}
    assert cec.capture_findings("mariadb", DOC, captures) == []
    swapped = {**captures, "0:primary": captures["0:replica"], "0:replica": captures["0:primary"]}
    out = cec.capture_findings("mariadb", DOC, swapped)
    assert sorted(f.split(":")[0] + ":" + f.split(":")[1].split()[0] for f in out) == [
        "capture 0:primary", "capture 0:replica"], out


def test_what_the_mariadb_pack_cannot_read_from_mysql_84(da_read_env) -> None:
    """The union above passes when either server serves a name, so a rule
    silent on MySQL alone would not show there. With MySQL 8.4 as the only
    server, the names read without an alternative that it does not serve are
    the ones MySQL does not have: the history list length in SHOW GLOBAL
    STATUS, and Galera's. A renamed series read by its old name only joins
    this set (#5164)."""
    entry = DOC["packs"]["mariadb"]["exporters"][1]
    assert entry["server"]["image"] == "percona/percona-server"
    out = cec.capture_findings("mariadb", _doc(mariadb={"exporters": [entry]}), {
        "0:primary": _fixture("mariadb.mysql84-primary.prom"),
        "0:replica": _fixture("mariadb.mysql84-replica.prom")})
    unserved = {f.split("the family ")[1].split()[0] for f in out if "is in no capture" in f}
    assert unserved == {"mysql_global_status_innodb_history_list_length",
                        "mysql_global_status_wsrep_ready", "mysql_global_variables_wsrep_on",
                        "mysql_global_status_wsrep_cluster_size", "mysql_global_status_wsrep_local_index",
                        "mysql_galera_status_info"}, out


def test_the_kafka_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    """kafka_exporter v1.11.0 with its defaults serves every name the pack
    reads, the consumer-group lag included once a group has committed an
    offset (fixture: see its README)."""
    assert cec.capture_findings("kafka", DOC, {"0:serving": _fixture("kafka.serving.prom")}) == []


def test_the_rabbitmq_pack_is_served_by_the_pinned_broker(da_read_env) -> None:
    """The rabbitmq 4.4.1 image's own rabbitmq_prometheus plugin, with the
    registry's `config:` line, serves every name the pack reads, per queue
    (fixture: see its README)."""
    assert cec.capture_findings("rabbitmq", DOC, {"0:serving": _fixture("rabbitmq.serving.prom")}) == []


def test_without_the_registrys_config_the_queue_rules_have_no_series(da_read_env) -> None:
    """The config line is load-bearing: the same broker without
    return_per_object_metrics serves each queue family once, summed over the
    node and without a `queue` label — which the queue rules' `queue!=""`
    reads as no data, not as a total standing in for the deepest queue."""
    assert DOC["packs"]["rabbitmq"]["exporters"][0]["config"] == [
        "prometheus.return_per_object_metrics = true"]
    out = cec.capture_findings("rabbitmq", DOC,
                               {"0:serving": _fixture("rabbitmq.serving.no-config.prom")})
    families = ("rabbitmq_queue_messages_ready", "rabbitmq_queue_messages_unacked")
    assert len(out) == len(families), out
    for family in families:
        assert any(_lib_tenant_read.platform_selector(f'{family}{{queue!=""}}') in f and "no series of" in f for f in out), (family, out)


def test_config_is_for_an_image_that_is_its_own_server() -> None:
    """`config:` is the server's configuration file; an exporter pointed at a
    server takes flags."""
    assert registry_lib.exporters_problems(DOC) == []
    entry = copy.deepcopy(DOC["packs"]["postgresql"]["exporters"][0])
    entry["config"] = ["x = 1"]
    doc = _doc(postgresql={"exporters": [entry]})
    assert any("has config: and a server:" in p for p in registry_lib.exporters_problems(doc))


def _mongodb(suffix: str = "") -> dict:
    return {"0:primary": _fixture(f"mongodb.primary{suffix}.prom"),
            "0:secondary": _fixture(f"mongodb.secondary{suffix}.prom")}


def test_the_mongodb_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    """percona/mongodb_exporter 0.54.0 with the registry's flags serves every
    name the pack reads off a two-member replica set (fixtures: see their
    README), and a primary's scrape filed as the secondary's, or the other way
    round, fails on identity."""
    assert cec.capture_findings("mongodb", DOC, _mongodb()) == []
    captures = _mongodb()
    swapped = {"0:primary": captures["0:secondary"], "0:secondary": captures["0:primary"]}
    out = cec.capture_findings("mongodb", DOC, swapped)
    assert sorted(f.split(":")[0] + ":" + f.split(":")[1].split()[0] for f in out) == [
        "capture 0:primary", "capture 0:secondary"], out


def test_without_compatible_mode_the_pre_0_20_names_have_no_series(da_read_env) -> None:
    """--compatible-mode is load-bearing (#3833, #4354): without it the same
    exporter serves none of the older names the pack reads."""
    assert DOC["packs"]["mongodb"]["exporters"][0]["flags"][0] == "--compatible-mode"
    out = cec.capture_findings("mongodb", DOC, _mongodb(".no-compat"))
    for family in ("mongodb_connections", "mongodb_mongod_replset_member_replication_lag",
                   "mongodb_op_counters_total"):
        assert any(f"the family {family} is in no capture" in f for f in out), (family, out)
    # the replica-set state the NoPrimary rule reads is the collector's own name
    assert not any("mongodb_rs_members_state" in f for f in out), out


def test_the_jvm_pack_is_served_by_both_pinned_libraries(da_read_env) -> None:
    """client_java's JvmMetrics and Micrometer's binders, each the registry's
    jars on the pinned JDK, serve every name the pack reads (fixtures: see
    their README)."""
    capture = {"0:serving": _fixture("jvm.client_java.serving.prom"),
               "1:serving": _fixture("jvm.micrometer.serving.prom")}
    assert cec.capture_findings("jvm", DOC, capture) == []


def test_micrometers_g1_concurrent_time_is_read(da_read_env) -> None:
    """Micrometer files G1's Remark and Cleanup pauses under
    jvm_gc_concurrent_phase_time_seconds (client_java counts them in
    jvm_gc_collection_seconds as "G1 Concurrent GC"): without that side the
    GC-time rule's Micrometer branch reads no series of it."""
    text = (FIXTURES / "jvm.micrometer.serving.prom").read_text(encoding="utf-8")
    without = "".join(line for line in text.splitlines(keepends=True)
                      if "jvm_gc_concurrent_phase_time_seconds" not in line)
    assert without != text
    out = cec.capture_findings("jvm", DOC, {"0:serving": _fixture("jvm.client_java.serving.prom"),
                                            "1:serving": cec.parse_exposition(without)})
    assert len(out) == 1 and "jvm_gc_concurrent_phase_time_seconds_sum" in out[0], out


def test_jars_are_pinned_once_each_and_only_without_a_server() -> None:
    """`jars:` is the application's classpath, by Maven coordinates and the
    sha256 the runtime checks the download against (#3833)."""
    assert registry_lib.validate_registry(DOC) == []
    assert registry_lib.exporters_problems(DOC) == []
    jvm = DOC["packs"]["jvm"]["exporters"][0]
    jar = jvm["jars"][0]
    for jars in ([], [{**jar, "sha256": "abc"}], [{**jar, "sha256": jar["sha256"].upper()}],
                 [{**jar, "coordinates": "a:b"}], [{**jar, "coordinates": "a:b:c d"}],
                 [{"coordinates": jar["coordinates"]}], [{**jar, "note": "x"}], [jar, jar]):
        bad = _doc(jvm={"exporters": [{**jvm, "jars": jars}]})
        assert registry_lib.validate_registry(bad), jars
    group, artifact, _version = jar["coordinates"].split(":")
    # another version, or the same artifact id under another group: the capture
    # saves each jar as <artifact>-<version>.jar, so the second would overwrite
    # the first (CodeRabbit, #4478)
    for other in (f"{group}:{artifact}:0.0.1", f"{group}.other:{artifact}:{_version}"):
        twice = [jar, {"coordinates": other, "sha256": "0" * 64}]
        doc = _doc(jvm={"exporters": [{**jvm, "jars": twice}]})
        assert any("names an artifact twice" in p
                   for p in registry_lib.exporters_problems(doc)), other
    # the driver starts the application with no registry arguments: a flag
    # here would be listed in the header and never passed
    for edit in ({"flags": ["--x"]}, {"address_flag": "--x"}):
        doc = _doc(jvm={"exporters": [{**jvm, **edit}]})
        assert any("has jars: and flags:/address_flag:" in p
                   for p in registry_lib.exporters_problems(doc)), edit
    served = copy.deepcopy(DOC["packs"]["postgresql"]["exporters"][0])
    served["jars"] = [jar]
    doc = _doc(postgresql={"exporters": [served]})
    assert any("has jars: and a server:" in p for p in registry_lib.exporters_problems(doc))


def test_the_pack_header_names_the_jars() -> None:
    text = "\n".join(registry_lib.render_exporter_capture_lines(DOC, "jvm"))
    for e in DOC["packs"]["jvm"]["exporters"]:
        for jar in e["jars"]:
            assert jar["coordinates"] in text, jar
        # the tag is the JDK's, not the library's version (that is in the jars)
        assert f"{e['name']} {e['tag']}" not in text
    for ref in ("rule-packs/ALERT-REFERENCE.md", "rule-packs/ALERT-REFERENCE.en.md"):
        body = (ROOT / ref).read_text(encoding="utf-8")
        for e in DOC["packs"]["jvm"]["exporters"]:
            assert f"`{e['name']}` {e['tag']}" not in body, ref
            assert all(j["coordinates"] in body for j in e["jars"]), ref


def test_the_nginx_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    """nginx-prometheus-exporter 1.5.3 with its defaults serves every name
    the pack reads off stub_status (fixture: see its README)."""
    assert cec.capture_findings("nginx", DOC, {"0:serving": _fixture("nginx.serving.prom")}) == []


def test_the_blackbox_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    """blackbox_exporter v0.30.0 serves every name the pack reads on /probe of
    an HTTPS endpoint (fixture: see its README)."""
    assert cec.capture_findings("blackbox", DOC, {"0:serving": _fixture("blackbox.serving.prom")}) == []


def test_the_elasticsearch_pack_is_served_by_the_pinned_exporter(da_read_env) -> None:
    """elasticsearch_exporter v1.11.0 with --es.all serves every name the pack
    reads, the `color` and `area` matchers included, for both nodes of the
    cluster (fixture: see its README)."""
    capture = {"0:serving": _fixture("elasticsearch.serving.prom")}
    assert cec.capture_findings("elasticsearch", DOC, capture) == []


def test_without_es_all_the_other_node_is_missing(da_read_env) -> None:
    """Every name is served without --es.all too, of one node (#5420): only
    `every_node:` sees the other one missing, in every per-node selector."""
    assert DOC["packs"]["elasticsearch"]["exporters"][0]["flags"] == ["--es.all"]
    capture = {"0:serving": _fixture("elasticsearch.serving.no-all.prom")}
    out = cec.capture_findings("elasticsearch", DOC, capture)
    assert out and all("has data of 1 of 2 nodes (capture-1)" in f for f in out), out
    for family in ("elasticsearch_filesystem_data_available_bytes", "elasticsearch_jvm_memory_used_bytes",
                   "elasticsearch_thread_pool_rejected_count", "elasticsearch_breakers_tripped"):
        assert any(f"0:serving: {family}" in f for f in out), family
    # … and without the field nothing does
    doc = _doc()
    del doc["packs"]["elasticsearch"]["exporters"][0]["every_node"]
    assert cec.capture_findings("elasticsearch", doc, capture) == []


def test_a_node_without_the_series_a_selector_matches_is_missing(da_read_env) -> None:
    """A node that serves the metric with other label values only is not in the
    rule: here the second node has non-heap memory and no heap."""
    whole = _fixture("elasticsearch.serving.prom")
    cut = [s for s in whole if not (s[0] == "elasticsearch_jvm_memory_used_bytes"
                                    and s[1]["name"] == "capture-2" and s[1]["area"] == "heap")]
    assert len(cut) == len(whole) - 1
    assert cec.capture_findings("elasticsearch", DOC, {"0:serving": whole}) == []
    (found,) = cec.capture_findings("elasticsearch", DOC, {"0:serving": cut})
    heap = _lib_tenant_read.platform_selector('elasticsearch_jvm_memory_used_bytes{area="heap"}')
    assert f"{heap} has data of 1 of 2 nodes (capture-1)" in found


def test_every_node_needs_two_nodes_and_a_label_that_is_there() -> None:
    entry = {"states": ["serving"], "every_node": {"label": "name", "count": "n"}}

    def found(nodes: float, label: str = "name") -> list[str]:
        hits = {"m": {"a"}} if label == "name" else {}
        return cec.every_node_findings([entry], {"0:serving": [("n", {}, nodes)]}, {"0:serving": hits})

    assert ["needs a cluster of two nodes" in f for f in found(1)] == [True]
    assert ["m has data of 1 of 2 nodes (a)" in f for f in found(2)] == [True]
    assert ["carries the label 'name'" in f for f in found(2, label="node")] == [True]


def test_a_malformed_every_node_is_a_schema_message() -> None:
    entry = DOC["packs"]["elasticsearch"]["exporters"][0]
    for bad in ({}, {"label": "name"}, {"label": "name", "count": 2}, "name"):
        doc = _doc(elasticsearch={"exporters": [{**entry, "every_node": bad}]})
        assert registry_lib.validate_registry(doc), bad
        registry_lib.exporters_problems(doc)   # does not crash on it


def test_reading_only_the_old_lag_name_is_a_finding(tmp_path, da_read_env) -> None:
    """The pack before #4354: the pinned exporter serves no pg_replication_lag."""
    pack = ROOT / registry_lib.pack_rule_file("postgresql")
    text = pack.read_text(encoding="utf-8")
    only = _lib_tenant_read.read("pg_replication_lag")
    new = f"{_lib_tenant_read.read('pg_replication_lag_seconds')} or {only}\n"
    assert text.count(new) == 1
    old = tmp_path / pack.name
    old.write_text(text.replace(new, only + "\n"), encoding="utf-8")
    out = cec.capture_findings("postgresql", DOC, _pinned(), rule_pack=old)
    assert any("rule tenant:pg_replication_lag:max reads "
               f"{_lib_tenant_read.platform_selector('pg_replication_lag')} — the family "
               "pg_replication_lag is in no capture" in f for f in out), out
    # … and the registry's unchecked alternative is then stale, which is also said
    assert any("STALE-EXEMPTION" in f for f in out)


# ── the command line ───────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [["--json", "--list"], ["--json", "--plan", "postgresql"],
                                  ["--list", "--pack", "postgresql", "--capture", "0:primary=x"],
                                  ["--plan", "postgresql", "--pack", "postgresql", "--capture", "0:primary=x"],
                                  ["--pack", "postgresql"]])
def test_a_flag_combination_that_would_drop_a_flag_is_exit_2(argv) -> None:
    """Contradictory flags are refused, not one of them silently ignored."""
    import subprocess
    done = subprocess.run([sys.executable, str(ROOT / "scripts/tools/lint/check_exporter_capture.py"), *argv],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 2, (argv, done.stdout, done.stderr)
    assert done.stdout == ""
