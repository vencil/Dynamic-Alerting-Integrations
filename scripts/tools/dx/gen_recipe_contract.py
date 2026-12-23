#!/usr/bin/env python3
"""
gen_recipe_contract.py — Generate the recipe copies from the one contract.

The custom-alert recipe contract (enums, patterns, bands, lifecycle, SLO
windows and multipliers) is written ONCE, in
components/threshold-exporter/app/pkg/config/recipe_contract.json (#3229).
The exporter reads it through go:embed and tenant-api through pkg/config;
every other copy is GENERATED from it:

  - Schema : the enum / pattern / default / bounds members of
             docs/schemas/tenant-config.schema.json customAlertInstance,
             its `required` and its whole `allOf` (each recipe's required /
             forbidden fields, fixed op and window enum, `==` only on the
             eq recipes, group_by, instances, measure and min_base only where
             a recipe takes them); the rest of each
             property is hand-written and kept. Also the `pattern` of its
             thresholdScalar: a threshold number or a disable word, then an
             optional `:severity` (#3457)
  - Portal : tools/portal/src/interactive/tools/_common/data/recipe-enums.json
             and recipe-status.json (imported by recipe-builder)
  - Python : the block between the GENERATED markers in
             scripts/tools/_lib_constants.py (the pattern of a threshold
             number, the characters trimmed around one, edit_number: the
             spellings of a number `da-guard write` takes, #3866, and the
             pattern of a recipe window, which the recipe preview parses)
  - Policy : the compiled pack's forecast `max_range_duration` (the longest
             lookback a compiled forecast reads) in
             .github/custom-rule-policy.yaml — the one line that carries
             `# forecast lookback` (#4099: that file is the lint's built-in
             policy, and the docs include it, so it is the only copy)
  - Recipes: the `status:` and `instances:` lines (the recipe's instance
             semantics, #4276) and the whole `params:` block of
             rule-packs/recipes/*.yaml: one line per param of the recipe, in
             the contract's order, with its `required:` / `default:` /
             `enum:` and its `desc:` — the recipe's param_desc for that
             param, else the field's desc, else none. Param descriptions are
             written only in the contract. The rest of the yaml (summary,
             example, caveat) is hand-written and kept

The grammar of a threshold number is the contract's patterns.thresholdNumber.
The rest of a threshold value's grammar is not the recipe contract's: the
severity pair, the characters trimmed around each half and the disable words
(with the characters Go lower-cases into each of their letters) are read from
the header of tests/shared/threshold_value_matrix.json, which Go writes from
the exporter's own readers. The portal and the Python constants get the
severities and the trim set; the schema's thresholdScalar pattern is composed
from all of it.

Usage:
  gen_recipe_contract.py [--root DIR] [--check | --update]

Options:
  --root DIR  Repository root the generated files live under (default: the
              repository this script is in)
  --check     Exit 1 if any generated file is stale (for CI)
  --update    Rewrite the stale generated files

Exit codes: 0 in sync (or updated), 1 stale under --check, 2 the contract or
a target cannot be read or is malformed.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
import _lib_compat  # noqa: E402,F401  (import-time side effect; see _lib_compat)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
# #3981: sync_schema's reader and writer of generated targets — the output
# entries from `_lib_output`, which does not load `_lib_constants` (a target).
from sync_schema import (  # noqa: E402
    RegistryError, as_lf, locate, members, read_target, write_targets)

CONTRACT_REL = "components/threshold-exporter/app/pkg/config/recipe_contract.json"
SEVERITY_REL = "tests/shared/threshold_value_matrix.json"
SCHEMA_REL = "docs/schemas/tenant-config.schema.json"
PORTAL_ENUMS_REL = "tools/portal/src/interactive/tools/_common/data/recipe-enums.json"
PORTAL_STATUS_REL = "tools/portal/src/interactive/tools/_common/data/recipe-status.json"
CONSTANTS_REL = "scripts/tools/_lib_constants.py"
RECIPES_DIR_REL = "rule-packs/recipes"
POLICY_REL = ".github/custom-rule-policy.yaml"
#: The targets written whole: a missing one is generated, not an error.
WHOLE_FILE_TARGETS = frozenset({PORTAL_ENUMS_REL, PORTAL_STATUS_REL})

PY_BEGIN = "# BEGIN GENERATED recipe contract"
PY_END = "# END GENERATED recipe contract"

_HEADER = (f"GENERATED from {CONTRACT_REL} by scripts/tools/dx/gen_recipe_contract.py "
           "--update — DO NOT EDIT.")

_INSTANCE = ["definitions", "customAlertInstance"]
_PROPS = _INSTANCE + ["properties"]


class ContractError(RegistryError):
    """The contract or a target is malformed; the message names what and where."""


def _repo_root():
    """This tree's root, never an enclosing project's (#2852)."""
    return require_project_root(_THIS_DIR)


#: The members of the threshold value matrix's header this generator reads.
GRAMMAR_MEMBERS = ("severities", "trim_code_points", "disable_words", "disable_letters")


def load(root):
    """``(contract, grammar)`` read from *root*: the recipe contract, and the
    header of the threshold value matrix (GRAMMAR_MEMBERS)."""
    try:
        contract = json.loads((Path(root) / CONTRACT_REL).read_text(encoding="utf-8"))
        matrix = json.loads((Path(root) / SEVERITY_REL).read_text(encoding="utf-8"))
        grammar = {name: matrix[name] for name in GRAMMAR_MEMBERS}
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError) as e:
        raise ContractError(f"cannot read the contract: {e}") from e
    _check_grammar(grammar)
    return contract, grammar


def _check_grammar(g):
    """Raise ContractError unless *g* is the shape the patterns are built from."""
    def ascii_lower(word):
        return isinstance(word, str) and word != "" and word.isascii() and word.isalpha() and word.islower()

    def code_points(v):
        return (isinstance(v, list) and v != []
                and all(isinstance(cp, int) and not isinstance(cp, bool) and 0 <= cp <= 0x10FFFF for cp in v))

    for name in ("severities", "disable_words"):
        if not isinstance(g[name], list) or not g[name] or not all(ascii_lower(w) for w in g[name]):
            raise ContractError(f"{SEVERITY_REL}: {name} must be a non-empty list of lower-case ASCII words")
    if not code_points(g["trim_code_points"]):
        raise ContractError(f"{SEVERITY_REL}: trim_code_points must be a non-empty list of code points")
    letters = g["disable_letters"]
    wanted = {ch for w in g["disable_words"] for ch in w}
    if not isinstance(letters, dict) or set(letters) != wanted or not all(
            code_points(v) and ord(ch) in v for ch, v in letters.items()):
        raise ContractError(f"{SEVERITY_REL}: disable_letters must give, for each letter of disable_words "
                            "and no other, the code points that lower-case into it")


def _inner(pattern):
    """An anchored pattern without its anchors (to embed in an alternation)."""
    if not (pattern.startswith("^") and pattern.endswith("$")):
        raise ContractError(f"pattern {pattern!r} is not anchored")
    return pattern[1:-1]


def op_enum(c, recipe):
    """The ops *recipe* accepts: `==` only on the eq recipes."""
    return [op for op in c["op"]["enum"] if op != "==" or recipe in c["op"]["eq_recipes"]]


# ---------------------------------------------------------------- schema

def schema_members(c):
    """``[(property path under customAlertInstance.properties, member, value)]``."""
    p = c["patterns"]
    slo = c["slo_burn_rate"]
    objective_pattern = f"^({_inner(p['decimal'])}|{slo['objective']['disable']})$"
    return [
        (["recipe"], "enum", [r["name"] for r in c["recipes"]]),
        (["name"], "pattern", p["name"]),
        (["metric"], "pattern", p["metric"]),
        (["denominator_metric"], "pattern", p["metric"]),
        (["capacity_metric"], "pattern", p["metric"]),
        (["objective"], "pattern", objective_pattern),
        (["slo_period"], "enum", slo["slo_period"]["enum"]),
        (["slo_period"], "default", slo["slo_period"]["default"]),
        (["min_events"], "minimum", slo["min_events"]["minimum"]),
        (["min_events"], "maximum", slo["min_events"]["maximum"]),
        (["min_events"], "default", slo["min_events"]["default"]),
        (["horizon"], "enum", c["horizon"]["enum"]),
        (["op"], "enum", c["op"]["enum"]),
        (["op"], "default", c["op"]["default"]),
        (["window"], "pattern", p["window"]),
        (["reduce"], "enum", c["reduce"]["enum"]),
        (["reduce"], "default", c["reduce"]["default"]),
        (["instances"], "enum", c["instances"]["enum"]),
        (["measure"], "enum", c["measure"]["enum"]),
        (["measure"], "default", c["measure"]["default"]),
        (["min_base"], "pattern", p["minBase"]),
        (["quantile"], "pattern", p["decimal"]),
        (["selectors", "propertyNames"], "pattern", p["label"]),
        (["selectors_re", "propertyNames"], "pattern", p["label"]),
        (["mode"], "enum", c["mode"]["enum"]),
        (["mode"], "default", c["mode"]["default"]),
        (["for"], "enum", c["for"]["enum"]),
        (["for"], "default", c["for"]["default"]),
        (["group_by", "items"], "enum", c["group_by"]["enum"]),
        (["group_by"], "examples", [c["group_by"]["enum"]]),
    ]


# ------------------------------------------------- threshold value grammar

_THRESHOLD_SCALAR = ["definitions", "thresholdScalar"]
#: The characters that mean something inside a character class in one of the
#: three regex dialects the pattern is read by (Go RE2, ECMAScript, Python).
_CLASS_SPECIAL = frozenset(map(ord, "\\]^-["))


def _char_class(code_points):
    """A character class of exactly *code_points*; three or more consecutive
    ones as a range."""
    cps = sorted(set(code_points))
    if _CLASS_SPECIAL.intersection(cps):
        raise ContractError(f"{SEVERITY_REL}: a code point of {cps} needs escaping in a character class")
    out, i = [], 0
    while i < len(cps):
        j = i
        while j + 1 < len(cps) and cps[j + 1] == cps[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{chr(cps[i])}-{chr(cps[j])}")
        else:
            out.extend(chr(cp) for cp in cps[i:j + 1])
        i = j + 1
    return "[" + "".join(out) + "]"


def threshold_scalar_pattern(c, g):
    """The pattern of a threshold value as the exporter's
    splitThresholdSeverity and its row resolvers read it: trimmed, a
    threshold number (the contract's patterns.thresholdNumber) or a disable
    word, then optionally `:` and a severity, each half trimmed. Neither
    alternative holds a `:`, so the one `:` it allows is the last one — the
    one the exporter splits at.

    A disable word is matched the way Go lower-cases it (`DİSABLE`), a
    severity in ASCII letters of either case. What a pattern cannot say stays
    the exporter's: a number of the grammar must also be finite (`1e999` is
    not served), and a threshold ROW reads `disable:<severity>` as a value it
    cannot read where a custom alert reads it as its opt-out."""
    ws = _char_class(g["trim_code_points"]) + "*"
    disable = "|".join("".join(_char_class(g["disable_letters"][ch]) for ch in word)
                       for word in g["disable_words"])
    severity = "|".join("".join(f"[{ch.upper()}{ch}]" for ch in word) for word in g["severities"])
    number = _inner(c["patterns"]["thresholdNumber"])
    return f"^{ws}(?:{number}|{disable}){ws}(?::{ws}(?:{severity}){ws})?$"


# "No group_by" means none listed: an empty list is accepted, as Go
# (len(spec.GroupBy) > 0) accepts it.
_NO_GROUP_BY = {"maxItems": 0}


def _recipe_is(names):
    cond = {"const": names[0]} if len(names) == 1 else {"enum": names}
    return {"properties": {"recipe": cond}, "required": ["recipe"]}


def _for_shorter_than_window(c, r):
    """A recipe with a window enum reads the value window ago: Go refuses a
    `for` as long as the window. Both are enums, so each window gets the
    `for` values it refuses. The default `for` (absent) must be shorter than
    every window, or an absent `for` would pass here and fail in Go."""
    windows = r.get("window_enum") or []
    if not windows:
        return []
    default = _seconds(c["for"]["default"])
    if any(default >= _seconds(w) for w in windows):
        raise SystemExit(f"recipe {r['name']}: the default for {c['for']['default']} is not shorter than "
                         f"every window of its window_enum {windows}")
    rules = []
    for w in windows:
        too_long = [f for f in c["for"]["enum"] if _seconds(f) >= _seconds(w)]
        if too_long:
            cond = _recipe_is([r["name"]])
            cond["properties"]["window"] = {"const": w}
            cond["required"] = ["recipe", "window"]
            rules.append({"if": cond, "then": {"properties": {"for": {"not": {"enum": too_long}}}}})
    return rules


def schema_all_of(c):
    """customAlertInstance.allOf: the per-recipe declaration rules, the same
    ones checkRecipeFields applies in Go."""
    out = []
    for r in c["recipes"]:
        then = {"required": r["required"]}
        forbidden = sorted(r.get("forbidden") or {})
        if forbidden:
            then["not"] = {"anyOf": [{"required": [f]} for f in forbidden]}
        if r.get("fixed_op"):
            then["properties"] = {"op": {"const": r["fixed_op"]}}
        if r.get("window_enum"):
            then.setdefault("properties", {})["window"] = {"enum": r["window_enum"]}
        # refused_metric_suffixes: a counter's or a histogram's name, which
        # Go refuses on the recipes that read a gauge's value.
        suffixes = r.get("refused_metric_suffixes") or []
        if suffixes:
            ending = {"not": {"pattern": "(" + "|".join(re.escape(x) for x in suffixes) + ")$"}}
            for field in ("metric", "denominator_metric"):
                if field == "metric" or field in r["params"]:
                    then.setdefault("properties", {})[field] = ending
        out.append({"if": _recipe_is([r["name"]]), "then": then})
        out.extend(_for_shorter_than_window(c, r))
    out.append({
        "if": {"properties": {"op": {"const": "=="}}, "required": ["op"]},
        "then": {"properties": {"recipe": {"enum": c["op"]["eq_recipes"]},
                                "group_by": _NO_GROUP_BY,
                                # `==` compares the raw value: the instant read only.
                                "reduce": {"const": c["reduce"]["default"]}}},
    })
    no_group_by = [r["name"] for r in c["recipes"] if not r["group_by"]]
    if no_group_by:
        out.append({"if": _recipe_is(no_group_by), "then": {"properties": {"group_by": _NO_GROUP_BY}}})
    # instances is a choice only where the recipe lists it as a param; Go
    # refuses it elsewhere rather than ignoring it.
    # measure and min_base likewise (the change recipe's own choices).
    for field in ("instances", "measure", "min_base"):
        without = [r["name"] for r in c["recipes"] if field not in r["params"]]
        if without:
            out.append({"if": _recipe_is(without), "then": {"not": {"required": [field]}}})
    # min_base is a floor on the value a percent divides by: Go refuses it
    # with measure delta (the default).
    percent_recipes = [r["name"] for r in c["recipes"] if "min_base" in r["params"]]
    if percent_recipes:
        cond = _recipe_is(percent_recipes)
        cond["properties"]["measure"] = {"not": {"const": "percent"}}
        out.append({"if": cond, "then": {"not": {"required": ["min_base"]}}})
    out[0] = {"$comment": f"GENERATED from {CONTRACT_REL} by scripts/tools/dx/gen_recipe_contract.py "
                          "--update — DO NOT EDIT. The per-recipe declaration rules, the same ones "
                          "custom_alert.go checkRecipeFields applies.", **out[0]}
    return out


def render_schema(text, c, g):
    """*text* with the contract's members of customAlertInstance and the
    pattern of thresholdScalar set."""
    props = [m[0] for m in members(text, locate(text, _PROPS))]
    fields = [f["name"] for f in c["fields"]]
    if sorted(props) != sorted(fields):
        raise ContractError(
            f"{SCHEMA_REL} customAlertInstance properties {sorted(set(props) ^ set(fields))} "
            f"are not both in the schema and in the contract's fields")
    for path, name, value in schema_members(c):
        text = _set_compact(text, _PROPS + path, name, value)
    text = _set_compact(text, _INSTANCE, "required", c["base_required"])
    # ASCII-escaped: the pattern holds U+00A0, U+2028 and other characters an
    # editor shows as nothing.
    text = _set_compact(text, _THRESHOLD_SCALAR, "pattern", threshold_scalar_pattern(c, g), ascii_only=True)
    return _set_pretty(text, _INSTANCE, "allOf", schema_all_of(c))


def _set_pretty(text, obj_path, name, items):
    """Like _set_compact for a list, but one item per line under the member."""
    for key, kstart, vstart, vend in members(text, locate(text, obj_path)):
        if key == name:
            indent = text[text.rindex("\n", 0, kstart) + 1:kstart]
            lines = ",\n".join(f"{indent}  {json.dumps(i, ensure_ascii=False)}" for i in items)
            return text[:vstart] + "[\n" + lines + "\n" + indent + "]" + text[vend:]
    raise ContractError(f"{SCHEMA_REL}: {'.'.join(obj_path)} has no {name!r} member to set")


def _set_compact(text, obj_path, name, value, ascii_only=False):
    """*text* with the existing member *name* of the object at *obj_path* set
    to *value*, written on one line the way the schema writes its enums. The
    member must already be there: where a new one goes is a hand-written
    choice, so a missing one is an error, not an insertion."""
    for key, _kstart, vstart, vend in members(text, locate(text, obj_path)):
        if key == name:
            return text[:vstart] + json.dumps(value, ensure_ascii=ascii_only) + text[vend:]
    raise ContractError(f"{SCHEMA_REL}: {'.'.join(obj_path)} has no {name!r} member to set")


# ---------------------------------------------------------------- portal

def _dump(doc):
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def render_portal_enums(c, g):
    slo = c["slo_burn_rate"]
    severities = g["severities"]
    return _dump({
        "_generated": (_HEADER + " severity / severityDefault / thresholdTrim / thresholdDisable come from "
                       + SEVERITY_REL + "."),
        "recipe": [r["name"] for r in c["recipes"]],
        "op": c["op"]["enum"],
        "opDefault": c["op"]["default"],
        "eqRecipes": c["op"]["eq_recipes"],
        "reduce": c["reduce"]["enum"],
        "reduceDefault": c["reduce"]["default"],
        "instances": c["instances"]["enum"],
        "horizon": c["horizon"]["enum"],
        "for": c["for"]["enum"],
        "forDefault": c["for"]["default"],
        "mode": c["mode"]["enum"],
        "modeDefault": c["mode"]["default"],
        "severity": severities,
        "severityDefault": severities[0],
        "thresholdTrim": g["trim_code_points"],
        # The words that switch a threshold key off, and for each of their
        # letters the code points Go's strings.ToLower maps to it (#3865):
        # JavaScript's toLowerCase is another mapping (`DİSABLE`).
        "thresholdDisable": {"words": g["disable_words"], "letters": g["disable_letters"]},
        "groupBy": c["group_by"]["enum"],
        "quantileDefault": c["quantile"]["default"],
        "quantileRange": [c["quantile"]["exclusive_minimum"], c["quantile"]["exclusive_maximum"]],
        "forecastCurrentBand": c["forecast"]["current_band"],
        "forecastRatioFloorMin": c["forecast"]["ratio_floor_exclusive_minimum"],
        "fields": [f["name"] for f in c["fields"]],
        "baseRequired": c["base_required"],
        "recipeSpecs": {r["name"]: {"params": r["params"], "required": r["required"],
                                    "groupBy": r["group_by"], "fixedOp": r.get("fixed_op", ""),
                                    "instancesDefault": r["instances"]["default"],
                                    "refusedMetricSuffixes": r.get("refused_metric_suffixes", [])}
                        for r in c["recipes"]},
        # The windows a recipe with a window_enum takes (change), per recipe.
        "windowEnum": {r["name"]: r["window_enum"] for r in c["recipes"] if r.get("window_enum")},
        "measure": c["measure"]["enum"],
        "measureDefault": c["measure"]["default"],
        "sloPeriod": slo["slo_period"]["enum"],
        "sloPeriodDefault": slo["slo_period"]["default"],
        "reservedLabels": c["reserved_labels"],
        "patterns": c["patterns"],
    })


def render_portal_status(c):
    return _dump({
        "_generated": _HEADER,
        "statuses": {r["name"]: r["status"] for r in sorted(c["recipes"], key=lambda r: r["name"])},
    })


# ---------------------------------------------------------------- Python

_SINGLE_UNIT = re.compile(r"^([0-9]+)([hms])$")
_UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1}


def _seconds(d):
    """*d* (one unit: h, m or s — the compiler's durationSeconds) in seconds."""
    m = _SINGLE_UNIT.match(str(d))
    if not m:
        raise ContractError(f"cannot convert duration {d!r} to integer seconds")
    return int(m.group(1)) * _UNIT_SECONDS[m.group(2)]


def _duration(seconds):
    for unit in ("h", "m"):
        if seconds % _UNIT_SECONDS[unit] == 0:
            return f"{seconds // _UNIT_SECONDS[unit]}{unit}"
    return f"{seconds}s"


def forecast_max_lookback(c):
    """The longest range a compiled forecast reads: the compiler's
    forecastLookbackSeconds (max(lookback_factor·horizon, lookback_floor))
    at the largest horizon of the enum."""
    f = c["forecast"]
    factor = f["lookback_factor"]
    if not isinstance(factor, int) or isinstance(factor, bool) or factor < 1:
        raise ContractError(f"forecast lookback_factor {factor!r} must be an integer of at least 1")
    longest = max(_seconds(h) for h in c["horizon"]["enum"])
    return _duration(max(factor * longest, _seconds(f["lookback_floor"])))


def _py_str(s, escape=False):
    """*s* as a Python string literal on one line, in ASCII. With *escape* a
    non-ASCII character is written as its \\u escape (the window pattern's
    `µs`), which Python reads back as the same character."""
    if not s.isprintable() or not (escape or s.isascii()):
        raise ContractError(f"cannot write {s!r} as a one-line ASCII literal")
    return json.dumps(s, ensure_ascii=True)


def render_constants(c, g):
    return "\n".join([
        f"{PY_BEGIN} — scripts/tools/dx/gen_recipe_contract.py --update writes this",
        f"# block from {CONTRACT_REL}. DO NOT EDIT.",
        f'THRESHOLD_NUMBER_PATTERN: Final[str] = {_py_str(c["patterns"]["thresholdNumber"])}',
        "THRESHOLD_TRIM_CODE_POINTS: Final[frozenset[int]] = frozenset(("
        + ", ".join(f"0x{cp:X}" for cp in sorted(set(g["trim_code_points"]))) + "))",
        f'EDIT_INT_PATTERN: Final[str] = {_py_str(c["edit_number"]["int"])}',
        f'EDIT_FLOAT_PATTERN: Final[str] = {_py_str(c["edit_number"]["float"])}',
        f'EDIT_INT_MAX_LENGTH: Final[int] = {int(c["edit_number"]["int_max_length"])}',
        f'RECIPE_WINDOW_PATTERN: Final[str] = {_py_str(c["patterns"]["window"], escape=True)}',
        PY_END,
    ]) + "\n"


# The compiled pack's max_range_duration, on the one line that carries this
# comment (the policy file and the governance doc's copy of it).
_LOOKBACK_LINE = re.compile(r"^([ \t]*max_range_duration: )\S+([ \t]+# forecast lookback.*)$", re.M)


def render_max_lookback(text, c, rel):
    if len(_LOOKBACK_LINE.findall(text)) != 1:
        raise ContractError(f"{rel}: expected exactly one `max_range_duration: … # forecast lookback` line")
    return _LOOKBACK_LINE.sub(lambda m: m.group(1) + forecast_max_lookback(c) + m.group(2), text, count=1)


def splice_python(text, block, rel=CONSTANTS_REL):
    """*text* with the GENERATED block replaced by *block*."""
    if text.count(PY_BEGIN) != 1 or text.count(PY_END) != 1:
        raise ContractError(f"{rel}: expected one {PY_BEGIN!r} and one {PY_END!r} line")
    start = text.index(PY_BEGIN)
    end = text.index("\n", text.index(PY_END)) + 1
    return text[:start] + block + text[end:]


# ---------------------------------------------------------------- recipes

_STATUS_LINE = re.compile(r"^status:.*$", re.M)
#: The ``params:`` block: its header line and every line under it that is
#: indented (a param, or a continuation of one written over several lines),
#: plus a blank line or a column-0 comment that more of the block follows:
#: YAML lets a comment sit at column 0 inside the mapping, and ending the
#: block there would leave the params after it beside the regenerated ones.
_PARAMS_BLOCK = re.compile(
    r"^params:[ \t]*\n(?:[ \t]+.*\n|(?:[ \t]*|#.*)\n(?=(?:[ \t]*\n|#.*\n)*[ \t]+\S))*", re.M)


def _yaml_flow(v):
    return json.dumps(v, ensure_ascii=False)


def param_spec(c, recipe, param):
    """``(enum or None, default or None)`` the contract gives *param* of *recipe*.
    ``instances`` defaults to the semantic of the recipe's default mode."""
    slo = c["slo_burn_rate"]
    entry = next(r for r in c["recipes"] if r["name"] == recipe)
    if param == "instances":
        return c["instances"]["enum"], entry["instances"]["default"]
    return {
        "op": (op_enum(c, recipe), c["op"]["default"]),
        "window": (entry.get("window_enum"), None),
        "measure": (c["measure"]["enum"], c["measure"]["default"]),
        "mode": (c["mode"]["enum"], c["mode"]["default"]),
        "for": (c["for"]["enum"], c["for"]["default"]),
        "reduce": (c["reduce"]["enum"], c["reduce"]["default"]),
        "horizon": (c["horizon"]["enum"], None),
        "quantile": (None, c["quantile"]["default"]),
        "slo_period": (slo["slo_period"]["enum"], slo["slo_period"]["default"]),
        "min_events": (None, slo["min_events"]["default"]),
    }.get(param, (None, None))


def param_desc(c, recipe, param):
    """The one-line description of *param* in *recipe* (a contract recipe
    entry): its own ``param_desc``, else the field's ``desc``, else None."""
    own = recipe.get("param_desc") or {}
    if param in own:
        return own[param]
    return next((f.get("desc") for f in c["fields"] if f["name"] == param), None)


def _check_descs(c, recipe):
    """Raise ContractError for a param_desc that names no param of *recipe*,
    or a description that is not one line of text."""
    own = recipe.get("param_desc") or {}
    if not isinstance(own, dict):
        raise ContractError(f"{CONTRACT_REL}: recipe {recipe['name']!r} param_desc must be an object")
    stray = sorted(set(own) - set(recipe["params"]))
    if stray:
        raise ContractError(f"{CONTRACT_REL}: recipe {recipe['name']!r} param_desc names {stray}, "
                            "which are not its params")
    for param in recipe["params"]:
        d = param_desc(c, recipe, param)
        if d is not None and (not isinstance(d, str) or not d.strip() or not d.isprintable()):
            raise ContractError(f"{CONTRACT_REL}: the description of {param!r} in recipe "
                                f"{recipe['name']!r} must be one non-empty line of text")


def render_params(c, recipe):
    """The ``params:`` block of *recipe*'s yaml: one flow mapping per param,
    in the contract's order."""
    required = set(c["base_required"]) | set(recipe["required"])
    width = max(len(p) for p in recipe["params"]) + 1
    lines = ["params:"]
    for param in recipe["params"]:
        members = [f"required: {'true' if param in required else 'false'}"]
        enum, default = param_spec(c, recipe["name"], param)
        if default is not None:
            members.append(f"default: {_yaml_flow(default)}")
        if enum is not None:
            members.append(f"enum: {_yaml_flow(enum)}")
        desc = param_desc(c, recipe, param)
        if desc is not None:
            members.append(f"desc: {_yaml_flow(desc)}")
        lines.append(f"  {(param + ':').ljust(width)} {{{', '.join(members)}}}")
    return "\n".join(lines) + "\n"


_INSTANCES_LINE = re.compile(r"^instances:.*$", re.M)


def _set_instances_line(text, recipe, rel):
    """*text* with its top-level ``instances:`` line (#4276) rendered from the
    recipe's ``instances`` — a bare semantic when the recipe has one mode, a
    flow mapping keyed by mode otherwise — placed right after ``status:``."""
    inst = recipe.get("instances")
    if not isinstance(inst, dict) or "default" not in inst:
        raise ContractError(f"{CONTRACT_REL}: recipe {recipe.get('name')!r} has no instances.default")
    value = inst["default"] if len(inst) == 1 else _yaml_flow(inst)
    # The contract is named once per file, on the status: line above.
    line = (f"instances: {value}   # per_instance_any: fires when ANY instance crosses; "
            "tenant_total: the tenant's aggregate is compared")
    found = _INSTANCES_LINE.findall(text)
    if len(found) > 1:
        raise ContractError(f"{rel}: expected at most one top-level instances: line")
    if found:
        return _INSTANCES_LINE.sub(lambda _m: line, text, count=1)
    m = _STATUS_LINE.search(text)
    return text[:m.end()] + "\n" + line + text[m.end():]


def render_recipe_yaml(text, c, rel):
    name = Path(rel).stem
    recipe = next((r for r in c["recipes"] if r["name"] == name), None)
    if recipe is None:
        raise ContractError(f"{rel}: {name!r} is not a recipe in the contract")
    _check_descs(c, recipe)
    status = (f"status: {recipe['status']}   # lifecycle: {'|'.join(c['lifecycle'])} "
              f"(ADR-105 §8; SSOT = {CONTRACT_REL})")
    if len(_STATUS_LINE.findall(text)) != 1:
        raise ContractError(f"{rel}: expected exactly one top-level status: line")
    text = _STATUS_LINE.sub(lambda _m: status, text, count=1)
    text = _set_instances_line(text, recipe, rel)
    blocks = _PARAMS_BLOCK.findall(text)
    if len(blocks) != 1:
        raise ContractError(f"{rel}: expected exactly one top-level params: block")
    return _PARAMS_BLOCK.sub(lambda _m: render_params(c, recipe), text, count=1)


# ---------------------------------------------------------------- main

def targets(root, c, g):
    """``[(relpath, render(current_text) -> wanted_text)]``."""
    out = [
        (SCHEMA_REL, lambda t: render_schema(t, c, g)),
        (PORTAL_ENUMS_REL, lambda _t: render_portal_enums(c, g)),
        (PORTAL_STATUS_REL, lambda _t: render_portal_status(c)),
        (CONSTANTS_REL, lambda t: splice_python(t, render_constants(c, g), CONSTANTS_REL)),
    ]
    out.append((POLICY_REL, lambda t: render_max_lookback(t, c, POLICY_REL)))
    yamls = sorted((Path(root) / RECIPES_DIR_REL).glob("*.yaml"))
    names = {p.stem for p in yamls}
    missing = sorted({r["name"] for r in c["recipes"]} - names)
    if missing:
        raise ContractError(f"{RECIPES_DIR_REL}: no governance yaml for {missing}")
    for p in yamls:
        rel = f"{RECIPES_DIR_REL}/{p.name}"
        out.append((rel, lambda t, rel=rel: render_recipe_yaml(t, c, rel)))
    return out


def run(root, update):
    """Stale relpaths; writes the stale files when *update*."""
    c, grammar = load(root)
    stale, changed = [], []
    for rel, render in targets(root, c, grammar):
        path = Path(root) / rel
        current = read_target(path, rel, rel in WHOLE_FILE_TARGETS, ContractError)
        wanted = render(as_lf(current))
        if wanted != current:
            stale.append(rel)
            changed.append((path, wanted))
    if update:
        # The artifact entry writes LF on every platform: a CRLF portal copy
        # (os.linesep on Windows) would taint the watch-mode sourcemap and
        # re-hash its chunks (the shipped build writes no map, #4868).
        # read_target does not translate line endings, so --check sees a
        # CRLF copy as stale (#3981).
        write_targets(changed, ContractError, make_parents=True)
    return stale


def main(argv=None):
    """CLI entry point: generate (--update) or check (--check) the copies."""
    parser = ToolArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=None,
                        help="repository root (default: the repository this script is in)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="exit 1 if any generated file is stale (for CI)")
    mode.add_argument("--update", action="store_true",
                      help="rewrite the stale generated files")
    args = parser.parse_args(argv)

    root = Path(args.root) if args.root else _repo_root()
    try:
        stale = run(root, args.update)
    except RegistryError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if not stale:
        print(f"OK: generated recipe copies match {CONTRACT_REL}")
        return EXIT_OK
    verb = "UPDATED" if args.update else "STALE"
    for rel in stale:
        print(f"{verb}: {rel}")
    if args.update:
        return EXIT_OK
    print("Run: python3 scripts/tools/dx/gen_recipe_contract.py --update", file=sys.stderr)
    return EXIT_VIOLATION if args.check else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
