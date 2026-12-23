"""Policy-as-Code rules as written: read, checked, and refused when unreadable.

The half of ``ops/policy_engine.py`` a library needs (#2961, #2987): the
rule model (`PolicyRule`), the loader (`load_policies`, a conf.d carrier's
`_policies` or a standalone policy file, both read by `da-guard parse-tree`,
ADR-203 step 4) and every refusal of a rule the engine cannot read
(`InvalidPolicyRules`). `_lib_key_verdict` loads the root carrier's rules
through it without importing the ``da-tools policy`` tool; the engine
(evaluation, reports, CLI) imports it from here.
"""
from __future__ import annotations

import functools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

from _lib_io import YamlFileError
from _lib_validation import parse_duration_seconds
from _lib_io import load_confd_file
import _lib_parse_cache
import _lib_parse_tree
from _lib_parse_tree import FileUnreadable

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
VALID_OPERATORS = frozenset({
    "required", "forbidden",
    "equals", "not_equals",
    "gte", "lte", "gt", "lt",
    "matches", "one_of", "contains",
})

VALID_SEVERITIES = frozenset({"error", "warning"})

# #2114: keys whose list items are tenant ids — read as source text, the way
# the exporter reads the tenant keys they are compared with.
POLICY_TENANT_LISTS = frozenset({"exclude_tenants"})

#: The parse-tree conversion of a conf.d file holding `_policies`: every
#: value by its yaml.v3 tag, `exclude_tenants` items as their source text.
POLICY_READ = _lib_parse_cache.ParseMode(
    "parse-tree:to_python(text_sequences=('exclude_tenants',))",
    lambda node: _lib_parse_tree.to_python_text_sequences(node, POLICY_TENANT_LISTS))


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------
@dataclass
class PolicyRule:
    """一條策略規則。"""
    name: str
    description: str
    target: str
    operator: str
    value: Any = None
    severity: str = "error"
    when: Optional[dict] = None
    exclude_tenants: list[str] = field(default_factory=list)

    def __post_init__(self):
        if self.operator not in VALID_OPERATORS:
            raise ValueError(
                f"Policy '{self.name}': unknown operator '{self.operator}'. "
                f"Valid: {sorted(VALID_OPERATORS)}"
            )
        if self.severity not in VALID_SEVERITIES:
            raise ValueError(
                f"Policy '{self.name}': unknown severity '{self.severity}'. "
                f"Valid: {sorted(VALID_SEVERITIES)}"
            )


# ---------------------------------------------------------------------------
# Policy loading
# ---------------------------------------------------------------------------
def load_policies(source: str, config_dir: Optional[str] = None, *,
                  reader: Any = None) -> list[PolicyRule]:
    """從 YAML 檔案或 _defaults.yaml 載入策略規則。

    Args:
        source: YAML 檔案路徑。可以是：
            - 獨立 policy 檔案（頂層 ``policies`` key）
            - _defaults.yaml（取 ``_policies`` section）

    Returns:
        PolicyRule 清單。

    Raises:
        InvalidPolicyRules: 有讀不懂的規則（#2961），不再跳過。

    ``exclude_tenants`` 的項目以**原始文字**讀入（#2114）：租戶 id 是
    exporter 讀到的 key 文字（``010`` 就是 ``"010"``），排除清單必須用同一種
    讀法比對，否則 ``exclude_tenants: [010]`` 會被 PyYAML 讀成 ``8``、
    對不上租戶 ``"010"``。
    """
    if config_dir is not None:
        # A conf.d file (ADR-203 step 4): parse-tree's reading of it.
        return rules_from_policy_data(
            load_confd_file(config_dir, source, mode=POLICY_READ, reader=reader),
            source=str(source))
    return rules_from_policy_data(read_policy_file(source), source=str(source))


def policy_text_data(text: str, label: str) -> Any:
    """*text*, the content of the standalone policy file *label* (one of no
    conf.d tree), as yaml.v3 reads it — `da-guard parse-tree`'s file mode
    (ADR-203 step 4, #2906), with `exclude_tenants` items as their source
    text (#2114); an empty file is ``{}``. Content parse-tree cannot read
    (bad syntax, a key written twice, a top level that is not a mapping)
    raises YamlFileError, whose ``cause`` is the `FileUnreadable`; no
    usable parse-tree raises ParseTreeError. The file is never read again
    (#3797): a second read was a second judgement — a file gone between
    the two read as "no policy rules", rc 0."""
    try:
        return _lib_parse_cache.read_text_alone(text, POLICY_READ, label=label)
    except FileUnreadable as exc:
        raise YamlFileError(label, exc) from exc


def read_policy_file(path: str) -> Any:
    """``policy_text_data`` of the file at *path*, read here (a library
    caller's; a tool's --policy is a declared document). Raises OSError
    when it cannot be read — never None: a path that is no file is not an
    empty policy."""
    return policy_text_data(Path(path).read_bytes().decode("utf-8"), str(path))


#: The keys a rule is read for (#2961) — `PolicyRule`'s fields — and those of
#: its `when` clause. Any other key is a rule the engine cannot read as written.
RULE_KEYS = frozenset({"name", "description", "target", "operator", "value",
                       "severity", "when", "exclude_tenants"})
WHEN_KEYS = frozenset({"target", "operator", "value"})


class InvalidPolicyRules(ValueError):
    """#2961: policy rules the engine cannot read as written. Raised instead
    of skipping them: a skipped (or coerced) rule is a rule that silently
    passes — `check: lte` used to become `operator: required`, an unknown
    operator was dropped with one stderr line and the run passed.

    ``problems`` is one line per bad rule (or the container), naming the rule
    by index and name."""

    def __init__(self, source: str, problems: list[str]):
        self.source = source
        self.problems = problems
        super().__init__(f"{source}: {len(problems)} invalid policy rule(s)")


#: Operators that test presence only; every other operator compares the found
#: value with the rule's `value` (#2987).
PRESENCE_OPERATORS = frozenset({"required", "forbidden"})
_ORDER_OPERATORS = frozenset({"gte", "lte", "gt", "lt"})
_SCALAR = (str, int, float, bool)
# The `matches` ReDoS guard (shared by the rule check and `_evaluate_operator`).
_REGEX_MAX_LEN = 200
_NESTED_QUANTIFIER = re.compile(r'\([^)]*[+*][^)]*\)[+*?]')


def _has_nested_repeat(pattern: str) -> bool:
    """A variable repeat (`+`, `*`, `?`, `{n,}`, …) inside another repeat that
    can run more than once, read off the parsed pattern — the textual heuristic above
    misses `((a+))+` and `(a+){2,}` (#2987 review). Unparseable → False; the
    compile check reports it."""
    try:
        import re._parser as parser  # Python ≥ 3.11 (CI and images pin 3.13)
        tree = parser.parse(pattern)
    except Exception:  # noqa: BLE001 — a pattern re cannot parse is not nested
        return False
    repeats = (parser.MAX_REPEAT, parser.MIN_REPEAT, parser.POSSESSIVE_REPEAT)

    def _repeat_in(items, under_repeat):
        for op, av in items:
            if op in repeats:
                lo, hi, sub = av
                if hi != lo and under_repeat:  # a fixed count (`a{2}`) cannot backtrack
                    return True
                if _repeat_in(sub, under_repeat or hi > 1):
                    return True
            elif op is parser.SUBPATTERN:
                if _repeat_in(av[-1], under_repeat):
                    return True
            elif op is parser.BRANCH:
                if any(_repeat_in(alt, under_repeat) for alt in av[1]):
                    return True
            elif op in (parser.ASSERT, parser.ASSERT_NOT):
                if _repeat_in(av[1], under_repeat):
                    return True
        return False

    return _repeat_in(tree, False)


@functools.lru_cache(maxsize=1024)
def _regex_refusal(pattern: str) -> Optional[str]:
    """Why `matches` will not run *pattern* (it then never matches), or None.

    A function of *pattern* alone, so it is judged once per pattern (W4):
    `policy_engine._evaluate_operator` asks it on every `matches`
    evaluation — every tenant, every element of a list field — and the rule
    check at load asks it again; the parse behind it cost ~15µs a time
    against ~1µs for the search itself."""
    if len(pattern) > _REGEX_MAX_LEN:
        return f"is longer than {_REGEX_MAX_LEN} characters (ReDoS guard)"
    if _NESTED_QUANTIFIER.search(pattern) or _has_nested_repeat(pattern):
        return ("has a nested quantifier: a quantified group that holds a quantifier, "
                "such as `(a+)+`, `((a+))+`, `(a+){2,}` or an optional `(\\d+)?` (ReDoS guard; it refuses all "
                "-- drop the group's quantifier, e.g. `^\\d*$`, or use `one_of`)")
    try:
        re.compile(pattern)
    except re.error as exc:
        return f"is not a valid regular expression ({exc})"
    return None


#: Targets that named a field which no longer exists -> what to write
#: instead. The path resolves to "not found", so a `when` on it never holds
#: (the rule is skipped) and a value operator on it never fires: refused
#: rather than read (#4097).
REMOVED_TARGETS = {"_metadata.db_type": "_expected_exporters"}


def _target_problem(target: str, field_name: str) -> Optional[str]:
    """Why *target* names nothing the engine can read, or None.

    #2987: a wildcard is matched against top-level keys only, so a dotted
    target with `*` (`_metadata.*`) was looked up as a literal path, found
    nothing and the rule was skipped. #4097: a removed field is never found
    either."""
    replacement = REMOVED_TARGETS.get(target.strip())
    if replacement:
        return (f"`{field_name}` {target!r}: this field was removed, so it is never found (a "
                f"`when` on it would skip the rule) — use `{replacement}` (a list of exporter "
                "kinds, compared element by element)")
    if "*" in target and "." in target:
        return (f"`{field_name}` {target!r}: a wildcard matches top-level keys only, so a "
                "dotted path with `*` is read as a literal key and never found (the rule would "
                "be skipped) — name the nested field (`_metadata.owner`) or use a top-level "
                "pattern (`container_*`)")
    return None


def _value_problem(op: str, has_value: bool, value: Any, prefix: str) -> Optional[str]:
    """#2987: why `value` cannot serve operator *op*, or None. *prefix* is
    `""` for the rule and `"when."` for its condition; an unknown *op* is
    left to the operator check. Each shape below used to evaluate anyway:
    a condition that could never hold skipped the rule, `not_equals` with
    no value always held, and a main rule reported every tenant."""
    field_op, field_val = f"`{prefix}operator: {op}`", f"`{prefix}value`"
    if op not in VALID_OPERATORS:
        return None
    if op in PRESENCE_OPERATORS:
        if has_value and value is not None:
            return (f"{field_op} takes no {field_val} (it would be ignored and only presence "
                    f"checked; {prefix}operator defaults to `required`) — drop {field_val} or "
                    "name the comparison in `operator:`")
        return None
    if value is None:
        return (f"{field_op} compares against {field_val}, and none is given (it would be "
                "compared with null)")
    if op == "one_of":
        if not isinstance(value, list) or not value:
            return (f"{field_op} needs {field_val} to be a non-empty list, got {value!r} "
                    "(a single value is still a list: `[mariadb]`)")
        bad = [v for v in value if not isinstance(v, _SCALAR)]
        if bad:
            return f"{field_op}: {field_val} items must be scalars, got {bad!r}"
        return None
    if not isinstance(value, _SCALAR):
        return f"{field_op} needs {field_val} to be a scalar, got {type(value).__name__} {value!r}"
    if op in _ORDER_OPERATORS:
        cmp = None if isinstance(value, bool) else _to_comparable(value)
        if not isinstance(cmp, float) or not math.isfinite(cmp):
            return (f"{field_op} needs {field_val} to be a number or a duration (`5m`), "
                    f"got {value!r} (every comparison would fail)")
        return None
    if op == "matches":
        if isinstance(value, bool):
            return f"{field_op} needs {field_val} to be a regular expression, got {value!r}"
        pattern = str(value)
        if pattern == "":
            return f"{field_op}: {field_val} is empty, which matches every value"
        refusal = _regex_refusal(pattern)
        if refusal:
            return f"{field_op}: {field_val} {pattern!r} {refusal}; it would never match"
        return None
    if op == "contains" and str(value) == "":
        return f"{field_op}: {field_val} is empty, which every value contains"
    return None


#: The operators that compare a threshold with the rule's value as a number
#: without ordering it (the ordering ones refuse a non-finite value for every
#: target, `_value_problem`).
_EQUALITY_OPERATORS = frozenset({"equals", "not_equals", "one_of"})


def _may_name_threshold(target: str) -> bool:
    """Whether *target* can name a threshold key (a top-level key without the
    `_` prefix). A wildcard is fnmatch'ed, where `*`, `?` and `[...]` also
    match a leading `_`: only a pattern that starts with a literal `_` is
    confined to the reserved keys."""
    return not _target_head(target).startswith("_")


def _target_head(target: str) -> str:
    return target if _is_wildcard(target) else target.partition(".")[0]


def _short(v: Any) -> str:
    """repr(v), cut to a readable length (`10**400` is 401 digits)."""
    r = repr(v)
    return r if len(r) <= 40 else r[:37] + "..."


def _non_finite_problem(target: str, op: str, value: Any, prefix: str) -> Optional[str]:
    """#4765: why a non-finite value cannot be compared with *target*, or
    None. The exporter serves no NaN / ±Inf threshold, so `equals: NaN`
    never holds and `not_equals: .inf` always does: a rule that cannot mean
    anything is refused when it is loaded, not evaluated. Non-finite is what
    `_to_comparable` reads as NaN / ±inf (`.nan`, `"Infinity"`, `1e999`,
    an int past float range), the same reading the evaluation uses."""
    if op not in _EQUALITY_OPERATORS or not _may_name_threshold(target):
        return None
    items = value if op == "one_of" and isinstance(value, list) else [value]
    bad = [v for v in items if not isinstance(v, bool)
           and isinstance(_to_comparable(v), float) and not math.isfinite(_to_comparable(v))]
    if not bad:
        return None
    return (f"`{prefix}operator: {op}` on {target!r}: {', '.join(_short(v) for v in bad)} is not a "
            "finite number, and a threshold the exporter serves always is one (the rule would "
            f"{'never' if op != 'not_equals' else 'always'} hold) — name a finite value")


def _rule_problem(i: int, r: Any) -> Optional[str]:
    """Why rule *i* cannot be read as written, or None."""
    if not isinstance(r, dict):
        return f"rule #{i} is {type(r).__name__}, expected a mapping"
    label = f"rule #{i} ({r.get('name')!r})" if "name" in r else f"rule #{i}"
    unknown = sorted(str(k) for k in r if k not in RULE_KEYS)
    if unknown:
        hint = (" — the operator goes in `operator:`" if "check" in unknown
                and "operator" not in r else "")
        return (f"{label}: unknown key(s) {unknown} (read: {sorted(RULE_KEYS)}){hint}")
    target = r.get("target")
    if not isinstance(target, str) or not target:
        return f"{label}: `target` must be a non-empty string, got {target!r}"
    excl = r.get("exclude_tenants", [])
    if not isinstance(excl, list) or not all(isinstance(t, str) for t in excl):
        return (f"{label}: `exclude_tenants` must be a list of tenant ids, got {excl!r} "
                "(a single id is still a list: `[t1]`)")
    op = str(r.get("operator", "required"))
    problem = (_target_problem(target, "target")
               or _value_problem(op, "value" in r, r.get("value"), "")
               or _non_finite_problem(target, op, r.get("value"), ""))
    if problem:
        return f"{label}: {problem}"
    if "when" in r:
        w = r["when"]
        if not isinstance(w, dict):
            return f"{label}: `when` must be a mapping, got {type(w).__name__}"
        unknown = sorted(str(k) for k in w if k not in WHEN_KEYS)
        if unknown:
            return f"{label}: `when` has unknown key(s) {unknown} (read: {sorted(WHEN_KEYS)})"
        if not isinstance(w.get("target"), str) or not w.get("target"):
            return f"{label}: `when.target` must be a non-empty string, got {w.get('target')!r}"
        op = str(w.get("operator", "required"))
        if op not in VALID_OPERATORS:
            return (f"{label}: `when.operator` {op!r} is not an operator "
                    f"(valid: {sorted(VALID_OPERATORS)})")
        problem = _target_problem(w["target"], "when.target")
        if problem is None and _is_wildcard(w["target"]) and op not in PRESENCE_OPERATORS:
            problem = (f"`when.target` {w['target']!r} is a wildcard, and a wildcard `when` "
                       f"supports only `required` / `forbidden`: `when.operator: {op}` would "
                       "compare a set of keys with one value, never hold, and skip the rule")
        problem = (problem or _value_problem(op, "value" in w, w.get("value"), "when.")
                   or _non_finite_problem(w["target"], op, w.get("value"), "when."))
        if problem:
            return f"{label}: {problem}"
    return None


def rules_from_policy_data(data: Any, source: str = "policies") -> list[PolicyRule]:
    """把已解析的 policy YAML（頂層 mapping）轉成 PolicyRule 清單。

    ``None``（空檔）或非 mapping 的頂層 → ``[]``。CLI 的 ``--policy`` 守衛在
    呼叫前就把非 mapping 當 caller error 擋掉；這裡的 ``isinstance`` 是給
    ``load_policies``（library 呼叫端）用的，避免 ``"policies" in "a str"``
    變成子字串測試。

    #2961: a rule list the engine cannot read as written raises
    ``InvalidPolicyRules`` (every bad rule named, *source* in the message):
    ``policies`` / ``_policies`` that is neither a list nor null, a rule that
    is not a mapping, an unknown key, an empty `target`, an `exclude_tenants`
    that is not a list of ids, a `when` that is not a mapping or has an
    unknown key / no `target` / an unknown operator, an unknown operator or
    severity. ``_policies:`` with no value is no rules, as before.

    #2987, the rule and its `when` alike (`_value_problem`, `_target_problem`):
    a comparison operator with no `value`, `required`/`forbidden` with one,
    a `one_of` value that is not a non-empty list, a `matches` value that
    does not compile (or that the ReDoS guard refuses), an order operator
    whose value is not a number or duration, a dotted target with `*`, and a
    wildcard `when` with an operator other than `required`/`forbidden`.
    """
    if not isinstance(data, dict):
        return []

    if "policies" in data:
        key = "policies"
    elif "_policies" in data:
        key = "_policies"
    else:
        return []
    raw_rules = data[key]
    if raw_rules is None:
        return []
    if not isinstance(raw_rules, list):
        raise InvalidPolicyRules(source, [
            f"`{key}` is {type(raw_rules).__name__}, expected a list of rules"])

    rules: list[PolicyRule] = []
    problems: list[str] = []
    for i, r in enumerate(raw_rules):
        problem = _rule_problem(i, r)
        if problem is None:
            try:
                rules.append(PolicyRule(
                    name=r.get("name", f"rule-{i}"),
                    description=r.get("description", ""),
                    target=r["target"],
                    operator=str(r.get("operator", "required")),
                    value=r.get("value"),
                    severity=str(r.get("severity", "error")),
                    when=r.get("when"),
                    exclude_tenants=r.get("exclude_tenants", []),
                ))
                continue
            except ValueError as exc:
                problem = f"rule #{i}: {exc}"
        problems.append(problem)
    if problems:
        raise InvalidPolicyRules(source, problems)
    return rules


#: `resolve_defaults_file(skipped_note=...)` for a reader that takes
#: `_policies` from the root carrier and its tenants from the exporter's own
#: load (#2115 0-B): the nested carriers are named, the tenants are not.
POLICIES_SKIPPED_NOTE = (
    "`_policies` are read from the root defaults carrier only (tenants in "
    "subdirectories are evaluated), so a `_policies` list would not be read from these")


# ---------------------------------------------------------------------------
# Shared with the evaluation (ops/policy_engine.py imports them)
# ---------------------------------------------------------------------------
def _is_wildcard(target: str) -> bool:
    return "*" in target and "." not in target


def _to_comparable(value: Any) -> Union[float, str]:
    """將值轉為可比較的型別（數值或字串）。

    支援 Prometheus duration 字串（如 ``5m`` → ``300``）。
    """
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except OverflowError:  # an int past float range (#2987 review)
            return math.inf if value > 0 else -math.inf
    if isinstance(value, str):
        # Try numeric
        try:
            return float(value)
        except ValueError:
            pass
        # Try duration
        try:
            secs = parse_duration_seconds(value)
        except OverflowError:  # a duration past float range: as an int past it
            return math.inf
        if secs is not None:
            return float(secs)
    return str(value)
