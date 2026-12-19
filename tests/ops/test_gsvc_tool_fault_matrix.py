"""#3862：判定要跑的外部程式沒跑成，服務不給判定結果。

不變式：一次判定中有外部程式沒跑成，回應只能是 503 ``tool_fault`` 或 200
``rejected``（沒有判定結果的那一類），**絕不是 200 ``pass`` 或 200
``findings``**。

故障注入矩陣，對真的服務（Unix socket 上的 ``POST /v1/validate``）：

1. 先用 shim（包住真 binary 的小 shell 腳本，記下每次呼叫的程式名與 cell）跑
   一次會通過、會跑 key verdict 的真實判定，記錄出 (binary, cell) 集合——
   **集合由記錄得出，不手寫清單**；三支程式都必須出現在記錄裡，否則矩陣對
   那支程式是空的。cell 是第一個參數（絕對路徑記成 ``<path>``）；
   ``da-guard parse-tree`` 再細分到它的模式旗標（``--names``、``--inputs``、
   ``--path``、``--list-only`` 中出現的那個，``--names`` 優先），因為同一個
   子指令的不同模式走不同的讀法。
   - 判定的寫入含一筆刪除，所以只有刪除才走到的 ``parse-tree --names`` 也在
     記錄裡（斷言它在）。
   - 服務以 ``--max-cache-transfer-bytes 0`` 啟動：判定的解析不回存常駐程序
     的快取，每次判定都重新跑每一格；否則第一次之後 ``--inputs`` 不再執行，
     打它的那次判定什麼也打不到。
2. 抽法：每種「可精準打在某一格」的故障模式，**每一格各打一次**（全部跑完
   約數秒，不必抽樣）：
   - ``usage``：rc 2 加 usage 訊息（舊版 binary）⇒ 503；da-guard 的 reason 是
     ``stale``（它的 ``-h`` 探測認出舊版），da-read／da-crdecode 的是
     ``unexpected_exit``（rc 2 卻沒有被拒文件，#3943）；
   - ``sigkill`` ⇒ 503，reason ``signalled``；
   - ``empty``（rc 0、stdout 空白）、``notjson``（rc 0、非 JSON）、
     ``emptyobj``（rc 0、合法 JSON ``{}``）、``nodocs``（rc 0、
     ``{"documents": []}``：有 da-read／da-crdecode 外層欄位、缺其餘欄位）、
     ``files-*``（rc 0、``{"files": [...]}``，每個參數一筆、各以一種方式寫錯：
     沒有 path、problem 形狀錯、documents 與 problem 都沒有、rc 0 卻有
     problem——da-read prometheus-rules 的讀法逐項檢查的那些）、
     ``rc3``（rc 3：da-read／da-crdecode 與 parse-tree 契約外；served-values
     等是「有檔被略過」卻沒有輸出）、``rc7``（三支程式都不用的結束碼）、
     ``realrc3``（真程式的輸出、結束碼改成 3：沒有點名任何被略過的檔）、
     ``gofatal``（rc 2 加上不是記憶體不足的 Go ``fatal error``：在記憶體上限下
     仍是故障）、``tenants-list``（served-values 文件外層合法、``tenants``
     卻是 list）⇒ 503，reason 屬該模式允許的集合（``_MODE_REASONS``；
     哪一個取決於讀那份輸出的程式碼走到哪個分支）；
   - ``sigsegv``（Go 執行期在記憶體上限下自己結束的訊號之一）、``oomexit``
     （rc 2 加上 Go 執行期自己的 out-of-memory 行，不在第一行）、以及真程式
     在小的 RLIMIT_DATA 下結束（shim 只對被打的那一格降上限；各檔位怎麼結束
     先在本機量過，訊號與 rc 2 兩種都要出現）⇒ **不是**
     503、``pass``、``findings``：200 ``rejected`` reason ``memory``，且
     ``/v1/status`` 的 ``ready`` 與 ``tool_fault`` 不變。例外是判定在 key
     verdict 階段被打到：ADR-038 決定 5 規定 key verdict 記憶體用完回「判決
     未完成」與原因，所以那幾格回 200 ``pass`` 加 ``key_verdict``
     ``not_completed``／``memory``（tenant-api 拒收該筆），仍不是一個判定結果。
   「不存在」「不可執行（Exec format error）」「沒設定也不在 PATH 上」是整支
   程式的狀態，打不到單一格：**每支程式各打一次**，命中的是那次判定裡它的
   第一次執行。後者要另起一個服務（環境變數為空、PATH 上沒有它）。
3. 每次 503 都斷言 ``VALIDATOR_UNAVAILABLE``／``tool_fault``、訊息與
   ``/v1/status`` 的 ``tool_fault`` 點名那支程式；故障後 ``ready`` 為 false，
   換回好的 binary、自檢通過後回 true（#3943）。打一格時同時讓那支程式的
   自檢失敗（``Rig.strike``）：自檢若照常通過，故障在讀 ``/v1/status`` 之前就
   可能被清掉，``ready`` 讀到哪個值取決於時序。
4. base 樹含 symlink 時，寫出樹的當下就跑 ``parse-tree --names``：那裡
   被 SIGKILL 是 503 ``signalled``，記憶體類結束是 ``rejected``／``memory``，
   不是「判定程序沒給完整結果」（``test_names_mode_of_a_base_tree_with_a_symlink_struck``）。
5. 清除條件：故障標記只由通過的自檢清掉（#3943）；``git_read``、
   ``bad_request``，以及跑完全程（``ran``）的判定都不清
   （``test_only_a_self_check_clears``）。

未涵蓋：逾時（``timed_out``）——每打一格要等滿一個程式的時間上限，太慢；
它的記錄點只由程式碼審閱守。

故障「沒跑成」與「內容被拒」的界線見 ``_lib_tool_fault``。

Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _grar_findings_cases as cases  # noqa: E402
import _gsvc_harness as h  # noqa: E402
import _lib_consumer_read  # noqa: E402
import _lib_tool_fault  # noqa: E402
from _lib_tenant_values import SERVED_VALUES_SCHEMA as _SERVED_VALUES_SCHEMA  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="fork + pidfd + /proc: Linux only")

BINARIES = {"da-guard": "DA_GUARD_BINARY", "da-read": "DA_READ_BINARY",
            "da-crdecode": "DA_CRDECODE_BINARY"}
#: Each program's self-check cell (its first argument, as the shim logs it).
SELF_CHECK_CELL = {name: _lib_consumer_read.READER_SELF_CHECK_ARGS[var][0]
                   for name, var in BINARIES.items()}
#: The faults that are a program's fault (not the judgement's memory).
_MEMORY_FAULTS = ("sigsegv", "oomexit", "ulimit")

#: The shim. Builtins only: the service's PATH holds just its stub directory.
#: Its cell is the first argument (an absolute path — a da-crdecode input —
#: is logged as ``<path>``), and for ``da-guard parse-tree`` that plus its
#: mode flag. Each line of the control file names a cell and the fault to give it.
_SHIM = """#!/bin/sh
a="$1"; case "$a" in /*) a="<path>";; esac
if [ '{name}' = da-guard ] && [ "$a" = parse-tree ]; then
  m=; n=
  for x in "$@"; do
    case "$x" in
      --names) n=1;;
      --inputs|--path|--list-only) [ -z "$m" ] && m="$x";;
    esac
  done
  [ -n "$n" ] && m=--names
  [ -n "$m" ] && a="$a $m"
fi
printf '%s %s\\n' '{name}' "$a" >> '{log}'
# A `files` document (da-read prometheus-rules' shape) with one entry per
# argument after the subcommand, each of the kind $1 names.
files() {{
  k=$1; shift 2; s=
  printf '{{"files": ['
  for p in "$@"; do
    case "$k" in
      nopath) printf '%s{{}}' "$s";;
      badproblem) printf '%s{{"path": "%s", "problem": 1}}' "$s" "$p";;
      neither) printf '%s{{"path": "%s"}}' "$s" "$p";;
      refused) printf '%s{{"path": "%s", "problem": {{"message": "refused"}}}}' "$s" "$p";;
    esac
    s=', '
  done
  printf ']}}\\n'
}}
# The loop reads from fd 3, not a redirected `done < file`: a shell may run
# that loop in a subshell, where `exit` ends only the subshell.
if [ -s '{ctl}' ]; then
  exec 3< '{ctl}'
  while IFS= read -r c <&3 || [ -n "$c" ]; do  # a last line with no newline too
    case "$c" in
      "{name} $a usage") echo "usage: {name} [flags] <input>" >&2; exit 2;;
      "{name} $a sigkill") kill -9 $$;;
      "{name} $a sigsegv") kill -SEGV $$;;
      "{name} $a empty") exit 0;;
      "{name} $a notjson") echo 'this is not JSON'; exit 0;;
      "{name} $a emptyobj") echo '{{}}'; exit 0;;
      "{name} $a nodocs") echo '{{"documents": []}}'; exit 0;;
      "{name} $a rc3") exit 3;;
      "{name} $a rc7") exit 7;;
      "{name} $a realrc3") '{real}' "$@"; exit 3;;
      "{name} $a files-"*) files "${{c##* files-}}" "$@"; exit 0;;
      "{name} $a gofatal") echo 'fatal error: concurrent map writes' >&2; exit 2;;
      "{name} $a oomexit") printf '%s\\n' 'runtime: out of memory: cannot allocate 4194304-byte block (8 in use)' 'fatal error: out of memory' >&2; exit 2;;
      "{name} $a tenants-list") printf '{{"schema": "{sv_schema}", "at": "x", "parse_failed": [], "skipped": [], "unreadable": [], "root_defaults_refused": [], "tenants": []}}\\n'; exit 0;;
      "{name} $a ulimit "*) ulimit -d "${{c##* ulimit }}" || exit 99; exec '{real}' "$@";;
    esac
  done
  exec 3<&-
fi
exec '{real}' "$@"
"""

#: Not a program this system runs: exec gives ENOEXEC (Exec format error).
_NOT_A_PROGRAM = b"\x00\x01\x02\x03 not an executable\n"

#: The reasons a fault mode may be recorded as: which one depends on the
#: branch of the code that reads that program's output.
_MODE_REASONS = {
    # da-guard's `-h` probe names an old binary; da-read / da-crdecode exit 2
    # without the refusal document (#3943): `_reasons` narrows by binary.
    "usage": {"stale", "unexpected_exit"},
    "sigkill": {"signalled"},
    "empty": {"bad_output", "unexpected_exit", "stale"},
    "notjson": {"bad_output"},
    "emptyobj": {"bad_output", "stale"},
    "nodocs": {"bad_output", "stale"},
    # A `files` document whose entries are wrong in each way its reader
    # checks: no path, a malformed problem, neither documents nor a
    # problem, a refusal under rc 0.
    "files-nopath": {"bad_output", "stale"},
    "files-badproblem": {"bad_output", "stale"},
    "files-neither": {"bad_output", "stale"},
    "files-refused": {"bad_output", "stale"},
    "rc3": {"unexpected_exit", "bad_output"},
    "rc7": {"unexpected_exit"},
    # Exit 2 with a Go runtime fatal error that is not its out-of-memory,
    # under the judgement's memory limit: a program that does not run, never
    # the write's memory (da-guard's `-h` probe is struck too: stale).
    "gofatal": {"unexpected_exit", "stale"},
    # served-values' document with `tenants` a list: well-formed outside,
    # wrong inside (any other cell: a document it does not write).
    "tenants-list": {"bad_output", "stale"},
    # The real program's output, then exit 3: da-guard's "a file was
    # skipped" with none named.
    "realrc3": {"unexpected_exit", "bad_output"},
}

#: A commit id no repository holds: the judgement's git read fails.
_NO_SUCH_COMMIT = "0" * 40


class _Rig:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.log, self.ctl = tmp / "calls.log", tmp / "fault.ctl"
        self.shims = tmp / "shims"
        self.shims.mkdir()
        self.good: dict[str, bytes] = {}
        for name, var in BINARIES.items():
            real = os.environ.get(var, "").strip()
            if not real:
                pytest.skip(f"needs ${var} (the session build sets it)")
            path = self.shims / name
            path.write_text(_SHIM.format(name=name, log=self.log, ctl=self.ctl, real=real,
                                         sv_schema=_SERVED_VALUES_SCHEMA),
                            encoding="utf-8")
            path.chmod(0o755)
            self.good[name] = path.read_bytes()
        self.repo = repo = h.init_repo(tmp / "repo")
        base = dict(cases.FIXTURES["clean"])
        body = base["beta.yaml"]
        self.commit = h.commit_tree(repo, base)
        # A write and a delete: the delete is what runs `parse-tree --names`.
        self.writes = [{"path": "beta.yaml", "content_b64": h.b64(body + "# edited\n")},
                       {"path": "alpha.yaml", "delete": True}]
        self.svc = h.Service(tmp / "svc", repo, bin_dir=tmp / "bin",
                             args=("--max-cache-transfer-bytes", "0",
                                   "--self-check-seconds", "0.2"),
                             env={var: str(self.shims / n) for n, var in BINARIES.items()})

    def status(self) -> dict:
        _s, st = self.svc.call("GET", "/v1/status")
        return st

    def judge(self) -> tuple[int, dict, dict, set]:
        """(status, body, /v1/status, the cells the judgement ran)."""
        self.log.write_text("", encoding="utf-8")
        status, doc = self.svc.validate(self.commit, self.writes)
        cells = {tuple(line.split(" ", 1))
                 for line in self.log.read_text(encoding="utf-8").splitlines() if line}
        return status, doc, self.status(), cells

    def restore(self, name: str) -> None:
        path = self.shims / name
        path.unlink(missing_ok=True)
        path.write_bytes(self.good[name])
        path.chmod(0o755)

    def strike(self, text: str) -> None:
        """Write *text* (lines ``<binary> <cell> <fault>``) to the control
        file, and for each program a line strikes with a fault of its own
        (not the judgement's memory) fail its self-check too: the fault then
        stays until the test clears it (#3943)."""
        lines = [ln for ln in text.splitlines() if ln]
        for ln in list(lines):
            binary = ln.split(" ", 1)[0]
            if not any(f" {m}" in ln for m in _MEMORY_FAULTS):
                lines.append(f"{binary} {SELF_CHECK_CELL[binary]} rc7")
        h.write_atomic(self.ctl, "".join(f"{ln}\n" for ln in lines))

    def assert_recovers(self) -> None:
        """Every program as it was: a judgement passes, and a self-check
        passing makes the service ready again."""
        h.write_atomic(self.ctl, "")
        for name in BINARIES:
            self.restore(name)
        status, doc, _st, _cells = self.judge()
        assert status == 200 and doc["result"] == "pass", doc
        end = time.monotonic() + 60
        while not ((st := self.status())["ready"] and st["tool_fault"] is None):
            assert time.monotonic() < end, st
            time.sleep(0.05)


@pytest.fixture(scope="module")
def rig(tmp_path_factory):
    r = _Rig(tmp_path_factory.mktemp("toolfault"))
    yield r
    r.svc.stop()


@pytest.fixture(scope="module")
def cells(rig) -> list[tuple[str, str]]:
    """The (binary, cell) pairs a real judgement runs, as the shims recorded
    them."""
    status, doc, st, ran = rig.judge()
    assert status == 200 and doc["result"] == "pass", doc
    assert doc["key_verdict"]["status"] == "complete", doc  # its da-guard runs too
    assert st["ready"] is True and st["tool_fault"] is None, st
    assert {b for b, _s in ran} == set(BINARIES), ran  # else the matrix is empty for one
    assert ("da-guard", "parse-tree --names") in ran, ran  # the delete's own run
    status, _doc, _st, again = rig.judge()
    assert status == 200 and again == ran, (again, ran)  # every judgement runs every cell
    return sorted(ran)


def _subcommand(binary: str, cell: str) -> "str | None":
    """The subcommand a record names for a recorded cell: da-guard's and
    da-read's first argument; da-crdecode's is its reading, not its first
    argument, so it is not compared."""
    return None if binary == "da-crdecode" else cell.split(" ", 1)[0]


#: A fault mode whose reason depends on which program reads that output.
_BINARY_REASONS = {
    ("usage", "da-guard"): {"stale"},
    ("usage", "da-read"): {"unexpected_exit"},
    ("usage", "da-crdecode"): {"unexpected_exit"},
}


def _reasons(fault: str, binary: str) -> "set[str]":
    return _BINARY_REASONS.get((fault, binary), _MODE_REASONS[fault])


def _assert_tool_fault(rig, binary: str, subcommand: "str | None", reasons: "set[str]",
                       where: str) -> None:
    status, doc, st, _ran = rig.judge()
    assert status == 503, (where, doc)
    assert (doc["error"], doc["reason"]) == ("VALIDATOR_UNAVAILABLE", "tool_fault"), (where, doc)
    faults = st["tool_fault"]
    assert faults and st["ready"] is False, (where, st)
    named = [f for f in faults if f["binary"] == binary and f["reason"] in reasons]
    assert named, (where, reasons, faults)
    if subcommand is not None:
        named = [f for f in named if f["subcommand"] == subcommand]
        assert named, (where, faults)
    # #3961: the reply's own record is the status's — structured, no prose.
    assert doc["tool_fault"] == faults, (where, doc, faults)
    assert str(rig.tmp) not in json.dumps(doc), doc  # a name, never a path


@pytest.mark.parametrize("fault", sorted(_MODE_REASONS))
def test_every_cell_struck_answers_503(rig, cells, fault):
    """Every recorded cell, struck alone: 503 naming its program — never a
    200 whose verdict was reached without it."""
    for binary, cell in cells:
        rig.strike(f"{binary} {cell} {fault}")
        _assert_tool_fault(rig, binary, _subcommand(binary, cell), _reasons(fault, binary),
                           f"{binary} {cell} {fault}")
    rig.assert_recovers()


def _assert_memory(rig, where: str) -> None:
    """The judgement under *where*'s fault: that write's memory — never a
    503, and never a verdict (pass / findings) reached without that
    program. The service stays ready."""
    h.write_atomic(rig.ctl, where)
    status, doc, st, _ran = rig.judge()
    assert status == 200, (where, doc)
    assert st["ready"] is True and st["tool_fault"] is None, (where, st)
    if doc["result"] == "pass":
        # ADR-038 decision 5: the key verdict's own memory is reported as
        # a verdict not completed (tenant-api refuses the write on it).
        kv = doc.get("key_verdict") or {}
        assert (kv.get("status"), kv.get("reason")) == ("not_completed", "memory"), \
            (where, doc)
    else:
        assert (doc["result"], doc["reason"]) == ("rejected", "memory"), (where, doc)


@pytest.mark.parametrize("fault", ["sigsegv", "oomexit"])
def test_every_cell_ended_by_the_go_runtime_out_of_memory_is_rejected_as_memory(
        rig, cells, fault):
    """A program the Go runtime ended for want of memory under the
    judgement's memory limit — by SIGSEGV (one of its crash signals), or by
    exit 2 with its own out-of-memory line (``oomexit``: what a runtime
    that fails before it reads GOTRACEBACK writes, the line not first):
    that write's memory, never a 503; the service stays ready."""
    rig.assert_recovers()
    for binary, cell in cells:
        _assert_memory(rig, f"{binary} {cell} {fault}")
    h.write_atomic(rig.ctl, "")


#: RLIMIT_DATA levels (KiB) that end the real programs while their Go
#: runtime starts: measured, the smallest by SIGSEGV (no handler yet), the
#: larger by exit 2 with ``fatal error: out of memory allocating heap arena
#: map`` / ``runtime: out of memory`` — before the runtime has read
#: GOTRACEBACK, so not a signal. Which level ends which way is measured
#: again on this machine (`_real_end`), not assumed.
_SMALL_LIMITS_KIB = (20000, 50000, 70000)


def _real_end(binary: str, kib: int) -> str:
    """How the real *binary* ends under RLIMIT_DATA *kib* with
    GOTRACEBACK=crash (the judgement's environment): ``signal`` (one of the
    Go runtime's crash signals), ``exit`` (exit 2 with its own
    out-of-memory line), or ``ran``."""
    import resource
    import subprocess

    def limit() -> None:
        resource.setrlimit(resource.RLIMIT_DATA, (kib * 1024, kib * 1024))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    proc = subprocess.run([os.environ[BINARIES[binary]], "-h"], capture_output=True,
                          stdin=subprocess.DEVNULL, preexec_fn=limit, timeout=60,
                          env={**os.environ, "GOTRACEBACK": "crash"})
    if proc.returncode < 0 and -proc.returncode in _lib_tool_fault.MEMORY_SIGNALS:
        return "signal"
    # Read here on its own, not by the predicate under test.
    if proc.returncode == 2 and re.search(rb"^fatal error: .*(out of memory|cannot allocate memory)",
                                          proc.stderr, re.M):
        return "exit"
    return "ran"


def test_every_cell_out_of_memory_under_a_small_limit_is_rejected_as_memory(rig, cells):
    """The real programs under a small RLIMIT_DATA (the shim lowers it for
    the struck cell alone): each level that ends the program — by signal or
    by exit 2 out of memory — is that write's memory, never a 503, and the
    service stays ready. Both ways must be among the levels for every
    program, or the test says it measured nothing."""
    if not hasattr(os, "fork"):
        pytest.skip("needs RLIMIT_DATA in a child (POSIX)")
    ends = {(b, kib): _real_end(b, kib) for b in BINARIES for kib in _SMALL_LIMITS_KIB}
    for binary in BINARIES:
        seen = {ends[(binary, kib)] for kib in _SMALL_LIMITS_KIB}
        if not {"signal", "exit"} <= seen:
            pytest.skip(f"{binary} under RLIMIT_DATA {_SMALL_LIMITS_KIB} KiB ends {ends}: "
                        "this platform's Go runtime does not end both ways at these levels")
    rig.assert_recovers()
    struck = 0
    for binary, cell in cells:
        for kib in _SMALL_LIMITS_KIB:
            if ends[(binary, kib)] == "ran":
                continue
            _assert_memory(rig, f"{binary} {cell} ulimit {kib}")
            struck += 1
    h.write_atomic(rig.ctl, "")
    assert struck >= 2 * len(cells), (struck, ends)
    rig.assert_recovers()


def test_a_fault_wins_over_a_memory_end(rig, cells):
    """One judgement with both a program's fault and a memory end: 503
    tool_fault naming the fault, not memory."""
    # `parse-tree --inputs` runs before served-values, and the generator goes
    # on past its memory end (it reads those files by `--path` instead): both
    # are reached in one judgement. (served-values' own memory end no longer
    # lets it go on: since #4535 its one --config-facts reading is the
    # severity stage's, which stops there.)
    rig.strike("da-guard parse-tree --inputs sigsegv\nda-guard served-values usage\n")
    try:
        _assert_tool_fault(rig, "da-guard", "served-values", {"stale"}, "both")
        status, _doc, st, ran = rig.judge()
        assert status == 503 and {("da-guard", "parse-tree --inputs"),
                                  ("da-guard", "served-values")} <= ran, ran
        assert all(f["reason"] != _lib_tool_fault.MEMORY_END for f in st["tool_fault"]), st
    finally:
        h.write_atomic(rig.ctl, "")
    rig.assert_recovers()


def test_a_struck_judgement_still_reports_the_tree_it_read(tmp_path):
    """A judgement answered tool_fault read the tree all the same:
    da_generator_tree_tenants is the latest tree read, so a fault leaves it
    that tree's size, not the one before (#3354). A service of its own: the
    module's has judged the same tree already, so the gauge would hold its
    size either way."""
    own = _Rig(tmp_path)
    try:
        assert own.svc.metrics()["da_generator_tree_tenants"] == 0  # nothing judged yet
        own.strike("da-read alertmanager usage\n")
        status, doc, _st, ran = own.judge()
        assert status == 503 and doc["reason"] == "tool_fault", doc
        assert ("da-read", "alertmanager") in ran, ran
        assert own.svc.metrics()["da_generator_tree_tenants"] > 0
    finally:
        own.svc.stop()


def test_names_mode_of_a_base_tree_with_a_symlink_struck(rig, cells, tmp_path):
    """A base tree with a symlink runs ``parse-tree --names`` while the tree
    is written out, before the generator: a SIGKILL there is a 503 naming
    it (``signalled``) and the service not ready; the Go runtime's own
    out-of-memory there (SIGSEGV, or exit 2 with its line) is that write's
    memory, the readiness as it was — not a judgement that ended without a
    result. A service of its own: a write, no delete, so names mode runs
    only there."""
    from _platform_fs import symlink_or_skip  # noqa: PLC0415

    repo = h.init_repo(tmp_path / "repo")
    base = dict(cases.FIXTURES["clean"])
    h.commit_tree(repo, base)
    symlink_or_skip("alpha.yaml", repo / "conf.d" / "link.yml")
    h.run_git(repo, "add", "-A")
    h.run_git(repo, "commit", "-q", "-m", "link")
    commit = h.run_git(repo, "rev-parse", "HEAD")
    writes = [{"path": "beta.yaml", "content_b64": h.b64(base["beta.yaml"] + "# edited\n")}]
    svc = h.Service(tmp_path / "svc", repo, bin_dir=tmp_path / "bin",
                    args=("--max-cache-transfer-bytes", "0", "--self-check-seconds", "0.2"),
                    env={var: str(rig.shims / n) for n, var in BINARIES.items()})

    def judge(fault: str) -> "tuple[int, dict, dict]":
        rig.strike(f"da-guard parse-tree --names {fault}" if fault else "")
        status, doc = svc.validate(commit, writes)
        _s, st = svc.call("GET", "/v1/status")
        return status, doc, st

    try:
        status, doc, st = judge("")
        # The symlink is judged not a regular file: a verdict, findings.
        assert status == 200 and doc["result"] in ("pass", "findings"), doc
        assert st["ready"] is True and st["tool_fault"] is None, st
        for fault, reason in (("sigkill", "signalled"), ("usage", "stale")):
            status, doc, st = judge(fault)
            assert status == 503 and doc["reason"] == "tool_fault", (fault, doc)
            assert st["ready"] is False, (fault, st)
            assert {(f["binary"], f["subcommand"], f["reason"]) for f in st["tool_fault"]} \
                == {("da-guard", "parse-tree", reason)}, (fault, st)
            status, doc, st = judge("")
            assert status == 200, doc
            end = time.monotonic() + 60
            while not ((st := svc.call("GET", "/v1/status")[1])["ready"]):
                assert time.monotonic() < end, st  # a self-check passes: ready again
                time.sleep(0.05)
            assert st["tool_fault"] is None, st
        for fault in ("sigsegv", "oomexit"):
            status, doc, st = judge(fault)
            assert status == 200, (fault, doc)
            assert (doc["result"], doc["reason"]) == ("rejected", "memory"), (fault, doc)
            assert st["ready"] is True and st["tool_fault"] is None, (fault, st)
    finally:
        h.write_atomic(rig.ctl, "")
        svc.stop()


@pytest.mark.parametrize("fault,reason", [("missing", "not_found"),
                                          ("exec_format", "exec_failed")])
def test_every_program_struck_answers_503(rig, cells, fault, reason):
    """Each program missing, or not a program this system runs: 503 naming
    it (its first run in the judgement is the one that fails)."""
    for binary in sorted({b for b, _s in cells}):
        path = rig.shims / binary
        path.unlink()
        if fault == "exec_format":
            path.write_bytes(_NOT_A_PROGRAM)
            path.chmod(0o755)
        try:
            _assert_tool_fault(rig, binary, None, {reason}, f"{binary} {fault}")
        finally:
            rig.restore(binary)
    rig.assert_recovers()


def test_every_program_unresolved_answers_503(rig, cells, tmp_path):
    """Each program with its variable empty and nothing of that name on
    $PATH: no path to run at all (not a file that is not there) — 503
    naming it, not_found. A service of its own: the resolution happens
    before every judgement, from the service's environment."""
    for binary in sorted({b for b, _s in cells}):
        env = {var: ("" if name == binary else str(rig.shims / name))
               for name, var in BINARIES.items()}
        svc = h.Service(tmp_path / f"svc-{binary}", rig.repo, bin_dir=tmp_path / f"bin-{binary}",
                        args=("--max-cache-transfer-bytes", "0"), env=env)
        try:
            if binary == "da-guard":
                (tmp_path / f"bin-{binary}" / "da-guard").unlink()  # the harness's copy
            status, doc = svc.validate(rig.commit, rig.writes)
            assert status == 503 and doc["reason"] == "tool_fault", (binary, doc)
            _s, st = svc.call("GET", "/v1/status")
            assert st["ready"] is False, st
            assert any(f["binary"] == binary and f["reason"] == "not_found"
                       for f in st["tool_fault"]), (binary, st)
        finally:
            svc.stop()


def test_only_a_self_check_clears(rig, cells):
    """The fault mark is cleared only by a self-check that passes (#3943).
    A judgement that never reached the programs (a base commit git cannot
    read, a write that cannot be applied) leaves the service not ready while
    the program is still missing — and so does one that ran in full: it may
    never have reached the program that failed."""
    path = rig.shims / "da-read"
    path.unlink()
    try:
        _assert_tool_fault(rig, "da-read", None, {"not_found"}, "da-read missing")
        status, doc = rig.svc.validate(_NO_SUCH_COMMIT, rig.writes)
        assert (status, doc.get("result"), doc.get("reason")) == (200, "rejected", "git_read"), doc
        st = rig.status()
        assert st["ready"] is False and st["tool_fault"], st
        status, doc = rig.svc.validate(rig.commit, [{"path": "beta.yaml/below",
                                                     "content_b64": h.b64("x: 1\n")}])
        assert status == 400, doc
        st = rig.status()
        assert st["ready"] is False and st["tool_fault"], st
        # Still missing: the next judgement that reaches it fails again.
        _assert_tool_fault(rig, "da-read", None, {"not_found"}, "da-read still missing")
        # There again for judgements, its self-check still failing: a
        # judgement that ran in full clears nothing.
        # the self-check made to fail first: restored first, a round could
        # pass in between and clear the fault this test reads
        rig.strike(f"da-read {SELF_CHECK_CELL['da-read']} rc7")
        rig.restore("da-read")
        status, doc, st, _ran = rig.judge()
        assert status == 200 and doc["result"] == "pass", doc
        assert st["ready"] is False and st["tool_fault"], st
    finally:
        rig.restore("da-read")
    rig.assert_recovers()  # a self-check that passes: ready again
