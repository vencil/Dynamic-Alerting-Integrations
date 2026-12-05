"""Run a tool with an exception injected right after its arguments parse (#3094).

``python _crash_runner.py <scripts/tools dir> <tool.py> [args...]`` runs the
tool as ``__main__`` (``runpy``, the tool's directory and the library first on
``sys.path`` as for a direct run), with ``ArgumentParser.parse_args`` replaced
by one that parses and then raises ``RuntimeError(INJECTED)``: the crash is in
``--json`` mode, past the tool's own argument checks. The stdout contract
gates assert what follows — rc 2, the crash line on stderr, nothing on stdout
(#3558):
  - tests/shared/test_json_stdout_contract.py
  - tests/dx/test_dx_json_stdout_contract.py
"""
from __future__ import annotations

import argparse
import os
import runpy
import sys

INJECTED = "injected crash (#3094)"

if __name__ == "__main__":
    tools_dir, script = sys.argv[1], sys.argv[2]
    sys.argv = sys.argv[2:]
    sys.path.insert(0, os.path.dirname(script))
    sys.path.insert(0, tools_dir)
    _parse = argparse.ArgumentParser.parse_args

    def _parse_then_crash(self, *args, **kwargs):
        _parse(self, *args, **kwargs)
        raise RuntimeError(INJECTED)

    argparse.ArgumentParser.parse_args = _parse_then_crash
    runpy.run_path(script, run_name="__main__")
