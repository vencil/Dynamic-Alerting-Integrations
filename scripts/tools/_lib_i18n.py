"""The CLI language and the one way a tool picks its text by it.

Every bilingual tool answers in the language :func:`detect_cli_lang` reads
from the environment (``DA_LANG``, then ``LC_ALL``, then ``LANG``: the
first that starts with ``zh`` or ``en`` decides, so an explicit
``DA_LANG=en`` beats ``LC_ALL=zh_TW``). :func:`i18n_text` picks between two
strings by it.

Stdlib only, and imports no other ``_lib_*``: it sits under every library
that prints (`_lib_godispatch` reads the language from here without reaching
`_lib_validation`'s import cycle; tests/shared/test_lib_import_direction.py).
"""
from __future__ import annotations

import os


def detect_cli_lang() -> str:
    """Detect CLI language from environment variables.

    Checks in order: ``DA_LANG``, ``LC_ALL``, ``LANG``.
    Returns ``'zh'`` if any starts with ``zh``, ``'en'`` otherwise.
    """
    for var in ("DA_LANG", "LC_ALL", "LANG"):
        val: str = os.environ.get(var, "")
        if val.startswith("zh"):
            return "zh"
        if val.startswith("en"):
            return "en"
    return "en"


def i18n_text(zh: str, en: str) -> str:
    """Return *zh* or *en* based on ``detect_cli_lang()`` result.

    Intended as a lightweight ``window.__t`` equivalent for Python CLI tools,
    replacing ad-hoc ``msg = zh if _LANG == 'zh' else en`` patterns.
    """
    return zh if detect_cli_lang() == "zh" else en
