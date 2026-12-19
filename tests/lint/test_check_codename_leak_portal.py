"""The codename lints read the portal through a parser (#4369, #4402).

Pinned contracts
----------------
1. **Only user-visible text is scanned** in the portal: string literals,
   template literal text, JSX text and JSX attribute strings. ``//``,
   ``/* */`` and JSDoc comments and the YAML front matter (stripped by the
   build's own ``stripFrontmatter``) are not. A ``//`` inside a string is
   still a string. A JSON data file: every string token, keys included.
2. **Diff mode reads a shipped file whole**: a file a PR first imports
   into the bundle ships all its old text.
3. **Scope is what the portal ships** (esbuild's metafile, ``build.mjs
   --inputs``): an imported JSON file is scanned, and so is a repo file
   outside the portal that it imports or a symlink points at; a source
   nothing imports is not. A data file the sources fetch at run time
   (``fetchPageData('<literal>')``, #4465) is scanned too; a fetchPageData
   use whose file cannot be read off the code is exit 2. A Markdown file
   under the portal is not a portal file (#4457): it is in the Markdown
   scope like any other.
4. **No verdict is exit 2**: no node, no typescript under the portal, or
   inputs that cannot be listed (a build that fails, no esbuild, none of the
   portal's own files among them), an input outside the repo or not a
   regular file (``?`` suffix, ``data:`` URL), a shipped file that is not
   UTF-8. Never an empty, clean scope.
5. **Layer 2** (check_codename_gate) reads the portal through the same
   functions: comments are not leaks, visible text is.
6. **Parity**: both hooks' ``files:`` match exactly the tracked files in the
   scan.

The parse and the bundle are the real ones (the lockfile's typescript and
esbuild under tools/portal/node_modules), so those tests need ``make
portal-deps``; without it they skip, and with ``VIBE_REQUIRE_PORTAL_ESBUILD=1``
(the CI test jobs install the portal deps) a missing install fails instead.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

import _lib_portal_bundle  # noqa: E402
import check_codename_leak as ccl  # noqa: E402
from _platform_fs import symlink_or_skip  # noqa: E402
from _workflow_steps import load_precommit  # noqa: E402

_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_codename_leak.py"
_PORTAL = REPO_ROOT / "tools" / "portal"


def _require_parser() -> None:
    if (_PORTAL / "node_modules" / "typescript" / "package.json").is_file() \
            and shutil.which("node"):
        return
    msg = "the portal's typescript is not installed (make portal-deps) or node is missing"
    if os.environ.get("VIBE_REQUIRE_PORTAL_ESBUILD") == "1":
        pytest.fail(f"VIBE_REQUIRE_PORTAL_ESBUILD=1 but {msg} — the CI install step regressed")
    pytest.skip(msg)


def _hits(tmp_path: Path, name: str, source: str):
    """(line, match) of every finding in *source*, parsed as the lint does."""
    _require_parser()
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    nodes = ccl.extract_visible_text([path])[path]
    return [(ln, match) for ln, _label, match, _ in ccl.scan_nodes(nodes)]


# ── what is visible ────────────────────────────────────────────────────────

@pytest.mark.parametrize("source,line", [
    ("export const a = 'see PR-12';\n", 1),
    ('export const a = "http://x PR-12";\n', 1),          # `//` inside a string
    ("export const a = `see PR-12`;\n", 1),                # no substitution
    ("export const a = (n) => `${n} in PR-12 and ${n}`;\n", 1),   # template middle
    ("const n = 1;\nexport const a = `x\n${n}\nPR-12 tail`;\n", 4),  # template tail
    ("export default () => <p>\n  shipped in PR-12\n</p>;\n", 2),  # JSX text
    ('export default () => <p title="PR-12">x</p>;\n', 1),        # JSX attribute
    ("export default () => <p title={'PR-12'}>x</p>;\n", 1),
])
def test_user_visible_codenames_are_caught(tmp_path, source, line):
    assert _hits(tmp_path, "a.jsx", source) == [(line, "PR-12")]


@pytest.mark.parametrize("source", [
    "// PR-12 note\nexport const a = 1;\n",
    "export const a = 1; // PR-12 trailing\n",
    "/* PR-12 block */\nexport const a = 1;\n",
    "/**\n * JSDoc: shipped in PR-12\n */\nexport function f() { return 1; }\n",
    "export default () => <p>{/* PR-12 */}ok</p>;\n",
    "---\ntitle: tool\npurpose: |\n  from PR-12\n---\nexport const a = 'ok';\n",
])
def test_comments_and_front_matter_are_not_scanned(tmp_path, source):
    assert _hits(tmp_path, "a.jsx", source) == []


def test_front_matter_keeps_the_file_line_numbers(tmp_path):
    source = "---\ntitle: t\n---\nexport const a = 1;\nexport const b = 'PR-7';\n"
    assert _hits(tmp_path, "a.jsx", source) == [(5, "PR-7")]


@pytest.mark.parametrize("name", ["a.js", "a.ts", "a.tsx"])
def test_every_portal_suffix_is_parsed(tmp_path, name):
    source = "export const a: string = 'PR-3';\n" if name.startswith("a.t") \
        else "export const a = 'PR-3';\n"
    assert _hits(tmp_path, name, source) == [(1, "PR-3")]


def test_a_file_the_parser_cannot_read_is_no_verdict(tmp_path):
    _require_parser()
    path = tmp_path / "broken.jsx"
    path.write_text("export const a = 'PR-1';\nexport default () => <p>;\n", encoding="utf-8")
    with pytest.raises(ccl.PortalParseUnavailable, match="could not parse"):
        ccl.extract_visible_text([path])


def test_scan_nodes_reports_each_hit_at_its_line():
    nodes = [(3, 5, "x\nPR-1 y\nz"), (9, 9, "'B-2'")]
    assert [(h[0], h[2]) for h in ccl.scan_nodes(nodes)] == [(4, "PR-1"), (9, "B-2")]


@pytest.mark.parametrize("name,data", [
    ("a.json", b'{"t": "caf\xe9 C-8"}'),
    ("a.jsx", b"export const a = 'caf\xe9 C-8';\n"),
])
def test_a_shipped_file_that_is_not_utf8_is_no_verdict(tmp_path, name, data):
    """esbuild ships it all the same; unread is unscanned, not clean."""
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(ccl.PortalParseUnavailable, match="cannot be read as UTF-8"):
        ccl.extract_visible_text([path])


def test_portal_files_are_those_it_ships_not_those_under_its_tree(monkeypatch):
    """#4457: being under tools/portal does not make a file the portal's; a
    file it does not ship (its README) is read like any other file."""
    shipped = _PORTAL / "src" / "x" / "a.jsx"
    monkeypatch.setattr(ccl, "_SHIPPED", frozenset({shipped.resolve()}))
    assert ccl.is_portal_file(shipped)
    assert not ccl.is_portal_file(_PORTAL / "README.md")
    assert not ccl.is_portal_file(_PORTAL / "src" / "x" / "b.jsx")
    assert not ccl.is_portal_file(REPO_ROOT / "docs" / "a.js")


def test_the_portal_readme_is_scanned():
    """#4457: tools/portal/README.md is a Markdown file of the repo, not a
    portal file that the bundle leaves out."""
    _require_bundler()
    scanned = {p.relative_to(REPO_ROOT).as_posix() for p in ccl.iter_files(ccl.DEFAULT_SCAN_PATHS)}
    assert "tools/portal/README.md" in scanned
    assert "tools/portal/src/interactive/tools/_common/README.md" in scanned
    assert "tools/portal/CLAUDE.md" not in scanned


def test_a_shipped_file_outside_the_portal_is_a_portal_file(monkeypatch):
    outside = REPO_ROOT / "docs" / "assets" / "x.json"
    monkeypatch.setattr(ccl, "_SHIPPED", frozenset({outside.resolve()}))
    assert ccl.is_portal_file(outside)


# ── JSON: every string token, keys included ────────────────────────────────

def test_json_strings_keys_included_are_the_text():
    text = '{\n  "C-8": 1,\n  "a": ["x", "see PR-12"],\n  "n": 12,\n  "esc": "q\\"PR-3"\n}\n'
    nodes = ccl.json_string_nodes(text)
    assert ("C-8" in nodes[0][2]) and nodes[0][:2] == (2, 2)
    hits = [(ln, m) for ln, _l, m, _ in ccl.scan_nodes(nodes)]
    assert hits == [(2, "C-8"), (3, "PR-12"), (5, "PR-3")]


def test_json_numbers_and_structure_are_not_text():
    assert ccl.scan_nodes(ccl.json_string_nodes('{"a": [1, 2], "b": true}')) == []


def test_json_that_is_not_json_is_no_verdict(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"a": "PR-1",}', encoding="utf-8")
    with pytest.raises(ccl.PortalParseUnavailable, match="is not JSON"):
        ccl.extract_visible_text([bad])


def test_a_shipped_file_nothing_reads_is_no_verdict(tmp_path):
    css = tmp_path / "a.css"
    css.write_text(".a{}", encoding="utf-8")
    with pytest.raises(ccl.PortalParseUnavailable, match="nothing here reads"):
        ccl.extract_visible_text([css])


# ── scope: what the bundle ships (esbuild's metafile, #4402) ───────────────

def _require_bundler() -> None:
    _require_parser()
    if (_PORTAL / "node_modules" / "esbuild" / "package.json").is_file():
        return
    msg = "the portal's esbuild is not installed (make portal-deps)"
    if os.environ.get("VIBE_REQUIRE_PORTAL_ESBUILD") == "1":
        pytest.fail(f"VIBE_REQUIRE_PORTAL_ESBUILD=1 but {msg} — the CI install step regressed")
    pytest.skip(msg)


_REGISTRY = "tools:\n- key: tool\n  file: tools/portal/src/main.jsx\n"


def _portal_fixture(tmp_path: Path, *, entry_imports: str = "import './../src/tool.jsx';\n",
                    files: dict[str, str] | None = None, node_modules: bool = True,
                    repo_files: dict[str, str | bytes] | None = None,
                    links: dict[str, Path] | None = None,
                    registry: str = _REGISTRY) -> Path:
    """A repo root holding a one-tool portal built by the real build.mjs: the
    registry's one tool is src/main.jsx, which imports src/tool.jsx (which
    imports src/data.json; a test may replace it with a file that has no
    default export), and every generated entry imports
    entries/mount-tool.jsx, which here starts with *entry_imports*. *repo_files* are written relative to the repo root
    (outside the portal); *links* are symlinks under the portal (relative
    path → target); *registry* is docs/assets/tool-registry.yaml."""
    root = tmp_path / "repo"
    portal = root / "tools" / "portal"
    (portal / "entries").mkdir(parents=True)
    (portal / "src").mkdir()
    for name in ("build.mjs", "esbuild-shared.mjs", "registry-entries.mjs"):
        shutil.copy(_PORTAL / name, portal / name)
    if node_modules:
        symlink_or_skip(_PORTAL / "node_modules", portal / "node_modules", target_is_directory=True)
    (root / "docs" / "assets").mkdir(parents=True)
    (root / "docs" / "assets" / "tool-registry.yaml").write_text(registry, encoding="utf-8")
    (portal / "entries" / "mount-tool.jsx").write_text(
        entry_imports + "export function mountTool() {}\n", encoding="utf-8")
    base = {
        "src/main.jsx": "import './tool.jsx';\nexport default () => null;\n",
        "src/tool.jsx": "// C-8 note\nimport data from './data.json';\n"
                        "export default () => <p>{data.title}</p>;\n",
        "src/data.json": '{\n  "title": "clean"\n}\n',
        "src/README.md": "# dev notes\n\nWave 1 / C-8 history\n",
        "src/orphan.jsx": "export const a = 'C-8';\n",
        "CLAUDE.md": "C-8 for agents\n",
    }
    base.update(files or {})
    for rel, text in base.items():
        (portal / rel).parent.mkdir(parents=True, exist_ok=True)
        (portal / rel).write_text(text, encoding="utf-8")
    for rel, data in (repo_files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            (root / rel).write_bytes(data)
        else:
            (root / rel).write_text(data, encoding="utf-8")
    for rel, target in (links or {}).items():
        symlink_or_skip(target, portal / rel)
    return root


def _use_fixture(monkeypatch, root: Path) -> None:
    monkeypatch.setattr(ccl, "REPO_ROOT", root)
    monkeypatch.setattr(ccl, "PORTAL_DIR", root / "tools" / "portal")
    monkeypatch.setattr(ccl, "DEFAULT_SCAN_PATHS", [ccl.PORTAL_ROOT])


def _layer1(monkeypatch, capsys, *argv: str) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["check_codename_leak.py", "--full-scan", *argv])
    monkeypatch.delenv("PR_BODY", raising=False)
    rc = ccl.main()
    out = capsys.readouterr()
    return rc, out.out + out.err


def test_the_scope_is_what_the_bundle_ships(tmp_path):
    _require_bundler()
    root = _portal_fixture(tmp_path)
    portal = root / "tools" / "portal"
    shipped = {p.relative_to(portal.resolve()).as_posix()
               for p in _lib_portal_bundle.shipped_files(portal, repo_root=root)}
    assert shipped == {"entries/mount-tool.jsx", "src/main.jsx", "src/tool.jsx", "src/data.json"}


def test_a_clean_bundle_passes_though_unshipped_files_carry_codenames(
        tmp_path, monkeypatch, capsys):
    """README.md, CLAUDE.md, a source nothing imports, and a comment in a
    shipped source all hold C-8: none of it ships to a user."""
    _require_bundler()
    _use_fixture(monkeypatch, _portal_fixture(tmp_path))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out
    # mount-tool.jsx, main.jsx, tool.jsx, data.json, and the registry (#4850)
    assert "in 5 file(s)" in out, out


@pytest.mark.parametrize("data,line", [
    ('{\n  "title": "shipped in C-8"\n}\n', 2),
    ('{\n  "title": "ok",\n  "C-8": "x"\n}\n', 3),       # a key is text too
])
def test_a_codename_in_shipped_json_is_caught(tmp_path, monkeypatch, capsys, data, line):
    _require_bundler()
    _use_fixture(monkeypatch, _portal_fixture(tmp_path, files={"src/data.json": data}))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 1, out
    assert f"tools/portal/src/data.json:{line}: [Letter-prefix planning id] 'C-8'" in out, out
    assert "checked whole" in out, out          # the multi-line literal note


def test_an_entry_file_is_in_scope(tmp_path, monkeypatch, capsys):
    _require_bundler()
    entry = "import './../src/tool.jsx';\nexport const t = 'PR-12';\n"
    _use_fixture(monkeypatch, _portal_fixture(tmp_path, entry_imports=entry))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 1 and "entries/mount-tool.jsx:2" in out, out


_IMPORTS_LEAK = ("import leak from '../../../docs/assets/leak.json';\n"
                 "export default () => <p>{leak.title}</p>;\n")


def test_a_repo_file_outside_the_portal_that_it_imports_is_scanned(tmp_path, monkeypatch, capsys):
    """It ships: its strings reach the user like the portal's own."""
    _require_bundler()
    root = _portal_fixture(tmp_path, files={"src/tool.jsx": _IMPORTS_LEAK},
                           repo_files={"docs/assets/leak.json": '{\n  "title": "since C-8"\n}\n'})
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 1, out
    assert "docs/assets/leak.json:2: [Letter-prefix planning id] 'C-8'" in out, out


def test_a_symlink_to_a_repo_file_outside_the_portal_is_scanned(tmp_path, monkeypatch, capsys):
    _require_bundler()
    root = tmp_path / "repo"
    tool = "import d from './link.json';\nexport default () => <p>{d.title}</p>;\n"
    root = _portal_fixture(tmp_path, files={"src/tool.jsx": tool},
                           repo_files={"docs/real.json": '{"title": "Wave 2 notes"}\n'},
                           links={"src/link.json": root / "docs" / "real.json"})
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 1, out
    assert "docs/real.json:1: [Wave N] 'Wave 2'" in out, out


def test_a_symlink_to_a_file_outside_the_repo_is_exit_2(tmp_path, monkeypatch, capsys):
    """Its text ships, and this repo's lints have no say over it."""
    _require_bundler()
    outside = tmp_path / "elsewhere" / "real.json"
    outside.parent.mkdir()
    outside.write_text('{"title": "ok"}\n', encoding="utf-8")
    tool = "import d from './link.json';\nexport default () => <p>{d.title}</p>;\n"
    root = _portal_fixture(tmp_path, files={"src/tool.jsx": tool},
                           links={"src/link.json": outside})
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2, out
    assert "outside the repo" in out and "was not scanned" in out, out


@pytest.mark.parametrize("spec", ["./leak5.js?.json", "./leak5.js#x.jsx"])
def test_an_import_with_a_query_or_hash_suffix_is_exit_2_by_name(tmp_path, monkeypatch, capsys, spec):
    _require_bundler()
    tool = f"import * as d from '{spec}';\nexport default () => <p>{{String(d)}}</p>;\n"
    root = _portal_fixture(tmp_path, files={"src/tool.jsx": tool,
                                            "src/leak5.js": "export const t = 'C-8';\n"})
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2, out
    assert "not a regular file" in out, out


def test_a_shipped_json_that_is_not_utf8_is_exit_2(tmp_path, monkeypatch, capsys):
    _require_bundler()
    root = _portal_fixture(tmp_path)
    (root / "tools" / "portal" / "src" / "data.json").write_bytes(b'{"title": "caf\xe9 C-8"}')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2 and "cannot be read as UTF-8" in out, out


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", check=True, timeout=60).stdout.strip()


def test_diff_mode_reads_a_file_first_imported_by_this_pr_whole(tmp_path, monkeypatch, capsys):
    """Base: src/lib/rel.js holds C-8 and nothing imports it. Head: tool.jsx
    imports it; rel.js has no added line, and ships all the same."""
    _require_bundler()
    root = _portal_fixture(tmp_path, files={"src/lib/rel.js": "export const t = 'see C-8';\n"})
    _git(root, "init", "-q")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")
    base = _git(root, "rev-parse", "HEAD")
    (root / "tools" / "portal" / "src" / "tool.jsx").write_text(
        "import data from './data.json';\nimport { t } from './lib/rel.js';\n"
        "export default () => <p>{data.title}{t}</p>;\n", encoding="utf-8")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-am", "head")
    _use_fixture(monkeypatch, root)
    import _lint_helpers
    monkeypatch.setattr(_lint_helpers, "REPO_ROOT", root)
    monkeypatch.setattr(sys, "argv", ["check_codename_leak.py", "--ci", "--diff-base", base])
    monkeypatch.delenv("PR_BODY", raising=False)
    rc = ccl.main()
    out = capsys.readouterr()
    text = out.out + out.err
    assert rc == 1, text
    assert "src/lib/rel.js:1: [Letter-prefix planning id] 'C-8'" in text, text
    assert f"mode=diff vs {base}" in text, text


@pytest.mark.parametrize("ci", [["--ci"], []], ids=["ci", "report"])
@pytest.mark.parametrize("break_it", ["unresolved-import", "no-node-modules"])
def test_inputs_that_cannot_be_listed_are_exit_2(tmp_path, monkeypatch, capsys, ci, break_it):
    _require_bundler()
    root = (_portal_fixture(tmp_path, entry_imports="import './../src/missing.jsx';\n")
            if break_it == "unresolved-import"
            else _portal_fixture(tmp_path, node_modules=False))
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, *ci)
    assert rc == 2, out
    assert "build.mjs --inputs" in out and "was not scanned" in out, out


def _fake_build(tmp_path: Path, inputs: list[str]) -> Path:
    portal = tmp_path / "repo" / "portal"
    portal.mkdir(parents=True)
    (portal / "build.mjs").write_text(
        f"process.stdout.write(JSON.stringify({inputs!r}));\n", encoding="utf-8")
    return portal


def test_inputs_with_no_portal_file_are_no_verdict(tmp_path, monkeypatch):
    """A bundle whose metafile lists only the build's virtual modules leaves
    the scope unknown: not an empty (clean) scope."""
    if not shutil.which("node"):
        pytest.skip("node is not on PATH")
    portal = _fake_build(tmp_path, ["portal-entry:tool"])
    with pytest.raises(_lib_portal_bundle.PortalBundleUnavailable, match="none of them a portal file"):
        _lib_portal_bundle.shipped_files(portal, repo_root=portal.parent)
    (portal / "build.mjs").write_text("process.stdout.write('[]');\n", encoding="utf-8")
    with pytest.raises(_lib_portal_bundle.PortalBundleUnavailable, match="non-empty list"):
        _lib_portal_bundle.shipped_files(portal, repo_root=portal.parent)


@pytest.mark.parametrize("raw,why", [
    ("other-ns:thing", "virtual module the build does not define"),
    # #4527: lucide-react is bundled from node_modules; the old virtual module is refused.
    ("lucide-virtual:lucide-react", "virtual module the build does not define"),
    ("{portal}/a.js?.json", "not a regular file"),
    ("{portal}/<data:application/json,{{}}>", "not a regular file"),
    ("{portal}/gone.jsx", "not a regular file"),
])
def test_an_input_that_is_not_a_repo_file_is_no_verdict(tmp_path, raw, why):
    if not shutil.which("node"):
        pytest.skip("node is not on PATH")
    portal = tmp_path / "repo" / "portal"
    portal.mkdir(parents=True)
    (portal / "a.js").write_text("export const a = 1;\n", encoding="utf-8")
    (portal / "build.mjs").write_text(
        "process.stdout.write(JSON.stringify(%r));\n"
        % [str(portal / "a.js"), raw.format(portal=portal)], encoding="utf-8")
    with pytest.raises(_lib_portal_bundle.PortalBundleUnavailable, match=why):
        _lib_portal_bundle.shipped_files(portal, repo_root=portal.parent)


def test_a_failed_listing_is_exit_2_not_an_empty_scope(monkeypatch, capsys):
    def boom(_portal, **_kw):
        raise _lib_portal_bundle.PortalBundleUnavailable("no inputs (test)")
    monkeypatch.setattr(_lib_portal_bundle, "shipped_files", boom)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2 and "no inputs (test)" in out, out


# ── runtime data: the files the portal loads at run time (#4465) ───────────

_API_REL = "src/interactive/tools/_common/api/api-fetch.js"
_API = "export async function fetchPageData(name) { return fetch(name); }\n"
_FROM_TOOL = "./interactive/tools/_common/api/api-fetch.js"


def _fetching_fixture(tmp_path: Path, call: str, *, data: str | None = '{"title": "Wave 2"}\n',
                      extra: str = "", imports: str | None = None,
                      files: dict[str, str] | None = None,
                      repo_files: dict[str, str] | None = None) -> Path:
    """A portal whose tool fetches through *call*, fetchPageData defined where
    the portal's is, docs/assets/page.json holding *data* (None: no such file)."""
    head = f"import {{ fetchPageData }} from '{_FROM_TOOL}';\n" if imports is None else imports
    tool = head + extra + f"export default () => {{ {call}; return <p>x</p>; }};\n"
    rf = {} if data is None else {"docs/assets/page.json": data}
    rf.update(repo_files or {})
    return _portal_fixture(tmp_path, files={"src/tool.jsx": tool, _API_REL: _API, **(files or {})},
                           repo_files=rf)


_NS = f"import * as api from '{_FROM_TOOL}';\n"


@pytest.mark.parametrize("call,imports", [
    ("fetchPageData('page.json')", None),
    ('fetchPageData("page.json")', None),
    ("fetchPageData(`page.json`)", None),
    ("api.fetchPageData('page.json')", _NS),
    ("api['fetchPageData']('page.json')", _NS),          # N4: a literal key
    ("api[`fetchPageData`]('page.json')", _NS),
    ("api?.['fetchPageData']('page.json')", _NS),
])
def test_a_data_file_the_portal_fetches_is_scanned(tmp_path, monkeypatch, capsys, call, imports):
    """Not imported, so not a bundle input; its strings reach the reader all
    the same."""
    _require_bundler()
    _use_fixture(monkeypatch, _fetching_fixture(tmp_path, call, imports=imports))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 1, out
    assert "docs/assets/page.json:1: [Wave N] 'Wave 2'" in out, out


@pytest.mark.parametrize("name,body,rc,needle", [
    ("page.yaml", "title: Wave 2\n", 1, "docs/assets/page.yaml:1: [Wave N] 'Wave 2'"),
    ("page.yml", "items:\n  - ok\n  - Wave 2\n", 1, "docs/assets/page.yml:3: [Wave N]"),
    ("page.yaml", "desc: |\n  fine\n  Wave 2\n", 1, "docs/assets/page.yaml:3: [Wave N]"),
    ("page.yaml", "title: ok\ncount: 3\n", 0, ""),
    ("page.yaml", "title: [unclosed\n", 2, "is not YAML"),
])
def test_a_fetched_yaml_file_is_scanned(tmp_path, monkeypatch, capsys, name, body, rc, needle):
    """#4570 (CodeRabbit round 7): fetchPageData takes YAML too
    (api-fetch.js ``PAGE_DATA``); with no reader for it, every such call was
    an exit 2 while lint-policy said the file is "not scanned". Its strings
    are read like a JSON file's."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, f"fetchPageData('{name}')", data=None,
                             repo_files={f"docs/assets/{name}": body})
    _use_fixture(monkeypatch, root)
    got, out = _layer1(monkeypatch, capsys, "--ci")
    assert got == rc and needle in out, out


@pytest.mark.parametrize("body,lines", [
    ("desc: |\n  fine\n  Wave 2\n", [3]),
    ("desc: >\n  fine\n  Wave 2\n", [3]),
    ("title: ok and\n  Wave 2\n", [2]),
    ('t: "a\\nWave 2"\n', [1]),            # an escaped newline: one source line
    ("desc: >\n  fine Wave\n  2\n", [1]),   # folded: the match is in the value only
    ("k: &x Wave 2\nj: *x\n", [1]),
    # #4825 review: a block scalar's header comment is not its text
    ("desc: | # Wave 2\n  fine\n", []),
    ("desc: > # Wave 2\n  fine\n", []),
    ("desc: |\n  Wave 2\n", [2]),
])
def test_a_yaml_scalar_is_reported_at_its_source_line(body, lines):
    """#4570: a block, folded or multi-line plain scalar was reported at its
    first line plus the offset of a line in its processed value."""
    got = [line for line, *_ in ccl.scan_nodes(ccl.yaml_string_nodes(body))]
    assert got == lines, got


def test_a_clean_fetched_data_file_passes(tmp_path, monkeypatch, capsys):
    _require_bundler()
    root = _fetching_fixture(tmp_path, "fetchPageData('page.json')", data='{"title": "ok"}\n')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out
    assert ccl.is_portal_file(root / "docs" / "assets" / "page.json")


_BARREL = {"src/barrel.js": "export * from './interactive/tools/_common/api/api-fetch.js';\n"}
_API_FROM_SRC = "./interactive/tools/_common/api/api-fetch.js"
#: import * as a; export { a }: a namespace handed on under a plain name.
_BARREL2 = {"src/barrel2.js": f"import * as a from '{_API_FROM_SRC}';\nexport {{ a }};\n"}
#: ... as the default export.
_BARREL3 = {"src/barrel3.js": f"import * as a from '{_API_FROM_SRC}';\nexport default a;\n"}
#: export * as x from: and through a second barrel.
_BARREL4 = {"src/barrel5.js": f"export * as x from '{_API_FROM_SRC}';\n",
            "src/barrel4.js": "export * from './barrel5.js';\n"}
_NS_WHY = "used other than as ns.name or ns['literal']"


_API_TWO = ("export async function fetchPageData(name) { return fetch(name); }\n"
            "export const apiFetch = (url) => url;\n")


@pytest.mark.parametrize("barrel,rc", [
    # #4570 (CodeRabbit round 7): a barrel that re-exports only apiFetch does
    # not hold fetchPageData; its namespace is an ordinary value.
    (f"export {{ apiFetch }} from '{_API_FROM_SRC}';\n", 0),
    (f"export {{ apiFetch as get }} from '{_API_FROM_SRC}';\n", 0),
    # controls: the barrels that DO hold it stay fetch modules
    (f"export {{ fetchPageData }} from '{_API_FROM_SRC}';\n", 2),
    (f"export * from '{_API_FROM_SRC}';\n", 2),
])
def test_a_barrel_holds_fetch_page_data_only_if_it_re_exports_it(
        tmp_path, monkeypatch, capsys, barrel, rc):
    _require_bundler()
    root = _portal_fixture(tmp_path, files={
        "src/tool.jsx": "import * as b from './barrel.js';\n"
                        "export default () => { String(b); return <p>x</p>; };\n",
        "src/barrel.js": barrel, _API_REL: _API_TWO})
    _use_fixture(monkeypatch, root)
    got, out = _layer1(monkeypatch, capsys, "--ci")
    assert got == rc, out
    if rc == 2:
        assert _NS_WHY in out, out
@pytest.mark.parametrize("call,imports,files", [
    ("y.a[k]('page.json')", "import * as y from './barrel6.js';\n",
     {**_BARREL2, "src/barrel6.js": "export { a } from './barrel2.js';\n"}),
    ("Reflect.get(y.a, 'fetchPageData')('page.json')", "import * as y from './barrel6.js';\n",
     {**_BARREL2, "src/barrel6.js": "export { a } from './barrel2.js';\n"}),
    ("y.d[k]('page.json')", "import * as y from './barrel7.js';\n",
     {**_BARREL3, "src/barrel7.js": "export { default as d } from './barrel3.js';\n"}),
    ("y.x[k]('page.json')", "import * as y from './barrel8.js';\n",
     {**_BARREL4, "src/barrel8.js": "export { x } from './barrel5.js';\n"}),
])
def test_a_namespace_re_exported_by_name_keeps_its_barrel_a_fetch_module(
        tmp_path, monkeypatch, capsys, call, imports, files):
    """#4570: `export { a } from` a barrel where `a` is a fetchPageData
    namespace carries fetchPageData, though `a` is not that name."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, call, extra="const k = 'fetchPageData';\n",
                             imports=imports, files=files, data='{"title": "ok"}\n')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2, out


_DYN_WHY = "loads a module whose name is not a literal"
_EVAL_WHY = "code built at run time"


@pytest.mark.parametrize("call,extra,imports,files,why", [
    ("fetchPageData(name)", "const name = 'page.json';\n", None, None,
     "not a call with a string literal"),
    ("fetchPageData(`${'page'}.json`)", "", None, None, "not a call with a string literal"),
    ("fetchPageData('pa' + 'ge.json')", "", None, None, "not a call with a string literal"),
    ("fetchPageData()", "", None, None, "not a call with a string literal"),
    ("[1].map(fetchPageData)", "", None, None, "not a call with a string literal"),
    ("fetchPageData('../page.json')", "", None, None, "fetchPageData refuses"),
    ("fetchPageData('missing.json')", "", None, None, "docs/assets/missing.json is not a file"),
    ("get('page.json')", "", f"import {{ fetchPageData as get }} from '{_FROM_TOOL}';\n", None,
     "fetchPageData as get"),
    # #4825 review: a module name written as a string literal (ES2022)
    ("get('page.json')", "", f"import {{ 'fetchPageData' as get }} from '{_FROM_TOOL}';\n", None,
     "'fetchPageData' as get"),
    # N4: an element access the lint cannot resolve, on a module that holds it
    ("api['fetchPageData'](name)", "const name = 'page.json';\n", _NS, None,
     "not a call with a string literal"),
    ("api[k]('page.json')", "const k = 'fetchPageData';\n", _NS, None,
     "a call through a computed member"),
    ("b[k]('page.json')", "const k = 'fetchPageData';\n", "import * as b from './barrel.js';\n",
     _BARREL, "a call through a computed member"),
    ("import(m).then((x) => x[k]('page.json'))", "const m = './a.js'; const k = 'x';\n", "", None,
     "a call through a computed member"),
    # N4: another function by that name
    ("fetchPageData('page.json')", "", "function fetchPageData(n) { return n; }\n", None,
     "defines another fetchPageData"),
    # S1: the module's namespace used as a value (an allowlist: only
    # ns.name and ns['literal'] are read)
    ("fn('page.json')", "const k = 'fetchPageData'; const fn = api[k];\n", _NS, None, _NS_WHY),
    ("Reflect.get(api, 'fetchPageData')('page.json')", "", _NS, None, _NS_WHY),
    ("fn('page.json')", "const k = 'fetchPageData'; const { [k]: fn } = api;\n", _NS, None,
     _NS_WHY),
    ("Object.values(api).forEach((f) => f('page.json'))", "", _NS, None, _NS_WHY),
    ("a[k]('page.json')", "const k = 'fetchPageData';\n", "import { a } from './barrel2.js';\n",
     _BARREL2, _NS_WHY),
    ("g('page.json')", "const g = d.fetchPageData.bind(null);\n",
     "import d from './barrel3.js';\n", _BARREL3, "not a call with a string literal"),
    ("x[k]('page.json')", "const k = 'fetchPageData';\n", "import { x } from './barrel4.js';\n",
     _BARREL4, _NS_WHY),
    ("const s = [...Object.keys({ ...api })]", "", _NS, None, _NS_WHY),
    ("y.a[k]('page.json')", "const k = 'fetchPageData';\n", "import * as y from './barrel2.js';\n",
     _BARREL2, "reached through another namespace"),
    ("import('./interactive/tools/_common/api/api-fetch.js').then((m) => m)", "", "", None,
     "a module that holds fetchPageData"),
    # round 4 S-b: a namespace handed on as `export default a` (ExportAssignment),
    # read through a computed key; and require() of the module by its literal name
    ("f('page.json')", "const k = 'fetchPageData'; const f = d[k];\n",
     "import d from './barrel3.js';\n", _BARREL3, _NS_WHY),
    ("f('page.json')", f"const m = require('{_FROM_TOOL}'); const k = 'fetchPageData';"
     " const f = m[k];\n", "", None, "a module that holds fetchPageData"),
    # round 4 S-a: import() / require() of a module whose name is not a literal
    # (esbuild expands a template import into every file it can match)
    ("import(`./interactive/tools/_common/api/${n}.js`)"
     ".then((m) => Reflect.get(m, k)('page.json'))",
     "const n = 'api-fetch'; const k = 'fetchPageData';\n", "", None, _DYN_WHY),
    ("import(`./interactive/tools/_common/api/${n}.js`)"
     ".then((m) => { const f = m[k]; f('page.json'); })",
     "const n = 'api-fetch'; const k = 'fetchPageData';\n", "", None, _DYN_WHY),
    ("f('page.json')", f"const s = '{_FROM_TOOL}'; const k = 'fetchPageData';"
     " const m = require(s); const f = m[k];\n",
     "", None, _DYN_WHY),
    # round 4 N-a: code built at run time
    ("eval(\"fetchPageData('page.json')\")", "", None, None, _EVAL_WHY),
    ("new Function('n', \"return n\")('page.json')", "", "", None, _EVAL_WHY),
    ("Function('return 1')()", "", "", None, _EVAL_WHY),
])
def test_a_fetch_whose_file_cannot_be_told_is_exit_2(tmp_path, monkeypatch, capsys,
                                                     call, extra, imports, files, why):
    _require_bundler()
    _use_fixture(monkeypatch, _fetching_fixture(tmp_path, call, extra=extra, imports=imports,
                                                files=files))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2, out
    assert why in out and "src/tool.jsx:" in out, out
    assert "runtime data was not scanned" in out, out


def test_a_barrel_re_exporting_fetch_under_a_string_name_is_exit_2(tmp_path, monkeypatch,
                                                                    capsys):
    """#4825 review: `export { 'fetchPageData' as get } from` hands the loader
    on under another name; the barrel is where that is told."""
    _require_bundler()
    files = {"src/barrel9.js": "export { 'fetchPageData' as get } from"
             " './interactive/tools/_common/api/api-fetch.js';\n"}
    _use_fixture(monkeypatch, _fetching_fixture(
        tmp_path, "get('page.json')", imports="import { get } from './barrel9.js';\n",
        files=files))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2, out
    assert "src/barrel9.js:1: 'fetchPageData' as get" in out, out


@pytest.mark.parametrize("call,imports,files", [
    ("api.fetchPageData('page.json'); api['fetchPageData']('page.json')", _NS, None),
    ("a.fetchPageData('page.json')", "import { a } from './barrel2.js';\n", _BARREL2),
    ("x['fetchPageData']('page.json')", "import { x } from './barrel4.js';\n", _BARREL4),
])
def test_a_namespace_read_by_name_is_fine(tmp_path, monkeypatch, capsys, call, imports, files):
    """S1's allowlist: ns.name and ns['literal'] resolve; the fetch through
    them is read as any other (page.json clean here: rc 0)."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, call, imports=imports, files=files,
                             data='{"title": "ok"}\n')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out
    assert ccl.is_portal_file(root / "docs" / "assets" / "page.json")


@pytest.mark.parametrize("body", [
    "export const g = () => api!.fetchPageData('page.json');\n",
    "export const g = () => (api as any).fetchPageData('page.json');\n",
    "export const g = () => (api).fetchPageData('page.json');\n",
    "export const g = (api: number) => String(api);\n",       # a local by the same name
])
def test_a_wrapped_or_shadowed_namespace_fails_closed(tmp_path, monkeypatch, capsys, body):
    """Round 4 N-b (documented in lint-policy): the use walk matches by name
    and reads only `ns.name` / `ns['literal']` right on the binding, so a TS
    `ns!` / `ns as X`, a parenthesised `(ns).x` and a local that shadows the
    namespace are exit 2, not read through."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, "g()", imports="import { g } from './use.ts';\n",
                             files={"src/use.ts": f"import * as api from '{_API_FROM_SRC}';\n"
                                                  + body},
                             data='{"title": "ok"}\n')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2 and _NS_WHY in out and "src/use.ts:2:" in out, out


_REQ_WHY = "require used other than as a direct call require('<literal>')"
_K = "const k = 'fetchPageData';\n"


@pytest.mark.parametrize("body", [
    # round 5 S-1: the module bundled through a `require` the dynamic check
    # never saw, since its callee is not the bare name
    f"export const g = () => Reflect.get((require)('{_API_FROM_SRC}'), k)('page.json');\n",
    f"export const g = () => Reflect.get((require as any)('{_API_FROM_SRC}'), k)('page.json');\n",
    f"export const g = () => Reflect.get(require!('{_API_FROM_SRC}'), k)('page.json');\n",
    f"const r = require;\nexport const g = () => Reflect.get(r('{_API_FROM_SRC}'), k)('page.json');\n",
    f"export const g = () => Reflect.get(require.call(null, '{_API_FROM_SRC}'), k)('page.json');\n",
    f"export const g = () => Reflect.get(require?.('{_API_FROM_SRC}'), k)('page.json');\n",
    f"export const g = () => ['{_API_FROM_SRC}'].map(require).map((m) => m[k]('page.json'));\n",
    f"export const g = () => Reflect.get(new require('{_API_FROM_SRC}'), k)('page.json');\n",
    f"const o = {{ require }};\nexport const g = () => Reflect.get(o.require('{_API_FROM_SRC}'), k)('page.json');\n",
    # a local `require` in another scope, or an ambient one (esbuild drops
    # `declare`), does not shadow this one
    "export function h(require: any) { return require; }\n"
    f"export const g = () => Reflect.get((require)('{_API_FROM_SRC}'), k)('page.json');\n",
    "declare const require: any;\n"
    f"export const g = () => Reflect.get((require)('{_API_FROM_SRC}'), k)('page.json');\n",
    # #4570: a TS overload signature has no body; esbuild strips it like
    # `declare`, so it shadows nothing
    "function require(id: string): any;\n"
    f"export const g = () => Reflect.get((require)('{_API_FROM_SRC}'), k)('page.json');\n",
    "export function require(id: string): any;\n"
    f"export const g = () => Reflect.get((require)('{_API_FROM_SRC}'), k)('page.json');\n",
])
def test_require_other_than_a_direct_literal_call_is_exit_2(tmp_path, monkeypatch, capsys, body):
    """Round 5 S-1 (an allowlist): the one use of `require` that is read is
    `require('<literal>')` written as the call itself; any other reference
    to the name (parenthesised, `as` / `!`, assigned, `.call`, `?.()`,
    passed, `new`, a shorthand property ...) is exit 2, wherever it is."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, "g()", imports="import { g } from './use.ts';\n",
                             files={"src/use.ts": _K + body}, data='{"title": "ok"}\n')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2 and _REQ_WHY in out and "src/use.ts:" in out, out


@pytest.mark.parametrize("body", [
    "export const g = (require: (s: string) => number) => (require)('x') + [require].length;\n",
    "export function g() { const require = (s: string) => s.length; return (require)('x'); }\n",
    "export function g(o: any) { const { require } = o; return [require].length; }\n",
    "export const g = () => { try { return 1; } catch (require) { return [require].length; } };\n",
    "export const g = () => ({ require: 1 }).require + [1].length;\n",
    # #4570 (CodeRabbit round 7): a CALL of a shadowing local is not the
    # module loader either — neither with a computed argument nor with a
    # literal naming the fetch module.
    "export const g = (require: (s: string) => number, s: string) => require(s);\n",
    "export function g(s: string) { const require = (x: string) => x.length; return require(s); }\n",
    f"export const g = (require: (s: string) => number) => require('{_API_FROM_SRC}');\n",
])
def test_a_shadowed_require_or_a_key_is_not_judged(tmp_path, monkeypatch, capsys, body):
    """The allowlist is about the module `require`: a local declaration that
    shadows it, and `require` as a property name, are not references to it."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, "g", imports="import { g } from './use.ts';\n",
                             files={"src/use.ts": body}, data='{"title": "ok"}\n')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out


#: A module that re-exports fetchPageData and has a default export of its own.
_COMP = {"src/comp.js": f"export * from '{_API_FROM_SRC}';\n"
                        "export default function Comp() { return null; }\n",
         "src/comp2.js": "export { default as Comp } from './comp.js';\n"}


@pytest.mark.parametrize("imports", [
    "import Comp from './comp.js';\n",
    "import { Comp } from './comp2.js';\n",
])
def test_the_default_export_of_a_module_that_holds_fetch_page_data_is_not_its_namespace(
        tmp_path, monkeypatch, capsys, imports):
    """Round 4 S-c: a module's default export is whatever it exports as
    default, not the module's namespace; a component next to `export *` from
    api-fetch, used as a value, is no exit 2."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, "String(Comp)", imports=imports, files=_COMP,
                             data='{"title": "ok"}\n')
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out


def test_a_computed_call_in_a_file_that_cannot_reach_fetch_page_data_is_fine(
        tmp_path, monkeypatch, capsys):
    _require_bundler()
    root = _fetching_fixture(tmp_path, "h[k]()", imports="",
                             extra="const h = { a: () => 1 }; const k = 'a';\n")
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out


@pytest.mark.parametrize("page,load", [
    ("docs/assets/jsx-loader.html", "fetch('flows.json')"),
    ("docs/interactive/index.html", "fetch('../assets/flows.json')"),
])
def test_json_a_page_fetches_from_assets_is_scanned(tmp_path, monkeypatch, capsys, page, load):
    """N3: the Hub and jsx-loader fetch flows.json, outside any bundle."""
    _require_bundler()
    root = _fetching_fixture(tmp_path, "fetchPageData('page.json')", data='{"t": "ok"}\n',
                             repo_files={page: f"<script>{load}.then(r => r.json());</script>\n",
                                         "docs/assets/flows.json": '{"t": "Wave 2"}\n'})
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 1, out
    assert "docs/assets/flows.json:1: [Wave N] 'Wave 2'" in out, out


def test_loads_in_a_source_no_entry_imports_are_not_read(tmp_path, monkeypatch, capsys):
    """N3 (round 3): only shipped sources load at run time; an orphan's loads
    never run, so its JSON is not in the scope and its unreadable URL is
    no exit 2."""
    _require_bundler()
    root = _fetching_fixture(
        tmp_path, "fetchPageData('page.json')", data='{"t": "ok"}\n',
        files={"src/orphan2.jsx": "fetch('/assets/flows.json'); fetch(pick());\n"},
        repo_files={"docs/assets/flows.json": '{"t": "Wave 2"}\n'})
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out
    assert not ccl.is_portal_file(root / "docs" / "assets" / "flows.json")


def test_a_page_load_whose_url_cannot_be_told_is_exit_2(tmp_path, monkeypatch, capsys):
    _require_bundler()
    root = _fetching_fixture(tmp_path, "fetchPageData('page.json')", data='{"t": "ok"}\n',
                             repo_files={"docs/assets/jsx-loader.html":
                                         "<script>fetch(pick());</script>\n"})
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2 and "a URL that cannot be told" in out, out


def test_layer2_reads_a_fetched_data_file(tmp_path, monkeypatch, capsys):
    _require_bundler()
    rc, out = _layer2(monkeypatch, capsys,
                      _fetching_fixture(tmp_path, "fetchPageData('page.json')",
                                        data='{"t": "Track A"}\n'))
    assert rc == 1 and "docs/assets/page.json:1:" in out, out


def test_the_repo_portal_loads_its_data_files():
    """The live tree: every runtime load names a file, and they are in the
    scope (the four docs/assets data files today, flows.json included)."""
    _require_bundler()
    shipped = _shipped()
    loaded = {"docs/assets/platform-data.json", "docs/assets/template-data.json",
              "docs/assets/recommendation-data.json", "docs/assets/flows.json"}
    assert loaded <= shipped, sorted(loaded - shipped)


# ── Layer 2 reads the portal through the same parser and scope ─────────────

def _gate():
    import importlib.util
    script = REPO_ROOT / "scripts" / "tools" / "lint" / "check_codename_gate.py"
    spec = importlib.util.spec_from_file_location("check_codename_gate", script)
    gate = importlib.util.module_from_spec(spec)
    sys.modules["check_codename_gate"] = gate
    spec.loader.exec_module(gate)
    return gate


def _layer2(monkeypatch, capsys, root: Path) -> tuple[int, str]:
    gate = _gate()
    _use_fixture(monkeypatch, root)
    monkeypatch.setattr(gate, "REPO_ROOT", root)
    monkeypatch.setattr(gate, "DEFAULT_SCAN_PATHS", [ccl.PORTAL_ROOT])
    monkeypatch.setattr(sys, "argv", ["check_codename_gate.py", "--ci"])
    monkeypatch.delenv("PR_BODY", raising=False)
    rc = gate.main()
    out = capsys.readouterr()
    return rc, out.out + out.err


def test_layer2_does_not_read_portal_comments_or_unshipped_files(tmp_path, monkeypatch, capsys):
    _require_bundler()
    tool = ("---\ntitle: t\npurpose: |\n  from Wave 2\n---\n"
            "// C-8 note\n/* Track A */\nimport data from './data.json';\n"
            "export default () => <p>{/* Phase .a */}{data.title}</p>;\n")
    rc, out = _layer2(monkeypatch, capsys, _portal_fixture(tmp_path, files={"src/tool.jsx": tool}))
    assert rc == 0, out
    assert "Internal leaks:          0" in out, out


@pytest.mark.parametrize("rel,text,line", [
    ("src/tool.jsx", "import data from './data.json';\n"
                     "export default () => <p title=\"x\">\n  since Wave 2\n</p>;\n", 3),
    ("src/tool.jsx", "import d from './data.json';\nexport const a = `x\n${d}\nC-8`;\n", 4),
    ("src/data.json", '{\n  "title": "Track A"\n}\n', 2),
])
def test_layer2_reports_visible_portal_text(tmp_path, monkeypatch, capsys, rel, text, line):
    _require_bundler()
    rc, out = _layer2(monkeypatch, capsys, _portal_fixture(tmp_path, files={rel: text}))
    assert rc == 1, out
    assert f"tools/portal/{rel}:{line}:" in out, out


def test_layer2_inputs_that_cannot_be_listed_are_exit_2(tmp_path, monkeypatch, capsys):
    _require_bundler()
    rc, out = _layer2(monkeypatch, capsys, _portal_fixture(tmp_path, node_modules=False))
    assert rc == 2 and "was not scanned" in out, out


# ── the tool registry's published text (#4850) ─────────────────────────────

# One tool with every field the build publishes and some it does not, the
# Hub's two sections; a test puts a codename in one place (@@).
_REG = """\
# a comment the build drops: @c
tools:
- key: tool
  file: tools/portal/src/main.jsx
  shell: plain-@s
  appears_in: [docs/x.md, '@a']
  title: {en: 'Tool @t', zh: '工具'}
  desc:
    en: >-
      Checks the
      config @d
    zh: 檢查
  audience: [tenant]
  icon: wrench
  tags: {en: [yaml, '@g'], zh: [YAML]}
  journey_phase: configure
icons:
  wrench: '🔧 @i'
roles:
- role: tenant
  icon: '👥'
  title: {en: 'Tenant @r', zh: 租戶}
  tasks:
  - tool: tool
    label: {en: 'Do it @l', zh: 做}
"""
_MARKS = ("@c", "@s", "@a", "@t", "@d", "@g", "@i", "@r", "@l")


def _reg(mark: str | None) -> str:
    text = _REG.replace(mark, "PR-12") if mark else _REG
    for m in _MARKS:
        text = text.replace(" " + m, "").replace("-" + m, "").replace(m, "x")
    return text


@pytest.mark.parametrize("mark,line", [
    ("@t", 7),     # a tool's title
    ("@d", 11),    # a folded desc, at its own line
    ("@g", 15),    # a tag
    ("@i", 18),    # icons:
    ("@r", 22),    # roles: a role's title
    ("@l", 25),    # roles: a task's label
])
def test_a_codename_in_a_published_registry_field_is_caught(tmp_path, monkeypatch, capsys,
                                                            mark, line):
    _require_bundler()
    _use_fixture(monkeypatch, _portal_fixture(tmp_path, registry=_reg(mark)))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 1, out
    assert f"docs/assets/tool-registry.yaml:{line}: [PR-N internal id] 'PR-12'" in out, out


@pytest.mark.parametrize("mark", ["@c", "@s", "@a"])
def test_what_the_build_does_not_publish_is_not_read(tmp_path, monkeypatch, capsys, mark):
    """A comment, ``shell:`` and ``appears_in:`` never leave the build: a
    codename there is not a leak (nor is the ``file:`` path)."""
    _require_bundler()
    _use_fixture(monkeypatch, _portal_fixture(tmp_path, registry=_reg(mark)))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out


def test_the_registry_published_fields_are_the_builds(tmp_path):
    """The fields read are the ones publicRegistry returns, asked of node:
    the registry's published text holds the tool's PUBLIC_FIELDS and the
    HUB_SECTIONS, and nothing the build keeps to itself."""
    _require_bundler()
    root = _portal_fixture(tmp_path, registry=_reg(None))
    registry, published = ccl.published_registry(root / "tools" / "portal")
    assert registry == (root / "docs" / "assets" / "tool-registry.yaml").resolve()
    assert set(published) == {"tools", "icons", "roles"}
    assert set(published["tools"][0]) == {"key", "title", "desc", "audience", "icon",
                                          "tags", "journey_phase"}


def test_registry_published_nodes_reads_only_the_published_scalars():
    text = "tools:\n- key: k\n  file: PR-1\n  title: Wave 2\n# C-8\n"
    nodes = ccl.registry_published_nodes(text, {"tools": [{"key": "k", "title": "Wave 2"}]})
    assert sorted((ln, t) for ln, _e, t in nodes) == [(1, "tools"), (2, "k"), (2, "key"),
                                                     (4, "Wave 2"), (4, "title")]


def test_a_scalar_js_yaml_reads_as_a_string_is_read():
    """PyYAML reads ``yes`` as a bool, js-yaml (the build) as a string: the
    build decides what is published text."""
    nodes = ccl.registry_published_nodes("t: yes\n", {"t": "yes"})
    assert [t for _l, _e, t in nodes] == ["t", "yes"]


@pytest.mark.parametrize("text,published", [
    # a merge key: the published `title` stands nowhere in the YAML walk
    ("base: &b {title: x}\ntools:\n- <<: *b\n  key: k\n",
     {"tools": [{"key": "k", "title": "x"}]}),
    ("a: 1\n---\nb: 2\n", {"a": 1}),
])
def test_a_registry_the_walk_does_not_cover_is_no_verdict(text, published):
    with pytest.raises(ValueError):
        ccl.registry_published_nodes(text, published)


def test_a_registry_the_build_refuses_is_exit_2(tmp_path, monkeypatch, capsys):
    _require_bundler()
    _use_fixture(monkeypatch, _portal_fixture(
        tmp_path, registry="tools:\n- key: tool\n  file: tools/portal/src/gone.jsx\n"))
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 2 and "was not scanned" in out, out


_PUBLIC_REGISTRY_DEF = "export function publicRegistry(tools, sections = {}) {\n"


@pytest.mark.parametrize("layer", ["layer1", "layer2"])
def test_a_registry_whose_published_text_cannot_be_read_is_exit_2(
        tmp_path, monkeypatch, capsys, layer):
    """Only the published-registry driver fails: the bundle still lists its
    inputs (build.mjs --inputs never calls publicRegistry), so this guards the
    registry step itself, which the build-refuses case above cannot (its
    bundle step fails first). Skipping the registry instead would leave its
    published text unscanned and pass."""
    _require_bundler()
    root = _portal_fixture(tmp_path)
    entries = root / "tools" / "portal" / "registry-entries.mjs"
    text = entries.read_text(encoding="utf-8")
    assert text.count(_PUBLIC_REGISTRY_DEF) == 1, "publicRegistry's signature moved"
    entries.write_text(text.replace(
        _PUBLIC_REGISTRY_DEF,
        _PUBLIC_REGISTRY_DEF + "  throw new Error('publicRegistry refused (test)');\n"),
        encoding="utf-8")
    if layer == "layer1":
        _use_fixture(monkeypatch, root)
        rc, out = _layer1(monkeypatch, capsys, "--ci")
    else:
        rc, out = _layer2(monkeypatch, capsys, root)
    assert rc == 2, out
    assert "the tool registry's published text was not scanned" in out, out
    assert "publicRegistry refused (test)" in out, out


def test_layer2_reads_the_registry_published_text(tmp_path, monkeypatch, capsys):
    _require_bundler()
    rc, out = _layer2(monkeypatch, capsys,
                      _portal_fixture(tmp_path, registry=_reg("@t").replace("PR-12", "Track A")))
    assert rc == 1 and "docs/assets/tool-registry.yaml:7:" in out, out


#: ``Track F``: the glossary's ``Track {X}`` template knows it, Layer 1's
#: PATTERNS (``Track [A-E]``) do not; the folded desc splits it over two lines.
_LAYER2_ONLY = "Track F"


def test_layer2_only_name_split_by_a_fold_is_caught_by_layer2(tmp_path, monkeypatch, capsys):
    """#4880: whether a folded scalar's joined value is read was judged with
    Layer 1's scan_line, so a name only Layer 2's glossary knows, split over
    two lines, was read by neither layer. Layer 2 judges with its own."""
    _require_bundler()
    assert not ccl.scan_line(_LAYER2_ONLY), "Layer 1 learned it: pick another name"
    registry = _reg(None).replace("      Checks the\n      config\n",
                                  "      Checks the Track\n      F config\n")
    assert registry != _reg(None), "the fixture's folded desc moved"
    root = _portal_fixture(tmp_path, registry=registry)
    rc, out = _layer2(monkeypatch, capsys, root)
    assert rc == 1, out
    # the folded value is reported where the scalar starts (its `>-` line)
    assert "docs/assets/tool-registry.yaml:9: 'Track F' matches [Track {X}]" in out, out
    _use_fixture(monkeypatch, root)
    rc, out = _layer1(monkeypatch, capsys, "--ci")
    assert rc == 0, out


@pytest.mark.parametrize("scanner,joined", [
    (None, False),                                   # Layer 1: no hit anywhere
    (lambda t: {m.group(0) for m in re.finditer(r"Track [A-Z]", t)}, True),
])
def test_the_folded_value_is_judged_with_the_callers_scanner(scanner, joined):
    body = "desc: >\n  the Track\n  F config\n"
    nodes = ccl.yaml_string_nodes(body, scan=scanner)
    assert any(t.strip() == "the Track F config" for _l, _e, t in nodes) is joined, nodes
    # each source line is a node whichever scanner judges the fold
    assert [t for ln, _e, t in nodes if ln in (2, 3)] == ["  the Track", "  F config"], nodes


# ── no verdict ─────────────────────────────────────────────────────────────

_ENV = {k: v for k, v in os.environ.items()
        if k not in ("PYTHONUNBUFFERED", "DA_TEST_CRASH_EXIT_CODE")}


@pytest.mark.parametrize("ci", [["--ci"], []], ids=["ci", "report"])
def test_no_node_is_exit_2(tmp_path, ci):
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT), "--full-scan", *ci], capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=180,
        env=dict(_ENV, PATH=str(tmp_path / "empty-bin")), stdin=subprocess.DEVNULL)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "node is not available" in proc.stderr, proc.stderr
    assert ccl.PORTAL_ROOT in proc.stderr


def test_no_typescript_under_the_portal_is_no_verdict(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node is not on PATH")
    portal = tmp_path / "portal"
    portal.mkdir()
    (portal / "package.json").write_text('{"name": "p", "type": "module"}', encoding="utf-8")
    (portal / "package-lock.json").write_text('{"packages": {}}', encoding="utf-8")
    src = tmp_path / "a.jsx"
    src.write_text("export const a = 'PR-1';\n", encoding="utf-8")
    with pytest.raises(ccl.PortalParseUnavailable) as exc:
        ccl.extract_visible_text([src], portal_dir=portal)
    # Not installed, or found in a parent directory's node_modules (which
    # node also searches): either way not the portal's own, so no verdict.
    why = str(exc.value)
    assert "typescript is not installed" in why or "typescript resolved outside" in why, why
    assert "make portal-deps" in why


def test_the_portal_is_in_the_default_scan():
    assert ccl.PORTAL_ROOT in ccl.DEFAULT_SCAN_PATHS


# ── parity: both hooks' files: is DEFAULT_SCAN_PATHS ───────────────────────

HOOK_IDS = ("codename-leak-check", "codename-gate-check")


class _HookFilter:
    """A hook's ``files:`` and ``exclude:``, as pre-commit applies them."""

    def __init__(self, files: str, exclude: str | None):
        self.files = re.compile(files)
        self.exclude = re.compile(exclude) if exclude else None

    def search(self, path: str) -> bool:
        return bool(self.files.search(path)) and not (
            self.exclude is not None and self.exclude.search(path))


def _hook_files_regex(hook_id: str) -> _HookFilter:
    cfg = load_precommit(REPO_ROOT / ".pre-commit-config.yaml")
    hooks = [h for repo in cfg["repos"] for h in repo.get("hooks", [])
             if h.get("id") == hook_id]
    assert len(hooks) == 1, hooks
    assert "files" in hooks[0], f"{hook_id} lost its files: filter"
    return _HookFilter(hooks[0]["files"], hooks[0].get("exclude"))


def _shipped() -> set[str]:
    _require_bundler()
    return {p.relative_to(REPO_ROOT).as_posix() for p in ccl.portal_shipped_files()}


def _in_scope(rel: str, shipped: set[str]) -> bool:
    if rel in shipped:      # a file the portal ships from elsewhere in the repo too
        return True
    if ccl.is_scope_page(rel):   # not scanned, but its loads move the scope
        return True
    if ccl.is_markdown(rel):     # every Markdown file but the excluded categories
        return ccl.md_exclusion(rel) is None
    if rel.startswith(ccl.PORTAL_ROOT + "/"):     # only what the portal ships
        return False
    if rel.startswith(ccl.DATOOLS_HELP_ROOT + "/"):
        # Every tool .py: whether one ships is decided by the imports of
        # others, so any of them can move the scope (iter_files reads the
        # shipped ones).
        return rel.endswith(".py")
    return any(rel == e or rel.startswith(e.rstrip("/") + "/")
               for e in ccl.DEFAULT_SCAN_PATHS
               if e not in (ccl.PORTAL_ROOT, ccl.MARKDOWN_ROOT, ccl.DATOOLS_HELP_ROOT))


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True,
                         check=True, timeout=60).stdout.decode("utf-8")
    files = [f for f in out.split("\0") if f]
    assert files, "git ls-files listed nothing"
    return files


@pytest.mark.parametrize("hook_id", HOOK_IDS)
def test_the_hook_triggers_on_every_file_the_script_scans(hook_id):
    """Every file iter_files scans fires the hook: a commit touching it runs
    the lint locally, not only in CI."""
    _require_bundler()
    pat = _hook_files_regex(hook_id)
    scanned = [p.relative_to(REPO_ROOT).as_posix() for p in ccl.iter_files(ccl.DEFAULT_SCAN_PATHS)]
    assert any(s.startswith(ccl.PORTAL_ROOT + "/") and s.endswith(".json") for s in scanned)
    missed = [s for s in scanned if not pat.search(s)]
    assert not missed, f"{hook_id} files: misses {missed[:10]}"


@pytest.mark.parametrize("hook_id", HOOK_IDS)
def test_the_hook_files_are_exactly_the_scan_paths(hook_id):
    """Over every tracked file, files: matches it iff it is in the scan:
    under a DEFAULT_SCAN_PATHS entry, or (the portal) shipped by its bundle.
    No file outside the scan pays for the hook, and an entry whose files do
    not exist yet is matched too. A tracked portal source nothing imports
    fails here: narrow files:, or delete the dead file."""
    pat = _hook_files_regex(hook_id)
    shipped = _shipped()
    tracked = _tracked()
    extra = [f for f in tracked if pat.search(f) and not _in_scope(f, shipped)]
    missing = [f for f in tracked if _in_scope(f, shipped) and not pat.search(f)]
    assert not extra, f"{hook_id} files: matches files outside the scan: {extra[:10]}"
    assert not missing, f"{hook_id} files: misses files in the scan: {missing[:10]}"
    for entry in ccl.DEFAULT_SCAN_PATHS:
        if entry == ccl.MARKDOWN_ROOT:
            probes = ["probe.md", "probe.en.md", "docs/new/probe.md", "tools/portal/README.md",
                      "helm/x/README.md", "docs/internalx/probe.md", "testsx/probe.md",
                      "docs/adr/UPPER.MD", "docs/getting-started/Mixed.Md", "x.markdown",
                      "a/b.mdown", "a/b.MKDN", "a/b.mkd"]
        elif entry == ccl.PORTAL_ROOT:
            probes = [f"{entry}/src/x/probe.jsx", f"{entry}/src/x/probe.json",
                      "docs/assets/tool-registry.yaml",
                      f"{entry}/entries/probe.jsx", f"{entry}/src/probe.tsx",
                      "docs/assets/jsx-loader.html", "docs/assets/probe.html", "docs/assets/x/probe.html",
                      "docs/interactive/index.html", "docs/interactive/x/probe.html"]
        elif entry == ccl.DATOOLS_HELP_ROOT:
            probes = [f"{entry}/probe.py", f"{entry}/ops/probe.py", f"{entry}/dx/probe.py",
                      f"{entry}/lint/probe.py"]
        elif (REPO_ROOT / entry).is_file() or "." in Path(entry).name:
            probes = [entry]
        else:
            probes = [f"{entry}/probe.md"]
        for probe in probes:
            assert pat.search(probe), f"{hook_id} files: does not match {probe!r}"
    for outside in ("CHANGELOG.md", "docs/internal/dev-rules.md", "tools/portal/build.mjs",
                    "tools/portal/CLAUDE.md", "docs/CHANGELOG.md", "CHANGELOG-archive.md",
                    "tools/portal/CLAUDE.MD", "docs/internal/x.markdown", "CHANGELOG.Md",
                    "changelog.d/1-x.md", ".github/x.md", ".agents/x/SKILL.md",
                    ".claude/x.md", ".cursor/x.md", "tests/x/README.md", "a/AGENTS.md",
                    "components/x/third_party/y/README.md",
                    "tools/portal/node_modules/x/index.js", "tools/portal/tests/a.test.ts",
                    "tools/portal/srcx/a.jsx", "docs/assets/tool-registry.json",
                    "docs/assetsx/a.html",
                    "docs/interactivex/a.html", "scripts/tools/metric_labels.json",
                    "scripts/tools/ops/metric_observed_map.yaml", "scripts/ops/x.py"):
        assert not pat.search(outside), f"{hook_id}: {outside}"
        if ccl.is_markdown(outside):
            assert ccl.md_exclusion(outside), outside


def test_the_scope_pages_are_the_pages_asset_shipping_reads():
    """The live tree: the tracked pages is_scope_page names (and the hooks
    fire on) are the HTML scan_files reads and the page scripts those pages
    load (#4984), and they include both loaders."""
    tracked = set(_tracked())
    html = [p for p in ccl._asset_shipping.scan_files(REPO_ROOT) if p.suffix in ccl.PORTAL_PAGE_SUFFIXES]
    scripts = [s for p in html for s in ccl._lib_portal_pages.page_scripts(p, REPO_ROOT)]
    assert scripts, "the pages load no page script"
    read = {p.relative_to(REPO_ROOT).as_posix() for p in [*html, *scripts]}
    named = {f for f in tracked if ccl.is_scope_page(f)}
    assert named == read & tracked, sorted(named ^ (read & tracked))
    assert {"docs/assets/jsx-loader.html", "docs/interactive/index.html"} <= named


def test_the_hook_matches_exactly_what_iter_files_scans(tmp_path, monkeypatch):
    """Against the script's own output, not a model of it: over a repo of
    awkward names (any-case and other mkdocs Markdown suffixes, excluded
    categories, a walked directory), a tracked file fires the hook iff
    iter_files scans it, CODENAME_SUBJECT_FILES aside (the hook fires on those
    and the script skips them, by design)."""
    names = ["README.md", "docs/adr/UPPER.MD", "docs/getting-started/Mixed.Md",
             "docs/x.markdown", "docs/y.mdown", "a/b.MKDN", "a/c.mkd", "CHANGELOG.Md",
             "tools/portal/CLAUDE.MD", "docs/internal/z.markdown", "tests/t.MD",
             "x/third_party/r.md", "changelog.d/1.md", "docs/integration/ex.yaml",
             "docs/integration/n.MD", "docs/glossary.md", "docs/a.txt", "scripts/s.py",
             "components/da-tools/app/entrypoint.py", "docs/api/spec.yaml",
             "docs/assets/jsx-loader.html", "docs/assets/sub/x.html",
             "docs/interactive/index.html", "docs/interactive/t/a.html",
             "docs/assets/x.htm", "scripts/tools/ops/shipped.py",
             "scripts/tools/ops/unshipped.py", "scripts/tools/ops/data.yaml"]
    root = tmp_path / "repo"
    for rel in names:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, timeout=60)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, timeout=60)
    monkeypatch.setattr(ccl, "REPO_ROOT", root)
    # The da-tools help scope is the computed shipped set; here one tool.
    monkeypatch.setattr(ccl, "datools_shipped_python",
                        lambda: [root / "scripts/tools/ops/shipped.py"])
    scan = [e for e in ccl.DEFAULT_SCAN_PATHS if e != ccl.PORTAL_ROOT]
    scanned = {p.relative_to(root).as_posix() for p in ccl.iter_files(scan)}
    assert "scripts/tools/ops/shipped.py" in scanned
    # The hook also fires on a tool that does not ship (yet): whether it
    # ships is decided by the imports of others.
    unshipped = {"scripts/tools/ops/unshipped.py"}
    allow = set(ccl.CODENAME_SUBJECT_FILES)
    # The pages whose loads decide the portal's runtime data: the HTML
    # check_portal_asset_shipping.scan_files reads, by its own output.
    pages = {p.relative_to(root).as_posix() for p in ccl._asset_shipping.scan_files(root)
             if p.suffix in ccl.PORTAL_PAGE_SUFFIXES}
    assert pages == {"docs/assets/jsx-loader.html", "docs/assets/sub/x.html",
                     "docs/interactive/index.html", "docs/interactive/t/a.html"}, pages
    assert pages == {n for n in names if ccl.is_scope_page(n)}
    for hook_id in HOOK_IDS:
        pat = _hook_files_regex(hook_id)
        fired = {n for n in names if pat.search(n)}
        assert fired - allow == scanned | pages | unshipped, (
            hook_id, sorted(fired ^ (scanned | pages | unshipped)))
    assert {"docs/adr/UPPER.MD", "docs/getting-started/Mixed.Md", "docs/x.markdown",
            "docs/integration/n.MD"} <= scanned


@pytest.mark.parametrize("lib,rc", [
    ("export const v = 1;\n", 0),
    # its load resolves against the page the bundle runs in, /assets/
    ("export const v = () => fetch('page.json');\n", 1),
])
def test_a_bundle_input_outside_the_portal_and_docs_is_read(tmp_path, monkeypatch, capsys, lib, rc):
    """#4570 (CodeRabbit round 7): a source the bundle imports from elsewhere
    in the repo (``lib/x.js``) made ``page_base`` raise an uncaught
    DockerfileParseError: there is no page for ``lib/``. Bundled, its
    relative loads resolve against the document the bundle runs in."""
    _require_bundler()
    root = _portal_fixture(tmp_path, files={
        "src/tool.jsx": "import { v } from '../../../lib/x.js';\n"
                        "export default () => { String(v); return <p>x</p>; };\n"},
        repo_files={"lib/x.js": lib, "docs/assets/page.json": '{"t": "Wave 2"}\n'})
    _use_fixture(monkeypatch, root)
    got, out = _layer1(monkeypatch, capsys, "--ci")
    assert got == rc, out
    if rc == 1:
        assert "docs/assets/page.json:1: [Wave N]" in out, out


def test_a_yaml_key_written_twice_is_not_read():
    """#4111: the lint reads fetched YAML the strict way: a repeated key is
    an error (`ValueError`, which the caller reports), not a last-one-wins
    value."""
    with pytest.raises(ValueError, match="(?i)duplicate"):
        ccl.yaml_string_nodes("t: fine\nt: Wave 2\n")


def test_an_unfit_html_tokenizer_is_no_verdict(monkeypatch):
    """The page reader refusing this Python's html.parser (#4867) is
    PortalParseUnavailable — exit 2 by the caller's own path, not a crash."""
    monkeypatch.setattr(ccl._asset_shipping, "_tokenizer_ok", False)
    with pytest.raises(ccl.PortalParseUnavailable, match="html.parser"):
        ccl._loaded_data_files([], [])
