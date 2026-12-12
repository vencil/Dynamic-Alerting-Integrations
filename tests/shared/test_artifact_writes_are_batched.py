"""No tool rewrites its tracked files one loop turn at a time (#4250).

`write_repo_artifact` rewrites ONE committed file. A tool that rewrites
several called it once per loop turn: a later target that cannot be written
(read-only, a FIFO, a directory that takes no new file) was refused with the
earlier ones already rewritten. `write_repo_artifacts` judges every target
first and writes only then. This guard keeps the per-turn shape from coming
back, read by AST from every Python file of the tree outside `tests/`
(`tests/_tree.repo_files`: tracked, or new and not ignored).

What is red:

  (a) A reference to `write_repo_artifact` that is not a call of it: the
      function handed on as a value (an argument, an assignment, a return),
      imported under another name (`import ... as w`), or looked up by
      string (`getattr(x, "write_repo_artifact")`). Each hides a call from
      (b). An `import` of it under its own name is not a reference (the
      re-export in `_lib_io` is one), and `_lib_output`, which defines it,
      holds none — so no file is excused.
  (b) A call of `write_repo_artifact` repeated by a loop — the target and
      body of a `for`, the test and body of a `while`, or a comprehension (all but its
      first iterable: the element, every `if`, every later iterable) —
      directly, or through a function of the SAME module that calls it
      (transitively: by name, `self.` / `cls.` for a method, or a name bound
      to a `lambda` — by `=` (annotated or chained) or `:=`; a lambda's body
      counts as where the lambda is). Applying a decorator is a call of it,
      `@deco` without parentheses included. Only a function's body waits for
      a call: a `def`'s decorators and defaults, and a whole `class` body,
      run where they are written, so a loop around them repeats them, and
      they belong to the function that holds the `def` / `class`. A function
      that only defines a writer with `def` (a factory) does not write by
      being called; one that builds a writer `lambda` does, a lambda's body
      counting as where it is (the safe direction). Also
      such a function handed to `map` / `starmap` / `filter` (or any
      `.map(...)`, an executor's included): that is the same loop, spelled
      as a call. Excused only up to the number of such sites
      ``(module path, enclosing function)`` holds in `ALLOWED` minus
      `REMOVED`, with a one-line reason: one more site in an excused
      function is red as a new function is (#4629 — an excuse was the whole
      function before).
  (c) Fewer sites than `ALLOWED` minus `REMOVED` (a site gone but not
      recorded in `REMOVED`), an `ALLOWED` key or count changed (frozen by
      digest, lowering one too: a site gone is recorded in `REMOVED`, never
      by editing `ALLOWED`; an excused function renamed or moved changes its
      key, and only a new digest, in review, takes that), a `REMOVED` key
      `ALLOWED` does not hold, or a key written twice in either literal (a
      dict keeps the last and says nothing).

What it cannot see: a helper in ANOTHER module that calls
`write_repo_artifact` (only the same module's functions are followed); a
call that is not by name — through a dict of callables, `functools.partial`
built elsewhere, `globals()[...]`, an attribute call other than `self.` /
`cls.` (`obj.write_json(...)`, `W.put(...)` are not matched); a same-module
writer handed on as a value to anything but a map (`run(main)` is the
everyday case, and not a loop); recursion standing in for a loop; and a
loop of `write_repo_artifacts` calls, one batch per turn (the batch entry is
not followed). `self.put()` is matched by name to ANY class's `put` that
writes — the safe direction. A nested writer reached through the value
its enclosing function returns (`factory()(p, t)`) is not followed either.
The counts are frozen, the places are not: in an excused function, one site
taken out and one put in elsewhere sum the same and stay green (so do two
same-named module-level definitions, which share a key), and a same-module
helper the excused site calls may come to write more files without the count
moving. A site is a loop row of `findings()`, not a write: one row per call
the loop repeats, however many loops wrap it (a second loop around an
excused site writes more files, same count), and one row for a writing
`lambda` handed to `map` however many writes it holds (inside a loop, it is
two rows: the loop and the map).
`REMOVED` itself is not frozen; like `test_engine_call_sites`' `MIGRATED`, it
slows a widening down and leaves it in the diff, it does not forbid one.
"""
from __future__ import annotations

import ast
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _tree import REPO_ROOT, repo_files  # noqa: E402

TARGET = "write_repo_artifact"

Key = tuple[str, str]

#: ``(module path, enclosing function)`` → (how many loop sites write one
#: file per turn there, why they may). The function is dotted through
#: enclosing classes / functions. The keys and counts are frozen by
#: `_ALLOWED_SHA256` (#4629): a new site is never excused here; one that
#: goes is recorded in `REMOVED`. The reasons may be reworded.
ALLOWED: dict[Key, tuple[int, str]] = {
    ("scripts/tools/_lib_output.py", "write_repo_artifacts"): (1,
        "the batch entry itself: it writes each file only after judging every one"),
    ("scripts/tools/dx/migrate_ssot_language.py", "execute_plan"): (2,
        "dormant pilot (language policy locked, #145): each file is read after "
        "the `git mv` before it and rewritten as it is read"),
    ("scripts/tools/ops/_init_generate.py", "run_init"): (1,
        "every target is judged by check_writable_artifact before the first "
        "write; one batch cannot hold the marker, made from the digests of the "
        "files written before it"),
    ("scripts/tools/dx/run_chaos_soak.py", "trigger_reload"): (1,
        "returns at the first carrier written, so one file per call; a carrier "
        "refused even at the write (a sticky directory) passes to the next"),
    ("scripts/tools/dx/run_chaos_soak.py", "main"): (1,
        "the soak's timed loop: each pass rewrites ONE carrier (trigger_reload "
        "takes the first it can write), so no later target is left to refuse"),
    ("scripts/tools/dx/add_frontmatter.py", "_run"): (1,
        "its loop calls process_file only on the read-only paths (--dry-run / "
        "--check); the writes go through write_files_content's one batch"),
    ("scripts/tools/dx/analyze_bench_history.py", "main"): (1,
        "each pass downloads one run into its own --cache-dir/run-<id> and "
        "writes that run's completion marker: the markers are independent, "
        "untracked cache entries, and one that cannot be written only leaves "
        "its run uncached"),
}
# init_project.py's run_init moved to _init_generate.py (the tool's split into
# `_init_*` siblings): same function, same one loop site, a new key.
_ALLOWED_SHA256 = "55e5463c70540404eb92b70e61d764b9ed22511656f84c384dfddf88b4986309"

#: Sites gone from an `ALLOWED` key since it was frozen: key → how many.
REMOVED: dict[Key, int] = {}


_LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp,
          ast.DictComp, ast.GeneratorExp)
#: Calls that run their first argument once per item: the loop, spelled as a call.
_MAPS = frozenset({"map", "starmap", "filter", "imap", "imap_unordered"})
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _deferred(parent: ast.AST, child: ast.AST) -> bool:
    """Does *child* of *parent* run later than *parent* is reached? Only a
    function's BODY does: its decorators, defaults and annotations run where
    the `def` is, and a class body runs where the `class` is. A lambda's body
    is not deferred here either: a lambda is most often called right where it
    is written (a `map`, a `sorted(key=...)`)."""
    return isinstance(parent, _FUNCS) and any(child is s for s in parent.body)


def _walk_now(roots: list[ast.AST]):
    """`ast.walk` over *roots*, minus the bodies of the functions defined in
    them: those run only when called, which the caller follows by name."""
    todo = list(roots)
    while todo:
        node = todo.pop()
        yield node
        todo.extend(c for c in ast.iter_child_nodes(node) if not _deferred(node, c))


def population() -> list[str]:
    """Every ``.py`` file of the tree outside ``tests/``, repo-relative."""
    rels = (p.relative_to(REPO_ROOT).as_posix() for p in repo_files(".py"))
    return sorted(rel for rel in rels if not rel.startswith("tests/"))


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    out = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            out[child] = node
    return out


def _repeated_parts(loop: ast.AST) -> list[ast.AST]:
    """The parts of *loop* that run once per turn."""
    if isinstance(loop, (ast.For, ast.AsyncFor)):
        return [loop.target, *loop.body]
    if isinstance(loop, ast.While):
        return [loop.test, *loop.body]
    parts = [loop.elt] if not isinstance(loop, ast.DictComp) else [loop.key, loop.value]
    for i, gen in enumerate(loop.generators):
        if i:
            parts.append(gen.iter)
        parts.extend([gen.target, *gen.ifs])
    return parts


def _in(node: ast.AST, roots: list[ast.AST]) -> bool:
    return any(node is r or any(node is n for n in ast.walk(r)) for r in roots)


def _scope_name(node: ast.AST, parents: dict) -> str:
    """The function *node* runs in, dotted through the classes that hold it:
    a default or decorator of ``g``, or a class body, runs in the function
    that holds the ``def`` / ``class`` (``<module>`` at the top)."""
    names = []
    child, p = node, parents.get(node)
    while p is not None:
        if _deferred(p, child) or (isinstance(p, ast.ClassDef) and names):
            names.append(p.name)
        child, p = p, parents.get(p)  # a lambda is no scope here (see `_deferred`)
    return ".".join(reversed(names)) or "<module>"


def _repeating_loop(node: ast.AST, parents: dict) -> ast.AST | None:
    """The loop that repeats *node* within the function it runs in, if any."""
    child, p = node, parents.get(node)
    while p is not None and not _deferred(p, child):
        # *node* itself, not the child on the path: in a comprehension that
        # child is an `ast.comprehension`, which holds the repeated `if`s and
        # later iterables but is itself none of them.
        if isinstance(p, _LOOPS) and _in(node, _repeated_parts(p)):
            return p
        child, p = p, parents.get(p)
    return None


def _callee(node: ast.AST, parents: dict) -> tuple[str, bool] | None:
    """``(name, is_method_call)`` of a call: ``f()`` → (f, False); ``self.f()``
    / ``cls.f()`` → (f, True); ``x.write_repo_artifact()`` → (it, False). A
    bare decorator (``@f``) is a call too: it is applied where the ``def`` is."""
    if isinstance(node, ast.Call):
        f = node.func
    elif any(node is d for d in getattr(parents.get(node), "decorator_list", ())):
        f = node
    else:
        return None
    if isinstance(f, ast.Name):
        return f.id, False
    if isinstance(f, ast.Attribute):
        if f.attr == TARGET:
            return TARGET, False
        if isinstance(f.value, ast.Name) and f.value.id in ("self", "cls"):
            return f.attr, True
    return None


def _writers(tree: ast.AST, parents: dict) -> dict[str, set[str]]:
    """Function names of this module that call `write_repo_artifact`,
    transitively: ``{"plain": {...}, "method": {...}}`` (a name defined in a
    class body is in both)."""
    funcs: dict[tuple[str, bool], list[ast.AST]] = {}
    def kinds(node: ast.AST) -> tuple[bool, ...]:
        """A name defined in a class body (through its `if` / `try` too) is
        a method AND a plain name: the class body itself calls it bare."""
        p = parents.get(node)
        while p is not None and not isinstance(p, (*_FUNCS, ast.Lambda, ast.ClassDef)):
            p = parents.get(p)
        return (True, False) if isinstance(p, ast.ClassDef) else (False,)

    for node in ast.walk(tree):
        if isinstance(node, _FUNCS):
            for k in kinds(node):
                funcs.setdefault((node.name, k), []).append(node)
        elif (isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
              and isinstance(node.value, ast.Lambda)):
            # `put = lambda p, t: write_repo_artifact(p, t)` (annotated,
            # chained or `:=`): a function by name.
            targets = (node.targets if isinstance(node, ast.Assign) else [node.target])
            for t in targets:
                if isinstance(t, ast.Name):
                    for k in kinds(node):
                        funcs.setdefault((t.id, k), []).append(node.value)
    plain, method = {TARGET}, set()
    changed = True
    while changed:
        changed = False
        for (name, is_method), defs in funcs.items():
            group = method if is_method else plain
            if name in group:
                continue
            for d in defs:
                # What a call runs: the body, not the defaults or decorators
                # (those ran at the `def`), nor a nested function's body.
                body = d.body if isinstance(d, _FUNCS) else [d.body]
                for c in _walk_now(body):
                    got = _callee(c, parents)
                    if got and got[0] in (method if got[1] else plain):
                        group.add(name)
                        changed = True
                        break
                if name in group:
                    break
    return {"plain": plain, "method": method}


def findings(source: str, rel: str = "<src>") -> list[tuple[str, str, int, str]]:
    """Every (a) / (b) hit in *source*: ``(kind, enclosing function, line,
    what)``. kind is ``"reference"`` or ``"loop"``."""
    tree = ast.parse(source, filename=rel)
    parents = _parents(tree)
    out = []

    def is_call_func(node: ast.AST) -> bool:
        p = parents.get(node)
        return isinstance(p, ast.Call) and p.func is node

    for node in ast.walk(tree):
        what = None
        if isinstance(node, ast.Name) and node.id == TARGET and not is_call_func(node):
            what = f"`{TARGET}` used as a value"
        elif isinstance(node, ast.Attribute) and node.attr == TARGET and not is_call_func(node):
            what = f"`.{TARGET}` used as a value"
        elif isinstance(node, ast.alias) and node.name.rsplit(".", 1)[-1] == TARGET \
                and node.asname not in (None, TARGET):
            what = f"`{TARGET}` imported as `{node.asname}`"
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id in ("getattr", "setattr", "hasattr")
              and any(isinstance(a, ast.Constant) and a.value == TARGET for a in node.args)):
            what = f"`{TARGET}` looked up by string ({node.func.id})"
        if what:
            out.append(("reference", _scope_name(node, parents),
                        getattr(node, "lineno", 0), what))

    writers = _writers(tree, parents)
    for node in ast.walk(tree):
        got = _callee(node, parents)
        if not got or got[0] not in writers["method" if got[1] else "plain"]:
            continue
        if _repeating_loop(node, parents) is None:
            continue
        via = "" if got[0] == TARGET else f" (calls `{TARGET}` in this module)"
        out.append(("loop", _scope_name(node, parents), node.lineno,
                    f"`{got[0]}()` repeated by a loop{via}"))

    # A writer handed to a map: the loop spelled as a call. (`write_repo_artifact`
    # itself handed on is already a reference above.)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        if name not in _MAPS:
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Name) and arg.id != TARGET and arg.id in writers["plain"]:
            what = arg.id
        elif (isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name)
              and arg.value.id in ("self", "cls") and arg.attr in writers["method"]):
            what = f"{arg.value.id}.{arg.attr}"
        elif isinstance(arg, ast.Lambda) and any(
                (got := _callee(c, parents))
                and got[0] in writers["method" if got[1] else "plain"]
                for c in ast.walk(arg.body)):
            what = "a lambda that writes"
        else:
            continue
        out.append(("loop", _scope_name(node, parents), node.lineno,
                    f"{what if what.startswith('a ') else f'`{what}`'} handed to "
                    f"`{name}` (calls `{TARGET}` in this module)"))
    return out


def scan_tree() -> dict[str, list[tuple[str, str, int, str]]]:
    out = {}
    for rel in population():
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        if TARGET not in text:
            continue
        hits = findings(text, rel)
        if hits:
            out[rel] = hits
    return out


@pytest.fixture(scope="module")
def tree_hits():
    return scan_tree()


def test_the_population_is_the_tree_outside_tests():
    pop = population()
    assert "scripts/tools/_lib_output.py" in pop
    assert "scripts/tools/ops/state_reconcile.py" in pop
    assert not any(rel.startswith("tests/") for rel in pop)


def test_no_reference_hides_a_call(tree_hits):
    bad = [f"{rel}:{line} in {fn}: {what}" for rel, hits in tree_hits.items()
           for kind, fn, line, what in hits if kind == "reference"]
    assert not bad, (
        f"`{TARGET}` reached other than by a call — the loop check below cannot "
        "follow it; call it by name, or hand the batch to write_repo_artifacts:\n  "
        + "\n  ".join(bad))


def _loop_sites(tree_hits) -> "Counter[Key]":
    return Counter((rel, fn) for rel, hits in tree_hits.items()
                   for kind, fn, _line, _what in hits if kind == "loop")


def _excused() -> dict[Key, int]:
    out = {k: n - REMOVED.get(k, 0) for k, (n, _why) in ALLOWED.items()}
    return {k: n for k, n in out.items() if n}


def _unexcused(tree_hits) -> "list[str]":
    sites, excused = _loop_sites(tree_hits), _excused()
    return [f"{rel}:{line} in {fn}: {what}" for rel, hits in tree_hits.items()
            for kind, fn, line, what in hits
            if kind == "loop" and sites[(rel, fn)] > excused.get((rel, fn), 0)]


def _not_recorded(tree_hits) -> "dict[str, str]":
    sites = _loop_sites(tree_hits)
    return {f"{rel} {fn}": f"{sites.get((rel, fn), 0)} < {n}"
            for (rel, fn), n in _excused().items() if sites.get((rel, fn), 0) < n}


def test_no_loop_writes_one_artifact_per_turn(tree_hits):
    bad = _unexcused(tree_hits)
    assert not bad, (
        "a loop writes one tracked file per turn: a later target that cannot "
        "be written leaves the earlier ones rewritten (#4250). Collect "
        "(path, content) and hand them to write_repo_artifacts once — ALLOWED "
        "is frozen (#4629), an excused function holds no more sites than it "
        "lists (every site of the function is named):\n  " + "\n  ".join(bad))


def test_a_site_gone_is_recorded(tree_hits):
    fewer = _not_recorded(tree_hits)
    assert not fewer, f"a loop write ALLOWED excuses is gone — record it in REMOVED: {fewer}"


def _as_excused() -> "dict[str, list[tuple[str, str, int, str]]]":
    """A tree holding exactly the sites still excused — `ALLOWED` minus
    `REMOVED` (not the live tree: these tests read the gate's arithmetic,
    whatever the tree holds now, and keep holding once a removal is
    recorded)."""
    hits: dict[str, list[tuple[str, str, int, str]]] = {}
    for (rel, fn), n in _excused().items():
        hits.setdefault(rel, []).extend(("loop", fn, i, "`w`") for i in range(1, n + 1))
    return hits


#: A key no real module holds: the arithmetic tests excuse it themselves, so
#: they measure the same thing whatever `ALLOWED` / `REMOVED` hold now.
_FAKE: Key = ("scripts/fake_module.py", "f")


def test_one_more_site_in_an_excused_function_is_red(monkeypatch):
    """#4629: an excuse covers the sites it counts, not the function — a new
    loop write in an excused function is named; one gone is asked for."""
    (rel, fn), n = _FAKE, 1
    monkeypatch.setitem(ALLOWED, _FAKE, (n, "x"))
    hits = _as_excused()
    assert _unexcused(hits) == [] and _not_recorded(hits) == {}
    hits[rel].append(("loop", fn, 99, "`w`"))
    named = _unexcused(hits)
    assert len(named) == n + 1 and f"{rel}:99 in {fn}: `w`" in named
    hits[rel] = [h for h in hits[rel] if h[1] != fn]
    assert _not_recorded(hits) == {f"{rel} {fn}": f"0 < {n}"}


def test_one_site_gone_of_two_is_asked_for_until_recorded(monkeypatch):
    (rel, fn), n = _FAKE, 2
    monkeypatch.setitem(ALLOWED, _FAKE, (n, "x"))
    full = _as_excused()
    hits = {r: list(h) for r, h in full.items()}
    del hits[rel][next(i for i, h in enumerate(hits[rel]) if h[1] == fn)]
    assert _not_recorded(hits) == {f"{rel} {fn}": f"{n - 1} < {n}"}
    monkeypatch.setitem(REMOVED, _FAKE, 1)
    assert _not_recorded(hits) == {} and _unexcused(hits) == []
    assert _unexcused(full)  # recorded gone, so the site coming back is new
    after = _as_excused()  # the synthetic tree follows REMOVED, so it stays green
    assert _unexcused(after) == [] and _not_recorded(after) == {}


def _digest(allowed: "dict[Key, tuple[int, str]]") -> str:
    import hashlib
    lines = sorted(f"{m}\t{f}\t{n}" for (m, f), (n, _why) in allowed.items())
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def test_allowed_is_frozen():
    """ALLOWED's keys and counts are what they were when #4629 froze them."""
    assert _digest(ALLOWED) == _ALLOWED_SHA256, (
        "ALLOWED's keys or counts changed. Added or widened: take it back and "
        "batch the new write. Lowered or removed: put ALLOWED back and record "
        "the site gone in REMOVED. Renamed or moved: only a new digest takes it.")
    widened = {**ALLOWED, ("scripts/tools/ops/_init_generate.py", "run_init"): (2, "x")}
    assert _digest(widened) != _ALLOWED_SHA256
    assert _digest({**ALLOWED, ("a.py", "f"): (1, "x")}) != _ALLOWED_SHA256
    reworded = {k: (n, why + ".") for k, (n, why) in ALLOWED.items()}
    assert _digest(reworded) == _ALLOWED_SHA256


def _removed_problems(removed: "dict[Key, int]", allowed) -> "list[str]":
    return ([f"{k}: not in ALLOWED" for k in sorted(set(removed) - set(allowed))]
            + [f"{k}: {n} not in 1..{allowed[k][0]}" for k, n in sorted(removed.items())
               if k in allowed and not 0 < n <= allowed[k][0]])


def test_removed_names_allowed_keys():
    assert _removed_problems(REMOVED, ALLOWED) == []
    assert all(isinstance(why, str) and why for _n, why in ALLOWED.values())
    k, (n, _why) = next(iter(sorted(ALLOWED.items())))
    assert _removed_problems({k: n + 1}, ALLOWED) and _removed_problems({k: 0}, ALLOWED)
    assert _removed_problems({("a.py", "f"): 1}, ALLOWED)
    assert _removed_problems({k: n}, ALLOWED) == []


def test_no_allowed_key_is_written_twice():
    """A dict literal keeps the LAST of two equal keys and says nothing.
    Read from this file's own source."""
    module = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    seen = 0
    for node in ast.walk(module):
        if (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                and node.target.id in ("ALLOWED", "REMOVED")):
            seen += 1
            assert isinstance(node.value, ast.Dict)
            keys = [ast.unparse(k) for k in node.value.keys]
            twice = sorted(k for k, n in Counter(keys).items() if n > 1)
            assert not twice, f"{node.target.id}: written twice: {twice}"
    assert seen == 2, "the ALLOWED / REMOVED literals were not found: this test measured nothing"


# --- must fire: the detector on synthetic sources ----------------------------

_MUST_FIRE = {
    "passed as a value": (
        "from _lib_output import write_repo_artifact\n"
        "def f(paths):\n"
        "    run(write_repo_artifact, paths)\n",
        ("reference", "f")),
    "an attribute passed as a value": (
        "import _lib_io\n"
        "def f():\n"
        "    w = _lib_io.write_repo_artifact\n",
        ("reference", "f")),
    "imported under another name": (
        "from _lib_io import write_repo_artifact as put\n",
        ("reference", "<module>")),
    "looked up by string": (
        "import _lib_output\n"
        "def f():\n"
        "    return getattr(_lib_output, 'write_repo_artifact')\n",
        ("reference", "f")),
    "a direct call in a for body": (
        "def f(items):\n"
        "    for p, t in items:\n"
        "        write_repo_artifact(p, t)\n",
        ("loop", "f")),
    "a direct call in a comprehension": (
        "def f(items):\n"
        "    return [_lib_io.write_repo_artifact(p, t) for p, t in items]\n",
        ("loop", "f")),
    "a while calling a same-module helper, transitively": (
        "def _put(p, t):\n"
        "    write_repo_artifact(p, t)\n"
        "def _emit(p, t):\n"
        "    _put(p, t)\n"
        "def f(q):\n"
        "    while q:\n"
        "        _emit(*q.pop())\n",
        ("loop", "f")),
    "an async for body": (
        "async def f(items):\n"
        "    async for p, t in items:\n"
        "        write_repo_artifact(p, t)\n",
        ("loop", "f")),
    "a while's test": (
        "def f(q):\n"
        "    while write_repo_artifact(*q.pop()):\n"
        "        pass\n",
        ("loop", "f")),
    "a set comprehension": (
        "def f(items):\n"
        "    return {write_repo_artifact(p, t) for p, t in items}\n",
        ("loop", "f")),
    "a dict comprehension": (
        "def f(items):\n"
        "    return {p: write_repo_artifact(p, t) for p, t in items}\n",
        ("loop", "f")),
    "a generator expression": (
        "def f(items):\n"
        "    return any(write_repo_artifact(p, t) for p, t in items)\n",
        ("loop", "f")),
    "a comprehension's if": (
        "def f(items):\n"
        "    return [p for p, t in items if write_repo_artifact(p, t)]\n",
        ("loop", "f")),
    "a comprehension's second iterable": (
        "def f(items):\n"
        "    return [y for x in items for y in write_repo_artifact(*x)]\n",
        ("loop", "f")),
    "looked up by string through setattr": (
        "def f(m, g):\n"
        "    setattr(m, 'write_repo_artifact', g)\n",
        ("reference", "f")),
    "looked up by string through hasattr": (
        "def f(m):\n"
        "    return hasattr(m, 'write_repo_artifact')\n",
        ("reference", "f")),
    "a transitive helper defined after its caller": (
        "def f(items):\n"
        "    for it in items:\n"
        "        _emit(*it)\n"
        "def _emit(p, t):\n"
        "    _put(p, t)\n"
        "def _put(p, t):\n"
        "    write_repo_artifact(p, t)\n",
        ("loop", "f")),
    "a lambda called in a comprehension": (
        "def f(items):\n"
        "    return [(lambda: write_repo_artifact(p, t))() for p, t in items]\n",
        ("loop", "f")),
    "a name bound to a lambda, called in a loop": (
        "put = lambda p, t: write_repo_artifact(p, t)\n"
        "def f(items):\n"
        "    for p, t in items:\n"
        "        put(p, t)\n",
        ("loop", "f")),
    "a lambda handed to map": (
        "def f(items):\n"
        "    return list(map(lambda it: write_repo_artifact(*it), items))\n",
        ("loop", "f")),
    "a helper handed to map": (
        "def _put(it):\n"
        "    write_repo_artifact(*it)\n"
        "def f(items):\n"
        "    return list(map(_put, items))\n",
        ("loop", "f")),
    "a helper handed to an executor's map": (
        "def _put(it):\n"
        "    write_repo_artifact(*it)\n"
        "def f(pool, items):\n"
        "    return list(pool.map(_put, items))\n",
        ("loop", "f")),
    "a method handed to map through self": (
        "class W:\n"
        "    def put(self, it):\n"
        "        write_repo_artifact(*it)\n"
        "    def all(self, items):\n"
        "        return list(map(self.put, items))\n",
        ("loop", "W.all")),
    "a default argument of a def in a loop": (
        "def f(items):\n"
        "    for p, t in items:\n"
        "        def g(v=write_repo_artifact(p, t)):\n"
        "            pass\n",
        ("loop", "f")),
    "a decorator of a def in a loop": (
        "def f(items):\n"
        "    for p, t in items:\n"
        "        @deco(write_repo_artifact(p, t))\n"
        "        def g():\n"
        "            pass\n",
        ("loop", "f")),
    "a class body in a loop": (
        "def f(items):\n"
        "    for p, t in items:\n"
        "        class C:\n"
        "            write_repo_artifact(p, t)\n",
        ("loop", "f")),
    "a class body in a module-level loop": (
        "for p, t in items:\n"
        "    class C:\n"
        "        write_repo_artifact(p, t)\n",
        ("loop", "<module>")),
    "a bare decorator that writes, applied in a loop": (
        "def deco(fn):\n"
        "    write_repo_artifact('p', 't')\n"
        "    return fn\n"
        "def f(items):\n"
        "    for _ in items:\n"
        "        @deco\n"
        "        def g():\n"
        "            pass\n",
        ("loop", "f")),
    "a for's target": (
        "def f(items, d):\n"
        "    for d[write_repo_artifact('p', 't')] in items:\n"
        "        pass\n",
        ("loop", "f")),
    "a method defined under an if of the class body": (
        "class W:\n"
        "    if True:\n"
        "        def put(self, p, t):\n"
        "            write_repo_artifact(p, t)\n"
        "    def all(self, items):\n"
        "        for p, t in items:\n"
        "            self.put(p, t)\n",
        ("loop", "W.all")),
    "a class-body lambda called bare in the class body's loop": (
        "class C:\n"
        "    put = lambda p, t: write_repo_artifact(p, t)\n"
        "    for p, t in items:\n"
        "        put(p, t)\n",
        ("loop", "<module>")),
    "a class-body def called bare in the class body's loop": (
        "class C:\n"
        "    def put(p, t):\n"
        "        write_repo_artifact(p, t)\n"
        "    for p, t in items:\n"
        "        put(p, t)\n",
        ("loop", "<module>")),
    "a class attribute bound to a lambda, called through self": (
        "class W:\n"
        "    put = lambda self, p, t: write_repo_artifact(p, t)\n"
        "    def all(self, items):\n"
        "        for p, t in items:\n"
        "            self.put(p, t)\n",
        ("loop", "W.all")),
    "a name bound to a lambda by :=": (
        "def f(items):\n"
        "    (put := lambda p, t: write_repo_artifact(p, t))\n"
        "    for p, t in items:\n"
        "        put(p, t)\n",
        ("loop", "f")),
    "a name bound to a lambda by a chained assignment": (
        "put = alias = lambda p, t: write_repo_artifact(p, t)\n"
        "def f(items):\n"
        "    for p, t in items:\n"
        "        put(p, t)\n",
        ("loop", "f")),
    "a factory that builds a writer lambda, called in a loop": (
        "def factory():\n"
        "    return lambda p, t: write_repo_artifact(p, t)\n"
        "def f(items):\n"
        "    for _ in items:\n"
        "        factory()\n",
        ("loop", "f")),
    "an annotated name bound to a lambda, called in a loop": (
        "put: object = lambda p, t: write_repo_artifact(p, t)\n"
        "def f(items):\n"
        "    for p, t in items:\n"
        "        put(p, t)\n",
        ("loop", "f")),
    "a nested writer the factory itself calls": (
        "def factory(p, t):\n"
        "    def put():\n"
        "        write_repo_artifact(p, t)\n"
        "    put()\n"
        "def f(items):\n"
        "    for p, t in items:\n"
        "        factory(p, t)\n",
        ("loop", "f")),
    "a method called through self in a loop": (
        "class W:\n"
        "    def put(self, p, t):\n"
        "        write_repo_artifact(p, t)\n"
        "    def all(self, items):\n"
        "        for p, t in items:\n"
        "            self.put(p, t)\n",
        ("loop", "W.all")),
}


@pytest.mark.parametrize("case", sorted(_MUST_FIRE))
def test_the_detector_fires_on(case):
    source, (kind, fn) = _MUST_FIRE[case]
    got = {(k, f) for k, f, _line, _what in findings(source)}
    assert (kind, fn) in got, got


_MUST_NOT_FIRE = {
    "one call outside any loop": (
        "from _lib_output import write_repo_artifact\n"
        "def f(p, t):\n"
        "    write_repo_artifact(p, t)\n"),
    "the batch entry outside a loop, its items built by one": (
        "from _lib_output import write_repo_artifacts\n"
        "def f(items):\n"
        "    write_repo_artifacts([(p, t) for p, t in items])\n"),
    "a writer called once after a loop that only collects": (
        "def _put(p, t):\n"
        "    write_repo_artifact(p, t)\n"
        "def f(items):\n"
        "    last = None\n"
        "    for it in items:\n"
        "        last = it\n"
        "    _put(*last)\n"),
    "a call in the for's iterable or else, run once": (
        "def f(items):\n"
        "    for x in [write_repo_artifact(*items[0])]:\n"
        "        pass\n"
        "    else:\n"
        "        write_repo_artifact(*items[1])\n"),
    "a function defined in a loop, called once outside it": (
        "def f(items):\n"
        "    for _ in items:\n"
        "        def g(p, t):\n"
        "            write_repo_artifact(p, t)\n"
        "    g(*items[0])\n"),
    "a factory that only defines a writer, called in a loop": (
        "def factory():\n"
        "    def put(p, t):\n"
        "        write_repo_artifact(p, t)\n"
        "    return put\n"
        "def f(items):\n"
        "    for _ in items:\n"
        "        factory()\n"),
    "a writer's default argument, the writer called in a loop": (
        "def g(v=write_repo_artifact('p', 't')):\n"
        "    pass\n"
        "def f(items):\n"
        "    for _ in items:\n"
        "        g()\n"),
    "an import under its own name (a re-export)": (
        "from _lib_output import write_repo_artifact  # noqa: F401\n"
        "from _lib_output import write_repo_artifact as write_repo_artifact\n"),
    "a writer handed on as a value, not to a map": (
        "def main():\n"
        "    write_repo_artifact('p', 't')\n"
        "def entry():\n"
        "    return run(main)\n"),
    "a lambda called once, outside a loop": (
        "def f(p, t):\n"
        "    (lambda: write_repo_artifact(p, t))()\n"),
    "the name in a string or docstring": (
        '"""write_repo_artifact in a loop is red."""\n'
        "X = ('_lib_output.write_repo_artifact',)\n"),
}


@pytest.mark.parametrize("case", sorted(_MUST_NOT_FIRE))
def test_the_detector_stays_quiet_on(case):
    assert findings(_MUST_NOT_FIRE[case]) == []


#: `da-tools init` is init_project.py plus its `_init_*` parts; only this one
#: of them writes files. The scan above follows a writer helper only inside
#: its own module, so a part that imported `_write_file` and looped over it
#: would be invisible to it — this keeps every write where the scan looks.
_INIT_WRITER_MODULE = "_init_generate.py"
_INIT_WRITER_NAMES = frozenset({"_write_file", TARGET, f"{TARGET}s"})


def test_init_writes_stay_in_the_module_the_scan_follows():
    ops = REPO_ROOT / "scripts/tools/ops"
    parts = [ops / "init_project.py", *sorted(ops.glob("_init_*.py"))]
    assert ops / _INIT_WRITER_MODULE in parts, "the init writer module moved"
    offenders = []
    for path in parts:
        if path.name == _INIT_WRITER_MODULE:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = (node.id if isinstance(node, ast.Name)
                    else node.attr if isinstance(node, ast.Attribute)
                    else None)
            if isinstance(node, ast.ImportFrom):
                hit = [a.name for a in node.names if a.name in _INIT_WRITER_NAMES]
                if hit:
                    offenders.append(f"{path.name}:{node.lineno} imports {hit}")
            elif name in _INIT_WRITER_NAMES:
                offenders.append(f"{path.name}:{node.lineno} uses {name}")
    assert not offenders, (
        "an init part other than " + _INIT_WRITER_MODULE + " reaches a file "
        "writer, where test_no_loop_writes_one_artifact_per_turn cannot follow "
        "it; write through run_init instead: " + "; ".join(offenders))
