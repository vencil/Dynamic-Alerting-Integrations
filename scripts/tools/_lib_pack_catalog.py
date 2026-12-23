#!/usr/bin/env python3
"""_lib_pack_catalog.py — The rule-pack catalog (rule-packs/pack-catalog.yaml), read and checked.

The catalog is the one place each shipped rule pack's human face is written:
its display label, category, short exporter name, whether it is required or
on by default for a new tenant, which packs it suggests alongside, the prefix
its alert names carry and the Prometheus job names its exporter is recognised
by. The generators (platform-data.json, the rule-pack stats and inventory
tables, the alert reference, the generated RULE_PACKS module and its job-name
map), the exporter-presence alert generator and ``da-tools init`` read it
through :func:`load_pack_catalog`; none of them keeps a table of its own.

What this module checks is the catalog on its own: every field typed, every
``category`` a declared category, every ``suggests`` entry a catalog pack,
no job name claimed by two packs.
Which packs the catalog must hold (the shipped pack files, the registry's
packs, the platform packs required) is checked by
``scripts/tools/lint/check_threshold_registry.py --ci``, which has the repo
tree to compare against.

Every refusal is a ``ValueError`` naming the file and the entry: a catalog that
does not hold is never answered with a partial one.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

CATALOG_NAME = "pack-catalog.yaml"
#: What the da-tools image ships beside this module (scripts/tools/lint/
#: _shipped_set.py reads it): `da-tools init` lists the packs from it.
SHIPS_WITH = ("rule-packs/pack-catalog.yaml",)
_CATALOG_IN_REPO = ("rule-packs", CATALOG_NAME)

_LANGS = ("en", "zh")
_PACK_REQUIRED = ("label", "category", "exporter_short")
_PACK_OPTIONAL = ("exporter_docs", "required", "default_on", "suggests", "suggest_reason",
                  "alert_prefix", "job_names")
#: A job name or keyword: lowercase, as blind_spot_discovery compares the
#: lowercased job (whole, then split on ``-_. /``).
_JOB_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
#: The exporter whose packs carry no ``exporter_docs``: the platform's own.
_OWN_EXPORTER = "threshold-exporter"
_ALERT_PREFIX_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")


def catalog_path() -> str:
    """The catalog in THIS layout: beside this module (the image), else
    ``rule-packs/`` of the tree this module sits in. Raises
    FileNotFoundError naming both places when neither has it."""
    flat = os.path.join(_THIS_DIR, CATALOG_NAME)
    if os.path.isfile(flat):
        return flat
    from _lib_compat import find_project_root  # noqa: PLC0415

    root = find_project_root(_THIS_DIR)
    in_repo = os.path.join(str(root), *_CATALOG_IN_REPO) if root is not None else None
    if in_repo is not None and os.path.isfile(in_repo):
        return in_repo
    raise FileNotFoundError(
        f"the rule-pack catalog is neither {flat} nor "
        f"{in_repo or 'in a repo tree (this module is under no scripts/tools/)'}")


def _bilingual(where: str, value: Any) -> dict:
    if (not isinstance(value, dict) or set(value) != set(_LANGS)
            or not all(isinstance(value[k], str) and value[k] for k in _LANGS)):
        raise ValueError(f"{where} must be a mapping of exactly {list(_LANGS)} "
                         "to non-empty strings")
    return {k: value[k] for k in _LANGS}


def parse_pack_catalog(doc: Any, source: str = CATALOG_NAME) -> dict:
    """The catalog *doc* (as YAML loads it) checked and normalised:
    ``{"categories": {id: {en, zh}}, "packs": {pack: {label, category,
    exporter_short, exporter_docs, required, default_on, suggests, suggest_reason,
    alert_prefix, job_names}}}``, packs in file order, ``required`` /
    ``default_on`` filled in as False, ``suggests`` / ``job_names`` as [] and
    ``suggest_reason`` / ``alert_prefix`` as None where not written.
    Raises ValueError on anything else."""
    if not isinstance(doc, dict) or set(doc) != {"categories", "packs"}:
        raise ValueError(f"{source}: the top level must be exactly "
                         "`categories:` and `packs:`")
    cats_in, packs_in = doc["categories"], doc["packs"]
    if not isinstance(cats_in, dict) or not cats_in:
        raise ValueError(f"{source}: `categories:` must be a non-empty mapping")
    if not isinstance(packs_in, dict) or not packs_in:
        raise ValueError(f"{source}: `packs:` must be a non-empty mapping")
    categories = {str(c): _bilingual(f"{source}: categories.{c}", v)
                  for c, v in cats_in.items()}
    packs: dict[str, dict] = {}
    for name, entry in packs_in.items():
        where = f"{source}: packs.{name}"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} must be a mapping")
        unknown = set(entry) - set(_PACK_REQUIRED) - set(_PACK_OPTIONAL)
        missing = [f for f in _PACK_REQUIRED if f not in entry]
        if unknown or missing:
            raise ValueError(f"{where}: unknown fields {sorted(map(repr, unknown))}, "
                             f"missing fields {missing}")
        for f in _PACK_REQUIRED:
            if not isinstance(entry[f], str) or not entry[f]:
                raise ValueError(f"{where}.{f} must be a non-empty string")
        docs = entry.get("exporter_docs", {})
        if (not isinstance(docs, dict) or ("exporter_docs" in entry and not docs)
                or not all(isinstance(k, str) and k and isinstance(v, str)
                           and v.startswith("https://") for k, v in docs.items())):
            raise ValueError(f"{where}.exporter_docs must be a non-empty mapping of "
                             "exporter name to https:// address")
        if bool(docs) == (entry["exporter_short"] == _OWN_EXPORTER):
            raise ValueError(f"{where}: `exporter_docs` is written on every pack but "
                             f"those of {_OWN_EXPORTER}")
        if entry["category"] not in categories:
            raise ValueError(f"{where}.category {entry['category']!r} is not "
                             f"one of the categories {sorted(categories)}")
        for f in ("required", "default_on"):
            if not isinstance(entry.get(f, False), bool):
                raise ValueError(f"{where}.{f} must be true or false")
        suggests = entry.get("suggests", [])
        if (not isinstance(suggests, list)
                or not all(isinstance(s, str) for s in suggests)
                or len(set(suggests)) != len(suggests)):
            raise ValueError(f"{where}.suggests must be a list of distinct pack names")
        if ("suggest_reason" in entry) != bool(suggests):
            raise ValueError(f"{where}: `suggests` and `suggest_reason` "
                             "are written together or not at all")
        prefix = entry.get("alert_prefix")
        if prefix is not None and (not isinstance(prefix, str)
                                   or not _ALERT_PREFIX_RE.match(prefix)):
            raise ValueError(f"{where}.alert_prefix must be a CamelCase word "
                             "(an alert name's start, e.g. MariaDB)")
        job_names = entry.get("job_names", [])
        if (not isinstance(job_names, list) or ("job_names" in entry and not job_names)
                or not all(isinstance(j, str) and _JOB_NAME_RE.match(j) for j in job_names)
                or len(set(job_names)) != len(job_names)):
            raise ValueError(f"{where}.job_names must be a non-empty list of distinct "
                             "lowercase job names ([a-z0-9][a-z0-9_.-]*)")
        packs[str(name)] = {
            "label": entry["label"],
            "category": entry["category"],
            "exporter_short": entry["exporter_short"],
            "exporter_docs": dict(docs),
            "required": entry.get("required", False),
            "default_on": entry.get("default_on", False),
            "suggests": list(suggests),
            "suggest_reason": (_bilingual(f"{where}.suggest_reason", entry["suggest_reason"])
                               if suggests else None),
            "alert_prefix": prefix,
            "job_names": list(job_names),
        }
    for name, entry in packs.items():
        unknown = [s for s in entry["suggests"] if s not in packs or s == name]
        if unknown:
            raise ValueError(f"{source}: packs.{name}.suggests names {unknown}, "
                             "which are not other packs of the catalog")
        if entry["required"] and entry["default_on"]:
            raise ValueError(f"{source}: packs.{name} is required, so it is "
                             "not also default_on (a required pack is always on)")
    owner: dict[str, str] = {}
    for name, entry in packs.items():
        for job in entry["job_names"]:
            if job in owner:
                raise ValueError(f"{source}: the job name {job!r} is in "
                                 f"packs.{owner[job]}.job_names and packs.{name}.job_names "
                                 "— a job name maps to one exporter kind")
            owner[job] = name
    return {"categories": categories, "packs": packs}


def job_kind_map(catalog: dict) -> dict[str, str]:
    """Job name or keyword -> the pack (exporter kind) it names, from
    *catalog* (as :func:`parse_pack_catalog` returns it): in pack order, each
    pack's ``job_names`` in the order written. blind_spot_discovery matches a
    job against it whole first, then segment by segment in this order."""
    return {job: name for name, entry in catalog["packs"].items()
            for job in entry["job_names"]}


def read_pack_catalog(path: str) -> Any:
    """The catalog file at *path* as YAML loads it, unchecked (strictly: a
    key written twice is refused) — for a caller that judges its shape too."""
    from _lib_io import strict_safe_load  # noqa: PLC0415

    with open(path, encoding="utf-8") as fh:
        return strict_safe_load(fh)


def load_pack_catalog(path: Optional[str] = None) -> dict:
    """The catalog at *path* (default: :func:`catalog_path`), as
    :func:`parse_pack_catalog` returns it. Raises FileNotFoundError when there
    is none and ValueError when it does not hold."""
    p = path or catalog_path()
    return parse_pack_catalog(read_pack_catalog(p), source=p)
