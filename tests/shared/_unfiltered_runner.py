"""Run a tool with the output filter taken off (#4626), for the one test that
shows a hostile peer's bytes reach a tool's output when nothing filters them
(test_transport_errors_guard.test_the_hostile_error_body_reaches_a_tools_output).

usage: python3 _unfiltered_runner.py <script> [args...]
"""
import os
import runpy
import sys

script = os.path.abspath(sys.argv[1])
tools = os.path.join(os.path.dirname(script), os.pardir)
sys.path.insert(0, os.path.dirname(script))
sys.path.insert(1, tools)

import _lib_compat  # noqa: E402  (installs the filter: taken off below)

#: The filtered streams, kept alive: a finalizer would close the buffer they
#: share with the originals.
_kept = []
for name, original in zip(("stdout", "stderr"), _lib_compat._REPLACED_STREAMS):
    _kept.append(getattr(sys, name))
    _kept[-1].flush()
    setattr(sys, name, original)
    setattr(sys, f"__{name}__", original)
_lib_compat.install_output_filter = lambda: None

sys.argv = sys.argv[1:]
runpy.run_path(script, run_name="__main__")
