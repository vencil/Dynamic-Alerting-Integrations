#!/usr/bin/env python3
"""
policy_engine.py — Policy-as-Code 引擎（Path A — 內建 DSL）。

從 _defaults.yaml 的 ``_policies`` section 或獨立 policy 檔案載入宣告式策略，
對每個 tenant 配置進行評估。透過 ``validate_config.py`` 整合或獨立 CLI 執行。

DSL 運算子：
  required    — 欄位必須存在且非空
  forbidden   — 欄位不得存在
  equals      — 值完全相等
  not_equals  — 值不相等
  gte / lte / gt / lt — 數值或 duration 比較
  matches     — 正則表達式匹配
  one_of      — 值必須在指定清單內
  contains    — 字串包含子字串
  （欄位值是 list 時——`_expected_exporters`（#4097）、`_metadata.tags`、`_metadata.groups`——逐元素比：
   主規則的值運算子一律要每個元素都成立（空 list 只滿足 `not_equals`）；`when` 條件裡
   `equals`／`matches`／`one_of`／`contains` 任一元素成立即成立，`not_equals` 仍要
   每個元素都不等。`_expected_exporters` 的元素是【整個條目】：`mariadb@east`
   （逐叢集的寫法，#4097）不等於 `mariadb`，`one_of: [mariadb]` 不接受它；要以
   kind 為準就用 `matches: "^mariadb(@|$)"`。沒有以 kind 比對的運算子）

條件式規則：
  when 子句：僅在條件成立時才評估主規則。

嚴重度：
  error   — 違規視為失敗（CI exit 1）
  warning — 違規視為警告（僅報告）

`--config-dir` 讀的是生效值，不是租戶檔的字面內容（#2115 0-B；`load_policy_inputs`）。
規則 target 依 key 種類讀不同來源，`when` 同一套：

  閾值（不以 `_` 開頭）— exporter 在 /metrics 實際發出的數字（`da-guard served-values
      --schedules`）。值寫在根 `defaults:`、平台檔 `tenants:`、租戶檔或子目錄
      `_defaults.yaml` 都一樣；排程閾值逐時段比對，任一時段違規即違規（訊息帶 UTC 時段）。
      某時段 `disable`（served 在該段沒有列）：`required` 算違規，`forbidden` 不算，
      其他運算子略過該段；整天都不發的鍵視同沒有（`required` 違規、其他略過）。
      target 用舊拼法（別名）時，照 exporter 的規則（`da-guard key-spellings`）換成現行拼法。
  保留鍵（`_` 開頭，`_routing` 除外）— 寫法＋繼承（`da-guard effective` 的
      `effective_config`）；Go 自動補的預設值（`_severity_dedup`、`_metadata` 空欄位等）不算有寫。
  `_routing` — 路由產生器解析後的結果（`_routing_defaults` 逐層、routing profile、
      租戶 `_routing` 合併後，`{{tenant}}` 已代換）；只在有規則讀到它時才載入。

exporter 丟掉或讀不到的檔、da-guard 拒收的樹、路由產生器拒收的樹，一律 exit 2，
不評估任何規則。
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Optional, Union

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, Report)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

# ---------------------------------------------------------------------------
# Repo-layout import compatibility: the repo subdir layout needs the
# parent dir. Shipped unmodified; in the flat image it points at /opt,
# which is harmless (#2313).
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
try:
    from _lib_python import (
        YamlFileError,
        detect_cli_lang,
        parse_duration_seconds,
        safe_label,
    )
except ImportError:
    from scripts.tools._lib_python import (  # type: ignore[no-redef]
        YamlFileError,
        detect_cli_lang,
        parse_duration_seconds,
        safe_label,
    )
# ADR-036 step 4 (#2906): every policy file is read by `da-guard parse-tree`
# (yaml.v3), as the tenants the rules compare with are read by Go — a conf.d
# file (`_defaults.yaml`'s `_policies`) from the tree's one document, as the
# route generator this tool asks for `_routing` reads it; a standalone policy
# file (`--policy`, validate-config's `--policy-dsl`) in parse-tree's file
# mode, in no tree. A key written twice is a file parse-tree cannot read.
try:
    from _lib_io import load_confd_file
except ImportError:
    from scripts.tools._lib_io import load_confd_file  # type: ignore[no-redef]
import _lib_input  # noqa: E402
import _lib_parse_cache  # noqa: E402
import _lib_parse_tree  # noqa: E402
from _lib_parse_tree import FileUnreadable, ParseTreeError  # noqa: E402

# #2115 0-B: the values a rule reads come from Go (served-values / effective).
from _lib_parse_tree import KeySpellings  # noqa: E402
from _lib_tenant_values import (  # noqa: E402
    DaGuardError,
    DaGuardNotFoundError,
    ParseFailedError,
    ServedValuesError,
    key_spellings,
    load_whole_day,
    print_load_error,
)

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


@dataclass
class Violation:
    """一筆策略違規。"""
    tenant: str
    rule_name: str
    description: str
    severity: str
    target: str
    message: str


@dataclass
class PolicyResult:
    """整體策略評估結果。"""
    violations: list[Violation] = field(default_factory=list)
    tenants_evaluated: int = 0
    rules_evaluated: int = 0

    @property
    def error_count(self) -> int:
        return sum(1 for v in self.violations if v.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for v in self.violations if v.severity == "warning")

    @property
    def passed(self) -> bool:
        return self.error_count == 0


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
        # A conf.d file (ADR-036 step 4): parse-tree's reading of it.
        return rules_from_policy_data(
            load_confd_file(config_dir, source, mode=POLICY_READ, reader=reader),
            source=str(source))
    return rules_from_policy_data(read_policy_file(source), source=str(source))


#: A standalone policy file as a declared input reads it (#3797): its text,
#: read once by `_lib_input.document`; ``policy_text_data`` parses it.
POLICY_FILE_DOCUMENT = _lib_input.Document("text", str)

#: The line after every refusal of the --policy FILE itself (#3797).
POLICY_FILE_REMEDY = {
    "en": "Do not drop the flag to clear this — that evaluates without your policy file.",
    "zh": "不要靠拿掉 --policy 轉綠——那等於不帶你的策略檔評估。",
}


def policy_text_data(text: str, label: str) -> Any:
    """*text*, the content of the standalone policy file *label* (one of no
    conf.d tree), as yaml.v3 reads it — `da-guard parse-tree`'s file mode
    (ADR-036 step 4, #2906), with `exclude_tenants` items as their source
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


def _regex_refusal(pattern: str) -> Optional[str]:
    """Why `matches` will not run *pattern* (it then never matches), or None."""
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
    problem = (_target_problem(target, "target")
               or _value_problem(str(r.get("operator", "required")), "value" in r,
                                 r.get("value"), ""))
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
        problem = problem or _value_problem(op, "value" in w, w.get("value"), "when.")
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
# What a rule reads (#2115 0-B)
# ---------------------------------------------------------------------------
class ServedThreshold(NamedTuple):
    """One threshold key as /metrics serves it over the whole UTC day.

    `segments` are da-guard served-values `--schedules`' segments for the
    key, `(start, end, value)` with `"HH:MM"` bounds; `value` is None in a
    segment in which the key has no /metrics row (a `disable` window). The
    segments are the exporter's reading of the schedule; nothing here reads
    `overrides:` itself. A key without a schedule is one segment,
    `00:00`-`24:00`.
    """
    segments: tuple[tuple[str, str, Optional[float]], ...]


class Unserved(NamedTuple):
    """A threshold key the tenant's config carries (written or inherited)
    that /metrics does not serve at all (served-values `unserved`: switched
    off, or no row to inherit into). `raw` is the value as written. A rule
    finds the key but has no served number to check: `required` is violated
    with a message saying it IS configured; every other operator skips it."""
    raw: Any


class PolicyInputs(NamedTuple):
    """What `load_policy_inputs` reads: `views` is `{tenant: {key: value}}`
    in the shape `evaluate_policies` takes, threshold keys in the exporter's
    canonical spelling."""
    views: dict[str, dict[str, Any]]


class RoutingTreeRefused(Exception):
    """The route generator refuses the tree (an unreadable tenant file, a
    tenant in two files, a routing-tree error, an invalid tenant id), so
    there is no resolved `_routing` to read. `lines` are its own words."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = list(lines)
        super().__init__(self.lines[0] if self.lines else "the route generator refuses this tree")


_ROUTING = "_routing"


def rules_read_routing(rules: list[PolicyRule]) -> bool:
    """Does any rule (its target or its `when` target) read `_routing`?
    Only then is the route generator's reader run (`load_policy_inputs`)."""
    for rule in rules:
        targets = [rule.target]
        if rule.when:
            targets.append(str(rule.when.get("target", "")))
        for target in targets:
            if target and fnmatch.fnmatch(_ROUTING, target.split(".", 1)[0]):
                return True
    return False


def _resolved_routing(config_dir: str) -> dict[str, dict]:
    """`{tenant: routing}` as the route generator resolves it: the
    `_routing_defaults` chain, the routing profile and the tenant's own
    `_routing`, merged, `{{tenant}}` substituted. A tenant with nothing to
    route is absent. Raises `RoutingTreeRefused` for a tree the generator
    refuses in every mode."""
    import generate_alertmanager_routes as gar  # the generator's own reader

    # The generator's reader prints its WARN lines to stdout; this tool's
    # stdout is the report (one JSON document under --json).
    with contextlib.redirect_stdout(sys.stderr):
        tree = gar.load_tenant_tree(config_dir)
    _rc, lines = gar.tree_refusal(tree.files_read, tree.tenant_file_errors,
                                  tree.duplicate_tenants, tree.routing_tree_problems,
                                  tree.invalid_tenant_ids, tree.field_type_errors,
                                  invalid_tenant_id_files=tree.invalid_tenant_id_files)
    if lines:
        raise RoutingTreeRefused(lines)
    return tree.routing_configs


def load_policy_inputs(config_dir: str, *, routing: bool = False) -> PolicyInputs:
    """Every tenant of the conf.d tree at `config_dir`, as the rules read it
    (#2115 (c), by kind of key):

    * a threshold (no `_` prefix) — `ServedThreshold`, what /metrics serves
      over the whole day (`da-guard served-values --schedules-only`),
      canonical spelling; a key /metrics serves at no minute of the day is
      absent, or an `Unserved` (its value as written) when the config
      carries it (served-values' `unserved_thresholds`, #4073);
    * a reserved key (`_` prefix) other than `_routing` — as written plus
      inherited (`_lib_tenant_values.written_config`: `da-guard effective`'s
      `effective_config`, only the reserved keys a tenant may carry, and
      `_metadata` as /metrics inherits it minus the exporter's empty fill):
      a default the exporter fills in itself is not there;
    * `_routing` — only with `routing=True`: the route generator's resolved
      routing (`_resolved_routing`); absent otherwise.

    Nothing is read at one instant of the day: only whether an `expires:`
    has passed depends on when it runs. Prints and raises what
    `load_whole_day` does — `ServedValuesError` naming the parts of the day
    /metrics cannot be gathered in, whatever time it is — and
    `RoutingTreeRefused`.
    """
    whole = load_whole_day(config_dir)
    days = whole.days
    if routing:
        # Raises ParseTreeError here, not as the generator's exit below.
        _lib_parse_cache.reader_for(config_dir).require()
    routed = _resolved_routing(config_dir) if routing else {}

    # The exporter's canonical spelling of every unserved threshold key, in
    # one `da-guard key-spellings` run (#3556).
    # load_whole_day refused a day with an ungathered part, the only one
    # whose lists are null.
    unserved = days.unserved_thresholds
    spellings = key_spellings(str(k) for u in unserved.values() for k in u)
    views: dict[str, dict[str, Any]] = {}
    for tenant, schedules in days.tenants.items():
        view: dict[str, Any] = {
            k: v for k, v in whole.tenants[tenant].items() if k.startswith("_") and k != _ROUTING}
        for key, raw in unserved[tenant].items():
            view[spellings.canonical(str(key))] = Unserved(raw)
        if tenant in routed:
            view[_ROUTING] = routed[tenant]
        for key, day in schedules.items():
            segments = tuple((seg.start, seg.end, seg.value) for seg in day.segments)
            if any(v is not None for _s, _e, v in segments):
                view[key] = ServedThreshold(segments)
        views[tenant] = view
    return PolicyInputs(views)


# ---------------------------------------------------------------------------
# Target resolution
# ---------------------------------------------------------------------------
def _is_wildcard(target: str) -> bool:
    return "*" in target and "." not in target


def _target_head(target: str) -> str:
    """The first path element of a dot-path target: the key it names."""
    return target.partition(".")[0]


def _canonical_target(target: str, spellings: Optional[KeySpellings]) -> str:
    """`target` with its first path element in the exporter's canonical
    spelling (`spellings`, `da-guard key-spellings`; None: as written). A
    wildcard is matched against every spelling instead, see
    `_resolve_wildcard_values`."""
    if _is_wildcard(target) or spellings is None:
        return target
    head, dot, rest = target.partition(".")
    return spellings.canonical(head) + dot + rest


def _resolve_target(config: dict, target: str,
                    spellings: Optional[KeySpellings] = None) -> tuple[bool, Any]:
    """解析 dot-path 目標，從 tenant 配置中取值。

    支援：
    - 精確 key：``_routing.receiver.type``
    - 萬用字元 key：``*_cpu``（fnmatch 匹配所有 key）

    Args:
        config: tenant 配置 dict。
        target: dot-separated path 或含萬用字元的 pattern。
        spellings: exporter 的拼法答案（`da-guard key-spellings`，涵蓋 target 與 config 的鍵）；
            給了的話，舊拼法的閾值 key 換成現行拼法再找（#2115、#3556）。None：照原樣比對。

    Returns:
        (found, value) — found 表示是否找到，value 是解析到的值。
        萬用字元模式回傳所有匹配值的 dict。
    """
    # Wildcard pattern — match at top level
    if _is_wildcard(target):
        matches = dict(_resolve_wildcard_values(config, target, spellings))
        if matches:
            return True, matches
        return False, None

    # Dot-path navigation
    parts = _canonical_target(target, spellings).split(".")
    current: Any = config
    for part in parts:
        if isinstance(current, dict):
            if part in current:
                current = current[part]
            else:
                return False, None
        else:
            return False, None
    return True, current


def _resolve_wildcard_values(config: dict, target: str,
                             spellings: Optional[KeySpellings] = None) -> list[tuple[str, Any]]:
    """解析萬用字元目標，回傳 (key, value) 清單。

    閾值 key 以現行拼法回傳；pattern 對現行拼法或任一舊拼法（別名）相符即算
    （#2115）。各鍵有哪些拼法是 exporter 的規則（`spellings`，#3556）；None：只比原樣。
    """
    results = []
    for k, v in config.items():
        names = spellings.spellings(str(k)) if spellings is not None else (k,)
        if any(fnmatch.fnmatch(n, target) for n in names):
            results.append((k, v))
    return results


# ---------------------------------------------------------------------------
# Value comparison
# ---------------------------------------------------------------------------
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
        secs = parse_duration_seconds(value)
        if secs is not None:
            return float(secs)
    return str(value)


#: Value operators read element by element on a list-valued field (#3771).
_ELEMENTWISE_OPERATORS = frozenset({"equals", "not_equals", "matches", "one_of", "contains"})


def _evaluate_operator(operator: str, actual: Any, expected: Any, *,
                       condition: bool = False) -> bool:
    """評估單一運算子。

    Args:
        operator: 運算子名稱。
        actual: 實際值。
        expected: 規則期望值。
        condition: True 表示這是 `when` 條件（問「這個租戶是不是那一類」），
            False 表示主規則的約束（問「它違規了沒」）；只影響 list 欄位，見下。

    Returns:
        True 表示「符合規則」（無違規），False 表示「違反規則」。
    """
    if operator == "required":
        if actual is None:
            return False
        if isinstance(actual, str) and actual.strip() == "":
            return False
        if isinstance(actual, dict) and len(actual) == 0:
            return False
        if isinstance(actual, list) and len(actual) == 0:
            return False
        return True

    if operator == "forbidden":
        return actual is None

    # A list-valued field (`_expected_exporters`, `_metadata.tags`,
    # `_metadata.groups`) is read element by element.
    # * A rule's constraint holds only when EVERY element satisfies it — all
    #   five value operators — so a list cannot slip a value past the rule:
    #   `one_of: [mariadb, postgresql]` or `equals: mariadb` against
    #   [mariadb, oracle] is a violation (#3771 review). An empty list
    #   satisfies only `not_equals`.
    # * A `when` condition (*condition*) asks whether the rule applies, not
    #   whether it is violated: `equals` / `matches` / `one_of` / `contains`
    #   hold when SOME element does, so a tenant declaring [mariadb, redis]
    #   stays under a rule guarded by `when: one_of [mariadb, postgresql]`.
    #   `not_equals` keeps "no element equals".
    # A one-element list reads as the scalar it stands for
    # (`_expected_exporters: [mariadb]` satisfies `equals: mariadb`).
    # An element is the WHOLE entry (#4097): `mariadb@east` is not `mariadb`
    # to `equals` / `one_of` / `not_equals`; there is no operator that
    # compares by kind — `matches: "^mariadb(@|$)"` says it.
    if isinstance(actual, list) and operator in _ELEMENTWISE_OPERATORS:
        if operator == "not_equals":
            return all(_evaluate_operator(operator, a, expected) for a in actual)
        if not condition:
            return bool(actual) and all(_evaluate_operator(operator, a, expected) for a in actual)
        return any(_evaluate_operator(operator, a, expected) for a in actual)

    if operator == "equals":
        return str(actual) == str(expected)

    if operator == "not_equals":
        return str(actual) != str(expected)

    if operator in ("gte", "lte", "gt", "lt"):
        try:
            a = _to_comparable(actual)
            e = _to_comparable(expected)
            if not isinstance(a, float) or not isinstance(e, float):
                return False
            if operator == "gte":
                return a >= e
            if operator == "lte":
                return a <= e
            if operator == "gt":
                return a > e
            return a < e
        except (TypeError, ValueError):
            return False

    if operator == "matches":
        pattern = str(expected)
        # ReDoS 防護：限制長度 + 偵測巢狀量詞（catastrophic backtracking）。
        # 規則載入時已拒收這類 pattern（#2987）；這裡留給直接建 PolicyRule 的呼叫端。
        if _regex_refusal(pattern) is not None:
            return False
        try:
            return bool(re.search(pattern, str(actual)))
        except re.error:
            return False

    if operator == "one_of":
        if not isinstance(expected, list):
            return False
        return str(actual) in [str(v) for v in expected]

    if operator == "contains":
        return str(expected) in str(actual)

    return True  # Unknown operator — pass (should not reach due to validation)


def _threshold_text(value: float) -> str:
    """A served threshold as text: `900` for 900.0, `0.5`, `+Inf` / `-Inf` / `NaN`."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    return str(int(value)) if value.is_integer() else repr(value)


def _threshold_equals(value: float, expected: Any) -> bool:
    """A served threshold against a rule's value: as numbers when the rule's
    value is one (`900` / `"900"` / `900.0` all equal a served 900.0), as
    text otherwise."""
    e = _to_comparable(expected)
    if isinstance(e, float):
        return value == e
    return _threshold_text(value) == str(expected)


def _evaluate_threshold(operator: str, value: float, expected: Any) -> bool:
    """`_evaluate_operator` for one served threshold value (a float)."""
    if operator == "required":
        return True
    if operator == "forbidden":
        return False
    if operator in ("equals", "not_equals"):
        same = _threshold_equals(value, expected)
        return same if operator == "equals" else not same
    if operator == "one_of":
        return isinstance(expected, list) and any(_threshold_equals(value, e) for e in expected)
    if operator in ("gte", "lte", "gt", "lt"):
        return _evaluate_operator(operator, value, expected)
    return _evaluate_operator(operator, _threshold_text(value), expected)


def _failures(operator: str, actual: Any, expected: Any) -> list[tuple[Any, Optional[str]]]:
    """`(actual, window)` for every part of `actual` that violates the rule.

    A `ServedThreshold` is checked segment by segment (#2115 (c): every part
    of the day must pass); `window` names the UTC segment unless the key has
    only one. In a segment with no /metrics row `required` is violated and
    every other operator has nothing to check. `required` / `forbidden` give
    at most one finding per key, its `window` listing every failing segment.
    An `Unserved` key violates `required` only. Any other value is checked
    once, `window` None.
    """
    if isinstance(actual, Unserved):
        return [(actual, None)] if operator == "required" else []
    if isinstance(actual, ServedThreshold):
        whole_day = len(actual.segments) == 1
        out: list[tuple[Any, Optional[str]]] = []
        for start, end, value in actual.segments:
            window = None if whole_day else f"{start}-{end}"
            if value is None:
                if operator == "required":
                    out.append((None, window))
            elif not _evaluate_threshold(operator, value, expected):
                out.append((_threshold_text(value), window))
        if operator in ("required", "forbidden") and len(out) > 1:
            # A presence rule is one finding per key: the windows it fails in
            # are listed in that one message.
            values = list(dict.fromkeys(str(a) for a, _w in out if a is not None))
            out = [(" / ".join(values) if values else None, "、".join(w for _a, w in out if w))]
        return out
    return [] if _evaluate_operator(operator, actual, expected) else [(actual, None)]


def _holds(operator: str, actual: Any, expected: Any) -> bool:
    """A `when` condition on a found value: on a `ServedThreshold`, true when
    it holds in some segment that has a /metrics row."""
    if isinstance(actual, ServedThreshold):
        return any(v is not None and _evaluate_threshold(operator, v, expected)
                   for _s, _e, v in actual.segments)
    return _evaluate_operator(operator, actual, expected, condition=True)


# ---------------------------------------------------------------------------
# Condition evaluation (when clause)
# ---------------------------------------------------------------------------
def _evaluate_when(config: dict, when: dict,
                   spellings: Optional[KeySpellings] = None) -> bool:
    """評估 when 條件子句。

    when 結構：
        target: str — 要檢查的欄位
        operator: str — 運算子
        value: Any — 期望值（可選）

    讀值的規則與主規則相同（`_resolve_target`）。排程閾值：任一有發出值的時段成立即成立。
    有寫但 exporter 不發的鍵（`Unserved`）視同沒有：精確 target 與萬用字元展開的每個鍵皆然。

    Returns:
        True 表示條件成立（主規則應該評估），False 表示條件不成立（跳過）。
    """
    target = when.get("target", "")
    operator = when.get("operator", "required")
    value = when.get("value")

    if not target:
        return True

    # A key carried but not served (`Unserved`) is absent to a condition —
    # for an exact target and for every key a wildcard target expands to.
    found, actual = _resolve_target(config, target, spellings)
    if isinstance(actual, Unserved):
        found, actual = False, None
    elif _is_wildcard(target) and isinstance(actual, dict):
        actual = {k: v for k, v in actual.items() if not isinstance(v, Unserved)}
        if not actual:
            found, actual = False, None
    if operator == "required":
        return found and actual is not None
    if operator == "forbidden":
        return not found or actual is None

    if not found:
        return False

    return _holds(operator, actual, value)


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------
def evaluate_rule(rule: PolicyRule, tenant: str, config: dict,
                  spellings: Optional[KeySpellings] = None) -> list[Violation]:
    """對單一 tenant 評估單一策略規則。

    Args:
        rule: 策略規則。
        tenant: tenant 名稱。
        config: tenant 配置 dict（`load_policy_inputs` 的 view，或一般 dict）。
        spellings: exporter 的拼法答案（`evaluate_policies` 一次問好）；None：照原樣比對。

    Returns:
        違規清單（空 = 通過）。
    """
    # Check tenant exclusion — text to text (#2114): tenant ids and the
    # `exclude_tenants` items are both the YAML source text.
    if tenant in rule.exclude_tenants:
        return []

    # Evaluate when condition
    if rule.when and not _evaluate_when(config, rule.when, spellings):
        return []

    def violation(target: str, actual: Any, window: Optional[str]) -> Violation:
        if isinstance(actual, Unserved):
            message = (f"'{target}' 已配置（值: {actual.raw}）但 exporter 不發出"
                       "（/metrics 沒有這一列，例如 disable 或沒有可繼承的預設值）")
        else:
            message = _format_violation_msg(rule.operator, target, actual, rule.value)
        if window is not None:
            message += f"（UTC {window}）"
        return Violation(tenant=tenant, rule_name=rule.name, description=rule.description,
                         severity=rule.severity, target=target, message=message)

    # Wildcard target — evaluate against all matching keys
    if _is_wildcard(rule.target):
        matched = _resolve_wildcard_values(config, rule.target, spellings)
        if rule.operator == "required" and not matched:
            return [Violation(
                tenant=tenant,
                rule_name=rule.name,
                description=rule.description,
                severity=rule.severity,
                target=rule.target,
                message=f"未找到匹配 '{rule.target}' 的配置項",
            )]
        return [violation(key, actual, window)
                for key, val in matched
                for actual, window in _failures(rule.operator, val, rule.value)]

    # Standard dot-path target
    found, actual = _resolve_target(config, rule.target, spellings)

    if rule.operator in ("required", "forbidden"):
        return [violation(rule.target, a, window)
                for a, window in _failures(rule.operator, actual if found else None, None)]

    if not found:
        # Non-existence operators other than required/forbidden — skip silently
        return []

    return [violation(rule.target, a, window)
            for a, window in _failures(rule.operator, actual, rule.value)]


def _format_violation_msg(operator: str, target: str, actual: Any, expected: Any) -> str:
    """格式化違規訊息。"""
    if operator == "required":
        return f"'{target}' 為必填欄位但未配置或為空"
    if operator == "forbidden":
        return f"'{target}' 為禁止欄位但已配置（值: {actual}）"
    if operator == "equals":
        return f"'{target}' 期望等於 '{expected}'，實際為 '{actual}'"
    if operator == "not_equals":
        return f"'{target}' 不得等於 '{expected}'，但實際為 '{actual}'"
    if operator in ("gte", "lte", "gt", "lt"):
        ops = {"gte": "≥", "lte": "≤", "gt": ">", "lt": "<"}
        return f"'{target}' 期望 {ops[operator]} {expected}，實際為 '{actual}'"
    if operator == "matches":
        return f"'{target}' 期望匹配 /{expected}/，實際為 '{actual}'"
    if operator == "one_of":
        return f"'{target}' 期望為 {expected} 之一，實際為 '{actual}'"
    if operator == "contains":
        return f"'{target}' 期望包含 '{expected}'，實際為 '{actual}'"
    return f"'{target}': 策略違規（{operator}）"



def evaluate_policies(
    rules: list[PolicyRule],
    tenant_configs: dict[str, dict],
) -> PolicyResult:
    """對所有 tenant 評估所有策略規則。

    Args:
        rules: 策略規則清單。
        tenant_configs: {tenant_name: config_dict}（`load_policy_inputs(...).views`）。

    舊拼法（#1231）照 exporter 的規則比對：規則 target 與各 tenant 的鍵一次問
    `da-guard key-spellings`（#3556），Python 不留自己的換名規則。

    Returns:
        PolicyResult 包含所有違規及統計。
    """
    result = PolicyResult(
        tenants_evaluated=len(tenant_configs),
        rules_evaluated=len(rules),
    )
    heads = [_target_head(t) for r in rules
             for t in (r.target, (r.when or {}).get("target", ""))
             if t and not _is_wildcard(t)]
    spellings = key_spellings([*heads, *(str(k) for c in tenant_configs.values() for k in c)])

    for tenant, config in sorted(tenant_configs.items()):
        for rule in rules:
            violations = evaluate_rule(rule, tenant, config, spellings)
            result.violations.extend(violations)

    return result


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------
def generate_text_report(result: PolicyResult, lang: str = "en") -> str:
    """產生純文字報告。"""
    lines: list[str] = []

    if lang == "zh":
        lines.append("═══ 策略評估報告 ═══")
        lines.append(f"租戶數: {result.tenants_evaluated} | "
                     f"規則數: {result.rules_evaluated}")
        lines.append(f"錯誤: {result.error_count} | "
                     f"警告: {result.warning_count}")
    else:
        lines.append("═══ Policy Evaluation Report ═══")
        lines.append(f"Tenants: {result.tenants_evaluated} | "
                     f"Rules: {result.rules_evaluated}")
        lines.append(f"Errors: {result.error_count} | "
                     f"Warnings: {result.warning_count}")

    if not result.violations:
        lines.append("")
        lines.append("✓ All policies passed." if lang == "en"
                     else "✓ 所有策略均通過。")
        return "\n".join(lines)

    lines.append("")

    # Group by tenant
    by_tenant: dict[str, list[Violation]] = {}
    for v in result.violations:
        by_tenant.setdefault(v.tenant, []).append(v)

    for tenant in sorted(by_tenant):
        # #1583: the tenant's id, and the value its config holds that the
        # message quotes, are the tenant's own text; each stays one line.
        lines.append(f"[{safe_label(tenant)}]")
        for v in by_tenant[tenant]:
            icon = "✗" if v.severity == "error" else "⚠"
            lines.append(f"  {icon} {safe_label(v.rule_name)}: {safe_label(v.message)}")
        lines.append("")

    status = "FAIL" if not result.passed else "PASS"
    lines.append(f"Result: {status}" if lang == "en"
                 else f"結果: {status}")

    return "\n".join(lines)


def generate_json_report(result: PolicyResult) -> dict:
    """產生 JSON 格式報告。"""
    return {
        "tenants_evaluated": result.tenants_evaluated,
        "rules_evaluated": result.rules_evaluated,
        "error_count": result.error_count,
        "warning_count": result.warning_count,
        "passed": result.passed,
        "violations": [
            {
                "tenant": v.tenant,
                "rule_name": v.rule_name,
                "description": v.description,
                "severity": v.severity,
                "target": v.target,
                "message": v.message,
            }
            for v in result.violations
        ],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser(lang: str = "en") -> argparse.ArgumentParser:
    """建構 CLI 解析器。"""
    if lang == "zh":
        parser = ToolArgumentParser(
            description="Policy-as-Code 評估引擎 — 對 tenant 配置執行宣告式策略檢查。",
        )
        # #3751: a conf.d with no config file is a run with no rule and no
        # tenant (rc 0), as before; the path and a root da-guard cannot
        # list are refused naming the flag.
        _lib_input.add_input(
            parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
            empty=_lib_input.EMPTY_ALLOWED, required=True,
            help="conf.d/ 目錄路徑（含 tenant YAML）",
        )
        _lib_input.add_input(  # #3797: a declared document, read once
            parser, "--policy", decode=POLICY_FILE_DOCUMENT, remedy=POLICY_FILE_REMEDY,
            help="獨立策略檔案路徑（頂層 policies: key）",
        )
        parser.add_argument(
            "--json", action="store_true", dest="json_output",
            help="輸出 JSON 格式",
        )
        parser.add_argument(
            "--ci", action="store_true",
            help="CI 模式：有 error 級違規時 exit 1",
        )
    else:
        parser = ToolArgumentParser(
            description="Policy-as-Code evaluation engine — declarative policy checks for tenant configs.",
        )
        _lib_input.add_input(  # #3751: as the zh parser above
            parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
            empty=_lib_input.EMPTY_ALLOWED, required=True,
            help="Path to conf.d/ directory containing tenant YAML files",
        )
        _lib_input.add_input(  # #3797: as the zh parser above
            parser, "--policy", decode=POLICY_FILE_DOCUMENT, remedy=POLICY_FILE_REMEDY,
            help="Path to standalone policy file (top-level policies: key)",
        )
        parser.add_argument(
            "--json", action="store_true", dest="json_output",
            help="Output in JSON format",
        )
        parser.add_argument(
            "--ci", action="store_true",
            help="CI mode: exit 1 if any error-level violations found",
        )

    return parser


def _caller_error_exit(args, reason: str, rules_evaluated: int = 0) -> int:
    """A caller-error terminal path: rc 2, the cause already on stderr.
    #3617: under ``--json`` stdout stays empty — it was the report schema
    zeroed with a status / reason, a document with no answer in it."""
    return EXIT_CALLER_ERROR


def _unreadable_yaml_exit(exc: YamlFileError, args, lang: str) -> "int | Report":
    """#1654: a conf.d file whose CONTENT cannot be read → rc 2, file named.

    ``_defaults.yaml`` and every tenant file reach ``_lib_io.load_yaml_file``
    with no handler; a ``\\xff`` byte in one of them used to be a
    ``UnicodeDecodeError`` traceback (rc 1). Now rc 2 and one line naming
    the file and, under ``--json``, this tool's own ``caller_error`` document
    (``_caller_error_exit``, a Report), same as the ``--policy`` ladder below.
    """
    label = safe_label(exc)   # untrusted filename in the message (#1538)
    print(f"無法讀取 {label}" if lang == "zh" else f"ERROR: cannot read {label}",
          file=sys.stderr)
    return _caller_error_exit(args, "yaml_file_unreadable")


#: The top-level keys a standalone `--policy` file is read for (#2961): any
#: other key (`polices:`) is a file the engine cannot read rules from.
POLICY_FILE_KEYS = frozenset({"policies", "_policies"})


def _invalid_rules_exit(exc: InvalidPolicyRules, args, lang: str) -> "int | Report":
    """#2961: rules the engine cannot read as written → rc 2, nothing
    evaluated (a skipped rule is a rule that passes). Each bad rule named."""
    head = (f"{safe_label(exc.source)}: 無法照原文讀取的策略規則（不評估任何規則）："
            if lang == "zh" else
            f"ERROR: {safe_label(exc.source)}: policy rules the engine cannot read as "
            "written (nothing evaluated):")
    print(head, file=sys.stderr)
    for line in exc.problems:
        print(f"  - {safe_label(line)}", file=sys.stderr)
    return _caller_error_exit(args, "policy_rule_invalid")


def _load_error_exit(exc: Exception, args, rules_evaluated: int) -> "int | Report":
    """#2115: the tenants could not be read the way the exporter reads them
    → rc 2, nothing evaluated. da-guard missing or failing, a file the
    exporter drops or cannot read (named, with da-guard's stderr below), a
    tree da-guard refuses, or one the route generator refuses (its own
    lines). Under ``--json``, this tool's own ``caller_error`` document
    (``_caller_error_exit``)."""
    if isinstance(exc, RoutingTreeRefused):
        print("ERROR: the route generator refuses this tree, so `_routing` "
              "cannot be resolved:", file=sys.stderr)
        for line in exc.lines:
            print(safe_label(line), file=sys.stderr)
        reason = "routing_tree_refused"
    elif isinstance(exc, ParseTreeError):
        # ADR-036 step 4: no usable `da-guard parse-tree` — nothing of the
        # conf.d was read.
        print(f"ERROR: cannot read the conf.d through `da-guard parse-tree`: "
              f"{safe_label(' '.join(str(exc).split()))}", file=sys.stderr)
        reason = "da_guard_failed"
    else:
        print_load_error(exc)
        reason = ("yaml_file_unreadable" if isinstance(exc, ParseFailedError)
                  else "da_guard_failed")
    return _caller_error_exit(args, reason, rules_evaluated)


def main(argv: Optional[list[str]] = None) -> "int | Report":
    """CLI 進入點。One parse-tree reading of the conf.d per run (ADR-036
    step 4): `_defaults.yaml` here and the route generator's read below
    share it."""
    with _lib_parse_cache.session():
        return _main(argv)


def _main(argv: Optional[list[str]] = None) -> "int | Report":
    try_utf8_stdout()
    lang = detect_cli_lang()
    parser = build_parser(lang)
    args = parser.parse_args(argv)

    # A non-existent --config-dir is a caller error, not a vacuous pass:
    # without this guard a typo'd path silently yields no rules AND no tenant
    # configs, both of which return EXIT_OK below — so `policy-engine
    # --config-dir <typo> --ci && promote` would fail open. (Note: a dir that
    # EXISTS but has no _policies is a separate, legitimate no-op handled at
    # the `if not rules` path and left at EXIT_OK.)
    # #3276: judged by the shared caller-path check: rc 2, its line, nothing
    # on stdout (#3558). #3751: judged once — the path, a root da-guard
    # cannot list — each refusal naming --config-dir (a CallerError: rc 2
    # through `run()`); every later read of the tree is this run's reader.
    try:
        _lib_parse_cache.declared_trees(args, "config_dir", lang=lang)
    except ParseTreeError as exc:
        return _load_error_exit(exc, args, 0)

    # #1651 (D-06 "fix the class, not the cell"): `--policy` SUPPLIED but not a
    # file is a caller error, never "no policy". Measured before the fix:
    # `--policy ''` returned 0 because `if args.policy:` routed '' into the
    # omitted branch, and `--policy <typo>` returned 0 because
    # `load_yaml_file` returns None for a non-file so `load_policies` gave [].
    # Both then printed "No policy rules found" — a typo'd gate that passes.
    # Omitted is `is None` (argparse default); '' is supplied.
    # #3797: judged and read ONCE by its declaration (`_lib_input.document`:
    # the path, strict UTF-8 — a CallerError naming the flag); its text is
    # parsed below and the file is never read again. A second read (an
    # `is_file()` before parse-tree) read a file gone in between as "no
    # policy rules", rc 0.
    policy_text = _lib_input.document(args, "policy", lang=lang)

    # Load policies
    rules: list[PolicyRule] = []

    # From _defaults.yaml in config-dir
    # #2115 0-B: name only the nested `_defaults.yaml` files whose `_policies`
    # this lookup skips; tenants in subdirectories ARE evaluated (their values
    # come from the exporter's own load), so the generic FLAT/SKIPPED warning
    # would contradict the report.
    # ADR-036 step 4 (#2906): the root carrier is parse-tree's choice
    # (`defaults_carriers`), and the nested ones it names are parse-tree's.
    try:
        pt_tree = _lib_parse_cache.reader_for(args.config_dir).tree()
        _lib_parse_cache.warn_skipped_nested_carriers(
            pt_tree, tool="policy_engine", note=POLICIES_SKIPPED_NOTE)
        defaults_rel = _lib_parse_cache.root_defaults_carrier(pt_tree)
    except ParseTreeError as exc:
        return _load_error_exit(exc, args, 0)
    defaults_path = os.path.join(args.config_dir, defaults_rel or "_defaults.yaml")
    if defaults_rel is not None:
        try:
            rules.extend(load_policies(defaults_path, args.config_dir))
        except ParseTreeError as exc:
            return _load_error_exit(exc, args, 0)
        except YamlFileError as exc:
            return _unreadable_yaml_exit(exc, args, lang)
        except InvalidPolicyRules as exc:
            return _invalid_rules_exit(exc, args, lang)

    # From standalone policy file
    if args.policy is not None:   # ⛔ not truthiness: '' is supplied (#1651)
        # Blind-review follow-up to #1651: the guard above only proves the
        # path IS a file. Measured before this: a file that is not valid
        # UTF-8 or not valid YAML escaped `_lib_io.load_yaml_file` as a
        # traceback — rc 1 (EXIT_VIOLATION's number, for a caller mistake)
        # and 0 bytes of stdout under --json; a top-level list or scalar
        # fell through to "No policy rules found" rc 0 because
        # `"policies" in "just a string"` is a substring test. Same handler
        # ladder as `lint_custom_rules.load_policy`: each shape is a caller
        # error (2) naming the path and the reason, with this tool's own
        # caller_error document under --json (the not-found path above is a
        # CallerError: stdout empty, #3558).
        problem: Optional[tuple[str, str, str]] = None   # (reason, en, zh)
        try:
            # ADR-036 step 4 (#2906): yaml.v3, as the tenants it is compared
            # with — parse-tree's file mode; #2114 `exclude_tenants` items as
            # source text, see `load_policies`.
            policy_data = policy_text_data(policy_text, str(args.policy))
        except ParseTreeError as exc:
            return _load_error_exit(exc, args, 0)
        except YamlFileError as e:
            cause = e.cause
            if isinstance(cause, FileUnreadable) and cause.kind == "top_level_not_mapping":
                problem = ("policy_file_invalid",
                           f"top level of {args.policy!r} is not a mapping "
                           f"({cause.message}); expected a mapping with a `policies:` list",
                           f"{args.policy!r} 的頂層不是 mapping（{cause.message}），應為含 "
                           "`policies:` 清單的 mapping")
            else:
                kind = getattr(cause, "kind", type(cause).__name__)
                message = getattr(cause, "message", str(cause))
                problem = ("policy_file_invalid",
                           f"{args.policy!r} is not valid YAML ({kind}): {message}",
                           f"{args.policy!r} 不是有效的 YAML（{kind}）: {message}")
        else:
            # An EMPTY file parses to None and stays "no rules" (rc 0 below,
            # the #1649 content axis); any other non-mapping top level is
            # a file the engine cannot read rules from.
            if policy_data is not None and not isinstance(policy_data, dict):
                kind = type(policy_data).__name__
                problem = ("policy_file_invalid",
                           f"top level of {args.policy!r} is {kind}, "
                           "expected a mapping with a `policies:` list",
                           f"{args.policy!r} 的頂層是 {kind}，應為含 "
                           "`policies:` 清單的 mapping")
            elif isinstance(policy_data, dict) and set(policy_data) >= POLICY_FILE_KEYS:
                # #2961 review: only one of the two is read; the other was
                # ignored in silence (a null `policies:` hid a whole list).
                problem = ("policy_file_invalid",
                           f"{args.policy!r} has both `policies:` and `_policies:`; "
                           "only one is read — keep one",
                           f"{args.policy!r} 同時有 `policies:` 與 `_policies:`，只會讀一個——留一個")
            elif isinstance(policy_data, dict) and (
                    unknown := sorted(str(k) for k in policy_data if k not in POLICY_FILE_KEYS)):
                # #2961: `polices:` used to read as "no rules" at rc 0.
                problem = ("policy_file_invalid",
                           f"{args.policy!r} has unknown top-level key(s) {unknown} "
                           "(read: `policies:`)",
                           f"{args.policy!r} 有不認得的頂層鍵 {unknown}（只讀 `policies:`）")
        if problem is not None:
            reason, en, zh = problem
            print(f"--policy: {zh}" if lang == "zh" else f"--policy: {en}",
                  file=sys.stderr)
            if lang == "zh":
                print("  ⛔ 不要靠拿掉 --policy 轉綠——那等於不帶你的策略檔評估。",
                      file=sys.stderr)
            else:
                print("  ⛔ Do not drop the flag to clear this — that evaluates "
                      "without your policy file.", file=sys.stderr)
            return _caller_error_exit(args, reason)
        try:
            rules.extend(rules_from_policy_data(policy_data, source=str(args.policy)))
        except InvalidPolicyRules as exc:
            return _invalid_rules_exit(exc, args, lang)

    # #1112: an early return is still a `--json` terminal path — emit the report
    # schema with everything zeroed (`passed: true`: nothing was evaluated, so
    # nothing failed) plus a status/reason discriminator, and send the prose to
    # stderr. A consumer reading `.error_count` / `.violations` works unchanged.
    def _empty_report(status: str, reason: str, rules_evaluated: int = 0) -> dict:
        return {
            "status": status,
            "reason": reason,
            "tenants_evaluated": 0,
            "rules_evaluated": rules_evaluated,
            "error_count": 0,
            "warning_count": 0,
            "passed": True,
            "violations": [],
        }

    if not rules:
        # #1651: when a policy file WAS supplied (it exists — the guard above
        # ran — but yielded no rules), "specify --policy" is the wrong advice:
        # the operator already did. Name both carriers that came up empty.
        # The content axis itself stays exit 0 (#1649, owner decision).
        carrier = Path(defaults_path).name
        if lang == "zh":
            if args.policy is None:
                print(f"未找到策略規則。在 {carrier} 新增 _policies 或指定 --policy。",
                      file=sys.stderr)
            else:
                print(f"未找到策略規則。{carrier} 沒有 _policies，"
                      f"且 --policy {args.policy!r} 沒有 policies: 清單。",
                      file=sys.stderr)
        else:
            # #1588 review: name the carrier this run actually resolved.
            # Telling an operator to edit `_defaults.yaml` on a tree whose
            # carrier is `_DEFAULTS.YAML` sends them to a file that is not
            # there.
            if args.policy is None:
                print(f"No policy rules found. Add _policies to "
                      f"{carrier} or specify --policy.",
                      file=sys.stderr)
            else:
                print(f"No policy rules found. {carrier} has no _policies "
                      f"and --policy {args.policy!r} has no policies: list.",
                      file=sys.stderr)
        if args.json_output:
            return Report(_empty_report("no_policies", "no_policy_rules_found"))  # #3216
        return EXIT_OK

    # Load tenants as the exporter (and, for `_routing`, the route
    # generator) reads them — #2115 0-B; see the module docstring.
    try:
        inputs = load_policy_inputs(args.config_dir, routing=rules_read_routing(rules))
    except (DaGuardNotFoundError, DaGuardError, ParseFailedError, RoutingTreeRefused,
            ParseTreeError) as exc:
        return _load_error_exit(exc, args, len(rules))
    tenant_configs = inputs.views
    if not tenant_configs:
        if lang == "zh":
            print(f"未找到 tenant 配置於 {args.config_dir}", file=sys.stderr)
        else:
            print(f"No tenant configs found in {args.config_dir}", file=sys.stderr)
        if args.json_output:
            return Report(_empty_report(  # #3216: run() encodes it
                "no_tenant_configs", "no_tenant_configs_found",
                rules_evaluated=len(rules)))
        return EXIT_OK

    # Evaluate. It asks da-guard for the #1231 spellings (#3556), so a
    # da-guard that cannot answer is the same failure as the load's.
    try:
        result = evaluate_policies(rules, tenant_configs)
    except (DaGuardNotFoundError, DaGuardError) as exc:
        return _load_error_exit(exc, args, len(rules))

    # Exit code
    status = EXIT_VIOLATION if args.ci and not result.passed else EXIT_OK

    # Output
    if args.json_output:
        return Report(generate_json_report(result), status)  # #3216: run() encodes it
    print(generate_text_report(result, lang))
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
