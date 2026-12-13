"""Run one da-tools script with an audit hook that counts what it does.

    python _count_child.py <counts.json> <script.py> [args...]

The script runs as ``__main__`` in this process (``runpy``), with
``sys.argv`` set as if it had been started directly. A ``sys.addaudithook``
hook counts, for the whole process and every thread:

* ``opens``: files opened under ``$PERF_TREE_ROOTS`` (``os.pathsep``-joined
  directories), total and distinct — what Python read or wrote of the tree.
  A Go helper (da-guard) reading the tree is not seen here; its runs are
  counted under ``spawns``.
* ``spawns``: subprocesses started, keyed by the program's base name plus
  its first argument (``kubectl get``, ``da-guard parse-tree``, ``git
  rev-parse`` …).
* ``urllib``: ``urllib.Request`` events, keyed by host-less path.

The counts are written to <counts.json> at interpreter exit, whatever the
exit code. Only the harness (``datools_capacity_baseline.py``) starts this.
"""
from __future__ import annotations

import atexit
import collections
import json
import os
import runpy
import sys
import threading
import urllib.parse

_lock = threading.Lock()
_opens: collections.Counter[str] = collections.Counter()
_spawns: collections.Counter[str] = collections.Counter()
_urls: collections.Counter[str] = collections.Counter()
_roots = tuple(os.path.realpath(r) + os.sep
               for r in os.environ.get("PERF_TREE_ROOTS", "").split(os.pathsep) if r)


def _hook(event: str, args: tuple) -> None:
    if event == "open":
        path = args[0]
        if isinstance(path, (str, bytes, os.PathLike)) and not isinstance(path, int):
            p = os.fsdecode(path)
            if _roots and os.path.realpath(p).startswith(_roots):
                with _lock:
                    _opens[p] += 1
    elif event == "subprocess.Popen":
        argv = args[1]
        if isinstance(argv, (list, tuple)) and argv:
            prog = os.path.basename(os.fsdecode(argv[0]))
            if prog.startswith("python") and len(argv) > 1:
                prog = os.path.basename(os.fsdecode(argv[1]))
                argv = argv[1:]
            first = next((os.fsdecode(a) for a in argv[1:] if not os.fsdecode(a).startswith("-")), "")
            with _lock:
                _spawns[f"{prog} {first}".strip()] += 1
    elif event == "urllib.Request":
        with _lock:
            _urls[urllib.parse.urlsplit(args[0]).path] += 1


def _dump(out: str) -> None:
    with _lock:
        doc = {"opens_total": sum(_opens.values()), "opens_distinct": len(_opens),
               "spawns": dict(sorted(_spawns.items())), "urllib": dict(sorted(_urls.items()))}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)


def main() -> None:
    out, script, *rest = sys.argv[1:]
    atexit.register(_dump, out)
    sys.addaudithook(_hook)
    sys.argv = [script, *rest]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
