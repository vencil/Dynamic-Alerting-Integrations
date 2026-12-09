"""Run a tool with one of #4626's defences taken off, for the tests that show
the tests of that defence are not green for want of a hazard
(test_transport_errors_guard).

usage: python3 _unfiltered_runner.py [--knock-out=filter|peer_text] <script> [args...]

* ``filter`` (the default): the output filter ``_lib_compat`` installs on
  stdout and stderr is taken off.
* ``peer_text``: ``_lib_label.peer_text`` gives back what it was handed (no
  cleaning, no cut); the filter stays on. Every user imports it by name
  after this runs, so each gets the stand-in.
"""
import os
import runpy
import sys

knock_out = "filter"
if sys.argv[1].startswith("--knock-out="):
    knock_out = sys.argv.pop(1).split("=", 1)[1]
if knock_out not in ("filter", "peer_text"):
    raise SystemExit(f"unknown --knock-out: {knock_out}")

script = os.path.abspath(sys.argv[1])
tools = os.path.join(os.path.dirname(script), os.pardir)
sys.path.insert(0, os.path.dirname(script))
sys.path.insert(1, tools)

import _lib_compat  # noqa: E402  (installs the filter: taken off below)

#: The filtered streams, kept alive: a finalizer would close the buffer they
#: share with the originals.
_kept = []
if knock_out == "filter":
    for name, original in zip(("stdout", "stderr"), _lib_compat._REPLACED_STREAMS):
        _kept.append(getattr(sys, name))
        _kept[-1].flush()
        setattr(sys, name, original)
        setattr(sys, f"__{name}__", original)
    _lib_compat.install_output_filter = lambda: None
else:
    import _lib_label  # noqa: E402
    _lib_label.peer_text = str

sys.argv = sys.argv[1:]
runpy.run_path(script, run_name="__main__")
