"""Every Chinese nav label in mkdocs.yml has an English translation (#5234).

mkdocs-static-i18n leaves a label without a ``nav_translations`` entry as it
is, without a warning, so the English site's sidebar shows Chinese. An entry
whose label is gone from the nav is equally silent.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

MKDOCS_YML = Path(__file__).resolve().parents[2] / "mkdocs.yml"
_CJK = re.compile(r"[\u4e00-\u9fff]")


class _Loader(yaml.SafeLoader):
    """SafeLoader that reads mkdocs.yml's own tags as null."""


_Loader.add_multi_constructor("tag:yaml.org,2002:python/", lambda _l, _s, _n: None)
_Loader.add_multi_constructor("!", lambda _l, _s, _n: None)


def _labels(nav) -> set[str]:
    out: set[str] = set()
    stack = [nav]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            out.update(item)
            stack.extend(item.values())
    return out


def _config() -> tuple[set[str], dict[str, str]]:
    config = yaml.load(MKDOCS_YML.read_text(encoding="utf-8"), Loader=_Loader)
    i18n = next(p["i18n"] for p in config["plugins"]
                if isinstance(p, dict) and "i18n" in p)
    english = next(x for x in i18n["languages"] if x["locale"] == "en")
    return _labels(config["nav"]), english["nav_translations"]


def test_every_chinese_nav_label_has_an_english_translation():
    labels, translations = _config()
    chinese = {label for label in labels if _CJK.search(label)}
    assert chinese, "no Chinese label found in nav: the walk reads nothing"
    missing = sorted(chinese - set(translations))
    assert not missing, (
        "add these to the en nav_translations in mkdocs.yml, or the English "
        f"sidebar shows them in Chinese: {missing}")


def test_no_english_translation_is_left_without_a_label():
    labels, translations = _config()
    stale = sorted(set(translations) - labels)
    assert not stale, f"no nav label uses these nav_translations entries: {stale}"
