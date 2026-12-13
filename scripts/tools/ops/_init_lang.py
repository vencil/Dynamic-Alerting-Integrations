"""The language `da-tools init` speaks to the operator: 'zh' or 'en'.

Read once, at import (`DA_LANG`, then `LANG`). Every `_init_*` module reads
`_init_lang.CLI_LANG` at call time rather than importing the value, so a test
that pins the language sets it here, once, for all of them.
"""
from __future__ import annotations

import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_python import detect_cli_lang  # noqa: E402

CLI_LANG = detect_cli_lang()

__all__ = ['CLI_LANG']
