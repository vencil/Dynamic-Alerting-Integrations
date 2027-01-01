"""Where PromQL text reaches a text scan under `scripts/tools/` (#4264) — the
analysis behind `test_promql_text_boundary.py`.

PromQL is read by da-read (`_lib_consumer_read.promql_shape*`,
`promql_canonical`, `promql_metric_names`, `_lib_metric_sources.label_flow`).
A tool that runs a regex, `in`, `split` … over the TEXT of an expression reads
its structure a second way, one the parser does not share: a word inside a
label value counts as a function, `without (…)` is missed where `by (…)` is
found. This module finds where that text meets such a scan.

THE VALUES IT FOLLOWS. A value is a set of atoms `(path, origin)`. The path
says where, inside the value, PromQL text sits: `()` the value is text;
`("*",)` it is a collection whose elements are text; `("*", 1)` its elements
are tuples whose slot 1 is text; `("v",)` a mapping whose values are text,
`("k:q",)` its value under the constant key `"q"`. A parameter starts as
`("?",)`, structure unknown: each index taken of it extends its origin's
access path (`r[3]` → the parameter's `("*", 3)` when iterated), so a
function's summary names exactly where in an argument the text it scans
sits, and the call site projects the argument along that path. `("R",)` marks a da-read parse tree (or a node of one): its `expr` key is a
child node, not text. So `[r["expr"] for r in rules]` is a collection of text,
and `candidate in exprs` — a membership test on the collection — is no scan,
while `"by (" in expr` is.

SOURCES (origin "L": the text enters in this function):
  * `X["expr"]`, `X.get("expr")`, `X.expr` — the rule-file / Grafana target
    key — unless X is a parse tree;
  * the PromQL argument of a da-read reader (`READER_ARGS`), read backwards:
    `promql_shape([e])` makes `e` text, `promql_shape(exprs)` makes `exprs` a
    collection of text, `[e for _, e in pairs]` slot 1 of `pairs`'s elements;
  * the return value of a function that returns (or yields) such text, and
    of `promql_canonical` (Prometheus' print of each expression);
  * a parameter a function hands to a reader seeds its callers' argument
    the same way (a summary).

WHAT IS A PARSE TREE: the result of a call in `TREE_CALLS` and what is read
out of it, and a name whose `["kind"]` is compared with a node kind of
`_lib_consumer_read._SHAPE_KEYS` (`node["kind"] == "paren"`: no rule document
has such a kind; `doc["kind"] == "PrometheusRule"` is no tree), and a
parameter some caller hands a tree. Tree flags are solved to a fixpoint of
their own (`Analysis.solve`): every round starts from the seeds with the flags
the last one found, so the answer does not depend on the order of the files.

PROPAGATION. Assignment, unpacking (slot by slot), `for` and comprehension
targets, walrus; `append` / `add` / `extend` / `x[k] = v` / `setdefault(k,
[]).append(v)` lift a value into its container, iteration and indexing lower
it back; `zip` / `enumerate` / `.items()` / `.values()`; f-strings, `+`, `%`,
`str()`, `sep.join(texts)`, and the str methods that return text (`strip`,
`encode`, …). A slice of text is text. Calls between functions under
`scripts/tools/` are followed through per-function summaries: which
parameter (at which path) reaches a sink, and what the function returns.
Calls through `self.` / `cls.`, to nested functions and to imported
functions resolve; lambdas are part of the function they are written in;
a nested function sees the names of the functions around it.

SINKS (a text scan): `re.*` / a compiled pattern's `search` … with a text
argument; a str method that scans (`split`, `find`, `startswith`,
`replace`, …) on text, argument by position or keyword; `x in text`; `text in (literal, …)`; `text ==` /
`!=` a str or bytes literal; `match text:`; `fnmatch` on text.

WHERE A FINDING IS: in the function where the text ENTERS — at the sink when
the text came from a source in that function, at the call when it is passed
to a function whose parameter reaches a sink (the finding names the sink's
function). A helper that scans its argument is not itself a finding: each
caller that hands it PromQL is. So a helper cannot be exempted once for all
its callers.

⚠️ WHAT IT CANNOT SEE (the docstring of test_promql_text_boundary.py lists
them with the tests that pin them): PromQL under any key but `expr`
(`query`, `filter`, a `presence` list) unless it is passed to a reader;
PromQL in raw file text; values kept on attributes other than `.expr`
(`self.q = expr`), in globals, or reached through `getattr`, callbacks,
`functools.partial`, a function passed as a value; calls into modules outside
`scripts/tools/`; class instantiation (`__init__` parameters); a tree flag
holds for a name in the whole function, and for a parameter in every call
(a name reused for a tree and for a rule, or a helper some caller hands a tree
and another a rule, loses the rule's source); scans not in the sink list (`ord`, `str.isupper`
over characters, a dict dispatch on a slice).
"""
from __future__ import annotations

import ast
import pathlib
from collections import defaultdict
from dataclasses import dataclass
from _pysource import parse_py

#: da-read readers and their PromQL arguments (a list of expressions), by
#: position and by keyword name (as each reader's signature names it).
READER_ARGS = {
    "promql_shape": ((0, "exprs"),), "promql_shape_each": ((0, "exprs"),),
    "promql_canonical": ((0, "exprs"),), "promql_reads": ((0, "exprs"),),
    "promql_selectors": ((1, "exprs"),), "promql_label_flow": ((1, "exprs"),),
    "promql_pin": ((1, "exprs"), (2, "namespace_form")),
    "promql_share": ((2, "exprs"),),
    "promql_cases": ((2, "exprs"),),
    "promql_metric_names": ((0, "exprs"),), "label_flow": ((1, "exprs"),),
}
#: Calls whose result is a parse tree, part of one, or data read off one —
#: never PromQL text.
TREE_CALLS = frozenset({
    "promql_shape", "promql_shape_each", "shape_nodes", "promql_reads",
    "promql_selectors", "promql_label_flow", "promql_metric_names", "promql_pin",
    "promql_share", "promql_cases",
    "shape_metric_names", "promql_names",
})
RE_FUNCS = frozenset({"search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split"})
STR_SCANS = frozenset({
    "split", "rsplit", "find", "rfind", "index", "rindex", "startswith", "endswith",
    "replace", "count", "partition", "rpartition", "removeprefix", "removesuffix",
    "splitlines",
})
#: str (and bytes) methods whose result is text again.
STR_TEXT = frozenset({
    "strip", "lstrip", "rstrip", "lower", "upper", "casefold", "encode", "decode",
    "format", "title", "expandtabs", "zfill", "ljust", "rjust", "center", "swapcase",
    "removeprefix", "removesuffix", "replace", "translate",
})
#: ... and those that return a collection of text.
STR_TEXTS = frozenset({"split", "rsplit", "splitlines", "partition", "rpartition"})
COLLECTION_CALLS = frozenset({"list", "tuple", "set", "frozenset", "sorted", "reversed", "iter"})
MAX_PATH = 4

_BINDERS = (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For, ast.AsyncFor, ast.comprehension,
            ast.NamedExpr, ast.With, ast.AsyncWith, ast.Return, ast.Yield, ast.YieldFrom)
_MUTATORS = frozenset({"append", "add", "appendleft", "insert", "extend", "update"})

TEXT = ()
TREE = ("R",)
LOCAL = ("L",)
#: a parameter's value whose structure is not known yet: indexing it extends
#: the origin's access path, so a summary names exactly where in the argument
#: the text it scans sits
UNKNOWN = ("?",)


def shape_kinds(repo: pathlib.Path) -> frozenset:
    """The node kinds of a da-read parse tree, read off `_SHAPE_KEYS`'s AST."""
    for node in parse_py(repo / "scripts/tools/_lib_consumer_read.py").body:
        if (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_SHAPE_KEYS"
                                                 for t in node.targets)
                and isinstance(node.value, ast.Dict)):
            return frozenset(k.value for k in node.value.keys if isinstance(k, ast.Constant))
    raise AssertionError("_lib_consumer_read._SHAPE_KEYS is gone: the parse tree's node kinds "
                         "can no longer be read")


def _fname(call: ast.Call) -> "str | None":
    f = call.func
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return None


def _under(prefix, atoms):
    """*atoms* one level down: a tree stays a tree when taken out again."""
    return {((prefix,) + p, o) for p, o in atoms if len(p) < MAX_PATH}


#: the access step of an index the analysis cannot read (`x[i]`): any slot,
#: element or value
ANY = "~"


def _step_matches(step, key) -> bool:
    """A value stored under an unknown key (`v`) may be the one read under a
    constant key, and the other way round; two different constant keys never."""
    return (step == key or ANY in (step, key)
            or (_is_value_key(step) and _is_value_key(key) and "v" in (step, key)))


def _strip(atoms, keys):
    """The atoms one level in: elements (`*`), values (`v`, `k:<name>`) or
    slot *keys*. A parameter's unknown value is indexed lazily: its origin's
    access path grows by the key (by ANY when there is more than one)."""
    out = set()
    concrete = [k for k in keys if k != "*"]
    lazy = (keys if len(keys) == 1
            else tuple(concrete) if len(concrete) == 1 and isinstance(concrete[0], int)
            else (ANY,))
    for p, o in atoms:
        if p == TREE:
            out.add((TREE, o))
        elif p == UNKNOWN:
            if o[0] == "P":
                for k in lazy:
                    if len(o[2]) < MAX_PATH:
                        deeper = ("P", o[1], o[2] + (k,))
                        out |= {(TEXT, deeper), (UNKNOWN, deeper)}
        elif p and any(_step_matches(p[0], k) for k in keys):
            out.add((p[1:], o))
    return out


def _project(atoms, path):
    """The part of a value at *path* (an access path of a summary). An
    element (`*`) of the parameter may be any slot of a tuple passed in, and a
    slot may be an element of a list passed in."""
    for step in path:
        keys = ("*",) if step == "*" else (step, "*") if isinstance(step, int) else (step,)
        atoms = (_strip_known(atoms, keys, any_slot=step == "*")
                 | _strip({a for a in atoms if a[0] == UNKNOWN}, (step,)))
    return atoms


def _strip_known(atoms, keys, any_slot=False):
    return {(p[1:], o) for p, o in atoms
            if p and p not in (TREE, UNKNOWN) and (
                any(_step_matches(p[0], k) for k in keys)
                or (any_slot and isinstance(p[0], int) and not isinstance(p[0], bool)))}


def _iterate(atoms):
    out = _strip(atoms, ("*",))
    out |= {(TEXT, o) for p, o in atoms if p == TEXT}  # characters of a text
    return out


@dataclass(frozen=True)
class Finding:
    path: str
    qualname: str
    kind: str
    line: int

    @property
    def key(self):
        return (self.path, self.qualname, self.kind)


class Function:
    def __init__(self, module: "Module", node, qualname: str, cls: "str | None",
                 parent: "Function | None"):
        self.module, self.node, self.qualname, self.cls, self.parent = module, node, qualname, cls, parent
        self.children: dict[str, Function] = {}
        a = getattr(node, "args", None)
        params = [p.arg for p in (a.posonlyargs + a.args)] if a else []
        decorators = {d.id for d in getattr(node, "decorator_list", []) if isinstance(d, ast.Name)}
        self.bound_self = bool(cls and params and "staticmethod" not in decorators)
        #: Class.m(x): an instance method's x is its self, a classmethod's is
        #: its first parameter
        self.classmethod = "classmethod" in decorators
        self.positional = params[1:] if self.bound_self else params
        self.params = set(self.positional) | ({p.arg for p in a.kwonlyargs} if a else set())
        self.nodes = list(_own_nodes(node))
        #: imports bound in this scope: local name -> (module stem, name or None)
        self.imports: dict[str, tuple] = {}
        for n in self.nodes:
            if isinstance(n, ast.Import):
                for al in n.names:
                    self.imports[al.asname or al.name.split(".")[0]] = (al.name.rsplit(".", 1)[-1], None)
            elif isinstance(n, ast.ImportFrom) and n.module:
                for al in n.names:
                    self.imports[al.asname or al.name] = (n.module.rsplit(".", 1)[-1], al.name)
        #: the nodes that bind or lift a value, and those that may scan one
        self.binders = [n for n in self.nodes if isinstance(n, _BINDERS) or (
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in _MUTATORS)]
        self.scanners = [n for n in self.nodes if isinstance(n, (ast.Call, ast.Compare, ast.Match))]
        self.reset(set())

    def reset(self, trees: set):
        """Back to the seeds: each parameter at every seed path, and *trees*
        (names known to hold a parse tree)."""
        self.env: dict[str, set] = defaultdict(set)
        for p in self.params:
            self.env[p] |= {(TEXT, ("P", p, ())), (UNKNOWN, ("P", p, ()))}
        for name in trees:
            self.env[name].add((TREE, LOCAL))
        #: summary: (param, seed path, sink kind, sink location)
        self.sinks: set = set()
        #: summary: atoms of the return value (origins L or P)
        self.ret: set = set()
        #: summary: (param, path) — the parameter is handed to a da-read reader there
        self.reader_params: set = set()
        self.findings: list[Finding] = []

    def trees(self) -> set:
        return {name for name, atoms in self.env.items() if any(p == TREE for p, _o in atoms)}

    def lookup(self, name):
        f = self
        while f is not None:
            if name in f.env:
                return f.env[name]
            f = f.parent
        return set()


def _own_nodes(node):
    """The nodes of *node*'s body, not those of a nested def or class (a lambda
    is part of the function it is written in)."""
    body = node.body if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)) else []
    stack = list(reversed(body))
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        stack += list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield n
        stack.extend(reversed(list(ast.iter_child_nodes(n))))


class Module:
    def __init__(self, path: pathlib.Path, rel: str):
        self.path, self.rel, self.stem = path, rel, path.stem
        self.tree = parse_py(path)
        self.top: dict[str, Function] = {}
        self.classes: dict[str, dict[str, Function]] = {}


class Analysis:
    def __init__(self, repo: pathlib.Path, files: "list[pathlib.Path]"):
        self.repo = repo
        self.kinds = shape_kinds(repo)
        self.modules: dict[str, Module] = {}
        self.functions: list[Function] = []
        for path in files:
            rel = path.relative_to(repo).as_posix()
            m = Module(path, rel)
            assert m.stem not in self.modules, (
                f"two modules named {m.stem} ({self.modules[m.stem].rel}, {rel}): an import "
                "of it cannot be resolved to one file")
            self.modules[m.stem] = m
        for m in self.modules.values():
            self._index(m)
        self.callers: dict[int, set] = defaultdict(set)
        self.calls: dict[int, list] = {}
        for f in self.functions:
            self.calls[id(f)] = []
            for n in f.nodes:
                if isinstance(n, ast.Call):
                    callee = self.resolve(f, n)
                    if callee is not None:
                        self.calls[id(f)].append((n, callee))
                        self.callers[id(callee)].add(f)

    # ── indexing and resolution ──────────────────────────────────────────
    def _index(self, m: Module):
        mod_fn = Function(m, m.tree, "<module>", None, None)
        self.functions.append(mod_fn)

        def visit(body, prefix, cls, parent):
            for node in body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    q = f"{prefix}{node.name}"
                    fn = Function(m, node, q, cls, parent)
                    self.functions.append(fn)
                    if parent is mod_fn and cls is None:
                        m.top[node.name] = fn
                    elif cls is not None and prefix == f"{cls}.":
                        m.classes.setdefault(cls, {})[node.name] = fn
                    else:
                        parent.children[node.name] = fn
                    visit(node.body, q + ".", None, fn)
                elif isinstance(node, ast.ClassDef):
                    visit(node.body, f"{prefix}{node.name}.", node.name, parent)
                elif isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                    for field in ("body", "orelse", "finalbody", "handlers"):
                        sub = getattr(node, field, None) or []
                        for s in sub:
                            visit(s.body if isinstance(s, ast.ExceptHandler) else [s],
                                  prefix, cls, parent)
        visit(m.tree.body, "", None, mod_fn)

    def _imported(self, imp: tuple) -> "Function | None":
        if imp[1] and imp[0] in self.modules:
            return self.modules[imp[0]].top.get(imp[1])
        return None

    def _other_module(self, f: Function, recv) -> bool:
        """*recv* is not a regex: an imported module other than `re`, or an
        instance of a class under scripts/tools (`obj = C()`), whose `match`
        … is that module's or class's own. Anything else unknown (a pattern
        handed in as a parameter) is taken to be a compiled pattern."""
        if not isinstance(recv, ast.Name):
            return False
        imp = self.import_of(f, recv.id)
        if imp and imp[1] is None and imp[0] not in ("re", "regex"):
            return True
        return self.instance_methods(f, recv.id) is not None

    def instance_methods(self, f: Function, name: str) -> "dict | None":
        """The methods of the scripts/tools class *name* is an instance of
        (`name = C(…)` in *f* or a scope around it), or None."""
        g = f
        while g is not None:
            for n in g.binders:
                if (isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                        and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)):
                    methods = self._local_class(g, n.value.func)
                    if methods is not None:
                        return methods
            g = g.parent
        return None

    def _local_class(self, f: Function, fn) -> "dict | None":
        if isinstance(fn, ast.Name):
            if fn.id in f.module.classes:
                return f.module.classes[fn.id]
            imp = self.import_of(f, fn.id)
            if imp and imp[1] and imp[0] in self.modules:
                return self.modules[imp[0]].classes.get(imp[1])
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
            imp = self.import_of(f, fn.value.id)
            if imp and imp[1] is None and imp[0] in self.modules:
                return self.modules[imp[0]].classes.get(fn.attr)
        return None

    @staticmethod
    def import_of(f: Function, name: str) -> "tuple | None":
        """What *name* is imported as in *f*'s scope, or an enclosing one."""
        g = f
        while g is not None:
            if name in g.imports:
                return g.imports[name]
            g = g.parent
        return None

    def resolve(self, f: Function, call: ast.Call) -> "Function | None":
        m, fn = f.module, call.func
        if isinstance(fn, ast.Name):
            # innermost binding first: each function scope's own defs and
            # imports, then the module's defs, then its imports
            g = f
            while g is not None and g.parent is not None:
                if fn.id in g.children:
                    return g.children[fn.id]
                if fn.id in g.imports:
                    return self._imported(g.imports[fn.id])
                g = g.parent
            if fn.id in m.top:
                return m.top[fn.id]
            imp = self.import_of(f, fn.id)
            if imp:
                return self._imported(imp)
        elif isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
            owner = fn.value.id
            if owner in ("self", "cls"):
                g = f
                while g is not None and g.cls is None:
                    g = g.parent
                if g is not None:
                    return m.classes.get(g.cls, {}).get(fn.attr)
                return None
            imp = self.import_of(f, owner)
            if imp and imp[1] is None and imp[0] in self.modules:
                return self.modules[imp[0]].top.get(fn.attr)
            if imp and imp[1] and imp[1] in self.modules:
                return self.modules[imp[1]].top.get(fn.attr)
            if owner in m.classes:
                return m.classes[owner].get(fn.attr)
            methods = self.instance_methods(f, owner)
            if methods is not None:
                return methods.get(fn.attr)
        return None

    # ── seeds that do not depend on values ───────────────────────────────
    def _seed(self, f: Function):
        # `k = X["kind"]`: comparing k compares X's kind
        kind_vars = {}
        for n in f.nodes:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                x = _kind_of(n.value)
                if x:
                    kind_vars[n.targets[0].id] = x
        for n in f.nodes:
            # a name whose "kind" is compared with a parse-tree node kind is a tree node
            if isinstance(n, ast.Compare):
                for side, other in ((n.left, n.comparators), *((c, [n.left]) for c in n.comparators)):
                    name = _kind_of(side) or (kind_vars.get(side.id) if isinstance(side, ast.Name) else None)
                    if name and any(_names_a_kind(o, self.kinds) for o in other):
                        f.env[name].add((TREE, LOCAL))
            if isinstance(n, ast.Call) and _fname(n) in READER_ARGS:
                for i, kw in READER_ARGS[_fname(n)]:
                    if i < len(n.args):
                        _seed_expr(f, n.args[i], ("*",))
                    for k in n.keywords:
                        if k.arg == kw:
                            _seed_expr(f, k.value, ("*",))

    # ── values ───────────────────────────────────────────────────────────
    def ev(self, f: Function, n) -> set:
        if n is None:
            return set()
        if isinstance(n, ast.Name):
            return set(f.lookup(n.id))
        if isinstance(n, ast.Subscript):
            v = self.ev(f, n.value)
            tree = _is_tree(v)
            if isinstance(n.slice, ast.Constant) and n.slice.value == "expr":
                # a tree node's `expr` is a child node, a rule's is its text
                return {(TREE, LOCAL)} if tree else {(TEXT, LOCAL)}
            if tree:
                # read off a tree it is a tree; a value that may also be text
                # (an element of `[node, text]`) keeps its text too — but not
                # a parameter's unknown structure, which a tree flag settles
                return {(TREE, LOCAL)} | self.ev_index(n, {a for a in v if a[0] not in (TREE, UNKNOWN)})
            return self.ev_index(n, v)
        if isinstance(n, ast.Attribute):
            v = self.ev(f, n.value)
            if n.attr == "expr" and not (isinstance(n.value, ast.Name) and n.value.id == "ast") \
                    and not _is_tree(v):
                return {(TEXT, LOCAL)}
            return {(TREE, o) for p, o in v if p == TREE}
        return self._ev_rest(f, n)

    @staticmethod
    def ev_index(n: ast.Subscript, v: set) -> set:
        """*v* indexed as *n* indexes it."""
        if isinstance(n.slice, ast.Slice):
            return {(p, o) for p, o in v if p == TEXT or p[:1] == ("*",) or p == TREE}
        k = n.slice.value if isinstance(n.slice, ast.Constant) else None
        if isinstance(k, str):
            keys = [_key(k)]  # a mapping's value under that key (or under an unknown one)
        elif isinstance(k, int):
            keys = [k, "*"]  # a tuple's slot, or a list's element
        elif k is None:
            keys = ["*", "v", *_keys_in(v), *range(MAX_PATH)]
        else:
            keys = []
        out = _strip(v, tuple(keys))
        if not (isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str)):
            out |= {(TEXT, o) for p, o in v if p == TEXT}  # a character of a text
        return out

    def _ev_rest(self, f: Function, n) -> set:
        if isinstance(n, ast.Call):
            return self._ev_call(f, n)
        if isinstance(n, ast.JoinedStr):
            out = set()
            for part in n.values:
                if isinstance(part, ast.FormattedValue):
                    out |= {(TEXT, o) for p, o in self.ev(f, part.value) if p == TEXT}
            return out
        if isinstance(n, ast.BinOp):
            return {a for a in self.ev(f, n.left) | self.ev(f, n.right) if a[0] != TREE}
        if isinstance(n, (ast.List, ast.Set)):
            out = set()
            for e in n.elts:
                out |= self.ev(f, e.value) if isinstance(e, ast.Starred) else _under("*", self.ev(f, e))
            return out
        if isinstance(n, ast.Tuple):
            out = set()
            for i, e in enumerate(n.elts):
                if isinstance(e, ast.Starred):
                    continue
                out |= _under(i, self.ev(f, e))
            return out
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return _under("*", self.ev(f, n.elt))
        if isinstance(n, ast.DictComp):
            return _under("v", self.ev(f, n.value))
        if isinstance(n, ast.Dict):
            out = set()
            for k, v in zip(n.keys, n.values):
                if k is None:  # **other
                    out |= self.ev(f, v)
                elif isinstance(k, ast.Constant) and isinstance(k.value, str):
                    out |= _under(_key(k.value), self.ev(f, v))
                else:
                    out |= _under("v", self.ev(f, v))
            return out
        if isinstance(n, ast.IfExp):
            return self.ev(f, n.body) | self.ev(f, n.orelse)
        if isinstance(n, ast.BoolOp):
            out = set()
            for v in n.values:
                out |= self.ev(f, v)
            return out
        if isinstance(n, (ast.NamedExpr, ast.Await, ast.Starred)):
            return self.ev(f, n.value)
        return set()

    def _ev_call(self, f: Function, n: ast.Call) -> set:
        name = _fname(n)
        if name in TREE_CALLS:
            return {(TREE, LOCAL)}
        if name == "promql_canonical":  # Prometheus' print of each expression: PromQL text
            return {(("*",), LOCAL)}
        fn = n.func
        if isinstance(fn, ast.Attribute):
            recv = self.ev(f, fn.value)
            if name == "get" and n.args:
                return self.ev(f, ast.Subscript(value=fn.value, slice=n.args[0], ctx=ast.Load()))
            if _is_tree(recv) and name != "join":
                # a method of a tree gives a tree; of a value that may also be
                # text (`[node, text][1]`), the text's result too
                rest = {a for a in recv if a[0] not in (TREE, UNKNOWN)}
                return {(TREE, LOCAL)} | ((self._method(f, n, name, rest) or set()) if rest else set())
            out = self._method(f, n, name, recv)
            if out is not None:
                return out
        return self._ev_call_rest(f, n, name)

    def _method(self, f: Function, n: ast.Call, name: str, recv: set) -> "set | None":
        """The value of a builtin container / str method *name* on *recv*;
        None when *name* is none of those."""
        if name == "items":
            return _under("*", _under(1, _strip(recv, ("v",))))
        if name == "values":
            return _under("*", _strip(recv, ("v",)))
        if name == "join" and n.args:
            return {(TEXT, o) for p, o in _iterate(self.ev(f, n.args[0])) if p == TEXT}
        if name in STR_TEXTS:
            return {(("*",), o) for p, o in recv if p == TEXT}
        if name in STR_TEXT:
            return {(TEXT, o) for p, o in recv if p == TEXT}
        if name in ("copy", "pop", "popleft"):
            return recv if name == "copy" else _strip(recv, ("*", "v", *_keys_in(recv)))
        return None

    def _ev_call_rest(self, f: Function, n: ast.Call, name: str) -> set:
        fn = n.func
        if isinstance(fn, ast.Name):
            args = [self.ev(f, a) for a in n.args]
            if name == "str" and args:
                return {(TEXT, o) for p, o in args[0] if p == TEXT}
            if name in COLLECTION_CALLS and args:
                return {a for a in args[0] if a[0] != TEXT} | _under("*", {a for a in args[0] if a[0] == TEXT})
            if name == "next" and args:
                return _strip(args[0], ("*",))
            if name == "zip":
                out = set()
                for i, a in enumerate(args):
                    out |= {(("*", i) + p[1:], o) for p, o in a if p[:1] == ("*",) and len(p) < MAX_PATH}
                return out
            if name == "enumerate" and args:
                return {(("*", 1) + p[1:], o) for p, o in args[0] if p[:1] == ("*",) and len(p) < MAX_PATH}
            if name == "filter" and len(args) > 1:
                return args[1]
        callee = self.resolve(f, n)
        if callee is None:
            return set()
        bound = self.bind(f, n, callee)
        out = set()
        for p, o in callee.ret:
            if o[0] == "P":
                _, pname, sp = o
                sub = _project(bound.get(pname, set()), sp)
                if p[-1:] == UNKNOWN:
                    out |= {(p[:-1] + q, o2) for q, o2 in sub if len(p[:-1] + q) <= MAX_PATH}
                else:
                    out |= {(p, o2) for q, o2 in sub if q == TEXT}
            elif p == TREE:
                out.add((TREE, LOCAL))
            else:
                out.add((p, LOCAL))
        return out

    def bind(self, f: Function, call: ast.Call, callee: Function) -> dict:
        return {k: self.ev(f, e) for k, e in self.bind_exprs(call, callee).items()}

    def bind_exprs(self, call: ast.Call, callee: Function) -> dict:
        out: dict = {}
        args = list(call.args)
        if callee.bound_self and not callee.classmethod and isinstance(call.func, ast.Attribute) \
                and isinstance(call.func.value, ast.Name) and call.func.value.id in callee.module.classes:
            args = args[1:]  # Class.method(obj, ...)
        for i, a in enumerate(args):
            if isinstance(a, ast.Starred) or i >= len(callee.positional):
                break
            out[callee.positional[i]] = a
        for kw in call.keywords:
            if kw.arg in callee.params:
                out[kw.arg] = kw.value
        return out

    # ── one function, to its own fixpoint ────────────────────────────────
    def _assign(self, f: Function, target, atoms) -> bool:
        changed = False
        if isinstance(target, ast.Name):
            env = f.env[target.id]
            new = atoms - env
            if new:
                env |= new
                changed = True
        elif isinstance(target, (ast.Tuple, ast.List)):
            for e, slots in _slots(target.elts):
                if isinstance(e, ast.Starred):
                    changed |= self._assign(f, e.value, {a for a in atoms if a[0][:1] == ("*",)})
                else:
                    changed |= self._assign(f, e, _strip(atoms, (*slots, "*")))
        elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
            k = target.slice.value if isinstance(target.slice, ast.Constant) else None
            key = "*" if isinstance(k, int) else _key(k) if isinstance(k, str) else "v"
            changed |= self._assign(f, target.value, _under(key, atoms))
        return changed

    def step(self, f: Function) -> bool:
        changed = False
        for call, callee in self.calls[id(f)]:
            # a parameter a caller hands a parse tree is a tree (the next round
            # of solve() starts it so)
            for pname, e in self.bind_exprs(call, callee).items():
                if (TREE, LOCAL) not in callee.env[pname] and _is_tree(self.ev(f, e)):
                    callee.env[pname].add((TREE, LOCAL))
            if callee.reader_params:
                exprs = self.bind_exprs(call, callee)
                for pname, path in list(callee.reader_params):
                    # a parameter that takes text or a tree is a reader's only as text
                    if pname in exprs and not _is_tree(self.ev(f, exprs[pname])):
                        changed |= _seed_expr(f, exprs[pname], path)
        for n in f.binders:
            if isinstance(n, ast.Assign):
                v = self.ev(f, n.value)
                for t in n.targets:
                    changed |= self._assign(f, t, v)
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign)) and n.value is not None:
                changed |= self._assign(f, n.target, self.ev(f, n.value))
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                changed |= self._assign(f, n.target, _iterate(self.ev(f, n.iter)))
            elif isinstance(n, ast.NamedExpr):
                changed |= self._assign(f, n.target, self.ev(f, n.value))
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for item in n.items:
                    if item.optional_vars is not None:
                        changed |= self._assign(f, item.optional_vars, self.ev(f, item.context_expr))
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
                changed |= self._mutate(f, n)
            elif isinstance(n, ast.Return) and n.value is not None:
                new = self.ev(f, n.value) - f.ret
                if new:
                    f.ret |= new
                    changed = True
            elif isinstance(n, (ast.Yield, ast.YieldFrom)) and n.value is not None:
                v = self.ev(f, n.value)
                new = (_under("*", v) if isinstance(n, ast.Yield) else v) - f.ret
                if new:
                    f.ret |= new
                    changed = True
        return changed

    def _mutate(self, f: Function, n: ast.Call) -> bool:
        name, recv = n.func.attr, n.func.value
        if not n.args:
            return False
        if name in ("append", "add", "appendleft", "insert"):
            lifted = _under("*", self.ev(f, n.args[-1]))
        elif name in ("extend", "update"):
            lifted = {a for a in self.ev(f, n.args[0]) if a[0] != TEXT}
        else:
            return False
        if isinstance(recv, ast.Name):
            return self._assign(f, recv, lifted)
        if (isinstance(recv, ast.Call) and isinstance(recv.func, ast.Attribute)
                and recv.func.attr == "setdefault" and isinstance(recv.func.value, ast.Name)):
            return self._assign(f, recv.func.value, _under(_value_step(recv.args[:1]), lifted))
        if isinstance(recv, ast.Subscript) and isinstance(recv.value, ast.Name):
            return self._assign(f, recv.value, _under(_value_step([recv.slice]), lifted))
        return False

    # ── sinks ────────────────────────────────────────────────────────────
    def sinks_of(self, f: Function):
        """(node, kind, text atoms, where, sink) for every scan in *f* — direct
        (where and sink None), or through a call whose summary says the
        argument reaches one (sink: that scan's own place, so two scans in a
        helper are two findings at its caller)."""
        calls = defaultdict(list)
        for call, callee in self.calls[id(f)]:
            calls[id(call)].append(callee)
        for n in f.scanners:
            if isinstance(n, ast.Call):
                fn = n.func
                name = _fname(n)
                if isinstance(fn, ast.Attribute):
                    recv = _text(self.ev(f, fn.value))
                    if recv and name in STR_SCANS:
                        yield n, f"str.{name}", recv, None, None
                        continue
                    if (isinstance(fn.value, ast.Name) and fn.value.id == "str" and name in STR_SCANS
                            and n.args):
                        yield n, f"str.{name}", _text(self.ev(f, n.args[0])), None, None
                        continue
                    if name in RE_FUNCS and not calls.get(id(n)) and not self._other_module(f, fn.value):
                        hit = set()
                        for a in [*n.args, *(kw.value for kw in n.keywords)]:
                            hit |= _text(self.ev(f, a))
                        if hit:
                            yield n, f"re.{name}", hit, None, None
                            continue
                if name in ("fnmatch", "fnmatchcase") and (n.args or n.keywords):
                    hit = set()
                    for a in [*n.args[:1], *(kw.value for kw in n.keywords if kw.arg == "name")]:
                        hit |= _text(self.ev(f, a))
                    if hit:
                        yield n, "fnmatch", hit, None, None
                for callee in calls.get(id(n), ()):
                    call = n
                    bound = None
                    for pname, sp, kind, where, sink in list(callee.sinks):
                        if bound is None:
                            bound = self.bind(f, call, callee)
                        hit = {(TEXT, o) for p, o in _project(bound.get(pname, set()), sp) if p == TEXT}
                        if hit:
                            yield n, kind, hit, where, sink
            elif isinstance(n, ast.Compare):
                left = n.left
                for op, right in zip(n.ops, n.comparators):
                    if isinstance(op, (ast.In, ast.NotIn)):
                        hit = _text(self.ev(f, right))
                        if hit:
                            yield n, "in", hit, None, None
                        elif isinstance(right, (ast.Tuple, ast.List, ast.Set)) and all(
                                isinstance(e, ast.Constant) for e in right.elts):
                            hit = _text(self.ev(f, left))
                            if hit:
                                yield n, "in-literal", hit, None, None
                    elif isinstance(op, (ast.Eq, ast.NotEq)):
                        for a, b in ((left, right), (right, left)):
                            if isinstance(b, ast.Constant) and isinstance(b.value, (str, bytes)):
                                hit = _text(self.ev(f, a))
                                if hit:
                                    yield n, "==literal", hit, None, None
                                    break
                    left = right
            elif isinstance(n, ast.Match):
                hit = _text(self.ev(f, n.subject))
                if hit:
                    yield n, "match", hit, None, None

    def summarize(self, f: Function) -> bool:
        before = len(f.sinks)
        here = f"{f.module.rel}:{f.qualname}"
        found = {(o[1], o[2], kind, where or here, sink or (here, n.lineno, n.col_offset))
                 for n, kind, hit, where, sink in self.sinks_of(f) for _p, o in hit if o[0] == "P"}
        f.sinks |= found
        return len(f.sinks) != before

    def solve(self):
        """To a fixpoint; then again from the seeds with every name found to
        hold a parse tree marked from the start, until that set settles — a
        tree flag that arrives late would otherwise leave text read off the
        tree behind, and the answer would depend on the order of the files."""
        trees: dict[int, set] = {}
        while True:
            for f in self.functions:
                f.reset(trees.get(id(f), set()))
            for f in self.functions:
                self._seed(f)
            self._solve_once()
            now = {id(f): f.trees() for f in self.functions}
            if now == trees:
                break
            trees = now
        for f in self.functions:
            here = f"{f.module.rel}:{f.qualname}"
            seen = set()  # one scan reached through several parameters counts once
            for n, kind, hit, where, sink in self.sinks_of(f):
                if any(o == LOCAL for _p, o in hit) and (id(n), kind, sink) not in seen:
                    seen.add((id(n), kind, sink))
                    label = kind if where is None or where == here else f"{kind} in {where}"
                    f.findings.append(Finding(f.module.rel, f.qualname, label, n.lineno))

    def _solve_once(self):
        queue = list(self.functions)
        queued = {id(f) for f in queue}
        while queue:
            f = queue.pop()
            queued.discard(id(f))
            before = (len(f.ret), len(f.reader_params))
            env_changed = False
            while self.step(f):
                env_changed = True
            changed = self.summarize(f) or (len(f.ret), len(f.reader_params)) != before
            # callers read our summaries; nested functions read our names
            wake = (list(self.callers[id(f)]) if changed else []) + (
                _descendants(f) if env_changed else [])
            for g in wake:
                if id(g) not in queued:
                    queue.append(g)
                    queued.add(id(g))

    def findings(self) -> "list[Finding]":
        return [x for f in self.functions for x in f.findings]


def _descendants(f: "Function") -> list:
    """Every function nested in *f*, at any depth: each may read its names."""
    out, stack = [], list(f.children.values())
    while stack:
        g = stack.pop()
        out.append(g)
        stack.extend(g.children.values())
    return out


def _value_step(keys) -> str:
    """The path step `x[k] = v` / `x.setdefault(k, …)` writes: the constant
    key's, an int's element, or any value's."""
    k = keys[0].value if keys and isinstance(keys[0], ast.Constant) else None
    return "*" if isinstance(k, int) else _key(k) if isinstance(k, str) else "v"


def _key(name: str) -> str:
    """The path step of a mapping's value under the constant key *name*."""
    return "k:" + name


def _is_value_key(step) -> bool:
    return step == "v" or (isinstance(step, str) and step.startswith("k:"))


def _keys_in(atoms) -> list:
    return sorted({p[0] for p, _o in atoms if p and isinstance(p[0], str) and p[0].startswith("k:")})


def _text(atoms):
    return {a for a in atoms if a[0] == TEXT}


def _is_tree(atoms) -> bool:
    return any(p == TREE for p, _o in atoms)


def _kind_of(node) -> "str | None":
    """X for `X["kind"]` / `X.get("kind")`."""
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) \
            and node.slice.value == "kind" and isinstance(node.value, ast.Name):
        return node.value.id
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" \
            and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "kind" \
            and isinstance(node.func.value, ast.Name):
        return node.func.value.id
    return None


def _names_a_kind(node, kinds) -> bool:
    if isinstance(node, ast.Constant):
        return node.value in kinds
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return any(_names_a_kind(e, kinds) for e in node.elts)
    return False


def _seed_expr(f: Function, e, path) -> bool:
    """*e* holds PromQL text at *path* (it is handed to a reader there): read
    that backwards onto the names it is built from. A parameter so seeded is
    a summary: its callers' arguments are seeded the same way."""
    if isinstance(e, ast.Call) and _fname(e) in ("str", *COLLECTION_CALLS) and e.args:
        return _seed_expr(f, e.args[0], path)
    if isinstance(e, ast.BinOp):
        return _seed_expr(f, e.left, path) | _seed_expr(f, e.right, path)
    if isinstance(e, ast.Name):
        atom = (path, LOCAL)
        changed = atom not in f.env[e.id]
        f.env[e.id].add(atom)
        if e.id in f.params and (e.id, path) not in f.reader_params:
            f.reader_params.add((e.id, path))
            changed = True
        return changed
    if isinstance(e, ast.Subscript) and isinstance(e.value, ast.Name) and isinstance(e.slice, ast.Constant):
        k = e.slice.value
        step = k if isinstance(k, int) else _key(k) if isinstance(k, str) else None
        if step is not None and len(path) < MAX_PATH:
            return _seed_expr(f, e.value, (step, *path))
        return False
    if path[:1] != ("*",):
        return False
    rest = path[1:]
    if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
        changed = False
        for x in e.elts:
            changed |= _seed_expr(f, x.value, path) if isinstance(x, ast.Starred) else _seed_expr(f, x, rest)
        return changed
    if isinstance(e, (ast.ListComp, ast.GeneratorExp, ast.SetComp)) and len(e.generators) == 1:
        gen = e.generators[0]
        # which slot of the iterated value's elements the element expression is
        elt, inner = e.elt, rest
        while isinstance(elt, ast.Subscript) and isinstance(elt.slice, ast.Constant):
            k = elt.slice.value
            if not isinstance(k, (int, str)):
                return False
            inner = ((k if isinstance(k, int) else _key(k)), *inner)
            elt = elt.value
        if isinstance(elt, ast.Call) and _fname(elt) == "str" and elt.args:
            elt = elt.args[0]
        if not isinstance(elt, ast.Name):
            return False
        if isinstance(gen.target, ast.Name) and gen.target.id == elt.id:
            return _seed_expr(f, gen.iter, ("*", *inner)[:MAX_PATH])
        if isinstance(gen.target, ast.Tuple):
            for t, slots in _slots(gen.target.elts):
                if isinstance(t, ast.Name) and t.id == elt.id:
                    changed = False
                    for slot in slots:
                        changed |= _seed_expr(f, gen.iter, ("*", slot, *inner)[:MAX_PATH])
                    return changed
    return False


def _slots(elts):
    """(element, the tuple slots it may stand for) of an unpacking target:
    after a starred element the arity is unknown, so a later element may be
    any slot from its own position on."""
    star = next((i for i, x in enumerate(elts) if isinstance(x, ast.Starred)), None)
    for i, x in enumerate(elts):
        if star is None or i < star:
            yield x, (i,)
        elif i == star:
            yield x, ()
        else:
            yield x, tuple(range(i - 1, MAX_PATH))


def analyse(repo: pathlib.Path, files: "list[pathlib.Path]") -> "list[Finding]":
    a = Analysis(repo, files)
    a.solve()
    return a.findings()
