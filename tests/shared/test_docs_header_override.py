"""docs/overrides/partials/header.html is Material's own header plus one block.

A theme upgrade that changes Material's header would otherwise be hidden by the
old copy: no error, just a header that misses what the upgrade brought.
"""
import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
OVERRIDE = REPO / "docs" / "overrides" / "partials" / "header.html"
ADDED = re.compile(r" *\{#- >>> added:.*?<<< added -#\}\n", re.S)
COMMENT = re.compile(r"\A\{#-.*?-#\}\n", re.S)


def _material_header() -> str:
    spec = importlib.util.find_spec("material")
    if spec is None or spec.origin is None:
        pytest.skip("mkdocs-material is not installed (requirements/sets/docs.txt)")
    return (Path(spec.origin).parent / "templates" / "partials" / "header.html").read_text(encoding="utf-8")


def test_the_rest_of_the_header_is_materials():
    ours = OVERRIDE.read_text(encoding="utf-8")
    assert len(ADDED.findall(ours)) == 1
    assert COMMENT.sub("", ADDED.sub("", ours)) == COMMENT.sub("", _material_header())
