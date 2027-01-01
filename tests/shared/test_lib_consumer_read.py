"""`_lib_consumer_read`'s several-inputs readings (ADR-203 §12, #3206).

`kubernetes_documents_of` and `kubernetes_text_documents_each` run one
da-crdecode per input, a few at a time: the answers must come back in the
order given, a refusal must be raised (or kept, when asked) for the input it
belongs to, and a missing binary is never an answer about any input.

#3426: the two readings are two groups of names. The manifest reading
(`kubernetes_*`) gives only Kubernetes objects — anything else is refused,
named — and the any-YAML reading (`any_yaml_*`) gives whatever the YAML is.
"""
from __future__ import annotations

import os

import pytest

import _lib_consumer_read as cr  # noqa: E402

pytestmark = pytest.mark.usefixtures("da_crdecode_env")


def test_text_is_read_as_kubectl_reads_it() -> None:
    assert cr.kubernetes_text_documents("kind: A\na: no\nb: 010\n---\n---\nkind: C\n") == [
        {"kind": "A", "a": False, "b": 8}, {"kind": "C"}]
    assert cr.any_yaml_text_documents("a: no\nb: 010\n---\n---\n- x\n") == [
        {"a": False, "b": 8}, ["x"]]


_NOT_OBJECTS = [
    ("- a\n", "the document is array, not a mapping"),
    ("text\n", "the document is string, not a mapping"),
    ("a: 1\n", "it has no `kind`"),
    ("kind: ''\n", "its `kind` is empty"),
    ("kind: [x]\n", "its `kind` is array, not a string"),
    # a list is read as its items (#3426); an item kubectl would not apply,
    # or a list inside a list, is refused
    ("kind: List\nitems:\n- {kind: A}\n", "items[0] (line 5): it is not a Kubernetes object: "
                                            "it has no `apiVersion`"),
    ("kind: List\nitems:\n- {apiVersion: v1, kind: List, items: []}\n",
     "a list inside a list is not read"),
]


def test_a_list_is_read_as_its_items() -> None:
    """`kubectl get … -o yaml` writes a List; kubectl applies its items."""
    assert cr.kubernetes_text_documents(
        "apiVersion: v1\nkind: List\nitems:\n- {apiVersion: v1, kind: A}\n"
        "- {apiVersion: v1, kind: B}\n---\nkind: C\n---\nkind: List\nitems: null\n") == [
        {"apiVersion": "v1", "kind": "A"}, {"apiVersion": "v1", "kind": "B"}, {"kind": "C"}]


@pytest.mark.parametrize("text,reason", _NOT_OBJECTS)
def test_the_manifest_reading_gives_only_kubernetes_objects(tmp_path, text, reason) -> None:
    """Its guarantee: a caller needs no isinstance of its own — and the
    any-YAML reading of the same text is no refusal."""
    with pytest.raises(cr.InputRefused) as exc:
        cr.kubernetes_text_documents("kind: A\n---\n" + text)
    assert any("the document starting at line 3: " in ln and reason in ln
               for ln in exc.value.stderr_lines), exc.value.stderr_lines
    p = tmp_path / "f.yaml"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(cr.InputRefused):
        cr.kubernetes_documents(str(p))
    assert len(cr.any_yaml_text_documents(text)) == 1
    assert len(cr.any_yaml_documents(str(p))) == 1


def test_a_binary_without_the_reading_is_no_answer(tmp_path) -> None:
    """An older da-crdecode prints no `reading` and refuses no shape: its
    output carries no guarantee, so it is an error, not documents."""
    old = _fake(tmp_path, 'cat >/dev/null; echo \'{"documents":[[1]],"differs_from_text":[[]]}\'')
    for read in (cr.kubernetes_text_documents, cr.any_yaml_text_documents):
        with pytest.raises(cr.ConsumerReadError, match="older da-crdecode") as exc:
            read("kind: A\n", binary=old)
        assert not isinstance(exc.value, cr.InputRefused)


def test_the_other_reading_is_no_answer(tmp_path) -> None:
    """The reading the output names must be the one asked for."""
    swapped = _fake(tmp_path, 'cat >/dev/null; echo \'{"documents":[],"differs_from_text":[],'
                              '"reading":"any-shape"}\'')
    with pytest.raises(cr.ConsumerReadError, match="not 'manifest'"):
        cr.kubernetes_text_documents("kind: A\n", binary=swapped)


def test_a_usage_line_is_no_refusal(tmp_path) -> None:
    """An older da-crdecode does not know --any-shape: it prints its usage
    and exits 2, with no refusal document. That is no answer about the
    input (#3943)."""
    old = _fake(tmp_path, "echo 'usage: da-crdecode <file|->' >&2; exit 2")
    with pytest.raises(cr.ConsumerReadError) as exc:
        cr.any_yaml_text_documents("a: 1\n", binary=old)
    assert not isinstance(exc.value, cr.InputRefused)
    assert "without a refusal document" in str(exc.value)
    assert "older da-crdecode? rebuild it" in str(exc.value)


def test_files_come_back_in_the_order_given(tmp_path) -> None:
    paths = []
    for i in range(20):
        p = tmp_path / f"f{i}.yaml"
        p.write_text(f"num: {i}\n", encoding="utf-8")
        paths.append(p)
    got = cr.any_yaml_documents_of(reversed(paths))
    assert list(got) == [str(p) for p in reversed(paths)]
    assert [docs[0]["num"] for docs in got.values()] == list(range(19, -1, -1))


def test_a_refused_file_is_raised_naming_it(tmp_path) -> None:
    good, bad = tmp_path / "good.yaml", tmp_path / "bad.yaml"
    good.write_text("kind: A\n", encoding="utf-8")
    bad.write_text("--- a: 1\n", encoding="utf-8")
    with pytest.raises(cr.ConsumerReadError) as exc:
        cr.kubernetes_documents_of([good, bad])
    assert str(bad) in str(exc.value) and exc.value.stderr_lines


def test_a_refused_file_is_kept_when_asked(tmp_path) -> None:
    good, bad = tmp_path / "good.yaml", tmp_path / "bad.yaml"
    good.write_text("kind: A\n", encoding="utf-8")
    bad.write_text("a: 1\n", encoding="utf-8")   # no kind (#3426)
    got = cr.kubernetes_documents_of([good, bad], keep_refusals=True)
    assert got[str(good)] == [{"kind": "A"}]
    assert isinstance(got[str(bad)], cr.InputRefused)
    got = cr.any_yaml_documents_of([good, bad], keep_refusals=True)
    assert got[str(bad)] == [{"a": 1}]


def test_texts_come_back_in_order_and_refusals_kept_when_asked() -> None:
    got = cr.kubernetes_text_documents_each(["kind: A\n", "--- x\n", "kind: B\n"],
                                            keep_refusals=True)
    assert got[0] == [{"kind": "A"}] and got[2] == [{"kind": "B"}]
    assert isinstance(got[1], cr.ConsumerReadError)
    with pytest.raises(cr.ConsumerReadError, match="text #2"):
        cr.kubernetes_text_documents_each(["kind: A\n", "--- x\n"])
    got = cr.any_yaml_text_documents_each(["a: 1\n", "- x\n", "--- x\n"], keep_refusals=True)
    assert got[:2] == [[{"a": 1}], [["x"]]] and isinstance(got[2], cr.InputRefused)


def test_no_binary_is_raised_even_when_refusals_are_kept(tmp_path, monkeypatch) -> None:
    """A run that could not happen is not a refusal of the file."""
    p = tmp_path / "a.yaml"
    p.write_text("a: 1\n", encoding="utf-8")
    monkeypatch.setenv(cr.CRDECODE_ENV, str(tmp_path / "no-such-da-crdecode"))
    with pytest.raises(cr.ConsumerReadError) as exc:
        cr.kubernetes_documents_of([p], keep_refusals=True)
    assert not exc.value.stderr_lines
    with pytest.raises(cr.ConsumerReadError):
        cr.kubernetes_text_documents_each(["a: 1\n"], keep_refusals=True)


def test_not_found_is_said_before_any_run(monkeypatch) -> None:
    monkeypatch.delenv(cr.CRDECODE_ENV, raising=False)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(cr.ConsumerReadError, match="was not found"):
        cr.kubernetes_documents_of(["/nonexistent.yaml"])
    assert cr.kubernetes_documents_of([]) == {}


# --- InputRefused: one judgement of "the binary refused this input" --------
# (CodeRabbit on #3407: stderr alone is no refusal.)

def _fake(tmp_path, body: str) -> str:
    script = tmp_path / "fake-reader"
    script.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


#: The refusal document as a fake binary prints it (#3943).
_REFUSAL = "echo '{\"answer\": \"refused\"}'"


@pytest.mark.parametrize("name, limited, own, want", [
    (cr.DA_READ_BINARY_NAME, False, None, cr.DA_READ_GOGC),
    (cr.DA_READ_BINARY_NAME, False, "50", "50"),       # the caller's own setting stays
    (cr.DA_READ_BINARY_NAME, True, None, "unset"),     # a memory limit: Go's default
    (cr.CRDECODE_BINARY_NAME, False, None, "unset"),
])
def test_only_an_unlimited_da_read_collects_garbage_less_often(
        tmp_path, monkeypatch, name, limited, own, want) -> None:
    monkeypatch.setattr(cr._lib_tool_fault, "_MEMORY_LIMITED", limited)
    monkeypatch.delenv("GOGC", raising=False)
    if own is not None:
        monkeypatch.setenv("GOGC", own)
    monkeypatch.setenv("DA_TEST_INHERITED", "kept")  # the rest of the environment passes
    fake = _fake(tmp_path, 'printf "%s %s" "${GOGC-unset}" "${DA_TEST_INHERITED-lost}"')
    proc, _lines = cr._invoke(fake, name, "ENV", "hint", ["x"], None)
    assert proc.stdout.decode() == f"{want} kept"


def test_exit_2_with_the_refusal_document_is_input_refused(tmp_path) -> None:
    fake = _fake(tmp_path, f"{_REFUSAL}; echo 'da-crdecode: <stdin>: bad' >&2; exit 2")
    with pytest.raises(cr.InputRefused) as exc:
        cr.kubernetes_text_documents("a: 1\n", binary=fake)
    assert exc.value.stderr_lines == ["da-crdecode: <stdin>: bad"]
    assert exc.value.detail() == "da-crdecode refused the input | da-crdecode: <stdin>: bad"


def test_a_real_refusal_is_input_refused() -> None:
    with pytest.raises(cr.InputRefused):
        cr.kubernetes_text_documents("--- a: 1\n")


@pytest.mark.parametrize("body", [
    "echo 'boom' >&2; exit 3",                                   # another exit code
    "echo 'panic: runtime error' >&2; echo 'goroutine 1' >&2; exit 2",  # a Go crash
    "echo 'fatal error: out of memory' >&2; exit 2",
    "exit 2",                                                    # no reason given
    # #3943: exit 2 with a reason but no refusal document — an I/O error, or
    # a binary older than the document — is no answer about the input
    "echo 'da-crdecode: <stdin>: bad' >&2; exit 2",
    "echo 'da-crdecode: writing stdout: broken pipe' >&2; exit 2",
    # a document that is not the refusal document
    "echo '{\"answer\": \"read\"}'; echo 'x' >&2; exit 2",
    "echo '[\"refused\"]'; echo 'x' >&2; exit 2",
    "echo 'not json'; echo 'x' >&2; exit 2",
    f"{_REFUSAL}; exit 3",                                       # the document, another rc
    "echo 'not json'; echo 'warn' >&2; exit 0",                  # no JSON contract
])
def test_other_failures_are_not_input_refused(tmp_path, body) -> None:
    fake = _fake(tmp_path, body)
    with pytest.raises(cr.ConsumerReadError) as exc:
        cr.kubernetes_text_documents("a: 1\n", binary=fake)
    assert not isinstance(exc.value, cr.InputRefused)


@pytest.mark.parametrize("stdout,reason", [
    # exactly the document, nothing beside it, or it is not the document
    ('{"answer": "refused", "files": []}', "bad_output"),
    ('{"answer": "refused", "reason": "x"}', "bad_output"),
    ('{"answer": "refused"} {"answer": "refused"}', "bad_output"),
    ('not json', "bad_output"),
    ("", "unexpected_exit"),
])
def test_exit_2_with_anything_but_the_document_is_no_refusal(tmp_path, stdout, reason) -> None:
    """#3943: a single-input reading's refusal is stdout exactly
    {"answer": "refused"}. Anything else printed with exit 2 is output that
    is not the document (`bad_output`); nothing printed is no answer
    (`unexpected_exit`)."""
    import _lib_tool_fault
    say = f"printf '%s\\n' '{stdout}'; " if stdout else ""
    fake = _fake(tmp_path, f"{say}echo 'da-crdecode: <stdin>: x' >&2; exit 2")
    _lib_tool_fault.clear()
    try:
        with pytest.raises(cr.ConsumerReadError) as exc:
            cr.kubernetes_text_documents("a: 1\n", binary=fake)
        assert not isinstance(exc.value, cr.InputRefused)
        assert [f.reason for f in _lib_tool_fault.records()] == [reason]
    finally:
        _lib_tool_fault.clear()


def test_a_run_that_does_not_finish_is_not_input_refused(tmp_path, monkeypatch) -> None:
    fake = _fake(tmp_path, "echo 'slow' >&2; exec sleep 5")
    monkeypatch.setattr(cr, "TIMEOUT_SECONDS", 0.5)
    with pytest.raises(cr.ConsumerReadError) as exc:
        cr.kubernetes_text_documents("a: 1\n", binary=fake)
    assert not isinstance(exc.value, cr.InputRefused)


def test_keep_refusals_keeps_only_input_refused(tmp_path) -> None:
    """A crash is raised even with keep_refusals, naming the input; a refusal
    is kept, and a refusal raised with a prefix stays InputRefused."""
    p = tmp_path / "a.yaml"
    p.write_text("a: 1\n", encoding="utf-8")
    crash = _fake(tmp_path, "echo 'panic: x' >&2; exit 2")
    with pytest.raises(cr.ConsumerReadError) as exc:
        cr.kubernetes_documents_of([p], binary=crash, keep_refusals=True)
    assert not isinstance(exc.value, cr.InputRefused) and str(p) in str(exc.value)
    with pytest.raises(cr.ConsumerReadError) as exc:
        cr.kubernetes_text_documents_each(["a: 1\n"], binary=crash, keep_refusals=True)
    assert not isinstance(exc.value, cr.InputRefused)
    with pytest.raises(cr.InputRefused, match="text #1"):
        cr.kubernetes_text_documents_each(["--- x\n"])


def test_rule_file_refusals_are_input_refused() -> None:
    """Aligned with the rule-file readers' branch: a refused rule file is an
    InputRefused too."""
    assert issubclass(cr.RuleFileRefused, cr.InputRefused)
    assert issubclass(cr.RuleFilesRefused, cr.InputRefused)


# ── #3446: a subdirectory _list cannot list is named, never skipped ──────

def test_a_subdirectory_that_cannot_be_listed_is_named_not_skipped(tmp_path, monkeypatch):
    """`_walk_yaml` asks `_list` for every directory it enters; one it cannot
    list (EACCES under a non-root caller) is a `SourcesUnlisted` entry naming
    the directory — the rest of the tree is still walked. `_list` is made to
    refuse here so the branch is run under root as well."""
    (tmp_path / "ok.yaml").write_text("groups: []\n", encoding="utf-8")
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "hidden-by-perms.yaml").write_text("groups: []\n", encoding="utf-8")
    real = cr._list

    def refusing(d):
        if os.path.abspath(d) == str(locked):
            raise PermissionError(13, "Permission denied", str(locked))
        return real(d)

    monkeypatch.setattr(cr, "_list", refusing)
    walk = cr._walk_yaml(str(tmp_path))
    assert [rel for _p, rel in walk.files] == ["ok.yaml"]
    assert walk.problems == [(str(locked), "cannot list this directory: Permission denied")]
    with pytest.raises(cr.SourcesUnlisted) as exc:
        cr.files_to_read([str(tmp_path)])
    assert (str(locked), "cannot list this directory: Permission denied") in exc.value.files


# --- #3943: Python's open is the authority; da-crdecode's "cannot open" only
# sends `_lib_consumer_read` to ask Python again ---------------------------

def _cannot_open(tmp_path, *, remove: bool) -> str:
    """A da-crdecode that says it cannot open its file (exit 2, no refusal
    document) — after removing it first, when *remove*."""
    rm = 'rm -f "$f"; ' if remove else ""
    return _fake(tmp_path, 'for a; do f="$a"; done; ' + rm
                 + 'echo "da-crdecode: open $f: no such file or directory" >&2; exit 2')


def test_cannot_open_of_a_file_python_still_reads_is_a_tool_fault(tmp_path) -> None:
    """The file is there: da-crdecode's "cannot open" is no answer about it
    (a tool fault, recorded once per run), never a refusal of the file."""
    import _lib_tool_fault
    p = tmp_path / "a.yaml"
    p.write_text("kind: A\n", encoding="utf-8")
    fake = _cannot_open(tmp_path, remove=False)
    _lib_tool_fault.clear()
    try:
        with pytest.raises(cr.ConsumerReadError) as exc:
            cr.kubernetes_documents(str(p), binary=fake)
        assert not isinstance(exc.value, cr.InputRefused)
        assert "without a refusal document" in str(exc.value)
        with pytest.raises(cr.ConsumerReadError) as exc:
            cr.any_yaml_documents_of([p], binary=fake, keep_refusals=True)
        assert not isinstance(exc.value, cr.InputRefused)
        assert [f.reason for f in _lib_tool_fault.records()] == ["unexpected_exit"] * 2
    finally:
        _lib_tool_fault.clear()
    assert p.exists()


def test_a_file_gone_under_da_crdecode_is_refused_not_a_fault(tmp_path) -> None:
    """The file went between Python's read and da-crdecode's open (a race):
    Python, asked again, cannot read it — refused with `CANNOT_OPEN`, as one
    gone before, and no tool fault is recorded."""
    import _lib_tool_fault
    _lib_tool_fault.clear()
    try:
        p = tmp_path / "a.yaml"
        p.write_text("kind: A\n", encoding="utf-8")
        with pytest.raises(cr.InputRefused) as exc:
            cr.kubernetes_documents(str(p), binary=_cannot_open(tmp_path, remove=True))
        assert exc.value.stderr_lines == [
            f"da-crdecode: {p}: {cr.CANNOT_OPEN}: No such file or directory"]
        p.write_text("kind: A\n", encoding="utf-8")
        got = cr.kubernetes_documents_of([p], binary=_cannot_open(tmp_path, remove=True),
                                         keep_refusals=True)
        assert isinstance(got[str(p)], cr.InputRefused)
        assert _lib_tool_fault.records() == []
    finally:
        _lib_tool_fault.clear()
