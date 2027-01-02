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
  * a name used once for a parse tree and once for a rule, or a helper one
    caller hands a tree and another a rule, loses the rule's `expr` as a
    source (a tree flag holds for the whole function, and for a parameter in
    every call);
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

_NUMBER = "a number literal cut at its node's start/end: the tree carries no number values"
_DISPLAY = ("an excerpt cut at the node's start/end, whitespace collapsed for a message: "
            "nothing is read off it")

#: (file, qualname, sink) -> (count, why the text is not read as structure)
ALLOWED: "dict[tuple[str, str, str], tuple[int, str]]" = {
    ("scripts/tools/lint/check_exporter_capture.py", "capture_findings",
     "str.split in scripts/tools/lint/check_exporter_capture.py:_spelling"): (3, _DISPLAY),
    ("scripts/tools/lint/check_metadata_annotations.py", "expr_violations",
     "str.split in scripts/tools/lint/check_metadata_annotations.py:tree_violations"): (1, _DISPLAY),
    ("scripts/tools/lint/check_metadata_annotations.py", "rule_violations",
     "str.split in scripts/tools/lint/check_metadata_annotations.py:tree_violations"): (2, _DISPLAY),
    ("scripts/tools/lint/check_critical_tier_twins.py", "_expr_problems",
     "in-literal in scripts/tools/lint/check_critical_tier_twins.py:_renamed"): (
        2, "the first byte of a name matcher cut at its start/end: whether the author wrote the "
           "name bare or quoted, kept by the rewrite — the tree has the name, not its spelling"),
    ("scripts/tools/ops/_rule_share.py", "version", "re.sub"): (
        1, "the list of namespaces this module itself wrote after its own series' name, taken out of a "
           "hash: nothing is read off it"),
    ("scripts/tools/ops/_rule_verify.py", "_of_report", "str.replace"): (
        1, "CR LF as the report's CSV reader gives it back: the whole text is looked up, no part is read"),
    **{(path, qual, f"{sink} in scripts/tools/ops/migrate_rule.py:_plain_number"): (1, _NUMBER)
       for path, qual in (("scripts/tools/ops/onboard_platform.py", "extract_threshold_candidates"),
                          ("scripts/tools/ops/migrate_rule.py", "parse_expr"))
       for sink in ("in", "==literal")},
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
    # more than allowed is test_promql_text_reaches_no_new_scan's finding
    stale = {k: (len(found.get(k, [])), n) for k, (n, _why) in ALLOWED.items()
             if len(found.get(k, [])) < n}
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
    "a_tuple_slot_past_the_second": """
        import re
        def check(rows):
            return [r for r in rows if re.search("x", r[3])]
        def f(rules):
            return check([(1, 2, 3, r["expr"]) for r in rules])
    """,
    "a_constant_key_handed_to_a_helper": """
        def check(d):
            return "by (" in d["q"]
        def f(rule):
            return check({"q": rule["expr"], "name": rule["alert"]})
    """,
    "returned_by_a_helper": """
        def norm(e):
            return e.strip()
        def f(rule):
            return norm(rule["expr"]).startswith("sum")
    """,
    "returned_through_a_tuple_slot": """
        def pick(pair):
            return pair
        def f(rule):
            name, e = pick((rule["alert"], rule["expr"]))
            return e.startswith("sum")
    """,
    "collected_with_setdefault": """
        def f(rules):
            by = {}
            for r in rules:
                by.setdefault(r["alert"], []).append(r["expr"])
            return [e for es in by.values() for e in es if "or" in e]
    """,
    "a_closure_returning_the_text": """
        def f(rule):
            expr = rule["expr"]
            def get():
                return expr
            return get().split()
    """,
    "after_a_starred_target": """
        import re
        def f(rules):
            for *_, e in [(1, 2, r["expr"]) for r in rules]:
                re.search("x", e)
    """,
    "canonical_print": """
        import _lib_consumer_read
        def f(exprs):
            return [c for c in _lib_consumer_read.promql_canonical(exprs) if c.startswith("sum")]
    """,
    "a_regex_keyword_argument": """
        import re
        def f(rule):
            return re.search("x", string=rule["expr"])
    """,
    "another_key_handed_to_a_reader": """
        import _lib_consumer_read
        def f(targets):
            _lib_consumer_read.promql_shape([t["query"] for t in targets])
            return [t for t in targets if "rate(" in t["query"]]
    """,
    "a_parameter_a_helper_hands_to_a_reader": """
        import _lib_consumer_read
        def read(exprs):
            return _lib_consumer_read.promql_shape(exprs)
        def f(targets):
            qs = [t["query"] for t in targets]
            read(qs)
            return [q for q in qs if q.endswith(")")]
    """,
    "text_beside_a_tree_in_one_list": """
        from _lib_consumer_read import promql_shape
        def f(rule):
            node = promql_shape([rule["expr"]])[0]
            values = [node, rule["expr"]]
            return values[1][0] == "x"
    """,
    "text_beside_a_tree_through_a_str_method": """
        from _lib_consumer_read import promql_shape
        def f(rule):
            node = promql_shape([rule["expr"]])[0]
            values = [node, rule["expr"]]
            return values[1].strip().startswith("x")
    """,
    "a_method_of_a_local_instance_that_scans": """
        class C:
            def match(self, expr):
                return expr.startswith("rate(")
        def f(rule):
            obj = C()
            return obj.match(rule["expr"])
    """,
    "a_keyword_reader_argument": """
        import _lib_consumer_read
        def f(row):
            q = row["query"]
            _lib_consumer_read.promql_shape(exprs=[q])
            return "rate(" in q
    """,
    "a_tuple_slot_past_max_path": """
        def check(items):
            return [e.split() for e in items]
        def f(r):
            return check((0, 1, 2, 3, r["expr"]))
    """,
    "a_classmethod_called_on_its_class": """
        class C:
            @classmethod
            def check(cls, e):
                return e.split()
        def f(r):
            return C.check(r["expr"])
    """,
    "an_import_alias_local_to_its_function": """
        def f(r):
            import scanner as h
            return h.scan(r["expr"])
        def g(r):
            import passthrough as h
            return h.scan(r["expr"])
    """,
    "a_local_from_import_over_a_module_def": """
        def scan(text):
            return text
        def f(rule):
            from scanner import scan
            return scan(rule["expr"])
    """,
    "a_pattern_handed_in": """
        def f(pat, rule):
            return pat.search(rule["expr"])
    """,
    "a_helper_in_another_module": """
        import other
        def f(rule):
            return other.scan(rule["expr"])
    """,
}


@pytest.mark.parametrize("name", sorted(_FOUND))
def test_a_scan_is_found(tmp_path, name):
    extra = {"other": "import re\ndef scan(t):\n    return re.findall('x', t)\n",
             "scanner": "def scan(t):\n    return t.split()\n",
             "passthrough": "def scan(t):\n    return t\n"}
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
    "a_tree_child_read_through_a_name": """
        def walk(node):
            kind = node["kind"]
            if kind == "paren":
                inner = node["expr"]
                return inner.startswith("x")
            return False
    """,
    "another_constant_key_of_the_same_mapping": """
        def f(rule):
            entry = {}
            entry["q"] = rule["expr"]
            entry["alert"] = rule["alert"]
            return entry["alert"].startswith("Da")
    """,
    "a_tree_handed_to_a_helper": """
        from _lib_consumer_read import promql_shape
        def child(t):
            return t["expr"]
        def f(rule):
            (tree,) = promql_shape([rule["expr"]])
            return "x" in child(tree)
    """,
    "a_setdefault_under_another_constant_key": """
        def f(rules):
            by = {"label": ["ok"]}
            for r in rules:
                by.setdefault("q", []).append(r["expr"])
            return by["label"][0].startswith("o")
    """,
    "a_local_method_named_like_a_regex_call": """
        class C:
            def match(self, e):
                return e
            def run(self, r):
                return self.match(r["expr"])
    """,
    "a_tree_kept_in_a_list": """
        from _lib_consumer_read import promql_shape
        def f(rule):
            (node,) = promql_shape([rule["expr"]])
            nodes = [node]
            return "kind" in nodes[0]["expr"]
    """,
    "a_reader_argument_with_an_unmodelled_key": """
        import _lib_consumer_read
        def f(rows):
            return _lib_consumer_read.promql_shape([row[1.0] for row in rows])
    """,
    "an_instance_of_a_local_class_named_like_a_regex_call": """
        class C:
            def match(self, expr):
                return expr
        def f(rule):
            obj = C()
            return obj.match(rule["expr"])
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


def test_two_scans_in_one_helper_are_two_findings_at_the_caller(tmp_path):
    keys = _tree(tmp_path, h="def scan(e):\n    return e.split(), e.split(',')\n",
                 a="import h\ndef f(r):\n    return h.scan(r['expr'])\n")
    tools = tmp_path / "scripts" / "tools"
    found = [x for x in flow.analyse(tmp_path, sorted(tools.glob("*.py"))) if x.path.endswith("/a.py")]
    assert len(found) == 2, found


def test_a_name_set_late_reaches_a_function_nested_two_deep_in_either_order(tmp_path):
    tools = tmp_path / "scripts" / "tools"
    _tree(tmp_path,
          a="def outer(r):\n    q = None\n    def middle():\n        def inner():\n"
            "            return q\n        return inner()\n    q = r['expr']\n"
            "    return middle().split()\n",
          b="def identity(x):\n    return x\n")
    files = sorted(tools.glob("*.py"))
    for order in (files, list(reversed(files))):
        found = [x for x in flow.analyse(tmp_path, order) if x.path.endswith("/a.py")]
        assert [x.kind for x in found] == ["str.split"], found


def test_the_answer_does_not_depend_on_the_order_of_the_files(tmp_path):
    """A tree flag found late (a helper returning a reader's tree) must not
    leave text read off the tree behind in one order and not the other."""
    tools = tmp_path / "scripts" / "tools"
    _tree(tmp_path,
          a="import b\ndef f():\n    t = b.get()\n    x = t['expr']\n    return '(' in x\n",
          b="from _lib_consumer_read import promql_shape\ndef get():\n    return promql_shape(['x'])[0]\n",
          c="import re\nimport d\ndef f(r):\n    return re.search('x', d.text(r))\n",
          d="def text(r):\n    return r['expr']\n")
    files = sorted(tools.glob("*.py"))
    forward = sorted(_scan(tmp_path, files))
    backward = sorted(_scan(tmp_path, list(reversed(files))))
    assert forward == backward
    assert [k[0].rsplit("/", 1)[-1] for k in forward] == ["c.py"], forward


@pytest.mark.parametrize("name", sorted(_KNOWN_MISSES))
def test_known_miss(tmp_path, name):
    """Listed in the module docstring: if one of these starts being found,
    update the docstring and move the case to _FOUND."""
    assert _tree(tmp_path, probe=_KNOWN_MISSES[name]) == []
