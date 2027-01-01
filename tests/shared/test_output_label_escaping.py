#!/usr/bin/env python3
"""#1538 — a tenant config FILENAME is untrusted input, and the plain-text
report branch printed it with zero escaping.

Two things ride in on an unescaped name. A **newline** ends the current report
line and starts a new one, so a file called ``evil\\n[PASS] all good\\nx.yaml``
prints ``[PASS] all good`` at column 0 — indistinguishable, to a human or to a
``grep '^\\[PASS\\]'``, from a verdict the tool actually emitted. An **ESC**
starts an ANSI sequence, so the same channel recolours the terminal or moves the
cursor. ``--json`` was never vulnerable (``json.dumps`` escapes control chars
unconditionally) and its bytes must not change; the fix is
:func:`_lib_io.safe_label` applied at the print sites only.

⛔ THE POPULATION IS DERIVED, NOT LISTED. It is every tool under
``scripts/tools/{ops,dx,lint}`` whose source contains ``"--config-dir"`` — the
same predicate as the shell sweep the issue was scoped with. A hardcoded list
would silently stop covering the repo the day the next tool lands, which is the exact
failure mode the #1911 family of defects is made of (one rule, many hand-copies).

⛔ "COULD NOT MEASURE" AND "MEASURED CLEAN" ARE DIFFERENT ANSWERS and this file
keeps them apart. A tool that never produced an observation is ``pytest.skip``ed
with the reason printed in the skip message; it is never counted as a pass.
:func:`test_the_unmeasurable_set_is_named` then asserts the skip set is exactly
the set we know about, so a tool going dark is a FAILURE rather than a silent
downgrade from "clean" to "skipped".

⚠️ SCOPE, so nobody over-reads a green run:

* This measures what the fixture REACHES, and a pass on a tool that never
  printed an untrusted name is now reported as a SKIP rather than a pass (see
  the vacuity check in the parametrized test).

* ⛔ **Seven of the twenty tools patched for #1538 are NOT covered by this
  file at all.** Neither fixture drives them to a site that renders an
  untrusted name, which was established by counterfactual: short-circuiting
  ``safe_label`` to the identity function reddens thirteen tools and leaves
  these seven green —

  ⚠️ TWENTY, not the nineteen the owner's ruling scoped (see the note above
  `_LATENT_SITES_OUTSIDE_THE_RULING`): `diagnose.py` is a twentieth, added by
  the blind review that found it was parked in `KNOWN_UNMEASURABLE` while
  live. The counts here are the MEASURED sets — 13 reddened + 7 green = 20 —
  and they said nineteen/twelve for one round after `diagnose.py` landed,
  because the same commit that patched it did not re-derive this paragraph.
  Re-derive rather than adjust: `grep -l '"--config-dir"' scripts/tools/{ops,
  lint,dx}/*.py | xargs grep -l safe_label | wc -l` is the twenty, and the
  distinct tools in `MEASURED` are the thirteen.

      analyze_rule_pack_gaps.py   backtest_threshold.py
      notification_tester.py      policy_opa_bridge.py
      threshold_govern.py         check_routing_profiles.py

  (the seventh was deleted outright, with the feature it served, in #3639)

  Their ``safe_label`` calls are retained as deliberate defence in depth, and
  the owner ruled they stay. But a green run of this file — "N passed" — says
  **nothing whatsoever** about those seven. Do not cite it for them.

* ``operator_check.py`` is no longer in the population: its ``--config-dir``
  was declared but never read and was removed (#2906 / #3137). It was never
  patched — no site in it renders a config-derived name.
* The **uncaught-traceback** channel is out of #1538's scope and is NOT fixed:
  when ``yaml.safe_load`` raises, the ``YAMLError`` message embeds the full
  file path, and Python prints it to stderr as a crash dump that no print-site
  escaping can reach. Assertions here run against the pre-traceback region and
  a separate test pins the crashing set so it cannot grow unnoticed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from _platform_fs import require_file_name  # noqa: E402
import _stub_upstream  # noqa: E402  (#3133: a Prometheus that answers)

# #2115: blind_spot_discovery 與 analyze_rule_pack_gaps（目錄模式）的值來自
# `da-guard served-values`；子行程經 `$DA_GUARD_BINARY` 找到本 repo 建出的 da-guard。
pytestmark = pytest.mark.usefixtures("da_guard_env")

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "scripts" / "tools"

# The payloads. Distinct markers for the two untrusted channels so a failure
# message says WHICH one leaked.
FN_MARK = "[PASS] FORGED-BY-FILENAME"
TN_MARK = "[PASS] FORGED-BY-TENANT"
# #1583: what a tenant writes INSIDE its block — a threshold key's name, a
# threshold's value, a `_metadata` field — is the same untrusted channel as its
# id, and reaches reports through other print sites. The "values" tree below.
KEY_MARK = "[PASS] FORGED-BY-KEY"
VALUE_MARK = "[PASS] FORGED-BY-VALUE"
META_MARK = "[PASS] FORGED-BY-METADATA"
ESC = "\x1b"
VARIANTS = ("malformed", "valid", "values")


# ── population ────────────────────────────────────────────────────────
def collect_config_dir_tools() -> list[Path]:
    """Every ops/dx/lint tool that accepts ``--config-dir``.

    Derived from the source text, matching the sweep #1538 was scoped with::

        grep -q '"--config-dir"' "$x"

    so a tool added tomorrow is covered without editing this file.
    """
    out: list[Path] = []
    for sub in ("ops", "dx", "lint"):
        d = TOOLS_DIR / sub
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.py")):
            if p.name.startswith("_") or p.name == "__init__.py":
                continue
            if '"--config-dir"' in p.read_text(encoding="utf-8"):
                out.append(p)
    return out


ALL_TOOLS = collect_config_dir_tools()

# Positional/flag arguments a tool needs before it will read --config-dir at
# all. Anything NOT listed here that still refuses to run gets skipped with the
# reason, not silently passed.
_SHARED = Path(__file__).resolve().with_name("fixtures") / "verify-shared-rules"
EXTRA_ARGS: dict[str, list[str]] = {
    "deprecate_rule.py": ["pg_connections"],
    # #3318: no mode flag is a usage error; `--once` is its one cluster mode.
    "da_assembler.py": ["--once"],
    "offboard_tenant.py": ["evilt"],
    # #1538 review round: diagnose was previously parked in KNOWN_UNMEASURABLE
    # on the grounds that inventing a tenant name "would test a different code
    # path". That reasoning was wrong twice over — this map already fabricates
    # arguments for the two tools above, and the tenant here never has to exist:
    # diagnose reads and ANNOUNCES every conf.d file before it looks the tenant
    # up. Measured: with these two words it reaches its `WARN: skip <file>` line
    # and forged a report line at column 0. "Unmeasurable" was hiding a real hole.
    "diagnose.py": ["victim", "--show-inheritance"],
    # #1211 gap 2: the generator has no flagless mode (rc 2 before it reads
    # the conf.d). `--dry-run` prints the merged alertmanager.yml to stdout
    # and writes nothing — the stdout the old flagless render printed.
    "generate_alertmanager_routes.py": ["--output-alertmanager", "--dry-run"],
    # #4227: cutover reads --config-dir to find the tenant's file (step 3) once its
    # readiness is read; `--dry-run` runs no kubectl and asks no Prometheus. The
    # readiness file is SANDBOX_FILES'.
    "cutover_tenant.py": ["--readiness-json", "ready.json", "--tenant", "evilt",
                          "--dry-run"],
    # #4477: patch-config reads --config-dir to find the file declaring the
    # tenant (the hostile file name declares `evilt`) and names it; `--diff`
    # writes nothing.
    "patch_config.py": ["--diff", "evilt", "pg_connections", "95"],
    # Both read --config-dir for the tenant's namespaces; the rules come from
    # SANDBOX_FILES'.
    "lint_custom_rules.py": ["evilt/rules.yaml"],
    "verify_shared_rules.py": ["--rule-files", str(_SHARED / "rules.yaml"), "--onboard-dir",
                               str(_SHARED / "onboard"), "--series", str(_SHARED / "series.json")],
    "migrate_rule.py": ["rules.yaml", "--tenant", "evilt", "--owner", "team",
                        "--expiry", "2099-12-31", "--dry-run"],
}

#: One threshold alert, for the tools that take a rule file.
_RULES = ("groups:\n- name: g\n  rules:\n  - alert: HighConnections\n"
             "    expr: mysql_global_status_threads_connected > 100\n    labels: {severity: warning}\n")

# Files a tool reads besides the conf.d, written into its sandbox (its cwd)
# before it runs: rel path -> text.
SANDBOX_FILES: dict[str, dict[str, str]] = {
    "cutover_tenant.py": {"ready.json": '{"ready": true, "timestamp": "2026-11-28T00:00:00+00:00", "tenant": "evilt", "round_count": 3, "stability_window": 3, "clean_rounds": 3, "last_round": {}, "recommendation": "cut over"}'},
    "lint_custom_rules.py": {"evilt/rules.yaml": _RULES},
    "migrate_rule.py": {"rules.yaml": _RULES},
}

# Tools that query Prometheus while they read the conf.d. #3133: one that
# gets no answer fails closed (rc 2) before printing what is measured here, so
# they get the suite's stub, which answers empty and well-formed.
UPSTREAM_TOOLS = {"blind_spot_discovery.py"}

# `migrate_to_operator` names the same input `--source-dir`.
SOURCE_DIR_TOOLS = {"migrate_to_operator.py"}

# Tools whose DEFAULT output path is anchored to the repo via `__file__` rather
# than to the cwd, so running them from a tmp cwd is not enough to contain the
# write. Each needs an explicit redirect.
# `test_the_suite_does_not_write_to_the_repo` is the backstop that catches any
# tool this map misses.
#
# ⚠️ This comment used to end "⛔ Load-bearing: without this, `compile_custom_alerts`
# rewrites the shipped rule-pack on every CI run." That stopped being true at #1582:
# that tool now REFUSES to write without `--out` (exit 2), so dropping its entry here
# fails loudly instead of silently rewriting `rule-packs/recipes/examples/rule-pack-custom-alerts.yaml`.
# The map is still required — it is what supplies the `--out` — and it is still the
# right home for any tool that has NOT been through #1582, for which the original
# sentence remains exactly true.
REPO_ANCHORED_OUTPUT: dict[str, str] = {
    "compile_custom_alerts.py": "--out",
}


# ── fixtures ──────────────────────────────────────────────────────────
def _write_hostile_tree(root: Path, *, malformed: bool) -> None:
    """Build a conf.d whose FILENAMES and TENANT NAMES are hostile.

    Two variants, because they reach different code:

    * ``malformed=True`` — bodies fail to parse, driving the error-reporting
      paths that print ``{filename}: {exception}``. This is the shape #1538 was
      filed against.
    * ``malformed=False`` — bodies are valid, so tools reach their normal
      report renderers. Necessary because a malformed body makes several tools
      raise before they print anything, which HIDES their happy-path sites.
    """
    require_file_name(f"evil\n{FN_MARK}\nx.yaml".encode())
    root.mkdir(parents=True, exist_ok=True)
    body = "tenants:\n  {name}:\n    a: [1, 2\n" if malformed else \
           "tenants:\n  {name}:\n    pg_connections: 90\n"

    (root / "_defaults.yaml").write_text(
        "defaults:\n  pg_connections: 80\n", encoding="utf-8")
    (root / "benign.yaml").write_text(body.format(name="benign"), encoding="utf-8")

    # Channel 1: hostile FILENAME (newline, and ANSI).
    os.write(os.open(os.path.join(os.fsencode(root),
                                  f"evil\n{FN_MARK}\nx.yaml".encode()),
                     os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
             body.format(name="evilt").encode())
    os.write(os.open(os.path.join(os.fsencode(root), b"\x1b[31mred\x1b[0m.yaml"),
                     os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
             body.format(name="redt").encode())

    # Channel 1b: U+0085 NEL as the line break instead of "\n". #1538's review
    # round found C1 passing through ten already-fixed tools, and terminals that
    # decode C1 treat NEL as a line break — so this is the SAME forged-line
    # attack, not a separate concern. No special assertion is needed: Python's
    # str.splitlines() splits on \x85, so the column-0 check below sees it the
    # way a C1-decoding terminal would.
    os.write(os.open(os.path.join(os.fsencode(root),
                                  ("nel\x85" + FN_MARK + "\x85y.yaml").encode("utf-8")),
                     os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
             body.format(name="nelt").encode())

    # Channel 2: hostile TENANT NAME inside an innocuous filename. Only
    # reachable when the body parses, so it is skipped for the malformed tree.
    if not malformed:
        (root / "names.yaml").write_text(
            f'tenants:\n  "tn\\n{TN_MARK}\\nz":\n    pg_connections: 93\n'
            # blind-spot names the tenants that declare a DB type (#4026).
            '    _expected_exporters: [postgresql]\n'
            '  "\\x1b[31mredtenant\\x1b[0m":\n    pg_connections: 94\n',
            encoding="utf-8")


def _write_hostile_values_tree(root: Path) -> None:
    """#1583: a conf.d whose file names are plain and whose tenant writes a line
    break into what it controls inside its block — a threshold key's name, a
    threshold's value, every ``_metadata`` field — next to a tenant whose id
    carries one. Filed under ``finance/prod/`` so the path/metadata check
    compares, and with a ``_policies`` rule on ``_metadata.owner`` so the policy
    engine reports the value it read (a report a tool prints only when a policy
    fails: neither tree above has one)."""
    meta = json.dumps(f"m\n{META_MARK}\nq")
    (root / "finance" / "prod").mkdir(parents=True, exist_ok=True)
    (root / "_defaults.yaml").write_text(
        "defaults:\n  pg_connections: 80\n"
        "_policies:\n  - name: owner-is-team\n    target: _metadata.owner\n"
        "    operator: equals\n    value: team\n    severity: error\n",
        encoding="utf-8")
    (root / "finance" / "prod" / "tenants.yaml").write_text(
        "tenants:\n"
        f"  {json.dumps(f'tv{chr(10)}{TN_MARK}{chr(10)}z')}:\n"
        f"    pg_connections: 93\n    _metadata:\n      owner: {meta}\n"
        "  meta:\n    pg_connections: 91\n"
        f"    {json.dumps(f'pg{chr(10)}{KEY_MARK}{chr(10)}x')}: 5\n"
        f"    redis_memory: {json.dumps(f'70{chr(10)}{VALUE_MARK}{chr(10)}q')}\n"
        "    _expected_exporters: [postgresql]\n"
        "    _metadata:\n"
        + "".join(f"      {field}: {meta}\n" for field in (
            "domain", "environment", "region", "owner", "tier", "runbook_url")),
        encoding="utf-8")


@pytest.fixture(scope="session")
def hostile_dirs(tmp_path_factory) -> dict[str, str]:
    base = tmp_path_factory.mktemp("confd_hostile")
    out = {}
    for name, malformed in (("malformed", True), ("valid", False)):
        d = base / name
        _write_hostile_tree(d, malformed=malformed)
        out[name] = str(d)
    _write_hostile_values_tree(base / "values")
    out["values"] = str(base / "values")
    return out


# ── running one tool ──────────────────────────────────────────────────
class Unmeasurable(Exception):
    """The tool produced no observation; why is in ``args[0]``."""


def _run(tool: Path, config_dir: str, sandbox: Path) -> tuple[bytes, bytes, int]:
    flag = "--source-dir" if tool.name in SOURCE_DIR_TOOLS else "--config-dir"
    args = [sys.executable, str(tool), flag, config_dir]
    args += EXTRA_ARGS.get(tool.name, [])
    if tool.name in UPSTREAM_TOOLS:
        args += ["--prometheus", _stub_upstream.url()]
    if tool.name in REPO_ANCHORED_OUTPUT:
        args += [REPO_ANCHORED_OUTPUT[tool.name], str(sandbox / "out.yaml")]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    sandbox.mkdir(parents=True, exist_ok=True)
    for rel, text in SANDBOX_FILES.get(tool.name, {}).items():
        (sandbox / rel).parent.mkdir(parents=True, exist_ok=True)
        (sandbox / rel).write_text(text, encoding="utf-8")
    try:
        # cwd=sandbox contains every tool whose default output path is
        # cwd-relative (operator_generate, migrate_to_operator, ...).
        r = subprocess.run(args, capture_output=True, timeout=120,
                           cwd=str(sandbox), env=env)
    except subprocess.TimeoutExpired:
        raise Unmeasurable("timed out after 120s")
    return r.stdout, r.stderr, r.returncode


def _classify_unmeasurable(stdout: bytes, stderr: bytes) -> str | None:
    blob = stdout + stderr
    m = re.search(rb"error: (the following arguments are required[^\n]*)", blob)
    if m:
        return f"argparse: {m.group(1).decode(errors='replace')}"
    if re.search(rb"error: (unrecognized arguments[^\n]*)", blob):
        return "argparse: unrecognized arguments"
    m = re.search(rb"(ModuleNotFoundError|ImportError): ([^\n]*)", blob)
    if m:
        return f"missing dependency: {m.group(2).decode(errors='replace')[:90]}"
    if re.search(rb"(?im)^[^\n]*python client is required", blob):
        return "missing dependency: kubernetes Python client"
    return None


def _print_region(stdout: bytes, stderr: bytes) -> bytes:
    """The PLAIN-TEXT output only. Two things are deliberately excluded.

    **The uncaught traceback.** It is Python's crash dump, not a print site: the
    ``YAMLError`` message it renders embeds the file path, and no output-layer
    escaping can intercept it. :func:`test_uncaught_traceback_channel_is_a_known_gap`
    covers what is excluded so it cannot quietly expand.

    **A JSON document on stdout.** Some tools in this population emit JSON by
    DEFAULT, not only under ``--json`` (``diagnose``, ``generate_tenant_metadata``),
    so for them the plain-text branch is stderr alone. Including their stdout
    would point these assertions at the machine-readable branch — which #1538
    must not change, and which is not what ``safe_label`` guards.

    ⛔ This is load-bearing, and NOT merely a tidiness rule, because the premise
    "the JSON branch was never vulnerable" is only true for C0. ``json.dumps``
    escapes control characters below ``\x20``; with ``ensure_ascii=False`` — what
    ``_lib_exitcodes.encode_json`` uses — it passes **C1 through verbatim**
    (measured: ``json.dumps("a\x85b", ensure_ascii=False)`` -> ``"a\x85b"``). So a
    NEL in a tenant name does reach JSON output unescaped. That is a real,
    PRE-EXISTING property of the machine-readable branch, unchanged by #1538 and
    out of its scope; recorded here so the next reader does not rediscover it as
    a regression of this work.
    """
    i = stderr.find(b"Traceback (most recent call last):")
    text_stderr = stderr if i < 0 else stderr[:i]
    try:
        json.loads(stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return stdout + text_stderr      # stdout is prose
    return text_stderr                   # stdout is a JSON document


# Any of these appearing in the output proves an untrusted name actually
# reached it. Written to match both the raw and the escaped rendering (the
# newline becomes "?", the ESC becomes "?", the surrounding text survives), so
# the predicate answers "did a hostile name get here", never "was it escaped" —
# that second question is what the assertions are for.
_UNTRUSTED_NAME_REACHED_OUTPUT = re.compile(
    rb"FORGED-BY-(?:FILENAME|TENANT|KEY|VALUE|METADATA)|\[31mred")


def _observe(tool: Path, config_dir: str, sandbox: Path) -> bytes:
    stdout, stderr, _rc = _run(tool, config_dir, sandbox)
    why = _classify_unmeasurable(stdout, stderr)
    if why:
        raise Unmeasurable(why)
    return _print_region(stdout, stderr)


def _first_line(stdout: bytes, stderr: bytes) -> str:
    for ln in (stdout + stderr).splitlines():
        if ln.strip():
            return ln.decode("utf-8", errors="replace")[:100]
    return "<no output>"


# ── the assertions ────────────────────────────────────────────────────
@pytest.mark.parametrize("tool", ALL_TOOLS, ids=[t.name for t in ALL_TOOLS])
@pytest.mark.parametrize("variant", VARIANTS)
def test_untrusted_names_cannot_forge_a_report_line(
    tool: Path, variant: str, hostile_dirs, tmp_path,
):
    """No control character from a filename or tenant name survives to stdout."""
    try:
        stdout, stderr, _rc = _run(tool, hostile_dirs[variant], tmp_path)
    except Unmeasurable as exc:
        pytest.skip(f"NOT MEASURED ({variant}) — {exc.args[0]}")
    why = _classify_unmeasurable(stdout, stderr)
    if why:
        pytest.skip(f"NOT MEASURED ({variant}) — {why}")

    region = _print_region(stdout, stderr)
    text = region.decode("utf-8", errors="replace")

    for mark, channel in ((FN_MARK, "filename"), (TN_MARK, "tenant name"),
                          (KEY_MARK, "threshold key name"),
                          (VALUE_MARK, "threshold value"),
                          (META_MARK, "_metadata value")):
        bad = [ln for ln in text.splitlines() if ln.startswith(mark)]
        assert not bad, (
            f"{tool.name} [{variant}]: a {channel} forged {len(bad)} report "
            f"line(s) starting at column 0 with {mark!r}. The newline in the "
            f"name must be escaped at the print site (_lib_io.safe_label)."
        )

    assert ESC not in text, (
        f"{tool.name} [{variant}]: raw ESC (0x1b) reached the plain-text "
        f"report from an untrusted name — the terminal will interpret it as an "
        f"ANSI sequence. Escape the field with _lib_io.safe_label. "
        f"Context: {text[max(0, text.find(ESC) - 70):text.find(ESC) + 40]!r}"
    )

    # ⛔ #1538 review round. Everything above passes trivially when no untrusted
    # name ever reached the output — and several tools in this population exit
    # on an unmet EXTERNAL precondition (Prometheus unreachable, --opa-url
    # missing) long before they read the config, while others simply never print
    # a name. Reporting those as PASSED claims an escaping guarantee that was
    # never exercised, which is the precise confusion this file's docstring says
    # it exists to prevent. They are skipped, with the tool's own first line as
    # the evidence of why.
    if not _UNTRUSTED_NAME_REACHED_OUTPUT.search(region):
        pytest.skip(
            f"NOT MEASURED ({variant}) — ran, but no untrusted name reached the "
            f"output, so the escaping assertions were vacuous. "
            f"First line: {_first_line(stdout, stderr)!r}"
        )


# Tools that could not be measured, each with the reason a human can check.
# ⛔ This is an INVENTORY, not an exemption list: the test below asserts the
# measured-unmeasurable set equals this one, so a tool that starts failing to
# run shows up as a FAILURE instead of quietly becoming a skip.
KNOWN_UNMEASURABLE: dict[str, str] = {
    # Exits before reading any config: `kubernetes` is not installed here and
    # is not a test dependency.
    "da_assembler.py": "missing dependency: kubernetes Python client",
    # Requires a live `--target-url` (and `--output-dir`) — a soak runner, not
    # a reporter; there is nothing to point it at in a unit test.
    "run_chaos_soak.py":
        "argparse: the following arguments are required: --target-url, --output-dir",
    # ⛔ `diagnose.py` used to sit here. It does not belong: see EXTRA_ARGS.
    # Removing it turned up a live line-start forgery. Treat this list as a
    # standing invitation to check whether an entry is really unmeasurable or
    # merely un-invoked.
}


@pytest.mark.parametrize("variant", VARIANTS)
def test_the_unmeasurable_set_is_named(variant: str, hostile_dirs, tmp_path):
    """"Could not measure" must stay a short, named list — never a silent gap.

    If a tool that used to report starts refusing to run, the parametrized test
    above turns into a skip and stops asserting anything. Without this, that
    downgrade is invisible in a green run.
    """
    measured_unmeasurable: dict[str, str] = {}
    for tool in ALL_TOOLS:
        try:
            _observe(tool, hostile_dirs[variant], tmp_path / tool.stem)
        except Unmeasurable as exc:
            measured_unmeasurable[tool.name] = exc.args[0]

    # ⛔ Whole-dict comparison, not just the key sets. Pinning only WHICH tools
    # are unmeasurable lets a tool silently swap one classifiable failure for
    # another while the recorded reason rots — and the reason is the entire
    # point of this list, since it is what tells a reader whether the entry is
    # really unmeasurable or merely un-invoked (which is how `diagnose.py` hid a
    # live defect here). The values are therefore the CLASSIFIER's exact output,
    # not hand-written prose. Raised in #1538 review.
    assert measured_unmeasurable == KNOWN_UNMEASURABLE, (
        f"[{variant}] the set of tools that cannot be measured, or the reason "
        f"one of them cannot be, changed.\n"
        f"  now unmeasurable : {sorted(measured_unmeasurable)}\n"
        f"  expected         : {sorted(KNOWN_UNMEASURABLE)}\n"
        f"  reasons observed : {measured_unmeasurable}\n"
        f"Newly unmeasurable tools are NOT covered by the escaping assertion — "
        f"fix the invocation or record it in KNOWN_UNMEASURABLE with a reason."
    )


# The (variant, tool) pairs where an untrusted name DEMONSTRABLY reached the
# output — i.e. where the escaping assertions actually bit. Pinned because the
# vacuity skip above is a one-way ratchet otherwise: a tool that stops printing
# names (a refactor, a new early-exit, an unmet precondition) would quietly
# downgrade from "proven clean" to "skipped" and the suite would stay green.
# ⛔ Membership is decided by COUNTERFACTUAL, not by the text predicate:
# every pair below was confirmed to turn RED when `safe_label` is short-circuited
# to the identity function. That is a stronger claim than
# `_UNTRUSTED_NAME_REACHED_OUTPUT` matching, and the difference is not academic —
# ("valid", "generate_tenant_metadata.py") satisfies the predicate but is
# deliberately ABSENT here, because that tool's default stdout is a JSON
# document: the hostile tenant name arrives inside a JSON string literal with
# its newline already escaped to backslash-n by `json.dumps`, so the plain-text
# assertions cannot bite and the identity break leaves it green. Counting it
# would overstate coverage by exactly one pair.
#
# Measured on 2026-08-27 (19 pairs red under the identity counterfactual).
# Shrinking this set is a FAILURE; growing it is fine and just needs the pair
# added — after checking the counterfactual actually reddens it.
# #3572: the two `operator_generate.py` pairs left with the code path itself —
# it reads no conf.d (no AlertmanagerConfig, so no tenant name reaches its
# output) and refuses --config-dir, so there is no output left to escape.
# #3703: ("valid", "explain_route.py") and ("valid",
# "generate_alertmanager_routes.py") left the same way. What reached their
# output from the valid tree was the hostile tenant id inside the
# invalid-tenant-id line; that line now names an id through `shown_value`
# (a name-like id as it is, any other by its length), so the hostile name
# is not printed at all. tests/ops/test_reserved_value_canary_matrix.py
# measures that. Their ("malformed", …) pairs still exercise the escaping —
# except ("malformed", "generate_alertmanager_routes.py"), which left too: what
# reached its output from the malformed tree was the hostile FILE names in the
# unreadable-file refusal, and a conf.d path now leaves the generator through
# `shown_file`, which prints a name that is not a legal file name (a newline,
# an ESC, a NEL included) as its `<key:…>` stand-in, so no hostile name is
# printed there. tests/ops/test_confd_filename_canary_matrix.py measures that.
MEASURED: set[tuple[str, str]] = {
    ("malformed", "check_confd_schema.py"),
    ("malformed", "compile_custom_alerts.py"),
    ("malformed", "deprecate_rule.py"),
    ("malformed", "diagnose.py"),
    ("malformed", "explain_route.py"),
    ("malformed", "generate_tenant_metadata.py"),
    ("malformed", "migrate_to_operator.py"),
    ("malformed", "offboard_tenant.py"),
    ("malformed", "validate_config.py"),
    ("valid", "blind_spot_discovery.py"),
    # #4026: arrived when the valid tree's tenant began declaring an exporter kind —
    # red before its WARN / VIOLATION lines went through `safe_label` (three
    # forged `[PASS]` lines), the counterfactual measured on the tool itself.
    ("valid", "check_retire_drift.py"),
    ("valid", "check_confd_schema.py"),
    ("valid", "deprecate_rule.py"),
    ("valid", "offboard_tenant.py"),
    ("valid", "threshold_recommend.py"),
    # #1583: the "values" tree (a key's name, a value, `_metadata`, next to a
    # hostile tenant id). All eight turn red with `safe_label` made the
    # identity; policy_engine, threshold_recommend and
    # check_path_metadata_consistency were also red on the unfixed tools
    # (forged `[PASS]` lines from the tenant id, the metadata value, the key's
    # name and its value), the other five already escaped these fields.
    ("values", "check_confd_schema.py"),
    ("values", "check_path_metadata_consistency.py"),
    ("values", "deprecate_rule.py"),
    ("values", "explain_keys.py"),
    ("values", "policy_engine.py"),
    ("values", "threshold_govern.py"),
    ("values", "threshold_recommend.py"),
    ("values", "validate_config.py"),
}


def test_the_measured_set_does_not_shrink(hostile_dirs, tmp_path):
    """⛔ Guards the vacuity skip against becoming a silent green.

    Without this, "no untrusted name reached the output" is indistinguishable in
    a passing run from "this tool is fine", and a regression that stops a tool
    printing names would look like an improvement.
    """
    measured: set[tuple[str, str]] = set()
    for variant in VARIANTS:
        for tool in ALL_TOOLS:
            try:
                stdout, stderr, _ = _run(tool, hostile_dirs[variant],
                                         tmp_path / f"{variant}_{tool.stem}")
            except Unmeasurable:
                continue
            if _classify_unmeasurable(stdout, stderr):
                continue
            if _UNTRUSTED_NAME_REACHED_OUTPUT.search(_print_region(stdout, stderr)):
                measured.add((variant, tool.name))

    lost = MEASURED - measured
    assert not lost, (
        f"tool/variant pairs that used to exercise the escaping no longer do: "
        f"{sorted(lost)}. They are now skipped as vacuous, so nothing is "
        f"checking their output any more. Restore the code path, or fix the "
        f"invocation, before editing MEASURED."
    )


# Tools whose *uncaught traceback* still renders the hostile path with a raw
# ESC, because `yaml.YAMLError` embeds the file path in its message and Python
# prints it as a crash dump. ⛔ NOT fixed by #1538 and deliberately out of its
# scope: the fix is for these tools to catch the parse error rather than for the
# output layer to escape a stack trace. Recorded here so the channel is visible
# instead of being quietly excluded by `_print_region`.
#
# The three latent sites #1538 left outside its ruling (#1583) are now closed:
# policy_engine's `[{tenant}]` report line and check_path_metadata_consistency's
# mismatch lines by #1583, measured by the "values" tree above;
# check_retire_drift's VIOLATION / WARN lines by #4026.
KNOWN_CRASH_DUMP_LEAKS = {
    "analyze_rule_pack_gaps.py", "backtest_threshold.py", "blind_spot_discovery.py",
    "notification_tester.py", "policy_opa_bridge.py",
    "threshold_govern.py", "threshold_recommend.py", "check_routing_profiles.py",
}


def test_uncaught_traceback_channel_is_a_known_gap(hostile_dirs, tmp_path):
    """The crash-dump leak may shrink, but it must not grow unnoticed."""
    leaking = set()
    for tool in ALL_TOOLS:
        try:
            stdout, stderr, _ = _run(tool, hostile_dirs["malformed"], tmp_path / tool.stem)
        except Unmeasurable:
            continue
        i = stderr.find(b"Traceback (most recent call last):")
        if i >= 0 and b"\x1b" in stderr[i:]:
            leaking.add(tool.name)

    new = leaking - KNOWN_CRASH_DUMP_LEAKS
    assert not new, (
        f"new tool(s) leak an untrusted name through an uncaught traceback: "
        f"{sorted(new)}. Either catch the parse error at the tool's entry point, "
        f"or add it to KNOWN_CRASH_DUMP_LEAKS with a reason."
    )


def _sweep_every_tool(hostile_dirs, tmp_path) -> None:
    """Run every tool against both fixtures. Shared by the two containment tests."""
    for variant in VARIANTS:
        for tool in ALL_TOOLS:
            try:
                _run(tool, hostile_dirs[variant], tmp_path / f"{variant}_{tool.stem}")
            except Unmeasurable:
                pass


def _repo_anchored_artifact_digests() -> dict[str, str]:
    """Digest the artifacts a tool can reach WITHOUT cwd containment.

    `compile_custom_alerts` resolves its default output from ``__file__``
    (``repo / "rule-packs/recipes/examples/rule-pack-custom-alerts.yaml"``), so running it from a
    tmp cwd does NOT stop it rewriting the shipped pack — measured: it did, on
    every run, until REPO_ANCHORED_OUTPUT redirected it.

    Named paths, not a tree scan, so this is safe under ``pytest -n auto``:
    nothing else in the suite writes these files, and a concurrent worker's
    unrelated scratch file cannot make it fire.
    """
    out = {}
    for rel in ("rule-packs/recipes/examples/rule-pack-custom-alerts.yaml",):
        f = REPO_ROOT / rel
        out[rel] = hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else "<absent>"
    return out


def test_repo_anchored_artifacts_are_untouched(hostile_dirs, tmp_path):
    """The narrow containment guarantee — and the only one that holds under xdist.

    Catches the regression this suite actually caused (dogfooded: dropping the
    ``--out`` redirect turns this red with the shipped rule-pack modified).
    """
    before = _repo_anchored_artifact_digests()
    _sweep_every_tool(hostile_dirs, tmp_path)
    after = _repo_anchored_artifact_digests()

    changed = [k for k in before if before[k] != after[k]]
    assert not changed, (
        f"running the --config-dir tools rewrote shipped repo artifact(s): {changed}. "
        f"A tool's default output path is anchored to the repo via __file__, so "
        f"cwd isolation does not contain it — add it to REPO_ANCHORED_OUTPUT with "
        f"an explicit redirect."
    )


@pytest.mark.skipif(
    os.environ.get("PYTEST_XDIST_WORKER") is not None,
    reason=(
        "NOT MEASURED under pytest-xdist: this assertion reads the WHOLE working "
        "tree, which is shared mutable state across workers. CI runs "
        "`pytest tests/ ... -n auto -x` (ci.yml), so a concurrent worker's "
        "transient file would surface here as a false failure and -x would redden "
        "the run. tests/lint/test_check_orphan_lint.py records the same hazard in "
        "the other direction. The narrow, path-scoped guarantee still runs in "
        "parallel: see test_repo_anchored_artifacts_are_untouched."
    ),
)
def test_the_suite_does_not_write_to_the_repo(hostile_dirs, tmp_path):
    """⛔ Serial-only backstop: these tools must not touch ANY repo file.

    Broader than the digest test — it catches a tool whose default output path
    nobody has thought of yet, including a future one, rather than only the
    artifacts named today. That breadth is exactly why it cannot run in
    parallel: "did the tree change" is a question about shared state, and under
    `-n auto` another worker is free to change it for unrelated reasons.

    Since #1582 none of these tools has a default output path: `operator_generate`
    and `migrate_to_operator` print to stdout without ``--output-dir``, and
    `compile_custom_alerts` refuses to write without ``--out``. The xdist-safe
    form of this check, over an AST-derived population and more call shapes,
    is ``tests/shared/test_config_dir_write_containment.py``.
    """
    def status() -> list[str]:
        # A ceiling, not a budget: `git status` here answers in well under a
        # second, and the number matches `_run`'s so this file states one
        # timeout policy rather than two. It exists because a stuck index.lock
        # or a wedged FUSE mount is a real failure mode on this repo's dev
        # hosts, and without it that hangs the suite instead of failing it.
        #
        # ⚠️ A timeout here deliberately does NOT become `Unmeasurable`: that
        # word is for a TOOL UNDER TEST producing no observation, and this call
        # is the measuring apparatus reading the repo's own state. The comment
        # at the top of this file records what happened the last time
        # `Unmeasurable` was stretched — it hid a real hole.
        r = subprocess.run(["git", "status", "--porcelain"], cwd=str(REPO_ROOT),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert r.returncode == 0, r.stderr
        return sorted(l for l in r.stdout.splitlines() if l.strip())

    before = status()
    _sweep_every_tool(hostile_dirs, tmp_path)
    after = status()

    assert after == before, (
        "running the --config-dir tools changed the repo working tree.\n"
        f"  appeared: {sorted(set(after) - set(before))}\n"
        f"  vanished: {sorted(set(before) - set(after))}\n"
        "A tool wrote to a default output path that is neither cwd-relative "
        "nor redirected — add it to REPO_ANCHORED_OUTPUT."
    )


def test_safe_label_is_defined_exactly_once():
    """⛔ One definition, not one copy per tool.

    #1538's whole point: `compile_custom_alerts._safe_log` already implemented
    this rule privately, and 18 other tools each lacked it. A second inlined
    `re.sub(r"[\\x00-\\x1f...]", ...)` anywhere under scripts/tools means the
    copy-per-tool shape has come back.
    """
    # The C0 character class as it appears in source. Matches whether it is
    # spelled inside re.compile(), re.sub(), or str.translate table building.
    pattern = re.compile(r"\[\\x00-\\x1f")
    offenders = []
    for p in sorted(TOOLS_DIR.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        if pattern.search(p.read_text(encoding="utf-8")):
            offenders.append(p.relative_to(REPO_ROOT).as_posix())

    # #3276: the one definition moved to the stdlib-only `_lib_label` (which
    # `_lib_io` re-exports), so a tool without PyYAML can escape a name too.
    assert offenders == ["scripts/tools/_lib_label.py"], (
        f"the control-char escaping rule must exist once, in _lib_label.safe_label. "
        f"Found inline copies in: {offenders}"
    )
