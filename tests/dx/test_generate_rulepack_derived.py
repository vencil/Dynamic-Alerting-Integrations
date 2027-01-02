"""generate_rulepack_derived — the `maintenance` label decides the maintenance clause (#3309).

The label is the one written decision; these tests pin that the clause follows
it in every direction a hand edit could break it, that the rewrite is the
canonical form and idempotent, and that the canonical tail is spelled the way
the Go custom-alert compiler spells it.
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import sys
from pathlib import Path

import _lib_tenant_read
import pytest

_REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "generate_rulepack_derived", _REPO / "scripts/tools/dx/generate_rulepack_derived.py")
grd = importlib.util.module_from_spec(_SPEC)
sys.modules["generate_rulepack_derived"] = grd
_SPEC.loader.exec_module(grd)

TAIL = grd.MAINTENANCE_TAIL


# ── derive_expr ──────────────────────────────────────────────────────────────

def test_wrapped_clause_becomes_the_canonical_tail():
    wrapped = (
        "(\n"
        "  (\n"
        "    tenant:a > on(tenant) group_left tenant:b\n"
        "  )\n"
        "  unless on(tenant)\n"
        '  (user_state_filter{filter="maintenance"} == 1)\n'
        ")"
    )
    assert grd.derive_expr(wrapped, mute=True) == "(\n  tenant:a > on(tenant) group_left tenant:b\n)\n" + TAIL


def test_canonical_form_is_a_fixed_point():
    expr = "tenant:x > 1\n" + TAIL
    assert grd.derive_expr(expr, mute=True) == expr
    assert grd.derive_expr(grd.derive_expr(expr, mute=True), mute=True) == expr


def test_page_strips_the_clause():
    assert grd.derive_expr("tenant:x > 1\n" + TAIL, mute=False) == "tenant:x > 1"


def test_mute_adds_the_clause_to_a_bare_expr():
    assert grd.derive_expr("tenant:pg_up == 0", mute=True) == "tenant:pg_up == 0\n" + TAIL


def test_top_level_or_is_parenthesised_before_the_tail():
    # `A or B unless M` parses as `A or (B unless M)`: only B would be muted.
    got = grd.derive_expr("tenant:a > 1 or tenant:b > 1", mute=True)
    assert got == "(\n  tenant:a > 1 or tenant:b > 1\n)\n" + TAIL


def test_or_inside_parens_or_label_values_is_not_top_level():
    """Only an `or` at the root of the parse tree is parenthesised before the
    tail; one in parentheses, a label value or a name is not an `or`."""
    for expr in ('(tenant:a or tenant:b) > 1', 'tenant:x{job="or"} > 1', 'tenant:x_or_y > 1'):
        assert grd.derive_expr(expr, mute=True) == expr + "\n" + grd.MAINTENANCE_TAIL
    assert grd.derive_expr("tenant:a or tenant:b", mute=True).startswith("(\n")


def test_two_clauses_are_refused():
    with pytest.raises(grd.ShapeError):
        grd.derive_expr("(a\n" + TAIL + ")\nor\n(b\n" + TAIL + ")", mute=True)


@pytest.mark.parametrize("variant", [
    'x unless on(tenant) (user_state_filter{filter="maintenance"} == bool 1)',
    'x unless on(tenant) (user_state_filter{filter=~"maintenance"} == 1)',
    'x and on(tenant) (user_state_filter{filter="maintenance"} == 0)',
])
def test_non_canonical_maintenance_references_are_refused(variant):
    with pytest.raises(grd.ShapeError):
        grd.derive_expr(variant, mute=True)


def test_a_clause_in_the_middle_is_refused():
    with pytest.raises(grd.ShapeError):
        grd.derive_expr("(x " + TAIL.replace("\n", " ") + ") > on(tenant) y", mute=True)


def test_other_user_state_filters_are_left_alone():
    expr = 'tenant:x * on(tenant) group_left max by(tenant) (user_state_filter{filter="container_crashloop"})'
    assert grd.derive_expr(expr, mute=False) == expr


def test_a_commented_out_clause_does_not_count():
    expr = "tenant:x > 1\n# unless on(tenant) (user_state_filter{filter=\"maintenance\"} == 1)"
    assert grd.clause_count(expr) == 0


# ── sync_text ────────────────────────────────────────────────────────────────

_PACK = """groups:
  - name: g
    rules:
      - record: r:core
        expr: |
          tenant:y > 1
          unless on(tenant)
          (user_state_filter{filter="maintenance"} == 1)
      - alert: A
        expr: tenant:x > 1
        for: 1m
        labels:
          severity: warning
          maintenance: @A@
      - alert: B
        expr: |
          (
            (tenant:z > 1)
            unless on(tenant) (user_state_filter{filter="maintenance"} == 1)
          )
        labels:
          severity: warning
          maintenance: @B@
"""


def test_sync_rewrites_every_item_to_its_label():
    out, problems = grd.sync_text(_PACK.replace("@A@", "mute").replace("@B@", "page"), "p.yaml")
    assert problems == []
    assert "      - alert: A\n        expr: |\n          tenant:x > 1\n          unless on(tenant)\n" in out
    assert "        expr: |\n          (tenant:z > 1)\n        labels:" in out
    # a record keeps the clause it was written with (#5014), in the canonical spelling
    assert ("      - record: r:core\n        expr: |\n          tenant:y > 1\n          unless on(tenant)\n"
            "          (user_state_filter{filter=\"maintenance\"} == 1)\n      - alert: A") in out
    again, problems = grd.sync_text(out, "p.yaml")
    assert again == out and problems == []


def test_sync_reports_a_missing_or_unknown_label():
    pack = _PACK.replace("@A@", "mute").replace("@B@", "sometimes").replace("          maintenance: mute\n", "")
    _, problems = grd.sync_text(pack, "p.yaml")
    assert any("alert A: missing label" in p for p in problems)
    assert any("alert B: maintenance='sometimes'" in p for p in problems)


def test_every_shipped_pack_is_already_a_fixed_point():
    """The committed packs are what the generator writes (the --check contract)."""
    packs = [p for p in grd._lib_consumer_read.tenant_rule_pack_files(_REPO / "rule-packs")
             if grd._pack(p) not in grd._lib_consumer_read.COMPILED_PACKS]
    assert len(packs) >= 10
    for p in packs:
        text = p.read_text(encoding="utf-8")
        out, problems = grd.sync_text(text, p.name)
        assert problems == [], problems
        assert out == text, f"{p.name} is stale: run scripts/tools/dx/generate_rulepack_derived.py"


# ── semantic check (alert + the records it reads) ────────────────────────────

class _RF:
    def __init__(self, rules):
        self.path = "x.yaml"
        self.documents = [{"groups": [{"name": "g", "rules": rules}]}]


def _alert(name, expr, value):
    return {"alert": name, "expr": expr,
            "labels": {"severity": "warning", "maintenance": value, "alert_source": "tenant"}}


def test_semantic_check_follows_recording_rules():
    rules = [{"record": "r:core", "expr": "tenant:y > 1\n" + TAIL},
             _alert("ViaCore", "r:core", "mute"),
             _alert("PageButMuted", "r:core", "page"),
             _alert("MuteButBare", "tenant:y > 1", "mute"),
             _alert("Unlabelled", "tenant:y > 1", None)]
    problems = grd.semantic_problems([_RF(rules)])
    assert not any("ViaCore" in p for p in problems)
    assert any("PageButMuted" in p and "hold 1" in p for p in problems)
    assert any("MuteButBare" in p and "hold 0" in p for p in problems)
    assert any("Unlabelled" in p for p in problems)


def test_a_record_may_carry_the_clause_under_mute_alerts_only():
    """#5014: a record held over time carries the clause so the window's events
    are not held; the alert keeps its own. A page alert reading it is refused."""
    rules = [{"record": "r:now", "expr": "y > 1\n" + TAIL},
             {"record": "r:held", "expr": "max_over_time(r:now[30m])"},
             _alert("Held", "r:held\n" + TAIL, "mute"),
             _alert("PageReadsHeld", "r:held", "page")]
    problems = grd.semantic_problems([_RF(rules)])
    assert not any("Held" in p and "PageReadsHeld" not in p for p in problems), problems
    assert any("PageReadsHeld" in p and "hold 1" in p for p in problems)


@pytest.mark.parametrize("selector", ['{__name__=~"r:held"}', '{__name__=~"r:h.*"}', '{tenant="t"}'])
def test_a_page_alert_with_an_unnamed_selector_is_refused_when_a_record_carries_the_clause(selector):
    """#5014 review: a regex or missing metric name may read the clause record,
    and the transitive count cannot follow it."""
    rules = [{"record": "r:now", "expr": "y > 1\n" + TAIL},
             {"record": "r:held", "expr": "max_over_time(r:now[30m])"},
             _alert("Held", "r:held\n" + TAIL, "mute"),
             _alert("PageByRegex", selector + " > 0", "page")]
    problems = grd.semantic_problems([_RF(rules)])
    assert any("PageByRegex" in p and "name no metric" in p for p in problems), problems
    # with no record carrying the clause the same selector is not refused for this
    rules[0] = {"record": "r:now", "expr": "y > 1"}
    rules[2] = _alert("Held", "y > 1\n" + TAIL, "mute")
    assert not any("name no metric" in p for p in grd.semantic_problems([_RF(rules)]))


def test_a_record_clause_in_the_middle_is_refused():
    rules = [{"record": "r:mid", "expr": "(y > 1\n" + TAIL + ") or z"},
             _alert("ReadsMid", "r:mid\n" + TAIL, "mute")]
    assert any("record r:mid" in p and "last operator" in p
               for p in grd.semantic_problems([_RF(rules)]))


# ── one spelling ─────────────────────────────────────────────────────────────

def test_tail_is_the_go_compilers_maintenance_tail():
    src = (_REPO / "components/threshold-exporter/app/pkg/config/custom_alert_compile.go"
           ).read_text(encoding="utf-8")
    m = re.search(r'const maintenanceTail = "((?:[^"\\]|\\.)*)"', src)
    assert m, "maintenanceTail const not found"
    assert m.group(1).encode().decode("unicode_escape") == TAIL
    for value, const in ((grd.MUTE, "maintenanceMute"), (grd.PAGE, "maintenancePage")):
        assert re.search(rf'{const}\s*=\s*"{value}"', src), const


# ── end to end, through da-read ──────────────────────────────────────────────

def test_check_passes_on_the_repo(da_read_env):
    assert grd.main(["--check"]) == 0


def test_check_fails_on_a_hand_edited_pack(da_read_env, tmp_path):
    rp = tmp_path / "rule-packs"
    shutil.copytree(_REPO / "rule-packs", rp)
    p = rp / "rule-pack-postgresql.yaml"
    text = p.read_text(encoding="utf-8")
    # A hand edit drops the clause of one mute alert.
    head, sep, rest = text.partition("      - alert: PostgreSQLRecentRestart\n")
    rest = rest.replace("          unless on(tenant)\n          (user_state_filter{filter=\"maintenance\"} == 1)\n", "", 1)
    p.write_text(head + sep + rest, encoding="utf-8")
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    # The generator puts it back; the check passes again.
    assert grd.main(["--rule-packs-dir", str(rp)]) == 0
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 0
    assert p.read_text(encoding="utf-8") == text


# ── shapes the text model must refuse rather than mis-rewrite (review F2/F3) ──

_ONE = """groups:
  - name: g
    rules:
      - alert: A
        expr: @EXPR@
        labels:
          severity: info
          maintenance: mute
"""


def test_a_multi_line_plain_scalar_is_refused_not_spliced():
    pack = _ONE.replace("@EXPR@", "(time() - x)\n          < 300")
    with pytest.raises(grd.ShapeError, match="multi-line plain scalar"):
        grd.sync_text(pack, "p.yaml")


@pytest.mark.parametrize("indicator", ["|2", ">-", ">"])
def test_other_block_scalar_styles_are_refused(indicator):
    pack = _ONE.replace("@EXPR@", indicator + "\n          tenant:x > 1")
    with pytest.raises(grd.ShapeError):
        grd.sync_text(pack, "p.yaml")


def test_inline_labels_are_refused_with_a_reason():
    pack = _ONE.replace("        labels:\n          severity: info\n          maintenance: mute\n",
                        "        labels: {severity: info, maintenance: mute}\n").replace("@EXPR@", "tenant:x > 1")
    with pytest.raises(grd.ShapeError, match="labels written inline"):
        grd.sync_text(pack, "p.yaml")


def test_only_a_label_key_counts_not_text_inside_a_label_value():
    pack = (_ONE.replace("@EXPR@", "tenant:x > 1")
            .replace("          maintenance: mute\n",
                     "          note: |\n            maintenance: page\n          maintenance: mute\n"))
    items = grd.parse_items(pack.split("\n"))
    assert items[0].label == "mute"


def test_a_near_miss_filter_value_is_refused():
    with pytest.raises(grd.ShapeError):
        grd.clause_count('x unless on(tenant) (user_state_filter{filter=~"mainten.+"} == 1)')


# ── check 4: selectors that reach the maintenance series (Prometheus' reading) ──

#: Spellings that select the maintenance series without the canonical clause:
#: the first from the review that retired check_maintenance_symmetry (#1200),
#: the rest from the review of a text check that replaced it — each passed
#: every other hook, and in a `page` alert muted it in a maintenance window
#: (promtool-verified by the reviewer).
_STRAY_SELECTORS = [
    'user_state_filter{filter=~"main.*"}',
    'user_state_filter{filter!="container_crashloop"}',
    '{__name__=~"user_state_.*", filter=~"main.*"}',
    '{__name__=~"user_state_.*", filter=`maintenance`}',
    "{__name__=~\"user_state_.*\", filter='maintenance'}",
    '{filter="maintenance"}',
    'user_state_filter',
]


_REDIS_CLUSTER_DOWN = (
    '      - alert: RedisClusterDown\n        expr: |\n'
    '          max by(tenant, da_cluster) (\n'
    f'            {_lib_tenant_read.read("redis_up")}\n'
    '            unless on(tenant, da_cluster, instance)\n'
    f'            {_lib_tenant_read.read("redis_sentinel_masters")}\n'
    '          ) == 0\n')


def _page_alert_muted_by(tmp_path, selector: str) -> Path:
    rp = tmp_path / "rule-packs"
    shutil.copytree(_REPO / "rule-packs", rp)
    p = rp / "rule-pack-redis.yaml"
    text = p.read_text(encoding="utf-8")
    old = _REDIS_CLUSTER_DOWN
    assert old in text, "fixture anchor moved: RedisClusterDown's expr"
    p.write_text(text.replace(
        old, f'{old}          unless on(tenant) ({selector} == 1)\n', 1), encoding="utf-8")
    return rp


def test_an_escaped_spelling_of_the_clause_is_the_clause(da_read_env, tmp_path, capsys):
    """#4264: `"mai\\x6etenance"` is "maintenance" once Prometheus' parser
    decodes it, so the clause is the canonical one — on a `page` alert it is
    a clause to remove (stale), not a stray selector; the check fails
    either way."""
    rp = _page_alert_muted_by(tmp_path, r'user_state_filter{filter="mai\x6etenance"}')
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "are stale" in capsys.readouterr().err


@pytest.mark.parametrize("selector", _STRAY_SELECTORS)
def test_a_page_alert_muted_by_any_spelling_fails_the_check(da_read_env, tmp_path, capsys, selector):
    rp = _page_alert_muted_by(tmp_path, selector)
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "could select the maintenance series outside the maintenance clause" in capsys.readouterr().err


def test_selecting_another_filter_by_name_passes(da_read_env, tmp_path):
    """Negative control: the same edit with a filter that is not maintenance."""
    rp = _page_alert_muted_by(tmp_path, 'user_state_filter{filter="container_crashloop"}')
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 0


def test_stray_selector_offsets_are_bytes_mapped_to_characters():
    """da-read reports byte offsets; a non-ASCII comment before the clause must
    not shift the containment test."""
    expr = "x # 註解\n" + TAIL
    start = expr.encode("utf-8").index(b"user_state_filter")
    hit = {"selector": grd.MAINTENANCE_SERIES, "start": start,
           "end": start + len(grd.MAINTENANCE_SERIES)}
    assert grd.stray_selector_problems([("p", "alert A", expr)], lambda exprs: [[hit]]) == []
    outside = "user_state_filter{filter=\"maintenance\"} > 0\n" + TAIL
    hit2 = {"selector": grd.MAINTENANCE_SERIES, "start": 0, "end": len(grd.MAINTENANCE_SERIES)}
    assert len(grd.stray_selector_problems([("p", "alert B", outside)], lambda exprs: [[hit2]])) == 1


# ── C-gen: tenant metadata annotations (#2566 / #1200 D-C) ────────────────────

META = grd.METADATA_ANNOTATIONS


def _meta_pack(labels: str, annotations: str | None) -> str:
    text = ("groups:\n- name: g\n  rules:\n  - alert: A\n    expr: up == 0\n"
            f"    labels:\n{labels}")
    if annotations is not None:
        text += f"    annotations:\n{annotations}"
    return text + ("  - alert: B\n    expr: up == 1\n    labels:\n      maintenance: page\n"
                   "      alert_source: tenant\n")


_TENANT = ('      maintenance: page\n      alert_source: tenant\n'
           '      tenant: "{{ $labels.tenant }}"\n')


def _meta_lines(indent: int = 6, **override) -> str:
    vals = {**META, **override}
    return "".join(f'{" " * indent}{k}: "{v}"\n' for k, v in vals.items())


def _annotations_of(text: str, alert: str = "A") -> dict:
    import yaml
    for r in yaml.safe_load(text)["groups"][0]["rules"]:
        if r.get("alert") == alert:
            return r.get("annotations") or {}
    raise AssertionError(alert)


def test_a_tenant_alert_gets_the_three_annotations():
    new, problems = grd.sync_text(_meta_pack(_TENANT, '      summary: "x"\n'), "p")
    assert problems == []
    ann = _annotations_of(new)
    assert {k: ann[k] for k in META} == META and ann["summary"] == "x"


def test_an_alert_without_annotations_gets_a_block():
    new, _ = grd.sync_text(_meta_pack(_TENANT, None), "p")
    assert _annotations_of(new) == META
    assert "maintenance: page" in new.split("- alert: B")[1]  # the next item is untouched


def test_a_hand_edited_template_is_put_back():
    text = _meta_pack(_TENANT, '      summary: "x"\n' + _meta_lines(owner="team-x"))
    new, _ = grd.sync_text(text, "p")
    assert _annotations_of(new)["owner"] == META["owner"]


def test_an_alert_that_shows_no_tenant_loses_them():
    labels = "      maintenance: page\n      alert_source: tenant\n"           # no tenant label
    new, _ = grd.sync_text(_meta_pack(labels, '      summary: "x"\n' + _meta_lines()), "p")
    assert set(_annotations_of(new)) == {"summary"}


def test_a_platform_alert_shows_no_tenant_metadata():
    """The platform pack is never written here (#1273: a tenant pack alert is
    always alert_source=tenant), so the platform half of wants_metadata is
    asked directly."""
    assert not grd.wants_metadata({"tenant": "{{ $labels.tenant }}", "alert_source": "platform"})
    assert grd.wants_metadata({"tenant": "{{ $labels.tenant }}", "alert_source": "tenant"})


@pytest.mark.parametrize("labels", [
    "      maintenance: page\n      tenant: x\n",                              # missing
    "      maintenance: page\n      alert_source: platform\n      tenant: x\n",  # the other side's
])
def test_alert_source_tenant_is_written_and_is_a_fixed_point(labels):
    """#1273: every tenant pack alert gets `alert_source: tenant` right after
    its maintenance label; a wrong value is rewritten in place."""
    new, problems = grd.sync_text(_meta_pack(labels, None), "p")
    assert problems == []
    a_labels = new.split("- alert: B")[0].split("labels:\n", 1)[1].split("    annotations:")[0]
    assert a_labels.startswith("      maintenance: page\n      alert_source: tenant\n"), a_labels
    assert a_labels.count("alert_source") == 1
    assert grd.sync_text(new, "p")[0] == new


def test_semantic_check_wants_alert_source_tenant():
    """#1273: read the way Prometheus reads it — the compiled pack included,
    which this tool never writes."""
    rules = [_alert("Missing", "tenant:y > 1", "page"), _alert("Platform", "tenant:y > 1", "page")]
    del rules[0]["labels"]["alert_source"]
    rules[1]["labels"]["alert_source"] = "platform"
    problems = grd.semantic_problems([_RF(rules)])
    assert any("Missing" in p and "alert_source=None" in p for p in problems), problems
    assert any("Platform" in p and "alert_source='platform'" in p for p in problems), problems


def test_metadata_sync_is_a_fixed_point_and_leaves_right_lines_in_place():
    text = _meta_pack(_TENANT, '      summary: "x"\n\n' + _meta_lines() + '      other: "y"\n')
    new, _ = grd.sync_text(text, "p")
    assert new == text
    again, _ = grd.sync_text(grd.sync_text(_meta_pack(_TENANT, None), "p")[0], "p")
    assert again == grd.sync_text(_meta_pack(_TENANT, None), "p")[0]


def test_check_fails_when_one_annotation_is_dropped(da_read_env, tmp_path, capsys):
    rp = tmp_path / "rule-packs"
    shutil.copytree(_REPO / "rule-packs", rp)
    p = rp / "rule-pack-redis.yaml"
    text = p.read_text(encoding="utf-8")
    head, sep, rest = text.partition("      - alert: RedisDown\n")
    owner = f'          owner: "{META["owner"]}"\n'
    assert owner in rest
    p.write_text(head + sep + rest.replace(owner, "", 1), encoding="utf-8")
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert grd.main(["--rule-packs-dir", str(rp)]) == 0
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 0


def test_semantic_check_judges_the_compiled_pack_too():
    """The custom-alerts pack is never written, only checked: a compiler that
    stops emitting the annotations is caught on the loaded rules."""
    class RF:
        path = "rule-pack-custom-alerts.yaml"
        documents = [{"groups": [{"rules": [{
            "alert": "CustomRecipeSilent", "expr": "x",
            "labels": {"tenant": "{{ $labels.tenant }}", "maintenance": "page"},
            "annotations": {"summary": "s"}}]}]}]
    problems = grd.semantic_problems([RF()], selectors_of=lambda exprs: [[] for _ in exprs])
    assert any("shows the tenant's metadata" in p for p in problems), problems


# ── the writer's net: a rewrite changes nothing but the derived parts ─────────
# Shapes from the C-gen adversarial review (#2566): each was written with rc 0
# and passed --check and promtool while it silently changed another value.

def _pack_with(tmp_path, group: str) -> Path:
    rp = tmp_path / "rule-packs"
    shutil.copytree(_REPO / "rule-packs", rp)
    p = rp / "rule-pack-redis.yaml"
    p.write_text(p.read_text(encoding="utf-8").rstrip("\n") + "\n" + group, encoding="utf-8")
    return rp


_GROUP_HEAD = ("  - name: review-shapes\n    rules:\n      - alert: ReviewShape\n"
               "        expr: up == 0\n        labels:\n          maintenance: page\n"
               "          tenant: \"{{ $labels.tenant }}\"\n        annotations:\n")


def _loaded_annotations(rp: Path) -> dict:
    import yaml
    for g in yaml.safe_load((rp / "rule-pack-redis.yaml").read_text(encoding="utf-8"))["groups"]:
        for r in g["rules"]:
            if r.get("alert") == "ReviewShape":
                return r["annotations"]
    raise AssertionError("ReviewShape not found")


def test_a_metadata_key_spelled_over_two_lines_is_replaced_whole(da_read_env, tmp_path):
    rp = _pack_with(tmp_path, _GROUP_HEAD +
                    "          summary: hello world\n"
                    "          runbook_url: https://example.com/a\n"
                    "            /b\n")
    assert grd.main(["--rule-packs-dir", str(rp)]) == 0
    ann = _loaded_annotations(rp)
    assert ann["summary"] == "hello world"          # was 'hello world /b'
    assert {k: ann[k] for k in META} == META
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 0


def test_a_quoted_metadata_key_is_the_same_key(da_read_env, tmp_path):
    rp = _pack_with(tmp_path, _GROUP_HEAD + '          summary: "s"\n          "tier": "gold"\n')
    assert grd.main(["--rule-packs-dir", str(rp)]) == 0  # was: a duplicate key, file left unloadable
    assert _loaded_annotations(rp)["tier"] == META["tier"]


def test_a_rewrite_that_would_change_another_value_is_not_written(da_read_env, tmp_path):
    """A keep-chomp (`|+`) last annotation: inserting after it would drop its
    trailing newline. The net refuses the write and leaves the file as it was."""
    rp = _pack_with(tmp_path, _GROUP_HEAD + "          summary: |+\n            keep trailing\n\n")
    before = (rp / "rule-pack-redis.yaml").read_text(encoding="utf-8")
    assert grd.main(["--rule-packs-dir", str(rp)]) == 2
    assert (rp / "rule-pack-redis.yaml").read_text(encoding="utf-8") == before


def test_rewrite_problems_ignores_only_the_derived_parts():
    old = "groups:\n- name: g\n  rules:\n  - alert: A\n    expr: up == 0\n    annotations:\n      summary: a\n"
    new = old.replace("summary: a\n", 'summary: a\n      owner: "x"\n')
    assert grd.rewrite_problems(old, new, "rule-pack-x.yaml") == []
    assert grd.rewrite_problems(old, old.replace("summary: a", "summary: b"), "rule-pack-x.yaml")


def test_a_rewrite_that_would_change_a_group_label_is_not_written(da_read_env, tmp_path):
    """Second review round: text inside a group-label block scalar that looks
    like an alert was 'completed' by the writer, changing the label every alert
    of the group carries. The net compares group keys too."""
    group = ("  - name: advG\n    labels:\n      note: |\n        - alert: Phantom\n"
             "          expr: up\n          labels:\n            tenant: x\n"
             "            maintenance: page\n    rules:\n      - alert: AdvReal\n"
             "        expr: up == 0\n        labels:\n          maintenance: page\n")
    rp = _pack_with(tmp_path, group)
    before = (rp / "rule-pack-redis.yaml").read_text(encoding="utf-8")
    assert grd.main(["--rule-packs-dir", str(rp)]) == 2
    assert (rp / "rule-pack-redis.yaml").read_text(encoding="utf-8") == before


# ── #3678: the two gaps #3651's adversarial review found ────────────────────
# tests/rulepacks/maintenance-derived-gaps_test.yaml is the promtool proof
# that each shape breaks the maintenance contract; these pin that --check
# refuses them (and only them).

def _page_alert_reading(tmp_path, tail: str) -> Path:
    rp = tmp_path / "rule-packs"
    shutil.copytree(_REPO / "rule-packs", rp)
    p = rp / "rule-pack-redis.yaml"
    text = p.read_text(encoding="utf-8")
    old = _REDIS_CLUSTER_DOWN
    assert old in text, "fixture anchor moved: RedisClusterDown's expr"
    p.write_text(text.replace(old, f'{old.rstrip()} {tail}\n', 1),
                 encoding="utf-8")
    return rp


@pytest.mark.parametrize("tail", [
    'and on(tenant) ALERTS{alertname="RedisMemoryHigh"}',
    'and on(tenant) ALERTS_FOR_STATE',
    'and on(tenant) {__name__=~"ALERTS.*"}',
])
def test_a_rule_reading_alert_series_fails_the_check(da_read_env, tmp_path, capsys, tail):
    rp = _page_alert_reading(tmp_path, tail)
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "the series of firing alerts" in capsys.readouterr().err


def test_reading_another_series_the_same_way_passes(da_read_env, tmp_path):
    """Negative control: same join, a series that is not an alert's."""
    rp = _page_alert_reading(tmp_path, f'and on(tenant) {_lib_tenant_read.read("redis_up")}')
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 0


_MUTE_GROUP = ("  - name: f2-shape\n    rules:\n      - alert: F2Shape\n        expr: |\n"
               "          {lhs}\n          unless on(tenant)\n"
               "          (user_state_filter{{filter=\"maintenance\"}} == 1)\n"
               "        labels:\n          maintenance: mute\n          alert_source: tenant\n")


@pytest.mark.parametrize("lhs", [
    # #4137: a tenant exporter's family — `up` of a job other than the
    # tenant exporters' carries no tenant, which would drop it on its own
    'sum without(tenant) (clickhouse_up == 0)',
    'sum(clickhouse_up == 0) > 0',
    'max by(job) (clickhouse_up) == 0',
])
def test_a_mute_clause_whose_left_side_dropped_tenant_fails_the_check(da_read_env, tmp_path, capsys, lhs):
    rp = _pack_with(tmp_path, _MUTE_GROUP.format(lhs=lhs))
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "drops `tenant`" in capsys.readouterr().err


def test_a_mute_clause_whose_left_side_keeps_tenant_passes(da_read_env, tmp_path):
    """Negative control: the aggregation keeps `tenant`."""
    rp = _pack_with(tmp_path, _MUTE_GROUP.format(
        lhs=f'max by(tenant) ({_lib_tenant_read.read("clickhouse_up")}) == 0'))
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 0


def test_a_mute_clause_over_a_metric_scraped_without_tenant_fails_the_check(da_read_env, tmp_path, capsys):
    """#4137: `up` of a platform job carries no tenant, so the clause never
    matches it — the reader is told the scrape, not only the parse tree."""
    rp = _pack_with(tmp_path, _MUTE_GROUP.format(lhs='up{job="threshold-exporter"} == 0'))
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "drops `tenant`" in capsys.readouterr().err


def test_a_left_side_the_parse_tree_cannot_prove_is_refused():
    expr = "x" + "\n" + TAIL
    end = len(expr.encode("utf-8"))
    unknown = grd.clause_flow_problems([("p", "alert A", expr)],
                                       lambda exprs: [[{"op": "unless", "start": 0, "end": end, "lhs": "unknown"}]])
    assert unknown and "cannot prove" in unknown[0]
    missing = grd.clause_flow_problems([("p", "alert A", expr)], lambda exprs: [[]])
    assert missing and "no `unless on(tenant)`" in missing[0]
    kept = grd.clause_flow_problems([("p", "alert A", expr)],
                                    lambda exprs: [[{"op": "unless", "start": 0, "end": end, "lhs": "kept"}]])
    assert kept == []


_RECORD_HIDES = ("  - name: f2-via-record\n    rules:\n"
                 "      - record: job:f2probe_up:min\n        expr: min by(job) (up{job=\"clickhouse\"})\n"
                 "      - alert: F2ViaRecord\n        expr: |\n          job:f2probe_up:min == 0\n"
                 "          unless on(tenant)\n          (user_state_filter{filter=\"maintenance\"} == 1)\n"
                 "        labels:\n          maintenance: mute\n")


def test_a_record_cannot_hide_a_dropped_tenant(da_read_env, tmp_path, capsys):
    """Review of #3678: the F2 shape moved one rule away (the record drops
    tenant, the alert's clause reads the record)."""
    rp = _pack_with(tmp_path, _RECORD_HIDES)
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "drops `tenant`" in capsys.readouterr().err


def test_a_union_with_a_dropped_side_fails_the_check(da_read_env, tmp_path, capsys):
    rp = _pack_with(tmp_path, _MUTE_GROUP.format(
        lhs='(up{job="clickhouse"} == 0 or sum(up{job="clickhouse"}) == 0)'))
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "drops `tenant`" in capsys.readouterr().err


_RECORD_EMPTIES = ("  - name: f2-record-labels\n    rules:\n"
                   "      - record: tenant:f2probe_up:min\n        expr: min by(tenant) (up{job=\"clickhouse\"})\n"
                   "        labels:\n          tenant: \"\"\n"
                   "      - alert: F2RecordLabels\n        expr: |\n          tenant:f2probe_up:min == 0\n"
                   "          unless on(tenant)\n          (user_state_filter{filter=\"maintenance\"} == 1)\n"
                   "        labels:\n          maintenance: mute\n")


def test_a_record_whose_labels_remove_tenant_fails_the_check(da_read_env, tmp_path, capsys):
    """CodeRabbit on #3690: a recording rule's own `labels: {tenant: ""}`
    removes tenant from every series it writes, whatever its expr keeps."""
    rp = _pack_with(tmp_path, _RECORD_EMPTIES)
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert "drops `tenant`" in capsys.readouterr().err


_GROUP_LABELS = ("  - name: f2-group-labels\n    labels:\n      tenant: \"\"\n    rules:\n"
                 "      - record: tenant:f2group_up:min\n        expr: min by(tenant) (up{{job=\"clickhouse\"}})\n{rule_labels}"
                 "      - alert: F2GroupLabels\n        expr: |\n          tenant:f2group_up:min == 0\n"
                 "          unless on(tenant)\n          (user_state_filter{{filter=\"maintenance\"}} == 1)\n"
                 "        labels:\n          maintenance: mute\n")


@pytest.mark.parametrize("rule_labels,said", [
    ("", "drops `tenant`"),                                    # the group's "" removes tenant
    # the rule's own label wins — and a literal is no series' value (#4098:
    # a recording rule's labels are no template), so it is not proven
    ("        labels:\n          tenant: t1\n", "cannot prove"),
])
def test_group_labels_reach_the_record_under_the_rules_own(da_read_env, tmp_path, capsys,
                                                           rule_labels, said):
    """CodeRabbit on #3690: Prometheus writes a group's `labels:` on every
    series its rules write, the rule's own labels taking precedence."""
    rp = _pack_with(tmp_path, _GROUP_LABELS.format(rule_labels=rule_labels))
    assert grd.main(["--check", "--rule-packs-dir", str(rp)]) == 1
    assert said in capsys.readouterr().err


# ── #3981: every rewrite judged before the first is written ──────────────────

_CLAUSE = '          unless on(tenant)\n          (user_state_filter{filter="maintenance"} == 1)\n'


def test_a_refused_pack_leaves_the_earlier_stale_one_alone(da_read_env, tmp_path, capsys):
    """Two stale packs, the later one this process's stdin (refused before it
    is replaced): rc 2, one line naming it, and the earlier pack keeps its
    bytes — the rewrite used to happen pack by pack, inside the read loop."""
    import os
    rp = tmp_path / "rule-packs"
    shutil.copytree(_REPO / "rule-packs", rp)
    first, second = rp / "rule-pack-clickhouse.yaml", rp / "rule-pack-redis.yaml"
    for p in (first, second):
        text = p.read_text(encoding="utf-8")
        assert _CLAUSE in text, p
        p.write_text(text.replace(_CLAUSE, "", 1), encoding="utf-8")
    before = first.read_bytes()
    saved = os.dup(0)
    try:
        with open(second, "rb") as fh:
            os.dup2(fh.fileno(), 0)
        with pytest.raises(SystemExit) as exc:
            grd.main(["--rule-packs-dir", str(rp)])
    finally:
        os.dup2(saved, 0)
        os.close(saved)
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert str(second) in err and "--rule-packs-dir" in err, err
    assert len(err.strip().splitlines()) == 1, err
    assert first.read_bytes() == before


def test_a_clause_on_one_side_of_an_or_is_refused():
    """#4264: `a or b unless M` is `a or (b unless M)` — the clause mutes `b`
    only. The text scan took the trailing clause for the whole expr's; the
    parse tree says where it binds, and anywhere but the root is refused."""
    with pytest.raises(grd.ShapeError, match="not the whole expr's last operator"):
        grd.derive_expr("tenant:a or tenant:b\n" + TAIL, mute=True)
