"""Every CI job has a job-level timeout, and what runs inside it fits (#4999 T3).

GitHub's default job timeout is six hours: a job without `timeout-minutes`
that wedges holds a runner, and a pull request's required check, for the rest
of the day. Three rules, all read off the parsed workflows and their `run:`
text in this checkout — no network, no snapshot of run history:

  * every job carries a job-level `timeout-minutes` that is a positive integer
    LITERAL. A `${{ ... }}` expression is refused: its value is only known at
    run time, so nothing offline can say the job is bounded. A reusable-
    workflow call (job-level `uses:`) is skipped: its jobs live in the called
    file, and `timeout-minutes` is not a key such a job may carry.
  * every cap is at least `MIN_CAP`, imported from the report tool: the
    smallest cap its TOO_TIGHT line never flags for a job that takes any time
    at all. The floor holds for every job; this is the part of it that needs
    no run history. It is the flag's line, not the value the tool suggests
    writing (one bucket higher): a cap between the two is allowed here and
    quiet in the report.
  * a budget or timeout inside a job is strictly below the job's cap, so the
    inner mechanism speaks first — a cost guard exits with its own message, a
    Go test binary's `-timeout` prints the stuck goroutines — instead of the
    runner killing the job with nothing to show. Recognised spellings, in
    every `run:` step and every `env:` (workflow, job, step) of the job:
      - `BUDGET_MIN` (minutes) and `BUDGET_S` (seconds), as an env value or a
        shell assignment;
      - a Go-style `-timeout` / `-test.timeout` flag with a Go duration
        (`30m`, `"30m"`, `1h30m`, `90s`), on `go test`, on a compiled test
        binary or on a wrapper that passes it through;
      - coreutils `timeout [OPTION] DURATION COMMAND` in command position;
      - `ci_flake_retry.py ... --timeout <seconds>`, and a call WITHOUT
        `--timeout`, which gets the script's `DEFAULT_TIMEOUT_S` (read from
        the script, not copied here).
    A trailing shell comment is stripped first (`# -timeout=99m` is prose).
    ⛔ A value that is not a literal — `-timeout=$T`, `BUDGET_MIN: ${{ }}`,
    `timeout $LIMIT` — fails the rule: nothing offline can compare it with
    the cap. Write a literal, or list it in `UNREAD_OK` with the reason.
    ⚠️ Each inner value is compared with the cap on its own. Two sequential
    steps of 15 minutes under a 20-minute cap pass; summing would need to know
    which steps can both run, and that is not decidable from the YAML.
    ⚠️ pytest's `--timeout=N` is per TEST, not a total, and is not read.

The numbers themselves are not checked against run history here: that is
`make workflow-timeouts` (scripts/tools/dx/workflow_timeouts.py), which reads
the Actions API on demand and is the one place the cap formula is defined.

Each rule is shown to fail on a planted violation in a copy of a real
workflow (`test_*_goes_red_on_*`); the anchors test pins that the coupling
patterns still find the budgets this module was written for, so renaming one
cannot turn the coupling rule into a check of nothing.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from _workflow_steps import REPO_ROOT, WORKFLOW_DIR, load_workflow  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "scripts" / "ops"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "dx"))
import ci_flake_retry  # noqa: E402
from workflow_timeouts import MIN_CAP  # noqa: E402  (the formula lives there)

HINT = ("see `make workflow-timeouts` for how long the job really runs and "
        "the cap the formula gives")

WORKFLOWS = sorted(p for p in WORKFLOW_DIR.glob("*.y*ml") if p.is_file())

# ── what counts as an inner budget ────────────────────────────────────────

# Go's flag (go test, a compiled test binary, or a wrapper passing it on).
_GO_TIMEOUT = re.compile(
    r"""(?<![\w.-])-(?:test\.)?timeout(?:=|\s+)("[^"]*"|'[^']*'|\S+)""")
_GO_DURATION = re.compile(r"(\d+(?:\.\d+)?)(h|m|s|ms|us|µs|ns)")
_GO_UNIT_MIN = {"h": 60.0, "m": 1.0, "s": 1 / 60, "ms": 1 / 60_000,
                "us": 1 / 60e6, "µs": 1 / 60e6, "ns": 1 / 60e9}
# coreutils `timeout [OPTION] DURATION COMMAND`, in command position only so
# prose in an `echo` ("the job timeout before ...") is not read as one.
_COREUTILS_TIMEOUT = re.compile(
    r"(?:^|[;&|(!]|\b(?:then|do|else|exec|sudo|time|nice)\b)\s*"
    r"(?:\w+=\S*\s+)*timeout\s+"
    r"(?:(?:-[ks]|--kill-after|--signal)\s+\S+\s+|-{1,2}[\w-]+(?:=\S+)?\s+)*"
    r"(\S+)")
_COREUTILS_DURATION = re.compile(r"(\d+(?:\.\d+)?)([smhd]?)")
_COREUTILS_UNIT_MIN = {"": 1 / 60, "s": 1 / 60, "m": 1.0, "h": 60.0, "d": 1440.0}
_BUDGET_ASSIGN = re.compile(r"\b(BUDGET_MIN|BUDGET_S)=(\S+)")
_FLAKE_RETRY = re.compile(r"ci_flake_retry\.py\b(?P<args>.*?)(?:\s--(?:\s|$)|$)")
_FLAKE_TIMEOUT = re.compile(r"--timeout(?:=|\s+)(\S+)")
_BUDGET_UNIT_MIN = {"BUDGET_MIN": 1.0, "BUDGET_S": 1 / 60}

# What ci_flake_retry.py gives a command when `--timeout` is not written:
# read from the script, so changing its default re-checks every caller.
FLAKE_RETRY_DEFAULT_MIN = ci_flake_retry.DEFAULT_TIMEOUT_S / 60

# (file, job, kind) the coupling rule must keep finding. If a budget is
# renamed or moved, the anchor test fails instead of the rule going quiet.
ANCHORS = {
    ("bench-workload-effect.yaml", "workload-effect", "BUDGET_MIN"),
    ("bench-aa-noise-experiment.yaml", "aa", "BUDGET_S"),
    ("bench-xmachine-aa-experiment.yaml", "plan", "BUDGET_S"),
    ("nightly-race.yaml", "race", "-timeout"),
    ("weekly-clock-shift.yaml", "clock-shift", "ci_flake_retry --timeout"),
    ("weekly-clock-shift.yaml", "clock-shift", "-timeout"),
    ("bench-gate-release.yaml", "tier2", "-timeout"),
    ("bench-probe-write-latency.yaml", "probe", "-timeout"),
    ("forge-e2e-github.yaml", "github-e2e", "-timeout"),
    ("ci.yml", "go-tests-threshold-exporter", "ci_flake_retry --timeout"),
    ("ci.yml", "go-tests-tenant-api", "ci_flake_retry --timeout"),
}

# A budget checked in one job on behalf of another: (file, job, kind) -> the
# job whose cap it must fit. The xmachine plan job estimates each measure
# shard's run time against BUDGET_S before fanning out.
BOUNDED_JOB = {
    ("bench-xmachine-aa-experiment.yaml", "plan", "BUDGET_S"): "measure",
}

# Inner budgets whose value is not a literal (a variable, an expression) and
# that are accepted unread: (file, job, source text) -> why. Empty on purpose —
# an unreadable value fails the rule until it is written as a literal or
# listed here with its reason.
UNREAD_OK: dict = {}


def _logical_lines(text: str) -> list[str]:
    """Shell text with backslash-newline continuations joined."""
    return re.sub(r"\\\n", " ", text).splitlines()


def strip_shell_comment(line: str) -> str:
    """`line` without a trailing shell comment: a `#` that starts a word and
    is outside quotes (`a#b`, `"#"` and `${#x}` stay)."""
    quote = None
    escaped = False
    for i, ch in enumerate(line):
        if escaped:  # the character after a backslash is literal
            escaped = False
            continue
        if ch == "\\" and quote != "'":  # no escapes inside single quotes
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t;&|("):
            return line[:i]
    return line


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("echo x # c", "echo x "),
        ('echo "a # b"', 'echo "a # b"'),
        # An escaped quote does not close the string: the # after it is
        # still quoted, and the inner timeout after the string is kept.
        ('echo "a \\" # b" ; timeout 99 x # c', 'echo "a \\" # b" ; timeout 99 x '),
        ("echo a\\#b # c", "echo a\\#b "),
        # No escapes inside single quotes: the backslash is literal.
        ("echo 'a\\' # c", "echo 'a\\' "),
        ('echo "a\\\\" # c', 'echo "a\\\\" '),
    ],
)
def test_strip_shell_comment(line: str, code: str) -> None:
    assert strip_shell_comment(line) == code


def _unquote(token: str) -> str:
    return token[1:-1] if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"" else token


def go_duration_min(token: str):
    """Minutes in a Go duration literal (`30m`, `1h30m`, `"90s"`); None if not one."""
    text = _unquote(token)
    parts = _GO_DURATION.findall(text)
    if not parts or "".join(a + b for a, b in parts) != text:
        return None
    return sum(float(a) * _GO_UNIT_MIN[b] for a, b in parts)


def coreutils_duration_min(token: str):
    m = _COREUTILS_DURATION.fullmatch(_unquote(token))
    return float(m.group(1)) * _COREUTILS_UNIT_MIN[m.group(2)] if m else None


def _int_min(token: str, unit: float):
    text = _unquote(str(token).strip())
    return int(text) * unit if re.fullmatch(r"\d+", text) else None


def _float_min(token: str, unit: float):
    text = _unquote(str(token).strip())
    return float(text) * unit if re.fullmatch(r"\d+(?:\.\d+)?", text) else None


def inner_budgets(doc: dict, job: dict) -> list:
    """Every (kind, minutes, source text) inside one job; minutes is None when
    the value is not a literal this module can read."""
    found: list = []
    envs = [doc.get("env") or {}, job.get("env") or {}]
    steps = job.get("steps") or []
    envs += [s.get("env") or {} for s in steps if isinstance(s, dict)]
    for env in envs:
        for key, unit in _BUDGET_UNIT_MIN.items():
            if key in env:
                found.append((key, _int_min(env[key], unit), f"env {key}: {env[key]}"))
    for step in steps:
        run = step.get("run") if isinstance(step, dict) else None
        if not isinstance(run, str):
            continue
        for line in _logical_lines(run):
            code = strip_shell_comment(line)
            if not code.strip():
                continue
            for m in _BUDGET_ASSIGN.finditer(code):
                found.append((m.group(1), _int_min(m.group(2), _BUDGET_UNIT_MIN[m.group(1)]),
                              m.group(0)))
            for m in _GO_TIMEOUT.finditer(code):
                found.append(("-timeout", go_duration_min(m.group(1)), m.group(0)))
            for m in _COREUTILS_TIMEOUT.finditer(code):
                found.append(("timeout", coreutils_duration_min(m.group(1)),
                              f"timeout {m.group(1)}"))
            for m in _FLAKE_RETRY.finditer(code):
                t = _FLAKE_TIMEOUT.search(m.group("args"))
                if t:
                    found.append(("ci_flake_retry --timeout", _float_min(t.group(1), 1 / 60),
                                  t.group(0)))
                else:
                    found.append(("ci_flake_retry default", FLAKE_RETRY_DEFAULT_MIN,
                                  "ci_flake_retry.py without --timeout "
                                  f"(DEFAULT_TIMEOUT_S = {ci_flake_retry.DEFAULT_TIMEOUT_S:g})"))
    return found


def _is_int_literal(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def timeout_problems(doc: dict, label: str) -> list[str]:
    problems = []
    for job_id, job in (doc.get("jobs") or {}).items():
        job = job or {}
        if "uses" in job:
            continue  # reusable-workflow call: its jobs are bounded in the called file
        cap = job.get("timeout-minutes")
        if cap is None:
            problems.append(
                f"{label}: job `{job_id}` has no job-level `timeout-minutes`, so it "
                f"inherits GitHub's 6-hour default. Add an integer cap; {HINT}.")
        elif not _is_int_literal(cap) or cap <= 0:
            problems.append(
                f"{label}: job `{job_id}` has `timeout-minutes: {cap!r}`; it must be a "
                f"positive integer literal (an expression is only known at run time); "
                f"{HINT}.")
    return problems


def coupling_problems(doc: dict, label: str) -> tuple[list[str], set]:
    problems, seen = [], set()
    jobs = doc.get("jobs") or {}
    for job_id, job in jobs.items():
        job = job or {}
        if "uses" in job:
            continue
        for kind, minutes, src in inner_budgets(doc, job):
            seen.add((label, job_id, kind))
            if minutes is None:
                if (label, job_id, src) not in UNREAD_OK:
                    problems.append(
                        f"{label}: job `{job_id}` holds `{src}`, whose value is not a "
                        f"literal this guard can read, so nothing checks it against the "
                        f"job's `timeout-minutes`. Write it as a literal, or list "
                        f"({label!r}, {job_id!r}, {src!r}) in UNREAD_OK with the reason.")
                continue
            target = BOUNDED_JOB.get((label, job_id, kind), job_id)
            cap = (jobs.get(target) or {}).get("timeout-minutes")
            if not _is_int_literal(cap):
                continue  # timeout_problems names that job already
            if not minutes < cap:
                where = "the job's" if target == job_id else f"job `{target}`'s"
                problems.append(
                    f"{label}: job `{job_id}` holds `{src}` ({minutes:g} min), which is "
                    f"not below {where} `timeout-minutes: {cap}`. The runner would "
                    f"kill the job before the inner budget can report; raise the cap "
                    f"or lower the budget together; {HINT}.")
    return problems, seen


# ── the rules over this checkout ──────────────────────────────────────────


def test_workflows_are_found() -> None:
    assert len(WORKFLOWS) > 10, f"found only {len(WORKFLOWS)} workflows under {WORKFLOW_DIR}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_job_has_a_literal_timeout(path: Path) -> None:
    problems = timeout_problems(load_workflow(path), path.name)
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_inner_budgets_fit_inside_the_job_timeout(path: Path) -> None:
    problems, _ = coupling_problems(load_workflow(path), path.name)
    assert not problems, "\n".join(problems)


def floor_problems(doc: dict, label: str) -> list[str]:
    problems = []
    for job_id, job in (doc.get("jobs") or {}).items():
        cap = (job or {}).get("timeout-minutes")
        if _is_int_literal(cap) and cap < MIN_CAP:
            problems.append(
                f"{label}: job `{job_id}` has `timeout-minutes: {cap}`, below "
                f"{MIN_CAP} — the smallest cap the report does not flag for a job "
                f"that takes any time (MIN_CAP in scripts/tools/dx/workflow_timeouts.py). "
                f"The floor holds for every job; {HINT}.")
    return problems


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_cap_is_at_least_the_formula_minimum(path: Path) -> None:
    problems = floor_problems(load_workflow(path), path.name)
    assert not problems, "\n".join(problems)


def test_the_coupling_rule_still_finds_its_anchors() -> None:
    seen: set = set()
    for path in WORKFLOWS:
        seen |= coupling_problems(load_workflow(path), path.name)[1]
    missing = sorted(ANCHORS - seen)
    assert not missing, (
        "the coupling rule no longer finds these inner budgets — renamed, moved "
        "or reworded? Update the patterns in this module rather than the anchor "
        f"list, unless the budget is really gone: {missing}")


# ── the rules go red on a planted violation ───────────────────────────────


def _copy(tmp_path: Path, name: str) -> Path:
    dst = tmp_path / name
    dst.write_text((WORKFLOW_DIR / name).read_text(encoding="utf-8"), encoding="utf-8")
    return dst


def _rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutation anchor {old!r} is not unique in {path.name}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_missing_timeout_goes_red(tmp_path: Path) -> None:
    wf = _copy(tmp_path, "commitlint.yaml")
    assert not timeout_problems(load_workflow(wf), wf.name)
    doc = load_workflow(wf)
    cap = doc["jobs"]["commitlint"]["timeout-minutes"]
    _rewrite(wf, f"    timeout-minutes: {cap}\n", "")
    problems = timeout_problems(load_workflow(wf), wf.name)
    assert len(problems) == 1 and "`commitlint`" in problems[0]
    assert "make workflow-timeouts" in problems[0]


@pytest.mark.parametrize("value", ["${{ inputs.cap }}", "0", "true", "'20'"])
def test_non_literal_timeout_goes_red(tmp_path: Path, value: str) -> None:
    wf = _copy(tmp_path, "commitlint.yaml")
    cap = load_workflow(wf)["jobs"]["commitlint"]["timeout-minutes"]
    _rewrite(wf, f"    timeout-minutes: {cap}\n", f"    timeout-minutes: {value}\n")
    problems = timeout_problems(load_workflow(wf), wf.name)
    assert len(problems) == 1 and "positive integer literal" in problems[0]


def test_reusable_workflow_call_is_skipped() -> None:
    doc = {"jobs": {"call": {"uses": "./.github/workflows/x.yaml"}}}
    assert timeout_problems(doc, "x") == []


@pytest.mark.parametrize("name,old,new", [
    ("bench-workload-effect.yaml", 'BUDGET_MIN: "100"', 'BUDGET_MIN: "120"'),
    ("bench-aa-noise-experiment.yaml", "BUDGET_S=3000", "BUDGET_S=3600"),
    ("bench-xmachine-aa-experiment.yaml", "BUDGET_S=1200", "BUDGET_S=1800"),
    ("nightly-race.yaml", "-short -timeout=30m -json", "-short -timeout=1h -json"),
    ("weekly-clock-shift.yaml", "--timeout 5400 -- go", "--timeout 18000 -- go"),
    ("weekly-clock-shift.yaml", "-count=1 -timeout 60m ./...", "-count=1 -timeout 300m ./..."),
    ("bench-probe-write-latency.yaml", "-test.timeout=25m", "-test.timeout=30m"),
])
def test_budget_at_or_over_the_cap_goes_red(tmp_path: Path, name, old, new) -> None:
    wf = _copy(tmp_path, name)
    assert not coupling_problems(load_workflow(wf), wf.name)[0]
    _rewrite(wf, old, new)
    problems = coupling_problems(load_workflow(wf), wf.name)[0]
    assert len(problems) == 1, problems
    assert "not below" in problems[0]


def test_lowering_the_cap_under_a_budget_goes_red(tmp_path: Path) -> None:
    wf = _copy(tmp_path, "bench-workload-effect.yaml")
    _rewrite(wf, "    timeout-minutes: 120\n", "    timeout-minutes: 90\n")
    problems = coupling_problems(load_workflow(wf), wf.name)[0]
    assert len(problems) == 1 and "BUDGET_MIN" in problems[0]


@pytest.mark.parametrize("text,expected", [
    ("go test ./... -timeout=30m", [("-timeout", 30.0)]),
    ("go test -timeout 1h ./...", [("-timeout", 60.0)]),
    ("./bin.test -test.timeout=900s", [("-timeout", 15.0)]),
    ("bash w.sh \\\n  -count=6 \\\n  -timeout=15m \\\n  ./...", [("-timeout", 15.0)]),
    ("npm ci --fetch-retry-mintimeout=5000", []),
    ("pytest --timeout=300 tests/", []),
    ("BUDGET_S=1200   # 20 min", [("BUDGET_S", 20.0)]),
    ("# -timeout=99m in a comment", []),
    ("python3 ci_flake_retry.py --timeout 5400 -- go test -timeout 60m ./...",
     [("-timeout", 60.0), ("ci_flake_retry --timeout", 90.0)]),
    # #5018 review: the spellings the first version did not read.
    ('go test -timeout="30m" ./...', [("-timeout", 30.0)]),
    ("go test -timeout '45m' ./...", [("-timeout", 45.0)]),
    ("go test -timeout 1h30m ./...", [("-timeout", 90.0)]),
    ("go test -timeout=90s ./...", [("-timeout", 1.5)]),
    ("go test ./... -timeout=$T", [("-timeout", None)]),
    ('go test ./... -timeout "${T}"', [("-timeout", None)]),
    ("timeout 300 make test", [("timeout", 5.0)]),
    ("cd x && timeout -k 10 25m ./run.sh", [("timeout", 25.0)]),
    ("FOO=1 timeout --signal=KILL 2h ./run.sh", [("timeout", 120.0)]),
    ("timeout $LIMIT ./run.sh", [("timeout", None)]),
    ('echo "the job timeout before the run"', []),
    ("BUDGET_S=$((40 * 60))", [("BUDGET_S", None)]),
    ("go test ./... # -timeout=99m", []),
    ('echo "#1" && go test -timeout=5m ./...', [("-timeout", 5.0)]),
    ("python3 ci_flake_retry.py -- go test ./...",
     [("ci_flake_retry default", FLAKE_RETRY_DEFAULT_MIN)]),
    ("python3 ci_flake_retry.py --timeout $X -- go test ./...",
     [("ci_flake_retry --timeout", None)]),
])
def test_inner_budget_spellings(text: str, expected: list) -> None:
    got = [(k, m) for k, m, _ in inner_budgets({}, {"steps": [{"run": text}]})]
    assert sorted(got, key=repr) == sorted(expected, key=repr)


def test_budget_env_from_an_expression_is_unread() -> None:
    job = {"steps": [{"env": {"BUDGET_MIN": "${{ inputs.budget }}"}, "run": "true"}]}
    assert [(k, m) for k, m, _ in inner_budgets({}, job)] == [("BUDGET_MIN", None)]


def test_an_unread_value_goes_red() -> None:
    doc = {"jobs": {"j": {"timeout-minutes": 20,
                          "steps": [{"run": "go test -timeout=$T ./..."}]}}}
    problems = coupling_problems(doc, "w.yaml")[0]
    assert len(problems) == 1 and "UNREAD_OK" in problems[0]


def test_flake_retry_default_is_read_from_the_script() -> None:
    assert FLAKE_RETRY_DEFAULT_MIN == ci_flake_retry.DEFAULT_TIMEOUT_S / 60


def test_dropping_the_flake_retry_timeout_falls_back_to_the_script_default(
        tmp_path: Path) -> None:
    """ci.yml's Go legs: without `--timeout` the script's own default applies
    and is held against the cap like a written value — red as soon as the cap
    is not above it (#5018 review: at the time it was 30 min under a 25 cap)."""
    wf = _copy(tmp_path, "ci.yml")
    assert not coupling_problems(load_workflow(wf), wf.name)[0]
    text = wf.read_text(encoding="utf-8")
    assert text.count("ci_flake_retry.py\" --timeout 1080 --") == 2
    wf.write_text(text.replace("ci_flake_retry.py\" --timeout 1080 --",
                               "ci_flake_retry.py\" --"), encoding="utf-8")
    doc = load_workflow(wf)
    legs = ("go-tests-threshold-exporter", "go-tests-tenant-api")
    for leg in legs:
        kinds = {(k, m) for k, m, _ in inner_budgets(doc, doc["jobs"][leg])}
        assert ("ci_flake_retry default", FLAKE_RETRY_DEFAULT_MIN) in kinds
    at_default = int(FLAKE_RETRY_DEFAULT_MIN)
    for leg in legs:
        doc["jobs"][leg]["timeout-minutes"] = at_default
    problems = coupling_problems(doc, wf.name)[0]
    assert len(problems) == 2 and all("DEFAULT_TIMEOUT_S" in p for p in problems)


@pytest.mark.parametrize("cap,red", [(MIN_CAP, False), (MIN_CAP - 5, True), (5, True)])
def test_a_cap_under_the_formula_minimum_goes_red(tmp_path: Path, cap: int, red: bool) -> None:
    wf = _copy(tmp_path, "commitlint.yaml")
    old = load_workflow(wf)["jobs"]["commitlint"]["timeout-minutes"]
    _rewrite(wf, f"    timeout-minutes: {old}\n", f"    timeout-minutes: {cap}\n")
    problems = floor_problems(load_workflow(wf), wf.name)
    assert bool(problems) is red
