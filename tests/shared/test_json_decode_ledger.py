"""#4695: the decode side of json, counted per file — `JSON_CALLS` (#4206)
mirrored.

#4064 / #3445: a tool reads a caller's JSON through `_lib_input.decode_bytes`
(strict UTF-8, a name given twice in one object refused, nesting too deep a
`DocumentError`). Nothing held that: #4693 (`--state`) and #4694
(`.da-history/`) each read a caller's file with a bare `json.loads`, and a
name given twice kept its last value — both since moved to `_lib_input`.

Outside `_lib_input.py`, a file under scripts/tools may reach json's decoder
(`json.load` / `json.loads` / `json.JSONDecoder`, under any import alias —
`_json_refs` says what a reference is and what it does not see) only as many
times as `JSON_DECODE_CALLS` says. A new reference, or a new file, is red
until it is `_lib_input`'s, or is written here by its PR, in view of review.
A count above the file's is red too (stale): a read moved away lowers it.

The count does not say what is read: a subprocess's output (da-guard,
kubectl, opa), an HTTP answer, the repo's own files and a caller's file all
count alike. `DECODE_DEBT` is the one list that does: the references known
to read a caller's input, each with the `_lib_input` entry it is to take;
a row is removed by the PR that moves the read (a row whose reference is
gone is red).

Scope (owner 2026-12-11): scripts/tools only — da-tools, the tools a caller
runs; scripts/ops and scripts/session-guards read CI's and the session's own
files.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _json_refs import DECODE, json_counts, json_refs  # noqa: E402

TOOLS = HERE.parents[1] / "scripts" / "tools"

#: The one judge of a caller's input: its decoding is the decoding.
LIB = "_lib_input.py"

#: scripts/tools file -> references to json's decoder. Measured on #4695's head.
JSON_DECODE_CALLS: dict[str, int] = {
    "_lib_consumer_read.py": 3,
    "_lib_engine.py": 5,  # +1 #5009: the trivy fs proof reads trivy's own report
    "_lib_kubectl.py": 2,
    "_lib_metric_sources.py": 1,
    "_lib_parse_cache.py": 1,
    "_lib_parse_tree.py": 5,
    "_lib_prometheus.py": 2,     # a reply, and the body of an HTTP error one
    "_lib_registry.py": 5,
    "_lib_tenant_uniqueness.py": 1,
    "_lib_tenant_values.py": 2,
    "_lib_validation.py": 4,
    "dx/agent_output_metrics.py": 1,
    "dx/analyze_bench_history.py": 1,
    "dx/check_advisory_patched_versions.py": 2,
    "dx/converge_status.py": 1,
    "dx/diag_pr_ci.py": 3,
    "dx/gen_agent_adapters.py": 1,
    "dx/gen_am_duration_json.py": 1,
    "dx/gen_recipe_contract.py": 2,
    "dx/gen_tenant_id_json.py": 1,
    "dx/generate_crd_schemas.py": 1,
    "dx/generate_platform_data.py": 3,
    "dx/generate_tenant_metadata.py": 1,
    "dx/inject_waveform.py": 1,
    "dx/measure_judgement_budget.py": 2,
    "dx/paired_trend_watch.py": 2,
    "dx/pr_preflight.py": 3,
    "dx/release_publish.py": 1,
    # #5009: Trivy's own JSON reports (this run's, written to its --out), read
    # back to drop a dev tree's copy of a shipped finding — not caller input.
    "dx/scan_dep_manifests.py": 1,
    "dx/render_soak_diff.py": 1,
    "dx/renovate_fixup.py": 1,
    "dx/squash_merge.py": 2,
    "dx/sync_schema.py": 2,
    "dx/waveform_compile.py": 1,
    "dx/waveform_score.py": 2,
    "dx/workflow_timeouts.py": 1,
    "lint/check_admin_config_schema.py": 2,
    "lint/check_blocker_tracking_open.py": 1,
    "lint/check_cli_contract.py": 2,
    "lint/check_codename_leak.py": 1,
    "lint/check_confd_schema.py": 4,
    "lint/check_devcontainer_dep_parity.py": 1,
    "lint/check_eslint_suppressions.py": 2,
    "lint/check_md_yaml_drift.py": 2,
    "lint/check_open_encoding.py": 1,
    "lint/check_orphan_recordings.py": 2,
    "lint/check_session_guard_liveness.py": 2,
    "lint/check_threshold_reachability.py": 1,
    "lint/check_threshold_unit_sanity.py": 5,
    "lint/check_trk_index_coverage.py": 1,
    "lint/lint_tool_consistency.py": 1,
    "lint/trufflehog_to_sarif.py": 1,
    "ops/_federation_revocation_reconciler.py": 1,
    "ops/_grar_render.py": 1,
    "ops/_gsvc_child.py": 1,
    # The generator service's request envelope is no caller's input: the
    # socket is 0600, mounted by tenant-api and the generator alone, and
    # every peer must be the service's uid (SO_PEERCRED); tenant-api writes
    # the body with Go's json.Marshal of a fixed struct, so no name comes
    # twice, and Python is its one reader (#4695, owner 2026-12-12).
    "ops/_gsvc_proto.py": 3,
    "ops/_registry_lib.py": 1,
    "ops/_render_diff.py": 1,
    "ops/da_assembler.py": 1,
    "ops/policy_opa_bridge.py": 3,
    "ops/_rule_verify.py": 1,  # an expression promtool quotes in its own report
    "ops/validate_config.py": 2,
    "validate_all.py": 1,
}

#: (file, scope) -> (issue, the `_lib_input` entry it is to take): references
#: known to read a caller's input with json's own decoder.
DECODE_DEBT: dict[tuple[str, str], tuple[str, str]] = {}


def json_decode_counts(root: pathlib.Path = TOOLS) -> dict[str, int]:
    return json_counts(root, DECODE, skip=LIB)


def test_no_file_reaches_json_loads_more_than_the_ledger_says():
    got = json_decode_counts()
    grown = {f: (n, JSON_DECODE_CALLS.get(f, 0)) for f, n in got.items()
             if n > JSON_DECODE_CALLS.get(f, 0)}
    assert not grown, (
        "file: (references, ledger) — read a caller's JSON through "
        "`_lib_input.decode_bytes`, or add the reference to JSON_DECODE_CALLS "
        f"with the PR that needs it (#4695): {grown}")
    stale = {f: (got.get(f, 0), n) for f, n in JSON_DECODE_CALLS.items() if got.get(f, 0) < n}
    assert not stale, f"file: (references, ledger) — lower the ledger to the count: {stale}"


def test_each_debt_row_is_still_a_reference():
    have = {(r.path, r.scope) for r in json_refs(TOOLS, DECODE, skip=LIB)}
    gone = sorted(set(DECODE_DEBT) - have)
    assert not gone, ("(file, scope) no longer reaches json's decoder — remove its DECODE_DEBT "
                      f"row, or re-key it if the read moved to another scope: {gone}")


_SHAPES = {  # one reference to json's decoder each
    "call": "import json\njson.loads('1')\n",
    "load": "import json\njson.load(open('f'))\n",
    "alias": "import json as J\nJ.loads('1')\n",
    "from": "from json import loads as L\nL('1')\n",
    "held": "import json\nq = json.loads\n",
    "map": "import json\nlist(map(json.loads, ['1']))\n",
    "getattr": "import json\ngetattr(json, 'loads')\n",
    "decoder-class": "import json\njson.JSONDecoder().decode('1')\n",
    "subclass": "import json\nclass D(json.JSONDecoder):\n    pass\n",
    "submodule": "import json.decoder\njson.decoder.JSONDecoder()\n",
    "from-submodule": "from json.decoder import JSONDecoder\nJSONDecoder()\n",
    "from-decoder": "from json import decoder\ndecoder.JSONDecoder()\n",
    "nested": "import json\nclass C:\n    def m(self):\n        return json.loads('1')\n",
    "star": "from json import *\nloads('1')\n",
    "from-decoder-parts": "from json.decoder import JSONObject\nJSONObject\n",
    "scanner": "from json.scanner import make_scanner\nmake_scanner\n",
    "scanner-as": "import json.scanner as S\nS.make_scanner\n",
}


@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_the_count_sees_each_reference(tmp_path, shape):
    (tmp_path / "t.py").write_text(_SHAPES[shape], encoding="utf-8")
    assert json_decode_counts(tmp_path) == {"t.py": 1}


def test_the_count_leaves_what_does_not_decode(tmp_path):
    (tmp_path / "t.py").write_text(
        "import json\njson.dumps(1)\njson.JSONDecodeError\nother.loads('1')\n"
        "import yaml\nyaml.load('1')\n", encoding="utf-8")
    (tmp_path / "err.py").write_text(
        "from json.decoder import JSONDecodeError\nJSONDecodeError\n", encoding="utf-8")
    (tmp_path / "star.py").write_text("from json import *\ndumps(1)\n", encoding="utf-8")
    (tmp_path / LIB).write_text("import json\njson.loads('1')\n", encoding="utf-8")
    assert json_decode_counts(tmp_path) == {}


def test_a_reference_names_its_scope(tmp_path):
    (tmp_path / "t.py").write_text(
        "import json\nclass C:\n    def m(self):\n        def inner():\n"
        "            return json.loads('1')\n", encoding="utf-8")
    [ref] = json_refs(tmp_path, DECODE, skip=LIB)
    assert (ref.path, ref.scope) == ("t.py", "C.m.inner")


def test_the_checkout_is_read_as_git_lists_it(tmp_path, monkeypatch):
    """An ignored scratch file under the tools root is no tool (#4695
    review): inside the checkout the files are git's listing, not a walk."""
    import subprocess

    import _json_refs
    import _tree

    repo = tmp_path / "repo"
    (repo / "tools" / "tmp").mkdir(parents=True)
    (repo / ".gitignore").write_text("tools/tmp/\n", encoding="utf-8")
    for rel in ("tools/a.py", "tools/tmp/probe.py"):
        (repo / rel).write_text("import json\njson.loads('1')\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=60)
    monkeypatch.setattr(_json_refs, "REPO_ROOT", repo.resolve())
    monkeypatch.setattr(_json_refs, "repo_files",
                        lambda *s: _tree.repo_files(*s, root=repo.resolve()))
    assert json_counts(repo / "tools", DECODE) == {"a.py": 1}
