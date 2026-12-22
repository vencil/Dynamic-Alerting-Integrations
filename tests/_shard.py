"""Deterministic test sharding for CI (`pytest --shard=K/N`).

CI splits the required pytest leg into N parallel jobs; each job passes
``--shard=K/N`` and keeps only the tests this module assigns to shard K.

Two ways to assign, and every job of one run takes the SAME one:

* **By measured file weight** (``--shard-timings=FILE``, #5052): FILE maps
  test-file paths to seconds, measured by an earlier run on main (the plan
  job in ci.yml fetches it; it is never committed). Whole files go to shards
  by longest-processing-time first — heaviest file onto the lightest shard —
  which evens out the shards' wall time where a hash only evens out their
  test COUNT (crc32 left the slowest shard ~40% above the fastest: p50
  1181 s vs 829 s over 10 main runs, 2026-12-20). A file with no entry
  is placed after all of those, weighing their median: so where a TIMED file
  goes follows from FILE alone, and a shard skips the other shards' timed
  files before importing them (tests/conftest.py, #5085).
* **By a hash of the nodeid** (no timings, or an empty object): the
  fallback when no artifact could be fetched — first run, expired
  artifact, a token that may not read actions. Still a correct partition,
  only a less even one.

⛔ The timings file is an artifact, not a committed file: a committed timing
file is one more file every PR would touch, the merge-conflict shape the
split exists to get away from (the reason the hash came first).

⛔ Why ``zlib.crc32`` and not ``hash()``: ``hash(str)`` is salted per process
(PYTHONHASHSEED), so two xdist workers — or two CI jobs — would disagree on
which shard a test belongs to, and a test could run twice or never. Both
assignments below are pure in their inputs (the collected nodeids and the
timings mapping; ties broken by path, never by dict or set order), so jobs
with the same inputs compute the same partition and the N shards cover the
collection exactly once.

⛔ "The same inputs" is checked, not assumed. Each shard records the sha256
of the timings it split by and ``collection_fingerprint`` of the files it
collected that have no timing (tests/conftest.py, into
``--shard-timings-out``), and the python-tests gate's merge
(scripts/ops/plan_pytest_shards.py) fails unless all N agree. Those two are
everything the split is a function of; the timed files a shard skipped are
not collected there, so no shard can vouch for them.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
import zlib
from pathlib import Path

_SPEC_RE = re.compile(r"^([1-9][0-9]*)/([1-9][0-9]*)$")

# A timings file is our own output, but its numbers come from test runs.
# Bound it before trusting it (the same bound as plan_race_shards.py).
MAX_TIMINGS_BYTES = 1 << 20


def parse_shard_spec(spec: str) -> tuple[int, int]:
    """Parse ``"K/N"`` (1-based) into ``(K, N)``; raise ValueError otherwise."""
    m = _SPEC_RE.match(spec.strip())
    if not m:
        raise ValueError(f"--shard expects K/N with 1 <= K <= N, got {spec!r}")
    k, n = int(m.group(1)), int(m.group(2))
    if k > n:
        raise ValueError(f"--shard expects K/N with 1 <= K <= N, got {spec!r}")
    return k, n


def shard_of(nodeid: str, total: int) -> int:
    """Return the 1-based shard that owns ``nodeid`` out of ``total``."""
    return zlib.crc32(nodeid.encode("utf-8")) % total + 1


def file_of(nodeid: str) -> str:
    """The test file part of a nodeid (``tests/a/test_x.py::t[1]`` →
    ``tests/a/test_x.py``): the unit the timings and the LPT split use."""
    return nodeid.split("::", 1)[0]


def collection_fingerprint(nodeids) -> str:
    """sha256 of the SET of test files the nodeids come from (sorted, one per
    line): what the file-weighted split is a function of."""
    files = sorted({file_of(n) for n in nodeids})
    return hashlib.sha256("\n".join(files).encode("utf-8")).hexdigest()


def validate_timings(doc) -> dict[str, float] | None:
    """``{file: seconds}`` with finite, non-negative numbers, else None."""
    if not isinstance(doc, dict):
        return None
    out: dict[str, float] = {}
    for k, v in doc.items():
        if not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        if not math.isfinite(v) or v < 0:
            return None
        out[k] = float(v)
    return out


def load_timings(path: Path) -> dict[str, float]:
    """Read a timings file strictly: raise ValueError on anything unusable.

    Strict on purpose. Whether to fall back to the hash is decided ONCE, in
    the plan job, which always hands every shard the same file (``{}`` when
    it fell back). A shard that quietly fell back on its own would split by
    a different function than its siblings, and some tests would run twice
    while others ran nowhere — every job still green.
    """
    try:
        if path.stat().st_size > MAX_TIMINGS_BYTES:
            raise ValueError(f"--shard-timings {path} exceeds {MAX_TIMINGS_BYTES} bytes")
        doc = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"--shard-timings: cannot read {path}: {exc.strerror or exc}") from None
    except ValueError as exc:   # JSONDecodeError, UnicodeDecodeError
        raise ValueError(f"--shard-timings {path} is not JSON: {exc}") from None
    timings = validate_timings(doc)
    if timings is None:
        raise ValueError(f"--shard-timings {path} is not a {{file: seconds}} object")
    return timings


def assign_files(files, timings: dict[str, float], total: int) -> dict[str, int]:
    """Map each of *files* to a 1-based shard by longest-processing-time first.

    Every file in *timings*, in *files* or not, goes heaviest first onto the
    currently lightest shard; then the files missing from *timings*, each
    weighing the median of the timings (1.0 when there are none). ⛔ In that
    order: a timed file's shard must not depend on *files*, because a shard
    decides which timed files to skip before it has collected anything. Ties
    break on (weight, path) and then on (load, file count, shard index), so
    the result does not depend on collection order.
    """
    if total < 1:
        raise ValueError("total must be >= 1")
    uniq = set(files)
    default = statistics.median(timings.values()) if timings else 1.0

    def weight(f: str) -> float:
        return timings.get(f, default)

    loads = [0.0] * total
    counts = [0] * total
    out: dict[str, int] = {}
    for f in [*sorted(timings, key=lambda f: (-weight(f), f)), *sorted(uniq - set(timings))]:
        i = min(range(total), key=lambda j: (loads[j], counts[j], j))
        out[f] = i + 1
        loads[i] += weight(f)
        counts[i] += 1
    return {f: out[f] for f in uniq}


def select(nodeids, k: int, total: int, timings: dict[str, float] | None) -> list[bool]:
    """For each nodeid, whether shard *k* of *total* keeps it.

    Non-empty *timings*: whole files by ``assign_files``. Empty or None: the
    per-nodeid hash.
    """
    nodeids = list(nodeids)
    if not timings:
        return [shard_of(n, total) == k for n in nodeids]
    plan = assign_files((file_of(n) for n in nodeids), timings, total)
    return [plan[file_of(n)] == k for n in nodeids]
