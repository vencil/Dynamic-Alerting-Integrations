"""PromQL text does not reach a text scan under `scripts/tools/` (#4264) — an
AST ratchet on "PromQL is read by da-read, never by scanning its text".

The analysis is `_promql_text_flow.py` (its docstring says what a source, a
sink and a propagation are). Every place PromQL text reaches a scan today is a
row of `ALLOWED`, with its count and the reason the text is not read as
structure there. A finding is keyed (file, qualname of the function where the
text enters, sink kind — naming the function the scan is in when it is not
this one), with a count: one more is red, one fewer is red (shrink the row).
A new scan is fixed by asking da-read (`_lib_consumer_read.promql_shape*`,
`shape_metric_names`, `promql_canonical`); only a scan that does not read
structure (whitespace for a message, a number literal the tree carries no
value for) becomes a row, with its reason.

⚠️ WHAT IT CANNOT CATCH — each pinned by a `test_known_miss_*` below, so that
the day the analysis learns one, the test (and this list) has to change:
  * PromQL under any key but `expr` (`query`, `filter`, a `presence` list)
    that is never passed to a da-read reader;
  * PromQL in raw file text (a pack's YAML read as a string);
  * text kept on an attribute other than `.expr` (`self.q = r["expr"]`), in a
    global, or reached through `getattr`, `functools.partial`, a callback or a
    function passed as a value; class instantiation (`__init__`);
  * calls into modules outside `scripts/tools/`;
  * a name used once for a parse tree and once for a rule loses the rule's
    `expr` as a source (a tree flag holds for the whole function);
  * scans not in the sink list: `ord`, a str predicate (`isupper`) over the
    characters, a dict dispatch on a slice.
"""
from __future__ import annotations

import collections
import pathlib
import sys
import textwrap

import pytest

HERE = pathlib.Path(__file__).resolve().parent
for _p in (HERE, HERE.parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import _promql_text_flow as flow  # noqa: E402
from _tree import repo_files  # noqa: E402

REPO = HERE.parents[1]
ROOT = "scripts/tools/"

_DISPLAY = ("an excerpt cut at the node's start/end, whitespace collapsed for a message: "
            "nothing is read off it")

#: (file, qualname, sink) -> (count, why the text is not read as structure)
ALLOWED: "dict[tuple[str, str, str], tuple[int, str]]" = {
    ("scripts/tools/lint/check_exporter_capture.py", "capture_findings",
     "str.split in scripts/tools/lint/check_exporter_capture.py:_spelling"): (2, _DISPLAY),
    ("scripts/tools/lint/check_leftouterjoin_enrichment.py", "expr_violations",
     "str.split in scripts/tools/lint/check_leftouterjoin_enrichment.py:tree_violations"): (1, _DISPLAY),
    ("scripts/tools/lint/check_leftouterjoin_enrichment.py", "rule_violations",
     "str.split in scripts/tools/lint/check_leftouterjoin_enrichment.py:tree_violations"): (2, _DISPLAY),
    ("scripts/tools/lint/check_critical_tier_twins.py", "_expr_problems",
     "in-literal in scripts/tools/lint/check_critical_tier_twins.py:_renamed"): (
        2, "the first byte of a name matcher cut at its start/end: whether the author wrote the "
           "name bare or quoted, kept by the rewrite — the tree has the name, not its spelling"),
    ("scripts/tools/ops/onboard_platform.py", "extract_threshold_candidates",
     "in in scripts/tools/ops/migrate_rule.py:_plain_number"): (
        1, "a number literal cut at its node's start/end: the tree carries no number values"),
    ("scripts/tools/ops/onboard_platform.py", "extract_threshold_candidates",
     "==literal in scripts/tools/ops/migrate_rule.py:_plain_number"): (
        1, "a number literal cut at its node's start/end: the tree carries no number values"),
}


def _scan(root: pathlib.Path, files) -> "dict[tuple, list[flow.Finding]]":
    out: "dict[tuple, list]" = collections.defaultdict(list)
    for f in flow.analyse(root, files):
        out[f.key].append(f)
    return out


@pytest.fixture(scope="module")
def found():
    files = [p for p in repo_files(".py") if p.relative_to(REPO).as_posix().startswith(ROOT)]
    assert len(files) > 200, f"only {len(files)} files under {ROOT}: the scan is not reading the tree"
    return _scan(REPO, files)


def test_promql_text_reaches_no_new_scan(found):
    more = {k: [f"line {x.line}" for x in v] for k, v in found.items()
            if len(v) > ALLOWED.get(k, (0, ""))[0]}
    assert not more, (
        "PromQL text reaches a text scan (#4264) — read it with da-read "
        "(_lib_consumer_read.promql_shape*, shape_metric_names, promql_canonical) instead; only a "
        "scan that reads no structure goes into ALLOWED, with its reason:\n"
        + "\n".join(f"  {k[0]} {k[1]}: {k[2]} ({', '.join(v)})" for k, v in sorted(more.items())))


def test_every_allowed_row_is_still_needed(found):
    stale = {k: (len(found.get(k, [])), n) for k, (n, _why) in ALLOWED.items()
             if len(found.get(k, [])) != n}
    assert not stale, ("ALLOWED rows whose count no longer matches the tree (found, allowed) — "
                       "shrink or drop them:\n" + "\n".join(f"  {k}: {v}" for k, v in stale.items()))


def test_every_allowed_row_says_why():
    assert all(n > 0 and why.strip() for n, why in ALLOWED.values())


# ── what it finds, on small trees ───────────────────────────────────────────

_SHAPE = 'MARK = 1\n_SHAPE_KEYS = {"paren": ("expr",), "selector": (), "binary": ()}\n'


def _tree(tmp_path, **modules):
    tools = tmp_path / "scripts" / "tools"
    tools.mkdir(parents=True)
    (tools / "_lib_consumer_read.py").write_text(
        _SHAPE + "def promql_shape(exprs):\n    return []\n", encoding="utf-8")
    for name, src in modules.items():
        (tools / f"{name}.py").write_text(textwrap.dedent(src), encoding="utf-8")
    return sorted(_scan(tmp_path, sorted(tools.glob("*.py"))))


_FOUND = {
    "direct": """
        import re
        def f(rule):
            return re.search(r"by *\\(", rule["expr"])
    """,
    "collected_then_scanned": """
        import re
        def f(groups):
            found = []
            for g in groups:
                for r in g["rules"]:
                    found.append((r["alert"], r["expr"]))
            for name, expr in found:
                if re.search("x", expr):
                    print(name)
    """,
    "stored_by_key": """
        def f(rules):
            by = {}
            for r in rules:
                by[r["alert"]] = r["expr"]
            return [k for k, e in by.items() if "absent(" in e]
    """,
    "yielded": """
        import re
        def each(rules):
            for r in rules:
                yield r["expr"]
        def f(rules):
            return [e for e in each(rules) if re.search("offset", e)]
    """,
    "in_a_lambda": """
        def f(rules):
            return sorted(rules, key=lambda r: r["expr"].count("("))
    """,
    "through_self": """
        import re
        class C:
            def run(self, rules):
                for r in rules:
                    self.check(r["expr"])
            def check(self, expr):
                return re.findall("[a-z]+", expr)
    """,
    "nested_helper": """
        def f(rules):
            def bad(expr):
                return "group_left" in expr
            return [r for r in rules if bad(r["expr"])]
    """,
    "closure": """
        def f(rule):
            expr = rule["expr"]
            def has(tok):
                return tok in expr
            return has("on(")
    """,
    "zipped_with_trees": """
        import re
        from _lib_consumer_read import promql_shape
        def f(rules):
            exprs = [r["expr"] for r in rules]
            for e, tree in zip(exprs, promql_shape(exprs)):
                if re.search("x", e):
                    print(tree)
    """,
    "a_documents_kind_is_no_tree": """
        import re
        def f(docs):
            for doc in docs:
                if doc.get("kind") != "PrometheusRule":
                    continue
                for r in doc["spec"]["groups"][0]["rules"]:
                    re.search("without", r["expr"])
    """,
    "a_reader_argument": """
        import _lib_consumer_read
        def f(expr):
            _lib_consumer_read.promql_shape([expr])
            return "by (" in expr
    """,
    "a_byte_against_literals": """
        def f(rule, node):
            return rule["expr"].encode()[node["start"]:node["end"]][:1] in (b'"', b"'")
    """,
    "compared_with_bytes": """
        def f(rule):
            return rule["expr"].encode()[:1] == b"("
    """,
    "fnmatch": """
        import fnmatch
        def f(rule):
            return fnmatch.fnmatch(rule["expr"], "*rate*")
    """,
    "a_helper_in_another_module": """
        import other
        def f(rule):
            return other.scan(rule["expr"])
    """,
}


@pytest.mark.parametrize("name", sorted(_FOUND))
def test_a_scan_is_found(tmp_path, name):
    extra = {"other": "import re\ndef scan(t):\n    return re.findall('x', t)\n"}
    keys = _tree(tmp_path, probe=_FOUND[name], **extra)
    assert any(k[0].endswith("/probe.py") for k in keys), keys


def test_a_helper_is_reported_where_the_text_enters_not_in_the_helper(tmp_path):
    keys = _tree(tmp_path, other="import re\ndef scan(t):\n    return re.findall('x', t)\n",
                 a="import other\ndef f(r):\n    return other.scan(r['expr'])\n",
                 b="import other\ndef g(r):\n    return other.scan(r['expr'])\n")
    assert [(k[0].rsplit("/", 1)[-1], k[1]) for k in keys] == [("a.py", "f"), ("b.py", "g")], keys
    assert all(k[2] == "re.findall in scripts/tools/other.py:scan" for k in keys), keys


_CLEAN = {
    "membership_in_a_collection": """
        def f(rules, candidate):
            exprs = [r["expr"] for r in rules]
            return candidate in exprs, exprs.count(candidate), exprs.index(candidate)
    """,
    "a_tree_walker": """
        def walk(node):
            kind = node["kind"]
            if kind == "paren":
                return walk(node["expr"])
            return kind == "selector"
        def f(trees):
            return [walk(t) for t in trees]
    """,
    "a_dict_literals_other_key": """
        def parse(expr, name):
            return {"expr": expr, "name": name}
        def f(rule, name):
            parsed = parse(rule["expr"], name)
            return parsed["name"].endswith("_total")
    """,
    "a_tree_from_a_reader": """
        from _lib_consumer_read import promql_shape
        def f(rule):
            (tree,) = promql_shape([rule["expr"]])
            return tree["expr"]["kind"] == "paren"
    """,
}


@pytest.mark.parametrize("name", sorted(_CLEAN))
def test_no_scan_is_found(tmp_path, name):
    assert _tree(tmp_path, probe=_CLEAN[name]) == []


_KNOWN_MISSES = {
    "another_key": """
        def f(target):
            return "rate(" in target["query"]
    """,
    "an_attribute": """
        import re
        class C:
            def __init__(self, rule):
                self.q = rule["expr"]
            def scan(self):
                return re.search("x", self.q)
    """,
    "getattr_dispatch": """
        import re
        def f(rule):
            return getattr(re, "search")("x", rule["expr"])
    """,
    "a_character_predicate": """
        def f(rule):
            return [c for c in rule["expr"] if c.isupper()]
    """,
}


@pytest.mark.parametrize("name", sorted(_KNOWN_MISSES))
def test_known_miss(tmp_path, name):
    """Listed in the module docstring: if one of these starts being found,
    update the docstring and move the case to _FOUND."""
    assert _tree(tmp_path, probe=_KNOWN_MISSES[name]) == []
