"""The Go build cache has one writer and one shape (#4224 round 2, A1).

setup-go's cache keys on go.sum alone and never saves a key that exists, so
every job restored the build cache of the day go.sum last changed and rebuilt
every Go change since then (~131 s per Python shard). The fix is
.github/actions/go-build-cache (restore only, keyed on what the build reads)
plus go-build-cache.yaml (the one writer, on push to main). Held here:

  * a pull_request job that BUILDS this repo's Go binaries and does not run
    `go test` uses the composite and no `actions/setup-go` of its own.
    "Builds" is read from the job: a `run:` that calls scripts/ops/go_build.sh,
    `make` with a target whose recipe calls $(GO_BUILD) (read from the
    Makefile), a with_da_binaries.sh / with_admin_config_tools.sh wrapper, or
    VIBE_TEST_GO_BINARIES=build in its env.
    ⚠️ A job that builds only through something it does not name (the lint
    job's pre-commit hooks call the wrappers) is outside that reading; the
    second rule still keeps it off the stale cache.
  * no pull_request workflow turns setup-go's cache on explicitly
    (`cache: true`) — that is the go.sum-only key that went stale.
    `go test` / bench jobs are not ruled: `-race` and test binaries compile to
    other entries, and the bench jobs keep their own caches on purpose.
  * the composite turns setup-go's cache off, only restores, and its key is
    the git object ids (`git rev-parse HEAD:<path>`) of go_build.sh and of
    every module tree the Makefile's $(GO_BUILD) recipes build — never
    `hashFiles()`, which reads the files and so makes every `_test.go` an
    input of the path-traced jobs (backtest went red on exactly that).
  * the warm workflow runs on push to main (its jobs guarded by
    `if: github.ref == 'refs/heads/main'`, since a manual run may pick any
    branch), builds every package a $(GO_BUILD)
    recipe builds,
    saves under the composite's key and paths, and is the only workflow that
    saves under that key.

Not shown here: that GitHub restores what this models, or that the restore
is faster than the build. That is measured on the runs after the merge.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
COMPOSITE = "./.github/actions/go-build-cache"
ACTION_FILE = ROOT / ".github" / "actions" / "go-build-cache" / "action.yml"
WARM = "go-build-cache.yaml"


def _load(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path.name}: not a YAML mapping"
    return data


def _triggers(wf: dict) -> set[str]:
    on = wf.get("on", wf.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    return set(on or {})


def _workflows() -> list[Path]:
    found = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
    assert found, f"no workflow under {WORKFLOWS}"
    return found


def go_build_targets(makefile: str) -> dict[str, set[tuple[str, str]]]:
    """{target: {(module dir, package)}} for every Makefile target whose
    recipe calls $(GO_BUILD). PURE."""
    out: dict[str, set[tuple[str, str]]] = {}
    target = None
    for line in makefile.splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+):(?!=)", line)
        if m:
            target = m.group(1)
            continue
        m = re.search(r"\$\(GO_BUILD\)\s+(\S+)\s+(\S+)", line)
        if line.startswith("\t") and m and target:
            out.setdefault(target, set()).add((m.group(1), m.group(2)))
    return out


TARGETS = go_build_targets((ROOT / "Makefile").read_text(encoding="utf-8"))


def _uses(step: dict) -> str:
    return str(step.get("uses", ""))


def builds_go(job: dict, targets) -> bool:
    """The job builds this repo's Go binaries, read from what it names. PURE."""
    steps = job.get("steps") or []
    text = "\n".join(str(s.get("run", "")) for s in steps)
    envs = [job.get("env") or {}, *[(s.get("env") or {}) for s in steps]]
    if "go_build.sh" in text:
        return True
    if re.search(r"with_(da_[a-z]+|admin_config_tools)\.sh", text):
        return True
    if any(str(e.get("VIBE_TEST_GO_BINARIES")) == "build" for e in envs):
        return True
    return any(re.search(rf"\bmake\b[^\n]*(?<![\w-]){re.escape(t)}(?![\w-])", text)
               for t in targets)


def job_problems(where: str, job: dict, targets) -> list[str]:
    """Problems with one pull_request job; [] when sound. PURE."""
    steps = job.get("steps") or []
    out = []
    for s in steps:
        if _uses(s).startswith("actions/setup-go") and (s.get("with") or {}).get("cache") is True:
            out.append(f"{where}: `actions/setup-go` with `cache: true` — its key is "
                       f"go.sum alone and never refreshes; use {COMPOSITE}")
    text = "\n".join(str(s.get("run", "")) for s in steps)
    if re.search(r"\bgo test\b", text) or not builds_go(job, targets):
        return out
    if not any(_uses(s) == COMPOSITE for s in steps):
        out.append(f"{where}: builds this repo's Go binaries without {COMPOSITE}")
    if any(_uses(s).startswith("actions/setup-go") for s in steps):
        out.append(f"{where}: a builder job sets up Go itself next to {COMPOSITE}")
    return out


def _pr_jobs():
    for path in _workflows():
        wf = _load(path)
        if "pull_request" not in _triggers(wf):
            continue
        for name, job in (wf.get("jobs") or {}).items():
            yield f"{path.name}:{name}", job


def test_the_makefile_reading_sees_the_builders() -> None:
    # Anchors the population: a regex that matched nothing would leave
    # builds_go() reading only the other signals, and the warm-workflow test
    # comparing against an empty set.
    assert {"da-guard-build", "da-read-build", "da-crdecode-build",
            "tenant-api-build"} <= set(TARGETS), TARGETS


def test_pull_request_builder_jobs_use_the_composite() -> None:
    jobs = list(_pr_jobs())
    builders = [w for w, j in jobs if builds_go(j, TARGETS)]
    assert len(builders) >= 5, builders  # the scan sees the builders at all
    problems = [p for w, j in jobs for p in job_problems(w, j, TARGETS)]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("job, expected", [
    ({"steps": [{"uses": "actions/setup-go@v6", "with": {"cache": True}},
                {"run": "make da-guard-build"}]}, 3),  # stale cache, no composite, own Go
    ({"steps": [{"uses": "actions/setup-go@v6"},
                {"run": "sh scripts/ops/go_build.sh a b c"}]}, 2),
    ({"steps": [{"run": "bash scripts/ops/with_da_binaries.sh x"}]}, 1),  # no composite
    ({"env": {"VIBE_TEST_GO_BINARIES": "build"}, "steps": [{"run": "pytest"}]}, 1),
    ({"steps": [{"uses": COMPOSITE}, {"run": "make da-read-build"}]}, 0),
    ({"steps": [{"uses": "actions/setup-go@v6"},
                {"run": "go test -race ./..."}]}, 0),          # go test: not ruled
    ({"steps": [{"uses": "actions/setup-go@v6", "with": {"cache": True}},
                {"run": "go test ./..."}]}, 1),                # but never cache: true
    ({"steps": [{"run": "make da-guard-build-extra"}]}, 0),    # not a target
], ids=["stale-and-own", "own-setup-go", "wrapper-no-composite", "env-build",
        "sound", "go-test", "go-test-cache-true", "other-target"])
def test_the_job_rule_can_fail(job, expected) -> None:
    targets = {"da-guard-build": {("a", "./cmd/a")}, "da-read-build": {("b", ".")}}
    assert len(job_problems("w.yml:j", job, targets)) == expected


def _composite() -> dict:
    return _load(ACTION_FILE)


def _module_dirs() -> set[str]:
    return {d for pairs in TARGETS.values() for d, _pkg in pairs}


def composite_problems(action: dict, module_dirs) -> list[str]:
    """Problems with the composite; [] when sound. PURE."""
    steps = (action.get("runs") or {}).get("steps") or []
    out = []
    go = [s for s in steps if _uses(s).startswith("actions/setup-go")]
    if len(go) != 1 or (go[0].get("with") or {}).get("cache") is not False:
        out.append("the composite must set up Go once with `cache: false`")
    if any(_uses(s).startswith(("actions/cache@", "actions/cache/save")) for s in steps):
        out.append("the composite saves a cache; only go-build-cache.yaml may")
    if not any(_uses(s).startswith("actions/cache/restore") for s in steps):
        out.append("the composite restores nothing")
    key_text = "\n".join(str(s.get("run", "")) for s in steps)
    if "hashFiles(" in "\n".join(yaml.safe_dump(s) for s in steps):
        out.append("the key uses hashFiles(), which reads every file it hashes "
                   "and so turns them into inputs of the path-traced jobs")
    hashed = set(re.findall(r"HEAD:(\S+)", key_text))
    need = {"scripts/ops/go_build.sh", *module_dirs}
    missing = sorted(n for n in need
                     if not any(n == h or n.startswith(h.rstrip("/") + "/") for h in hashed))
    if missing:
        out.append(f"the cache key does not hash {missing} — a change there "
                   f"would restore a build of another tree as an exact hit")
    return out


def test_the_composite_restores_a_key_of_what_the_build_reads() -> None:
    problems = composite_problems(_composite(), _module_dirs())
    assert not problems, "\n".join(problems)


def test_the_composite_rule_can_fail() -> None:
    action = _composite()
    dirs = _module_dirs()
    for mutate, why in [
        (lambda s: s.replace("cache: false", "cache: true"), "setup-go cache on"),
        (lambda s: s.replace("HEAD:scripts/ops/go_build.sh", ""), "flags not hashed"),
        (lambda s: s.replace("HEAD:components/da-read ", ""), "a module's tree"),
        (lambda s: s.replace("${sources}", "${{ hashFiles('**/*.go') }}"), "hashFiles reads"),
        (lambda s: s.replace("actions/cache/restore@", "actions/cache@"), "saves"),
    ]:
        text = mutate(ACTION_FILE.read_text(encoding="utf-8"))
        assert text != ACTION_FILE.read_text(encoding="utf-8"), why
        assert composite_problems(yaml.safe_load(text), dirs), why
    assert not composite_problems(action, dirs)


def warm_problems(wf: dict, targets) -> list[str]:
    """Problems with the warm workflow; [] when sound. PURE."""
    out = []
    on = wf.get("on", wf.get(True)) or {}
    branches = ((on.get("push") or {}) if isinstance(on, dict) else {}).get("branches")
    if branches != ["main"] or "pull_request" in _triggers(wf):
        out.append("the writer must run on push to main and never on a PR")
    if any(str(j.get("if", "")).strip() != "github.ref == 'refs/heads/main'"
           for j in (wf.get("jobs") or {}).values()):
        out.append("every writer job must be `if: github.ref == 'refs/heads/main'` — "
                   "a workflow_dispatch on another branch would save a cache main "
                   "never restores and the cleanup never deletes")
    steps = [s for j in (wf.get("jobs") or {}).values() for s in (j.get("steps") or [])]
    ids = [s.get("id") for s in steps if _uses(s) == COMPOSITE]
    if len(ids) != 1 or not ids[0]:
        out.append(f"the writer must use {COMPOSITE} once, with an `id`")
        return out
    sid = ids[0]
    text = "\n".join(str(s.get("run", "")) for s in steps)
    built = {pkg for t, pkgs in targets.items()
             if re.search(rf"\bmake\b[^\n]*(?<![\w-]){re.escape(t)}(?![\w-])", text)
             for pkg in pkgs}
    unbuilt = sorted({pkg for pkgs in targets.values() for pkg in pkgs} - built)
    if unbuilt:
        out.append(f"the writer does not build {unbuilt}: a job building them "
                   f"would compile them on every run")
    saves = [s for s in steps if _uses(s).startswith("actions/cache/save")]
    if len(saves) != 1 or (saves[0].get("with") or {}) != {
            "path": f"${{{{ steps.{sid}.outputs.paths }}}}",
            "key": f"${{{{ steps.{sid}.outputs.key }}}}"}:
        out.append("the writer must save once, under the composite's key and paths")
    return out


def test_the_warm_workflow_writes_what_the_builders_restore() -> None:
    problems = warm_problems(_load(WORKFLOWS / WARM), TARGETS)
    assert not problems, "\n".join(problems)


def test_the_warm_rule_can_fail() -> None:
    sound = _load(WORKFLOWS / WARM)
    targets = TARGETS
    assert not warm_problems(sound, targets)
    on_pr = dict(sound, on={"pull_request": {}, "push": {"branches": ["main"]}})
    assert warm_problems(on_pr, targets)
    assert warm_problems(sound, {**targets, "new-build": {("components/x", "./cmd/x")}})
    unguarded = {**sound, "jobs": {k: {kk: vv for kk, vv in j.items() if kk != "if"}
                                   for k, j in sound["jobs"].items()}}
    assert warm_problems(unguarded, targets)
    text = (WORKFLOWS / WARM).read_text(encoding="utf-8")
    assert warm_problems(yaml.safe_load(
        text.replace("outputs.key }}\n", "outputs.key }}-x\n")), targets)


def test_only_the_warm_workflow_saves_under_the_composite_key() -> None:
    writers = []
    for path in _workflows():
        wf = _load(path)
        for job in (wf.get("jobs") or {}).values():
            steps = job.get("steps") or []
            ids = {s.get("id") for s in steps if _uses(s) == COMPOSITE and s.get("id")}
            for s in steps:
                key = str((s.get("with") or {}).get("key", ""))
                if any(f"steps.{i}.outputs.key" in key for i in ids) or "go-build-" in key:
                    writers.append(path.name)
    assert writers == [WARM], writers


# ── An interrupted restore is not a miss (#4388) ────────────────────────────
# actions/cache/restore sets neither `cache-matched-key` nor `cache-hit` when
# the download or extraction fails (it logs a warning, then "Cache not
# found"), exactly as on a real miss. The composite tells them apart with a
# `lookup-only` lookup, retries once, and its verdict step decides; the
# writer alone builds cold when that also fails. Held below: the steps'
# wiring (read from action.yml) and what the verdict step does (it is run).
# Not shown here: that actions/cache behaves as modelled. That is measured
# in CI by injecting an interruption (SEGMENT_DOWNLOAD_TIMEOUT_MINS), not by
# this file.

def _restore_steps(action: dict) -> dict[str, dict]:
    steps = (action.get("runs") or {}).get("steps") or []
    return {str(s.get("id")): s for s in steps
            if _uses(s).startswith("actions/cache/restore")}


def _step(action: dict, sid: str) -> dict:
    steps = (action.get("runs") or {}).get("steps") or []
    return next((s for s in steps if s.get("id") == sid), {})


def _norm(expr) -> str:
    return re.sub(r"\s+", " ", str(expr or "")).strip()


def interruption_problems(action: dict) -> list[str]:
    """Problems with how the composite handles an interrupted restore. PURE."""
    out = []
    restores = _restore_steps(action)
    if set(restores) != {"restore", "lookup", "retry"}:
        return [f"the composite's restores are {sorted(restores)}; expected "
                f"restore, lookup and retry"]
    same = {k: v for k, v in (restores["restore"].get("with") or {}).items()}
    lookup_with = dict(restores["lookup"].get("with") or {})
    if str(lookup_with.pop("lookup-only", "")).lower() != "true":
        out.append("the lookup must be `lookup-only: true` (no second download)")
    if lookup_with != same:
        out.append("the lookup must ask for the restore's path, key and restore-keys")
    if (restores["retry"].get("with") or {}) != same:
        out.append("the retry must restore the restore's path, key and restore-keys")
    if _norm(restores["lookup"].get("if")) != "steps.restore.outputs.cache-matched-key == ''":
        out.append("the lookup must run exactly when the restore matched nothing")
    if _norm(restores["retry"].get("if")) != (
            "steps.restore.outputs.cache-matched-key == '' && "
            "steps.lookup.outputs.cache-matched-key != ''"):
        out.append("the retry must run exactly when the restore matched nothing "
                   "and the lookup found an entry")
    env = _step(action, "verdict").get("env") or {}
    want = {"RESTORED": "restore", "FOUND": "lookup", "RETRIED": "retry"}
    for var, sid in want.items():
        if _norm(env.get(var)) != f"${{{{ steps.{sid}.outputs.cache-matched-key }}}}":
            out.append(f"the verdict's {var} must be {sid}'s cache-matched-key")
    hit = _norm(((action.get("outputs") or {}).get("cache-hit") or {}).get("value"))
    if hit != "${{ steps.verdict.outputs.cache-hit }}":
        out.append("the composite's cache-hit must be the verdict's (a retried "
                   "restore is a hit too)")
    steps = (action.get("runs") or {}).get("steps") or []
    order = [s.get("id") for s in steps]
    if [i for i in order if i in {"restore", "lookup", "retry", "verdict"}] != [
            "restore", "lookup", "retry", "verdict"]:
        out.append("the steps must run restore, lookup, retry, verdict in that order")
    if "if" in _step(action, "verdict"):
        out.append("the verdict must always run (no `if:` of its own)")
    retry_at = order.index("retry") if "retry" in order else len(order)
    cleans = [s for s in steps[:retry_at] if "go clean -cache -modcache" in str(s.get("run", ""))
              and _norm(s.get("if")) == _norm(restores["retry"].get("if"))]
    if not cleans:
        out.append("the caches must be emptied just before the retry, on the retry's "
                   "condition (a failed extraction leaves read-only files)")
    unr = _norm(((action.get("outputs") or {}).get("unrestorable") or {}).get("value"))
    if unr != "${{ steps.verdict.outputs.unrestorable }}":
        out.append("the composite must output the verdict's unrestorable entry")
    default = ((action.get("inputs") or {}).get("on-interrupted") or {}).get("default")
    if default != "fail":
        out.append("on-interrupted must default to fail: a builder job does not "
                   "fall back to fetching every module")
    return out


def test_the_composite_tells_an_interrupted_restore_from_a_miss() -> None:
    problems = interruption_problems(_composite())
    assert not problems, "\n".join(problems)


def test_the_interruption_rule_can_fail() -> None:
    text = ACTION_FILE.read_text(encoding="utf-8")
    assert not interruption_problems(yaml.safe_load(text))
    for old, new, why in [
        ("        lookup-only: true\n", "", "the lookup downloads"),
        ("      if: steps.restore.outputs.cache-matched-key == ''\n", "", "lookup always"),
        ("      id: retry\n      if: steps.restore.outputs.cache-matched-key == '' && "
         "steps.lookup.outputs.cache-matched-key != ''",
         "      id: retry\n      if: steps.restore.outputs.cache-matched-key == ''",
         "retry on a real miss"),
        ("      if: steps.restore.outputs.cache-matched-key == '' && "
         "steps.lookup.outputs.cache-matched-key != ''\n      shell: bash\n      run: go clean",
         "      if: steps.restore.outputs.cache-matched-key == ''\n      shell: bash\n      run: go clean",
         "clean on a real miss"),
        ("RETRIED: ${{ steps.retry.outputs", "RETRIED: ${{ steps.restore.outputs", "verdict"),
        ("value: ${{ steps.verdict.outputs.cache-hit }}",
         "value: ${{ steps.restore.outputs.cache-hit }}", "a retried hit reads as a miss"),
        ("    default: fail\n", "    default: build\n", "falls back by default"),
        ("      id: retry\n", "      id: again\n", "no retry step"),
        ("      run: go clean -cache -modcache\n", "      run: true\n", "no clean before retry"),
        ("    - name: Go cache restore verdict\n      id: verdict\n",
         "    - name: Go cache restore verdict\n      id: verdict\n      if: success()\n",
         "verdict gated"),
        ("value: ${{ steps.verdict.outputs.unrestorable }}", "value: ''", "no unrestorable"),
    ]:
        assert text.count(old) == 1, why
        assert interruption_problems(yaml.safe_load(text.replace(old, new))), why


def test_the_interruption_rule_sees_the_step_order() -> None:
    action = _composite()
    steps = action["runs"]["steps"]
    ids = [s.get("id") for s in steps]
    v, r = ids.index("verdict"), ids.index("retry")
    moved = list(steps)
    moved[v], moved[r] = moved[r], moved[v]
    assert interruption_problems({**action, "runs": {**action["runs"], "steps": moved}})


def writer_problems(wf: dict) -> list[str]:
    """The writer deletes an unrestorable entry before it saves. PURE."""
    steps = [s for j in (wf.get("jobs") or {}).values() for s in (j.get("steps") or [])]
    sid = next((s.get("id") for s in steps if _uses(s) == COMPOSITE), None)
    save = next((i for i, s in enumerate(steps)
                 if _uses(s).startswith("actions/cache/save")), None)
    want_if = f"steps.{sid}.outputs.unrestorable != ''"
    deletes = [i for i, s in enumerate(steps)
               if _norm(s.get("if")) == want_if and "gh cache delete" in str(s.get("run", ""))
               and f"steps.{sid}.outputs.unrestorable" in str((s.get("env") or {}).values())]
    if not deletes or save is None or not min(deletes) < save:
        return ["the writer must delete the unrestorable entry before it saves: a "
                "save cannot overwrite the exact key, and the cleanup keeps it"]
    return []


def test_the_writer_deletes_an_unrestorable_entry_before_saving() -> None:
    text = (WORKFLOWS / WARM).read_text(encoding="utf-8")
    assert not writer_problems(yaml.safe_load(text))
    for old, new in [
        ("        if: steps.go.outputs.unrestorable != ''\n", ""),
        ('          if gh cache delete --repo "$GITHUB_REPOSITORY" "$BROKEN"',
         '          if echo --repo "$GITHUB_REPOSITORY" "$BROKEN"'),
    ]:
        assert text.count(old) == 1, old
        assert writer_problems(yaml.safe_load(text.replace(old, new))), old


def test_only_the_writer_builds_on_an_interrupted_restore() -> None:
    # The writer must, or a broken entry would fail the one run that can
    # replace it; a builder job must not, or the interruption is silent again.
    chosen = {}
    for path in _workflows():
        for name, job in (_load(path).get("jobs") or {}).items():
            for s in job.get("steps") or []:
                if _uses(s) == COMPOSITE:
                    mode = (s.get("with") or {}).get("on-interrupted", "fail")
                    chosen.setdefault(mode, []).append(f"{path.name}:{name}")
    assert chosen.get("build") == [f"{WARM}:warm"], chosen
    assert set(chosen) <= {"fail", "build"}, chosen


def _run_verdict(tmp_path: Path, **env: str):
    """Run the composite's verdict step as the runner would. Returns
    (rc, stdout, GITHUB_OUTPUT, the `go` calls)."""
    import os
    import shutil
    import subprocess

    # Resolved, never the bare name: on Windows a bare `bash` is WSL's
    # (tests/shared/test_platform_fs.py).
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not on PATH")
    script = _step(_composite(), "verdict")["run"]
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    calls = tmp_path / "go.calls"
    fake_go = bindir / "go"
    fake_go.write_text(f'#!/bin/sh\necho "$*" >> "{calls}"\n', encoding="utf-8")
    fake_go.chmod(0o755)
    out = tmp_path / "github_output"
    out.write_text("", encoding="utf-8")
    full = {"PATH": f"{bindir}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out),
            "KEY": "go-build-Linux-1.26-abc", "RESTORED": "", "FOUND": "",
            "RETRIED": "", "ON_INTERRUPTED": "fail", **env}
    proc = subprocess.run([bash, "-c", script], env=full, capture_output=True,
                          text=True, encoding="utf-8", check=False, timeout=60)
    go_calls = calls.read_text(encoding="utf-8") if calls.exists() else ""
    return proc.returncode, proc.stdout, out.read_text(encoding="utf-8"), go_calls


K = "go-build-Linux-1.26-abc"
OLD = "go-build-Linux-1.26-old"


@pytest.mark.parametrize("env, rc, hit, cleans, says", [
    ({"RESTORED": K}, 0, "true", False, "Restored"),
    ({"RESTORED": OLD}, 0, "false", False, "Restored"),
    ({}, 0, "false", True, "building cold"),                       # a real miss
    ({"FOUND": OLD, "RETRIED": OLD}, 0, "false", False, "::warning"),
    ({"FOUND": K, "RETRIED": K}, 0, "true", False, "::warning"),
    ({"FOUND": OLD}, 1, None, False, "::error"),                   # twice: fail
    ({"FOUND": OLD, "ON_INTERRUPTED": "build"}, 0, "false", True, "::warning"),
    ({"ON_INTERRUPTED": "maybe"}, 2, None, False, "::error"),
], ids=["exact", "prefix", "miss", "retried-prefix", "retried-exact",
        "interrupted-fail", "interrupted-build", "bad-mode"])
def test_the_verdict(tmp_path, env, rc, hit, cleans, says) -> None:
    got_rc, stdout, output, go_calls = _run_verdict(tmp_path, **env)
    assert got_rc == rc, stdout
    assert says in stdout, stdout
    unrestorable = (f"unrestorable={env['FOUND']}\n"
                    if rc == 0 and env.get("FOUND") and not env.get("RETRIED") else "")
    assert output == ("" if hit is None else f"{unrestorable}cache-hit={hit}\n")
    assert ("clean -cache -modcache" in go_calls) == cleans, go_calls
