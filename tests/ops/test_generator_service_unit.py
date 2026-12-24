"""#2901（ADR-203 §3）：`generator_service` 不需要起服務就能驗的部分。

期限計算、請求格式（路徑、commit id、base64）、結果 frame 的上限、快取的
LRU 加 pinned 淘汰，以及排隊：到期移出、佇列滿回 busy（以不 fork 的假判定
驅動同一個 `Service`）。
"""
from __future__ import annotations

import asyncio
import base64
import json

import pytest

import _gsvc_proto as proto  # noqa: E402
import generator_service as gs  # noqa: E402

C1 = "a" * 40
C256 = "b" * 64


def _body(**kw) -> bytes:
    doc = {"base_commit": C1, "writes": [], "deadline_ms": 25000}
    doc.update(kw)
    return json.dumps(doc).encode()


# ── deadline ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("deadline_ms,want", [
    (30000, 20.0),   # capped by the maximum
    (25000, 20.0),
    (24000, 19.0),   # caller's remaining time minus the reserve
    (5001, 0.001),
    (5000, 0.0),     # nothing left: refused
    (-1, -5.001),
])
def test_judgement_seconds(deadline_ms, want):
    assert proto.judgement_seconds(deadline_ms, 20.0, 5.0) == pytest.approx(want)


# ── request format ───────────────────────────────────────────────────────

@pytest.mark.parametrize("path,problem", [
    ("alpha.yaml", None),
    ("team/alpha.yaml", None),
    ("_defaults.yaml", None),
    ("", "empty"),
    ("/etc/passwd", "absolute"),
    ("../x.yaml", "'..'"),
    ("a/../x.yaml", "'..'"),
    ("a//x.yaml", "empty segment"),
    ("a/", "empty segment"),
    ("./x.yaml", "'.'"),
    ("a\\x.yaml", "backslash"),
    ("a\x00.yaml", "NUL"),
    (5, "string"),
])
def test_path_problem(path, problem):
    got = proto.path_problem(path)
    if problem is None:
        assert got is None
    else:
        assert got is not None and problem in got


def test_a_valid_request():
    content = b"tenants: {alpha: {}}\n"
    req = proto.parse_validate_request(_body(writes=[
        {"path": "alpha.yaml", "content_b64": base64.b64encode(content).decode()},
        {"path": "beta.yaml", "delete": True},
    ]), "sha1", 100)
    assert req.base_commit == C1 and req.deadline_ms == 25000
    assert req.writes[0].content == content and not req.writes[0].delete
    assert req.writes[1].delete and req.writes[1].content is None


@pytest.mark.parametrize("body,needle", [
    (b"not json", "not JSON"),
    (b"\xff", "not JSON"),
    (b"[]", "object"),
    (_body(extra=1), "unknown field"),
    (json.dumps({"writes": [], "deadline_ms": 1}).encode(), "missing field: base_commit"),
    (_body(base_commit="main"), "base_commit"),
    (_body(base_commit="A" * 40), "base_commit"),       # uppercase
    (_body(base_commit="a" * 39), "base_commit"),       # abbreviated
    (_body(base_commit=C256), "base_commit"),           # other object format
    (_body(deadline_ms="25000"), "deadline_ms"),
    (_body(deadline_ms=2.5), "deadline_ms"),
    (_body(deadline_ms=True), "deadline_ms"),
    (_body(writes={}), "array"),
    (_body(writes=["x"]), "object"),
    (_body(writes=[{"path": "../a", "delete": True}]), "'..'"),
    (_body(writes=[{"path": "a", "delete": True}, {"path": "a", "delete": True}]),
     r"writes\[1\]: path is the one writes\[0\] already writes"),
    # #3961: a lone surrogate (JSON's `\udcff`) is no file name; refused
    # here, unnamed — encoding the response would fail on it.
    (_body(writes=[{"path": "a\udcffb.yaml", "delete": True}]), r"writes\[0\]: path is not valid UTF-8"),
    (_body(writes=[{"path": "a", "delete": False}]), "delete must be true"),
    (_body(writes=[{"path": "a", "content_b64": "!!"}]), "not base64"),
    (_body(writes=[{"path": "a", "content_b64": 5}]), "string"),
    (_body(writes=[{"path": "a", "content_b64": "", "delete": True}]), "must be"),
    (_body(writes=[{"path": "a"}]), "must be"),
    # #2901 O1 / O2: inputs that used to escape as an exception
    (_body(deadline_ms=10 ** 400), "between 0 and"),
    (_body(deadline_ms=-10 ** 400), "between 0 and"),
    (_body(deadline_ms=-1), "between 0 and"),
    (_body(deadline_ms=proto.MAX_DEADLINE_MS + 1), "between 0 and"),
    (_body(deadline_ms=False), "deadline_ms"),
    (b"[" * 200000, "nested too deeply"),
    (_body(writes=[{"path": f"p{i}", "delete": True} for i in range(101)]), "at most 100"),
    (_body(writes=[{"path": "a", "content_b64": "QQ"}]), "not base64"),       # unpadded
    (_body(writes=[{"path": "a", "content_b64": "QQ==\n"}]), "not base64"),
])
def test_malformed_requests(body, needle):
    with pytest.raises(proto.RequestError, match=needle):
        proto.parse_validate_request(body, "sha1", 100)


def test_a_refused_path_is_not_named():
    """#3961: a write's path is the author's file name — the message names
    the write by its index, not the path (it reaches tenant-api's 400)."""
    for writes in ([{"path": "ZqX dup@x.yaml", "delete": True}] * 2,
                   [{"path": "ZqX\udcff.yaml", "delete": True}]):
        with pytest.raises(proto.RequestError) as ei:
            proto.parse_validate_request(_body(writes=writes), "sha1", 100)
        assert "zqx" not in str(ei.value).lower() and "\udcff" not in str(ei.value), ei.value


def test_sha256_repo_takes_64_char_commits():
    assert proto.parse_validate_request(_body(base_commit=C256), "sha256", 100).base_commit == C256
    with pytest.raises(proto.RequestError):
        proto.parse_validate_request(_body(base_commit=C1), "sha256", 100)


# ── result frames ────────────────────────────────────────────────────────

def _stream(result: dict, entries, end=True) -> bytes:
    out = proto.frame(b"R", json.dumps(result).encode())
    for key, value in entries:
        out += proto.entry_frame(key, value)
    return out + (proto.frame(b"Z", b"") if end else b"")


def test_frames_round_trip():
    entries = [(("b1", "m"), b"x" * 10), (("b2", "m"), b"y" * 20)]
    got = proto.decode_frames(_stream({"rc": 0}, entries), max_result=1000,
                              max_entries=1000)
    assert got.result == {"rc": 0} and got.entries == entries and got.ended


def test_entries_past_the_cap_are_dropped_not_fatal():
    entries = [((f"b{i}", "m"), b"x" * 100) for i in range(5)]
    got = proto.decode_frames(_stream({"rc": 0}, entries), max_result=1000,
                              max_entries=250)
    assert len(got.entries) == 2 and got.dropped_entries == 3
    assert got.result == {"rc": 0} and got.ended


def test_an_oversized_result_is_not_decoded():
    got = proto.decode_frames(_stream({"rc": 0, "pad": "x" * 500}, []),
                              max_result=100, max_entries=0)
    assert got.result is None


def test_a_truncated_stream_has_no_end():
    raw = _stream({"rc": 0}, [(("b", "m"), b"v" * 50)])
    got = proto.decode_frames(raw[:-10], max_result=1000, max_entries=1000)
    assert got.result == {"rc": 0} and not got.ended and got.entries == []


# ── cache store: LRU + pinned ────────────────────────────────────────────

def test_unpinned_entries_are_evicted_least_recently_used_first():
    store = proto.CacheStore(unpinned_limit=250)
    for name in ("a", "b", "c"):
        store.add((name, "m"), b"x" * 100)
    store.touch([("a", "m")])          # a is now the most recent
    assert store.evict() == 1
    assert list(store.entries) == [("c", "m"), ("a", "m")]  # b went


def test_pinned_entries_are_kept_and_not_counted():
    store = proto.CacheStore(unpinned_limit=100)
    store.add(("p1", "m"), b"x" * 1000)
    store.add(("p1", "other"), b"x" * 1000)
    store.add(("u1", "m"), b"x" * 80)
    store.add(("u2", "m"), b"x" * 80)
    store.set_pinned({"p1"})
    assert store.sizes() == (2000, 160)
    assert store.evict() == 1
    assert set(store.entries) == {("p1", "m"), ("p1", "other"), ("u2", "m")}
    assert store.sizes() == (2000, 80)


def test_unpinning_a_tree_makes_its_entries_evictable():
    store = proto.CacheStore(unpinned_limit=100)
    store.add(("old", "m"), b"x" * 1000)
    store.set_pinned({"old"})
    assert store.evict() == 0
    store.set_pinned({"new"})          # the latest base no longer has it
    assert store.evict() == 1 and not store.entries


def test_one_entry_larger_than_the_limit_does_not_stay():
    store = proto.CacheStore(unpinned_limit=10)
    store.add(("u", "m"), b"x" * 11)
    store.evict()
    assert not store.entries


# ── queue (no fork: the judgement is faked) ──────────────────────────────

class _FakeService(gs.Service):
    def __init__(self, delay: float, max_queue: int = 32,
                 max_seconds: float = 20.0) -> None:
        settings = gs.Settings(
            socket="", repo="", config_subdir="conf.d", work_dir="", policy=None,
            git="git", da_guard_binary="/nonexistent",
            max_judgement_seconds=max_seconds, deadline_reserve_seconds=5.0,
            memory_limit_bytes=1, cache_max_bytes=1, max_queue=max_queue,
            max_body_bytes=1, read_timeout_seconds=1.0, max_result_bytes=1,
            max_cache_transfer_bytes=1, warm_ref="", warm_seconds=1.0,
            max_connections=40, max_inflight_body_bytes=1 << 20, max_writes=100)
        super().__init__(settings, "sha1")
        self.delay = delay
        self.judged: list[str] = []
        #: when set (inside the running loop), a judgement runs until the test
        #: sets it — "still running" is then a fact, not a sleep's guess
        self.gate: asyncio.Event | None = None

    async def _judge(self, ticket):
        self.judged.append(ticket.request.base_commit)
        if self.gate is not None:
            await self.gate.wait()
        await asyncio.sleep(self.delay)
        return gs.Response(200, {"result": "pass", "rc": 0})

    async def _repo_probe(self):
        return None  # no --repo here (#4035): the probe is tested on a real one


async def _settle() -> None:
    """Let every ready task run up to its next real wait."""
    for _ in range(20):
        await asyncio.sleep(0)


def _req(commit: str, deadline_ms: int) -> proto.ValidateRequest:
    return proto.ValidateRequest(commit, (), deadline_ms)


def _doc(resp) -> dict:
    return json.loads(resp.body)


# ── #3961: the answer carries no free text, and always encodes ──────────

def _every_answer_constructor() -> "list":
    return [*(gs._rejected(r) for r in proto.REJECT_REASONS),
            *(gs._unavailable("VALIDATOR_UNAVAILABLE", r, "detail") for r in proto.UNAVAILABLE_REASONS),
            gs._unavailable("VALIDATOR_UNAVAILABLE", "tool_fault", "detail",
                            tool_fault=[{"binary": "da-guard", "subcommand": "parse-tree",
                                         "reason": "not_found"}]),
            gs._unavailable("POLICY_UNAVAILABLE", "policy_unusable", "detail"),
            *(gs._error(st, err) for st, err in ((400, "BAD_REQUEST"), (404, "NOT_FOUND"),
                                                  (405, "METHOD_NOT_ALLOWED"), (411, "LENGTH_REQUIRED"),
                                                  (413, "PAYLOAD_TOO_LARGE"), (431, "BAD_REQUEST")))]


@pytest.mark.parametrize("i", range(len(_every_answer_constructor())))
def test_every_answer_is_of_the_closed_shape(i, capsys):
    """Each way the service builds an answer to /v1/validate: keys and
    `error` / `reason` from `_gsvc_proto`'s closed sets, no `message` and no
    `stderr_tail`; the detail goes to its log (stderr)."""
    resp = _every_answer_constructor()[i]
    doc = _doc(resp)
    assert proto.validate_answer_problem(resp.status, doc) is None, doc
    assert not {"message", "stderr_tail"} & set(doc), doc


def test_a_verdict_document_is_of_the_closed_shape():
    """The 200 a judgement that ran answers, built from a child's result."""
    doc = {"result": "pass", "rc": 0, "findings": {}, "validated": None, "cache": {},
           "key_verdict": {"status": "complete", "tenants": 0, "seconds": 0.1, "findings": [],
                           "truncated": 0}, "queue_wait_ms": 0}
    assert proto.validate_answer_problem(200, doc) is None
    for extra in ({"message": "x"}, {"stderr_tail": "x"}):
        assert proto.validate_answer_problem(200, {**doc, **extra}) is not None
    assert proto.validate_answer_problem(503, {"error": "VALIDATOR_UNAVAILABLE", "reason": "nope"})
    assert proto.validate_answer_problem(200, {**doc, "key_verdict": {"status": "x", "message": "y"}})


def test_a_da_guard_outcome_is_incomplete_with_one_fixed_log_line(capsys):
    """#3961: names mode could not classify the base tree's path names — the
    reply says `incomplete` and nothing more; the service's log gets one
    fixed line naming the failure's class, no path."""
    from types import SimpleNamespace
    reader = SimpleNamespace(result={"outcome": "da_guard", "cache": {}}, ended=True)
    resp = _FakeService(delay=0)._verdict(gs.ChildRun(False, 0, reader, 0))
    assert _doc(resp)["reason"] == "incomplete", _doc(resp)
    assert capsys.readouterr().err == ("generator-service: incomplete: da-guard names mode could "
                                       "not classify the base tree's path names\n")


def test_the_log_is_one_line_whatever_it_is_given(capsys):
    """#3961: `_log` is the service's one way into its log; a value it is
    given (a request's unknown field name) cannot start a line of its own."""
    gs._log("bad request: unknown field(s): \nERROR: forged \x1b[31m")
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and not [ln for ln in err.splitlines() if ln.startswith("ERROR")], err
    assert "\x1b" not in err, err


@pytest.mark.parametrize("value", ["\udcff", "a\udcffb.yaml", "ZqX \x1b[31m é 中", "\ud83d"])
def test_every_answer_body_is_ascii_and_reads_back(value):
    """`Response.body` is the service's one exit: ASCII whatever a value
    holds (a lone surrogate included), and JSON that reads back as written —
    an answer is never lost to its own encoding (#3961)."""
    doc = {"result": "findings", "rc": 1, "findings": {"findings": [{"message": value}]},
           "validated": {"files": [{"path": value}]}, value: value}
    body = gs.Response(200, doc).body
    assert json.loads(body.decode("ascii")) == doc


def test_a_request_that_expires_in_the_queue_is_answered_and_removed():
    async def scenario():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.gate = asyncio.Event()  # the first runs until released
        first = asyncio.create_task(svc.submit(_req("1" * 40, 25000), svc.loop.time()))
        await _settle()
        second = asyncio.create_task(svc.submit(_req("2" * 40, 5200), svc.loop.time()))
        third = asyncio.create_task(svc.submit(_req("3" * 40, 25000), svc.loop.time()))
        r2 = await second
        assert _doc(r2)["reason"] == "deadline"
        assert not first.done()           # answered without waiting for it
        assert len(svc.waiting) == 1      # only the third still waits
        svc.gate.set()
        r1, r3 = await first, await third
        assert _doc(r1)["result"] == _doc(r3)["result"] == "pass"
        assert svc.judged == ["1" * 40, "3" * 40]  # the expired one never ran
        assert svc.metrics.rejections["deadline"] == 1
    asyncio.run(scenario())


def test_a_full_queue_answers_busy():
    async def scenario():
        svc = _FakeService(delay=0, max_queue=1)
        svc.loop = asyncio.get_running_loop()
        svc.gate = asyncio.Event()
        now = svc.loop.time
        running = asyncio.create_task(svc.submit(_req("1" * 40, 25000), now()))
        await _settle()
        waiting = asyncio.create_task(svc.submit(_req("2" * 40, 25000), now()))
        await _settle()
        assert len(svc.waiting) == 1
        busy = await svc.submit(_req("3" * 40, 25000), now())
        assert _doc(busy)["result"] == "rejected"
        assert _doc(busy)["reason"] == "busy" and busy.status == 200
        svc.gate.set()
        assert _doc(await running)["result"] == _doc(await waiting)["result"] == "pass"
        assert svc.metrics.rejections["busy"] == 1
    asyncio.run(scenario())


def test_no_time_left_is_refused_before_queueing():
    async def scenario():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        resp = await svc.submit(_req("1" * 40, 5000), svc.loop.time())
        assert _doc(resp)["reason"] == "deadline" and svc.judged == []
    asyncio.run(scenario())


def test_queue_time_counts_against_the_budget():
    """Received at t, budget min(20, deadline−5): the clock started at
    receipt, so a request received 'earlier' expires sooner. Received 10 s
    ago with a 10.3 s budget it expires 0.3 s from now; counted from now it
    would take 10.3 s — the bound sits far between the two."""
    async def scenario():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.gate = asyncio.Event()  # the running one never ends on its own
        first = asyncio.create_task(svc.submit(_req("1" * 40, 25000), svc.loop.time()))
        await _settle()
        t0 = svc.loop.time()
        resp = await svc.submit(_req("2" * 40, 15300), t0 - 10.0)  # 10.3 s budget
        assert _doc(resp)["reason"] == "deadline"
        assert svc.loop.time() - t0 < 5.0
        svc.gate.set()
        await first
    asyncio.run(scenario())


# ── E1: incremental frames ───────────────────────────────────────────────

def test_frames_fed_byte_by_byte_come_out_as_they_complete():
    raw = (proto.frame(b"B", json.dumps(["b1", "b2"]).encode())
           + proto.entry_frame(("b1", "m"), b"v1")
           + proto.frame(b"R", b'{"rc": 0}') + proto.frame(b"Z", b""))
    reader = proto.FrameReader(max_result=1000, max_entries=1000)
    events = []
    for i in range(len(raw)):
        events += reader.feed(raw[i:i + 1])
    assert events == [("B", ["b1", "b2"]), ("E", (("b1", "m"), b"v1")),
                      ("R", {"rc": 0}), ("Z", None)]
    assert reader.ended and reader.result == {"rc": 0}


def test_an_entry_arrives_before_the_process_ends():
    """The entry is usable as soon as its frame is complete — no end frame
    and no result needed (a killed process's parses are kept)."""
    reader = proto.FrameReader(max_result=1000, max_entries=1000)
    piece = proto.entry_frame(("b1", "m"), b"value")
    assert reader.feed(piece[:-1]) == []
    assert reader.feed(piece[-1:]) == [("E", (("b1", "m"), b"value"))]
    assert reader.result is None and not reader.ended


def test_an_over_limit_frame_is_skipped_without_being_buffered():
    reader = proto.FrameReader(max_result=10, max_entries=100)
    big = proto.entry_frame(("b", "m"), b"x" * 5000)
    after = proto.entry_frame(("c", "m"), b"y")
    events = []
    for i in range(0, len(big), 100):
        events += reader.feed(big[i:i + 100])
        assert len(reader._buf) < 200  # never holds the big payload
    events += reader.feed(after)
    assert events == [("E", (("c", "m"), b"y"))]
    assert reader.dropped_entries == 1


def test_coverage_of_the_pinned_tree():
    store = proto.CacheStore(unpinned_limit=100)
    assert store.coverage() == 0.0
    store.set_pinned({"a", "b", "c", "d"})
    store.add(("a", "m1"), b"x")
    store.add(("a", "m2"), b"x")
    store.add(("b", "m1"), b"x")
    store.add(("z", "m1"), b"x")  # not in the tree
    assert store.coverage() == 0.5


# ── E1 / E2 rules of the long-running process (no fork) ──────────────────

class _Evil:
    def __reduce__(self):
        import os
        return (os.system, ("true",))


def test_a_streamed_entry_must_read_back_under_the_restricted_unpickler():
    import pickle
    svc = _FakeService(delay=0)
    assert svc._admit(("b", "m"), pickle.dumps({"ok": 1}, protocol=5)) is True
    assert svc._admit(("c", "m"), pickle.dumps(_Evil(), protocol=5)) is False
    assert svc._admit(("d", "m"), b"not a pickle") is False
    assert list(svc.store.entries) == [("b", "m")]


def test_the_pin_follows_requests_and_a_warm_commit_only_before_one():
    svc = _FakeService(delay=0)
    svc._pin(["w1"], "W" * 40, request=False)       # warming before any request
    assert svc.pinned_commit == "W" * 40 and svc.store.pinned == {"w1"}
    svc._pin(["r1"], "R" * 40, request=True)        # a request moves it
    assert svc.pinned_commit == "R" * 40 and svc.store.pinned == {"r1"}
    svc._pin(["w2"], "W" * 40, request=False)       # another commit's warming does not
    assert svc.pinned_commit == "R" * 40 and svc.store.pinned == {"r1"}
    svc._pin(["r1", "r2"], "R" * 40, request=False)  # warming the pinned commit does
    assert svc.store.pinned == {"r1", "r2"}


class _WarmingFake(_FakeService):
    """_FakeService whose warming run is a sleep (no fork)."""

    def __init__(self, delay: float, warm_for: float) -> None:
        super().__init__(delay)
        self.warm_for = warm_for
        self.order: list[str] = []

    async def _judge(self, ticket):
        self.order.append("request")
        return await super()._judge(ticket)

    async def _warm(self, commit):
        self.order.append("warm")
        try:
            await asyncio.sleep(self.warm_for)
        finally:
            self.warming = None
            self._start_next()


def test_waiting_requests_go_before_a_pending_warming_run():
    async def scenario():
        svc = _WarmingFake(delay=0, warm_for=0.01)
        svc.loop = asyncio.get_running_loop()
        svc.gate = asyncio.Event()  # the first runs until both are in place
        now = svc.loop.time
        first = asyncio.create_task(svc.submit(_req("1" * 40, 25000), now()))
        await _settle()
        svc.pending_warm = "9" * 40
        second = asyncio.create_task(svc.submit(_req("2" * 40, 25000), now()))
        await _settle()
        svc.gate.set()
        await first
        await second
        await asyncio.sleep(0.05)
        assert svc.order == ["request", "request", "warm"]
    asyncio.run(scenario())



def test_base64_is_checked_but_not_decoded_by_the_service():
    text = base64.b64encode(b"x" * 1000).decode()
    req = proto.parse_validate_request(_body(writes=[
        {"path": "a", "content_b64": text}]), "sha1", 100)
    assert req.writes[0].content_b64 == text  # kept as text, decoded where used
    assert req.writes[0].content == b"x" * 1000


@pytest.mark.parametrize("n,ok", [(100, True), (101, False)])
def test_writes_limit_boundary(n, ok):
    body = _body(writes=[{"path": f"p{i}", "delete": True} for i in range(n)])
    if ok:
        assert len(proto.parse_validate_request(body, "sha1", 100).writes) == n
    else:
        with pytest.raises(proto.RequestError):
            proto.parse_validate_request(body, "sha1", 100)


def test_a_warming_run_scheduled_but_not_started_is_preempted():
    """#2901 R2 (the blind review's race): the warming task is created but
    has not run when a request arrives — the request must not wait for it."""
    async def scenario():
        svc = _WarmingFake(delay=0.05, warm_for=5.0)
        svc.loop = asyncio.get_running_loop()
        svc._warm = gs.Service._warm.__get__(svc)  # the real _warm …
        spawned = []

        async def fake_spawn(job, deadline_at, *, request):
            spawned.append(request)
            await asyncio.sleep(60.0)
        svc._spawn = fake_spawn                     # … with no fork
        svc.pending_warm = "9" * 40
        svc._start_next()                           # task created, not stepped
        t0 = svc.loop.time()
        resp = await svc.submit(_req("1" * 40, 9000), svc.loop.time())
        assert _doc(resp)["result"] == "pass"
        assert svc.loop.time() - t0 < 30.0  # vs the warm run's 60 s
        assert spawned == []                        # the warm run never forked
        assert svc.metrics.warm_runs["preempted"] == 1
    asyncio.run(scenario())


def test_checking_a_large_content_b64_does_not_balloon_memory():
    """#2901 R1: a grouped base64 regex measured +113 MiB on a 4 MB string;
    the check must stay flat (run in a fresh interpreter: ru_maxrss only
    ever grows)."""
    import subprocess
    import sys
    code = (
        "import base64, json, resource, sys\n"
        "import _gsvc_proto as p\n"
        "body = json.dumps({'base_commit': 'a' * 40, 'deadline_ms': 1, 'writes': [\n"
        "    {'path': 'x', 'content_b64': base64.b64encode(b'a' * 3_000_000).decode()}]}).encode()\n"
        "before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "p.parse_validate_request(body, 'sha1', 10)\n"
        "print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before)\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         encoding="utf-8", timeout=120, check=True,
                         env={**__import__("os").environ,
                              "PYTHONPATH": str(__import__("pathlib").Path(proto.__file__).parent)})
    assert int(out.stdout.strip()) < 20 * 1024, out.stdout  # KiB


def test_out_of_descriptors_when_forking_is_busy_not_503(tmp_path, monkeypatch):
    """#2901 R1: EMFILE at fork time rejects that write (busy); it does not
    make the container unavailable."""
    import errno
    work = tmp_path / "work"
    gs._prepare_work_dir(str(work))

    class _Real(_FakeService):
        _judge = gs.Service._judge

    svc = _Real(delay=0)
    svc.s.work_dir = str(work)
    monkeypatch.setattr(gs.shutil, "which", lambda name: "/bin/true")

    async def no_fds(job, deadline_at, *, request):
        raise OSError(errno.EMFILE, "Too many open files")

    svc._spawn = no_fds

    async def scenario():
        svc.loop = asyncio.get_running_loop()
        resp = await svc.submit(_req("1" * 40, 25000), svc.loop.time())
        assert resp.status == 200 and _doc(resp)["reason"] == "busy"
    asyncio.run(scenario())



@pytest.mark.parametrize("deadline", [0, proto.MAX_DEADLINE_MS])
def test_deadline_bounds_are_accepted(deadline):
    assert proto.parse_validate_request(_body(deadline_ms=deadline), "sha1",
                                        100).deadline_ms == deadline


def test_accept_errors_are_counted_and_logged_at_most_once_a_minute(capsys):
    """#2901 N2: EMFILE on accept is a metric plus a rate-limited line, not
    a traceback each time; anything else still reaches the default handler."""
    import errno

    class _Loop:
        t = 1000.0
        defaults: list = []

        def time(self):
            return self.t

        def default_exception_handler(self, context):
            self.defaults.append(context)

    svc = _FakeService(delay=0)
    loop = _Loop()
    ctx = {"message": "socket.accept() out of system resource",
           "exception": OSError(errno.EMFILE, "Too many open files")}
    for _ in range(5):
        svc.loop_exception(loop, ctx)
    loop.t += gs.ACCEPT_ERROR_LOG_INTERVAL_SECONDS - 1
    svc.loop_exception(loop, ctx)
    first = capsys.readouterr().err
    assert first.count("accept() failed with EMFILE") == 1
    assert "Traceback" not in first
    loop.t += 1
    svc.loop_exception(loop, ctx)
    svc.loop_exception(loop, {"message": "socket.accept() out of system resource",
                              "exception": OSError(errno.ENFILE, "x")})
    later = capsys.readouterr().err
    assert later.count("EMFILE") == 1 and later.count("ENFILE") == 1
    assert svc.metrics.accept_errors == {"EMFILE": 7, "ENFILE": 1}
    text = svc._metrics().text
    assert 'da_generator_accept_errors_total{errno="EMFILE"} 7' in text
    svc.loop_exception(loop, {"message": "something else", "exception": ValueError()})
    assert len(loop.defaults) == 1


@pytest.mark.parametrize("peer", ["same", "other", "unreadable"])
def test_only_a_peer_with_this_uid_is_served(peer):
    """#2901: SO_PEERCRED is read from the real socket; a different (or
    unreadable) uid is closed unanswered and counted. The uid is injected
    through the _peer_uid seam — the test does not switch uid."""
    import os
    import tempfile
    sdir = tempfile.mkdtemp(prefix="gsvcu", dir="/tmp")
    path = os.path.join(sdir, "s.sock")
    svc = _FakeService(delay=0)
    seen = []
    real = svc._peer_uid

    def peer_uid(sock):
        uid = real(sock)
        seen.append(uid)
        return {"same": uid, "other": uid + 1, "unreadable": None}[peer]

    svc._peer_uid = peer_uid

    async def scenario():
        svc.loop = asyncio.get_running_loop()
        server = await asyncio.start_unix_server(svc.handle, path=path)
        try:
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(b"GET /v1/status HTTP/1.1\r\n\r\n")
            await writer.drain()
            try:
                data = await asyncio.wait_for(reader.read(), 10)
            except ConnectionResetError:
                data = b""  # closed with our request unread: no answer either way
            writer.close()
            return data
        finally:
            server.close()

    try:
        data = asyncio.run(scenario())
    finally:
        import shutil
        shutil.rmtree(sdir, ignore_errors=True)
    assert seen == [os.getuid()]  # the real SO_PEERCRED read
    if peer == "same":
        assert data.startswith(b"HTTP/1.1 200") and svc.metrics.peer_rejected == 0
    else:
        assert data == b"" and svc.metrics.peer_rejected == 1
        assert "da_generator_peer_rejected_total 1" in svc._metrics().text


def test_a_uid_at_or_above_2_31_is_read_unsigned():
    """#2901 O-a: struct ucred's uid is unsigned; a user-namespace uid such as
    3000000000 must read as itself (read signed, every peer was refused)."""
    import struct
    raw = struct.pack("iII", 4321, 3_000_000_000, 3_000_000_001)
    assert gs.ucred_uid(raw) == 3_000_000_000
    raw = struct.pack("iII", -1, 0, 0)
    assert gs.ucred_uid(raw) == 0


@pytest.mark.parametrize("err", ["EAGAIN", "ENOMEM", "EMFILE"])
def test_a_fork_that_fails_for_load_is_busy_and_leaks_no_descriptor(tmp_path, monkeypatch, err):
    """#2901: fork failing with EAGAIN / ENOMEM (like EMFILE) rejects that
    write as busy — not 503 — and the result pipe is closed."""
    import errno
    import os
    work = tmp_path / "work"
    gs._prepare_work_dir(str(work))

    class _Real(_FakeService):
        _judge = gs.Service._judge
        _spawn = gs.Service._spawn

        @staticmethod
        def _fork():
            code = getattr(errno, err)
            raise OSError(code, os.strerror(code))

    svc = _Real(delay=0)
    svc.s.work_dir = str(work)
    monkeypatch.setattr(gs.shutil, "which", lambda name: "/bin/true")
    # _spawn refuses to fork with more than one thread; a thread another
    # test or plugin left running in this worker would turn the fork
    # failure under test into that refusal. The one-thread property itself
    # is test_generator_service.py::test_the_service_forks_with_one_thread.
    monkeypatch.setattr(gs.threading, "active_count", lambda: 1)
    before = len(os.listdir("/proc/self/fd"))

    async def scenario():
        svc.loop = asyncio.get_running_loop()
        resp = await svc.submit(_req("1" * 40, 25000), svc.loop.time())
        assert resp.status == 200, resp.doc
        assert _doc(resp)["reason"] == "busy" and "message" not in _doc(resp), _doc(resp)
    asyncio.run(scenario())
    assert len(os.listdir("/proc/self/fd")) <= before
    # #5123: answered, but no judgement ran, so the deadline ratio's own count stays.
    assert svc.metrics.judgements["rejected"] == 1 and svc.metrics.judgement_runs == 0


def test_more_than_one_thread_refuses_to_fork(tmp_path, monkeypatch):
    """#2901: a judgement process is forked only from a single-threaded
    service (a fork copies one thread and whatever locks the others held).
    With another thread running the write is refused 503
    VALIDATOR_UNAVAILABLE / internal_error, and nothing is forked."""
    import os
    work = tmp_path / "work"
    gs._prepare_work_dir(str(work))
    forked = []

    class _Real(_FakeService):
        _judge = gs.Service._judge
        _spawn = gs.Service._spawn

        @staticmethod
        def _fork():
            forked.append(1)
            raise OSError(1, "must not be reached")

    svc = _Real(delay=0)
    svc.s.work_dir = str(work)
    monkeypatch.setattr(gs.shutil, "which", lambda name: "/bin/true")
    monkeypatch.setattr(gs.threading, "active_count", lambda: 2)
    before = len(os.listdir("/proc/self/fd"))

    async def scenario():
        svc.loop = asyncio.get_running_loop()
        resp = await svc.submit(_req("1" * 40, 25000), svc.loop.time())
        doc = _doc(resp)
        assert resp.status == 503, (resp.status, doc)
        assert doc["error"] == "VALIDATOR_UNAVAILABLE" and doc["reason"] == "internal_error", doc
        assert set(doc) == {"error", "reason"}, doc  # #3961: the why is its log's
    asyncio.run(scenario())
    assert not forked, "forked with two threads"
    assert len(os.listdir("/proc/self/fd")) <= before


# ── --config-subdir normalisation (CodeRabbit on #3015) ─────────────────

@pytest.mark.parametrize("given,expected", [
    (".", ""), ("", ""), ("./", ""), ("./conf.d", "conf.d"), ("conf.d/", "conf.d"),
    ("conf.d", "conf.d"), ("a//b/./c/", "a/b/c"),
])
def test_config_subdir_is_normalised_to_what_ls_tree_prints(given, expected):
    assert gs._normalize_config_subdir(given) == expected


@pytest.mark.parametrize("given", ["/abs", "/", "../x", "conf.d/../x", ".."])
def test_config_subdir_outside_the_repository_is_refused(given):
    with pytest.raises(RuntimeError, match="--config-subdir"):
        gs._normalize_config_subdir(given)


# ── reader binaries named by relative paths (#3424) ─────────────────────

def test_main_makes_every_reader_binary_absolute_before_anything_else(tmp_path, monkeypatch):
    """The judgement process runs the route generator in a job directory: a
    relative `$DA_GUARD_BINARY`, `$DA_READ_BINARY` or `$DA_CRDECODE_BINARY`
    is made absolute (against the directory the service started in) by
    `main` — here before it refuses a `--repo` that does not exist, so no
    service starts."""
    import os
    import _lib_consumer_read as cr
    monkeypatch.chdir(tmp_path)
    for name in cr.READER_BINARY_ENVS:
        monkeypatch.setenv(name, f"bin/{name}")
    rc = gs.main(["--socket", str(tmp_path / "s.sock"), "--repo", str(tmp_path / "no-repo"),
                  "--config-subdir", "conf.d", "--work-dir", str(tmp_path / "work")])
    assert rc == gs.EXIT_CALLER_ERROR
    for name in cr.READER_BINARY_ENVS:
        assert os.environ[name] == str(tmp_path / "bin" / name), name


# ── #3943: the self-check decides readiness; only a pass clears a fault ──

_FAULT = [{"binary": "da-read", "subcommand": "prometheus-rules", "reason": "not_found"}]
_PROGRAMS = [(name, f"/x/{name}", ()) for name in ("da-crdecode", "da-guard", "da-read")]


def _gated_self_check(svc: _FakeService, answers: "dict[str, str | None]",
                      gate: "asyncio.Event | None" = None) -> None:
    """Each program's self-check answers *answers*[name] (None: passed),
    after *gate* when given."""
    async def one(name, exe, args):
        if gate is not None:
            await gate.wait()
        return answers.get(name)
    svc._self_check_one = one
    svc._self_check_programs = lambda: list(_PROGRAMS)


def test_a_self_check_that_started_before_a_fault_does_not_clear_it():
    """A pass clears only the faults that came before it began: the round
    that was running when a judgement's fault came says nothing about it."""
    async def main():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        gate = asyncio.Event()
        _gated_self_check(svc, {}, gate)
        running = asyncio.ensure_future(svc.self_check_round())
        await _settle()
        assert svc.self_check_running is True
        svc.tool_fault, svc._fault_seq = _FAULT, svc._fault_seq + 1
        gate.set()
        assert await running is False
        assert svc.self_check_state == "passed" and svc.tool_fault == _FAULT
        assert await svc.self_check_round() is True  # one that began after it
        assert svc.tool_fault is None
    asyncio.run(main())


def test_a_fault_reruns_the_self_check_until_one_passes():
    """A tool fault starts the self-check loop at once; a failed round leaves
    the fault, the next passing round clears it and ends the loop."""
    async def main():
        svc = _FakeService(delay=0)
        svc.s.self_check_seconds = 0.01
        svc.loop = asyncio.get_running_loop()
        answers = {"da-read": "failed"}
        _gated_self_check(svc, answers)
        svc._note_tool_fault(_FAULT)
        for _ in range(200):
            await asyncio.sleep(0.005)
            if svc.self_check_state == "failed":
                break
        assert svc.self_check_failures == [{"binary": "da-read", "reason": "failed"}]
        assert svc.tool_fault == _FAULT and not svc._self_check_task.done()
        answers.clear()
        await asyncio.wait_for(svc._self_check_task, 5)
        assert svc.self_check_state == "passed" and svc.tool_fault is None
        assert svc.metrics.self_checks["failed"] >= 1 and svc.metrics.self_checks["passed"] == 1
        assert proto.self_check_problem(svc._self_check_doc()) is None
    asyncio.run(main())


def test_a_judgement_that_ran_clears_no_tool_fault():
    """#3943: outcome `ran` may have ended before the program that failed —
    the verdict is given, the fault stays."""
    from types import SimpleNamespace
    svc = _FakeService(delay=0)
    svc.tool_fault = _FAULT
    reader = SimpleNamespace(result={"outcome": "ran", "rc": 0, "findings": {}, "cache": {}},
                             ended=True)
    resp = svc._verdict(gs.ChildRun(False, 0, reader, 0))
    assert _doc(resp)["result"] == "pass" and svc.tool_fault == _FAULT


@pytest.mark.parametrize("doc,ok", [
    ({"state": "passed", "failures": [], "running": False}, True),
    ({"state": "failed", "failures": [{"binary": "da-guard", "reason": "timed_out"}],
      "running": True}, True),
    ({"state": "failed", "failures": [], "running": False}, False),
    ({"state": "passed", "failures": [{"binary": "da-guard", "reason": "failed"}],
      "running": False}, False),
    ({"state": "failed", "failures": [{"binary": "da-guard", "reason": "it broke"}],
      "running": False}, False),
    ({"state": "passed", "failures": [], "running": False, "message": "x"}, False),
])
def test_the_self_check_document_is_closed(doc, ok):
    assert (proto.self_check_problem(doc) is None) is ok


def test_a_self_check_never_overlaps_a_judgement():
    """ADR-203 §3's memory budget holds one judgement (and its Go program)
    at a time; a self-check round is one more Go program. It waits for the
    running judgement, and while it runs no queued request starts — they
    wait in the queue, then run once it is done."""
    async def main():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.gate = asyncio.Event()  # the first judgement runs until released
        check_gate = asyncio.Event()
        seen = []

        async def one(name, exe, args):
            seen.append((name, svc.running is None, list(svc.judged)))
            await check_gate.wait()
            return None
        svc._self_check_one = one
        svc._self_check_programs = lambda: list(_PROGRAMS)
        first = asyncio.create_task(svc.submit(_req("1" * 40, 25000), svc.loop.time()))
        await _settle()
        assert svc.running is not None
        round_ = asyncio.ensure_future(svc.self_check_round())
        await _settle()
        assert seen == [], seen  # waits for the running judgement
        second = asyncio.create_task(svc.submit(_req("2" * 40, 25000), svc.loop.time()))
        await _settle()
        svc.gate.set()
        assert _doc(await first)["result"] == "pass"
        await _settle()
        # the round runs alone: the queued request has not started
        assert seen == [("da-crdecode", True, ["1" * 40])], seen
        assert svc.running is None and len(svc.waiting) == 1
        check_gate.set()
        assert await round_ is True
        assert [name for name, _free, _judged in seen] == ["da-crdecode", "da-guard", "da-read"]
        assert all(free for _name, free, _judged in seen)
        assert _doc(await second)["result"] == "pass"
        assert svc.judged == ["1" * 40, "2" * 40]
    asyncio.run(main())


# ── #4035: the --repo probe, `_run_held`, git_read's throttle ────────────

def _harness():
    import sys
    from pathlib import Path
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import _gsvc_harness
    return _gsvc_harness


def _git(repo, *args) -> None:
    """git in *repo*, inherited repository variables dropped (the harness's
    `git_env`: a git hook running pytest sets GIT_DIR)."""
    import subprocess
    h = _harness()
    subprocess.run([h.GIT, "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    *args], check=True, capture_output=True, timeout=60, env=h.git_env())


def _committed_repo(path):
    path.mkdir()
    _git(path, "init", "-q")
    (path / "conf.d").mkdir()
    (path / "conf.d" / "a.yaml").write_text("x: 1\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "t")
    return path


def test_a_test_s_git_ignores_an_inherited_repository(tmp_path, monkeypatch):
    """CodeRabbit (#4023): a git hook that runs pytest exports GIT_DIR /
    GIT_INDEX_FILE / …; the tests' git helpers must commit into the
    repository the test names, not that one — and keep the session's
    GIT_CONFIG_GLOBAL / GIT_CONFIG_NOSYSTEM (#3896)."""
    import os
    h = _harness()
    other = tmp_path / "other"
    other.mkdir()
    # git 2.43's `rev-parse --local-env-vars`, less the GIT_CONFIG* carriers;
    # the last six are the ones a list kept by hand had missed
    inherited = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                 "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE", "GIT_NO_REPLACE_OBJECTS",
                 "GIT_PREFIX", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE")
    for name in inherited:
        monkeypatch.setenv(name, str(other / name.lower()))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    env = h.git_env()
    assert sorted(set(inherited) & set(env)) == []
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env.get("GIT_CONFIG_GLOBAL") == os.environ.get("GIT_CONFIG_GLOBAL")
    repo = h.init_repo(tmp_path / "repo")
    commit = h.commit_tree(repo, {"t.yaml": "x: 1\n"})
    assert len(commit) == 40 and (repo / ".git" / "objects").is_dir()
    _committed_repo(tmp_path / "unit")  # the unit tests' own helper too
    assert list(other.iterdir()) == []


def _probing_service(tmp_path, repo, fmt: str = "sha1") -> "_FakeService":
    """A service whose `_repo_probe` is the real one, on *repo*."""
    import os
    svc = _FakeService(delay=0)
    svc.object_format = fmt
    svc.s.work_dir = str(tmp_path / "work")
    os.makedirs(gs._jobs_dir(svc.s.work_dir), exist_ok=True)
    svc.s.memory_limit_bytes = gs.DEFAULT_MEMORY_LIMIT_BYTES
    svc.s.self_check_timeout_seconds = 60.0
    svc.s.git, svc.s.repo = _harness().GIT, str(repo)
    return svc


def _probe(svc) -> "str | None":
    async def main():
        svc.loop = asyncio.get_running_loop()
        return await gs.Service._repo_probe(svc)
    return asyncio.run(main())


@pytest.mark.parametrize("how,fmt,want", [
    ("committed", "sha1", None),
    ("unborn", "sha1", None),                  # no commit yet reads as it did at start
    ("committed", "sha256", "repo_unreadable"),  # not the object format it had at start
    ("dangling-detached", "sha1", "repo_unreadable"),
    ("dangling-ref", "sha1", "repo_unreadable"),
    ("gone", "sha1", "repo_unreadable"),
])
def test_the_probe_is_start_up_s_judgement_of_the_repo(tmp_path, how, fmt, want):
    """The probe runs `_repo_judgement` through `_run_held`: what start-up
    serves it passes — a branch with no commit yet too — and what start-up
    refuses, or a repository whose object format is not the one served,
    is ``repo_unreadable``."""
    import shutil
    if how == "unborn":
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
    else:
        repo = _committed_repo(tmp_path / "repo")
    if how == "dangling-detached":
        (repo / ".git" / "HEAD").write_text("0123456789abcdef0123456789abcdef01234567\n",
                                            encoding="utf-8")
    elif how == "dangling-ref":
        branch = (repo / ".git" / "HEAD").read_text(encoding="utf-8").split(": ")[1].strip()
        (repo / ".git" / branch).write_text("0123456789abcdef0123456789abcdef01234567\n",
                                            encoding="utf-8")
    elif how == "gone":
        shutil.rmtree(repo)
    svc = _probing_service(tmp_path, repo, fmt)
    assert _probe(svc) == want
    assert svc._held_pids == set()


@pytest.mark.parametrize("where,errno_name,want", [
    ("dir", "EMFILE", "internal_error"),       # this service's own: its work directory
    ("exec", "EMFILE", "internal_error"),      # … or descriptors at the exec
    ("exec", "ENOMEM", "internal_error"),
    ("exec", "EAGAIN", "internal_error"),
    ("exec", "ENOENT", "repo_unreadable"),     # the git program itself
    ("exec", "EACCES", "repo_unreadable"),
    ("exec", "EPERM", "repo_unreadable"),
    ("exec", "ENOEXEC", "repo_unreadable"),
    ("held", "EMFILE", "internal_error"),      # a pidfd or a reader that failed
])
def test_a_probe_failure_of_the_service_s_own_is_no_unreadable_repo(where, errno_name, want):
    """The probe says ``repo_unreadable`` only for git — refused, timed out,
    or the git program gone, not executable or not a program; a failure of
    the service's own (descriptors, memory, its work directory, a pidfd)
    is ``internal_error``."""
    import errno
    err = OSError(getattr(errno, errno_name), errno_name)
    svc = _FakeService(delay=0)

    def no_dir():
        raise err

    async def no_exec(argv, work, env, **_kw):
        raise gs._ExecFailed(err)

    async def no_pidfd(argv, work, env, **_kw):
        raise err
    if where == "dir":
        svc._new_self_check_dir = no_dir
    else:
        svc._new_self_check_dir = lambda: "/nonexistent-work"
        svc._run_held = no_exec if where == "exec" else no_pidfd
    assert asyncio.run(gs.Service._repo_probe(svc)) == want


def _sleep_mark() -> "tuple[str, str]":
    import shutil
    import uuid
    return (shutil.which("sleep") or "/bin/sleep",
            f"300.{uuid.uuid4().int % 10**9:09d}")  # this test's sleep, by its argument


@pytest.mark.parametrize("which", ["program", "probe"])
def test_a_reader_that_cannot_be_added_leaves_no_process_or_descriptor(
        tmp_path, monkeypatch, which):
    """`_run_held` cannot watch the process's exit — `add_reader` fails
    (epoll's ENOSPC): the process is still killed and collected, its pidfd
    closed, its pid let go, and the reason is ``internal_error`` — nothing
    leaks, nothing escapes."""
    import errno
    import os
    import subprocess
    import _gsvc_child
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfd_open: Linux only")
    sleep, mark = _sleep_mark()
    git = tmp_path / "git"  # the probe's git: one that would hang
    git.write_text(f"#!/bin/sh\nexec '{sleep}' '{mark}'\n", encoding="utf-8")
    git.chmod(0o755)
    # what start-up's first run of --git would have kept: not asked again
    monkeypatch.setitem(_gsvc_child._LOCAL_ENV_VARS, str(git), frozenset({"GIT_DIR"}))
    svc = _probing_service(tmp_path, tmp_path)
    svc.s.git = str(git)
    started = []
    real_popen = subprocess.Popen

    def popen(*a, **kw):
        proc = real_popen(*a, **kw)
        started.append(proc.pid)
        return proc

    def no_reader(fd, *a):
        raise OSError(errno.ENOSPC, "No space left on device")

    def fds() -> int:
        return len(os.listdir("/proc/self/fd"))

    async def main():
        svc.loop = asyncio.get_running_loop()
        svc.loop.add_reader = no_reader
        before = fds()
        if which == "program":
            reason = await svc._self_check_one("da-read", sleep, (mark,))
        else:
            reason = await gs.Service._repo_probe(svc)
        return reason, fds() - before

    monkeypatch.setattr(gs.subprocess, "Popen", popen)
    reason, delta = asyncio.run(main())
    assert reason == "internal_error"
    assert delta == 0 and svc._held_pids == set()
    assert len(started) == 1
    assert not os.path.exists(f"/proc/{started[0]}"), "the process was not collected"


def test_a_probe_never_judges_on_a_cut_answer(tmp_path, monkeypatch, capsys):
    """CodeRabbit (#4050): the probe reads a bounded stdout. A `symbolic-ref`
    answer longer than that, cut short, names a ref that is not there —
    which `show-ref` would answer "absent", read as a branch with no commit
    yet: passed. A cut answer refuses --repo instead (``repo_unreadable``)."""
    import os
    import _gsvc_child
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfd_open: Linux only")
    long_ref = "refs/heads/" + "b" * (gs._SELF_CHECK_STDOUT_LIMIT + 100)
    git = tmp_path / "git"
    git.write_text(
        "#!/bin/sh\n"
        'case "$3" in\n'
        "  rev-parse) [ \"$4\" = --show-object-format ] && { printf 'sha1\\n\\n'; exit 0; }\n"
        "             exit 1;;\n"            # HEAD^{commit}: no commit
        f"  symbolic-ref) echo '{long_ref}'; exit 0;;\n"
        "  show-ref) exit 1;;\n"             # whatever is asked: not there
        "esac\nexit 2\n", encoding="utf-8")
    git.chmod(0o755)
    monkeypatch.setitem(_gsvc_child._LOCAL_ENV_VARS, str(git), frozenset({"GIT_DIR"}))
    svc = _probing_service(tmp_path, tmp_path)
    svc.s.git = str(git)
    assert _probe(svc) == "repo_unreadable"
    assert "longer than what is read of it" in capsys.readouterr().err


def test_a_probe_past_its_time_limit_logs_what_git_said(tmp_path, monkeypatch, capsys):
    """CodeRabbit (#4050): git's stderr goes to the log, as cli-reference
    says — also when git said something and then stopped answering: the
    probe's time-out line carries it (bounded), the answer never does."""
    import os
    import _gsvc_child
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfd_open: Linux only")
    sleep, mark = _sleep_mark()
    git = tmp_path / "git"
    git.write_text(f"#!/bin/sh\necho 'error: stuck reading pack {mark}' >&2\n"
                   f"exec '{sleep}' '{mark}'\n", encoding="utf-8")
    git.chmod(0o755)
    monkeypatch.setitem(_gsvc_child._LOCAL_ENV_VARS, str(git), frozenset({"GIT_DIR"}))
    svc = _probing_service(tmp_path, tmp_path)
    svc.s.git = str(git)
    svc.s.self_check_timeout_seconds = 0.5
    assert _probe(svc) == "repo_unreadable"
    err = capsys.readouterr().err
    assert "git did not answer within 0.5s" in err, err
    assert f"error: stuck reading pack {mark}" in err, err


def test_a_probe_logs_the_end_of_a_long_stderr(tmp_path, monkeypatch, capsys):
    """#4774: the log keeps the END of what git said: its reason is there.
    It read the first 1024 bytes of stderr, so a reason behind 5000 bytes of
    progress lines never reached the log."""
    import os
    import _gsvc_child
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfd_open: Linux only")
    sleep, mark = _sleep_mark()
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\n"
                   "i=0; while [ $i -lt 100 ]; do echo 'remote: counting objects 0123456789"
                   "0123456789' >&2; i=$((i+1)); done\n"
                   f"echo 'error: stuck reading pack {mark}' >&2\n"
                   f"exec '{sleep}' '{mark}'\n", encoding="utf-8")
    git.chmod(0o755)
    monkeypatch.setitem(_gsvc_child._LOCAL_ENV_VARS, str(git), frozenset({"GIT_DIR"}))
    svc = _probing_service(tmp_path, tmp_path)
    svc.s.git = str(git)
    svc.s.self_check_timeout_seconds = 0.5
    assert _probe(svc) == "repo_unreadable"
    err = capsys.readouterr().err
    assert f"error: stuck reading pack {mark}" in err, err[-300:]
    assert "earlier characters not shown" in err, err[:300]


def test_an_unwatched_process_the_kill_does_not_end_never_blocks_the_loop(
        tmp_path, monkeypatch):
    """CodeRabbit (#4023): no reader on the pidfd AND a kill that does not
    end the process (`_kill_group` a no-op): `_run_held` polls for its end —
    the loop keeps running (a ticker never misses a beat by the process's
    lifetime), and its pid stays held until it is collected. A blocking
    `proc.wait()` there holds the loop the whole 1.5 s."""
    import errno
    import os
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfd_open: Linux only")
    sleep, _mark = _sleep_mark()
    svc = _probing_service(tmp_path, tmp_path)
    monkeypatch.setattr(gs, "_kill_group", lambda pid: None)

    def no_reader(fd, *a):
        raise OSError(errno.ENOSPC, "No space left on device")

    async def main():
        svc.loop = asyncio.get_running_loop()
        svc.loop.add_reader = no_reader
        gaps, held = [], []
        done = asyncio.Event()

        async def ticker():
            last = svc.loop.time()
            while not done.is_set():
                await asyncio.sleep(0.02)
                now = svc.loop.time()
                gaps.append(now - last)
                held.append(bool(svc._held_pids))
                last = now
        tick = asyncio.ensure_future(ticker())
        began = svc.loop.time()
        work = svc._new_self_check_dir()
        with pytest.raises(OSError):
            await svc._run_held([sleep, "1.5"], work, dict(os.environ))
        took = svc.loop.time() - began
        done.set()
        await tick
        return took, gaps, held

    took, gaps, held = asyncio.run(main())
    assert took >= 1.4, took  # it ran its course: the kill did nothing
    assert max(gaps) < 0.5, max(gaps)
    assert sum(held) >= 10, held  # held while it ran
    assert svc._held_pids == set()


def test_a_step_past_its_time_limit_fails_the_round_that_moment(tmp_path, monkeypatch):
    """Past --self-check-timeout-seconds the round is ``failed`` with that
    step's reason while the killed process is still being collected: no
    tool fault, no ``_fault_seq``, no round counted yet."""
    import os
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfd_open: Linux only")
    sleep, _mark = _sleep_mark()
    svc = _probing_service(tmp_path, tmp_path)
    svc.s.self_check_timeout_seconds = 0.2
    svc.self_check_state = "passed"
    monkeypatch.setattr(gs, "_kill_group", lambda pid: None)  # it outlives the kill
    failure = {"binary": "git", "reason": "repo_unreadable"}

    async def main():
        svc.loop = asyncio.get_running_loop()
        work = svc._new_self_check_dir()
        run = asyncio.ensure_future(svc._run_held([sleep, "1.2"], work, dict(os.environ),
                                                  timeout_failure=failure))
        await asyncio.sleep(0.6)
        seen = (svc.self_check_state, list(svc.self_check_failures), bool(svc._held_pids),
                run.done(), svc.tool_fault, svc._fault_seq, dict(svc.metrics.self_checks))
        return seen, await run

    seen, run = asyncio.run(main())
    assert seen == ("failed", [failure], True, False, None, 0, {}), seen
    assert run.timed_out is True


def test_a_round_ending_after_a_git_read_was_scheduled_moves_its_start():
    """A git_read's round starts --self-check-seconds after the LATEST round
    ended, measured when its timer is due — not only when it was set.
    Interval 1.0: a round ends at 0 and the ask is set for 1.0; a tool
    fault's round ends at 0.4; the asked-for round starts at 1.4, not at
    1.0."""
    async def main():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.s.self_check_seconds = 1.0
        started: list = []
        svc._ensure_self_check_loop = lambda: started.append(svc.loop.time())
        svc._last_round_end = svc.loop.time()
        svc._note_git_read()
        await asyncio.sleep(0.4)
        svc._last_round_end = svc.loop.time()  # the tool fault's round ends
        later_end = svc._last_round_end
        for _ in range(200):
            await asyncio.sleep(0.01)
            if started:
                break
        await asyncio.sleep(0.5)
        return started, later_end
    started, later_end = asyncio.run(main())
    assert len(started) == 1, started
    assert started[0] >= later_end + 1.0 - 0.01, (started[0] - later_end)


def test_a_git_read_s_timer_is_set_for_the_interval_after_the_latest_round():
    """The timer is set --self-check-seconds after the latest round ended —
    not at once, to be put off again and again when it is due (a timer due
    at once that only reschedules itself spins the loop)."""
    async def main():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.s.self_check_seconds = 30.0
        svc._last_round_end = svc.loop.time()
        svc._note_git_read()
        when = svc._git_read_timer.when()
        svc.shutdown()
        return when - svc._last_round_end
    assert asyncio.run(main()) == pytest.approx(30.0, abs=0.5)


def test_a_burst_of_git_reads_is_one_timer():
    """The asks before a round begins are one: one timer, one round — and
    the one timer is the one shutdown cancels."""
    async def main():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.s.self_check_seconds = 0.1
        started: list = []
        svc._ensure_self_check_loop = lambda: started.append(svc.loop.time())
        svc._last_round_end = svc.loop.time()
        for _ in range(5):
            svc._note_git_read()
        await asyncio.sleep(0.4)
        return started
    assert len(asyncio.run(main())) == 1


def test_a_round_that_ran_answers_the_git_reads_asked_before_it():
    """A round asked for by git_read and not begun yet — a tool fault's
    round runs first: that round's probe answers the ask (it clears it once
    it holds the slot). When the timer is due nothing is left asked for: no
    second round."""
    async def main():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.s.self_check_seconds = 0.3
        _gated_self_check(svc, {})
        started: list = []
        svc._last_round_end = svc.loop.time()
        svc._note_git_read()
        svc._ensure_self_check_loop = lambda: started.append(svc.loop.time())
        assert await svc.self_check_round() is True  # the tool fault's round
        await asyncio.sleep(1.0)  # past the timer, and past its reschedule
        return started, svc._git_read_pending
    started, pending = asyncio.run(main())
    assert (started, pending) == ([], False)


def test_a_git_read_marks_nothing_and_shutdown_cancels_its_timer():
    """A git_read sets only the ask — no tool fault, no failed state, ready
    untouched — and its timer goes with shutdown: no round starts after."""
    async def main():
        svc = _FakeService(delay=0)
        svc.loop = asyncio.get_running_loop()
        svc.s.self_check_seconds = 0.2
        svc.self_check_state = "passed"
        started: list = []
        svc._ensure_self_check_loop = lambda: started.append(svc.loop.time())
        svc._last_round_end = svc.loop.time()
        svc._note_git_read()
        marked = (svc._git_read_pending, svc.tool_fault, svc._fault_seq, svc.self_check_state)
        timer = svc._git_read_timer
        svc.shutdown()
        await asyncio.sleep(0.5)
        return marked, timer, svc._git_read_timer, started
    marked, timer, after, started = asyncio.run(main())
    assert marked == (True, None, 0, "passed")
    assert timer is not None and timer.cancelled() and after is None
    assert started == []


@pytest.mark.parametrize("doc,ok", [
    ({"state": "failed", "failures": [{"binary": "git", "reason": "repo_unreadable"}],
      "running": False}, True),
    ({"state": "failed", "failures": [{"binary": "git", "reason": "internal_error"}],
      "running": True}, True),
    ({"state": "failed", "failures": [{"binary": "git", "reason": "not_found"}],
      "running": False}, False),
    ({"state": "failed", "failures": [{"binary": "git", "reason": "timed_out"}],
      "running": False}, False),
    ({"state": "failed", "failures": [{"binary": "da-read", "reason": "repo_unreadable"}],
      "running": False}, False),
    ({"state": "failed", "failures": [{"binary": "sh", "reason": "internal_error"}],
      "running": False}, False),
])
def test_a_self_check_failure_pairs_its_binary_with_its_reasons(doc, ok):
    """``repo_unreadable`` for git only, a program's reasons for a program
    only; the union is SELF_CHECK_REASONS, each once."""
    assert (proto.self_check_problem(doc) is None) is ok
    assert set(proto.SELF_CHECK_REASONS) == (set(proto.SELF_CHECK_PROGRAM_REASONS)
                                             | set(proto.SELF_CHECK_GIT_REASONS))
    assert len(proto.SELF_CHECK_REASONS) == len(set(proto.SELF_CHECK_REASONS))


# ── #4035: start-up drives the same judgement ────────────────────────────

def _main(tmp_path, monkeypatch, repo) -> "tuple[int, list]":
    """`main` up to serving: what it returns, and what it would serve."""
    import os
    import _lib_consumer_read as cr
    for name in cr.READER_BINARY_ENVS:  # main pins them: put back afterwards
        monkeypatch.setenv(name, os.environ.get(name, "x"))
    served = []

    async def no_serve(settings, fmt):  # a start that is not refused returns, never hangs
        served.append(fmt)
    monkeypatch.setattr(gs, "serve", no_serve)
    monkeypatch.setattr(gs, "_become_subreaper", lambda: None)
    rc = gs.main(["--socket", str(tmp_path / "s.sock"), "--repo", str(repo),
                  "--git", _harness().GIT, "--config-subdir", "conf.d",
                  "--work-dir", str(tmp_path / "work")])
    return rc, served


def test_start_up_runs_each_step_of_the_judgement_once(tmp_path, monkeypatch, capsys):
    """Start-up drives `_repo_judgement`: every argv it yields runs once, in
    order, and `_check_config_subdir` runs no git of its own to find HEAD —
    it is handed the commit the judgement found."""
    import subprocess
    repo = _committed_repo(tmp_path / "repo")
    real = subprocess.run
    ran = []

    def run(argv, *a, **kw):
        ran.append([x if isinstance(x, str) else x.decode() for x in argv[3:]])
        return real(argv, *a, **kw)
    monkeypatch.setattr(gs.subprocess, "run", run)
    rc, served = _main(tmp_path, monkeypatch, repo)
    assert rc == gs.EXIT_OK and served == ["sha1"], capsys.readouterr().err
    heads = [r for r in ran if "HEAD^{commit}" in r]
    assert heads == [["rev-parse", "--verify", "--quiet", "HEAD^{commit}"]], ran


@pytest.mark.parametrize("branch", ["initial", "another"])
def test_a_branch_with_no_commit_yet_starts_unchecked(tmp_path, monkeypatch, capsys, branch):
    """`git init` and nothing committed — or HEAD switched to a branch with
    no commit yet: said on stderr, started."""
    if branch == "initial":
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
    else:
        repo = _committed_repo(tmp_path / "repo")
        _git(repo, "symbolic-ref", "HEAD", "refs/heads/not-yet")
    rc, served = _main(tmp_path, monkeypatch, repo)
    err = capsys.readouterr().err
    assert rc == gs.EXIT_OK and served == ["sha1"], err
    assert "has no HEAD commit; --config-subdir 'conf.d' is not checked" in err, err


# ── #4570: --max-result-bytes and what tenant-api reads ─────────────────

def _go_max_response_bytes() -> int:
    """`maxResponseBytes` of tenant-api's generator client, from its source:
    an integer literal or `a << b`, nothing else (a new form is red here)."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "components" / "tenant-api" / "internal"
           / "generator" / "client.go").read_text(encoding="utf-8")
    (expr,) = re.findall(r"^const maxResponseBytes = (.+)$", src, re.M)
    m = re.fullmatch(r"(\d+)(?:\s*<<\s*(\d+))?", expr.strip())
    assert m, f"maxResponseBytes = {expr!r}: not a form this test reads"
    return int(m.group(1)) << int(m.group(2) or 0)


def test_tenant_api_reads_every_answer_the_ceiling_admits():
    """The relation: an answer is its result plus at most the envelope
    (`test_an_answer_adds_at_most_the_envelope_to_its_result`), a result is
    at most --max-result-bytes, which the service refuses above the ceiling
    (`test_a_max_result_bytes_outside_its_range_refuses_to_start`). So
    tenant-api's read limit must hold ceiling + envelope, or a write the
    service passes is refused there as bad_response."""
    assert _go_max_response_bytes() >= proto.MAX_RESULT_BYTES_CEILING + proto.ANSWER_ENVELOPE_BYTES
    assert gs.DEFAULT_MAX_RESULT_BYTES <= proto.MAX_RESULT_BYTES_CEILING


@pytest.mark.parametrize("value,refused", [
    (proto.MAX_RESULT_BYTES_CEILING, False), (proto.MIN_RESULT_BYTES, False),
    (proto.MAX_RESULT_BYTES_CEILING + 1, True), (proto.MIN_RESULT_BYTES - 1, True),
    (1, True), (0, True), (-1, True)])
def test_a_max_result_bytes_outside_its_range_refuses_to_start(value, refused):
    svc = _FakeService(delay=0)
    svc.s.max_result_bytes = value
    if refused:
        with pytest.raises(RuntimeError, match=r"--max-result-bytes .* is outside 1024 to"):
            gs._check_limits(svc.s)
    else:
        gs._check_limits(svc.s)


@pytest.mark.parametrize("outcome", ["ran-pass", "ran-findings", "too_large", "memory",
                                     "render_config", "git_read", "tool_fault"])
def test_an_answer_adds_at_most_the_envelope_to_its_result(outcome):
    """Whatever the judgement process sent (`result_payload`, at most the
    limit), the answer made of it is at most that plus ANSWER_ENVELOPE_BYTES:
    the service re-encodes the result's own fields as they were encoded and
    adds a fixed few. Non-ASCII and the widest integers included."""
    import _gsvc_child as child
    from types import SimpleNamespace
    big = "é x" * 3000
    finding = {"severity": "error", "kind": "k", "file": big, "message": big}
    result = {"outcome": outcome.split("-")[0], "rc": 0 if outcome == "ran-pass" else 1,
              "findings": {"schema": "s", "findings": [finding] * 5},
              "validated": {"base_commit": "a" * 64, "files": {big: "b" * 64}, "policy_sha256": None},
              "rendered": {"render_config": "da-render.yaml", "out_dir": "o",
                           "files": [{"path": "o/x", "content_b64": "QQ==" * 4000, "sha256": "c" * 64}]},
              "key_verdict": {"status": "complete", "tenants": 2 ** 63, "seconds": 1e308,
                              "findings": [], "truncated": 0},
              "cache": {"parses": 2 ** 63, "hits": 2 ** 63, "stored": 2 ** 63, "unreadable": 2 ** 63},
              "hit_keys": [], "tree_tenants": 2 ** 63, "size": 2 ** 63, "limit": 2 ** 63,
              "detail": big, "faults": [{"binary": "da-guard", "subcommand": "confd-split",
                                         "reason": "stale"}] * 50}
    payload = child.result_payload(result, 0)
    reader = SimpleNamespace(result=json.loads(payload), ended=True)
    svc = _FakeService(delay=0)
    svc._note_tool_fault = lambda faults: None  # no loop here to run a self-check on
    svc._note_git_read = lambda: None
    resp = svc._verdict(gs.ChildRun(False, 0, reader, 2 ** 63))
    assert len(resp.body) <= len(payload) + proto.ANSWER_ENVELOPE_BYTES, (len(resp.body), len(payload))
