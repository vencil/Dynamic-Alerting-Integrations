"""How init describes a YAML file that repeats a key (#4111).

Shared by the customer's root `.gitlab-ci.yml` (`_init_gitlab_root`) and the
`.da-init.yaml` marker (`_init_ownership`).
"""
from __future__ import annotations

import sys
from typing import Optional

from pathlib import Path

import yaml

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_yaml_strict import DuplicateKeyError, strict_safe_load  # noqa: E402


def _duplicate_key_in(path: Path) -> Optional[DuplicateKeyError]:
    """The repeated key in *path* as the strict reading reports it, or None
    (no file, unreadable, no duplicate, or another parse error)."""
    try:
        strict_safe_load(path.read_text(encoding='utf-8', errors='replace'))
    except DuplicateKeyError as exc:
        return exc
    except (OSError, yaml.YAMLError):
        return None
    return None


def _duplicate_key_where(exc: Optional[DuplicateKeyError], is_zh: bool) -> str:
    """`repeats the key `k` at line N (first defined at line M)`.

    A key written as an alias carries the anchor's marks, not a line the key
    is on (`DuplicateKeyError.through_alias`), so no line is claimed then."""
    if exc is None:
        return '重複了某個鍵' if is_zh else 'repeats a key'
    if exc.through_alias or exc.problem_mark is None:
        return (f'重複了鍵 `{exc.key}`（以 alias 寫成，沒有可靠的行號）' if is_zh
                else f'repeats the key `{exc.key}` (written through an alias, '
                     f'so there is no reliable line)')
    line = exc.problem_mark.line + 1
    return (f'第 {line} 行重複了鍵 `{exc.key}`（第一次出現在第 {exc.first_line} 行）'
            if is_zh else
            f'repeats the key `{exc.key}` at line {line} (first defined at '
            f'line {exc.first_line})')


__all__ = [
    '_duplicate_key_in',
    '_duplicate_key_where',
]
