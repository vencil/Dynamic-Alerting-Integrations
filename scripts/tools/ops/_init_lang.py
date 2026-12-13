"""The language `da-tools init` speaks to the operator: 'zh' or 'en'.

Read once, at import, by `_lib_i18n.detect_cli_lang` (which says which
environment variables decide, and in what order). Every `_init_*` module reads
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
from _lib_i18n import detect_cli_lang  # noqa: E402

CLI_LANG = detect_cli_lang()

__all__ = ['CLI_LANG']
