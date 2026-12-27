"""#2901（ADR-203 §3、§5、§6）：產生器容器的服務程式，真的起服務、走 Unix
socket 打請求。

- 判定：寫入後的整棵樹以服務判出的 rc 與 findings，與 CLI
  ``generate-routes --validate --strict`` 對同一棵樹跑出的相同（每個 findings
  fixture 各一筆，含會擋下的）。
- 拒收該筆（HTTP 200、``result: rejected``）：期限（判定中到期時子孫程序一併
  結束）、排隊中到期、佇列滿、記憶體上限、沒有完整結果、git 讀兩次都失敗。
- 容器不可用（503）：判定要跑的外部程式沒跑成（``tool_fault``，#3862；故障
  注入矩陣在 ``test_gsvc_tool_fault_matrix.py``）、產生器比 policy 要求的舊、
  部署端 policy 檔不可用；每次判定都重查。
- git 讀取失敗重試一次；只實體化一般檔（100644／100755），symlink、gitlink
  等其他 mode 一律判 not_regular_file（#2981）。
- 快取：同一棵樹只改一個檔時，只解析那個檔。
- fork 時常駐程序只有一個執行緒；socket 權限 0600；HTTP 大小與格式錯誤。

Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _grar_findings_cases as cases  # noqa: E402
import _gsvc_harness as h  # noqa: E402
import test_confd_filename_canary_matrix as fm  # noqa: E402  (#3961: its shown_file recorder)
from _platform_fs import symlink_or_skip  # noqa: E402

import _gsvc_child  # noqa: E402
import _gsvc_proto  # noqa: E402
import _lib_parse_cache as pc  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="fork + pidfd + /proc: Linux only")

FIXTURES = sorted(cases.FIXTURES)
EXTRA = cases._tenant("zz-extra")


def _split(fixture: str) -> tuple[dict, str]:
    """(base files, the file sent as a write) for *fixture*."""
    files = dict(cases.FIXTURES[fixture])
    last = sorted(files)[-1]
    del files[last]
    return files, last


def _credential_scoped(rec: dict, write: str) -> dict:
    """*rec* (a CLI finding) as the container reports it when the write
    changes *write* only: a credential finding in another file becomes the
    NOTICE ``_grar_parse.credential_findings`` gives outside its scope."""
    if not rec["kind"].startswith("credential_") or rec["file"] == write:
        return rec
    message = (rec["message"].replace("ERROR (credential):", "NOTICE (credential):", 1)
               + " (not refused here: this write does not change that file)")
    return dict(rec, blocks="never", severity="note", message=message)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("gsvc")
    bin_dir = tmp / "bin"
    repo = h.init_repo(tmp / "repo")
    commits = {}
    for fx in FIXTURES:
        base, _write = _split(fx)
        commits[fx] = h.commit_tree(repo, base)
        commits[fx + "+extra"] = h.commit_tree(
            repo, {**cases.FIXTURES[fx], "zz-extra.yaml": EXTRA})
    fork_log = tmp / "forks.log"
    prelude = (
        "import threading\n"
        "_real_fork = os.fork\n"
        "def _logged_fork():\n"
        f"    with open({str(fork_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "        fh.write(f'{threading.active_count()}\\n')\n"
        "    return _real_fork()\n"
        "os.fork = _logged_fork\n")
    svc = h.Service(tmp / "svc", repo, bin_dir=bin_dir, prelude=prelude)
    yield {"tmp": tmp, "bin": bin_dir, "repo": repo, "commits": commits,
           "svc": svc, "fork_log": fork_log}
    svc.stop()


def _jobs_empty(svc, timeout: float = 30.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not list((svc.work / "jobs").iterdir()):
            return True
        time.sleep(0.05)
    return False


def _until(pred, what: str, timeout: float = 60.0) -> None:
    """Wait for a state instead of sleeping for it: a fixed sleep is a bet on
    the host's speed (#3015)."""
    end = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > end:
            raise AssertionError(f"never reached: {what}")
        time.sleep(0.05)


def _norm(doc: dict, *dirs: Path) -> tuple:
    text = json.dumps(doc["findings"], sort_keys=True)
    for d in dirs:
        text = text.replace(str(d), "<DIR>")
    return doc["exit_code"], text


# ── verdicts equal the CLI's ─────────────────────────────────────────────

@pytest.mark.parametrize("fixture", FIXTURES)
def test_verdict_equals_the_cli_on_the_written_tree(world, tmp_path, fixture):
    svc = world["svc"]
    _base, write = _split(fixture)
    status, doc = svc.validate(world["commits"][fixture], [
        {"path": write, "content_b64": h.b64(cases.FIXTURES[fixture][write])}])
    assert status == 200, doc
    tree = h.write_tree(tmp_path / "conf.d", cases.FIXTURES[fixture])
    rc, cli = h.run_cli(tree, world["bin"], tmp_path / "f.json")
    # ADR-205 §5: the CLI's `--validate` also prints the shared key verdict
    # (`key_*`); the container does not run it inside the generator — it
    # judges the keys itself, in `key_verdict`. So the generator's verdict
    # is the CLI's without it: when only `key_*` findings block (#3016),
    # the generator alone passes.
    # #1560 ⑤-b: the container judges credentials written out only in the
    # files the write changes (`credential_scope`); in another file the
    # CLI's ERROR is the container's NOTICE, which blocks nothing.
    cli = dict(cli, findings=[_credential_scoped(r, write) for r in cli["findings"]])
    blocking = [r for r in cli["findings"] if r["blocks"] in ("always", "validate", "strict")]
    if blocking and all(r["kind"].startswith("key_") for r in blocking):
        rc, cli = 0, dict(cli, exit_code=0)
    assert doc["rc"] == rc
    assert doc["result"] == ("pass" if rc == 0 else "findings")
    assert not [r for r in doc["findings"]["findings"] if r["kind"].startswith("key_")]
    cli = dict(cli, findings=[r for r in cli["findings"] if not r["kind"].startswith("key_")])
    assert _norm(doc["findings"], Path(doc["findings"]["config_dir"])) \
        == _norm(cli, tree)
    assert doc["validated"] == {
        "base_commit": world["commits"][fixture], "policy_sha256": None,
        "files": [{"path": write, "sha256": hashlib.sha256(
            cases.FIXTURES[fixture][write].encode()).hexdigest()}]}


def test_the_service_never_relays_alertmanagers_reason(world):
    """#3703：服務跑的判定不會打開 `--show-loader-reason`——它的 argv 是固定的
    （`_gsvc_child._judge`），請求帶不進旗標。一個只有 Alertmanager 的 loader
    拒收、理由會引出值的寫入：結果是 findings、rc 1，回給 tenant-api 的整份
    回應裡沒有那個值（#3961 起回應不帶 stderr，da-read 的固定句只在產生器自己的
    輸出裡）。"""
    beta = cases._tenant("beta", "      receiver:\n        type: webhook\n"
                                 "        url: https://hooks.example.com/b\n"
                                 "        http_config: {{proxy_url: 'http://[CANARY]/'}}\n")
    status, doc = world["svc"].validate(world["commits"]["clean"], [
        {"path": "beta.yaml", "content_b64": h.b64(beta)}])
    assert status == 200 and (doc["result"], doc["rc"]) == ("findings", 1), doc
    text = json.dumps(doc)
    assert "canary" not in text.lower(), text


def test_the_fixtures_include_both_verdicts(world, tmp_path):
    rcs = set()
    for fixture in FIXTURES:
        tree = h.write_tree(tmp_path / fixture, cases.FIXTURES[fixture])
        rcs.add(h.run_cli(tree, world["bin"], tmp_path / f"{fixture}.json")[0] == 0)
    assert rcs == {True, False}


@pytest.mark.parametrize("fixture", ["clean", "policy", "duplicate"])
def test_a_delete_is_applied(world, tmp_path, fixture):
    svc = world["svc"]
    status, doc = svc.validate(world["commits"][fixture + "+extra"],
                               [{"path": "zz-extra.yaml", "delete": True}])
    assert status == 200
    tree = h.write_tree(tmp_path / "conf.d", cases.FIXTURES[fixture])
    rc, cli = h.run_cli(tree, world["bin"], tmp_path / "f.json")
    assert (doc["rc"], _norm(doc["findings"], Path(doc["findings"]["config_dir"]))) \
        == (rc, _norm(cli, tree))
    assert doc["validated"]["files"] == [{"path": "zz-extra.yaml", "deleted": True}]


def test_a_write_cannot_go_through_a_symlink_or_file(world, tmp_path):
    repo = h.init_repo(tmp_path / "r")
    (repo / "conf.d").mkdir()
    (repo / "conf.d" / "alpha.yaml").write_text(cases._tenant("alpha"), encoding="utf-8")
    symlink_or_skip("/tmp", repo / "conf.d" / "out")
    h.run_git(repo, "add", "-A")
    h.run_git(repo, "commit", "-qm", "x")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"]) as svc:
        name = f"gsvc-escape-{uuid.uuid4().hex}"
        for path in (f"out/{name}", f"alpha.yaml/{name}"):
            status, doc = svc.validate(commit, [{"path": path, "content_b64": h.b64("x")}])
            assert (status, doc) == (400, {"error": "BAD_REQUEST"}), doc
        assert not os.path.exists(f"/tmp/{name}")


# ── the parse cache ──────────────────────────────────────────────────────

def test_changing_one_file_parses_only_that_file(world, tmp_path, monkeypatch):
    svc = world["svc"]
    commit = world["commits"]["clean+extra"]
    svc.validate(commit)  # base tree cached (and pinned)
    body = EXTRA + f"# {uuid.uuid4().hex}\n"  # content nothing has parsed yet
    status, doc = svc.validate(commit, [{"path": "zz-extra.yaml",
                                         "content_b64": h.b64(body)}])
    assert status == 200 and doc["result"] == "pass", doc
    # how many modes read that file: count it in-process on the same tree
    tree = h.write_tree(tmp_path / "conf.d",
                        {**cases.FIXTURES["clean"], "zz-extra.yaml": body})
    monkeypatch.setenv("PATH", os.devnull)
    cache = pc.ParseCache()
    pc.install(cache)
    try:
        with pytest.raises(SystemExit):
            _gsvc_child.gar.main(["--config-dir", str(tree), "--validate",
                                  "--strict", "--findings-json",
                                  str(tmp_path / "f.json")])
    finally:
        pc.install(None)
    blob = pc.content_key("zz-extra.yaml", body.encode())
    modes = {m for (b, m) in cache.new if b == blob}
    assert len(modes) >= 2
    assert doc["cache"]["parses"] == len(modes)
    assert doc["cache"]["stored"] == len(modes)


def test_cache_metrics_and_pinning(world):
    svc = world["svc"]
    svc.validate(world["commits"]["clean+extra"])
    m = svc.metrics()
    assert m['da_generator_cache_bytes{pinned="true"}'] > 0
    assert m["da_generator_cache_entries"] > 0
    assert m["da_generator_judgement_peak_rss_bytes"] > 0
    assert m["da_generator_judgement_memory_limit_bytes"] == 192 * 1024 * 1024


# ── one thread at fork, cleanup ──────────────────────────────────────────

def test_the_service_forks_with_one_thread(world):
    world["svc"].validate(world["commits"]["clean"])
    counts = world["fork_log"].read_text(encoding="utf-8").split()
    assert counts and set(counts) == {"1"}


def test_job_directories_are_removed(world):
    world["svc"].validate(world["commits"]["clean"])
    assert _jobs_empty(world["svc"])


def test_socket_is_0600(world):
    mode = os.stat(world["svc"].socket).st_mode
    assert stat.S_ISSOCK(mode) and stat.S_IMODE(mode) == 0o600


# ── HTTP ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("request_bytes,status", [
    # Content-Length present too: refused for the Transfer-Encoding itself
    (b"POST /v1/validate HTTP/1.1\r\nTransfer-Encoding: chunked\r\nContent-Length: 5\r\n\r\n0\r\n\r\n", 411),
    (b"POST /v1/validate HTTP/1.1\r\nHost: g\r\n\r\n", 411),
    (b"POST /v1/validate HTTP/1.1\r\nContent-Length: abc\r\n\r\n", 400),
    (b"POST /v1/validate HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\nx", 400),
    (b"POST /v1/validate HTTP/1.1\r\nContent-Length: 999999999\r\n\r\n", 413),
    (b"POST /v1/validate HTTP/1.1\r\nContent-Length: 3\r\n\r\nabc", 400),
    (b"GET /v1/validate HTTP/1.1\r\n\r\n", 405),
    (b"POST /metrics HTTP/1.1\r\nContent-Length: 0\r\n\r\n", 405),
    (b"GET /nope HTTP/1.1\r\n\r\n", 404),
    (b"GET /v1/status?x=1 HTTP/1.1\r\n\r\n", 404),
    (b"BROKEN\r\n\r\n", 400),
    (b"GET /v1/status HTTP/1.1\r\nX-Big: " + b"a" * 20000 + b"\r\n\r\n", 431),
])
def test_http_errors(world, request_bytes, status):
    got, headers, _body = world["svc"].raw(request_bytes)
    assert got == status
    assert headers["connection"] == "close"


def test_bad_request_body_is_400(world):
    status, doc = world["svc"].validate("main")
    assert status == 400 and doc["error"] == "BAD_REQUEST"


# ── deadline ─────────────────────────────────────────────────────────────

# PATH holds only the stub directory: sleep is called by its full path.
SLEEP = shutil.which("sleep") or "/bin/sleep"
MV = shutil.which("mv") or "/bin/mv"
# What a held `da-read alertmanager` runs (the gate's one reading, once per
# judgement); every other da-read call goes straight to the real one. Builtins
# and full paths only: PATH holds just the stub directory.
#
# #3943: each pid file is written under a temporary name and renamed into
# place. `echo $$ > f` creates f empty and writes it after, so a reader that
# polls for f to exist could read "" in between; a rename in the same
# directory is atomic, so "the file exists" means "its pid is in it".
_SLOW_READING = f"""echo $$ > "$GSVC_PID_DIR/da-read.pid.tmp"
{MV} "$GSVC_PID_DIR/da-read.pid.tmp" "$GSVC_PID_DIR/da-read.pid"
{SLEEP} 60 &
echo $! > "$GSVC_PID_DIR/grandchild.pid.tmp"
{MV} "$GSVC_PID_DIR/grandchild.pid.tmp" "$GSVC_PID_DIR/grandchild.pid"
wait
"""


# Call n records ``started-n`` and blocks until the test creates ``release-n``
# (or ``release-all``), then reads for real. A judgement held here ends when
# the TEST says, not when a sleep runs out.
_GATED_READING = f"""d="$GSVC_GATE_DIR"
n=0
while [ -e "$d/started-$n" ]; do n=$((n+1)); done
: > "$d/started-$n"
while [ ! -e "$d/release-$n" ] && [ ! -e "$d/release-all" ]; do {SLEEP} 0.05; done
"""


def _held_da_read(tmp_path: Path, held: str, env: "dict | None" = None) -> tuple[Path, dict]:
    """(bin directory, service env) for a judgement held in Alertmanager's
    loader: ``$DA_READ_BINARY`` is a wrapper that runs *held* for `da-read
    alertmanager` and then (if *held* returns) the real da-read."""
    real = os.environ.get("DA_READ_BINARY", "").strip() or shutil.which("da-read")
    if not real:
        pytest.fail("no da-read ($DA_READ_BINARY / PATH) to hold the judgement in")
    bin_dir = tmp_path / "bin"
    wrapper = h.stub(tmp_path / "held", "da-read",
                     '#!/bin/sh\nif [ "$1" = alertmanager ]; then\n' + held
                     + f'fi\nexec \'{real}\' "$@"\n')
    return bin_dir, {**(env or {}), "DA_READ_BINARY": str(wrapper)}


def _gate(tmp_path: Path) -> tuple[Path, Path, dict]:
    """(bin directory, the gate directory, service env) — judgements held in
    Alertmanager's loader until released."""
    gate = tmp_path / "gate"
    gate.mkdir()
    bin_dir, env = _held_da_read(tmp_path, _GATED_READING, {"GSVC_GATE_DIR": str(gate)})
    return bin_dir, gate, env


def test_deadline_ends_the_judgement_and_its_descendants(tmp_path, world):
    """The deadline (8 s here) is what ends a judgement stuck in
    Alertmanager's loader (60 s), with the loader's own child. Asserted only
    what the deadline guarantees: not answered before it, answered long
    before the loader would end, nothing left. The 8 s is room to REACH the
    loader on a slow host (the pid files say so)."""
    pid_dir = tmp_path / "pids"
    pid_dir.mkdir()
    bin_dir, env = _held_da_read(tmp_path, _SLOW_READING, {"GSVC_PID_DIR": str(pid_dir)})
    with h.Service(tmp_path / "s", world["repo"], bin_dir=bin_dir, env=env) as svc:
        t0 = time.monotonic()
        status, doc = svc.validate(world["commits"]["clean+extra"], deadline_ms=13000)
        took = time.monotonic() - t0
        assert status == 200
        assert (doc["result"], doc["reason"]) == ("rejected", "deadline")
        # the clock starts after t0, so it cannot have ended sooner; and the
        # answer did not wait for the loader's 60 s
        assert 8.0 <= took < 50, took
        assert (pid_dir / "grandchild.pid").exists(), \
            "the judgement never reached the loader within its 8 s: nothing was tested"
        pids = [int((pid_dir / n).read_text().strip())
                for n in ("da-read.pid", "grandchild.pid")]
        end = time.monotonic() + 5
        while any(h.alive(p) for p in pids) and time.monotonic() < end:
            time.sleep(0.05)
        assert not any(h.alive(p) for p in pids), pids
        # the warming run the new base schedules (E2) has its own directory
        # until it ends; then nothing is left
        assert _jobs_empty(svc)
        assert svc.metrics()['da_generator_rejections_total{reason="deadline"}'] == 1


def test_queue_expiry_and_busy(tmp_path, world):
    """A queued request whose deadline passes is answered then, without
    waiting for the running one; a full queue answers busy. The running
    judgement is held in Alertmanager's loader until the test releases it, so
    "the first is still running" is a fact, not a sleep's guess."""
    bin_dir, gate, env = _gate(tmp_path)
    commit = world["commits"]["clean+extra"]
    with h.Service(tmp_path / "s", world["repo"], bin_dir=bin_dir, env=env,
                   args=("--max-queue", "1")) as svc, \
            ThreadPoolExecutor(4) as pool:
        first = pool.submit(svc.validate, commit)
        _until(lambda: (gate / "started-0").exists(), "the first judgement in the loader")
        expiring = pool.submit(svc.validate, commit, None, 10000)  # 5 s
        _until(lambda: svc.metrics()["da_generator_queue_depth"] == 1, "one queued")
        status, busy = svc.validate(commit)  # queue (1) is full
        assert status == 200 and (busy["result"], busy["reason"]) == ("rejected", "busy")
        status, exp = expiring.result()
        assert (exp["result"], exp["reason"]) == ("rejected", "deadline")
        assert not first.done()  # answered without waiting for the first
        (gate / "release-all").touch()
        assert first.result()[1]["result"] == "pass"
        # the next one is judged as usual
        assert svc.validate(commit)[1]["result"] == "pass"


# ── memory, incomplete ───────────────────────────────────────────────────

def test_memory_limit_rejects_that_write_only(tmp_path, world):
    """ADR-203 step 4 (#2906): the file is read by `da-guard parse-tree`,
    which inherits the judgement's RLIMIT_DATA; the Go runtime's out of
    memory is the judgement's memory limit too. 192 MiB (the default) runs
    da-guard on the base tree; 64 MiB would not even start the Go runtime."""
    big = "tenants:\n  big:\n    x: [" + ",".join(["0"] * 400000) + "]\n"
    commit = world["commits"]["clean+extra"]
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--memory-limit-bytes", str(192 * 1024 * 1024))) as svc:
        status, doc = svc.validate(commit, [{"path": "big.yaml",
                                             "content_b64": h.b64(big)}])
        assert status == 200 and (doc["result"], doc.get("reason")) == ("rejected", "memory"), doc
        assert svc.validate(commit)[1]["result"] == "pass"
        m = svc.metrics()
        assert m['da_generator_rejections_total{reason="memory"}'] == 1
        assert m["da_generator_judgement_memory_limit_bytes"] == 192 * 1024 * 1024


_KILL = "os.kill(os.getpid(), __import__('signal').SIGKILL)"


@pytest.mark.parametrize("stage,action", [
    ("before_result", "os._exit(0)"),  # exit 0, nothing sent
    ("before_result", _KILL),          # killed by a signal, nothing sent
    ("after_result", "os._exit(0)"),   # exit 0, the result but no end frame
    ("after_end", _KILL),              # every frame sent, then killed
])
def test_no_complete_result_is_incomplete(tmp_path, world, stage, action):
    prelude = ("import _gsvc_child\n"
               f"_gsvc_child.TEST_HOOK = lambda s: {action} if s == {stage!r} else None\n")
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   prelude=prelude) as svc:
        status, doc = svc.validate(world["commits"]["clean"])
        assert status == 200 and (doc["result"], doc["reason"]) == ("rejected", "incomplete")


_FAKE_GENERATOR = """
import json, _gsvc_child
def _fake(argv, **_kw):
    path = argv[argv.index("--findings-json") + 1]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({{"exit_code": {doc_rc}, "findings": []}}, fh)
    raise SystemExit({rc})
_gsvc_child.gar.main = _fake
"""


@pytest.mark.parametrize("doc_rc,rc,want", [
    (0, 1, "incomplete"),   # the document does not belong to this exit
    (1, 1, "findings"),     # control
])
def test_a_findings_document_that_disagrees_with_the_exit_is_incomplete(
        tmp_path, world, doc_rc, rc, want):
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   prelude=_FAKE_GENERATOR.format(doc_rc=doc_rc, rc=rc)) as svc:
        status, doc = svc.validate(world["commits"]["clean"])
        got = doc["reason"] if doc["result"] == "rejected" else doc["result"]
        assert status == 200 and got == want, doc


# ── git ──────────────────────────────────────────────────────────────────

# Armed only once the service is up: its start reads --config-subdir with the
# same ls-tree (#3392), and that read is not the one under test.
_FLAKY_GIT = """#!/bin/sh
if [ "$3" = "ls-tree" ] && [ -e "$GSVC_GIT_ARMED" ]; then
  if [ "$GSVC_GIT_MODE" = always ] || [ ! -e "$GSVC_GIT_STATE" ]; then
    : > "$GSVC_GIT_STATE"
    echo "fatal: injected failure" >&2
    exit 128
  fi
fi
exec {git} "$@"
"""


@pytest.mark.parametrize("mode,want", [("once", "pass"), ("always", "git_read")])
def test_git_read_is_retried_once(tmp_path, world, mode, want):
    git = h.stub(tmp_path / "gitbin", "git", _FLAKY_GIT.format(git=h.GIT))
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--git", str(git)),
                   env={"GSVC_GIT_MODE": mode,
                        "GSVC_GIT_STATE": str(tmp_path / "failed-once"),
                        "GSVC_GIT_ARMED": str(tmp_path / "armed")}) as svc:
        (tmp_path / "armed").touch()
        status, doc = svc.validate(world["commits"]["clean"])
        assert status == 200
        got = doc["result"] if doc["result"] != "rejected" else doc["reason"]
        assert got == want, doc


def test_a_da_guard_failing_on_names_is_not_a_git_read(tmp_path):
    """#3206: which component of a not-regular git entry is hidden is asked
    of da-guard's names mode. When that run fails, the reply says so —
    naming da-guard — not "reading the base commit from git failed" (the git
    read succeeded). Exit 1 is a code parse-tree never uses: the program did
    not run as da-guard does, 503 tool_fault (#3862)."""
    import stat
    real = provide_da_guard_path()
    wrapper = tmp_path / "da-guard-no-names"
    wrapper.write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do [ "$a" = "--names" ] && { echo "names: boom" >&2; exit 1; }; done\n'
        f'exec "{real}" "$@"\n', encoding="utf-8")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    repo = h.init_repo(tmp_path / "r")
    d = repo / "conf.d"
    d.mkdir(parents=True)
    (d / "alpha.yaml").write_text(cases._tenant("alpha"), encoding="utf-8")
    symlink_or_skip("alpha.yaml", d / "link.yml")
    h.run_git(repo, "add", "-A")
    h.run_git(repo, "commit", "-qm", "x")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    bin_dir = tmp_path / "bin"
    with h.Service(tmp_path / "s", repo, bin_dir=bin_dir,
                   env={"DA_GUARD_BINARY": str(wrapper)}) as svc:
        status, doc = svc.validate(commit)
    assert status == 503 and doc["reason"] == "tool_fault", doc
    assert doc["tool_fault"] == [{"binary": "da-guard", "subcommand": "parse-tree",
                                  "reason": "unexpected_exit"}], doc
    # A program's prose never reaches the reply (it may carry paths).
    assert "boom" not in json.dumps(doc), doc


def provide_da_guard_path() -> str:
    real = os.environ.get("DA_GUARD_BINARY")
    if not real:
        pytest.skip("needs $DA_GUARD_BINARY (the session build sets it)")
    return real


def test_tree_entries_are_written_by_mode(tmp_path):
    """100644 / 100755 files are written; a 120000 symlink and a 160000
    gitlink are not — they come back as not regular files (#2981), except a
    hidden one, which no reader reads."""
    repo = h.init_repo(tmp_path / "r")
    d = repo / "conf.d"
    (d / "sub").mkdir(parents=True)
    (d / "alpha.yaml").write_text(cases._tenant("alpha"), encoding="utf-8")
    (d / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (d / "run.sh").chmod(0o755)
    symlink_or_skip("alpha.yaml", d / "link.yml")
    symlink_or_skip("../../nowhere", d / "sub" / "dangling.yaml")
    symlink_or_skip("alpha.yaml", d / ".hidden.yaml")
    h.run_git(repo, "add", "-A")
    other = h.run_git(repo, "hash-object", "-t", "commit", "--stdin", "-w",
                      stdin=b"tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904\n"
                            b"author a <a@b> 0 +0000\ncommitter a <a@b> 0 +0000\n\nx\n")
    h.run_git(repo, "update-index", "--add", "--cacheinfo", f"160000,{other},conf.d/vendor")
    h.run_git(repo, "commit", "-qm", "x")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    job = _gsvc_child.ChildJob(
        request=_gsvc_proto.ValidateRequest(commit, (), 25000),
        job_dir=str(job_dir), repo=str(repo), config_subdir="conf.d", git=h.GIT,
        object_format="sha1", memory_limit=0, policy_copy=None,
        policy_sha256=None, store_entries={}, max_transfer=0)
    tree = _gsvc_child.read_tree(job)
    modes = {rel: mode for mode, _o, rel, _c in tree}
    assert modes == {"alpha.yaml": "100644", "run.sh": "100755",
                     "link.yml": "120000", "sub/dangling.yaml": "120000",
                     ".hidden.yaml": "120000", "vendor": "160000"}
    root = job_dir / "conf.d"
    irregular = _gsvc_child.materialise(str(root), tree)
    assert irregular == {"link.yml": "120000", "sub/dangling.yaml": "120000",
                         "vendor": "160000"}
    assert (root / "alpha.yaml").read_text(encoding="utf-8") == cases._tenant("alpha")
    assert (root / "run.sh").read_text(encoding="utf-8") == "#!/bin/sh\n"
    for rel in ("link.yml", "sub/dangling.yaml", ".hidden.yaml", "vendor"):
        assert not os.path.lexists(root / rel), rel
    # read_tree's object ids are git's own blob ids (pinning uses content
    # SHA-256, computed from these contents)
    listed = [line.split()[:3] for line in
              h.run_git(repo, "ls-tree", "-r", commit, "--", "conf.d").splitlines()]
    assert {o for m, o, _r, _c in tree if m != "160000"} == {
        oid for _mode, kind, oid in listed if kind == "blob"}


def _unreadable(doc: dict) -> dict:
    return {f["file"]: f["message"] for f in doc["findings"]["findings"]
            if f["kind"] == "tenant_file_unreadable"}


def test_a_symlink_or_gitlink_entry_is_not_a_regular_file(tmp_path, world):
    """#2981 (ADR-203 §3): read from git objects, a symlink (whatever its
    link text — here one that would parse as a mapping, and one to a real
    file) and a gitlink are judged not_regular_file, blocking, with the fix;
    a filesystem read of the same tree follows the link and passes."""
    repo = h.init_repo(tmp_path / "r")
    files = dict(cases.FIXTURES["clean"])
    files["zz-target.txt"] = cases._tenant("db-z")  # not config-named: no reader reads it
    commit_files = h.write_tree(repo / "conf.d", files)
    symlink_or_skip("db-x: a", commit_files / "zz-maplike.yaml")
    symlink_or_skip("zz-target.txt", commit_files / "zz-real.yaml")
    symlink_or_skip("_defaults.yaml", commit_files / ".zz-hidden.yaml")
    h.run_git(repo, "add", "-A")
    h.run_git(repo, "update-index", "--add", "--cacheinfo",
              f"160000,{'1' * 40},conf.d/vendor")
    h.run_git(repo, "commit", "-qm", "x")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"]) as svc:
        status, doc = svc.validate(commit)
        assert status == 200 and doc["result"] == "findings" and doc["rc"] == 1, doc
        got = _unreadable(doc)
        assert set(got) == {"zz-maplike.yaml", "zz-real.yaml", "vendor"}, got
        for rel, mode, what in (("zz-maplike.yaml", "120000", "a symlink"),
                                ("zz-real.yaml", "120000", "a symlink"),
                                ("vendor", "160000", "a gitlink (submodule)")):
            assert (f"is not a regular file (not_regular_file): git tree mode {mode}, {what}"
                    in got[rel]), got[rel]
            assert f"commit {rel} as a regular file" in got[rel], got[rel]
        # tenant-api writes a regular file over the link: that path is no
        # longer judged as one; a write below a link is refused.
        status, doc = svc.validate(commit, [
            {"path": "zz-maplike.yaml", "content_b64": h.b64(cases._tenant("db-y"))}])
        assert status == 200 and set(_unreadable(doc)) == {"zz-real.yaml", "vendor"}, doc
        status, doc = svc.validate(commit, [{"path": "zz-real.yaml/x.yaml",
                                             "content_b64": h.b64("x")}])
        assert (status, doc) == (400, {"error": "BAD_REQUEST"}), doc
    # The CLI over a real directory follows the file symlinks (a ConfigMap
    # mount is made of them): the same tree without the link texts passes.
    tree = h.write_tree(tmp_path / "cli" / "conf.d", files)
    symlink_or_skip("zz-target.txt", tree / "zz-real.yaml")
    rc, cli = h.run_cli(tree, world["bin"], tmp_path / "f.json")
    assert rc == 0 and not [f for f in cli["findings"] if f["kind"] == "tenant_file_unreadable"], cli


def test_an_irregular_entry_occupies_its_path_for_writes(tmp_path, world):
    """#2981 (ADR-203 §3): an entry that is not a regular file is still the
    tree entry at its path. Writes see it in request order: below it is 400
    (however deep, a directory symlink too) until a write or delete of that
    path takes it out; the directory holding it is a directory, so writing
    a file there is 400 as for a regular file. Any name is judged (a
    README.md too), unless the path is hidden."""
    repo = h.init_repo(tmp_path / "r")
    files = dict(cases.FIXTURES["clean"])
    files["zz-target.txt"] = "not config\n"
    files["zz-dir/zz-note.txt"] = "not config\n"
    commit_files = h.write_tree(repo / "conf.d", files)
    symlink_or_skip("zz-dir", commit_files / "zz-dirlink")
    symlink_or_skip("nowhere", commit_files / "zz-a")
    symlink_or_skip("zz-target.txt", commit_files / "README.md")
    (commit_files / "zz-d").mkdir()
    symlink_or_skip("../zz-target.txt", commit_files / "zz-d" / "s.yaml")
    (commit_files / ".x").mkdir()
    symlink_or_skip("../zz-target.txt", commit_files / ".x" / "l.yaml")
    h.run_git(repo, "add", "-A")
    h.run_git(repo, "commit", "-qm", "x")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    tenant = {"content_b64": h.b64(cases._tenant("db-q"))}
    links = {"zz-dirlink", "zz-a", "README.md", "zz-d/s.yaml"}
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"]) as svc:
        status, doc = svc.validate(commit)
        assert status == 200 and set(_unreadable(doc)) == links, doc
        for writes, why in (
                ([{"path": "zz-dirlink/x.yaml", **tenant}], "not a directory"),
                ([{"path": "zz-a/b/c/d.yaml", **tenant}], "not a directory"),
                ([{"path": "zz-a/x.yaml", **tenant}, {"path": "zz-a", "delete": True}],
                 "not a directory"),
                ([{"path": "zz-d", **tenant}], "is a directory")):
            status, doc = svc.validate(commit, writes)
            assert (status, doc) == (400, {"error": "BAD_REQUEST"}), (writes, why, doc)
        status, doc = svc.validate(commit, [{"path": "zz-a", "delete": True},
                                            {"path": "zz-a/x.yaml", **tenant}])
        assert status == 200 and set(_unreadable(doc)) == links - {"zz-a"}, doc
        # Writing a file over it does not make it a directory: below it is
        # still a 400 — only deleting it does.
        status, doc = svc.validate(commit, [{"path": "zz-a", **tenant},
                                            {"path": "zz-a/x.yaml", **tenant}])
        assert (status, doc) == (400, {"error": "BAD_REQUEST"}), doc
        # A hidden path is no tree entry any reader reads: not judged, and
        # nothing stops a write below it.
        status, doc = svc.validate(commit, [{"path": ".x/l.yaml/y.yaml", **tenant}])
        assert status == 200 and set(_unreadable(doc)) == links, doc


def test_an_irregular_policy_file_is_an_unusable_policy(tmp_path, world):
    """#2981 (ADR-203 §3): an irregular entry is classified as any other
    file that cannot be read — by its name. A `_domain_policy.yaml` symlink
    is domain_policy_unusable (not tenant_file_unreadable), and it refuses
    the write all the same."""
    repo = h.init_repo(tmp_path / "r")
    files = dict(cases.FIXTURES["clean"])
    files["zz-target.txt"] = "not config\n"
    commit_files = h.write_tree(repo / "conf.d", files)
    symlink_or_skip("zz-target.txt", commit_files / "_domain_policy.yaml")
    h.run_git(repo, "add", "-A")
    h.run_git(repo, "commit", "-qm", "x")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"]) as svc:
        status, doc = svc.validate(commit)
    assert status == 200 and doc["result"] == "findings" and doc["rc"] == 1, doc
    found = doc["findings"]["findings"]
    assert not _unreadable(doc), doc
    policy = [f for f in found if f["kind"] == "domain_policy_unusable"]
    assert len(policy) == 1, found
    assert "is not a regular file (not_regular_file): git tree mode 120000" \
        in json.dumps(policy[0]), policy


# ── #3961: illegal conf.d names on the service's own path ─────────────────

#: Two `shown_file(` calls only the service reaches: the not-regular entry
#: it read from git (`_GIT_IRREGULAR`) and the NOTICE for a credential in a
#: file the write does not change (`credential_scope`). Names that are not
#: legal file names (a space and `@`), holding the canary matrix's canary.
SERVICE_ONLY_SITES = ("_grar_parse.py:_parse_config_files#2", "_grar_parse.py:credential_findings#2")
_ILLEGAL_LINK = "ZqX LINK@x.yaml"
_ILLEGAL_CRED = "ZqX CRED@x.yaml"


def _commit_with_entries(repo: Path, files: dict[str, str],
                         entries: "dict[str, tuple[str, bytes]]") -> str:
    """Commit *files* plus *entries* (conf.d path → (git mode, blob)) put in
    the index directly: no filesystem has to make the entry."""
    h.write_tree(repo / "conf.d", files)
    h.run_git(repo, "add", "-A")
    for rel, (mode, blob) in entries.items():
        # A gitlink names a commit of another repository: no object here.
        oid = ("1" * 40 if mode == "160000"
               else h.run_git(repo, "hash-object", "-w", "--stdin", stdin=blob))
        h.run_git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{oid},conf.d/{rel}")
    h.run_git(repo, "commit", "-qm", "x")
    return h.run_git(repo, "rev-parse", "HEAD")


def illegal_name_outcome(tmp: Path) -> "fm.Outcome":
    """The service judging two writes to another file: one over a tree with
    an illegal-named file holding a credential written out, one over a tree
    with an illegal-named symlink entry (which refuses the tree, so it is a
    judgement of its own). Every `shown_file` call is recorded and tagged
    with its call site's own stand-in (`fm.recorder_prelude`); `text` is the
    two whole responses — what tenant-api reads; `rc` the higher. The canary
    matrix's guard 2 counts it (tests/ops/test_confd_filename_canary_matrix.py)."""
    repo = h.init_repo(tmp / "r")
    files = dict(cases.FIXTURES["credential"])
    files[_ILLEGAL_CRED] = files.pop("beta.yaml")
    commits = [_commit_with_entries(repo, files, {}),
               _commit_with_entries(repo, dict(cases.FIXTURES["clean"]),
                                    {_ILLEGAL_LINK: ("120000", b"db-x: a\n")})]
    hits = tmp / "hits.jsonl"
    docs = []
    with h.Service(tmp / "s", repo, bin_dir=tmp / "bin", prelude=fm.recorder_prelude(hits)) as svc:
        for commit in commits:
            status, doc = svc.validate(commit, [{"path": "zz-extra.yaml", "content_b64": h.b64(EXTRA)}])
            assert status == 200 and doc["result"] in ("pass", "findings"), doc
            docs.append(doc)
    rows = tuple(tuple(json.loads(line)) for line in hits.read_text(encoding="utf-8").splitlines())
    text = "\n".join(json.dumps(doc, ensure_ascii=False) for doc in docs)
    return fm.Outcome(max(doc["rc"] for doc in docs), (), text, (), rows, text.encode("utf-8"))


def test_illegal_names_on_the_service_path_print_their_stand_in(tmp_path):
    """#3703 on the service's own path (#3961): each call only the service
    reaches prints its stand-in into the response, and no illegal name is
    printed as written — the not-regular entry still refuses the write, the
    credential outside the write is still the NOTICE."""
    res = illegal_name_outcome(tmp_path)
    sites = fm._call_sites()
    for key in SERVICE_ONLY_SITES:
        assert fm._site_tag(*sites[key]) in res.text, (key, res.text[-3000:])
    assert res.rc == 1 and "NOTICE (credential)" in res.text and "not_regular_file" in res.text, res.text
    assert fm._CANARY not in res.text.lower(), res.text


#: #3961: a conf.d name that is not valid UTF-8, on every kind of git entry
#: and in a directory component. The reply carries no free text (round 5:
#: no `message`, no `stderr_tail`), so it names such a name nowhere — the
#: generator's findings name it only by `run_failed`, whose sentence is a
#: constant. The oracles differ by entry:
#: * a regular file (100644 / 100755) is judged as the CLI judges the same
#:   tree on disk: the same rc and the same findings document;
#: * an entry that is not a regular file (120000 / 160000) the service
#:   refuses whatever its name (#2981, ADR-203 §3: `not_regular_file`), where
#:   the CLI follows a symlink or skips an empty directory — its oracle is the
#:   service itself: the same entry at a UTF-8 name is refused as
#:   `not_regular_file` (rc 1), the entry itself by da-guard refusing the tree
#:   (rc 2, `run_failed`); below a hidden directory both pass.
#: Nowhere in any field: no canary, no escaped name, no surrogate, no control byte.
#: cell → (path below conf.d, git mode, blob).
_NOT_UTF8_LEAF = "secret-ZqX\udcff\x1b.yaml"
_LINK, _GITLINK = ("120000", b"db-x: a"), ("160000", b"")
_NOT_UTF8_CELLS = {
    **{f"leaf-{mode}": (_NOT_UTF8_LEAF, mode, body) for mode, body in (
        ("100644", cases._tenant("db-x").encode()), ("100755", cases._tenant("db-x").encode()),
        _LINK, _GITLINK)},
    **{f"dir-{mode}": ("d-ZqX\udcff/x.yaml", mode, body) for mode, body in (
        ("100644", cases._tenant("db-x").encode()), _LINK, _GITLINK)},
    # Not config-named: da-guard refuses no such regular file, but the
    # service refuses every entry that is not one.
    **{f"{tag}-{mode}": (name, mode, body)
       for tag, name in (("bare", "\udcff"), ("underscore", "_\udcff"), ("txt", "x\udcff.txt"))
       for mode, body in (_LINK, _GITLINK)},
    # Below a hidden directory no reader reads it: skipped, as at a UTF-8 name.
    "hidden-120000": (".h/" + _NOT_UTF8_LEAF, *_LINK),
}


def _cli_tree(root: Path, files: dict, rel: str, mode: str, body: bytes) -> Path:
    """*files*, plus *rel* on disk: a file of *body* (mode 100644 / 100755),
    an empty directory (any other mode — a gitlink's checkout, and what the
    service puts at a path that is not UTF-8)."""
    h.write_tree(root, files)
    target = os.fsencode(root / rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if mode in ("100644", "100755"):
        with open(target, "wb") as fh:
            fh.write(body)
        os.chmod(target, 0o755 if mode == "100755" else 0o644)
    else:
        os.mkdir(target)
    return root


def _strings(doc: object) -> "list[str]":
    if isinstance(doc, str):
        return [doc]
    if isinstance(doc, dict):
        return [x for k, v in doc.items() for x in (*_strings(k), *_strings(v))]
    if isinstance(doc, list):
        return [x for v in doc for x in _strings(v)]
    return []


def _refused(doc: dict) -> bool:
    return doc["result"] != "pass"


def _findings(doc: dict, conf: str) -> list:
    """A findings document's findings, its config_dir taken out."""
    text = json.dumps((doc or {}).get("findings") or [], sort_keys=True)
    return json.loads(text.replace(json.dumps(conf)[1:-1], "<CONFDIR>"))


@pytest.mark.parametrize("cell", sorted(_NOT_UTF8_CELLS))
def test_a_not_utf8_name_is_named_nowhere_in_the_reply(tmp_path, world, cell):
    """#3961 (ADR-203 step 9): the oracles of `_NOT_UTF8_CELLS`."""
    rel, mode, body = _NOT_UTF8_CELLS[cell]
    files = dict(cases.FIXTURES["clean"])
    repo = h.init_repo(tmp_path / "r")
    commit = _commit_with_entries(repo, files, {rel: (mode, body)})
    twin = _commit_with_entries(repo, files, {rel.replace("\udcff", "q"): (mode, body)})
    write = [{"path": "zz-extra.yaml", "content_b64": h.b64(EXTRA)}]
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"]) as svc:
        status, doc = svc.validate(commit, write)
        twin_status, twin_doc = svc.validate(twin, write)
    assert status == twin_status == 200, (doc, twin_doc)
    if mode in ("100644", "100755"):
        conf = _cli_tree(tmp_path / "cli" / "conf.d", {**files, "zz-extra.yaml": EXTRA}, rel, mode, body)
        env = {k: v for k, v in os.environ.items() if k not in ("PATH", "DA_GUARD_BINARY")}
        env["PATH"] = str(world["bin"])
        out = tmp_path / "f.json"
        cli = subprocess.run([sys.executable, "-s", str(h.GAR), "--config-dir", str(conf), "--validate",
                              "--strict", "--findings-json", str(out)],
                             env=env, capture_output=True, timeout=180)
        assert doc["rc"] == cli.returncode, (cell, doc)
        want = _findings(json.loads(out.read_text(encoding="utf-8")), str(conf))
        assert _findings(doc["findings"], doc["findings"]["config_dir"]) == want, (cell, doc, want)
    else:
        if cell.startswith("hidden"):
            assert doc["result"] == twin_doc["result"] == "pass", (cell, doc, twin_doc)
        else:
            # Refused for what it is, not for some other reason: the UTF-8
            # twin as `not_regular_file` (rc 1); the entry itself as da-guard
            # refuses the tree it is put in (rc 2, `run_failed` only — the
            # CLI's answer for that path on disk as an empty directory).
            assert (twin_doc["result"], twin_doc["rc"]) == ("findings", 1), (cell, twin_doc)
            assert [m for m in _unreadable(twin_doc).values() if "(not_regular_file)" in m], (cell, twin_doc)
            assert (doc["result"], doc["rc"]) == ("findings", 2), (cell, doc)
            assert {f["kind"] for f in doc["findings"]["findings"]} == {"run_failed"}, (cell, doc)
    named = [v for v in _strings(doc) if "zqx" in v.lower() or "\\xff" in v
             or any(c in v for c in ("\udcff", "\ufffd", "\x1b"))]
    assert not named, (cell, named)


def test_a_request_field_cannot_forge_a_service_log_line(tmp_path, world):
    """#3961: the service logs why it refused a request; an unknown field's
    name (the request's own text) cannot start a line of that log."""
    body = json.dumps({"base_commit": world["commits"]["clean"], "writes": [], "deadline_ms": 1000,
                       "\nERROR: forged": 1}).encode()
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"]) as svc:
        status, _headers, _data = svc.raw(
            b"POST /v1/validate HTTP/1.1\r\nHost: g\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
    log = svc.log.read_text(encoding="utf-8", errors="replace")
    assert status == 400 and "bad request: unknown field(s):" in log, log
    assert not [ln for ln in log.splitlines() if ln.lstrip().startswith("ERROR: forged")], log


def test_a_write_path_that_is_not_utf8_is_400_unnamed(world):
    """#3961: a write path with a lone surrogate (JSON's `\\udcff`) is no
    file name. It is a 400 that does not name it — before the check, the
    response could not be encoded and the connection was dropped unanswered —
    and the service answers the next request."""
    commit = world["commits"]["clean"]
    status, doc = world["svc"].validate(commit, [{"path": "ZqX\udcff.yaml", "content_b64": h.b64(EXTRA)}])
    assert (status, doc) == (400, {"error": "BAD_REQUEST"}), doc
    status, doc = world["svc"].validate(commit)
    assert status == 200, doc


def test_sha256_repository(tmp_path, world):
    repo = h.init_repo(tmp_path / "r", fmt="sha256")
    commit = h.commit_tree(repo, cases.FIXTURES["clean"])
    assert len(commit) == 64
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"]) as svc:
        status, doc = svc.validate(commit)
        assert status == 200 and doc["result"] == "pass", doc
        status, doc = svc.validate(commit[:40])
        assert status == 400


# ── 503: container / policy unavailable ──────────────────────────────────

@pytest.mark.parametrize("how", ["missing", "not_executable"])
def test_a_da_read_that_does_not_run_is_503(tmp_path, world, how):
    """ADR-203 §3: whether Alertmanager accepts the rendered config is its
    loader's answer (da-read). A judgement whose da-read — $DA_READ_BINARY,
    then PATH — did not run reached no verdict: 503 tool_fault naming it
    (#3862), and not ready until a judgement runs without one."""
    if how == "missing":
        named = ""  # blank is not set: PATH is asked, and has no da-read
    else:
        target = tmp_path / "da-read"
        target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        target.chmod(0o644)
        named = str(target)
    assert shutil.which("da-read", path=str(world["bin"])) is None
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   env={"DA_READ_BINARY": named}) as svc:
        status, doc = svc.validate(world["commits"]["clean"])
        assert status == 503, doc
        assert (doc["error"], doc["reason"]) == ("VALIDATOR_UNAVAILABLE", "tool_fault")
        reason = "not_found" if how == "missing" else "not_executable"
        # its first run: the rule files' reading (prometheus-rules)
        assert doc["tool_fault"] == [{"binary": "da-read", "subcommand": "prometheus-rules",
                                      "reason": reason}], doc
        assert str(tmp_path) not in json.dumps(doc), doc  # a program's name, never its path
        _s, st = svc.call("GET", "/v1/status")
        assert st["tool_fault"] == [{"binary": "da-read", "subcommand": "prometheus-rules",
                                     "reason": reason}], st
        assert st["ready"] is False
        m = svc.metrics()
        assert m['da_generator_unavailable_total{reason="tool_fault"}'] == 1


_READERS = {"da-guard": "DA_GUARD_BINARY", "da-read": "DA_READ_BINARY",
            "da-crdecode": "DA_CRDECODE_BINARY"}


def _relative_path_service(tmp_path, world, on_relative_path: tuple[str, ...],
                           unset: tuple[str, ...], args: tuple[str, ...] = ()):
    """The service started in a directory whose ``rbin/`` is on $PATH as the
    relative entry ``rbin``: the readers of *on_relative_path* are there,
    those of *unset* have no variable, the rest are named by absolute
    variables. Returns (service, rbin)."""
    cwd = tmp_path / "cwd"
    rbin = cwd / "rbin"
    rbin.mkdir(parents=True)
    env = {"PATH": "rbin"}
    for name, var in _READERS.items():
        if name in on_relative_path:
            shutil.copy2(os.environ[var], rbin / name)
        env[var] = "" if name in unset else os.environ[var]
    # The harness puts its own da-guard copy in bin_dir: one that is not on
    # this service's $PATH.
    return h.Service(tmp_path / "s", world["repo"], bin_dir=tmp_path / "unused-bin",
                     env=env, cwd=cwd, args=args), rbin


@pytest.mark.parametrize("reader", sorted(_READERS))
def test_a_reader_on_a_relative_path_entry_is_the_one_the_judgement_runs(
        tmp_path, world, reader):
    """#3839 review: readiness looked the reader up from the service's
    directory, the judgement process from its job directory — a relative
    $PATH entry named a reader for the first and nothing for the second, so
    /v1/status said ready while every write came back without a verdict.
    What a check finds is pinned, absolute, into the reader's variable, so
    status and judgement run one binary."""
    svc, _rbin = _relative_path_service(tmp_path, world, (reader,), (reader,))
    with svc:
        _s, st = svc.call("GET", "/v1/status")
        status, doc = svc.validate(world["commits"]["clean"])
    assert st["ready"] is True, st
    assert status == 200 and doc["result"] == "pass", doc


def test_a_da_read_that_appears_on_path_later_is_found_and_judges(tmp_path, world):
    """A reader not there at start is looked for again at every judgement and
    every self-check; the one that finds it pins it, so the judgement that
    follows runs it. Ready again only once a self-check passes (#3943)."""
    svc, rbin = _relative_path_service(tmp_path, world, (), ("da-read",),
                                       args=("--self-check-seconds", "0.2"))
    with svc:
        _s, st = svc.call("GET", "/v1/status")
        assert st["self_check"]["failures"] == [{"binary": "da-read", "reason": "not_found"}], st
        assert st["ready"] is False, st
        status, doc = svc.validate(world["commits"]["clean"])
        assert status == 503 and doc["reason"] == "tool_fault", doc
        _s, st = svc.call("GET", "/v1/status")
        assert st["tool_fault"] and st["ready"] is False, st
        shutil.copy2(os.environ["DA_READ_BINARY"], rbin / "da-read")
        status, doc = svc.validate(world["commits"]["clean"])
        assert status == 200 and doc["result"] == "pass", doc
        _until(lambda: svc.call("GET", "/v1/status")[1]["ready"], "a self-check that passes")
        _s, st = svc.call("GET", "/v1/status")
        assert st["tool_fault"] is None and st["self_check"]["state"] == "passed", st


def test_ready_without_amtool(world):
    """amtool is not asked for a verdict, so a container without one judges:
    nothing on the service's PATH is called amtool, and it is ready."""
    assert shutil.which("amtool", path=str(world["bin"])) is None
    _s, st = world["svc"].call("GET", "/v1/status")
    assert st["tool_fault"] is None and st["ready"] is True, st
    assert "amtool_available" not in st
    status, doc = world["svc"].validate(world["commits"]["clean"])
    assert status == 200 and doc["result"] == "pass", doc


@pytest.mark.parametrize("how,reason", [("missing", "not_found"),
                                        ("not_executable", "not_executable"),
                                        ("does_not_run", "exec_failed")])
def test_a_da_guard_that_does_not_run_is_503(tmp_path, world, how, reason):
    """ADR-203 §3: the judgement reads conf.d through da-guard parse-tree, and
    gives the key verdict (ADR-205 §5) with da-guard. A da-guard that did
    not run is 503 tool_fault naming it (#3862) — the first of its runs."""
    target = tmp_path / "da-guard"
    if how == "not_executable":
        target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        target.chmod(0o644)
    elif how == "does_not_run":  # an interpreter line naming nothing: exec fails
        target.write_text("#!/no/such/interpreter\n", encoding="utf-8")
        target.chmod(0o755)
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   env={"DA_GUARD_BINARY": str(target)}) as svc:
        status, doc = svc.validate(world["commits"]["clean"])
        assert status == 503, doc
        assert (doc["error"], doc["reason"]) == ("VALIDATOR_UNAVAILABLE", "tool_fault")
        assert doc["tool_fault"][0] == {"binary": "da-guard", "subcommand": "parse-tree",
                                        "reason": reason}, doc
        _s, st = svc.call("GET", "/v1/status")
        assert st["tool_fault"][0] == {"binary": "da-guard", "subcommand": "parse-tree",
                                       "reason": reason}, st
        assert st["ready"] is False
        m = svc.metrics()
        assert m['da_generator_unavailable_total{reason="tool_fault"}'] == 1


@pytest.mark.parametrize("flag_is", ["missing", "not_executable", "blank", "the_real_one"])
def test_the_da_guard_flag_is_the_one_that_judges_and_is_reported(tmp_path, world, flag_is):
    """#3415 (owner ruling A): --da-guard-binary is the first step of the one
    resolution. Before, it fed only the reported version while every
    judgement ran $DA_GUARD_BINARY / PATH: a right flag with a wrong env
    was 503, a wrong flag with a right env reported no version and judged."""
    real = os.environ["DA_GUARD_BINARY"]
    bogus = str(tmp_path / "nope")
    if flag_is == "the_real_one":
        flag, env = real, {"DA_GUARD_BINARY": bogus}
    elif flag_is == "blank":
        # Blank is not given, as a blank $DA_GUARD_BINARY is not set: the env
        # stays the one that judges (here a wrong one: 503 naming the env).
        flag, env = "  ", {"DA_GUARD_BINARY": bogus}
    else:
        flag, env = str(tmp_path / "flagged-da-guard"), {"DA_GUARD_BINARY": real}
        if flag_is == "not_executable":
            Path(flag).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            Path(flag).chmod(0o644)
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--da-guard-binary", flag), env=env) as svc:
        status, doc = svc.validate(world["commits"]["clean"])
        _s, st = svc.call("GET", "/v1/status")
        if flag_is == "blank":
            assert status == 503 and doc["reason"] == "tool_fault", doc
            assert doc["tool_fault"][0] == {"binary": "da-guard", "subcommand": "parse-tree",
                                            "reason": "not_found"}, doc
        elif flag_is != "the_real_one":
            assert status == 503, doc
            assert doc["reason"] == "tool_fault", doc
            assert doc["tool_fault"][0]["binary"] == "da-guard", doc
            assert st["tool_fault"] and st["da_guard_version"] is None, st
        else:
            assert status == 200 and doc["result"] == "pass", doc
            assert st["tool_fault"] is None and st["da_guard_version"], st


def test_tenant_api_knows_every_reason_the_service_sends():
    """The service's 503 reasons and key-verdict reasons, each known to
    tenant-api (Go): an unknown 503 reason is shown as `unknown`, an
    unknown verdict reason without its text."""
    import re
    go = cases.REPO / "components/tenant-api/internal"
    errors = (go / "generator/errors.go").read_text(encoding="utf-8")
    listed = re.search(r"var UnavailableReasons = \[\]string\{(.*?)\}", errors, re.S)
    assert listed, "UnavailableReasons not found in errors.go"
    consts = dict(re.findall(r'^\s*(Reason\w+)\s*=\s*"([a-z_]+)"', errors, re.M))
    unavailable = {consts[n] for n in re.findall(r"Reason\w+", listed.group(1))}
    assert unavailable
    assert set(_gsvc_proto.UNAVAILABLE_REASONS) <= unavailable, set(_gsvc_proto.UNAVAILABLE_REASONS) - unavailable
    verdict = (go / "gitops/key_verdict.go").read_text(encoding="utf-8")
    texts = re.search(r"var verdictReasons = map\[string\]string\{(.*?)\n\}", verdict, re.S)
    assert texts, "verdictReasons not found in key_verdict.go"
    have = set(re.findall(r'^\s*"([a-z_]+)":', texts.group(1), re.M))
    import generator_service
    want = set(generator_service.KEY_VERDICT_OUTCOMES) - {"complete"}
    assert want <= have, want - have


def test_policy_is_read_for_every_judgement(tmp_path, world):
    policy = tmp_path / "policy.yaml"
    policy.write_text("allowed_domains: []\n", encoding="utf-8")
    commit = world["commits"]["clean"]
    own = cases.REPO.joinpath("components/da-tools/app/VERSION").read_text(
        encoding="utf-8").strip()
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--policy", str(policy))) as svc:
        def check(status_want, error=None, reason=None):
            status, doc = svc.validate(commit)
            assert status == status_want, doc
            if error:
                assert (doc["error"], doc["reason"]) == (error, reason), doc
            return doc

        doc = check(200)
        assert doc["validated"]["policy_sha256"] == hashlib.sha256(
            policy.read_bytes()).hexdigest()

        policy.write_text("allowed_domains: 5\n", encoding="utf-8")
        doc = check(503, "POLICY_UNAVAILABLE", "policy_unusable")
        assert str(policy) in svc.log.read_text(encoding="utf-8")  # #3961: its log, not the reply
        _s, st = svc.call("GET", "/v1/status")
        assert st["policy"]["available"] is False and st["ready"] is False

        # #3276 G1: a --policy with nothing there is the same refusal, named.
        policy.unlink()
        doc = check(503, "POLICY_UNAVAILABLE", "policy_unusable")

        major = int(own.split(".")[0])
        policy.write_text(f'allowed_domains: []\nmin_generator_version: "{major + 1}.0.0"\n',
                          encoding="utf-8")
        doc = check(503, "VALIDATOR_UNAVAILABLE", "generator_too_old")
        assert "image tag" in svc.log.read_text(encoding="utf-8")
        _s, st = svc.call("GET", "/v1/status")
        assert st["policy"]["available"] is True and st["ready"] is False
        assert st["policy"]["min_generator_version"] == f"{major + 1}.0.0"

        policy.write_text("allowed_domains: []\nmin_generator_version: 3\n",
                          encoding="utf-8")
        check(503, "POLICY_UNAVAILABLE", "policy_unusable")

        policy.unlink()
        check(503, "POLICY_UNAVAILABLE", "policy_unusable")

        # Recovers with the file. A minimum this generator meets is covered in
        # test_grar_min_generator_version.py: the tree's own version is a
        # placeholder, older than any minimum (ADR-504).
        policy.write_text("allowed_domains: []\n", encoding="utf-8")
        doc = check(200)
        assert doc["result"] == "pass"
        _s, st = svc.call("GET", "/v1/status")
        assert st["ready"] is True and st["generator_version"] == own
        assert st["policy"]["sha256"] == hashlib.sha256(policy.read_bytes()).hexdigest()
        m = svc.metrics()
        assert m['da_generator_unavailable_total{reason="policy_unusable"}'] == 4
        assert m['da_generator_unavailable_total{reason="generator_too_old"}'] == 1


# ── socket path ──────────────────────────────────────────────────────────

def test_an_old_socket_is_replaced_and_a_file_is_refused(tmp_path, world):
    sdir = h.short_dir()
    try:
        old = sdir / "old.sock"
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(old))
        s.close()  # leaves the socket file behind, as a crash would
        (tmp_path / "a").mkdir()
        with h.Service(tmp_path / "a", world["repo"], bin_dir=world["bin"],
                       socket_path=old) as svc:
            assert svc.call("GET", "/v1/status")[0] == 200
        plain = sdir / "plain"
        plain.write_text("keep me", encoding="utf-8")
        (tmp_path / "b").mkdir()
        svc = h.Service(tmp_path / "b", world["repo"], bin_dir=world["bin"],
                        socket_path=plain, wait=False)
        try:
            assert svc.proc.wait(60) == 2
            assert plain.read_text(encoding="utf-8") == "keep me"
            assert "not a socket" in svc.log.read_text(encoding="utf-8")
        finally:
            svc.stop()
    finally:
        shutil.rmtree(sdir, ignore_errors=True)


@pytest.mark.parametrize("shape", ["file", "directory", "fifo", "link_to_a_socket",
                                   "under_a_file"])
def test_what_is_at_the_socket_path_and_is_no_socket_is_left_as_it_was(tmp_path, world, shape):
    """#3983: the manifest's ``runtime`` kind pins --socket here. Whatever is
    there that is not a socket — a file, a directory with something in it, a
    FIFO, a symlink (even one to a socket: the service would unlink the
    link and bind beside its target) — refuses to start (rc 2) naming
    --socket, is left as it was, and costs --work-dir nothing: the refusal
    comes before the work directory's `jobs` is emptied."""
    sdir = h.short_dir()
    svc = None  # a skip or a failed set-up below must not become an UnboundLocalError
    try:
        path = sdir / "there"
        target = sdir / "real.sock"
        if shape == "file":
            path.write_text("keep me", encoding="utf-8")
        elif shape == "directory":
            path.mkdir()
            (path / "inside").write_text("keep me", encoding="utf-8")
        elif shape == "fifo":
            os.mkfifo(path)
        elif shape == "link_to_a_socket":
            s = socket.socket(socket.AF_UNIX)
            s.bind(str(target))
            s.close()
            symlink_or_skip(target, path)
        else:
            (sdir / "plain").write_text("keep me", encoding="utf-8")
            path = sdir / "plain" / "g.sock"
        there = shape != "under_a_file"
        before = os.lstat(path) if there else None
        inflight = tmp_path / "s" / "work" / "jobs" / "inflight"
        inflight.parent.mkdir(parents=True)
        inflight.write_text("a judgement's tree", encoding="utf-8")
        svc = h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                        socket_path=path, wait=False)
        assert svc.proc.wait(60) == 2
        log = svc.log.read_text(encoding="utf-8")
        why = ": Not a directory" if shape == "under_a_file" else " exists and is not a socket"
        assert f"ERROR: --socket {str(path)!r}{why}" in log, log
        assert "Traceback" not in log, log
        if there:
            after = os.lstat(path)
            assert (after.st_mode, after.st_ino) == (before.st_mode, before.st_ino)
        else:
            assert (sdir / "plain").read_text(encoding="utf-8") == "keep me"
        if shape == "file":
            assert path.read_text(encoding="utf-8") == "keep me"
        elif shape == "directory":
            assert (path / "inside").read_text(encoding="utf-8") == "keep me"
        elif shape == "link_to_a_socket":
            assert stat.S_ISSOCK(os.lstat(target).st_mode)
        assert inflight.read_text(encoding="utf-8") == "a judgement's tree"
    finally:
        # A product that STARTS here is the regression this test is for: it
        # must not be left running (blind review of #4192).
        if svc is not None:
            svc.stop()
        shutil.rmtree(sdir, ignore_errors=True)


def test_a_socket_under_a_work_dir_not_made_yet_starts(tmp_path, world):
    """Second blind review: a check that --socket's directory is there, put
    before --work-dir is prepared, refused this — the directory is the one
    that start creates. It worked before #3983 and works."""
    sdir = h.short_dir()  # the socket path must fit AF_UNIX; tmp_path may not
    try:
        work = sdir / "s" / "work"
        assert not work.exists()
        with h.Service(sdir / "s", world["repo"], bin_dir=world["bin"],
                       socket_path=work / "g.sock") as svc:
            assert svc.call("GET", "/v1/status")[0] == 200
            assert stat.S_ISSOCK(os.lstat(work / "g.sock").st_mode)
    finally:
        shutil.rmtree(sdir, ignore_errors=True)


def test_limits_that_contradict_each_other_cost_the_work_dir_nothing(tmp_path, world):
    """Blind review of #4192: `_check_limits` has no side effect, and ran
    after --work-dir's `jobs` was emptied."""
    inflight = tmp_path / "s" / "work" / "jobs" / "inflight"
    inflight.parent.mkdir(parents=True)
    inflight.write_text("a judgement's tree", encoding="utf-8")
    svc = h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"], wait=False,
                    args=("--max-inflight-body-bytes", "1"))
    try:
        assert svc.proc.wait(60) == 2
        assert "--max-inflight-body-bytes 1 is below" in svc.log.read_text(encoding="utf-8")
        assert inflight.read_text(encoding="utf-8") == "a judgement's tree"
    finally:
        svc.stop()


_WORK_DIR_SHAPES = {
    # shape: the errno text the refusal must carry
    "a_file": "File exists",
    # #3981: a --work-dir is a private directory (the runtime entry): a
    # symlink is refused whatever it points at, and so is a directory that
    # is someone else's or gives group or others access.
    "a_dangling_link": "a symbolic link, not a directory",
    "a_link_to_a_private_directory": "a symbolic link, not a directory",
    "open_to_others": "mode 0755 gives group or others access; a private directory is 0700",
    "open_to_the_group": "mode 0710 gives group or others access; a private directory is 0700",
    "another_uids": "owned by uid 65534, not by this process",
    "under_a_file": "Not a directory",
    "through_a_link_loop": "Too many levels of symbolic links",
    "a_name_too_long": "File name too long",
    # `rmtree`'s own reason: swallowed, it was `mkdir`'s "File exists" for both
    "jobs_is_a_file": "Not a directory",
    "jobs_is_a_link": "a symbolic link, not a directory",
}


@pytest.mark.parametrize("shape", sorted(_WORK_DIR_SHAPES))
def test_a_work_dir_that_cannot_be_one_is_named_and_nothing_there_is_removed(
        tmp_path, world, shape):
    """#3983: the manifest's ``runtime`` kind pins --work-dir here. Each
    shape is a path the service cannot build in; it must refuse to start
    (rc 2) naming --work-dir and the reason, leave what was there, and
    leave an old socket at --socket alone — that one is replaced only by a
    service that starts."""
    work = tmp_path / "s" / "work"  # where `h.Service` puts --work-dir
    work.parent.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    kept = outside / "keep"
    kept.write_text("keep me", encoding="utf-8")
    plain = tmp_path / "plain"
    plain.write_text("keep me", encoding="utf-8")
    args: tuple = ()
    if shape == "a_file":
        work.write_text("keep me", encoding="utf-8")
        kept = work
    elif shape == "a_dangling_link":
        symlink_or_skip(tmp_path / "nowhere", work)
    elif shape == "a_link_to_a_private_directory":
        outside.chmod(0o700)
        (outside / "jobs" / "job-1").mkdir(parents=True)
        kept = outside / "jobs" / "job-1" / "left"
        kept.write_text("keep me", encoding="utf-8")
        symlink_or_skip(outside, work)
    elif shape in ("open_to_others", "open_to_the_group", "another_uids"):
        # what a crashed run left in jobs/ stays: the refusal comes first
        (work / "jobs" / "job-1").mkdir(parents=True)
        kept = work / "jobs" / "job-1" / "left"
        kept.write_text("keep me", encoding="utf-8")
        work.chmod({"open_to_others": 0o755, "open_to_the_group": 0o710}.get(shape, 0o700))
        if shape == "another_uids":
            if os.geteuid() != 0:
                pytest.skip("making a directory another uid owns needs root (run as "
                            "uid 65534 by test_a_work_dir_of_another_uid_is_refused_as_non_root)")
            os.chown(work, 65534, 65534)
    elif shape == "under_a_file":
        work = plain / "sub"
    elif shape == "through_a_link_loop":
        symlink_or_skip(tmp_path / "loop", tmp_path / "loop")
        work = tmp_path / "loop" / "sub"
    elif shape == "a_name_too_long":
        work = tmp_path / ("n" * 300)
    elif shape == "jobs_is_a_file":
        work.mkdir(mode=0o700)
        work.chmod(0o700)
        kept = work / "jobs"
        kept.write_text("keep me", encoding="utf-8")
    else:
        work.mkdir(mode=0o700)
        work.chmod(0o700)
        symlink_or_skip(outside, work / "jobs")
    if work != tmp_path / "s" / "work":
        args = ("--work-dir", str(work))  # the last one given is the one taken
    sdir = h.short_dir()
    svc = None
    try:
        old = sdir / "old.sock"
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(old))
        s.close()
        svc = h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"], args=args,
                        socket_path=old, wait=False)
        assert svc.proc.wait(60) == 2
        log = svc.log.read_text(encoding="utf-8")
        assert f"ERROR: --work-dir {work}: cannot be used as the work directory" in log, log
        assert _WORK_DIR_SHAPES[shape] in log, log
        assert "Traceback" not in log, log
        assert kept.read_text(encoding="utf-8") == "keep me"
        assert plain.read_text(encoding="utf-8") == "keep me"
        assert (outside / "keep").exists()
        assert stat.S_ISSOCK(os.lstat(old).st_mode), "the old socket went with a refused start"
    finally:
        if svc is not None:
            svc.stop()
        shutil.rmtree(sdir, ignore_errors=True)


def test_a_work_dir_path_cannot_forge_a_log_line(tmp_path, world):
    """The refusal shows the path through `safe_label`, as --repo's does: a
    newline in it would otherwise start a second `ERROR:` line."""
    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    work = f"{plain}/ev\nERROR: forged"
    svc = h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                    args=("--work-dir", work), wait=False)
    try:
        assert svc.proc.wait(60) == 2
        lines = svc.log.read_text(encoding="utf-8").splitlines()
        assert [ln for ln in lines if ln.startswith("ERROR:")] == [
            ln for ln in lines if "--work-dir" in ln], lines
        assert len([ln for ln in lines if ln.startswith("ERROR:")]) == 1, lines
    finally:
        svc.stop()


def test_a_work_dir_in_use_keeps_everything_but_its_jobs(tmp_path, world):
    """…and the other half of what the manifest says of --work-dir: a
    service that STARTS in a private directory already there (#3981: this
    euid's, 0700) empties `jobs` (what a crashed run left) and touches
    nothing else there, the directory's own mode included."""
    real = tmp_path / "s" / "work"
    (real / "jobs" / "job-9").mkdir(parents=True)
    (real / "jobs" / "job-9" / "left").write_text("x", encoding="utf-8")
    (real / "mine.txt").write_text("keep me", encoding="utf-8")
    (real / "other").mkdir()
    (real / "other" / "deep").write_text("keep me", encoding="utf-8")
    real.chmod(0o700)
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"]) as svc:
        assert svc.call("GET", "/v1/status")[0] == 200
        assert not (real / "jobs" / "job-9").exists()
        assert stat.S_IMODE(os.stat(real / "jobs").st_mode) == 0o700
        assert stat.S_IMODE(os.stat(real).st_mode) == 0o700
        assert (real / "mine.txt").read_text(encoding="utf-8") == "keep me"
        assert (real / "other" / "deep").read_text(encoding="utf-8") == "keep me"
    assert sorted(p.name for p in real.iterdir()) == ["jobs", "mine.txt", "other"]


def test_a_new_work_dir_is_0700_whatever_the_umask(tmp_path, world):
    """#3981: the runtime entry makes a --work-dir that is not there, and
    its `jobs`, exactly 0700 — a umask that takes the owner's write bit
    (0277) does not leave them 0500; nor the parents it makes on the way
    (blind review: one rule for every directory the entry makes)."""
    work = tmp_path / "s" / "made" / "work"
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   prelude="os.umask(0o277)\n", args=("--work-dir", str(work))) as svc:
        assert svc.call("GET", "/v1/status")[0] == 200
        assert stat.S_IMODE(os.lstat(work).st_mode) == 0o700
        assert stat.S_IMODE(os.lstat(work / "jobs").st_mode) == 0o700
        assert stat.S_IMODE(os.lstat(work.parent).st_mode) == 0o700


def test_a_work_dir_of_another_uid_is_refused_as_non_root(tmp_path, world):
    """#3981: the owner half of the private-directory rule, measured as a
    uid that is not root (the root run above makes the directory with
    chown; this one is the service as an ordinary user meeting a directory
    root made 0700). Refused naming --work-dir and the owner, its `jobs`
    left as it was."""
    setpriv = shutil.which("setpriv")
    if os.geteuid() != 0 or setpriv is None:
        pytest.skip("needs root and setpriv to run the service as uid 65534")
    base = Path(h.short_dir())  # /tmp: reachable by uid 65534
    try:
        base.chmod(0o755)
        work = base / "work"
        (work / "jobs" / "job-1").mkdir(parents=True)
        (work / "jobs" / "job-1" / "left").write_text("keep me", encoding="utf-8")
        work.chmod(0o700)  # root's, private to root
        sock_dir = base / "sock"
        sock_dir.mkdir()
        os.chown(sock_dir, 65534, 65534)
        repo = base / "repo"
        shutil.copytree(world["repo"], repo, symlinks=True)
        subprocess.run(["chown", "-R", "65534:65534", str(repo)], check=True, timeout=60)
        launcher = base / "launcher.py"
        launcher.write_text(
            "import sys\n"
            f"sys.path[:0] = [{str(h.OPS)!r}, {str(h.TOOLS)!r}]\n"
            "import generator_service as gs\n"
            "sys.exit(gs.main(sys.argv[1:]))\n", encoding="utf-8")
        launcher.chmod(0o644)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(HOME=str(base), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
                   PATH="/usr/bin:/bin")
        proc = subprocess.run(
            [setpriv, "--reuid=65534", "--regid=65534", "--clear-groups",
             sys.executable, "-s", str(launcher), "--socket", str(sock_dir / "g.sock"),
             "--repo", str(repo), "--config-subdir", "conf.d", "--work-dir", str(work),
             "--git", h.GIT, "--warm-ref="],
            env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert proc.returncode == 2, proc.stderr
        assert (f"ERROR: --work-dir {work}: cannot be used as the work directory: "
                "[Errno 1] owned by uid 0, not by this process (euid 65534)") in proc.stderr, \
            proc.stderr
        assert (work / "jobs" / "job-1" / "left").read_text(encoding="utf-8") == "keep me"
        assert not (sock_dir / "g.sock").exists()
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_status_reports_versions(world):
    status, st = world["svc"].call("GET", "/v1/status")
    assert status == 200
    assert set(st) == {"policy", "generator_version", "generator_too_old",
                       "da_guard_version", "self_check", "tool_fault", "ready",
                       "cache_base_coverage_ratio", "warm", "capabilities"}
    assert st["capabilities"] == list(_gsvc_proto.CAPABILITIES) == ["render", "explain"]
    assert st["policy"] == {"configured": False, "available": True, "sha256": None,
                            "error": None, "min_generator_version": None}
    assert st["self_check"] == {"state": "passed", "failures": [], "running": False}
    assert _gsvc_proto.self_check_problem(st["self_check"]) is None
    assert st["ready"] is True and st["tool_fault"] is None
    m = world["svc"].metrics()
    info = [k for k in m if k.startswith("da_generator_build_info")]
    assert info and f'generator_version="{st["generator_version"]}"' in info[0]


def test_help_names_every_default(tmp_path):
    out = subprocess.run([sys.executable, str(h.OPS / "generator_service.py"), "--help"],
                         capture_output=True, text=True, encoding="utf-8",
                         check=True, timeout=120).stdout
    for flag in ("--max-judgement-seconds", "--deadline-reserve-seconds",
                 "--memory-limit-bytes", "--cache-max-bytes", "--max-queue",
                 "--max-body-bytes"):
        assert flag in out
    assert out.count("(default:") >= 6


# ── the limits are honoured (each flag changes the answer) ───────────────

def test_judgement_seconds_and_body_limits(tmp_path, world):
    bin_dir, env = _held_da_read(tmp_path, f"  {SLEEP} 3\n")
    commit = world["commits"]["clean+extra"]
    with h.Service(tmp_path / "s", world["repo"], bin_dir=bin_dir, env=env,
                   args=("--max-judgement-seconds", "1",
                         "--max-body-bytes", "300")) as svc:
        # the loader alone takes 3 s: a deadline answer means the 1 s limit
        # applied (without it, the harness's 600 s would let this pass)
        status, doc = svc.validate(commit)
        assert (doc["result"], doc["reason"]) == ("rejected", "deadline")
        status, doc = svc.validate(commit, [{"path": "x.yaml",
                                             "content_b64": h.b64("a" * 300)}])
        assert status == 413


def test_result_and_transfer_limits(tmp_path, world):
    commit = world["commits"]["clean+extra"]
    with h.Service(tmp_path / "a", world["repo"], bin_dir=world["bin"],
                   args=("--max-cache-transfer-bytes", "0")) as svc:
        status, doc = svc.validate(commit)
        assert doc["result"] == "pass" and doc["cache"]["stored"] > 0
        assert svc.metrics()["da_generator_cache_entries"] == 0  # all dropped
        status, doc = svc.validate(commit)
        assert doc["cache"]["hits"] == 0  # nothing came back to reuse
    # #4570: a result over --max-result-bytes is measured by the judgement
    # process and answered too_large (its size in the log) ...
    with h.Service(tmp_path / "b", world["repo"], bin_dir=world["bin"],
                   args=("--max-result-bytes", str(_gsvc_proto.MIN_RESULT_BYTES))) as svc:
        # Enough written files that `validated` (a sha256 each) is over the
        # smallest limit the service starts with.
        writes = [{"path": f"pad-{i:02d}.yaml", "content_b64": h.b64(cases._tenant(f"pad-{i:02d}"))}
                  for i in range(_gsvc_proto.MIN_RESULT_BYTES // 64)]
        status, doc = svc.validate(commit, writes)
        assert (doc["result"], doc["reason"]) == ("rejected", "too_large")
    assert "rejected (too_large)" in (tmp_path / "b" / "service.log").read_text(encoding="utf-8")
    # A limit too small for even that answer is refused at start
    # (test_a_max_result_bytes_outside_its_range_refuses_to_start), so no
    # result over the limit is a frame the service drops unread (incomplete).


# ── E1: cache entries stream back; E2: warming, pre-emptible ─────────────

def _many_tenants(n: int) -> dict[str, str]:
    files = {"_defaults.yaml": cases.FIXTURES["clean"]["_defaults.yaml"]}
    for i in range(n):
        files[f"tn-{i:02d}.yaml"] = cases._tenant(f"tn-{i:02d}")
    return files


def _slow_parse(log: Path, delay: float, *, slow: str = "judgement",
                warm_exits: bool = False) -> str:
    """Launcher prelude: in the forked processes of kind *slow*
    (``judgement`` or ``warm``) every real parse is logged and sleeps
    *delay*, so that kind takes a known, long time on any host; the other
    kind parses at full speed, unlogged — so a warming run starting right
    after a response cannot add to a judgement's count. *warm_exits* makes
    every warming run end at once, having parsed nothing."""
    return (
        "import time, _lib_parse_cache as _pc, _gsvc_child as _gc\n"
        # ADR-203 step 4: a miss is read through parse-tree and stored once
        # converted — the store is where one file's read ends.
        "_orig_store = _pc.ParseCache.store\n"
        "_SLOW = [False]\n"
        "def _slow(self, key, value):\n"
        "    if _SLOW[0]:\n"
        f"        with open({str(log)!r}, 'a', encoding='utf-8') as fh:\n"
        "            fh.write('p\\n')\n"
        f"        time.sleep({delay})\n"
        "    return _orig_store(self, key, value)\n"
        "_pc.ParseCache.store = _slow\n"
        "_orig_run_child = _gc.run_child\n"
        "def _run_child(job, fd):\n"
        f"    if job.warm and {warm_exits!r}:\n"
        "        os._exit(1)\n"
        f"    _SLOW[0] = job.warm == {slow == 'warm'!r}\n"
        "    return _orig_run_child(job, fd)\n"
        "_gc.run_child = _run_child\n")


def _lines(p: Path) -> int:
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


def _wait_metric(svc, name: str, at_least: float, timeout: float = 60.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        m = svc.metrics()
        if m.get(name, 0) >= at_least:
            return m
        time.sleep(0.1)
    raise AssertionError(f"{name} never reached {at_least}: {svc.metrics()}")


def test_killed_judgements_keep_their_parses_until_one_passes(tmp_path, world):
    """E1: the deadline is shorter than a cold judgement. Each killed attempt
    hands back what it finished parsing, so the cache grows with every
    attempt; nothing already cached is parsed again; and one attempt passes,
    parsing exactly what was still missing.

    ⛔ "each attempt parses fewer than the one before" is NOT a property of
    E1: a killed attempt's last parses may still be in the pipe when it is
    killed, so the next attempt parses them again and then gets further —
    its count can be larger (CI saw [21, 22, 20, 0]). The bound that holds is
    against what is cached, not against the previous attempt's count.

    A cold judgement is 61 parses × 0.15 s ≈ 9 s of sleeps against a 3 s
    limit, so the first attempt is killed on any host. What remains timed is
    only that a 3 s attempt gets past its fixed start (fork, git, the tree)
    and into parsing; the attempt count is bounded by (1), not by a guess at
    the host's speed."""
    repo = h.init_repo(tmp_path / "r")
    commit = h.commit_tree(repo, _many_tenants(30))
    log = tmp_path / "parses.log"
    # the warming run the new base schedules ends at once, parsing nothing
    # (E2 is tested on its own below)
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"],
                   prelude=_slow_parse(log, 0.15, warm_exits=True),
                   args=("--max-judgement-seconds", "3")) as svc:
        counts, results, cached_before = [], [], []
        for _attempt in range(80):  # (1) bounds it by the 61 keys
            cached_before.append(svc.metrics()["da_generator_cache_entries"])
            before = _lines(log)
            status, doc = svc.validate(commit)
            assert status == 200, doc
            counts.append(_lines(log) - before)
            results.append(doc["result"] if doc["result"] != "rejected"
                           else doc["reason"])
            if doc["result"] == "rejected":
                assert doc["cache"]["received"] > 0, doc  # kept, not lost
                after = svc.metrics()["da_generator_cache_entries"]
                if after == cached_before[-1]:
                    cached_before.append(after)  # no progress: (1) fails on it
                    break
            else:
                break
        total = svc.metrics()["da_generator_cache_entries"]
    assert cached_before[0] == 0, cached_before
    # (1) every killed attempt handed something back: the cache before each
    # attempt grows strictly up to the one that passes
    assert all(a < b for a, b in zip(cached_before, cached_before[1:])), \
        (cached_before, counts, results)
    assert results[0] == "deadline" and results[-1] == "pass", results
    assert set(results[:-1]) == {"deadline"}, results
    # (2) what is cached is not parsed again
    assert all(n <= total - c for n, c in zip(counts, cached_before)), \
        (counts, cached_before, total)
    # (3) the passing attempt parsed exactly what was still missing (0 when
    # nothing was), and handed all of it back
    assert counts[-1] == total - cached_before[-1], (counts, cached_before, total)


def test_startup_warming_leaves_only_the_changed_file_to_parse(tmp_path, world):
    """E2: --warm-ref (HEAD) is warmed at start; the first request then
    parses only the file it changes."""
    repo = h.init_repo(tmp_path / "r")
    files = _many_tenants(10)
    commit = h.commit_tree(repo, files)
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"],
                   args=("--warm-ref", "HEAD")) as svc:
        m = _wait_metric(svc, 'da_generator_warm_runs_total{outcome="completed"}', 1)
        assert m["da_generator_cache_base_coverage_ratio"] == 1.0
        _s, st = svc.call("GET", "/v1/status")
        assert st["warm"]["commit"] == commit and st["cache_base_coverage_ratio"] == 1.0
        assert st["warm"]["pinned_commit"] == commit
        body = files["tn-03.yaml"] + f"# {uuid.uuid4().hex}\n"
        status, doc = svc.validate(commit, [{"path": "tn-03.yaml",
                                             "content_b64": h.b64(body)}])
        assert status == 200 and doc["result"] == "pass", doc
        # a tenant file is read in two modes (routing read + declarations)
        assert doc["cache"]["parses"] == 2, doc["cache"]
        assert doc["cache"]["hits"] > 0
        # the request's base is the warmed (pinned) one: nothing more to warm
        time.sleep(0.5)
        m = svc.metrics()
        assert sum(v for k, v in m.items()
                   if k.startswith("da_generator_warm_runs_total")) == 1


def test_a_request_preempts_warming(tmp_path, world):
    """E2: a request arriving during a warming run does not wait for it:
    the warming run is ended (preempted), what it parsed stays cached.
    Only the warming run is slowed (61 parses × 0.5 s): after 4 of them it
    has ≥ 28 s of sleeps left, so a request that waited for it would show a
    queue wait of that order; the judgement itself parses at full speed."""
    repo = h.init_repo(tmp_path / "r")
    commit = h.commit_tree(repo, _many_tenants(30))
    log = tmp_path / "parses.log"
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"],
                   prelude=_slow_parse(log, 0.5, slow="warm"),
                   args=("--warm-ref", "HEAD", "--warm-seconds", "300")) as svc:
        _until(lambda: _lines(log) >= 4, "warming has parsed (3 handed back)")
        status, doc = svc.validate(commit)
        assert status == 200 and doc["result"] == "pass", doc
        assert doc["queue_wait_ms"] < 15000, doc["queue_wait_ms"]  # vs ≥ 28 s left
        assert doc["cache"]["hits"] > 0  # the preempted run's parses were kept
        m = svc.metrics()
        assert m['da_generator_warm_runs_total{outcome="preempted"}'] == 1
        assert m['da_generator_warm_runs_total{outcome="completed"}'] == 0


def test_an_unresolvable_warm_ref_is_logged_and_counted(tmp_path, world):
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--warm-ref", "no-such-ref")) as svc:
        m = svc.metrics()
        assert m['da_generator_warm_runs_total{outcome="failed"}'] == 1
        _s, st = svc.call("GET", "/v1/status")
        assert st["ready"] is True and "no-such-ref" in st["warm"]["error"]
        assert svc.validate(world["commits"]["clean"])[1]["result"] == "pass"
    assert "does not resolve" in svc.log.read_text(encoding="utf-8")


def test_pinning_follows_the_latest_request_base(tmp_path, world):
    """E2: the warm commit is pinned before any request; afterwards the pin
    follows the latest request's base, and a warming run of another commit
    does not move it."""
    repo = h.init_repo(tmp_path / "r")
    first = h.commit_tree(repo, _many_tenants(3))
    second = h.commit_tree(repo, _many_tenants(4))  # HEAD
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"],
                   args=("--warm-ref", "HEAD")) as svc:
        _wait_metric(svc, 'da_generator_warm_runs_total{outcome="completed"}', 1)
        assert svc.call("GET", "/v1/status")[1]["warm"]["pinned_commit"] == second
        svc.validate(first)  # a new base: pinned now, and warmed after
        _wait_metric(svc, 'da_generator_warm_runs_total{outcome="completed"}', 2)
        _s, st = svc.call("GET", "/v1/status")
        assert st["warm"]["pinned_commit"] == first
        assert st["cache_base_coverage_ratio"] == 1.0


def test_a_judgement_does_not_hold_other_clients_connections(tmp_path, world):
    """A forked process must not keep the service's client sockets open: C,
    queued when B is forked, expires while B runs — its answer must end
    (EOF) then, not when B ends. A and B are held in Alertmanager's loader
    until released."""
    bin_dir, gate, env = _gate(tmp_path)
    commit = world["commits"]["clean+extra"]
    with h.Service(tmp_path / "s", world["repo"], bin_dir=bin_dir, env=env) as svc, \
            ThreadPoolExecutor(4) as pool:
        a = pool.submit(svc.validate, commit)
        _until(lambda: (gate / "started-0").exists(), "A in the loader")
        b = pool.submit(svc.validate, commit)
        _until(lambda: svc.metrics()["da_generator_queue_depth"] == 1, "B queued")
        # 10 s: room for A to end and B to be forked while C still waits
        c = pool.submit(svc.validate, commit, None, 15000)
        _until(lambda: svc.metrics()["da_generator_queue_depth"] == 2, "C queued")
        (gate / "release-0").touch()  # A ends; B is forked with C queued
        _until(lambda: (gate / "started-1").exists(), "B in the loader")
        assert not c.done(), "C ended before B was forked: nothing was tested"
        status, doc = c.result()
        assert (doc["result"], doc["reason"]) == ("rejected", "deadline")
        assert not b.done()  # C's answer ended while B still runs
        (gate / "release-1").touch()
        assert a.result()[1]["result"] == b.result()[1]["result"] == "pass"


# ── round 2: admission, malformed input, zombies, shutdown ───────────────

def _hwm_kib(pid: int) -> int:
    with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmHWM"):
                return int(line.split()[1])
    raise AssertionError("no VmHWM")


def _post_head(length: int) -> bytes:
    return (f"POST /v1/validate HTTP/1.1\r\nHost: g\r\n"
            f"Content-Length: {length}\r\n\r\n").encode()


def test_body_bytes_are_admitted_before_they_are_read(tmp_path, world):
    """#2901 R1 (the blind review's exp_mem): many clients each sending most
    of a large body do not grow the service's memory with their number —
    past the in-flight budget they are answered busy without being read —
    and a legitimate request gets a verdict or busy, never a 503."""
    commit = world["commits"]["clean"]
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"]) as svc:
        pid = svc.proc.pid
        base = _hwm_kib(pid)
        length = 3 * 1024 * 1024
        socks, answered = [], 0
        for _ in range(20):
            s = socket.socket(socket.AF_UNIX)
            s.connect(str(svc.socket))
            s.settimeout(10)
            s.sendall(_post_head(length))
            socks.append(s)
        chunk = b"x" * (256 * 1024)
        for s in socks:
            try:
                for _ in range(10):  # 2.5 of 3 MiB
                    s.sendall(chunk)
            except OSError:
                pass  # answered busy and closed after its linger: nothing kept
        time.sleep(0.5)
        grew = _hwm_kib(pid) - base
        status, doc = svc.validate(commit)
        assert status == 200 and doc["result"] in ("pass", "rejected"), doc
        if doc["result"] == "rejected":
            assert doc["reason"] == "busy"
        for s in socks:
            s.close()
        assert grew < 24 * 1024, grew    # not 20 × 2.5 MiB
        _inflight_released(svc)
        assert svc.validate(commit)[1]["result"] == "pass"
        # one fits the budget, the rest are answered busy unread
        assert svc.metrics()['da_generator_rejections_total{reason="busy"}'] >= 15


def test_connection_slots_answer_busy_and_never_503(tmp_path, world):
    """#2901 R1 (the blind review's exp_fd): idle connections past the slot
    limit are answered busy and closed; a legitimate request is never 503."""
    commit = world["commits"]["clean"]
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   prelude="import resource; resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))\n",
                   args=("--max-connections", "20")) as svc:
        idle = []
        for _ in range(56):
            s = socket.socket(socket.AF_UNIX)
            s.connect(str(svc.socket))
            idle.append(s)
        time.sleep(0.5)
        # every slot is held (the readiness probe's slot may just have been
        # freed, so the legitimate request may get it): busy or a verdict,
        # never 503 / EMFILE
        status, doc = svc.validate(commit, timeout=30)
        assert status == 200 and (doc["result"] == "pass"
                                  or (doc["result"], doc["reason"]) == ("rejected", "busy")), doc
        for s in idle:
            s.close()
        _wait_metric(svc, 'da_generator_rejections_total{reason="busy"}', 56 - 20)
        # only the metrics request itself is still open
        _until(lambda: svc.metrics()["da_generator_connections"] == 1,
               "the idle connections' slots given back")
        status, doc = svc.validate(commit)
        assert (status, doc["result"]) == (200, "pass"), doc


def test_a_too_low_descriptor_limit_refuses_to_start(tmp_path, world):
    svc = h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                    prelude="import resource; resource.setrlimit(resource.RLIMIT_NOFILE, (40, 40))\n",
                    wait=False)
    assert svc.proc.wait(60) == 2
    assert "RLIMIT_NOFILE" in svc.log.read_text(encoding="utf-8")
    svc.stop()


@pytest.mark.parametrize("raw_request", [
    "POST /v1/validate HTTP/1.1\r\nContent-Length: ²\r\n\r\n".encode("latin-1"),
    b"POST /v1/validate HTTP/1.1\r\nContent-Length: +5\r\n\r\nxxxxx",
], ids=["superscript-digit", "signed"])
def test_a_non_ascii_or_signed_content_length_is_400(world, raw_request):
    status, _h, _b = world["svc"].raw(raw_request)
    assert status == 400


@pytest.mark.parametrize("body", [
    b'{"base_commit": "' + b"a" * 40 + b'", "writes": [], "deadline_ms": 1' + b"0" * 400 + b"}",
    b'{"base_commit": "' + b"a" * 40 + b'", "writes": [], "deadline_ms": -1' + b"0" * 400 + b"}",
    b'{"base_commit": "' + b"a" * 40 + b'", "writes": [], "deadline_ms": -5}',
    b'{"base_commit": "' + b"a" * 40 + b'", "writes": [], "deadline_ms": true}',
    b"[" * 200000,
], ids=["deadline-10e400", "deadline-minus-10e400", "deadline-negative", "deadline-bool",
        "json-depth"])
def test_inputs_that_used_to_end_the_connection_are_400(world, body):
    """#2901 O1: no empty answer, no traceback."""
    status, _h, data = world["svc"].raw(_post_head(len(body)) + body)
    assert status == 400 and json.loads(data)["error"] == "BAD_REQUEST"
    assert "Traceback" not in world["svc"].log.read_text(encoding="utf-8")


def test_two_content_lengths_are_400_even_if_the_first_fits(world):
    """#2901 R7 (N14): a valid body under the first of two Content-Length
    headers is still refused."""
    body = json.dumps({"base_commit": world["commits"]["clean"], "writes": [],
                       "deadline_ms": 25000}).encode()
    raw = (f"POST /v1/validate HTTP/1.1\r\nContent-Length: {len(body)}\r\n"
           f"Content-Length: {len(body) + 7}\r\n\r\n").encode() + body
    status, _h, _b = world["svc"].raw(raw)
    assert status == 400


def _parent_of(pid: int) -> int | None:
    """The parent of *pid*, or None once it is gone."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            return int(fh.read().rsplit(")", 1)[1].split()[1])
    except OSError:
        return None


def test_no_zombies_are_left_after_a_deadline(tmp_path, world):
    """#2901 R3: the service is a child subreaper, so what a killed judgement
    leaves (the loader, its sleep) is re-parented to it and collected.

    #3557: waited for as a state — every process the loader recorded is gone
    from under the service — not as "no zombie at this moment", which also
    holds while a killed process has not finished ending; and counted against
    what the loader recorded, not against 2 per judgement, which assumed each
    reached the loader within its 6 s."""
    pid_dir = tmp_path / "pids"
    pid_dir.mkdir()
    bin_dir, env = _held_da_read(
        tmp_path, f'  echo $$ >> "$GSVC_PID_DIR/pids"\n  {SLEEP} 60 &\n'
                  f'  echo $! >> "$GSVC_PID_DIR/pids"\n  wait\n',
        {"GSVC_PID_DIR": str(pid_dir)})
    with h.Service(tmp_path / "s", world["repo"], bin_dir=bin_dir, env=env) as svc:
        for _ in range(3):
            # 6 s: room to reach the loader on a slow host; the deadline is
            # what ends it (the loader's sleep is 60 s)
            status, doc = svc.validate(world["commits"]["clean+extra"], deadline_ms=11000)
            assert (doc["result"], doc["reason"]) == ("rejected", "deadline")
        recorded = pid_dir / "pids"
        pids = [int(p) for p in recorded.read_text().split()] if recorded.exists() else []
        assert pids, "no judgement reached the loader within its 6 s: nothing was tested"
        # still under the service: its child (a zombie or not yet ended), or
        # the child of one of them (a sleep whose loader is ending)
        ours = {svc.proc.pid, *pids}
        _until(lambda: not any(_parent_of(p) in ours for p in pids),
               f"every process the loader recorded collected ({pids})")
        _until(lambda: h.zombies_of(svc.proc.pid) == [], "no zombie under the service")
        assert svc.metrics()["da_generator_orphans_reaped_total"] >= len(pids)


# Call 0 also starts a process in a session of its own (and off the reading's
# output), which the service's kill of the judgement's group does not reach:
# it outlives that judgement and is re-parented to the service. Then every
# call waits at the gate, as in _GATED_READING.
_ESCAPING_READING = (
    'd="$GSVC_GATE_DIR"\n'
    'n=0\n'
    'while [ -e "$d/started-$n" ]; do n=$((n+1)); done\n'
    'if [ "$n" = 0 ]; then\n'
    f"  '{sys.executable}' -c 'import os, sys; os.setsid(); "
    'fd = os.open(sys.argv[1] + ".tmp", os.O_WRONLY | os.O_CREAT, 0o600); '
    "os.write(fd, str(os.getpid()).encode()); os.close(fd); "
    'os.rename(sys.argv[1] + ".tmp", sys.argv[1]); '
    "os.execv(sys.argv[2], [sys.argv[2], \"600\"])' "
    f'"$d/orphan.pid" \'{SLEEP}\' </dev/null >/dev/null 2>&1 &\n'
    'fi\n'
    + _GATED_READING.split("\n", 3)[3])


def test_an_orphan_that_ends_during_another_run_is_collected_then(tmp_path, world):
    """#3557: an orphan that ends while a later judgement runs is collected
    when it ends (its SIGCHLD), not when that judgement does. The orphan is
    ended by the test while the judgement is held at the gate, so "it ended
    during another run" is a fact, not a race the host's load decides."""
    gate = tmp_path / "gate"
    gate.mkdir()
    bin_dir, env = _held_da_read(tmp_path, _ESCAPING_READING,
                                 {"GSVC_GATE_DIR": str(gate)})
    commit = world["commits"]["clean+extra"]
    pid_file = gate / "orphan.pid"
    orphan = None
    with h.Service(tmp_path / "s", world["repo"], bin_dir=bin_dir, env=env) as svc, \
            ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(svc.validate, commit)
            _until(pid_file.exists, "the orphan of the first judgement started")
            orphan = int(pid_file.read_text())
            (gate / "release-0").touch()
            doc = first.result()[1]
            assert doc["result"] == "pass", doc
            _until(lambda: _parent_of(orphan) == svc.proc.pid,
                   "the orphan re-parented to the service")
            before = svc.metrics()["da_generator_orphans_reaped_total"]
            second = pool.submit(svc.validate, commit)
            _until(lambda: (gate / "started-1").exists(), "the second judgement in the loader")
            os.kill(orphan, signal.SIGKILL)
            try:
                _until(lambda: _parent_of(orphan) != svc.proc.pid,
                       "the orphan collected while the second judgement runs")
            except AssertionError:
                raise AssertionError(
                    f"the orphan {orphan} was not collected while the second "
                    f"judgement runs; the service's zombies: "
                    f"{h.zombies_of(svc.proc.pid)}") from None
            assert not second.done()  # collected during that run, not after it
            assert svc.metrics()["da_generator_orphans_reaped_total"] >= before + 1
            (gate / "release-all").touch()
            assert second.result()[1]["result"] == "pass"
        finally:
            (gate / "release-all").touch()
            if orphan is not None and _parent_of(orphan) == svc.proc.pid:
                os.kill(orphan, signal.SIGKILL)


# In the service process only (its forks inherit the patch, not the pid):
# every fork's pid, every pid wait4/waitpid collects, every signal target.
_SIGNAL_LOG = """
import os
_svc_pid = os.getpid()
_log_path = os.environ["GSVC_SIGNAL_LOG"]
def _log(event, pid):
    if os.getpid() == _svc_pid:
        with open(_log_path, "a", encoding="utf-8") as fh:
            fh.write(f"{event} {pid}\\n")
def _wrap(name, event, of_result):
    real = getattr(os, name)
    def wrapped(*args, **kwargs):
        if not of_result:
            _log(event, args[0])
        result = real(*args, **kwargs)
        if of_result:
            pid = result if isinstance(result, int) else result[0]
            if pid > 0:
                _log(event, pid)
        return result
    setattr(os, name, wrapped)
_wrap("fork", "fork", True)
_wrap("wait4", "reap", True)
_wrap("waitpid", "reap", True)
_wrap("kill", "kill", False)
_wrap("killpg", "kill", False)
"""


def test_no_signal_is_sent_to_a_pid_after_it_was_collected(tmp_path, world):
    """#3923: once ``wait4`` has collected a judgement, its pid (and process
    group id) can be reused by an unrelated process, so the kill of "what
    the run left running" comes before that ``wait4``, while the run is a
    zombie that holds both numbers. Checked as the order the service itself
    made the calls in: no kill (``kill`` or ``killpg``) names a pid between
    the reap that collected it and a later fork that returned it again."""
    log = tmp_path / "signals-3923.log"
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   prelude=_SIGNAL_LOG, env={"GSVC_SIGNAL_LOG": str(log)}) as svc:
        for _ in range(2):
            status, doc = svc.validate(world["commits"]["clean"])
            assert status == 200 and doc["result"] == "pass", doc
    events = [line.split() for line in log.read_text(encoding="utf-8").splitlines()]
    forked = [int(pid) for event, pid in events if event == "fork"]
    assert len(forked) >= 2, events  # the judgements ran: something was tested
    collected: set[int] = set()
    late = []
    for event, raw in events:
        pid = abs(int(raw))
        if event == "fork":
            collected.discard(pid)
        elif event == "reap":
            collected.add(pid)
        elif pid in collected:
            late.append(pid)
    assert late == [], f"signals sent to already-collected pids {late}: {events}"
    # the run's own kill still happens, before its reap
    for pid in forked:
        order = [e for e, p in events if abs(int(p)) == pid]
        assert "kill" in order and order.index("kill") < order.index("reap"), order


def _outcome_of(pending) -> str:
    """What a submitted ``svc.validate`` came to, for a failure message."""
    if not pending.done():
        return "still running"
    try:
        return repr(pending.result())
    except Exception as exc:  # noqa: BLE001 — reported, not handled
        return f"raised {exc!r}"


def test_shutdown_ends_the_running_judgement(tmp_path, world):
    """#2901 R7 (N19): SIGTERM while judging ends the judgement's whole group."""
    pid_dir = tmp_path / "pids"
    pid_dir.mkdir()
    bin_dir, env = _held_da_read(tmp_path, _SLOW_READING, {"GSVC_PID_DIR": str(pid_dir)})
    svc = h.Service(tmp_path / "s", world["repo"], bin_dir=bin_dir, env=env)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(svc.validate, world["commits"]["clean"])
        end = time.monotonic() + 30
        while not (pid_dir / "grandchild.pid").exists() and not pending.done() \
                and time.monotonic() < end:
            time.sleep(0.05)
        if not (pid_dir / "grandchild.pid").exists():
            # #3174: a judgement that never reached the loader (e.g. rejected
            # before it) says why here, instead of a FileNotFoundError below.
            svc.stop()
            pytest.fail("the loader's child never started; the judgement: "
                        + _outcome_of(pending) + "; service log: "
                        + svc.log.read_text(encoding="utf-8", errors="replace")[-2000:])
        pids = [int((pid_dir / n).read_text().strip())
                for n in ("da-read.pid", "grandchild.pid")]
        svc.stop()
        with pytest.raises(Exception):
            pending.result()
    end = time.monotonic() + 5
    while any(h.alive(p) and p not in h.zombies_of(1) for p in pids) \
            and time.monotonic() < end:
        time.sleep(0.05)
    still = [p for p in pids if h.alive(p) and p not in h.zombies_of(1)]
    assert still == [], still


def _hold_body(svc, length: int) -> socket.socket:
    """A request admitted with *length* reserved whose body never completes."""
    s = socket.socket(socket.AF_UNIX)
    s.connect(str(svc.socket))
    s.sendall(_post_head(length) + b"{")
    _until(lambda: svc.metrics()["da_generator_inflight_body_bytes"] >= length,
           f"{length} body bytes reserved")
    return s


def _inflight_released(svc) -> None:
    _until(lambda: svc.metrics()["da_generator_inflight_body_bytes"] == 0,
           "every reserved body byte given back")


def test_an_inflight_budget_below_the_largest_body_refuses_to_start(tmp_path, world):
    """#2901 N5: a request between the two limits could never be admitted."""
    svc = h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                    args=("--max-body-bytes", "1000",
                          "--max-inflight-body-bytes", "999"), wait=False)
    assert svc.proc.wait(60) == 2
    assert "--max-inflight-body-bytes" in svc.log.read_text(encoding="utf-8")
    svc.stop()


def test_inflight_budget_and_writes_limit_flags(tmp_path, world):
    """Each admission flag changes the answer it bounds."""
    commit = world["commits"]["clean"]
    two = [{"path": "x.yaml", "delete": True}, {"path": "y.yaml", "delete": True}]
    with h.Service(tmp_path / "a", world["repo"], bin_dir=world["bin"],
                   args=("--max-body-bytes", "300",
                         "--max-inflight-body-bytes", "300")) as svc:
        held = _hold_body(svc, 250)  # admitted, its body never completes
        status, doc = svc.validate(commit)  # ~90 bytes: 250 + 90 > 300
        assert status == 200 and (doc["result"], doc["reason"]) == ("rejected", "busy")
        held.close()
        _inflight_released(svc)
        assert svc.validate(commit)[1]["result"] == "pass"
    with h.Service(tmp_path / "c", world["repo"], bin_dir=world["bin"],
                   args=("--max-body-bytes", "200",
                         "--max-inflight-body-bytes", "200")) as svc:
        # each request's bytes are given back when it is answered: five in a
        # row fit a budget that holds two at once
        for _ in range(5):
            assert svc.validate(commit)[1]["result"] == "pass"
        assert svc.metrics()["da_generator_inflight_body_bytes"] == 0
    with h.Service(tmp_path / "b", world["repo"], bin_dir=world["bin"],
                   args=("--max-writes", "1")) as svc:
        status, doc = svc.validate(commit, two)
        assert (status, doc) == (400, {"error": "BAD_REQUEST"}), doc
        assert svc.validate(commit, two[:1])[1]["result"] == "pass"


def test_reading_the_body_counts_against_the_deadline(tmp_path, world):
    """#2901 O6: the clock starts when the header has been read."""
    body = json.dumps({"base_commit": world["commits"]["clean"], "writes": [],
                       "deadline_ms": 25000}).encode()
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--max-judgement-seconds", "1.5")) as svc:
        s = socket.socket(socket.AF_UNIX)
        s.connect(str(svc.socket))
        s.settimeout(30)
        s.sendall(_post_head(len(body)))
        time.sleep(4.0)  # far longer than the whole 1.5 s budget
        s.sendall(body)
        data = b""
        while chunk := s.recv(65536):
            data += chunk
        s.close()
        doc = json.loads(data.split(b"\r\n\r\n", 1)[1])
        assert (doc["result"], doc["reason"]) == ("rejected", "deadline")


def test_a_busy_answer_reaches_a_client_still_sending_its_body(tmp_path, world):
    """#2901 R1: answered busy before its body is read, the connection is
    half-closed and drained, so the client reads the answer rather than a
    reset."""
    body = b"x" * (2 * 1024 * 1024)
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--max-body-bytes", str(3 * 1024 * 1024),
                         "--max-inflight-body-bytes", str(3 * 1024 * 1024))) as svc:
        held = _hold_body(svc, 2 * 1024 * 1024)  # 2 of the 3 MiB reserved
        status, _h, data = svc.raw(_post_head(len(body)) + body)
        held.close()
        doc = json.loads(data)
        assert status == 200 and (doc["result"], doc["reason"]) == ("rejected", "busy")


# ── --config-subdir spellings (CodeRabbit on #3015) ─────────────────────

def _verdict(doc: dict) -> tuple:
    return (doc["result"], doc["rc"],
            _norm(doc["findings"], Path(doc["findings"]["config_dir"])))


def _root_repo(path: Path) -> tuple[Path, dict[str, str]]:
    """The fixtures again, with conf.d at the repository's root."""
    repo = h.init_repo(path)
    commits = {}
    for fx in FIXTURES:
        for child in repo.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        h.write_tree(repo, _split(fx)[0])
        h.run_git(repo, "add", "-A")
        h.run_git(repo, "commit", "-q", "--allow-empty", "-m", fx)
        commits[fx] = h.run_git(repo, "rev-parse", "HEAD")
    return repo, commits


def test_config_subdir_spellings_judge_the_same_tree(tmp_path, world):
    """`./conf.d` judges like `conf.d`, and `.` like `""` (the root): before
    the start-up normalisation `./conf.d` matched no ls-tree path, so every
    write came back as findings on an empty tree."""
    root_repo, root_commits = _root_repo(tmp_path / "rootrepo")
    with h.Service(tmp_path / "dot", world["repo"], bin_dir=world["bin"],
                   subdir="./conf.d") as dotted, \
         h.Service(tmp_path / "r1", root_repo, bin_dir=world["bin"],
                   subdir=".") as dot_root, \
         h.Service(tmp_path / "r2", root_repo, bin_dir=world["bin"],
                   subdir="") as empty_root:
        results = set()
        for fx in FIXTURES:
            _base, write = _split(fx)
            writes = [{"path": write,
                       "content_b64": h.b64(cases.FIXTURES[fx][write])}]
            plain = _verdict(world["svc"].validate(world["commits"][fx], writes)[1])
            assert _verdict(dotted.validate(world["commits"][fx], writes)[1]) == plain, fx
            at_root = _verdict(dot_root.validate(root_commits[fx], writes)[1])
            assert at_root == _verdict(empty_root.validate(root_commits[fx], writes)[1]), fx
            assert at_root == plain, fx
            results.add(plain[0])
    assert results == {"pass", "findings"}  # both verdicts were compared


@pytest.mark.parametrize("subdir", ["/abs", "../x"])
def test_a_config_subdir_outside_the_repository_refuses_to_start(tmp_path, world, subdir):
    svc = h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                    subdir=subdir, wait=False)
    assert svc.proc.wait(60) == 2
    assert "--config-subdir" in svc.log.read_text(encoding="utf-8")
    svc.stop()


# ── #1560 ⑤-b: the container's own log never carries the generator's text ──

def test_the_service_log_never_carries_the_generators_text(tmp_path):
    """The judgement process writes the generator's stdout / stderr to files in
    its job directory (fd 1 / 2 re-opened there before anything is judged);
    only a tail goes back, in the reply. The service's own stderr — the
    container log — must hold none of it: a finding quotes what tenants
    wrote. The canary rides a written value the generator prints (a refused
    group_wait) — a test canary, not a credential."""
    canary = "CANARY-gsvc-log-5b"
    repo = h.init_repo(tmp_path / "repo")
    commit = h.commit_tree(repo, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: 70\n"})
    body = ("tenants:\n  t-a:\n    mysql_connection_usage_percent: 70\n    _routing:\n"
            "      receiver:\n        type: webhook\n        url: https://hooks.example.com/a\n"
            f"      group_wait: x-{canary}\n")
    bin_dir = tmp_path / "bin"
    with h.Service(tmp_path / "svc", repo, bin_dir=bin_dir) as svc:
        status, doc = svc.validate(commit, [{"path": "t-a.yaml", "content_b64": h.b64(body)}])
        assert status == 200 and doc["result"] == "findings", doc
        # Positive control: the generator did print it — a finding quotes the
        # name-like value (#3703), the reply's one place for the author's text.
        assert canary in json.dumps(doc["findings"]), doc
    log = svc.log.read_text(encoding="utf-8", errors="replace")
    assert "listening on" in log, log
    assert canary not in log, log


# ── #3739: --repo is judged by its reader, git, and the refusal names it ─────

def test_a_repo_subdirectory_refuses_to_start(tmp_path, world):
    """#3739: `git -C` walks up to the enclosing repository, so a directory
    inside one was served as that repository with --config-subdir read from
    its root — an empty conf.d, every write judged against nothing."""
    sub = world["repo"] / "not-the-root"
    sub.mkdir(exist_ok=True)
    svc = h.Service(tmp_path / "s", sub, bin_dir=world["bin"], wait=False)
    assert svc.proc.wait(60) == 2
    log = svc.log.read_text(encoding="utf-8")
    assert f"--repo {sub}: a directory inside a repository" in log, log
    svc.stop()


def test_an_inherited_git_dir_does_not_replace_repo(tmp_path, world):
    """#3739: a GIT_DIR in the environment (a git hook sets one) made `git -C
    <--repo>` read that repository: a --repo that is no repository served
    the other one. The variables are git's own list (`git rev-parse
    --local-env-vars`), dropped from every git this service runs."""
    plain = tmp_path / "plain"
    plain.mkdir()
    svc = h.Service(tmp_path / "s", plain, bin_dir=world["bin"], wait=False,
                    env={"GIT_DIR": str(world["repo"] / ".git")})
    assert svc.proc.wait(60) == 2
    log = svc.log.read_text(encoding="utf-8")
    assert f"--repo {plain}: " in log and "not a git repository" in log, log
    svc.stop()


def test_a_repo_that_is_no_repository_is_named(tmp_path, world):
    """#3739: git's own `fatal: not a git repository … .git` named neither
    the flag nor the path."""
    plain = tmp_path / "plain"
    plain.mkdir()
    svc = h.Service(tmp_path / "s", plain, bin_dir=world["bin"], wait=False)
    assert svc.proc.wait(60) == 2
    log = svc.log.read_text(encoding="utf-8")
    assert f"ERROR: --repo {plain}: fatal: not a git repository" in log, log
    svc.stop()


def _repo_with_a_commit(path):
    repo = h.init_repo(path)
    h.commit_tree(repo, {"t.yaml": "tenants:\n  t: {}\n"})
    return repo


def _drop_objects(repo):
    for obj in (repo / ".git" / "objects").rglob("*"):
        if obj.is_file():
            obj.unlink()


@pytest.mark.parametrize("unborn", ["init", "orphan"])
def test_a_head_that_is_no_commit_yet_starts(tmp_path, world, unborn):
    """A branch nothing was committed to — `git init`, or `checkout
    --orphan` in a repository that has commits — is no commit YET: the
    service starts (it could never take the first write otherwise) and says
    --config-subdir is not checked."""
    if unborn == "init":
        repo = h.init_repo(tmp_path / "repo")
    else:
        repo = _repo_with_a_commit(tmp_path / "repo")
        h.run_git(repo, "checkout", "-q", "--orphan", "fresh")
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"], settled=False) as svc:
        assert svc.call("GET", "/v1/status")[0] == 200
        assert "has no HEAD commit; --config-subdir" in svc.log.read_text(encoding="utf-8")


@pytest.mark.parametrize("broken, said", [
    ("branch", "bad ref refs/heads/"),          # show-ref: the ref names a missing object
    ("detached", "git symbolic-ref exited 1"),  # no branch to be unborn
    ("blob", " is there and names no commit"),  # the ref names something that is no commit
    # a branch name ending in U+00A0 (git allows it): asked about by its own
    # bytes, never by a trimmed spelling that names a branch that is not there
    ("nbsp", "bad ref refs/heads/"),
])
def test_a_head_naming_a_commit_git_cannot_read_refuses_to_start(tmp_path, world, broken, said):
    """#3903: `rev-parse --verify --quiet HEAD^{commit}` exits 1 with nothing
    on stderr for an unborn branch AND for a HEAD whose commit object is
    gone. The second is a repository git cannot read: read as "no HEAD
    commit", the service started and answered ready, and every request was
    rejected/git_read."""
    repo = _repo_with_a_commit(tmp_path / "repo")
    if broken == "nbsp":
        h.run_git(repo, "checkout", "-q", "-b", "topic\u00a0")
    if broken == "detached":
        h.run_git(repo, "checkout", "-q", "--detach")
    if broken == "blob":
        blob = h.run_git(repo, "hash-object", "-w", "--stdin", stdin=b"x\n").strip()
        ref = h.run_git(repo, "symbolic-ref", "HEAD").strip()
        # written as a file: `git update-ref` refuses to point a branch at a blob
        (repo / ".git" / ref).write_text(blob + "\n", encoding="ascii")
    else:
        _drop_objects(repo)
    svc = h.Service(tmp_path / "s", repo, bin_dir=world["bin"], wait=False)
    assert svc.proc.wait(60) == 2
    log = svc.log.read_text(encoding="utf-8")
    assert f"ERROR: --repo {repo}: HEAD names no commit git can read (" in log, log
    assert said in log, log  # git's own reason, not a bare exit code
    assert "has no HEAD commit" not in log, log
    svc.stop()


def test_a_repo_gone_after_it_was_judged_refuses_to_start(tmp_path, world):
    """#3903 (the fault injection that found it): --repo is judged by the
    first git run (`_object_format`); gone by the next — here the `git`
    given removes `.git` when it is asked to verify HEAD — it is a
    repository git cannot read, named, never "no HEAD commit"."""
    repo = _repo_with_a_commit(tmp_path / "repo")
    git = tmp_path / "git-vanish"
    git.write_text(
        "#!/bin/sh\nfor a in \"$@\"; do [ \"$a\" = --verify ] && "
        # an absolute `mv`: the service's PATH holds its bin directory only
        f"{shutil.which('mv')} {shlex.quote(str(repo / '.git'))} "
        f"{shlex.quote(str(repo / '.gone'))}; done\nexec {h.GIT} \"$@\"\n",
        encoding="utf-8")
    git.chmod(0o755)
    svc = h.Service(tmp_path / "s", repo, bin_dir=world["bin"], wait=False,
                    args=("--git", str(git)))
    assert svc.proc.wait(60) == 2
    log = svc.log.read_text(encoding="utf-8")
    assert not (repo / ".git").exists(), "the wrapper never ran: nothing was measured"
    assert (f"ERROR: --repo {repo}: HEAD names no commit git can read "
            "(fatal: not a git repository") in log, log
    svc.stop()


def test_the_first_commit_landing_during_the_check_still_starts(tmp_path, world):
    """HEAD unborn when `rev-parse` looked, a commit by the time `show-ref`
    does (the first write landed in between): not "a HEAD git cannot read" —
    HEAD is resolved once more, and the service starts on that commit."""
    repo = h.init_repo(tmp_path / "repo")
    (repo / "conf.d").mkdir()
    (repo / "conf.d" / "t.yaml").write_text("tenants:\n  t: {}\n", encoding="utf-8")
    h.run_git(repo, "add", "-A")
    git = tmp_path / "git-first-commit"
    git.write_text(
        "#!/bin/sh\nfor a in \"$@\"; do [ \"$a\" = show-ref ] && "
        f"{h.GIT} -C {shlex.quote(str(repo))} -c user.name=t -c user.email=t@example.com "
        f"commit -q -m first; done\nexec {h.GIT} \"$@\"\n", encoding="utf-8")
    git.chmod(0o755)
    with h.Service(tmp_path / "s", repo, bin_dir=world["bin"], settled=False,
                   args=("--git", str(git))) as svc:
        assert svc.call("GET", "/v1/status")[0] == 200
        log = svc.log.read_text(encoding="utf-8")
        assert "has no HEAD commit" not in log and "names no commit" not in log, log
    assert h.run_git(repo, "rev-list", "--count", "HEAD").strip() == "1"


def test_a_bare_repository_is_a_root(tmp_path, world):
    """#3739: a bare repository has no work tree and an empty
    `--show-prefix`: it is a root, served."""
    bare = tmp_path / "bare.git"
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run([h.GIT, "clone", "-q", "--bare", str(world["repo"]), str(bare)],
                   check=True, capture_output=True, timeout=120, env=clean)
    with h.Service(tmp_path / "s", bare, bin_dir=world["bin"]) as svc:
        assert svc.proc.poll() is None


def test_an_inherited_git_dir_does_not_reach_a_judgement(tmp_path, world):
    """#3739: every git this service runs gets `git_env` — the judgement's
    tree reads too, not only the start-up checks. With GIT_DIR pointing at
    another repository, the judgement still reads --repo: the same verdict
    as the service without it (that repository holds none of these
    commits)."""
    other = h.init_repo(tmp_path / "other")
    h.commit_tree(other, {"x.yaml": "tenants: {}\n"})
    fx = FIXTURES[0]
    _base, write = _split(fx)
    writes = [{"path": write, "content_b64": h.b64(cases.FIXTURES[fx][write])}]
    plain = _verdict(world["svc"].validate(world["commits"][fx], writes)[1])
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   env={"GIT_DIR": str(other / ".git")}) as svc:
        assert _verdict(svc.validate(world["commits"][fx], writes)[1]) == plain


def test_safe_directory_by_environment_still_reaches_git(monkeypatch):
    """#3739: the ``GIT_CONFIG*`` carriers are kept — they hold configuration,
    not where the repository is, and are how ``safe.directory`` reaches a
    git that runs non-root with no writable HOME (the da-tools image)."""
    import _gsvc_child
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "safe.directory")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "*")
    monkeypatch.setenv("GIT_DIR", "/nonexistent")
    env = _gsvc_child.git_env(h.GIT)
    assert (env.get("GIT_CONFIG_COUNT"), env.get("GIT_CONFIG_KEY_0")) == ("1", "safe.directory")
    assert "GIT_DIR" not in env


def test_a_git_that_cannot_list_its_variables_is_refused(tmp_path, monkeypatch):
    """#3739: no list from git is no list — refused naming --git, never an
    empty one kept (every variable passed on) and never cached."""
    import _gsvc_child
    fake = tmp_path / "git"
    fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    with pytest.raises(_gsvc_child.GitReadError):
        _gsvc_child.git_env(str(fake))
    assert str(fake) not in _gsvc_child._LOCAL_ENV_VARS


def test_a_relative_git_is_resolved_where_the_service_starts(tmp_path, monkeypatch):
    """#3739 review: `git rev-parse --local-env-vars` ran with ``cwd="/"``, so
    a relative --git (``bin/git``) was looked up from ``/`` — a git that is
    there reported as missing."""
    import _gsvc_child
    rel = "gsvc-test-tools/the-git"  # nothing at /gsvc-test-tools: from "/" it is missing
    assert not os.path.exists("/" + rel)
    h.stub(tmp_path / "gsvc-test-tools", "the-git", f'#!/bin/sh\nexec "{h.GIT}" "$@"\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.delitem(_gsvc_child._LOCAL_ENV_VARS, rel, raising=False)
    assert "GIT_DIR" not in _gsvc_child.git_env(rel)


def test_a_relative_git_reaches_every_judgement(tmp_path, world):
    """#3739 review: each judgement runs git from its own job directory, so a
    relative --git (`gsvc-tools/the-git`) given where the service started was
    not there for any judgement. It is made absolute at start, like --repo;
    the verdict is the one a plain `git` gives."""
    rel = "gsvc-tools/the-git"
    h.stub(tmp_path / "gsvc-tools", "the-git", f'#!/bin/sh\nexec "{h.GIT}" "$@"\n')
    fx = FIXTURES[0]
    _base, write = _split(fx)
    writes = [{"path": write, "content_b64": h.b64(cases.FIXTURES[fx][write])}]
    plain = _verdict(world["svc"].validate(world["commits"][fx], writes)[1])
    with h.Service(tmp_path / "s", world["repo"], bin_dir=world["bin"],
                   args=("--git", rel), cwd=tmp_path) as svc:
        assert _verdict(svc.validate(world["commits"][fx], writes)[1]) == plain
