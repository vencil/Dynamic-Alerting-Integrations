#!/usr/bin/env python3
"""#2067 — every conf.d reader must be BLIND to `.`-prefixed names.

The exporter's walker skips any entry whose name starts with `.`: files
outright, directories with `SkipDir` (`pkg/config.ScanDirTree`,
`config_hierarchy.go`). A Python tool that reads them answers about a tree
the exporter does not have — `generate_tenant_metadata` put `.hidden.yaml`'s
tenant in the portal list (#2055), `describe_tenant` described tenants in
`.snap/` (#2054), the operator tools' old flat scan handed `.ghost` on as a tenant or as an
"invalid name" warning (#2067). Each was fixed one at a time; this file is
what stops the NEXT tool from repeating it.

Shape, per the ticket: ONE tree, every reader.

    conf.d/
      _defaults.yaml
      acme.yaml            tenant `acme`       <- CONTROL: must be seen
      .ghost.yaml          tenant `ghost`      <- hidden file
      .snap/ghostsnap.yaml tenant `ghostsnap`  <- under a hidden directory

Each cell calls one tool's enumeration entry point and asserts that no
identifier it returns names a hidden path, AND that `acme` is there.

⛔ The control is not decoration. "No `ghost` in the output" is satisfied
just as well by a tool that read nothing at all — a wrong `config_dir`, an
adapter calling the wrong function, an empty return after an exception the
adapter swallowed. `acme` must be in every cell's answer, or the cell has
no detection power and says so as a failure.

⛔ WHO IS IN THE TABLE (the other half of the promise). A tool NOT in
`CELLS` would pass by absence. `test_every_enumerating_reader_is_accounted_for`
therefore derives the set of population files that list a directory
themselves (`_confd_population` + the enumeration contract's own call
classifier) and requires each to be a cell, a pinned known-open reader, or
an entry in `NOT_A_CELL` with the reason. A new tool that lists a conf.d
turns that test red until someone decides which.

⚠️ SCOPE, so a green run is not over-read:

* The oracle is the return value, not every byte of stderr: a tool that
  WARNS about a hidden entry it skipped (`assemble_config_dir`) is not a
  failure here; a tool that counts, lists, or declares one is.
* Flat readers see `.snap/` only as a directory; the hidden-directory arm
  bites the recursive ones. Both arms are in one tree so no reader can pass
  by being handed only the arm it happens to handle.
* `KNOWN_OPEN` readers still read hidden paths on this tree (measured, see
  the table). They are pinned as STILL LEAKING rather than skipped, so a
  fix that lands without moving them into `CELLS` turns red here too.
"""

from __future__ import annotations

import contextlib
import functools
import io
import pathlib
import sys
from typing import Callable, Iterable

import pytest

from test_confd_enumeration_contract import _enumeration_kinds, _readers

REPO = pathlib.Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO / "scripts" / "tools"
for _extra in (TOOLS_DIR, TOOLS_DIR / "ops", TOOLS_DIR / "dx",
               TOOLS_DIR / "lint"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

CONTROL = "acme"
# Every hidden-path identifier contains one of these; nothing visible does.
HIDDEN_MARKS = ("ghost", ".snap")

# A body most readers understand: a threshold (gitops_check counts it,
# deprecate_rule scans for it), `_expected_exporters` (check_retire_drift,
# migrate_conf_d) and a `_custom_alerts` instance (a reader of that list
# sees only a tenant that carries one — without it such a cell would see
# nothing in EITHER arm and pass vacuously; the custom-alert loader's cell
# was the first such, until #3230 retired it).
_BODY = (
    "tenants:\n"
    "  {tid}:\n"
    "    cpu_usage: \"80\"\n"
    "    _expected_exporters: [postgresql]\n"
    "    _custom_alerts:\n"
    "      - recipe: pg_connections_high\n"
    "        params:\n"
    "          threshold: 95\n"
)


def build_tree(root: pathlib.Path, *, control: bool = True) -> pathlib.Path:
    (root / ".snap").mkdir(parents=True)
    (root / "_defaults.yaml").write_text("defaults:\n  cpu_usage: 70\n",
                                         encoding="utf-8")
    if control:
        (root / "acme.yaml").write_text(_BODY.format(tid=CONTROL),
                                        encoding="utf-8")
    (root / ".ghost.yaml").write_text(_BODY.format(tid="ghost"),
                                      encoding="utf-8")
    (root / ".snap" / "ghostsnap.yaml").write_text(
        _BODY.format(tid="ghostsnap"), encoding="utf-8")
    return root


# ── adapters: tree -> the identifiers the tool reports ─────────────────
# Each returns strings (tenant ids, file names, paths relative to the
# tree). They call the tool's own entry point; none re-implements a filter.

def _names(paths: Iterable[pathlib.Path], root: pathlib.Path) -> list[str]:
    return [pathlib.Path(p).relative_to(root).as_posix() for p in paths]


def _tree_tenants(root):
    from _lib_confd import tree_tenants
    # validate=None: the lane where a hidden file's tenant would come back
    # as a TENANT (#2067 measured it on the stem scan this replaced, #2906).
    # The `invalid` lane is what the operator cells below cover.
    got = tree_tenants(root)
    return got.tenants + got.invalid


def _declared_tenants(root):
    # Both halves of Go's `TenantScope` (#3206): the ids, and the paths that
    # leave the set open — a hidden path must be in neither.
    import _lib_parse_cache
    declared, unknown = _lib_parse_cache.declared_tenants(_lib_parse_cache.reader_for(root))
    return sorted(declared) + sorted(u.file for u in unknown)


def _iter_config_files(root):
    from _lib_confd import iter_config_files
    return _names(iter_config_files(root), root)


def _list_config_tree(root):
    from _lib_confd import list_config_tree
    got = list_config_tree(root)
    return _names(got.files + got.unusable, root)


def _check_path_metadata(root):
    import check_path_metadata_consistency as cpm
    return _names(cpm.iter_tenant_files(root), root)


def _describe_tenant(root):
    import describe_tenant
    return sorted(describe_tenant.ConfDScanner(root).tenants)


def _generate_tenant_metadata(root):
    # #2115 0-B/B4: the tenants are da-guard served-values' (the exporter's
    # own walk), so this cell needs a da-guard: `_da_guard_for_served_cells`.
    import generate_tenant_metadata as gtm
    return sorted(gtm.build_tenant_metadata(root)["tenant_metadata"])


# Cells whose reader takes the tenants (or, for check_retire_drift, #2858, the
# declared exporter kinds) from da-guard (#2115 0-B; config_diff renders through it, ADR-037).
# `tree_tenants` takes its tenant set from parse-tree (#2906). (#3572: the
# operator-plane readers that used it read no conf.d any more.)
_SERVED_VALUES_CELLS = frozenset({"generate_tenant_metadata", "check_retire_drift", "config_diff",
                                  "tree_tenants"})


@pytest.fixture(autouse=True)
def _da_guard_for_served_cells(request):
    """`$DA_GUARD_BINARY` for a cell in `_SERVED_VALUES_CELLS` only, so the
    other readers keep running exactly as before (no da-guard in sight)."""
    callspec = getattr(request.node, "callspec", None)
    if callspec is not None and set(callspec.params.values()) & _SERVED_VALUES_CELLS:
        request.getfixturevalue("da_guard_env")


def _gitops_check(root):
    import gitops_check
    details = gitops_check.check_local(str(root)).details
    n = details.get("tenant_files", 0)
    # A count: one visible carrier in the tree.
    return [CONTROL] * min(n, 1) + ["ghost?"] * max(n - 1, 0)


def _check_routing_profiles(root):
    import check_routing_profiles
    data = check_routing_profiles._collect_data(str(root))
    return (sorted(data["tenant_ids"]) + list(map(str, data["unreadable"]))
            + list(map(str, data["unreadable_files"])))


def _config_history(root):
    import config_history
    return [f["name"] for f in config_history._scan_config_dir(str(root))]


def _drift_detect(root):
    import drift_detect
    return sorted(drift_detect.compute_dir_manifest(str(root)).files)


def _migrate_conf_d(root):
    import migrate_conf_d
    # Directories are reported as `skip_already_nested` whatever they are
    # called — a skip record, not a read — so only FILE actions count.
    return [a["tenant_id"] or a["source"]
            for a in migrate_conf_d.plan_migration(root)
            if a["status"] != "skip_already_nested"]


def _offboard_tenant(root):
    import offboard_tenant
    return sorted(offboard_tenant.load_all_configs(str(root)))


def _assemble_config_dir(root):
    import assemble_config_dir
    # It WARNS on stderr about each hidden entry it leaves out (#1827);
    # the return value is what it assembles.
    return _names(assemble_config_dir.list_visible_config_entries(root), root)


def _deprecate_rule(root):
    import deprecate_rule
    return [h["filename"]
            for h in deprecate_rule.scan_for_metric("cpu_usage", str(root))]


def _check_confd_schema(root):
    import check_confd_schema
    # #3206: (root-relative path, what the name makes it), from parse-tree.
    return [e.path for e in check_confd_schema._iter_yaml_files(str(root))]


def _check_retire_drift(root):
    import check_retire_drift
    return sorted(check_retire_drift.conf_d_declared_exporter_tenants(root))


def _config_diff(root):
    import config_diff
    import _render_diff
    # Both of config_diff's listings (ADR-037), against an empty old side (a
    # first import): every tenant either render reports — da-guard's
    # served-values and the route generator, so the control comes from
    # here — and the changed `_` files, its own recursive walk that can
    # reach `.snap/`.
    empty = root.parent / "h1420-empty-old"
    empty.mkdir(exist_ok=True)
    diff = _render_diff.compare(empty, root, "2026-10-10T00:00:00Z",
                                served_report=config_diff.served_sections)
    report = config_diff.build_report(diff, empty, root)
    return sorted(config_diff._changed_tenants(report)) + report["uncovered_files"]


def _draft_confd_extras(root):
    # #3671: the draft-conf.d writers (migrate_rule, onboard_platform,
    # scaffold_tenant; #4014) refuse a draft holding a config file other than
    # the ones the run writes (another run's tenant file is another tenant).
    # A hidden file there is read by no reader: no tenant, no refusal.
    import _lib_write_check
    return _lib_write_check.draft_confd_extras(root, {"_defaults.yaml"})


def _da_assembler_foreign_paths(root):
    # #3671: a CR owns the directory of its name; the config files there it
    # did not render are another author's. The tree's root stands for that
    # directory (a CR named `conf.d`, a valid object name): a hidden file
    # there is read by no reader, so it is no one's to protect.
    import da_assembler
    cr = {"metadata": {"name": root.name, "namespace": "ns"}, "spec": {"tenants": {}}}
    return da_assembler._foreign_paths(root.parent, cr)


# cell id -> (defining file, relative to scripts/tools; adapter)
CELLS: dict[str, tuple[str, Callable[[pathlib.Path], list[str]]]] = {
    "tree_tenants": ("_lib_confd.py", _tree_tenants),
    "declared_tenants": ("_lib_parse_cache.py", _declared_tenants),
    "iter_config_files": ("_lib_confd.py", _iter_config_files),
    "list_config_tree": ("_lib_confd.py", _list_config_tree),
    "check_path_metadata_consistency": (
        "lint/check_path_metadata_consistency.py", _check_path_metadata),
    "describe_tenant": ("dx/describe_tenant.py", _describe_tenant),
    "generate_tenant_metadata": ("dx/generate_tenant_metadata.py",
                                 _generate_tenant_metadata),
    "gitops_check": ("ops/gitops_check.py", _gitops_check),
    "check_routing_profiles": ("lint/check_routing_profiles.py",
                               _check_routing_profiles),
    "config_history": ("ops/config_history.py", _config_history),
    "drift_detect": ("ops/drift_detect.py", _drift_detect),
    "migrate_conf_d": ("dx/migrate_conf_d.py", _migrate_conf_d),
    "offboard_tenant": ("ops/offboard_tenant.py", _offboard_tenant),
    "assemble_config_dir": ("ops/assemble_config_dir.py",
                            _assemble_config_dir),
    "deprecate_rule": ("ops/deprecate_rule.py", _deprecate_rule),
    "config_diff": ("ops/config_diff.py", _config_diff),
    # #2360: both were KNOWN_OPEN below until they pruned hidden directories
    # (check_confd_schema) and hidden names at all (check_retire_drift).
    "check_confd_schema": ("lint/check_confd_schema.py", _check_confd_schema),
    "check_retire_drift": ("lint/check_retire_drift.py", _check_retire_drift),
    "draft_confd_extras": ("_lib_write_check.py", _draft_confd_extras),
    "da_assembler_foreign_paths": ("ops/da_assembler.py", _da_assembler_foreign_paths),
}

# Readers that STILL read hidden paths on this tree, pinned as leaking so a
# fix that lands without moving the reader into `CELLS` turns red. Empty
# since #2360 moved `check_confd_schema` and `check_retire_drift` into
# `CELLS`; a newly found leak is added here (measured) until it is fixed.
KNOWN_OPEN: dict[str, tuple[str, Callable[[pathlib.Path], list[str]]]] = {}

# Population files that list a directory themselves but get no cell here.
NOT_A_CELL: dict[str, str] = {
    "ops/migrate_builtin_defaults.py":
        "its one listing picks the root defaults carrier among parse-tree's "
        "selected depth-0 entries (#3832); every tenant and the file each value "
        "comes from is da-guard effective's (key_sources), the exporter's own "
        "walk — no Python enumeration of the tree to probe",
    "_lib_validation.py":
        "lists no directory: the call the derivation counts is `walk`, a local "
        "recursion over a receiver mapping; in the population only through "
        "`shown_file` / `configmap_key_problem` naming a conf.d path in their "
        "docstrings (#3703)",
    "ops/migrate_to_operator.py":
        "lists its --source-dir of ConfigMap dumps / rule files (da-guard's "
        "list-only walk; a hidden one is named on stderr, #3446), never a "
        "conf.d: #3572 removed its conf.d read (no AlertmanagerConfig)",
    "_lib_consumer_read.py":
        "lists rule-file SOURCES — the files and directories a rule-file CLI is "
        "given (`files_to_read`) and rule-packs/ (`rule_pack_files`) — never a "
        "conf.d; in the population only through its docstring's \"outside "
        "conf.d\" (#3426)",
    "dx/generate_tenant_fixture.py":
        "lists its own OUTPUT directory (what it just generated), not a "
        "conf.d it reads",
    "dx/run_chaos_soak.py":
        "`trigger_reload` WRITES a carrier; its hidden axis is pinned by "
        "tests/dx/test_run_chaos_soak.py (#1630)",
    "_lib_parse_cache.py":
        "lists only through `_lib_confd.iter_config_files` (library cell): "
        "a directory's carriers, for the cache-mode `not_read` verdict",
    "ops/_grar_parse.py":
        "lists only through `_lib_confd.iter_config_files` (library cell)",
    "ops/_gsvc_child.py":
        "lists only through `_lib_confd.config_listing` (library cell), to "
        "classify the paths a write changes for the key verdict; a hidden "
        "written path is skipped (tests/ops/test_gsvc_key_verdict.py)",
    "ops/validate_config.py":
        "lists only through `_lib_confd.iter_config_files` (library cell)",
    "ops/_render_diff.py":
        "asks `_lib_confd.iter_config_files` only whether a side has any "
        "config file (library cell); the rest is rendered by da-guard and "
        "the route generator",
    # init_project.py's walks, since its split into `_init_*` siblings:
    "ops/_init_confd_tree.py":
        "its one listing is a single directory's own entries along the path "
        "init is about to write, for case-only twins (#1942 F4) — over the "
        "tree it scaffolds, never a conf.d tenant scan",
    "ops/_init_ownership.py":
        "lists every file under -o/--output-dir to name the ones a run "
        "overwrote — the tree it scaffolds, not a conf.d read",
    "lint/check_cli_contract.py": "walks docs/, not a conf.d",
    "lint/check_cli_default_drift.py": "walks scripts/, not a conf.d",
    "lint/check_doc_datools_cmds.py": "walks docs/, not a conf.d",
    # #3416: check_md_yaml_drift and check_threshold_unit_sanity walk docs/
    # only through this inventory now; they list no directory themselves.
    "_lib_doc_yaml_inventory.py": "walks docs/, not a conf.d (#3416)",
    "lint/check_scrape_reachability.py": "walks k8s manifests, not a conf.d",
    "lint/check_threshold_reachability.py":
        "walks scripts/ for a census, not a conf.d",
    "validate_all.py": "snapshots repo mtimes, not a conf.d",
}


def _run(adapter, root) -> tuple[list[str], str]:
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        got = adapter(root)
    return [str(x) for x in got], err.getvalue()


def _leaks(seen: list[str]) -> list[str]:
    return [s for s in seen if any(m in s for m in HIDDEN_MARKS)]


@pytest.mark.parametrize("cell", sorted(CELLS))
def test_reader_does_not_see_hidden_paths(cell, tmp_path) -> None:
    _, adapter = CELLS[cell]
    root = build_tree(tmp_path / "conf.d")
    seen, err = _run(adapter, root)

    assert any(CONTROL in s for s in seen), (
        f"{cell}: the CONTROL tenant `{CONTROL}` is missing from {seen!r} — "
        f"this cell cannot tell 'skipped the hidden paths' from 'read "
        f"nothing'. stderr: {err!r}"
    )
    assert not _leaks(seen), (
        f"{cell}: reported {_leaks(seen)!r} from a `.`-prefixed path the "
        f"exporter's walker never reads. Full answer: {seen!r}"
    )
    if cell == "tree_tenants":
        # The operator readers leaked through a WARNING before #2067, not a
        # tenant; their tenant set was `tree_tenants` from #2906 until they
        # stopped reading conf.d (#3572).
        assert "ghost" not in err, (
            f"{cell}: warned about a hidden entry as if it were a lost "
            f"tenant: {err!r}"
        )


@pytest.mark.parametrize("cell", sorted(CELLS))
def test_the_control_is_what_makes_each_cell_pass(cell, tmp_path) -> None:
    """Remove `acme.yaml` and each cell must LOSE the control: proves the
    presence assertion above is answered by the file, not by a constant."""
    _, adapter = CELLS[cell]
    root = build_tree(tmp_path / "conf.d", control=False)
    seen, _ = _run(adapter, root)
    assert not any(CONTROL in s for s in seen), (
        f"{cell}: `{CONTROL}` reported from a tree without `acme.yaml`: "
        f"{seen!r} — the adapter's presence signal is not from the tree"
    )


@pytest.mark.parametrize("cell", sorted(KNOWN_OPEN))
def test_known_open_readers_still_leak(cell, tmp_path) -> None:
    """Pinned as STILL WRONG, so a fix must move the reader into `CELLS`."""
    _, adapter = KNOWN_OPEN[cell]
    root = build_tree(tmp_path / "conf.d")
    seen, _ = _run(adapter, root)
    assert any(CONTROL in s for s in seen), (cell, seen)
    assert _leaks(seen), (
        f"{cell} no longer reads hidden paths ({seen!r}) — move it from "
        f"KNOWN_OPEN into CELLS"
    )


@functools.lru_cache(maxsize=1)
def _own_enumerators() -> frozenset[str]:
    """Population files (`_readers` is the enumeration contract's union
    population) whose own AST lists a directory — flat or recursive,
    including through `iter_config_files` / `list_config_tree`."""
    return frozenset(
        p.relative_to(TOOLS_DIR).as_posix()
        for p in _readers()
        if _enumeration_kinds(p)
    )


def test_every_enumerating_reader_is_accounted_for() -> None:
    derived = _own_enumerators()
    accounted = ({f for f, _ in CELLS.values()}
                 | {f for f, _ in KNOWN_OPEN.values()}
                 | set(NOT_A_CELL))
    unaccounted = derived - accounted
    stale = (set(NOT_A_CELL) | {f for f, _ in KNOWN_OPEN.values()}) - derived
    assert not unaccounted, (
        f"these files list a directory and are in the conf.d population, "
        f"but have no hidden-axis cell: {sorted(unaccounted)}. Add a cell to "
        f"CELLS (preferred), or a reason to NOT_A_CELL."
    )
    assert not stale, (
        f"NOT_A_CELL / KNOWN_OPEN name files that no longer list a "
        f"directory (or are gone): {sorted(stale)}"
    )


def test_the_derivation_did_not_collapse() -> None:
    """A derived set of 0 would make the reconciliation above vacuous."""
    derived = _own_enumerators()
    assert len(derived) >= 20, sorted(derived)
    # `generate_tenant_metadata` was the third until #2115 0-B/B4, and
    # `describe_tenant` until #2906, and `gitops_check` until #2906 E1:
    # none lists a directory any more (the walk is da-guard's), so they left
    # the set — their cells still run. `custom_alerts/loader.py` was a member
    # until #3230 deleted it.
    for must in ("dx/migrate_conf_d.py", "ops/offboard_tenant.py"):
        assert must in derived, (must, sorted(derived))
