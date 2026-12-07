"""#3216: one JSON encoder; a --json run's document goes out through run().

A tool hands its document back (`return Report(doc)`); `_lib_exitcodes.run`
encodes it with `encode_json` — two-space indent, no NaN / Infinity, `date` /
`datetime` as ISO 8601, a type's own `__json__()` — and prints it. A value
the encoder cannot carry is one stderr line at the crash exit code, never a
document with `Infinity` in it, never part of one (#3558: and no envelope).

Why the AST gate below stays next to the runtime invariant of
tests/shared/test_json_stdout_contract.py ("stdout non-empty ⇔ the tool
returned a Report", #3558): that one observes only the paths its recipes
drive, in ops/ and the top level; this one reads every branch of every tool,
dx/ and lint/ included, so a tool printing JSON text itself on a path no
recipe reaches — the very thing the invariant forbids — is still refused.

The gate below refuses every shape it can see of a tool printing JSON text
itself; there are none left, so it is a plain refusal, no longer a ratchet
(`OWN_JSON`). `encode_json` is one of the formatters it follows, so encoding
with the one encoder and printing the text yourself is caught too.

⚠️ It does not prove that no tool prints its own JSON: the shapes it does not
see are listed at `LIB` below, and tools that still do it through them are
tracked on #3216.
"""
from __future__ import annotations

import ast
import datetime
import importlib
import inspect
import json
import math
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
TOOLS = REPO / "scripts" / "tools"
sys.path.insert(0, str(TOOLS))
import _lib_exitcodes as lib  # noqa: E402
from _lib_parse_tree import Timestamp  # noqa: E402


# ── the encoder ──────────────────────────────────────────────────────────

def test_one_format_two_space_utf8():
    assert lib.encode_json({"名": [1, 2.5, None, True]}) == (
        '{\n  "名": [\n    1,\n    2.5,\n    null,\n    true\n  ]\n}')


def test_dates_are_iso_8601_and_a_timestamp_is_its_text():
    doc = {"d": datetime.date(2024, 1, 2), "t": datetime.datetime(2024, 1, 2, 3, 4, 5),
           "y": Timestamp("2001-12-14 21:59:43.10 -5")}
    assert json.loads(lib.encode_json(doc)) == {
        "d": "2024-01-02", "t": "2024-01-02T03:04:05", "y": "2001-12-14 21:59:43.10 -5"}


@pytest.mark.parametrize("doc, where", [
    ({"changes": [{}, {}, {}, {"impact_pct": math.inf}]}, "changes[3].impact_pct"),
    ({"x y": {"z": math.nan}}, '["x y"].z'),
    ([-math.inf], "[0]"),
    ({"s": {1, 2}}, "s"),
    ({"p": pathlib.Path("/x")}, "p"),
    ({("t",): 1}, "[('t',)]"),
    ({1.5: 0}, "[1.5]"),                       # not the str key "1.5"
    ({"a": {1: math.nan}}, 'a["1"]'),          # an int key is the JSON key it prints as …
    ({"a": [0, math.nan]}, "a[1]"),            # … not a list index
    ({True: 1, "true": 2}, "true"),            # two keys, one JSON key
    ({1: "a", "1": "b"}, '["1"]'),
    ({"n": 10 ** 5000}, "n"),                  # too long for int → str
])
def test_what_json_cannot_carry_is_named_where_it_is(doc, where):
    with pytest.raises(lib.OutputNotSerializable) as exc:
        lib.encode_json(doc)
    assert exc.value.where == where


def _cycle_list():
    a: list = []
    a.append(a)
    return a


def _cycle_dict():
    d: dict = {}
    d["k"] = {"back": d}
    return d


class _Self:
    def __json__(self):
        return self


@pytest.mark.parametrize("doc, where", [
    (_cycle_list(), "[0]"), (_cycle_dict(), "k.back"), ({"s": _Self()}, "s")])
def test_a_cycle_is_named_not_a_hang(doc, where):
    with pytest.raises(lib.OutputNotSerializable) as exc:
        lib.encode_json(doc)
    assert exc.value.where == where


def test_a_shared_value_is_not_a_cycle():
    shared = {"x": 1}
    assert json.loads(lib.encode_json({"a": shared, "b": [shared, shared]})) == {
        "a": {"x": 1}, "b": [{"x": 1}, {"x": 1}]}


def test_what_is_checked_is_what_is_printed():
    """`__json__` runs once, and wins over a container's own items."""
    class Flaky:
        calls = 0

        def __json__(self):
            Flaky.calls += 1
            return 1 if Flaky.calls == 1 else math.nan

    class D(dict):
        def __json__(self):
            return {"safe": 1}

    assert json.loads(lib.encode_json({"f": Flaky(), "d": D(x=math.nan)})) == {
        "f": 1, "d": {"safe": 1}}


def test_a_deep_document_is_not_a_recursion_error():
    doc: list = []
    for _ in range(5000):
        doc = [doc]
    assert lib.encode_json(doc).count("[") == 5001


def test_a_json_hook_does_not_smuggle_a_value_past_the_rules():
    class Sly:
        def __json__(self):
            return {"v": math.nan}
    with pytest.raises(lib.OutputNotSerializable) as exc:
        lib.encode_json({"a": Sly()})
    assert exc.value.where == "a.v"


# ── run() writes the document ────────────────────────────────────────────

def _run(body: str):
    script = ("import sys; sys.path.insert(0, %r)\n"
              "import math, _lib_exitcodes as lib\n" % str(TOOLS)) + body
    return subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)


def test_run_prints_the_document_and_exits_with_its_status():
    p = _run("lib.run(lambda: lib.Report({'n': 1}, 1))")
    assert p.returncode == 1, p.stderr
    assert json.loads(p.stdout) == {"n": 1}


@pytest.mark.real_crash_exit_code
def test_a_document_json_cannot_carry_is_named_on_stderr_and_none_of_it_printed():
    """No part of the document — and no envelope (#3558) — on stdout; the
    crash code; one line naming where the value is."""
    p = _run("def main():\n    return lib.Report({'ok': [1], 'bad': {'x': math.inf}})\n"
             "lib.run(main)")
    assert p.returncode == 2, p.stderr
    assert p.stdout == "", p.stdout
    assert "bad.x: inf is not a JSON number" in p.stderr
    assert "Traceback" not in p.stderr


@pytest.mark.real_crash_exit_code
@pytest.mark.parametrize("printed_first", [False, True])
def test_what_the_tool_printed_before_stays_and_nothing_is_added(printed_first):
    """The library adds nothing to stdout for an unencodable document: what
    the tool printed itself stays, nothing follows it."""
    body = ("    print('NOTICE: x')\n" if printed_first else "") + "    return lib.Report([math.nan])"
    p = _run(f"def main():\n{body}\nlib.run(main)")
    assert p.returncode == 2, p.stderr
    assert p.stdout == ("NOTICE: x\n" if printed_first else ""), p.stdout
    assert "[0]: nan is not a JSON number" in p.stderr


@pytest.mark.parametrize("status", ["bad", None, True, 300, -1])
def test_a_report_status_is_an_exit_code(status):
    with pytest.raises(ValueError):
        lib.Report({}, status)


@pytest.mark.real_crash_exit_code
def test_the_tools_own_crash_code_is_kept():
    """A crash code a tool chose (``set_crash_exit_code``) is what a defect
    exits with. Mechanism only: no tool chooses one since #3393 (tenant-verify
    chose 1 until then)."""
    p = _run("lib.set_crash_exit_code(1)\nlib.run(lambda: lib.Report([math.nan]))")
    assert p.returncode == 1, p.stderr


def test_in_process_callers_take_the_same_step(capsys):
    assert lib.emit_result(lib.Report({"a": datetime.date(2024, 1, 2)})) == 0
    assert json.loads(capsys.readouterr().out) == {"a": "2024-01-02"}
    assert lib.emit_result(3) == 3


# ── the gate: no tool prints its own JSON ────────────────────────────────

#: The one file allowed to print JSON text: it holds the encoder and `run()`'s
#: writer.
LIB = "_lib_exitcodes.py"

#: What counts as printing its own JSON: `print` / `sys.stdout.write` /
#: `click.echo` of JSON text (see `_JsonText`: under any import alias, through
#: a module-level formatter found by `json_formatters` — `encode_json` among
#: them — a local holding it, `+` or an f-string), or `json.dump(...,
#: sys.stdout)`. Not seen: a method or a nested function returning JSON
#: text; a conditional expression (`a if c else b`); a stream held in a name
#: (`sink = sys.stdout`); a value passed through a call, a container or an
#: attribute before it is printed (patch_config's `_emit`, which answers with
#: SIGINT / SIGTERM ignored first, is one); a write entry given `-`. Each of
#: them still encodes with `json` itself, and each reference to its
#: encoders is counted per file by `JSON_CALLS` below (#4206): a new one is
#: red, aliased or passed on too (what that count does not see: its docstring).


_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _own_nodes(scope: ast.AST):
    """The nodes of *scope* that are not inside a function nested in it."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, _FUNCS):
            todo.extend(ast.iter_child_nodes(n))


def _scopes(tree: ast.Module):
    """The module and every function in it, each with its own nodes."""
    yield tree, list(_own_nodes(tree))
    for fn in ast.walk(tree):
        if isinstance(fn, _FUNCS):
            yield fn, list(_own_nodes(fn))


class _JsonText:
    """Which expressions of one scope are JSON text, as far as the file says:
    a call of ``json.dumps`` (under any name it was imported as) or of a JSON
    formatter (resolved the way Python would: a function of this file, or
    one imported from the module that defines it), a name the scope
    assigned one, or a ``+`` / f-string built on one."""

    def __init__(self, tree: ast.Module, stem: str, formatters: dict[str, set[str]]) -> None:
        self.json_mods = {"json"}
        self.dumps: set[str] = set()
        self.dump: set[str] = set()
        self.names: set[str] = set()
        self.mods: dict[str, str] = {}  # local alias -> module stem
        local = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.fmt = set(formatters.get(stem, ()))
        self.formatters = formatters
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "json":
                        self.json_mods.add(a.asname or "json")
                    else:
                        self.mods[a.asname or a.name.split(".")[0]] = a.name.split(".")[-1]
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").split(".")[-1]
                for a in node.names:
                    name = a.asname or a.name
                    if mod == "json" and a.name in ("dumps", "dump"):
                        (self.dumps if a.name == "dumps" else self.dump).add(name)
                    elif a.name in formatters.get(mod, ()) and name not in local:
                        self.fmt.add(name)
                    elif a.name in formatters:  # `from pkg import module`
                        self.mods[name] = a.name

    def scope(self, nodes: list[ast.AST]) -> "_JsonText":
        """Taint the names *nodes* assign JSON text to, to a fixed point."""
        self.names = set()
        assigns = [n for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign))]
        grew = True
        while grew:  # a name assigned from a name assigned JSON text …
            grew = False
            for n in assigns:
                if n.value is None or not self.is_json(n.value):
                    continue
                for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                    if isinstance(t, ast.Name) and t.id not in self.names:
                        self.names.add(t.id)
                        grew = True
        return self

    def _is(self, func: ast.expr, names: set[str], attr: str) -> bool:
        if isinstance(func, ast.Name):
            return func.id in names
        return (isinstance(func, ast.Attribute) and func.attr == attr
                and isinstance(func.value, ast.Name) and func.value.id in self.json_mods)

    def is_json(self, e: ast.expr) -> bool:
        if isinstance(e, ast.Call):
            f = e.func
            if self._is(f, self.dumps, "dumps") or (isinstance(f, ast.Name) and f.id in self.fmt):
                return True
            if isinstance(f, ast.Attribute) and f.attr in _TEXT_METHODS:
                return self.is_json(f.value)  # JSON text, edited (encode_json's escapes)
            return (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                    and f.attr in self.formatters.get(self.mods.get(f.value.id, ""), ()))
        if isinstance(e, ast.Name):
            return e.id in self.names
        if isinstance(e, ast.BinOp):
            return self.is_json(e.left) or self.is_json(e.right)
        if isinstance(e, ast.JoinedStr):
            return any(isinstance(v, ast.FormattedValue) and self.is_json(v.value) for v in e.values)
        return False

    def prints_own(self, call: ast.Call) -> bool:
        f = ast.unparse(call.func)
        if f in ("print", "sys.stdout.write", "click.echo"):
            return any(self.is_json(a) for a in call.args)
        if self._is(call.func, self.dump, "dump"):
            fp = call.args[1] if len(call.args) > 1 else next(
                (k.value for k in call.keywords if k.arg == "fp"), None)
            return fp is not None and ast.unparse(fp) == "sys.stdout"
        return False


#: str methods whose answer on JSON text is JSON text still.
_TEXT_METHODS = frozenset({"replace", "translate"})


def _parsed(root: pathlib.Path, *, with_lib: bool = False):
    """Every module under *root*; the encoder's own (`LIB`) only when
    *with_lib* — its formatters count, its own prints do not."""
    for path in sorted(root.rglob("*.py")):
        if with_lib or path.name != LIB:
            yield path, ast.parse(path.read_text(encoding="utf-8"))


def json_formatters(root: pathlib.Path = TOOLS) -> dict[str, set[str]]:
    """Module stem -> its module-level functions that return JSON text
    (``return json.dumps(…)``, or a formatter's answer, or a local holding
    one), to a fixed point — derived, not listed, so a new formatter is seen
    the day it is written. Blind spot, by choice: a method returning JSON
    text (``print(obj.to_json())``) — its bare name says nothing of which
    method a call reaches."""
    trees = [(path.stem, tree) for path, tree in _parsed(root, with_lib=True)]
    found: dict[str, set[str]] = {}
    while True:
        grew = False
        for stem, tree in trees:
            text = _JsonText(tree, stem, found)
            # A formatter imported here is one of this module's names too
            # (`_lib_python` re-exports `_lib_io`'s).
            for name in text.fmt - found.get(stem, set()):
                found.setdefault(stem, set()).add(name)
                grew = True
            for fn, nodes in _scopes(tree):
                if (fn in tree.body and isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and fn.name not in found.get(stem, ())):
                    text.scope(nodes)
                    if any(isinstance(r, ast.Return) and r.value is not None and text.is_json(r.value)
                           for r in nodes):
                        found.setdefault(stem, set()).add(fn.name)
                        grew = True
        if not grew:
            return found


def own_json_counts(root: pathlib.Path = TOOLS) -> dict[str, int]:
    formatters = json_formatters(root)
    counts: dict[str, int] = {}
    for path, tree in _parsed(root):
        text = _JsonText(tree, path.stem, formatters)
        n = 0
        for _, nodes in _scopes(tree):
            text.scope(nodes)
            n += sum(1 for c in nodes if isinstance(c, ast.Call) and text.prints_own(c))
        if n:
            counts[path.relative_to(root).as_posix()] = n
    return counts


def test_no_tool_prints_its_own_json():
    own = own_json_counts()
    assert not own, ("print a --json document by `return Report(doc)` (run() encodes it), "
                     f"not yourself — file: times: {own}")


def test_the_encoder_is_a_formatter_the_gate_follows():
    """Without this, `print(encode_json(doc))` in a tool would be invisible:
    the one module the gate does not count is the one that defines it."""
    assert "encode_json" in json_formatters().get(LIB[:-3], set())


def test_the_ratchet_sees_each_shape(tmp_path):
    (tmp_path / "_lib_io.py").write_text(
        "import json\ndef format_json_report(d, **kw):\n    return json.dumps(d, **kw)\n",
        encoding="utf-8")
    (tmp_path / "fmt.py").write_text(
        "import json\ndef as_json(d):\n    return json.dumps(d)\n"
        "def render(d):\n    return json.dumps(d)\n", encoding="utf-8")
    (tmp_path / "t.py").write_text(
        "import json, sys, click\nimport json as J\nfrom json import dumps as D, dump\n"
        "from _lib_io import format_json_report\nfrom fmt import as_json as aj\nimport fmt\n"
        "def wrap(d):\n    out = format_json_report(d)\n    return out\n"
        "def main(d):\n"
        "    print(json.dumps(d))\n"            # 1
        "    print(format_json_report(d))\n"    # 2
        "    sys.stdout.write(json.dumps(d))\n"  # 3
        "    json.dump(d, sys.stdout)\n"         # 4
        "    print(json.dumps(d), file=sys.stderr)\n"  # 5: printed by the tool itself
        "    print(J.dumps(d))\n"                # 6: module alias
        "    print(D(d))\n"                      # 7: function alias
        "    text = json.dumps(d)\n    again = text\n    print(again)\n"  # 8: via locals
        "    sys.stdout.write(json.dumps(d) + '\\n')\n"  # 9: `+`
        "    print(f'{json.dumps(d)}')\n"        # 10: f-string
        "    dump(d, fp=sys.stdout)\n"           # 11: fp= keyword
        "    click.echo(json.dumps(d))\n"        # 12
        "    print(aj(d))\n"                     # 13: imported formatter, aliased
        "    print(fmt.as_json(d))\n"            # 14: module attribute
        "    print(wrap(d))\n"                   # 15: a formatter returning a local
        "    json.dump(d, open('x', 'w'))\n"     # a file, not stdout
        "    print(text.upper)\n"                 # not the text itself
        "def other():\n    print(text)\n",        # `text` is main's, not this scope's
        encoding="utf-8")
    (tmp_path / LIB).write_text(
        "import json\ndef encode_json(d):\n    return json.dumps(d)\n"
        "print(encode_json({}))\n",              # the lib's own print: not counted
        encoding="utf-8")
    (tmp_path / "v.py").write_text(
        "import _lib_exitcodes as L\nfrom _lib_exitcodes import encode_json as E\n"
        "print(L.encode_json({}))\nprint(E({}))\n", encoding="utf-8")
    (tmp_path / "u.py").write_text(
        # a `render` of its own (markdown) is not fmt's; a method is not seen
        "import json\ndef render(r):\n    return '# ' + r\n"
        "class R:\n    def to_json(self):\n        return json.dumps({})\n"
        "print(render('x'))\nprint(R().to_json())\n", encoding="utf-8")
    assert own_json_counts(tmp_path) == {"t.py": 15, "v.py": 2}


# ── #4206: every call of json.dump(s), not its shapes ────────────────────
#
# The gate above follows a JSON text to where it is printed and misses the
# shapes listed at `LIB`. This one counts the encoder calls themselves —
# `json.dumps` / `json.dump` / `json.JSONEncoder` under any import alias —
# so no shape hides one:
# outside `LIB`, a file may call them only as many times as `JSON_CALLS`
# says. A new call, or a new file, is red until it is the one encoder
# (`encode_json` / `json_file_text` / `return Report(doc)`) or is written
# here by its PR, in view of review. A count above the file's is red too
# (stale), so the ledger only shrinks. Not every entry is a document for a
# caller — a hash input, a subprocess payload, a comparison — and the count
# does not say which; it says nothing grows unseen.

#: scripts/tools file -> json.dump(s) calls it makes. Measured on #4206's head.
JSON_CALLS: dict[str, int] = {
    "_lib_confedit.py": 3,
    "_lib_consumer_read.py": 8,
    "_lib_io.py": 1,
    "_lib_parse_cache.py": 1,
    "_lib_parse_tree.py": 5,
    "dx/_recipe_preview.py": 1,
    "dx/gen_agent_adapters.py": 1,
    "dx/gen_am_duration_json.py": 1,
    "dx/gen_recipe_contract.py": 5,
    "dx/gen_tenant_id_json.py": 1,
    "dx/generate_crd_schemas.py": 2,
    "dx/generate_metric_labels.py": 1,
    "dx/measure_judgement_budget.py": 3,
    "dx/migrate_conf_d.py": 1,
    "dx/run_chaos_soak.py": 1,
    "dx/squash_merge.py": 1,
    "dx/sync_schema.py": 14,
    "dx/waveform_compile.py": 1,
    "lint/_rule_tree.py": 1,
    "lint/check_admin_config_schema.py": 2,
    "lint/check_cli_contract.py": 3,
    "lint/check_codename_leak.py": 1,
    "lint/check_critical_tier_twins.py": 1,
    "lint/check_eslint_suppressions.py": 1,
    "lint/check_exporter_capture.py": 1,
    "lint/check_open_encoding.py": 1,
    "lint/check_retired_keys_not_taught.py": 1,
    "lint/check_rulepack_sync.py": 2,
    "lint/lint_jsx_syntax.py": 1,
    "ops/_grar_validate.py": 1,
    "ops/_gsvc_child.py": 2,
    "ops/_gsvc_proto.py": 1,
    "ops/_registry_lib.py": 1,
    "ops/_render_diff.py": 1,
    "ops/backtest_threshold.py": 2,
    "ops/config_diff.py": 6,
    "ops/drift_detect.py": 1,
    "ops/explain_keys.py": 2,
    "ops/federation_keygen.py": 1,
    "ops/generate_rule_pack_split.py": 1,
    "ops/generator_service.py": 1,
    "ops/init_project.py": 3,
    "ops/migrate_credentials.py": 3,
    "ops/migrate_rule.py": 7,
    "ops/notification_tester.py": 4,
    "ops/patch_config.py": 2,
    "ops/policy_opa_bridge.py": 3,
    "ops/validate_migration.py": 1,
}


_ENCODERS = ("dump", "dumps", "JSONEncoder", "encoder")


def _star(node: ast.ImportFrom) -> list[ast.alias]:
    """*node*'s names, with `*` spelled out as Python binds it: the module's
    `__all__`, else its public names — read from the module itself, so
    `from json import *` binds `dumps` here exactly when it does at run time."""
    if [a.name for a in node.names] != ["*"]:
        return node.names
    mod = importlib.import_module(node.module)
    public = getattr(mod, "__all__", None)
    if public is None:  # json.encoder: its functions and classes, not `re` or constants
        public = [n for n, v in vars(mod).items() if not n.startswith("_")
                  and callable(v) and not inspect.ismodule(v)]
    return [ast.alias(name=n) for n in public]


def json_call_counts(root: pathlib.Path = TOOLS) -> dict[str, int]:
    """References to json's encoders per file under *root* (not `LIB`).

    A reference, not a call: `json.dumps(x)`, `q = json.dumps`,
    `map(json.dumps, ...)` and `class E(json.JSONEncoder)` count one each,
    as does each use of a name imported from json for them (`_ENCODERS`) or
    from `json.encoder`, and each use of the json module that is not one of
    its other attributes (`getattr(json, ...)`, the module passed on). Not
    seen: json reached without importing it by name (`importlib`,
    `__import__`, `sys.modules`)."""
    counts: dict[str, int] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == LIB:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        mods, names = set(), set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name == "json" or (a.name.startswith("json.") and not a.asname):
                        mods.add(a.asname or "json")
                    elif a.name.startswith("json.encoder"):
                        names.add(a.asname)
            elif isinstance(n, ast.ImportFrom) and n.module == "json":
                names.update(a.asname or a.name for a in _star(n) if a.name in _ENCODERS)
            elif isinstance(n, ast.ImportFrom) and (n.module or "").startswith("json.encoder"):
                names.update(a.asname or a.name for a in _star(n))
        parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        k = 0
        for n in ast.walk(tree):
            if not isinstance(n, ast.Name) or not isinstance(n.ctx, ast.Load):
                continue
            if n.id in names:
                k += 1
            elif n.id in mods:
                up = parent.get(n)
                if not (isinstance(up, ast.Attribute) and up.value is n) or up.attr in _ENCODERS:
                    k += 1
        if k:
            counts[rel] = k
    return counts


def test_no_file_calls_json_dumps_more_than_the_ledger_says():
    got = json_call_counts()
    grown = {f: (n, JSON_CALLS.get(f, 0)) for f, n in got.items() if n > JSON_CALLS.get(f, 0)}
    assert not grown, (
        "file: (calls, ledger) — encode with the one encoder (`encode_json`, "
        "`json_file_text`, or `return Report(doc)`), or add the call to JSON_CALLS "
        f"with the PR that needs it (#4206): {grown}")
    stale = {f: (got.get(f, 0), n) for f, n in JSON_CALLS.items() if got.get(f, 0) < n}
    assert not stale, f"file: (calls, ledger) — lower the ledger to the count: {stale}"


_SHAPES = {  # one reference to json's encoders each (#4206 blind review)
    "call": "import json\njson.dumps(1)\n",
    "alias": "import json as J\nJ.dump(1, None)\n",
    "from": "from json import dumps as D\nD(1)\n",
    "held": "import json\nq = json.dumps\n",
    "map": "import json\nlist(map(json.dumps, [1]))\n",
    "partial": "import functools, json\nfunctools.partial(json.dumps)\n",
    "getattr": "import json\ngetattr(json, 'dumps')\n",
    "subclass": "import json\nclass E(json.JSONEncoder):\n    pass\n",
    "submodule": "import json.encoder\njson.encoder.JSONEncoder()\n",
    "submodule-as": "import json.encoder as E\nE.JSONEncoder()\n",
    "from-submodule": "from json.encoder import JSONEncoder\nJSONEncoder()\n",
    "from-encoder": "from json import encoder\nencoder.JSONEncoder()\n",
    "other-import": "import json.decoder\njson.dumps(1)\n",
    "nested": "import json\nclass C:\n    def m(self):\n        return json.dumps(1)\n",
    # #4512 CodeRabbit: `*` binds the encoders without naming them.
    "star": "from json import *\ndumps(1)\n",
    "star-encoder": "from json.encoder import *\nJSONEncoder()\n",
}


@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_the_count_sees_each_reference(tmp_path, shape):
    (tmp_path / "t.py").write_text(_SHAPES[shape], encoding="utf-8")
    assert json_call_counts(tmp_path) == {"t.py": 1}


def test_the_count_leaves_what_does_not_encode(tmp_path):
    (tmp_path / "t.py").write_text(
        "import json\njson.loads('1')\njson.JSONDecodeError\nother.dumps(1)\n"
        "import yaml\nyaml.dump(1)\n", encoding="utf-8")
    (tmp_path / "star.py").write_text("from json import *\nloads('1')\n", encoding="utf-8")
    (tmp_path / "star_enc.py").write_text(
        "from json.encoder import *\nre.compile('x')\nINFINITY\n", encoding="utf-8")
    (tmp_path / LIB).write_text("import json\njson.dumps(1)\n", encoding="utf-8")
    assert json_call_counts(tmp_path) == {}


# ── #3144: explain-route on a value YAML reads as a date ─────────────────

@pytest.mark.usefixtures("da_guard_env")
def test_explain_route_writes_a_yaml_date_as_its_text(tmp_path):
    """#3144: an unquoted `team: 2001-12-15` was `date is not JSON
    serializable` (a crash, rc 2). It is the text as written now — what
    the generator and Alertmanager read — and the run is rc 0."""
    matrix = json.loads((REPO / "tests" / "shared" / "routing_policy_parity_matrix.json")
                        .read_text(encoding="utf-8"))
    [tree] = [t for t in matrix["trees"] if t["name"] == "routing-values-yaml11"]
    for rel, body in tree["files"].items():
        (tmp_path / rel).write_text(body, encoding="utf-8")
    assert "team: 2001-12-15" in tree["files"]["_platform.yaml"]
    p = subprocess.run([sys.executable, str(TOOLS / "ops" / "explain_route.py"),
                        "--config-dir", str(tmp_path), "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert p.returncode == 0, p.stderr[-3000:]
    assert '"2001-12-15"' in p.stdout
    json.loads(p.stdout)
