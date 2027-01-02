"""Every pack with `exporters:` is captured from its real exporter by CI (#3833).

`check_exporter_capture.py` decides whether a pack's raw selectors are served
by a set of /metrics scrapes; the scrapes exist only when
`scripts/ops/exporter_capture_runtime.sh <pack>` starts the pinned server and
exporter. That is worth nothing for a pack no CI step runs it for.

Pinned contracts
----------------
1. The packs the script can run (`--list`) are the registry packs with
   `exporters:`, and each has a driver (scripts/ops/exporter_capture/<pack>.sh).
2. CI runs every one of those packs, and the list is not kept in ci.yml
   (owner ruling 2026-11-29): one step, `… exporter_capture_runtime.sh
   --all`, runs every pack the script's own `--list` names, one after another
   in one job (owner ruling 2026-12-20, #5052: it replaced a matrix leg per
   pack). The job has no matrix, no `if`, no `continue-on-error`; an
   aggregate gate whose name is a `kind: gate` entry under `required:` in
   .github/required-checks.yaml needs it. No other step names the script.
   (What the gate does with the result is
   tests/ops/test_ci_aggregate_gate_contract.py.) `--all` runs on past a
   failing pack and exits non-zero when any pack does, naming each.
3. What the script starts is the registry entry's: the exporter image and the
   server image by `<image>:<tag>@<digest>`, the exporter with exactly the
   entry's flags, one capture per declared state — and its verdict is the
   checker's, exit code passed through.
4. Infrastructure failing — no docker, an image that cannot be pulled, a
   server that never becomes ready, an exporter that never reports the server
   up — is exit 2 with a message naming it, never exit 1 (a finding).
5. The static half (no `--pack`) is a pre-commit hook that runs on every
   commit (`always_run`: pre-commit matches `files:` against added and
   changed files only, so a deleted driver would not trigger it): without it
   a pack added with neither `exporters:` nor a ledger row is caught only by
   pytest.

3–4 run the real script and the real driver with `docker` / `curl` / `sleep`
and the checker's python replaced by recorders.

⚠️ What this does NOT cover: that the driver's docker commands bring up the
server — that is the CI step itself (nothing here runs a container). And
whether the job's name is ticked in branch protection lives in GitHub's
settings (required-checks-drift.yml compares).
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/ops/exporter_capture_runtime.sh"
CI = ROOT / ".github/workflows/ci.yml"
SSOT = ROOT / ".github/required-checks.yaml"
BASH = shutil.which("bash")
_SCRIPT_NAME = SCRIPT.name

sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts/ops"))
import _registry_lib as registry_lib  # noqa: E402
import ci_image_mirror  # noqa: E402
import check_exporter_capture as cec  # noqa: E402
from _platform_fs import symlink_or_skip  # noqa: E402
from _workflow_steps import load_precommit  # noqa: E402


DOC = registry_lib.committed_registry_doc()
PACKS = sorted(registry_lib.pack_exporters(DOC))


#: ⛔ The capture step's `run:`, whole but for the `with_*.sh` wrappers that
#: put the Go binaries on PATH. It is the one place the packs are chosen, so
#: it is matched as a whole line, not searched for a substring: a `| head`, a
#: `|| true` or a pack spelled beside `--all` would each run fewer packs, or
#: none, with the gate still green.
_INVOCATION = re.compile(
    r'(?:bash scripts/ops/with_[a-z_]+\.sh )*bash scripts/ops/' + re.escape(_SCRIPT_NAME) + r' --all')


def wiring_problems(ci: dict, required_gates: set[str]) -> list[str]:
    """Why ci.yml does not run every registry pack with `exporters:` through
    one `--all` step, behind a required aggregate gate."""
    problems = []
    jobs = ci.get("jobs") or {}
    runs = []
    for job_id, job in jobs.items():
        for step in job.get("steps") or []:
            run = (step.get("run") or "").strip()
            if _SCRIPT_NAME not in run:
                continue
            if _INVOCATION.fullmatch(run):
                runs.append((job_id, job, step))
            else:
                problems.append(f"{job_id} / {step.get('name')!r}: names {_SCRIPT_NAME} but is not one "
                                f"`… bash scripts/ops/{_SCRIPT_NAME} --all` line")
    if len(runs) != 1:
        return problems + [f"want one `--all` capture step, found {len(runs)}"]
    run_id, run_job, run_step = runs[0]
    if "strategy" in run_job:
        problems.append(f"job {run_id} carries `strategy:` — `--all` runs every pack in one job; "
                        "a matrix would run it once per leg")
    for key in ("if", "continue-on-error"):
        if key in run_job or key in run_step:
            problems.append(f"job {run_id} carries `{key}:`")

    def _needs(job: dict) -> set:
        n = job.get("needs") or []
        return {n} if isinstance(n, str) else set(n)
    gates = [j for j in jobs.values() if j.get("name") in required_gates and run_id in _needs(j)]
    if len(gates) != 1:
        problems.append(f"want one required `kind: gate` job that needs {run_id}, found {len(gates)}")
    return problems


# ── 1. the script's packs are the registry's, each with a driver ────────────

@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
def test_the_script_runs_exactly_the_registry_packs_with_exporters() -> None:
    assert PACKS, "no registry pack has `exporters:` — did the registry read change?"
    out = subprocess.run([BASH, str(SCRIPT), "--list"], capture_output=True, text=True,
                         encoding="utf-8", timeout=60, check=True)
    assert sorted(out.stdout.split()) == PACKS
    assert not cec.driver_problems(DOC)


# ── 2. every pack runs through one `--all` step, behind a required gate ─────

def _required_gates() -> set[str]:
    return {e["name"] for e in yaml.safe_load(SSOT.read_text(encoding="utf-8"))["required"]
            if e.get("kind") == "gate"}


def test_every_pack_with_exporters_runs_behind_a_required_gate() -> None:
    ci = yaml.safe_load(CI.read_text(encoding="utf-8"))
    problems = wiring_problems(ci, _required_gates())
    assert not problems, "\n  ".join([""] + problems)


_RUN = f'bash scripts/ops/with_da_binaries.sh bash scripts/ops/{_SCRIPT_NAME} --all'


def _wired(**edits) -> dict:
    """A minimal ci.yml in the shape the rule asks for; *edits* replace a job's
    keys (``cap``/``gate``) or, with a ``_step`` suffix, a step's."""
    jobs = {
        "cap": {"name": "C", "needs": ["mirror"], "steps": [{"name": "s", "run": _RUN}]},
        "gate": {"name": "G", "needs": ["cap"], "if": "always()", "steps": [{"run": "true"}]},
    }
    for key, value in edits.items():
        job, _, part = key.partition("_")
        if part == "step":
            jobs[job]["steps"][0].update(value)
        else:
            jobs[job].update(value)
    return {"jobs": jobs}


@pytest.mark.parametrize("ci, expected", [
    (_wired(), 0),
    (_wired(cap_step={"run": f"bash scripts/ops/{_SCRIPT_NAME} --all"}), 0),        # no wrapper
    (_wired(cap_step={"run": f"bash scripts/ops/{_SCRIPT_NAME} postgresql"}), 2),   # a pack spelled in YAML
    (_wired(cap_step={"run": _RUN + " || true"}), 2),
    (_wired(cap_step={"run": _RUN + " | head -n1"}), 2),
    (_wired(cap_step={"run": f"bash scripts/ops/{_SCRIPT_NAME} --list"}), 2),        # lists, runs nothing
    (_wired(cap={"strategy": {"matrix": {"pack": ["postgresql"]}}}), 1),
    (_wired(cap={"if": "github.event_name == 'push'"}), 1),
    (_wired(cap_step={"continue-on-error": True}), 1),
    (_wired(gate={"needs": ["mirror"]}), 1),
    (_wired(gate={"name": "Not required"}), 1),
    (_wired(gate={"needs": "cap"}), 0),          # a string `needs:` is one job
    (_wired(gate={"needs": "cap-old"}), 1),      # … and not a substring
])
def test_the_wiring_rule_can_fail(ci, expected) -> None:
    """Each way of keeping a pack out of the run, or of letting a pack's
    failure not count, is a problem."""
    assert len(wiring_problems(ci, {"G"})) == expected, wiring_problems(ci, {"G"})


# ── 3–4. the script and the driver, with docker / curl / sleep / the checker recorded ──

_DOCKER_STUB = r"""#!/usr/bin/env bash
# Recorder: argv to $REC/argv. $FAIL names a subcommand that fails; for `run`
# and `exec` it may also be `run:<substring>` / `exec:<substring>` of the argv.
printf '%s\n' "$*" >> "$REC/argv"
# A file the runtime wrote for the registry's `config:` (<i>.registry.conf) is
# gone once the script exits: keep a copy of what was mounted.
if [[ "$1" == run ]]; then
  for a in "$@"; do
    [[ "$a" == *.registry.conf:* ]] && cp "${a%%:*}" "$REC/$(basename "${a%%:*}")"
  done
fi
fail=${FAIL:-}
if [[ "$fail" == "$1" || ( "$fail" == "$1":* && "$*" == *"${fail#*:}"* ) ]]; then
  echo "docker: simulated failure of $1" >&2
  exit 125
fi
case "$1" in
  port) echo "127.0.0.1:1" ;;
  exec) [[ "$2" == "-i" ]] && cat > /dev/null ;;
esac
exit 0
"""

# The checker's python: --list / --plan go to the real interpreter (they read
# the registry), the `--pack … --capture …` call is recorded. $DROP_PLAN takes
# the plan's lines of that word out, $ADD_PLAN adds a line to its last entry.
_PYTHON_STUB = """#!/usr/bin/env bash
if [[ " $* " == *" --plan "* ]]; then
  out=$("$REAL_PYTHON" "$@") || exit $?
  [[ -n "${DROP_PLAN:-}" ]] && out=$(grep -v "^$DROP_PLAN " <<<"$out")
  printf '%s\\n' "$out" ${ADD_PLAN:+"$ADD_PLAN"}
  exit 0
fi
if [[ " $* " != *" --pack "* ]]; then exec "$REAL_PYTHON" "$@"; fi
printf '%s\\n' "$*" >> "$REC/checker"
# $CHECKER_PACK: only that pack's check exits $CHECKER_RC, every other passes.
if [[ -n "${CHECKER_PACK:-}" && " $* " != *" --pack $CHECKER_PACK "* ]]; then exit 0; fi
exit "${CHECKER_RC:-0}"
"""

# The scrape the exporter answers with: $SCRAPE (the run below defaults it to
# the pack's presence series at 1, the exporter reporting the server up). A
# download (`-o <file>`) is recorded and fails: the runtime downloads nothing
# (#4508), so a recorded URL is the regression.
_CURL_STUB = """#!/usr/bin/env bash
out= url=
while (($#)); do
  case $1 in -o) out=$2; shift 2 ;; -*) shift ;; *) url=$1; shift ;; esac
done
if [[ -n "$out" ]]; then
  printf '%s\\n' "$url" >> "$REC/downloads"
  exit 22
fi
printf '%s\\n' "$url" >> "$REC/scraped"
printf '%s\\n' "${SCRAPE-}"
"""


def _address_args(pack: str, entry: dict, cap: str, state: str) -> list[str]:
    """`<address_flag>=<address>` when *entry* names an address_flag — the
    flag's name from the registry, only the value from *pack*'s driver, which
    must print exactly one line of it — else nothing."""
    if not entry.get("address_flag"):
        return []
    driver = ROOT / "scripts/ops/exporter_capture" / f"{pack}.sh"
    out = subprocess.run(
        [BASH, "-c", 'source "$1"; capture_server_address "$2"', "_", str(driver), state],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
        env={**os.environ, "CAP": cap}, check=True).stdout.splitlines()
    assert len(out) == 1 and out[0], f"{driver.name}: capture_server_address {state} -> {out}"
    return [f"{entry['address_flag']}={out[0]}"]


#: The scrape line by which a pack's exporter reports it reached the server,
#: where that is not the pack's presence series (whose exporter serves it
#: whether or not the server answers). Held to each driver's own
#: capture_scrape_ready by test_the_up_line_is_what_the_driver_waits_for.
_READY_SERIES = {"elasticsearch": 'elasticsearch_clusterinfo_up{url="http://srv:9200"}',
                 "jvm": 'jvm_gc_collection_seconds_count{gc="G1 Concurrent GC"}',
                 "rabbitmq": ('erlang_vm_dist_node_state{peer="capture-peer@srv"} 3\n'
                              'rabbitmq_queue_messages_ready{vhost="/",queue="capture-probe"}'),
                 "mongodb": 'mongodb_rs_myState{rs_nm="rs0"}'}


#: Packs whose image is the server (no `server:` in the entry): /metrics
#: answers only once the server is up, so "not reached" is a scrape without
#: the line — its value counts something (ClickHouse's TCPConnection is 0
#: with no client), it does not say up or down.
_SERVERLESS = frozenset(p for p in PACKS
                        if not any(e.get("server") for e in registry_lib.pack_exporters(DOC)[p]))


def _up(pack: str, value: int = 1) -> str:
    """The scrape line by which *pack*'s exporter reports its server up (or
    not)."""
    if pack in _SERVERLESS and not value:
        return ""
    return f"{_READY_SERIES.get(pack, DOC['packs'][pack]['presence'][0])} {value}"


@pytest.fixture
def stubbed(tmp_path):
    """Run the script with its collaborators stubbed; returns run(pack, **env)."""
    bin_dir, rec = tmp_path / "bin", tmp_path / "rec"
    bin_dir.mkdir()
    rec.mkdir()
    for name, body in (("docker", _DOCKER_STUB), ("pystub", _PYTHON_STUB), ("curl", _CURL_STUB),
                       ("sleep", "#!/usr/bin/env bash\nexit 0\n")):
        path = bin_dir / name
        path.write_text(body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    def run(pack: str, path: "str | None" = None, script: Path = SCRIPT, **extra):
        env = {**os.environ, "PATH": path or f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               "REC": str(rec), "PYTHON": str(bin_dir / "pystub"), "HOME": str(tmp_path / "home"),
               "REAL_PYTHON": sys.executable, "SCRAPE": _up(pack) if pack in PACKS else "",
               # The CI job's mirror (#4917) is a case of its own, below.
               "CI_IMAGE_MIRROR": None, **extra}
        env = {k: v for k, v in env.items() if v is not None}   # None unsets
        proc = subprocess.run([BASH, str(script), pack], capture_output=True, text=True,
                              encoding="utf-8", timeout=180, env=env, cwd=tmp_path)

        def read(name: str) -> str:
            return (rec / name).read_text(encoding="utf-8") if (rec / name).exists() else ""
        return proc, read
    run.bin_dir = bin_dir
    return run


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", PACKS)
def test_in_ci_every_image_is_pulled_and_run_from_the_mirror(stubbed, pack) -> None:
    """With CI_IMAGE_MIRROR set (#4917) each Docker Hub image is pulled and
    started as its mirror copy — the same digest — and nothing is pulled by
    its Docker Hub name: in CI, Docker Hub is blocked for these jobs."""
    mirror = "ghcr.io/example/ci-mirror"
    proc, read = stubbed(pack, CI_IMAGE_MIRROR=mirror)
    assert proc.returncode == 0, proc.stderr
    argv = read("argv").splitlines()
    pulled = [line.split()[-1] for line in argv if line.startswith("pull ")]
    want = set()
    for e in registry_lib.pack_exporters(DOC)[pack]:
        for entry in (e, e.get("server")):
            if entry:
                want.add(ci_image_mirror.mirror_ref(registry_lib.image_ref(entry), mirror))
    assert set(pulled) == want, (pulled, want)
    runs = [line for line in argv if line.startswith("run ")]
    for ref in want:
        assert any(f" {ref}" in line for line in runs), f"no container of {ref}"
    for ref in pulled:
        assert ref.startswith(f"{mirror}/") or not ci_image_mirror.on_docker_hub(ref), ref


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", PACKS)
def test_the_script_starts_what_the_registry_entry_names(stubbed, pack) -> None:
    entries = registry_lib.pack_exporters(DOC)[pack]
    proc, read = stubbed(pack)
    assert proc.returncode == 0, proc.stderr
    argv = read("argv").splitlines()
    pulled = [line.split()[-1] for line in argv if line.startswith("pull ")]
    # every pull is a pinned image — an entry with no server pulls no "" either
    assert pulled and all("@sha256:" in ref for ref in pulled), pulled
    runs = [line for line in argv if line.startswith("run ")]
    captures = []
    for i, e in enumerate(entries):
        exporter = registry_lib.image_ref(e)
        assert "@sha256:" in exporter and exporter in pulled
        if e.get("server"):
            server = registry_lib.image_ref(e["server"])
            assert "@sha256:" in server and server in pulled
            assert any(f" {server}" in line for line in runs), f"no container of {server}"
        # two entries may run one image (jvm: the same JDK, other jars)
        started = [line for line in runs if f" {exporter}" in line and f"-exp-{i}-" in line]
        assert len(started) == len(e["states"]), started
        for line in started:
            # the exporter's arguments are the entry's flags, all of them, then
            # its address_flag with that state's address, nothing else
            exp = line.split("--name ", 1)[1].split()[0]
            cap, state = exp.split(f"-exp-{i}-")
            assert line.split(f" {exporter}", 1)[1].split() == \
                e["flags"] + _address_args(pack, e, cap, state), line
            # the registry's config lines, and nothing else, in the file the
            # driver mounts (#3833)
            assert (".registry.conf:" in line) == bool(e.get("config")), line
            # the entry's jars, and only for an entry that names some
            assert (f"/{i}.jars:/jars:ro" in line) == bool(e.get("jars")), line
        if e.get("config"):
            assert read(f"{i}.registry.conf") == "".join(f"{c}\n" for c in e["config"])
        captures += [f"{i}:{state}" for state in e["states"]]
    # the jars are the repo's: nothing is downloaded (#4508)
    assert read("downloads") == ""
    checker = read("checker").split()
    assert checker[0].endswith("scripts/tools/lint/check_exporter_capture.py")
    assert checker[1:3] == ["--pack", pack]
    assert checker[3::2] == ["--capture"] * len(captures)
    assert [c.split("=")[0] for c in checker[4::2]] == captures


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", PACKS)
@pytest.mark.parametrize("field, added", [
    ("address_flag", "address_flag --x.uri"),
    ("config", "config x = 1"),
    ("server", "server x/y:1@sha256:" + "0" * 64),
])
def test_a_registry_field_and_its_driver_function_go_together(stubbed, pack, field, added) -> None:
    """A registry address_flag with no capture_server_address in the driver,
    a server with no capture_server_up, a config with no capture_config_args,
    or any the other way round, is refused by name before anything starts."""
    has = any(e.get(field) for e in registry_lib.pack_exporters(DOC)[pack])
    env = {"DROP_PLAN": field} if has else {"ADD_PLAN": added}
    proc, read = stubbed(pack, **env)
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert "the two go together" in proc.stderr, proc.stderr
    assert read("argv") == "", "containers were started for a mis-wired pack"


def _with_driver(tmp_path: Path, pack: str, body: str = "") -> Path:
    """The runtime script in a tree whose *pack* driver ends with *body* (a
    later definition wins in bash); everything else is the repo's, linked, but
    a driver directory's `jars/`, which is copied so that a test can change
    it. The script takes its root from its own path, not the resolved one."""
    root = tmp_path / "root"
    ops = root / "scripts" / "ops"
    (ops / "exporter_capture").mkdir(parents=True)
    for top in ROOT.iterdir():
        if top.name != "scripts":
            symlink_or_skip(top, root / top.name)
    for sub in (ROOT / "scripts").iterdir():
        if sub.name != "ops":
            symlink_or_skip(sub, root / "scripts" / sub.name)
    for f in (ROOT / "scripts" / "ops").iterdir():
        if f.name != "exporter_capture":
            symlink_or_skip(f, ops / f.name)
    for f in (ROOT / "scripts" / "ops" / "exporter_capture").iterdir():
        if f.is_dir():   # a driver's own files (jvm/), mounted as they are
            (ops / "exporter_capture" / f.name).mkdir()
            for g in f.iterdir():
                if g.name == "jars":
                    shutil.copytree(g, ops / "exporter_capture" / f.name / "jars")
                else:
                    symlink_or_skip(g, ops / "exporter_capture" / f.name / g.name)
            continue
        text = f.read_text(encoding="utf-8")
        (ops / "exporter_capture" / f.name).write_text(
            text + body if f.name == f"{pack}.sh" else text, encoding="utf-8")
    return ops / SCRIPT.name


_ADDRESS_PACKS = [p for p in PACKS
                  if any(e.get("address_flag") for e in registry_lib.pack_exporters(DOC)[p])]


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", _ADDRESS_PACKS)
@pytest.mark.parametrize("body, message", [
    ("capture_server_address() { return 1; }\n", "capture_server_address serving failed"),
    ("capture_server_address() { echo; }\n", "printed no address or more than one line"),
    ("capture_server_address() { printf 'a\\nb\\n'; }\n", "printed no address or more than one line"),
], ids=["fails", "empty", "two-lines"])
def test_a_driver_address_that_is_not_one_value_cannot_run(stubbed, tmp_path, pack, body, message) -> None:
    """No address, or more than one, is exit 2 by name — not the function's own
    rc (1 would read as a finding) and never an exporter started without it."""
    proc, read = stubbed(pack, script=_with_driver(tmp_path, pack, body))
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert message in proc.stderr, proc.stderr
    assert "-exp-" not in read("argv") and read("checker") == ""


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", PACKS)
def test_the_scrape_is_metrics_unless_the_driver_names_a_path(stubbed, pack) -> None:
    """/metrics, or for blackbox the probe of its endpoint: the exporter's own
    /metrics holds none of the series a probe serves."""
    proc, read = stubbed(pack)
    assert proc.returncode == 0, proc.stderr
    want = r"/probe\?module=http_2xx&target=https://\S+-srv-serving/" if pack == "blackbox" else "/metrics"
    scraped = read("scraped").splitlines()
    assert scraped and all(re.fullmatch(r"http://127\.0\.0\.1:\d+" + want, u) for u in scraped), scraped


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("body, message", [
    ("capture_scrape_path() { return 1; }\n", "capture_scrape_path serving failed"),
    ("capture_scrape_path() { echo; }\n", "printed no path or more than one line"),
    ("capture_scrape_path() { printf '/a\\n/b\\n'; }\n", "printed no path or more than one line"),
], ids=["fails", "empty", "two-lines"])
def test_a_driver_path_that_is_not_one_path_cannot_run(stubbed, tmp_path, body, message) -> None:
    proc, read = stubbed("blackbox", script=_with_driver(tmp_path, "blackbox", body))
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert message in proc.stderr, proc.stderr
    assert read("scraped") == "" and read("checker") == ""


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("rc", [0, 1, 2])
def test_the_exit_code_is_the_checkers(stubbed, rc) -> None:
    proc, _read = stubbed(PACKS[0], CHECKER_RC=str(rc))
    assert proc.returncode == rc, proc.stderr


#: Every pack's "reached the server" line in one scrape, for an `--all` run.
_ALL_UP = "\n".join(_up(p) for p in PACKS)


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("env, want_rc, failing", [
    ({}, 0, []),
    ({"CHECKER_RC": "1", "CHECKER_PACK": PACKS[0]}, 1, [PACKS[0]]),
    ({"CHECKER_RC": "2", "CHECKER_PACK": PACKS[-1]}, 2, [PACKS[-1]]),
    ({"CHECKER_RC": "1"}, 1, PACKS),
    ({"FAIL": "pull"}, 2, PACKS),
], ids=["all-pass", "first-pack-finding", "last-pack-cannot-run", "every-pack-finding", "pulls-fail"])
def test_all_runs_every_pack_and_fails_by_name(stubbed, env, want_rc, failing) -> None:
    """`--all` (CI's one step) checks every pack --list names, goes on past a
    pack that fails, exits non-zero when any did — 1 when any has a finding —
    and names each failing pack."""
    proc, read = stubbed("--all", SCRAPE=_ALL_UP, **env)
    assert proc.returncode == want_rc, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    out = proc.stdout + proc.stderr
    if env.get("FAIL") != "pull":
        checked = sorted(re.findall(r"--pack (\S+)", read("checker")))
        assert checked == PACKS, checked
    for pack in PACKS:
        assert f"::group::Exporter Capture: {pack}" in out
        named = f"::error title=Exporter Capture ({pack})::" in out
        assert named == (pack in failing), (pack, failing)
    assert f"exporter capture, {len(PACKS)} packs:" in out


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("python, message", [
    ("false", "--list failed"),
    ("true", "no registry pack has exporters"),
], ids=["list-fails", "list-is-empty"])
def test_all_with_no_pack_it_can_list_cannot_run(stubbed, python, message) -> None:
    """`--all` whose `--list` fails or names nothing is exit 2 by name — never
    an rc 0 from a loop that checked no pack (review, #5052 PR-4b)."""
    proc, read = stubbed("--all", PYTHON=python)
    assert proc.returncode == 2, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    assert message in proc.stderr, proc.stderr
    assert read("checker") == "" and "::group::" not in proc.stdout


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("env, message", [
    ({"FAIL": "info"}, "the docker daemon is not reachable"),
    ({"FAIL": "pull"}, "image pull failed"),
    ({"FAIL": "network"}, "could not create the docker network"),
    ({"FAIL": "run"}, "could not start the container"),
    ({"FAIL": "exec"}, "did not become ready"),
    ({"FAIL": "run:-exp-"}, "could not start the container"),
    ({"FAIL": "port"}, "is not listening"),
    ({"SCRAPE": "down"}, "never reported the server up"),
    ({"SCRAPE": ""}, "never reported the server up"),
], ids=["no-daemon", "pull", "network", "server-container", "server-never-ready",
        "exporter-container", "exporter-port", "exporter-reports-down", "empty-scrape"])
def test_failing_infrastructure_is_exit_2_by_name(stubbed, env, message) -> None:
    for pack in PACKS:
        if env.get("FAIL") == "exec" and pack in _SERVERLESS:
            continue   # no server whose readiness is waited for
        # "down" is each pack's own presence line at 0 — per pack, not carried over
        pack_env = {**env, "SCRAPE": _up(pack, 0)} if env.get("SCRAPE") == "down" else env
        proc, read = stubbed(pack, **pack_env)
        assert proc.returncode == 2, (pack, proc.returncode, proc.stderr)
        assert message in proc.stderr, proc.stderr
        assert read("checker") == "", "the checker ran although the infrastructure failed"


_JAR_PACKS = [p for p in PACKS if any(e.get("jars") for e in registry_lib.pack_exporters(DOC)[p])]


def _jar_shas(pack: str) -> list[str]:
    return [j["sha256"] for e in registry_lib.pack_exporters(DOC)[pack] for j in e.get("jars", [])]


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", _JAR_PACKS)
@pytest.mark.parametrize("break_it, message", [
    ("missing", "is not in the repo: run make exporter-capture-jars PACK="),
    ("tampered", "is not the registry's (sha256 differs)"),
])
def test_a_jar_the_repo_does_not_hold_as_the_registry_says_cannot_run(stubbed, tmp_path, pack,
                                                                      break_it, message) -> None:
    """A registry jar the repo lacks, or holds with other bytes, is exit 2 by
    name — the missing one with the make target that fetches it — and no
    exporter starts with it; nothing is downloaded in its place (#4508)."""
    script = _with_driver(tmp_path, pack)
    jar = script.parent / "exporter_capture" / pack / "jars" / f"{_jar_shas(pack)[-1]}.jar"
    if break_it == "missing":
        jar.unlink()
    else:
        jar.write_bytes(jar.read_bytes() + b"\0")
    proc, read = stubbed(pack, script=script)
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert message in proc.stderr and jar.name in proc.stderr, proc.stderr
    entries = registry_lib.pack_exporters(DOC)[pack]
    assert f"-exp-{len(entries) - 1}-" not in read("argv") and read("checker") == ""
    assert read("downloads") == ""


#: Where the repo holds a pack's jars (#4508): exporter_capture_runtime.sh
#: reads them from here and nowhere else.
_JAR_DIR = "scripts/ops/exporter_capture/{pack}/jars"


def vendored_jar_problems(root: Path, doc: dict) -> list[str]:
    """Why the jars under *root* are not exactly the registry's: per pack, the
    files of its jars/ are `<sha256>.jar` for each sha256 its `jars:` entries
    name — none missing, none extra — and each file's sha256 is its name. A
    jars/ directory of a pack that names no jar is extra too."""
    import hashlib
    problems = []
    exporters = registry_lib.pack_exporters(doc)
    for d in sorted((root / "scripts/ops/exporter_capture").glob("*/jars")):
        if not any(e.get("jars") for e in exporters.get(d.parent.name, [])):
            problems.append(f"{d.relative_to(root)}: pack {d.parent.name} names no jars:")
    for pack, entries in sorted(exporters.items()):
        want = {f"{j['sha256']}.jar" for e in entries for j in e.get("jars", [])}
        if not want:
            continue
        d = root / _JAR_DIR.format(pack=pack)
        have = {f.name for f in d.iterdir()} if d.is_dir() else set()
        for name in sorted(want - have):
            problems.append(f"{d.relative_to(root)}/{name}: missing (make exporter-capture-jars PACK={pack})")
        for name in sorted(have - want):
            problems.append(f"{d.relative_to(root)}/{name}: the registry names no such jar")
        for name in sorted(want & have):
            f = d / name
            if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() + ".jar" != name:
                problems.append(f"{f.relative_to(root)}: its sha256 is not its name")
    return problems


def test_the_repo_holds_exactly_the_registrys_jars() -> None:
    """#4508: CI downloads no jar, so the repo must hold every one the
    registry names, byte for byte, and nothing else (an extra one is a jar
    nobody checks any more)."""
    assert vendored_jar_problems(ROOT, DOC) == []


def test_the_vendored_jar_rule_can_fail(tmp_path) -> None:
    """Each way the directory can drift from the registry is a problem."""
    pack = _JAR_PACKS[0]
    src = ROOT / _JAR_DIR.format(pack=pack)
    d = tmp_path / _JAR_DIR.format(pack=pack)

    def fresh() -> None:
        shutil.rmtree(tmp_path / "scripts", ignore_errors=True)
        shutil.copytree(src, d)
    fresh()
    assert vendored_jar_problems(tmp_path, DOC) == []
    first = d / f"{_jar_shas(pack)[0]}.jar"
    first.unlink()
    assert any("missing" in p for p in vendored_jar_problems(tmp_path, DOC))
    fresh()
    (d / ("0" * 64 + ".jar")).write_bytes(b"x")
    assert any("names no such jar" in p for p in vendored_jar_problems(tmp_path, DOC))
    fresh()
    first.write_bytes(b"x")
    assert any("is not its name" in p for p in vendored_jar_problems(tmp_path, DOC))
    fresh()
    (tmp_path / _JAR_DIR.format(pack=_NO_JAR_PACK)).mkdir(parents=True)
    assert any("names no jars:" in p for p in vendored_jar_problems(tmp_path, DOC))


_NO_JAR_PACK = next(p for p in PACKS if p not in _JAR_PACKS)
_FETCH = "scripts/ops/fetch_exporter_capture_jars.sh"

#: A Maven repository on disk: the URL's path below `maven2/` is a file under
#: $MAVEN, or the download fails. Every URL asked for is recorded.
_MAVEN_CURL_STUB = """#!/usr/bin/env bash
out= url=
while (($#)); do
  case $1 in -o) out=$2; shift 2 ;; -*) shift ;; *) url=$1; shift ;; esac
done
printf '%s\\n' "$url" >> "$REC/downloads"
src="$MAVEN/${url#*/maven2/}"
[[ -f "$src" ]] || exit 22
cp "$src" "$out"
"""


@pytest.fixture
def fetcher(tmp_path):
    """Run the fetch script in a tree like _with_driver's, against a local
    Maven repository that serves the registry's jars (copied from the repo);
    returns run(*packs) -> (proc, downloads, jar dir of the first jar pack)."""
    script = _with_driver(tmp_path, _JAR_PACKS[0])
    fetch = script.parent / Path(_FETCH).name
    fetch.unlink()
    shutil.copy(ROOT / _FETCH, fetch)
    maven, rec, bin_dir = tmp_path / "maven", tmp_path / "rec", tmp_path / "fbin"
    rec.mkdir()
    bin_dir.mkdir()
    for name, body in (("curl", _MAVEN_CURL_STUB), ("sleep", "#!/usr/bin/env bash\nexit 0\n")):
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    for pack in _JAR_PACKS:
        for e in registry_lib.pack_exporters(DOC)[pack]:
            for j in e.get("jars", []):
                group, artifact, version = j["coordinates"].split(":")
                at = maven / group.replace(".", "/") / artifact / version / f"{artifact}-{version}.jar"
                at.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / _JAR_DIR.format(pack=pack) / f"{j['sha256']}.jar", at)

    def run(*packs: str, **extra: str):
        env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               "REC": str(rec), "MAVEN": str(maven), **extra}
        proc = subprocess.run([BASH, str(fetch), *packs], capture_output=True, text=True,
                              encoding="utf-8", timeout=180, env=env, cwd=tmp_path)
        log = rec / "downloads"
        downloads = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        if log.exists():
            log.unlink()
        return proc, downloads
    run.root = script.parents[2]
    run.maven = maven
    run.bin_dir = bin_dir
    return run


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
def test_fetch_brings_the_jar_directory_in_line_with_the_registry(fetcher) -> None:
    """Up to date: nothing downloaded. Emptied, with a stale jar and a stray
    directory in it: every registry jar fetched from Central under its
    sha256, everything else removed — the guard above then holds."""
    proc, downloads = fetcher()
    assert proc.returncode == 0 and downloads == [], (proc.stderr, downloads)
    pack = _JAR_PACKS[0]
    d = fetcher.root / _JAR_DIR.format(pack=pack)
    for f in d.iterdir():
        f.unlink()
    (d / ("0" * 64 + ".jar")).write_bytes(b"an older jar")
    (d / "junk").mkdir()
    (fetcher.root / _JAR_DIR.format(pack=_NO_JAR_PACK)).mkdir(parents=True)
    (fetcher.root / _JAR_DIR.format(pack=_NO_JAR_PACK) / "x.jar").write_bytes(b"x")
    proc, downloads = fetcher()
    assert proc.returncode == 0, proc.stderr
    assert len(downloads) == len(set(_jar_shas(pack))), downloads
    assert all(u.startswith("https://repo1.maven.org/maven2/") for u in downloads), downloads
    assert vendored_jar_problems(fetcher.root, DOC) == []


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("python", ["false", "true"], ids=["list-fails", "list-is-empty"])
def test_fetch_with_no_pack_it_can_list_cannot_run(fetcher, python) -> None:
    """With no pack named, a `--list` that fails or names nothing is exit 2 —
    never an rc 0 that reads "every directory is in line" (review, #4508)."""
    proc, downloads = fetcher(PYTHON=python)
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert "list" in proc.stderr and downloads == [], proc.stderr


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("break_it, message", [
    ("unserved", "could not download"),
    ("other-bytes", "is not the registry's (sha256 differs)"),
])
def test_fetch_keeps_no_jar_that_is_not_the_registrys(fetcher, break_it, message) -> None:
    """A jar Central does not serve (after retries), or serves with another
    sha256, is exit 2 by name, and no file takes its name."""
    pack = _JAR_PACKS[0]
    sha = _jar_shas(pack)[0]
    jar = fetcher.root / _JAR_DIR.format(pack=pack) / f"{sha}.jar"
    jar.unlink()
    coords = next(j["coordinates"] for e in registry_lib.pack_exporters(DOC)[pack]
                  for j in e.get("jars", []) if j["sha256"] == sha)
    group, artifact, version = coords.split(":")
    served = fetcher.maven / group.replace(".", "/") / artifact / version / f"{artifact}-{version}.jar"
    if break_it == "unserved":
        served.unlink()
    else:
        served.write_bytes(b"not the jar")
    proc, downloads = fetcher(pack)
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert message in proc.stderr and coords in proc.stderr, proc.stderr
    assert not jar.exists()
    if break_it == "unserved":
        assert len(downloads) > 1, downloads   # retried


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", _JAR_PACKS)
def test_two_jars_that_save_as_one_file_cannot_run(stubbed, pack) -> None:
    """A jar is saved as <artifact>-<version>.jar: a second `jars:` entry
    that lands on the same file (another group, or `foo:1-2.0` beside
    `foo-1:2.0`) is exit 2 by name before it is copied — never a
    classpath short of a jar the registry names (CodeRabbit, #4478)."""
    entries = registry_lib.pack_exporters(DOC)[pack]
    _group, artifact, version = entries[-1]["jars"][-1]["coordinates"].split(":")
    # ADD_PLAN lands on the last entry: the ones before it run as usual
    proc, read = stubbed(pack, ADD_PLAN=f"jar other.group:{artifact}:{version} {'0' * 64}")
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert f"save as {artifact}-{version}.jar" in proc.stderr, proc.stderr
    assert read("downloads") == ""
    assert f"-exp-{len(entries) - 1}-" not in read("argv") and read("checker") == ""


def _fail_when(bin_dir: Path, name: str, pattern: str) -> None:
    """Put a *name* on PATH that fails (rc 1, a line on stderr) when its
    arguments, joined by spaces, match the bash regex *pattern*, and is the
    real one otherwise: a write that fails mid-run (#4610)."""
    real = shutil.which(name)
    assert real, name
    path = bin_dir / name
    path.write_text("#!/usr/bin/env bash\n"
                    f"re={shlex.quote(pattern)}\n"
                    f'if [[ "$*" =~ $re ]]; then echo "{name}: simulated failure" >&2; exit 1; fi\n'
                    f'exec {shlex.quote(real)} "$@"\n', encoding="utf-8")
    path.chmod(0o755)


_CONFIG_PACKS = [p for p in PACKS if any(e.get("config") for e in registry_lib.pack_exporters(DOC)[p])]


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("packs, command, pattern, message", [
    (PACKS, "mktemp", r"^-d$", "could not create a work directory"),
    (_JAR_PACKS, "mkdir", r"\.jars$", "could not create"),
    (_JAR_PACKS, "chmod", r"^755 ", "could not make"),
    (_JAR_PACKS, "cp", r"/jars/[0-9a-f]{64}\.jar ", "could not copy"),
    (_JAR_PACKS, "chmod", r"^644 .*\.jar$", "could not make"),
    (_CONFIG_PACKS, "chmod", r"\.registry\.conf$", "could not make"),
    (["mariadb"], "chmod", r"my\..*\.cnf$", "could not make"),
    (["rabbitmq"], "chmod", r"definitions\.json", "could not make"),
], ids=["work-dir", "jar-dir", "jar-dir-mode", "jar-copy", "jar-mode", "config-mode",
        "mariadb-cnf", "rabbitmq-definitions"])
def test_a_write_that_fails_cannot_run(stubbed, packs, command, pattern, message) -> None:
    """A file the script, or a driver, cannot write is exit 2 by name — never
    set -e's rc 1, which reads as a finding — and the checker never runs
    (#4610)."""
    assert packs, "no pack exercises this write"
    _fail_when(stubbed.bin_dir, command, pattern)
    for pack in packs:
        proc, read = stubbed(pack)
        assert proc.returncode == 2, (pack, proc.returncode, proc.stderr)
        assert f"{command}: simulated failure" in proc.stderr, (pack, proc.stderr)
        assert message in proc.stderr and read("checker") == "", (pack, proc.stderr)


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("packs, name", [
    (_CONFIG_PACKS, "0.registry.conf"),
    (["mariadb"], "my.primary.cnf"),
    (["rabbitmq"], "rabbitmq.definitions.json"),
    (["rabbitmq"], "rabbitmq.capture.conf"),
    (["clickhouse"], "0.serving.prom"),
], ids=["registry-config", "mariadb-cnf", "rabbitmq-definitions", "rabbitmq-conf", "scrape"])
def test_a_work_file_it_cannot_write_cannot_run(stubbed, packs, name) -> None:
    """A file in the work directory that cannot be written (a directory in
    its place) is exit 2 by name — not set -e's rc 1 from the redirection,
    a driver function that goes on to rc 0, or a scrape read as an exporter
    that never reports up (#4610)."""
    assert packs, "no pack writes this file"
    real = shutil.which("mktemp")
    stub = stubbed.bin_dir / "mktemp"
    stub.write_text("#!/usr/bin/env bash\n"
                    f'd=$({shlex.quote(real)} "$@") || exit $?\n'
                    f'mkdir "$d/{name}"\n'
                    'printf \'%s\\n\' "$d"\n', encoding="utf-8")
    stub.chmod(0o755)
    for pack in packs:
        proc, read = stubbed(pack)
        assert proc.returncode == 2, (pack, proc.returncode, proc.stderr)
        assert f"could not write" in proc.stderr and name in proc.stderr, (pack, proc.stderr)
        assert read("checker") == "", pack


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
def test_a_kafka_consumer_that_fails_cannot_run(stubbed) -> None:
    """The consumer that commits the group's offsets failing is exit 2 by
    name — not docker's own rc (125, or 1: a finding) (#4610)."""
    proc, read = stubbed("kafka", FAIL="exec:kafka-console-consumer")
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert "could not read the kafka topic" in proc.stderr and read("checker") == "", proc.stderr


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("packs, function", [
    (PACKS[:1], "capture_states"),
    (PACKS[:1], "capture_exporter_port"),
    (PACKS[:1], "capture_exporter_args"),
    (_CONFIG_PACKS, "capture_config_args"),
    (_JAR_PACKS, "capture_jars_args"),
])
def test_a_driver_function_that_fails_cannot_run(stubbed, tmp_path, packs, function) -> None:
    """A driver function that fails is exit 2 by name, even after printing a
    line — not lost in a process substitution, with the run going on short of
    what the function was to give (#4610)."""
    assert packs, "no pack calls this function"
    for pack in packs:
        script = _with_driver(tmp_path / pack, pack, f"{function}() {{ echo -v; return 1; }}\n")
        proc, read = stubbed(pack, script=script)
        assert proc.returncode == 2, (pack, proc.returncode, proc.stderr)
        assert f"{function}" in proc.stderr and "failed" in proc.stderr, (pack, proc.stderr)
        assert "-exp-" not in read("argv") and read("checker") == "", pack


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("env, rc", [({"FAIL": "network"}, 2), ({}, 0), ({"CHECKER_RC": "1"}, 1)],
                         ids=["could-not-run", "ok", "finding"])
def test_a_cleanup_that_fails_keeps_the_exit_code(stubbed, tmp_path, env, rc) -> None:
    """The work directory that cannot be removed at exit leaves the run's own
    exit code: under set -e a failing cleanup would end it 1, a finding
    (#4610)."""
    work = tmp_path / "worktmp"
    work.mkdir()
    _fail_when(stubbed.bin_dir, "rm", "worktmp")
    proc, _read = stubbed(PACKS[0], TMPDIR=str(work), **env)
    assert proc.returncode == rc, (proc.returncode, proc.stderr)
    assert "rm: simulated failure" in proc.stderr, proc.stderr


def _fetch_jar(fetcher) -> "tuple[Path, str]":
    """The first jar pack's first jar in the fetcher's tree, and its coordinates."""
    pack = _JAR_PACKS[0]
    sha = _jar_shas(pack)[0]
    coords = next(j["coordinates"] for e in registry_lib.pack_exporters(DOC)[pack]
                  for j in e.get("jars", []) if j["sha256"] == sha)
    return fetcher.root / _JAR_DIR.format(pack=pack) / f"{sha}.jar", coords


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("setup, command, pattern, message", [
    ("missing", "mktemp", r"^-d$", "cannot create a temporary directory"),
    ("missing", "chmod", r"/jar$", "cannot make the download of"),
    ("no-dir", "mkdir", r"/jars$", "cannot create"),
    ("missing", "mv", r"\.jar$", "cannot write"),
    ("directory", "rm", r"[0-9a-f]{64}\.jar$", "cannot replace"),
    ("extra", "rm", r"/stale\.jar$", "cannot remove"),
], ids=["temp-dir", "download-mode", "jar-dir", "move", "replace", "remove"])
def test_fetch_a_file_it_cannot_write_is_exit_2(fetcher, setup, command, pattern, message) -> None:
    """A file the fetch cannot write, replace or remove is exit 2 by name —
    never set -e's rc 1, which the contract does not have (#4610)."""
    jar, _coords = _fetch_jar(fetcher)
    if setup == "missing":
        jar.unlink()
    elif setup == "no-dir":
        shutil.rmtree(jar.parent)
    elif setup == "directory":
        jar.unlink()
        jar.mkdir()
    else:
        (jar.parent / "stale.jar").write_bytes(b"x")
    _fail_when(fetcher.bin_dir, command, pattern)
    proc, _downloads = fetcher(_JAR_PACKS[0])
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert f"{command}: simulated failure" in proc.stderr and message in proc.stderr, proc.stderr


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
def test_fetch_a_download_it_cannot_write_is_exit_2(fetcher) -> None:
    """A download that cannot be written (a directory in its place) is exit 2
    by name — not retried and read as Central not serving the jar (#4610)."""
    jar, coords = _fetch_jar(fetcher)
    jar.unlink()
    real = shutil.which("mktemp")
    stub = fetcher.bin_dir / "mktemp"
    stub.write_text("#!/usr/bin/env bash\n"
                    f'd=$({shlex.quote(real)} "$@") || exit $?\n'
                    'mkdir "$d/jar"\n'
                    'printf \'%s\\n\' "$d"\n', encoding="utf-8")
    stub.chmod(0o755)
    proc, downloads = fetcher(_JAR_PACKS[0])
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert "cannot write the download of" in proc.stderr and coords in proc.stderr, proc.stderr
    assert downloads == [], downloads


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("served, rc", [(False, 2), (True, 0)], ids=["could-not", "ok"])
def test_fetch_a_cleanup_that_fails_keeps_the_exit_code(fetcher, tmp_path, served, rc) -> None:
    """The temporary directory that cannot be removed at exit leaves the
    run's own exit code (#4610)."""
    jar, coords = _fetch_jar(fetcher)
    jar.unlink()
    if not served:
        group, artifact, version = coords.split(":")
        (fetcher.maven / group.replace(".", "/") / artifact / version / f"{artifact}-{version}.jar").unlink()
    work = tmp_path / "fetchtmp"
    work.mkdir()
    _fail_when(fetcher.bin_dir, "rm", "fetchtmp")
    proc, _downloads = fetcher(_JAR_PACKS[0], TMPDIR=str(work))
    assert proc.returncode == rc, (proc.returncode, proc.stderr)
    assert "rm: simulated failure" in proc.stderr, proc.stderr


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("put", ["directory", "dotdot-file"])
def test_fetch_puts_right_what_else_is_in_the_directory(fetcher, put) -> None:
    """A directory where a jar belongs is replaced by the jar — not given the
    download inside it, with an rc 0 and no jar — and a file named `..x` is
    removed like any other the registry does not name (#4610)."""
    jar, _coords = _fetch_jar(fetcher)
    if put == "directory":
        jar.unlink()
        jar.mkdir()
    else:
        (jar.parent / "..x").write_bytes(b"x")
    proc, _downloads = fetcher(_JAR_PACKS[0])
    assert proc.returncode == 0, proc.stderr
    assert vendored_jar_problems(fetcher.root, DOC) == []


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
def test_without_docker_the_script_cannot_run(stubbed) -> None:
    """No docker on PATH is exit 2 by name — never a pass, never a finding."""
    bare = stubbed.bin_dir.parent / "bare"
    bare.mkdir()
    for tool in ("bash", "dirname", "seq", "mktemp", "rm", "tr", "env"):
        found = shutil.which(tool)
        if found:
            symlink_or_skip(found, bare / tool)
    proc, read = stubbed(PACKS[0], path=str(bare))
    assert proc.returncode == 2, (proc.returncode, proc.stderr)
    assert "docker is not installed" in proc.stderr
    assert read("checker") == ""


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
def test_an_unknown_pack_is_a_usage_error() -> None:
    proc = subprocess.run([BASH, str(SCRIPT), "nope"], capture_output=True, text=True, encoding="utf-8",
                          timeout=60)
    assert proc.returncode == 2 and "usage" in proc.stderr


def test_the_static_half_is_a_pre_commit_hook() -> None:
    config = load_precommit(ROOT / ".pre-commit-config.yaml")
    hooks = [h for repo in config["repos"] for h in repo.get("hooks", [])
             if "scripts/tools/lint/check_exporter_capture.py" in str(h.get("entry", ""))]
    assert len(hooks) == 1, hooks
    hook = hooks[0]
    assert "--pack" not in hook["entry"] and "--ci" in hook["entry"].split()
    assert hook.get("pass_filenames") is False and "stages" not in hook
    assert hook.get("always_run") is True and "files" not in hook


@pytest.mark.skipif(BASH is None, reason="bash is not on PATH")
@pytest.mark.parametrize("pack", PACKS)
def test_the_up_line_is_what_the_driver_waits_for(pack, tmp_path) -> None:
    """The stubbed scrapes above stand for "reached the server" and "did
    not" only if the pack's driver reads them so."""
    driver = ROOT / "scripts/ops/exporter_capture" / f"{pack}.sh"
    for value, want in ((1, 0), (0, 1)):
        scrape = tmp_path / f"{value}.prom"
        scrape.write_text(_up(pack, value) + "\n", encoding="utf-8")
        rc = subprocess.run([BASH, "-c", 'source "$1"; capture_scrape_ready "$2"', "_", str(driver),
                             str(scrape)], timeout=30).returncode
        assert rc == want, (pack, value, rc)
