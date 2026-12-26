"""URL / domain / schema validation for generate_alertmanager_routes.

One of the route generator's five ``_grar_*`` modules;
generate_alertmanager_routes.py is the CLI. Which of these names it
re-exports is pinned by tests/ops/test_grar_facade_reexports.py.

Functions:
  validate_receiver_domains(...) → SSRF-prevention domain allowlist check
  load_policy(path)             → list of allowed_domains from policy YAML
                                  (raises PolicyInputError when a path IS
                                  supplied but cannot serve as a policy)
  load_policy_document(path)    → the same read, plus min_generator_version
  generator_version_problem(..) → why this generator is older than a policy
                                  asks for, or None (#2901)
  _validate_profile_refs(parsed) → ADR-104 profile-reference existence check
  resolve_policy(args)          → the run's deployment policy (ResolvedPolicy),
                                  the one --policy resolver (#3142)
  check_domain_policies(...)    → ADR-104 domain-policy constraint validation
"""
from __future__ import annotations

import argparse
import difflib
import fnmatch
import functools
import json
import os
import re
import sys
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, NamedTuple, Sequence


_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
import _lib_input  # noqa: E402  (#3797: the deployment policy is a declared document)
from _lib_constants import RECEIVER_TYPES, RECEIVER_URL_FIELDS  # noqa: E402
from _lib_validation import parse_duration_seconds  # noqa: E402
from _lib_constants import (  # noqa: E402  (ADR-205: generated from the registry)
    PLATFORM_ROUTING_KEYS,
    RETIRED_RESERVED_KEYS,
    TENANT_ROUTING_KEYS,
)
from _lib_compat import find_project_root  # noqa: E402  (#2845)
from _lib_compat import read_shipped_da_tools_version  # noqa: E402  (#2766 VERSION)
import _lib_consumer_read  # noqa: E402  (#3206: rule files as Prometheus reads them)
from _lib_cluster_identity import CLUSTER_IDENTITY_LABEL  # noqa: E402  (ADR-401: external label)
import _lib_metric_sources  # noqa: E402  (#4264: whether a platform alert keeps tenant)
from _lib_validation import tenant_id_rule  # noqa: E402  (ADR-202)
from _lib_validation import shown_file  # noqa: E402  (#3703: conf.d paths into messages)
from _lib_validation import am_duration_seconds  # noqa: E402  (#2490)
from _lib_validation import re2_fullmatch  # noqa: E402  (#4355: Go regexp, fail closed)
from _lib_validation import receiver_bool_problems  # noqa: E402  (#2906)
from _lib_validation import file_reference_paths, file_reference_problem  # noqa: E402  (#3257)
from _lib_validation import (  # noqa: E402  (#1560)
    MASKED_VALUE, is_credential_path, is_secret_ref, key_segment, receiver_value_repr,
    scalar_text, secret_ref_rule, shown_key, shown_value, value_text,
    shared_secret_field_texts,
)
from _grar_merge import (  # noqa: E402  (#2326 directory scope)
    OWN_NAME_PREFIX,
    CredentialRefusal,
    SharedSecret,
    ROOT_LEVEL,
    TIMING_KEYS,
    DEFAULT_MOUNT_ROOT,
    SecretBinding,
    _extract_host,
    Finding,
    unclassified,
    IgnoredKeyWarning,
    ReplacedValueWarning,
    SkippedEntryWarning,
    ignored_key_warning,
    level_contains,
    receiver_type,
    replaced_value_warning,
    skipped_entry_warning,
    visible_routing_profiles,
)


def validate_receiver_domains(receiver_obj: dict, tenant: str, allowed_domains: list[str],
                              *, tenant_id: str | None = None,
                              receiver_field: str = "receiver") -> list[str]:
    """Validate receiver URL fields against a domain allowlist.

    Args:
        receiver_obj: dict with 'type' and type-specific fields.
        tenant: tenant name for messages.
        allowed_domains: list of allowed domain patterns (fnmatch).
        tenant_id / receiver_field: #2766 ``Finding`` fields only — the
            tenant (when *tenant* is a context string) and the receiver's
            path in the routing.

    Returns:
        list of warning strings (empty if all valid).
    """
    warnings = []
    if not allowed_domains or not isinstance(receiver_obj, dict):
        return warnings

    rtype = receiver_type(receiver_obj).strip().lower()  # #2780

    url_fields = RECEIVER_URL_FIELDS.get(rtype, [])
    for field in url_fields:
        raw = receiver_obj.get(field)
        if not raw:
            continue
        if is_secret_ref(raw):
            # #1560: the URL is in a Secret, so its host is not visible here.
            # Not refused, and not the "cannot parse host" refusal below: the
            # Secret is created by the operator / ExternalSecrets, and a
            # tenant can write neither its content nor its name (its own is
            # da-<tenant>, a shared one is listed in the deployment policy) —
            # the content is as trusted as the policy itself.
            continue
        host = _extract_host(raw)
        if not host:
            warnings.append(
                skipped_entry_warning(f"  WARN: {tenant}: cannot parse host from receiver "
                                      f"{field}={receiver_value_repr(rtype, (field,), raw)}, "
                                      "skipping domain check",
                                      kind="receiver_host_unparseable", tenant=tenant_id,
                                      field=f"{receiver_field}.{field}"))
            continue
        if not any(fnmatch.fnmatch(host, pat) for pat in allowed_domains):
            warnings.append(
                skipped_entry_warning(f"  WARN: {tenant}: receiver {field} host '{host}' "
                                      f"not in allowed_domains, skipping",
                                      kind="receiver_domain_not_allowed", tenant=tenant_id,
                                      field=f"{receiver_field}.{field}"))
    return warnings


# ── ADR-106 §1 / #838: Watchdog inhibition-immunity invariant ──────
#
# Alertmanager has NO "exempt from inhibition" primitive — the Watchdog's
# severity:none label only keeps it out of severity-targeted inhibits, it is NOT
# universal immunity (the ADR's explicit warning). The mechanical guarantee is
# instead: no inhibit_rule's target_matchers may match the always-firing Watchdog
# heartbeat — otherwise the heartbeat is suppressed before it leaves Alertmanager
# and the operator's EXTERNAL dead-man's-switch false-alarms "platform dead".
# This validator codifies that guarantee (config-review/lint, not label magic).
#
# The Watchdog alert carries exactly these identifying labels (see
# k8s/03-monitoring/configmap-rules-platform.yaml + _grar_routes._build_watchdog_route).
WATCHDOG_IDENTITY_LABELS = {"alertname": "Watchdog", "severity": "none"}

# Prometheus adds its external labels to every alert it sends, the Watchdog
# included, so at Alertmanager the heartbeat also carries the cluster label
# (ADR-401: every Prometheus sets it) with a value this config cannot know.
# A target matcher on that label is therefore judged "could match": a rule
# that targets a cluster by that label alone would suppress that cluster's
# heartbeat. Other external labels a customer may add are not known here.
WATCHDOG_UNKNOWN_VALUE_LABELS = frozenset({CLUSTER_IDENTITY_LABEL})


def _matcher_could_match_watchdog(name: str, op: str, value: str) -> bool:
    """Could the Watchdog heartbeat, as Alertmanager receives it, match this
    one matcher (an atom of ``_split_matcher_element``)?"""
    if name in WATCHDOG_UNKNOWN_VALUE_LABELS:
        return True
    return _atom_matches_labels(name, op, value, WATCHDOG_IDENTITY_LABELS)

_INHIBIT_MATCHER_RE = re.compile(r'^\s*([a-zA-Z_]\w*)\s*(=~|!~|!=|=)\s*"?(.*?)"?\s*$')


def _matcher_matches_labels(matcher: str, labels: dict[str, str]) -> bool:
    """Evaluate one Alertmanager matcher string against a concrete label set.

    A matcher we cannot parse conservatively returns True ("could match"), so a
    malformed inhibit rule can never silently slip a Watchdog-suppressing matcher
    past the guard. An invalid regex value is likewise treated as a match.
    """
    m = _INHIBIT_MATCHER_RE.match(matcher)
    if not m:
        return True
    return _atom_matches_labels(m.group(1), m.group(2), m.group(3), labels)


def _atom_matches_labels(name: str, op: str, value: str, labels: dict[str, str]) -> bool:
    """One parsed matcher against a concrete label set; an invalid regex
    value is treated as a match (see _matcher_matches_labels)."""
    actual = labels.get(name, "")
    if op == "=":
        return actual == value
    if op == "!=":
        return actual != value
    if op == "=~":
        try:
            return re.fullmatch(value, actual) is not None
        except re.error:
            return True
    # op == "!~"
    try:
        return re.fullmatch(value, actual) is None
    except re.error:
        return True


def _inhibit_side_matchers(rule: dict, side: str) -> list[str] | None:
    """Normalize a rule's source/target side to a list of matcher strings.

    `side` is "source" or "target". Handles both the current `*_matchers` list
    form and the legacy `*_match` / `*_match_re` map form. Returns None when the
    rule has NO specification for that side at all (malformed — not our concern);
    returns an empty list only when `*_matchers: []` is explicitly a match-all.

    Defensive against malformed shapes (a live Alertmanager's schema forbids them,
    but this runs on customer-supplied config via byo_check): a non-list
    `*_matchers` or non-dict `*_match*` degrades to empty rather than raising, and
    non-string matcher elements are dropped.
    """
    if f"{side}_matchers" in rule:
        matchers = rule.get(f"{side}_matchers")
        return [m for m in matchers if isinstance(m, str)] if isinstance(matchers, list) else []
    out: list[str] = []
    has_legacy = False
    exact = rule.get(f"{side}_match")
    if isinstance(exact, dict):
        for k, v in exact.items():
            out.append(f'{k}="{v}"')
            has_legacy = True
    mre = rule.get(f"{side}_match_re")
    if isinstance(mre, dict):
        for k, v in mre.items():
            out.append(f'{k}=~"{v}"')
            has_legacy = True
    return out if has_legacy else None


def _inhibit_target_matchers(rule: dict) -> list[str] | None:
    """Target side of an inhibit rule as matcher strings (see _inhibit_side_matchers)."""
    return _inhibit_side_matchers(rule, "target")


def _matchers_gate_label_present(matchers: list[str], label: str) -> bool:
    """Does this matcher set GUARANTEE `label` is present (non-empty)?

    True iff some matcher NAMES `label` and excludes the empty string for it —
    i.e. an alert whose `label` is missing/empty would NOT match. Reuses
    _matcher_matches_labels so the regex/operator semantics are the SAME code
    the Watchdog guard uses: `label=~".+"` and `label="x"` gate; `label=~".*"`
    does not. An unnamed label is not gated by that matcher.
    """
    for m in matchers or []:
        parsed = _INHIBIT_MATCHER_RE.match(m)
        if not parsed or parsed.group(1) != label:
            continue
        if not _matcher_matches_labels(m, {label: ""}):
            return True
    return False


_MATCHER_NAME_RE = re.compile(r'\s*([a-zA-Z_]\w*)\s*(=~|!~|!=|=)\s*')
_GO_ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


def _split_matcher_element(element: str) -> "list[tuple[str, str, str]] | None":
    """One ``*_matchers`` list element as Alertmanager reads it: one or more
    ``name op value`` matchers, comma-separated, optionally inside ``{}``,
    each value quoted (``\\\\`` / ``\\"`` / ``\\n`` escapes) or bare. None
    when it cannot be read — ``_side_atoms`` passes that on, and
    ``is_generated_dedup_rule`` then reads the rule as not the generator's
    (it is kept; Alertmanager's own reading of a base refuses what it cannot
    parse before this is asked)."""
    text = element.strip()
    if text.startswith("{") and text.endswith("}"):
        text = text[1:-1]
    out: list[tuple[str, str, str]] = []
    i = 0
    while True:
        while i < len(text) and text[i] in " \t,":
            i += 1
        if i >= len(text):
            return out or None
        m = _MATCHER_NAME_RE.match(text, i)
        if not m:
            return None
        name, op, i = m.group(1), m.group(2), m.end()
        if i < len(text) and text[i] == '"':
            i += 1
            chars: list[str] = []
            while True:
                if i >= len(text):
                    return None
                c = text[i]
                if c == "\\" and i + 1 < len(text):
                    chars.append(_GO_ESCAPES.get(text[i + 1], "\\" + text[i + 1]))
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    break
                chars.append(c)
                i += 1
            value = "".join(chars)
        else:
            j = text.find(",", i)
            j = len(text) if j < 0 else j
            value, i = text[i:j].strip(), j
        out.append((name, op, value))
        rest = text[i:].lstrip(" \t")
        if rest and not rest.startswith(","):
            return None


def _side_atoms(rule: dict, side: str) -> "list[tuple[str, str, str]] | None":
    """Every matcher of one side of *rule* as ``(name, op, value)``: the
    ``*_matchers`` list (an element may hold several) or the legacy
    ``*_match`` / ``*_match_re`` maps. ``[]`` for a side with no matcher —
    Alertmanager matches every alert there. None when an element cannot be
    read."""
    atoms: list[tuple[str, str, str]] = []
    matchers = rule.get(f"{side}_matchers")
    for element in matchers if isinstance(matchers, list) else []:
        if not isinstance(element, str):
            return None
        parsed = _split_matcher_element(element)
        if parsed is None:
            return None
        atoms.extend(parsed)
    for key, op in ((f"{side}_match", "="), (f"{side}_match_re", "=~")):
        legacy = rule.get(key)
        if isinstance(legacy, dict):
            atoms.extend((str(k), op, str(v)) for k, v in legacy.items())
    return atoms


def _normalised_rule(rule: object) -> "tuple[frozenset, frozenset, frozenset] | None":
    """*rule* as ``(source atoms, target atoms, equal labels)``, each a set —
    so spacing, quoting, ``{}``, several matchers in one element, legacy
    ``*_match`` / ``*_match_re`` maps, order and repeats do not count. None
    when it is not a mapping or a side cannot be read."""
    if not isinstance(rule, dict):
        return None
    src, tgt = _side_atoms(rule, "source"), _side_atoms(rule, "target")
    equal = rule.get("equal", [])
    if src is None or tgt is None or not isinstance(equal, list):
        return None
    return (frozenset(src), frozenset(tgt),
            frozenset(e for e in equal if isinstance(e, str)))


def find_ungated_equal_label_inhibits(
        inhibit_rules: list[dict] | None) -> list[tuple[int, dict, list[str]]]:
    """Return [(index, rule, [ungated_labels]), ...] for every inhibit rule that
    lists an `equal:` label which is presence-gated on NEITHER side.

    Such a label is the PR #1132 footgun: Alertmanager treats a label missing
    from BOTH the source and target alert as EQUAL, so the rule silently
    suppresses unrelated alerts (and dedup dies when the source cannot carry it).
    A label gated on EITHER side (source OR target) is safe — an alert lacking it
    cannot match that side, so the missing==missing comparison never arises.

    Empty result = invariant holds.
    """
    out: list[tuple[int, dict, list[str]]] = []
    for i, rule in enumerate(inhibit_rules or []):
        if not isinstance(rule, dict):
            continue
        equal = rule.get("equal")
        if not isinstance(equal, list):
            continue
        src = _inhibit_side_matchers(rule, "source") or []
        tgt = _inhibit_side_matchers(rule, "target") or []
        ungated = [
            lbl for lbl in equal
            if isinstance(lbl, str)
            and not _matchers_gate_label_present(src, lbl)
            and not _matchers_gate_label_present(tgt, lbl)
        ]
        if ungated:
            out.append((i, rule, ungated))
    return out


def assert_equal_labels_gated(inhibit_rules: list[dict] | None) -> None:
    """Fail-closed guard: raise ValueError if any inhibit rule lists an `equal:`
    label that is presence-gated on neither side (the PR #1132 silent-suppression
    footgun). Run on the FINAL merged inhibit set in --strict render paths.

    Unlike the Watchdog guard (unconditional — a suppressed dead-man's-switch is
    catastrophic), this is invoked only in --strict so a BYO customer's existing
    pipeline degrades to a WARNING rather than hard-breaking on a latent config
    smell; the platform's own CI runs --strict and thus hard-fails."""
    offending = find_ungated_equal_label_inhibits(inhibit_rules)
    if not offending:
        return
    details = "; ".join(
        f"inhibit_rules[{i}] equal={lbls} not presence-gated on either side"
        for i, _r, lbls in offending)
    raise ValueError(
        "#1132 invariant violated: inhibit rule(s) list an equal-label that no "
        f"matcher guarantees present ({details}). Alertmanager treats a label "
        "missing from BOTH source and target as equal, so the rule silently "
        'suppresses unrelated alerts. Fix: gate the label (`<label>=~".+"`) on '
        "source_matchers OR target_matchers (either side satisfies the invariant; "
        "gating both is defence in depth), or remove it from `equal:`.")


def _atom_matches(atom: "tuple[str, str, str]", value: str) -> bool:
    """Whether one ``(name, op, value)`` matcher of ``_side_atoms`` matches a
    label whose value is *value* (Alertmanager: a regex is anchored). A
    regex whose meaning in Go Python cannot confirm (``re2_fullmatch``: a
    POSIX class, RE2-only syntax) is taken to match, either operator — the
    fail-closed answer for the callers, which ask whether a side CAN match."""
    _name, op, want = atom
    if op == "=":
        return value == want
    if op == "!=":
        return value != want
    hit = re2_fullmatch(want, value)
    if hit is None:
        return True
    return hit if op == "=~" else not hit


def find_watchdog_suppressing_inhibits(inhibit_rules: list[dict] | None) -> list[tuple[int, dict]]:
    """Return [(index, rule), ...] for every inhibit rule whose target side would
    suppress the always-firing Watchdog heartbeat (Alertmanager AND-joins the
    target matchers, so a rule suppresses Watchdog iff ALL its target matchers
    could match it — WATCHDOG_IDENTITY_LABELS plus the cluster label, whose
    value is unknown here; an explicit empty target list is match-all).

    Empty result = invariant holds.
    """
    out: list[tuple[int, dict]] = []
    for i, rule in enumerate(inhibit_rules or []):
        if not isinstance(rule, dict):
            continue
        if _inhibit_target_matchers(rule) is None:
            continue
        # Atoms, not list elements: one element may hold several
        # comma-separated matchers, all AND-joined. An element that cannot
        # be read is judged "could match" (fail closed).
        atoms = _side_atoms(rule, "target")
        if atoms is None or all(_matcher_could_match_watchdog(*a) for a in atoms):
            out.append((i, rule))
    return out


def assert_watchdog_inhibit_immunity(inhibit_rules: list[dict] | None) -> None:
    """Fail-closed guard: raise ValueError if any inhibit rule would suppress the
    Watchdog heartbeat. Run on the FINAL merged inhibit set at every render path
    so a Watchdog-suppressing rule can never be shipped (ADR-106 §1)."""
    offending = find_watchdog_suppressing_inhibits(inhibit_rules)
    if not offending:
        return
    details = "; ".join(
        f"inhibit_rules[{i}] target="
        f"{r.get('target_matchers', r.get('target_match', r.get('target_match_re')))}"
        for i, r in offending)
    raise ValueError(
        "ADR-106 invariant violated: inhibit rule(s) would suppress the "
        f"always-firing Watchdog heartbeat ({details}). No inhibit_rules "
        'target_matchers may match alertname="Watchdog" — the heartbeat must '
        "always reach the external dead-man's-switch. Remove or narrow the rule "
        "(see the alerting-plane self-liveness runbook).")


# ── Tenant-scoped silencing must not reach PLATFORM alerts ─────────
#
# Silent Mode (TenantSilentWarning / TenantSilentCritical) is a TENANT-controlled
# switch: a tenant sets `_silent_mode` in its own config and the sentinel fires.
# Its inhibit target is severity + tenant=~".+", which is fine for tenant alerts
# — but THREE platform self-monitoring alerts also carry a `tenant` label and are
# severity=warning, so before the alert_source exclusion was added to its target
# (`alert_source=""`; `alert_source!="platform"` since #1273) a tenant
# could mute the platform's own failure alerts. Two of the three
# (FederationRejectionRateAnomaly, FederationGatewayBackendErrors) get `tenant`
# from their expr's `sum by (tenant)`, i.e. only at fire time — reading the rule
# file's `labels:` block says they have no tenant, which is how this survived
# review.
#
# The invariant this codifies is deliberately NARROW: only a rule whose SOURCE
# side is tenant-gated (i.e. it is triggered by something a tenant controls) is
# forbidden from targeting a platform alert. A future deliberate platform→platform
# inhibit (source not tenant-gated) stays legal.
PLATFORM_ALERT_SOURCE_LABEL = "alert_source"
PLATFORM_ALERT_SOURCE_VALUE = "platform"
#: #1273: what every shipped tenant alert carries since then — before, it
#: carried no ``alert_source`` at all (read by a matcher as ``""``).
TENANT_ALERT_SOURCE_VALUE = "tenant"

# #4927: the two ways a matcher on ``alert_source`` written for the old
# tenant alerts (no label) misreads the new ones (``alert_source="tenant"``),
# the verdicts stale_alert_source_matcher returns.
# ``tenant_dropped``: it matched the old tenant alerts and no longer matches
# the new ones (``alert_source=""``: a route receives none, an inhibit
# suppresses none). ``tenant_doubled``: it singled out the platform's alerts
# by the label's presence and now matches the tenants' too
# (``alert_source!=""`` / ``=~".+"``: a NOC route sends them twice).


def stale_alert_source_matcher(atom: "tuple[str, str, str]") -> "str | None":
    """The verdict (``tenant_dropped`` / ``tenant_doubled``) for one ``(name, op, value)``
    matcher (``_side_atoms`` / ``_split_matcher_element``), None for a matcher
    that reads the new tenant alerts as it read the old ones, one whose value
    names ``tenant`` (written for the new alerts: ``!="tenant"``), or one on
    another label (#4927).

    Judged by what it matches, not by its spelling: ``""`` (an old tenant
    alert), ``tenant`` (a new one) and ``platform``. Matching ``""`` and not
    ``tenant`` is ``tenant_dropped``; matching ``platform`` and ``tenant`` but
    not ``""`` is ``tenant_doubled``. ``alert_source="tenant"`` and
    ``alert_source!="platform"`` — the two spellings the migration note
    recommends — are neither, nor is ``alert_source="platform"``. A regex
    whose Go meaning Python cannot confirm reads as matching every value
    (``_atom_matches``), so it is never judged stale: this is a warning,
    and a guess is no finding."""
    if atom[0] != PLATFORM_ALERT_SOURCE_LABEL or TENANT_ALERT_SOURCE_VALUE in atom[2]:
        # A value naming the new spelling was written for the new alerts.
        return None
    empty = _atom_matches(atom, "")
    tenant = _atom_matches(atom, TENANT_ALERT_SOURCE_VALUE)
    if empty and not tenant:
        return "tenant_dropped"
    if not empty and tenant and _atom_matches(atom, PLATFORM_ALERT_SOURCE_VALUE):
        return "tenant_doubled"
    return None


def stale_alert_source_text(verdict: str) -> str:
    """What a ``stale_alert_source_matcher`` verdict means, and its fix — the
    end of every #4927 WARN line."""
    label = f'{PLATFORM_ALERT_SOURCE_LABEL}="{TENANT_ALERT_SOURCE_VALUE}"'
    if verdict == "tenant_dropped":
        what = (f"matches no tenant alert since they carry {label} (#1273): a route "
                "receives none of them, an inhibit rule neither suppresses nor is "
                "triggered by them")
    else:
        what = (f"matches the tenant alerts too since they carry {label} (#1273): a "
                "route takes them as well (a second delivery with continue: true, "
                "else ahead of the routes after it), an inhibit rule suppresses or is "
                "triggered by them as well")
    return (f"{what}. For tenant alerts only, write "
            f'{PLATFORM_ALERT_SOURCE_LABEL}="{TENANT_ALERT_SOURCE_VALUE}"; for every '
            "alert but the platform's (alerts with no label included), "
            f'{PLATFORM_ALERT_SOURCE_LABEL}!="{PLATFORM_ALERT_SOURCE_VALUE}"; '
            f'for the platform\'s, {PLATFORM_ALERT_SOURCE_LABEL}="{PLATFORM_ALERT_SOURCE_VALUE}"')

# Representative label sets of the platform self-monitoring pack
# (k8s/03-monitoring/configmap-rules-platform.yaml). Real alertnames are used so
# a target matcher that names `alertname` is still evaluated fail-closed; the
# repo-anchored test derives the FULL set from the ConfigMap, so drift here
# weakens only the default, never the shipped guarantee.
PLATFORM_ALERT_IDENTITY_LABELS = (
    # the tenant-bearing shapes — the ones this guard exists for
    {"alertname": "FederationGatewayBackendErrors", "severity": "warning",
     "alert_source": "platform", "tenant": "any-tenant"},
    {"alertname": "FederationRejectionRateAnomaly", "severity": "warning",
     "alert_source": "platform", "tenant": "any-tenant"},
    {"alertname": "TenantMetricsOverLimit", "severity": "warning",
     "alert_source": "platform", "tenant": "any-tenant"},
    # tenant-less shapes, one per shipped severity
    {"alertname": "ThresholdExporterAbsent", "severity": "critical",
     "alert_source": "platform"},
    {"alertname": "ThresholdExporterDown", "severity": "warning",
     "alert_source": "platform"},
    {"alertname": "TenantApiReadHANeeded", "severity": "info",
     "alert_source": "platform"},
)


# The shipped platform pack. Deriving identities from it (rather than probing a
# hand-written sample) is what makes the guard fail-closed over alertnames — a
# fixed sample goes stale the moment anyone adds an alert, and it did: the pack
# grew 5 alerts (#1259, #1266) while this PR was open, none of them sampled.
_PLATFORM_RULES_BASENAME = "configmap-rules-platform.yaml"
#: What the da-tools image ships beside this module (scripts/tools/lint/
#: _shipped_set.py reads it): the platform pack. Without
#: it platform_alert_identities() falls back to a 6-entry constant against a
#: 41-entry pack (measured), and an alert missing from the probe set is one
#: nothing tests — the fail-OPEN direction (#1494).
SHIPS_WITH = ("k8s/03-monitoring/configmap-rules-platform.yaml",)


def _find_platform_rules_configmap() -> "Path | None":
    """Locate the shipped platform pack without counting directory levels.

    ⛔ This used to be a module-scope ``Path(__file__).resolve().parents[3]``.
    That index is only correct for ONE of the two layouts this file ships in,
    and it raised ``IndexError`` at **import** time in the other (#1494): the
    image flattens every tool into ``/opt/da-tools/`` (``build.sh`` copies with
    a bare ``cp <src> tools/``; ``Dockerfile`` ``WORKDIR /opt/da-tools``), which
    leaves only three ancestors. Two module-scope importers
    (``generate_alertmanager_routes``, ``byo_check``) meant the whole
    ``generate-routes`` / ``byo-check`` surface died before its first line.

    ⛔ Look for the pack where THIS tree puts it, not for a project marker
    (#1533 §2). Two layouts ship this module:

    * the image: the pack sits beside it (``SHIPS_WITH`` above). No marker
      and no
      ``k8s/`` exist on that ancestor chain, so this is checked first.
    * a checkout, a ``git archive`` tarball or a vendored copy of the tree:
      the module is at ``<root>/scripts/tools/ops/`` and the pack at
      ``<root>/k8s/03-monitoring/``. ``<root>`` is found by structure, not by
      depth — ``_lib_compat.find_project_root``, shared with every other
      repo-data lookup since #2845 (#1494's ``parents[3]`` raised at import in
      the image; a search that finds nothing just returns None).

    The marker walk this replaces stopped at the first ancestor holding a
    ``.git`` / ``Makefile`` / ``pyproject.toml`` and took that ancestor's
    ``k8s/``. That adopted SOMEONE ELSE'S pack whenever this tree sat inside
    another repo or under another checkout (measured: 1 identity instead of
    45, no warning), and skipped this tree's own pack when the outer repo had
    none. A pack that is not where this tree keeps it is not this platform's.

    Returns None when neither place has it — the caller degrades loudly
    rather than raising, because a missing pack must not take the tool down.
    """
    here = Path(__file__).resolve().parent
    flat = here / _PLATFORM_RULES_BASENAME
    if flat.is_file():
        return flat
    root = find_project_root(here)
    if root is None:
        return None
    candidate = root / "k8s" / "03-monitoring" / _PLATFORM_RULES_BASENAME
    return candidate if candidate.is_file() else None


_PLATFORM_IDENTITY_CACHE: "tuple[dict, ...] | None" = None
_PLATFORM_DEGRADED_WARNED = False
# Why the DEFAULT (cached) probe set is the fallback constant, or None when it
# is not. Written on every default-path computation, alongside the cache, so a
# test that clears `_PLATFORM_IDENTITY_CACHE` gets a fresh value too.
_PLATFORM_DEGRADED_REASON: "str | None" = None


def _warn_probe_set_degraded(reason: str, partial: bool = False) -> None:
    """Say out loud that the identity probe set fell back to the constant.

    ⛔ The fallback is fail-OPEN (an alert absent from the probe set is one
    :func:`find_tenant_silenceable_platform_inhibits` never tests), and it is
    a 6-entry constant against a 41-entry pack — measured, not estimated. The
    docstring below used to argue the degradation "cannot go unnoticed"
    because a repo-anchored test pins the full set; that test only ever runs
    in a repo layout, so in the image the degradation was precisely unnoticed.
    One line on stderr, once per process, is what makes the claim true.

    ⚠️ The once-per-process flag is ONE boolean for all three degradation
    causes, not one per cause. A run that degrades for a second, different
    reason stays silent about it. That is deliberate for now — a single run
    realistically hits one cause, and a per-cause set would make a noisy path
    noisier — but it means "every degradation path speaks" is true per
    PROCESS, not per CAUSE. Stated because the earlier wording implied the
    latter.
    """
    global _PLATFORM_DEGRADED_WARNED
    if _PLATFORM_DEGRADED_WARNED:
        return
    _PLATFORM_DEGRADED_WARNED = True
    if partial:
        print(
            f"WARN: platform alert identity probe set is INCOMPLETE ({reason}); "
            f"the {len(PLATFORM_ALERT_IDENTITY_LABELS)}-entry built-in fallback "
            f"was added back. Tenant inhibit rules that would silence a "
            f"platform alert in the part that could not be read are NOT "
            f"checked in this run.",
            file=sys.stderr,
        )
        return
    print(
        f"WARN: platform alert identity probe set degraded to the "
        f"{len(PLATFORM_ALERT_IDENTITY_LABELS)}-entry built-in fallback "
        f"({reason}). Tenant inhibit rules that would silence any platform "
        f"alert outside that fallback are NOT checked in this run.",
        file=sys.stderr,
    )


# Probe value for a label whose value is only known when the alert fires (a
# `tenant` the expr may keep, or a `{{ ... }}` template in `labels:`). Same
# spelling as the fallback constant, so the full set is never looser than it.
_FIRE_TIME_LABEL_VALUE = "any-tenant"
# One `{{ ... }}` action in a rule-level label value. Only the action is
# replaced, so `"prefix-{{ $labels.x }}"` still probes as `prefix-…`.
_LABEL_TEMPLATE_RE = re.compile(r"\{\{.*?\}\}", re.DOTALL)


def platform_alert_identities(
        configmap_path: "Path | str | None" = None) -> tuple[dict, ...]:
    """Every platform self-monitoring alert's fire-time label identity.

    Rule-level ``labels:`` UNION the labels the expr produces — an alert whose
    expr keeps ``tenant`` carries it at fire time even though its ``labels:``
    block has none. Reading only the block is precisely how a
    tenant-silenceable platform alert survived review.

    #4264: whether the expr keeps ``tenant`` is Prometheus' parse tree's
    (``_lib_metric_sources.label_flow``, the recording rules of the same
    ConfigMap followed), never a regex over the text — one that knew only
    ``by (… tenant …)`` took a ``without (…)`` that keeps it for one that
    drops it, fail-open. Unless the flow is ``dropped``, the alert is probed
    BOTH with and without ``tenant`` and the findings are their union: a
    matcher on a label the alert lacks matches it as ``""``
    (``_matcher_matches_labels``), so adding the label does not only narrow
    what a target matches, and one guess of the two would miss the other's.

    Falls back to :data:`PLATFORM_ALERT_IDENTITY_LABELS` when the ConfigMap is
    unreachable (the tool also runs from images that carry no repo tree), and
    adds the fallback entries back when the shipped pack is only partly read
    (#1533 §3: a malformed element skipped, or a fallback alert missing). Both
    are recorded as degraded (:func:`probe_set_is_degraded`) and warned about,
    because the result can under-report what the full set would flag.

    ⛔ EVERY ConfigMap document and EVERY key under ``data`` / ``binaryData``,
    not ``docs[0]``'s first key. Both narrowings were silent drops, and dropping
    an identity here is fail-OPEN: an alert absent from the probe set is one
    :func:`find_tenant_silenceable_platform_inhibits` never tests, so a
    tenant-triggered inhibit that would silence it reads as safe. A ConfigMap
    growing a second data key is ordinary (kubelet projects each key as its own
    file and Prometheus globs the directory), and ``binaryData`` is a real
    delivery path in this repo, not a curiosity: kubelet's configmap
    ``MakePayload`` falls back to ``BinaryData`` for a projected key absent
    from ``Data`` (k8s pkg/volume/configmap/configmap.go).
    """
    global _PLATFORM_IDENTITY_CACHE, _PLATFORM_DEGRADED_REASON
    if configmap_path is None and _PLATFORM_IDENTITY_CACHE is not None:
        return _PLATFORM_IDENTITY_CACHE
    reason: str | None = None
    if configmap_path:
        path = Path(configmap_path)
    else:
        path = _find_platform_rules_configmap()
        if path is None:
            reason = (f"{_PLATFORM_RULES_BASENAME} not found beside this tool "
                      f"nor under this tree's k8s/03-monitoring/")
            _warn_probe_set_degraded(reason)
            identities = PLATFORM_ALERT_IDENTITY_LABELS
            _PLATFORM_IDENTITY_CACHE = identities
            _PLATFORM_DEGRADED_REASON = reason
            return identities
    try:
        # #3206 (ADR-203 §12): the manifest is read the way kubectl reads it
        # (da-crdecode) and every rule file its ConfigMaps hold — every
        # `data` and `binaryData` key, every ConfigMap document — the way
        # Prometheus' rule loader reads it (`da-read prometheus-rules`).
        # A missing binary is not "unreachable": `ConsumerReadError` that is
        # not a refusal propagates, the tool fails rather than degrade.
        try:
            rule_files = [rf for rf in _lib_consumer_read.manifest_rule_file_results([path])
                          if rf.kind == "ConfigMap"]
        except _lib_consumer_read.InputRefused as exc:
            raise ValueError(_lib_consumer_read.error_text(exc)) from exc
        if not rule_files:
            raise KeyError("no ConfigMap document")
        out: list[dict] = []
        # #1533 §3: every element skipped because its SHAPE is wrong. Such a
        # skip silently drops whatever alerts it held (measured: one broken
        # group took 45 identities to 9 with no warning), so any of them makes
        # the set partial. Well-formed rules that are simply not platform
        # alerts (recording rules, Watchdog) are not counted.
        skipped: list[str] = []
        platform: "list[tuple[dict, str]]" = []  # (labels, expr) of each platform alert
        records: "dict[str, list[dict]]" = {}
        for rule_file in rule_files:
            # Per key: one refused key must not throw away what the other keys
            # yielded (P1 keeps what was read).
            if rule_file.problem is not None:
                skipped.append(f"a rules file Prometheus' rule loader refuses "
                               f"({rule_file.key}: {rule_file.problem.splitlines()[0]})")
                continue
            rules_doc = rule_file.documents[0]
            groups = rules_doc.get("groups") or []
            if not isinstance(groups, list):
                skipped.append("`groups` that is not a list")
                continue
            for group in groups:
                # ⛔ Per-element isolation, as per key above. Without it a
                # single non-mapping element raises into the handler below and `identities` collapses to the
                # six-entry fallback constant — the fail-OPEN direction this
                # function's docstring warns about, reachable from one bad
                # element anywhere in the tree. Measured: 41 identities -> 6.
                if not isinstance(group, dict):
                    skipped.append("a group that is not a mapping")
                    continue
                rules = group.get("rules") or []
                if not isinstance(rules, list):
                    skipped.append("`rules` that is not a list")
                    continue
                for rule in rules:
                    if not isinstance(rule, dict):
                        skipped.append("a rule that is not a mapping")
                        continue
                    if "record" in rule:
                        records.setdefault(str(rule["record"]), []).append(
                            {"expr": str(rule.get("expr", "")),
                             "labels": dict(rule.get("labels") or {})})
                    if "alert" not in rule:
                        # A recording rule is a legitimate skip; a rule
                        # with neither key is malformed (Prometheus needs
                        # one) and may be an alert whose key was mistyped.
                        if "record" not in rule:
                            skipped.append("a rule with neither `alert` "
                                           "nor `record`")
                        continue
                    labels = dict(rule.get("labels") or {})
                    if labels.get("alert_source") != "platform":
                        # Watchdog rides its own index-0 lane and deliberately
                        # carries no discriminator;
                        # assert_watchdog_inhibit_immunity covers it at the
                        # same call sites. Keying on
                        # the marker (not on the alertname) means a future
                        # unmarked alert is excluded for the same stated reason
                        # rather than by accident.
                        continue
                    # #2817: a templated value (`tenant: "{{ $labels.tenant }}"`)
                    # is only known at fire time. Probing with the template
                    # string itself made every regex target on that label
                    # miss, so the full set flagged LESS than the fallback.
                    # Probe it like an expr-derived tenant instead.
                    for key, value in labels.items():
                        if isinstance(value, str):
                            labels[key] = _LABEL_TEMPLATE_RE.sub(
                                _FIRE_TIME_LABEL_VALUE, value)
                    labels["alertname"] = rule["alert"]
                    platform.append((labels, str(rule.get("expr", ""))))
        flows = (_lib_metric_sources.label_flow(
            "tenant", [expr for _, expr in platform], records) if platform else [])
        for (labels, _), flow in zip(platform, flows):
            out.append(labels)
            # #4447: "presence", not "result". `<kept> or vector(0)` is
            # "dropped" (one series lacks tenant) and still fires with one;
            # only a proof that no series carries it skips the second probe.
            # The platform alert contract (test_generate_routes_orchestration)
            # keeps every shipped alert either "never" or declaring tenant.
            if "tenant" not in labels and flow["presence"] != "never":
                out.append({**labels, "tenant": _FIRE_TIME_LABEL_VALUE})
        # The fallback names are a known subset of the shipped pack, so one
        # missing from a non-empty read is a well-formed loss the skip count
        # cannot see (e.g. its `alert_source` marker was removed).
        read_names = {d.get("alertname") for d in out}
        missing = sorted(d["alertname"] for d in PLATFORM_ALERT_IDENTITY_LABELS
                         if d["alertname"] not in read_names)
        # Only the DEFAULT lookup reads the shipped pack, the one both checks
        # are about; an explicit `configmap_path` is "read this file as it
        # is" (tests and analysis feed it synthetic packs) and is returned
        # unchanged, as before.
        if configmap_path is None and out and (skipped or missing):
            parts = []
            if skipped:
                parts.append(f"{len(skipped)} malformed element(s) skipped: "
                             + ", ".join(sorted(set(skipped))))
            if missing:
                parts.append("built-in fallback alert(s) not found: "
                             + ", ".join(missing))
            reason = f"{path} partially read — " + "; ".join(parts)
            _warn_probe_set_degraded(reason, partial=True)
            # P1: keep what was read, add back the fallback entries it lacks.
            identities = tuple(out) + tuple(
                d for d in PLATFORM_ALERT_IDENTITY_LABELS
                if d["alertname"] in missing)
        elif out:
            identities = tuple(out)
        else:
            reason = f"{path} yielded no platform alert"
            if skipped:
                reason += (f" ({len(skipped)} malformed element(s) skipped: "
                           + ", ".join(sorted(set(skipped))) + ")")
            _warn_probe_set_degraded(reason)
            identities = PLATFORM_ALERT_IDENTITY_LABELS
    except (OSError, KeyError, StopIteration, AttributeError,
            TypeError, ValueError) as exc:
        reason = f"{path} unreadable: {type(exc).__name__}"
        _warn_probe_set_degraded(reason)
        identities = PLATFORM_ALERT_IDENTITY_LABELS
    if configmap_path is None:
        _PLATFORM_IDENTITY_CACHE = identities
        _PLATFORM_DEGRADED_REASON = reason
    return identities


def probe_set_is_degraded() -> bool:
    """True iff the DEFAULT probe set is not the whole shipped pack (#1533).

    Either it fell back to the built-in constant (the pack was not found, was
    unreadable, or yielded no platform alert), or the pack was only partly
    read (a malformed element was skipped, or a built-in fallback alert is
    missing from it) and the fallback entries were added back. Computing it
    performs the same lookup as :func:`platform_alert_identities` and shares
    its cache, so it can never disagree with the set the guards probed with.
    """
    platform_alert_identities()
    return _PLATFORM_DEGRADED_REASON is not None


def probe_set_degraded_reason() -> "str | None":
    """Why the default probe set degraded, or None when it did not (#1533)."""
    platform_alert_identities()
    return _PLATFORM_DEGRADED_REASON


def _pinned_label_values(matchers: list[str], label: str) -> list[str]:
    """Literal values *matchers* pins for *label* via ``label="value"``."""
    out: list[str] = []
    for matcher in matchers or []:
        parsed = _INHIBIT_MATCHER_RE.match(matcher)
        if parsed and parsed.group(1) == label and parsed.group(2) == "=":
            out.append(parsed.group(3))
    return out


def find_tenant_silenceable_platform_inhibits(
        inhibit_rules: list[dict] | None,
        platform_label_sets: "tuple[dict, ...] | list[dict] | None" = None,
) -> list[tuple[int, dict, dict]]:
    """Return [(index, rule, platform_labels), ...] for every TENANT-SCOPED
    inhibit rule whose target side would suppress a platform self-monitoring
    alert.

    "Tenant-scoped" = the SOURCE matchers presence-gate `tenant` (`tenant=~".+"`
    or `tenant="x"`), i.e. the rule can only be triggered by an alert a tenant
    owns. "Would suppress" reuses the same AND-join semantics as the Watchdog
    guard: a rule suppresses an alert iff ALL its target matchers match it.

    Empty result = invariant holds.
    """
    sets = platform_label_sets or platform_alert_identities()
    out: list[tuple[int, dict, dict]] = []
    for i, rule in enumerate(inhibit_rules or []):
        if not isinstance(rule, dict):
            continue
        sources = _inhibit_side_matchers(rule, "source")
        if not sources or not _matchers_gate_label_present(sources, "tenant"):
            continue  # not tenant-triggered → out of scope for this invariant
        targets = _inhibit_target_matchers(rule)
        if targets is None:
            continue
        # A target pinning `tenant="db-a"` cannot be judged against a probe that
        # carries a different tenant value — the equality simply misses and the
        # rule reads as safe. Runtime tenant values are unbounded and cannot be
        # enumerated ahead of time, so take them FROM THE RULE: re-probe every
        # tenant-bearing platform identity with each literal tenant it names.
        probes = list(sets)
        for pinned in _pinned_label_values(targets, "tenant"):
            probes.extend({**labels, "tenant": pinned}
                          for labels in sets if "tenant" in labels)
        for labels in probes:
            if all(_matcher_matches_labels(m, labels) for m in targets):
                out.append((i, rule, labels))
                break
    return out


def assert_platform_alerts_not_tenant_silenceable(
        inhibit_rules: list[dict] | None,
        platform_label_sets: "tuple[dict, ...] | list[dict] | None" = None,
) -> None:
    """Fail-closed guard: raise ValueError if a tenant-triggered inhibit rule
    would suppress a platform self-monitoring alert. Run on the FINAL merged
    inhibit set at every render path, alongside the Watchdog guard."""
    offending = find_tenant_silenceable_platform_inhibits(
        inhibit_rules, platform_label_sets)
    if not offending:
        return
    details = "; ".join(
        f"inhibit_rules[{i}] target="
        f"{r.get('target_matchers', r.get('target_match', r.get('target_match_re')))}"
        f" suppresses {lbls.get('alertname')}"
        for i, r, lbls in offending)
    raise ValueError(
        "Platform-alert silencing invariant violated: tenant-triggered inhibit "
        f"rule(s) would suppress a platform self-monitoring alert ({details}). A "
        "tenant must not be able to mute the platform's own failure alerts. Fix: "
        f'add `{PLATFORM_ALERT_SOURCE_LABEL}!="{PLATFORM_ALERT_SOURCE_VALUE}"` to '
        "target_matchers (tenant alerts carry alert_source=\"tenant\" or no "
        "alert_source at all, and both still match while platform alerts are "
        "excluded), or narrow the target.")


class PlatformProbeSetUnverifiable(Exception):
    """#1533: the silencing invariant could not be VERIFIED, as opposed to
    being violated.

    The default probe set degraded to the built-in fallback, and an
    operator-supplied inhibit rule is tenant-triggered, so whether it silences
    a platform alert outside the fallback is unknown. "Could not verify" is
    exit 2 (no verdict, like no da-read to ask), not exit 1 (a verdict on
    the config) — so this is deliberately NOT a ``ValueError``: every render
    path turns ``ValueError`` from the invariant asserts into rc 1, and a
    subclass would be swallowed there.
    """


def _target_excludes_platform_alerts(rule: dict) -> bool:
    """True iff the target cannot reach a platform alert whatever the probe
    set holds.

    Two shapes:
    - a target matcher on ``alert_source`` rejects ``platform``. Every platform
      identity carries ``alert_source="platform"`` by construction (the
      derivation keeps only rules with that marker); this is also the fix the
      silencing violation message tells operators to write.
    - the target requires ``metric_group``. No shipped platform alert carries
      it (the generator's own rules rely on the same fact, and the repo's CI
      checks them against the full set), so this covers the generated rule
      and any operator rule gated the same way, on both render paths. (A
      copy of the dedup rule in a base is refused before this is asked —
      ``_grar_render.assert_base_has_no_dedup_rule``, #3899.)
    """
    targets = _inhibit_target_matchers(rule) or []
    if _matchers_gate_label_present(targets, "metric_group"):
        return True
    for matcher in targets:
        parsed = _INHIBIT_MATCHER_RE.match(matcher)
        if (parsed and parsed.group(1) == PLATFORM_ALERT_SOURCE_LABEL
                and not _matcher_matches_labels(
                    matcher, {PLATFORM_ALERT_SOURCE_LABEL:
                              PLATFORM_ALERT_SOURCE_VALUE})):
            return True
    return False


def find_unverifiable_tenant_triggered_inhibits(
        inhibit_rules: list[dict] | None,
        exempt: "list[dict] | tuple" = ()) -> list[int]:
    """Indexes of tenant-triggered inhibit rules the probe set cannot vouch for.

    Empty unless :func:`probe_set_is_degraded`. *exempt* are rules (matched by
    identity, not equality) the caller knows are code-shaped — the generator's
    own output, verified against the FULL set by the repo's CI — so only
    operator-supplied rules (a base config, the cluster's existing config) are
    judged. "Tenant-triggered" is the predicate
    :func:`find_tenant_silenceable_platform_inhibits` uses: the source
    matchers presence-gate ``tenant``. A rule whose target excludes
    ``alert_source="platform"`` is skipped: no probe set is needed to know it
    cannot reach a platform alert.
    """
    if not probe_set_is_degraded():
        return []
    exempt_ids = {id(r) for r in exempt}
    out: list[int] = []
    for i, rule in enumerate(inhibit_rules or []):
        if not isinstance(rule, dict) or id(rule) in exempt_ids:
            continue
        sources = _inhibit_side_matchers(rule, "source")
        if (sources and _matchers_gate_label_present(sources, "tenant")
                and not _target_excludes_platform_alerts(rule)):
            out.append(i)
    return out


def assert_tenant_inhibits_verifiable(
        inhibit_rules: list[dict] | None,
        exempt: "list[dict] | tuple" = ()) -> None:
    """Raise :class:`PlatformProbeSetUnverifiable` when the probe set degraded
    and an operator-supplied tenant-triggered inhibit rule is present (#1533).

    Run AFTER :func:`assert_platform_alerts_not_tenant_silenceable` on the
    same final set: a violation the fallback can still see is a verdict (rc
    1) and outranks "could not verify" (rc 2).
    """
    unverifiable = find_unverifiable_tenant_triggered_inhibits(
        inhibit_rules, exempt)
    if not unverifiable:
        return
    indexes = ", ".join(f"inhibit_rules[{i}]" for i in unverifiable)
    raise PlatformProbeSetUnverifiable(
        "Platform-alert silencing invariant could NOT be verified: the "
        "platform alert identity probe set is degraded "
        f"({probe_set_degraded_reason()}), and operator-supplied "
        f"tenant-triggered rule(s) {indexes} may suppress a platform "
        "self-monitoring alert it could not see. Fix: make "
        f"{_PLATFORM_RULES_BASENAME} reachable and intact (beside this tool, or "
        "under the checkout's k8s/03-monitoring/) and re-run, or remove those "
        "rules from the base / cluster config.")


# One line on purpose: validate-config prints row details through a sanitiser
# that turns control characters (newlines included) into `?`.
_POLICY_KEY_REMEDY = (
    "To allow every webhook domain on purpose, write `allowed_domains: []`; "
    "to restrict, list the patterns under `allowed_domains:`. A custom-rule lint "
    "policy is another file (`validate-config --lint-policy`, `lint --policy`). "
    "Do not drop the flag to clear this error: that turns the webhook domain "
    "allowlist off.")

#: The line after every refusal of the --policy FILE itself (#3797: the
#: declaration's, `add_input(remedy=...)`) — a path, its bytes, its YAML.
POLICY_INPUT_REMEDY = {
    "en": ("--policy takes a PATH to the deployment policy YAML (an `allowed_domains:` "
           "list; `allowed_domains: []` for no constraint). Do not drop the flag to "
           "clear this error: that turns the webhook domain allowlist off, which is "
           "what this error exists to stop."),
    "zh": ("--policy 要的是部署端 policy YAML 的路徑（`allowed_domains:` 清單；不限制請寫 "
           "`allowed_domains: []`）。不要靠拿掉旗標轉綠：那等於關掉 webhook 網域白名單，"
           "正是這個錯誤要擋的事。"),
}


class PolicyInputError(ValueError):
    """`--policy` was supplied but the value cannot serve as a policy.

    A dedicated subclass rather than a bare ``ValueError`` because two callers
    in validate_config.py already wrap unrelated regions in ``except
    ValueError``; a bare raise here would be swallowed by whichever of those
    happens to grow to enclose the call.
    """


class PolicyVersionError(PolicyInputError):
    """The --policy file is usable, but names a ``min_generator_version``
    this generator does not meet (ADR-203 §6): a caller error whose fix is
    the da-tools version, not the file (#3142)."""


class PolicyDocument(NamedTuple):
    """What the generator reads from a ``--policy`` file."""

    allowed_domains: list[str]
    #: ``X.Y.Z`` or None (key absent). #2901, ADR-203 §6: the oldest
    #: generator this deployment accepts. Read from the ``--policy`` file
    #: only — never from a policy file inside conf.d, which anyone who can
    #: write to the repo could use to make the generator container unusable.
    min_generator_version: str | None
    #: #1560: ``{alias: SharedSecret}`` — the shared Secrets a receiver may
    #: reference as ``{secret: {shared: <alias>, key}}``, and on which
    #: fields. Empty (key absent): no shared reference is accepted. Like
    #: ``allowed_domains``, only from the deployment ``--policy`` file: in
    #: conf.d a tenant could list any Secret.
    shared_secrets: Mapping[str, SharedSecret] = MappingProxyType({})


def _shared_secret_fields() -> frozenset[str]:
    """The values a ``shared_secrets`` entry may list under ``fields``: the
    full path of each ``CREDENTIAL_REF_SITES`` row (``site_path_text``:
    ``api_url``, ``http_config.basic_auth.password``,
    ``http_config.http_headers.*.secrets[]``) (#1560 ⑤-b, BREAKING: it was
    the top-level field name, so ``http_config`` opened all eight
    http_config rows at once). Which receiver may then use it on a row
    whose credential goes to a destination the receiver names is the
    generator's (``secret_binding_findings``)."""
    return shared_secret_field_texts()


# A Kubernetes object name (DNS-1123 subdomain), for a shared Secret's name.
_SECRET_NAME_RE = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*")


def _load_shared_secrets(data: dict, policy_path: str) -> Mapping[str, SharedSecret]:
    """#1560: the ``shared_secrets`` of a policy document, or a
    PolicyInputError naming what makes it unusable. ⛔ Fail closed like the
    rest of the file: an entry that cannot be read is an unusable policy,
    never a silently dropped alias (a dropped alias only refuses receivers,
    but an entry read loosely — a string ``fields`` iterated per letter —
    would admit what its author did not list).

    Shape::

        shared_secrets:
          corp-slack: {secret: corp-alerting, fields: [api_url, webhook_url, url]}
          corp-smtp: {secret: corp-smtp, fields: [auth_password]}
          corp-hook: {secret: corp-hook, fields: [http_config.basic_auth.password]}

    Each ``fields`` value is a full row path (``_shared_secret_fields``);
    a bare ``http_config`` (the spelling before #1560 ⑤-b) names no row and
    makes the policy unusable, with the paths it may have meant.
    """
    raw = data.get("shared_secrets")
    if raw is None:
        return MappingProxyType({})
    where = f"--policy: `shared_secrets` in {policy_path!r}"
    if not isinstance(raw, dict):
        raise PolicyInputError(
            f"{where} is {type(raw).__name__}, expected a mapping of alias → "
            "{secret: <Secret name>, fields: [<receiver field path>, ...]}")
    alias_re, alias_max = secret_ref_rule()["shared"]
    allowed = _shared_secret_fields()
    out: dict[str, SharedSecret] = {}
    for alias, entry in raw.items():
        if (not isinstance(alias, str) or len(alias) > alias_max
                or alias_re.fullmatch(alias) is None):
            raise PolicyInputError(
                f"{where}: alias {alias!r} is not a DNS-1123 label (lowercase "
                f"letters, digits and '-', at most {alias_max})")
        if not isinstance(entry, dict) or set(entry) != {"secret", "fields"}:
            raise PolicyInputError(
                f"{where}: entry {alias!r} must be exactly "
                "{secret: <Secret name>, fields: [<receiver field path>, ...]}")
        name, fields = entry["secret"], entry["fields"]
        if (not isinstance(name, str) or len(name) > 253
                or _SECRET_NAME_RE.fullmatch(name) is None):
            raise PolicyInputError(
                f"{where}: entry {alias!r} secret {name!r} is not a Kubernetes "
                "Secret name (DNS-1123 subdomain)")
        if name.startswith(OWN_NAME_PREFIX):
            raise PolicyInputError(
                f"{where}: entry {alias!r} secret {name!r} starts with "
                f"{OWN_NAME_PREFIX!r}, the prefix of the tenants' own Secrets "
                f"({OWN_NAME_PREFIX}<tenant>); a shared Secret may not take a "
                "name a tenant's own Secret can have")
        if (not isinstance(fields, list) or not fields
                or not all(isinstance(f, str) for f in fields)):
            raise PolicyInputError(
                f"{where}: entry {alias!r} fields must be a non-empty list of "
                f"receiver field paths (of {', '.join(sorted(allowed))})")
        bad = sorted(set(fields) - allowed)
        if bad:
            # #1560 ⑤-b: the top-level spelling `http_config` named eight
            # rows at once; it names none now — say which paths it may mean.
            meant = sorted(f for f in allowed
                           if any(f.startswith(b + ".") for b in bad))
            why = (f" — a field is a full path now; under {bad} the paths are "
                   f"{', '.join(meant)}" if meant else "")
            raise PolicyInputError(
                f"{where}: entry {alias!r} lists {bad} under fields; only "
                f"{', '.join(sorted(allowed))} may use a shared Secret{why}")
        out[alias] = SharedSecret(name, frozenset(fields))
    return MappingProxyType(out)


# #2901: exactly three dot-separated numbers — no `v`, no pre-release.
_MIN_GENERATOR_VERSION_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
_OWN_VERSION_RE = re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)(-.+)?")


def generator_version_problem(own: str | None, minimum: str | None) -> str | None:
    """Why a generator of version *own* must not judge under a policy whose
    ``min_generator_version`` is *minimum*, or None when it may.

    *own* is ``da_tools_version()`` (None when unreadable). A pre-release
    (``3.0.0-rc1``) is older than its release, as in semver. An unreadable
    own version cannot be shown to be new enough, so it refuses.
    """
    if minimum is None:
        return None
    want = tuple(int(x) for x in minimum.split("."))
    remedy = (f"raise the da-tools version this generator runs from (the "
              f"image tag) to {minimum} or later")
    m = _OWN_VERSION_RE.fullmatch(own or "")
    if m is None:
        return (f"the policy requires generator version {minimum} or later "
                f"(min_generator_version), and this generator's own version "
                f"could not be read ({own!r}) — {remedy}")
    have = tuple(int(x) for x in m.group(1, 2, 3))
    if have > want or (have == want and m.group(4) is None):
        return None
    return (f"this generator is da-tools {own}, older than the policy's "
            f"min_generator_version {minimum} — {remedy}")


# ── What every tool taking the deployment --policy says about it (#3142);
# the resolver itself is resolve_policy, below.

POLICY_HELP = {
    "en": ("Deployment policy YAML (the file generate-routes takes): its "
           "allowed_domains refuse receivers whose host is outside it, its "
           "min_generator_version refuses an older generator, its shared_secrets "
           "name the shared Secrets; any other key is refused (the custom-rule lint "
           "policy is another file). Without it the allowlist is not applied"),
    "zh": ("部署端 policy YAML（與 generate-routes 同一份）：host 不在 "
           "allowed_domains 內的 receiver 被拒收；比 min_generator_version "
           "舊的產生器拒絕判定；shared_secrets 列共用的 Secret；其他鍵一律拒收"
           "（custom rule lint 的 policy 是另一份檔）。沒帶時不套用 allowlist"),
}

#: printed (stderr) by test-notification / explain-route run without --policy
#: (the exit code is unchanged); for the CI tools the CI template says it.
POLICY_NOT_APPLIED_NOTICE = (
    "NOTICE: no --policy given: the deployment policy's webhook domain "
    "allowlist (allowed_domains) is not applied, so a receiver it refuses is "
    "treated as allowed here. Pass the deployment policy file with --policy.")

#: what to do about a receiver the allowlist refuses.
POLICY_REFUSAL_REMEDY = (
    "Add the receiver's host to `allowed_domains` in the --policy file, or "
    "correct the receiver URL (the tenant's `_routing`, or the platform's "
    "`_routing_enforced`; see docs/cli-reference.md § validate-config).")

#: what to do about a policy whose min_generator_version this generator
#: does not meet (PolicyVersionError): the file itself is usable.
POLICY_VERSION_REMEDY = (
    "Run a da-tools at least as new as the policy's `min_generator_version` "
    "(raise the image tag); the --policy file itself is usable, and lowering "
    "its minimum means judging by rules its author did not mean.")

#: the `kind` of the finding that drops a receiver for the allowlist.
POLICY_REFUSAL_KIND = "receiver_domain_not_allowed"


#: The deployment policy as a declared input reads it (#3797): a YAML
#: mapping. An empty file is refused there (no document is not "no
#: constraint", #1649); what the mapping holds is `policy_document`'s.
POLICY_DOCUMENT = _lib_input.Document("yaml", dict)

#: The keys of the deployment policy (`policy_document`); any other key is
#: refused (#3797).
POLICY_KEYS = frozenset({"allowed_domains", "min_generator_version", "shared_secrets"})


def _lint_policy_keys() -> frozenset:
    """The custom-rule lint policy's keys (lint_custom_rules.POLICY_KEYS),
    for the hint when one is given as the deployment policy."""
    from lint_custom_rules import POLICY_KEYS as lint_keys  # noqa: PLC0415
    return lint_keys


def load_policy(policy_path: str | None) -> list[str]:
    """``load_policy_document(policy_path).allowed_domains``."""
    return load_policy_document(policy_path).allowed_domains


def load_policy_document(policy_path: str | None) -> PolicyDocument:
    """Load policy YAML: allowed_domains list (may be empty) and the
    optional ``min_generator_version`` (#2901), from ONE parse.

    ``min_generator_version`` must be a string ``X.Y.Z``; anything else (a
    number, ``v1.2.3``, a pre-release, an empty value) makes the file
    unusable — a PolicyInputError, like every other unusable shape below.

    ⛔ Omitting ``--policy`` and supplying an unusable one are DIFFERENT
    outcomes. Until #1556 both returned ``[]``, so a customer following the
    documented example — ``--policy "webhook.company.com,slack.com"``, which
    names domains rather than a file — got the webhook domain allowlist
    silently switched off while the run printed ``[PASS] policy`` and exited 0.
    dev-rules #13 puts "檔案/路徑不存在" and "malformed 輸入" in
    EXIT_CALLER_ERROR, so a supplied-but-unusable value now raises and the
    callers turn that into exit 2.

    ⛔ The CONTENT axis (#1649). A file that reads and parses can still
    leave the allowlist with nothing in it, and before #1649 six such inputs
    returned ``[]`` — "no constraint" — at exit 0 with ``[PASS] policy``:
    a 0-byte file, a whitespace-only file, a comment-only file, the key
    absent, the key misspelled (``allowed_domain:``), and a list whose
    entries are all non-strings. A truncated ``kubectl cp``, an empty
    ConfigMap key and one missing ``s`` all landed there.

    The line is drawn on whether the KEY is present, because that is what an
    operator writes to say "no constraint" and what none of those six do:

        no constraint (3)    no --policy at all
                             allowed_domains: []
                             allowed_domains:        (empty value)
        caller error         no YAML document (empty / whitespace /
                               comments only)
                             no `allowed_domains` key (a near-miss spelling
                               is named in the message)
                             any entry that is not a string

    ⚠️ The same file is often also a lint policy (`validate-config --policy`
    hands it to ``lint_custom_rules`` too, and the governance doc's template
    carries only lint keys). Such a file now needs an explicit
    ``allowed_domains: []`` to keep meaning "no domain constraint"; the
    error says so.
    """
    # ⛔ `is None`, not `not policy_path`. An empty string is SUPPLIED — it is
    # what an unset shell variable expands to — and the falsy test routed it
    # into the omitted branch, switching the webhook domain allowlist off at
    # exit 0. Same split as #1616's --base-config.
    if policy_path is None:
        return PolicyDocument([], None)
    # #3797: the one reading of a document file (`_lib_input`: the path, the
    # bytes, strict UTF-8, the strict YAML loader — a key given twice is
    # refused, #4064 — a mapping at the top) — the
    # same a tool's declared --policy (POLICY_DOCUMENT) gets; this by-path
    # entry is generator-service's, which re-reads the policy per request.
    import _lib_input  # noqa: PLC0415
    from _lib_exitcodes import CallerError  # noqa: PLC0415
    args = argparse.Namespace()
    from _lib_exitcodes import ToolArgumentParser  # noqa: PLC0415  (#4056)
    parser = ToolArgumentParser(add_help=False)
    _lib_input.add_input(parser, "--policy", decode=POLICY_DOCUMENT, remedy=POLICY_INPUT_REMEDY)
    try:  # `--policy=<path>`: a path that starts with "-" is the value, not a flag
        data = _lib_input.document(parser.parse_args([f"--policy={policy_path}"], args),
                                   "policy", lang="en")
    except CallerError as exc:
        # One line: generator-service answers it as one (and validate-config's
        # row sanitiser turned a newline into `?`); the remedy follows the
        # refusal on the same line.
        raise PolicyInputError(" ".join(str(exc).split("\n  "))) from exc
    return policy_document(data, policy_path)




def _refuse_unknown_keys(data: dict, policy_path: str) -> None:
    """⛔ A key this policy does not have is refused (#3797): the file is the
    deployment policy and nothing else — a lint policy key here was
    silently unused, so `validate-config` linted by the built-in policy. A
    near-miss of ``allowed_domains`` is named before this (its own hint)."""
    unknown = sorted(str(k) for k in data if k not in POLICY_KEYS)
    if unknown:
        lint = [k for k in unknown if k in _lint_policy_keys()]
        hint = (f" {', '.join(lint)} belong{'s' if len(lint) == 1 else ''} to the "
                "custom-rule lint policy: give that file to `validate-config "
                "--lint-policy` (or `lint --policy`), not to --policy." if lint else "")
        raise PolicyInputError(
            f"--policy: {policy_path!r} has key(s) the deployment policy does not have: "
            f"{', '.join(unknown)} (it has {', '.join(sorted(POLICY_KEYS))}).{hint}")


def policy_document(data: dict, policy_path: str) -> PolicyDocument:
    """The deployment policy in *data* — the mapping `_lib_input.document`
    read from the file at *policy_path* (`POLICY_DOCUMENT`) — or a
    PolicyInputError naming what makes it unusable (the rules above, and
    a key the policy does not have, ``_refuse_unknown_keys``)."""
    if "allowed_domains" not in data:
        # ⛔ Only allow-list spellings are offered: `disallowed_domains` /
        # `blocked_domains` are close by edit distance but mean the opposite,
        # and renaming one per the hint would turn a block list into an
        # allow list.
        near = difflib.get_close_matches(
            "allowed_domains",
            [str(k) for k in data
             if "allow" in str(k).lower() and "disallow" not in str(k).lower()],
            n=1, cutoff=0.8)
        hint = (f" (found `{near[0]}` — did you mean `allowed_domains`?)"
                if near else "")
        if not near:
            _refuse_unknown_keys(data, policy_path)
        raise PolicyInputError(
            f"--policy: {policy_path!r} has no `allowed_domains` key{hint}. "
            f"{_POLICY_KEY_REMEDY}")
    _refuse_unknown_keys(data, policy_path)
    domains = data["allowed_domains"]
    # ⛔ `allowed_domains:` with nothing under it is YAML for an empty value,
    # and it means the same thing as `allowed_domains: []` and as omitting the
    # key: no constraint. An earlier cut of this function raised on it — a
    # REGRESSION against origin/main, and reproducible on this repo's own
    # `.github/deployment-policy.yaml` by commenting the entries out during a
    # migration. Worse, the cheapest way to clear that red was to delete the
    # `allowed_domains:` line too, which lands exactly on the silent-off state
    # #1556 exists to abolish. Only a value that is neither a list nor empty
    # is a caller error, because that one cannot be read as "no constraint".
    if domains is None:
        domains = []
    if not isinstance(domains, list):
        raise PolicyInputError(
            f"--policy: `allowed_domains` in {policy_path!r} is "
            f"{type(domains).__name__}, expected a list (or empty for "
            f"no constraint)")
    # ⛔ Not silently filtered: a list of only non-strings filtered down to
    # `[]`, which is "no constraint" (#1649).
    bad = [d for d in domains if not isinstance(d, str)]
    if bad:
        raise PolicyInputError(
            f"--policy: `allowed_domains` in {policy_path!r} holds non-string "
            f"entries {bad!r}; quote each domain pattern")
    minimum = data.get("min_generator_version")
    if "min_generator_version" in data and not (
            isinstance(minimum, str)
            and _MIN_GENERATOR_VERSION_RE.fullmatch(minimum)):
        raise PolicyInputError(
            f"--policy: `min_generator_version` in {policy_path!r} is "
            f"{minimum!r}, expected a quoted version \"X.Y.Z\" (for example "
            f"\"2.9.0\"); remove the key to accept any generator version")
    return PolicyDocument(list(domains), minimum,
                          _load_shared_secrets(data, policy_path))


def _validate_profile_refs(parsed: dict) -> list[str]:
    """Validate that _routing_profile references point to existing profiles.

    v2.1.0 ADR-104.
    Returns list of warning messages.
    """
    warnings: list[str] = []
    refs = parsed.get("tenant_profile_refs", {})
    tenant_dirs = parsed.get("tenant_dirs", {})
    origin = parsed.get("routing_profile_origin", {})
    for tenant, profile_name in sorted(refs.items()):
        # #2326: a profile is visible from its own directory level down, so
        # "unknown" is judged against what THIS tenant's chain can see.
        visible = visible_routing_profiles(
            parsed, tenant_dirs.get(tenant, ROOT_LEVEL))
        if profile_name not in visible:
            where = origin.get(profile_name)
            extra = (f" (a profile of that name is defined in {shown_file(where)}, which "
                     f"is not on this tenant's directory chain — a profile is "
                     f"visible only to tenants at its own level or below)"
                     if where else "")
            # Blocking under --validate: the reference is dropped, so the
            # tenant's alerts fall to the inherited route, or to none.
            warnings.append(skipped_entry_warning(
                f"  WARN: {tenant}: _routing_profile references unknown "
                f"profile '{shown_key(profile_name)}'{extra}",
                kind="unknown_routing_profile", tenant=tenant,
                field="_routing_profile"))
    return warnings


# ── The deployment policy, one resolver for every tool that takes it (#3142)
#
# generate-routes, validate-config, test-notification and explain-route judge
# receivers by the same `--policy` file: the flag, its reading
# (`load_policy_document`), the generator-version gate (ADR-203 §6) and the
# words they print are defined here once, so no tool reads it its own way.
# generator-service is not a caller: it reads the file per judgement and
# answers 503 (ADR-203 §5).

def da_tools_version() -> str | None:
    """The da-tools release this generator ships in, or None if unreadable.

    The image's flat layout puts ``VERSION`` beside this file
    (``/opt/da-tools``); the repo keeps it at ``components/da-tools/app``.
    Shared with `da-tools init`, which pins the image it writes to the same
    value (#2900), so the two cannot disagree about which release they are.
    """
    return read_shipped_da_tools_version(_THIS_DIR)


class ResolvedPolicy(NamedTuple):
    """The deployment policy a run judges under. ``path`` None = no
    ``--policy``: nothing is applied (``allowed_domains`` None)."""

    path: str | None
    allowed_domains: list[str] | None
    min_generator_version: str | None
    #: #1560: the policy's ``shared_secrets`` (empty: none, or no policy).
    shared_secrets: Mapping[str, SharedSecret] = MappingProxyType({})

    @property
    def applied(self) -> bool:
        return self.path is not None

    def secret_binding(self, mount_root: str = DEFAULT_MOUNT_ROOT) -> SecretBinding:
        """#1560: what the route builders bind Secret references with —
        this policy's ``shared_secrets`` and *mount_root*."""
        return SecretBinding(mount_root, self.shared_secrets)


def add_policy_argument(parser: argparse.ArgumentParser, *, lang: str = "en") -> None:
    """``--policy PATH``, the same flag on every tool that judges receivers:
    a declared document (#3797, `_lib_input`), read once by
    ``resolve_policy``."""
    _lib_input.add_input(parser, "--policy", decode=POLICY_DOCUMENT, metavar="PATH",
                         remedy=POLICY_INPUT_REMEDY,
                         help=POLICY_HELP.get(lang, POLICY_HELP["en"]))


def resolve_policy(args: argparse.Namespace, *, lang: str = "en") -> ResolvedPolicy:
    """The deployment policy ``--policy`` names (``add_policy_argument``);
    not given: nothing is applied.

    The file is judged and read once (`_lib_input.document`: a path that is
    no readable file, content that is not UTF-8 / YAML / a mapping —
    `CallerError`, rc 2 naming the flag). Raises ``PolicyInputError`` — the
    caller's exit 2 — when the mapping is not a usable policy
    (``policy_document``) or names a ``min_generator_version`` this generator
    does not meet (ADR-203 §6): judging under it would use rules its author
    did not mean. Nothing reads the file again: the run holds the policy.
    """
    data = _lib_input.document(args, "policy", lang=lang)
    if data is None:   # not given ("" is given, and refused by the declaration)
        return ResolvedPolicy(None, None, None)
    return _resolved(policy_document(data, args.policy), str(args.policy))


def resolve_policy_file(path: str) -> ResolvedPolicy:
    """``resolve_policy`` of the policy file at *path*, read here — a
    library caller's (validate-config's routes row in a test); a tool's
    ``--policy`` is the declared document ``resolve_policy`` reads."""
    return _resolved(load_policy_document(path), str(path))


def _resolved(doc: "PolicyDocument", path: str) -> ResolvedPolicy:
    """*doc* as the policy a run judges under: refused (``PolicyVersionError``)
    when it asks for a newer generator than this one."""
    too_old = generator_version_problem(da_tools_version(), doc.min_generator_version)
    if too_old is not None:
        raise PolicyVersionError(f"--policy: {too_old}")
    return ResolvedPolicy(path, doc.allowed_domains, doc.min_generator_version,
                          doc.shared_secrets)


def is_policy_refusal(finding: object) -> bool:
    """Whether *finding* is the allowlist dropping a receiver."""
    return getattr(finding, "kind", None) == POLICY_REFUSAL_KIND


def check_policy_scope(
    scope: str,
    domain_policies: dict,
    tenant_dirs: dict[str, str],
    *,
    source: str,
    strict: bool = False,
    policy_files: "dict[str, str] | None" = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    """#2326 (d): a subtree policy may name only tenants of its subtree.

    *scope* is the directory the policy file sits in (never the root: a
    root policy covers every tenant). A `tenants:` entry declared in a tenant
    file OUTSIDE that subtree is a finding — ERROR under ``--strict``, WARN
    otherwise — worded apart from "tenant not found": the tenant exists, the
    policy simply cannot reach it, so the entry is not enforced. A tenant no
    file declares is left to the lint that reports unknown tenants
    (``check_routing_profiles``), as for a root policy.

    *policy_files* (#2766) maps a domain to the file that declares it, for
    the finding's ``file``; a domain it does not name gets None.

    Returns ``(messages, [(domain, tenant), ...])``.
    """
    messages: list[str] = []
    rows: list[tuple[str, str]] = []
    # Same two spellings as check_domain_policies' (the --strict consumers
    # select on POLICY_ERROR_PREFIX).
    severity = (POLICY_ERROR_PREFIX if strict else "WARN:").rstrip(":")
    for name, policy in sorted(domain_policies.items()):
        if not isinstance(policy, dict):
            continue
        tenants = policy.get("tenants", [])
        if not isinstance(tenants, list):
            continue
        for t in tenants:
            if not isinstance(t, str):
                continue  # not a tenant id; check_domain_policies names it
            where = tenant_dirs.get(t)
            if where is None or level_contains(scope, where):
                continue
            rows.append((name, t))
            msg = (f"  {severity}: domain_policy '{shown_key(name)}' in {source} names "
                   f"tenant '{t}', which lives outside this policy's subtree "
                   f"{shown_file(scope)}/ (its file is in "
                   f"{'the conf.d root' if where == ROOT_LEVEL else shown_file(where) + '/'})"
                   f" — a policy below the conf.d root applies only to the "
                   f"tenants in its own subtree, so this entry is NOT enforced")
            if strict:
                msg += (f" — fix: move the entry to a _domain_policy.yaml at "
                        f"or above the tenant's directory, or drop '{t}' from "
                        f"this policy")
            # #2766: the tree record's kind for the same entry.
            messages.append(Finding(
                msg, kind="domain_policy_out_of_scope", blocks="strict",
                tenant=t, policy=key_segment(name), file=(policy_files or {}).get(name),
                field=f"domain_policies.{key_segment(name)}.tenants"))
    return messages, rows


# ── ADR-104 --strict: blocking-error prefix (single source of truth) ──
# Consumers (generate_alertmanager_routes._policy_errors, validate_config)
# match warning-stream lines on this prefix to decide blocking. A pin test
# in tests/ops/test_generate_alertmanager_routes.py asserts no other
# _grar_* source can emit this prefix into the validate warning stream.
POLICY_ERROR_PREFIX = "ERROR:"
# #2490: the same findings without --strict. check_domain_policies starts
# every finding with "domain_policy '<name>'", so a lenient one is this.
# Non-blocking; validate-config uses it only to pick the advice line.
POLICY_WARN_PREFIX = "WARN: domain_policy "

# ── #2279: two generated receivers with one name (blocking in EVERY mode) ──
# Alertmanager refuses a config whose receivers repeat a name, and the tenant
# id has no character set that would make the generated names collision-free
# (`tenant-<t>` for t = `a-route-0` is `tenant-a-route-0`, the name of tenant
# `a`'s routes[0] receiver). ⛔ Deliberately NOT `POLICY_ERROR_PREFIX`: that
# prefix means "an ADR-104 domain-policy finding escalated by --strict", and a
# duplicate name is neither — it blocks with or without --strict. And not a
# `WARN … skipping` line either: nothing was skipped, both receivers are still
# in the list, so wording it as a skip would describe a run that did not happen.
RECEIVER_NAME_COLLISION_PREFIX = "ERROR (duplicate receiver name):"


def is_receiver_name_collision(line: str) -> bool:
    """True for a #2279 duplicate-receiver-name line in the warning stream."""
    return line.lstrip().startswith(RECEIVER_NAME_COLLISION_PREFIX)


# ── #2326: a conf.d tree the routing plane refuses (blocking in EVERY mode) ─
# ADR-201 §9: `_routing_enforced` below the root, a
# `receiver` / `overrides` written as null in a subdirectory level's
# `_routing_defaults`, one routing-profile name defined in two files. (One
# tenant id declared in two files is `DUPLICATE_TENANT_PREFIX` below, #2315 —
# not a warning-stream line.) The generator exits EXIT_CALLER_ERROR
# before anything is rendered, and validate-config's routes row, which is
# `--validate`, FAILs with it. Not `POLICY_ERROR_PREFIX` — none of these
# is a domain-policy finding, and none waits for --strict.
ROUTING_TREE_ERROR_PREFIX = "ERROR (routing tree):"


def is_routing_tree_error(line: str) -> bool:
    """True for a #2326 routing-tree line in the warning stream."""
    return line.lstrip().startswith(ROUTING_TREE_ERROR_PREFIX)


# ── #2906: a boolean / enum field of the wrong type or an unknown value ──
# (blocking in EVERY mode). `_routing_enforced.enabled`, a tenant's
# `_severity_dedup`, a domain policy's `require_critical_escalation`, a
# receiver's `send_resolved` / `require_tls` /
# `http_config.proxy_from_environment`: judged by type and value only
# (ADR-203 §2) — a string is never read as the boolean it spells. #3284:
# and a `group_by` that is not a list (`routing_block_group_by_type_errors`)
# — a string is never read as a one-label list. The
# generator exits EXIT_VIOLATION before anything is rendered
# (`_refuse_field_type_errors`), and validate-config's routes row, which is
# `--validate`, FAILs with it (#3284).
# Not `POLICY_ERROR_PREFIX`: it
# does not wait for --strict.
FIELD_TYPE_ERROR_PREFIX = "ERROR (field type):"


def is_field_type_error(line: str) -> bool:
    """True for a #2906 field-type line in the warning stream."""
    return line.lstrip().startswith(FIELD_TYPE_ERROR_PREFIX)


# ── #2315: one tenant id declared by two tenant files (blocking in EVERY mode) ──
# The exporter's walker refuses such a tree WHOLE (`*DuplicateTenantError`,
# pkg/config/tree_scan.go), and so does da-guard. This reader used to merge
# the two blocks key by key and route on whichever file sorted last, rc 0 —
# and da-guard does not run on a change to a tenant file, so nothing in CI
# said so. Not a warning-stream line: the record travels on `TenantTree`, and
# validate-config reports the same state through its own `tenant_uniqueness`
# row (the same scan), so its output is unchanged.
DUPLICATE_TENANT_PREFIX = "ERROR (duplicate tenant):"


def duplicate_tenant_errors(duplicates: "dict[str, list[str]]") -> list[str]:
    """One blocking line per tenant id that more than one tenant file declares.

    *duplicates* is ``_lib_confd.duplicate_declarations``' shape:
    ``{tenant_id: [file, file, ...]}``. Every declaring file is named, because
    which one owns the tenant is the operator's decision — removing the wrong
    one drops that file's overrides silently.
    """
    return [
        Finding(  # #2766: the tenant is the subject; several files, so no file
        # #3703: an id two files declare is whatever the author wrote.
        f"  {DUPLICATE_TENANT_PREFIX} tenant '{shown_key(str(tenant))}' is declared in "
        f"{len(files)} files: {', '.join(shown_file(f) for f in files)}. The threshold-exporter (and "
        "da-guard) reject the WHOLE config dir in this state, so every tenant "
        "loses alerting, not just this one. Which file owns the tenant is "
        "your decision (removing the wrong one drops its overrides "
        "silently): keep the tenant in exactly one file. If one of these "
        "files cannot be decoded by the threshold-exporter (da-guard exit 3), "
        "fix that file first.",
        kind="duplicate_tenant", blocks="always", tenant=tenant_id_field(tenant))
        for tenant, files in sorted(duplicates.items())
    ]


def blocking_generation_errors(warnings: list[str]) -> list[str]:
    """The lines of a generation warning stream that make ``--validate`` fail.

    ⛔ The ONE predicate for "this generation result is unusable", shared by
    ``generate_alertmanager_routes._validate_mode`` and validate-config's
    ``schema`` / ``routes`` rows. #2164 was two spellings of this predicate
    drifting apart (validate-config showed a WARN row at exit 0 while
    ``--validate`` failed); a new blocking category added to one copy only
    reopens exactly that. Seven categories today:

    * a config entry was dropped as unusable — a ``SkippedEntryWarning``,
      i.e. a line built by ``skipped_entry_warning`` (#2489). Decided by the
      line's TYPE, never by its text: the text carries the operator's values,
      and the substring test this replaced (``"WARN"`` and ``"skipping"``
      anywhere in the line) blocked a plain clamp WARN whose value was
      ``skipping``. ⛔ The type survives append / extend / list concatenation
      only — a caller that re-formats a line before passing it here turns a
      blocking line into a non-blocking one;
    * a config value was replaced as unusable — a ``ReplacedValueWarning``
      (#2490): a timing value Alertmanager cannot read, rendered as the
      platform default. Its own type, not ``SkippedEntryWarning``, because
      the entry is still rendered (explain-route must not list it as "not in
      effect"); decided by type, with the same caveat;
    * a key the generator does not read — an ``IgnoredKeyWarning`` (#2960):
      the block still renders, without the key; its own type for the same
      reason as ``ReplacedValueWarning``;
    * a duplicate generated receiver name (#2279);
    * a conf.d tree the routing plane refuses (#2326,
      ``ROUTING_TREE_ERROR_PREFIX``);
    * a boolean / enum field of the wrong type or an unknown value (#2906,
      ``FIELD_TYPE_ERROR_PREFIX``);
    * a credential a file writes out where the #1560 policy refuses it, or
      a receiver whose credentials cannot be judged — a ``CredentialRefusal``
      (``_grar_parse.credential_findings``, #1560 ⑤-b), decided by type.

    ADR-104 ``--strict`` policy errors are NOT in here: they are blocking only
    under ``--strict`` and each caller already selects them by
    ``POLICY_ERROR_PREFIX``.
    """
    return [w for w in warnings
            if isinstance(w, (SkippedEntryWarning, ReplacedValueWarning, IgnoredKeyWarning,
                              CredentialRefusal))
            or is_receiver_name_collision(w)
            or is_routing_tree_error(w)
            or is_field_type_error(w)]


def receiver_name_collisions(labelled: list[tuple[str, str]]) -> list[str]:
    """One blocking line per receiver name that more than one source generates.

    *labelled* is ``[(receiver_name, source), ...]`` in generation order;
    *source* names where the receiver came from, e.g. ``tenant 'a' routes[0]``.
    Every source of a repeated name is named, so the operator sees both sides
    without having to reverse-engineer them from the name — the name is the
    one thing that is ambiguous here.
    """
    by_name: dict[str, list[str]] = {}
    for name, source in labelled:
        by_name.setdefault(name, []).append(source)
    lines = []
    for name, sources in by_name.items():
        if len(sources) < 2:
            continue
        lines.append(unclassified(
            f"  {RECEIVER_NAME_COLLISION_PREFIX} receiver '{name}' is generated "
            f"by {' and by '.join(sources)}. Alertmanager refuses a config "
            "whose receivers repeat a name (and a merge that de-duplicates by "
            "name would silently keep only one of them). Rename one of the "
            "tenants, or remove one of the entries.", blocks="always"))
    return lines

# Prometheus/Go-style duration grammar for domain-policy checks: one or
# more <number><unit> tokens (multi-unit "1h30m", fractional "1.5h") or
# the bare literal "0". Signs are rejected — a negative duration is never
# a valid Alertmanager timing value.
_POLICY_DURATION_UNITS: dict[str, float] = {
    "ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3,
    "s": 1.0, "m": 60.0, "h": 3600.0,
    "d": 86400.0, "w": 604800.0, "y": 31536000.0,
}
_POLICY_DURATION_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?(?:ns|us|µs|ms|s|m|h|d|w|y))+$")
_POLICY_DURATION_TOKEN_RE = re.compile(
    r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h|d|w|y)")


def _parse_policy_duration(value: object) -> float | None:
    """Parse a domain policy's OWN bound (``max_repeat_interval`` /
    ``min_group_wait``); None if invalid.

    Unlike the shared single-unit ``parse_duration_seconds`` (deliberately
    left untouched — other tools' CLI arguments use it), this parser accepts
    Prometheus/Go multi-unit forms ("1h30m") and fractional units ("1.5h"),
    and explicitly rejects negative values. Bare non-negative numbers are
    treated as seconds (matching the legacy parser's int/float handling).
    #2490: the TENANT's value it is compared with is read by
    ``am_duration_seconds`` instead — that value goes to Alertmanager, a
    policy bound never does (domain-policy.schema.json).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s == "0":
        return 0.0
    if not _POLICY_DURATION_RE.match(s):
        return None
    return sum(float(num) * _POLICY_DURATION_UNITS[unit]
               for num, unit in _POLICY_DURATION_TOKEN_RE.findall(s))


def _rendered_duration(value: object) -> float | None:
    """Seconds Alertmanager reads from a tenant timing value; None if it
    refuses it (#2490). Read the way ``_grar_merge._apply_timing_params``
    reads it — its ``str()`` — so a bare ``0`` is ``"0"`` and a bare ``30``
    has no unit; the strict domain-policy check judges the value the
    generator hands Alertmanager, not a more lenient reading of it.
    """
    return am_duration_seconds(value if isinstance(value, str) else str(value))


def _timing_bound_violations(
        policy_name: str, subject: str, rc: dict,
        max_repeat: object, max_sec: float | None,
        min_group_wait: object, min_sec: float | None,
        src, who) -> list[tuple[str, str, str]]:
    """``(key, finding, fix hint)`` per timing bound one route breaks (#2490;
    *key* — ``repeat_interval`` / ``group_wait`` — since #2766, for the
    finding's ``field``).

    The ONE comparison behind a domain policy's ``max_repeat_interval`` /
    ``min_group_wait``, called by ``check_domain_policies`` in BOTH modes —
    the caller only picks the level (strict: ``ERROR`` + hint, blocking;
    lenient: ``WARN``). The policy bound is ``_parse_policy_duration``'s
    (*max_sec* / *min_sec*; None = not constrained or unreadable, which strict
    reports on its own), the route's value ``_rendered_duration`` — what the
    generator hands Alertmanager. A key that is absent or null is not
    checked; a present value Alertmanager refuses (``True``, a bare
    ``90000``, ``1.5h``) is reported as not a valid duration. *src* / *who*
    are the caller's value-origin and fix-target texts for a key.
    """
    out: list[tuple[str, str, str]] = []
    checks = (
        ("repeat_interval", max_repeat, max_sec, "max", "exceeds max",
         lambda v, b: v > b,
         "'30m' or '1h30m'",
         lambda raw: (f"lower {who('repeat_interval')} repeat_interval to "
                      f"{scalar_text(raw)} or less, or raise the policy's "
                      f"max_repeat_interval")),
        ("group_wait", min_group_wait, min_sec, "minimum", "below minimum",
         lambda v, b: v < b,
         "'30s' or '1m30s'",
         lambda raw: (f"raise {who('group_wait')} group_wait to "
                      f"{scalar_text(raw)} or more, or lower the policy's "
                      f"min_group_wait")),
    )
    for key, raw, bound, noun, verb, breaks, example, fix in checks:
        if bound is None:
            continue
        value = rc.get(key)
        if value is None:
            continue
        sec = _rendered_duration(value)
        if sec is None:
            out.append((
                key,
                f"domain_policy '{shown_key(policy_name)}', {subject}: {key} "
                f"{scalar_text(value)}{src(key)} is not a valid duration "
                f"— cannot check against {noun} {scalar_text(raw)}",
                f"use Alertmanager duration syntax such as {example} "
                "(whole numbers, units largest first)"))
        elif breaks(sec, bound):
            out.append((
                key,
                f"domain_policy '{shown_key(policy_name)}', {subject}: {key} "
                f"{scalar_text(value)}{src(key)} {verb} {scalar_text(raw)}",
                fix(raw)))
    return out


# ── ADR-104 label-match `routes` entries (#2245) ──
# Keys a `routes` entry may carry. Anything else (`continue`, `match_re`,
# `matchers`, a typo) changes what the author expects the route to do, and
# the generator does not render it — so the entry is skipped LOUDLY instead
# of being rendered as something narrower or broader than written.
ROUTE_ENTRY_KEYS = frozenset({"match", "receiver", "group_by", *TIMING_KEYS})

# ── #2960: the keys each routing block is read for ──
# What the generator reads, per block. Anything else in the block is rendered
# as if it were absent — `continue`, `mute_time_intervals`, a typo — so it is
# named (`IgnoredKeyWarning`, blocking under `--validate`). These sets are the
# generator's reads; the JSON schemas are pinned to them
# (tests/ops/test_routing_ignored_keys.py), not the other way round, and
# tests/shared/routing_ignored_keys_cases.json pins them by example.
# `http_config` is NOT looked into: it is passed to Alertmanager as written, so
# a key there is Alertmanager's loader's to refuse.
_TIMING_KEYS = frozenset(TIMING_KEYS)
ROUTING_BLOCK_KEYS = frozenset({"receiver", "group_by", "overrides", "routes"}) | _TIMING_KEYS
# `routes` is read here only to be refused with its own line (#2245).
ROUTING_DEFAULTS_KEYS = ROUTING_BLOCK_KEYS
OVERRIDE_ENTRY_KEYS = frozenset({"alertname", "metric_group", "receiver", "group_by"}) | _TIMING_KEYS
ROUTING_ENFORCED_KEYS = frozenset({"enabled", "receiver", "match", "group_by"}) | _TIMING_KEYS

# Alertmanager route fields a reader may expect to pass through.
_AM_ROUTE_FIELDS = frozenset({"continue", "matchers", "match", "match_re",
                              "mute_time_intervals", "active_time_intervals"})


def receiver_keys(rtype: str) -> frozenset[str] | None:
    """The keys a receiver of *rtype* is read for; None for an unknown type
    (`unknown_receiver_type` already names it). Rocketchat's `metadata`
    fields are accepted and documented as not passed to Alertmanager."""
    spec = RECEIVER_TYPES.get(rtype)
    if spec is None:
        return None
    keys = {"type", *spec.get("required", ()), *spec.get("optional", ()),
            *spec.get("metadata", ())}
    for group in spec.get("exactly_one_of", ()):
        keys.update(group)
    return frozenset(keys)


def _ignored_hint(key: str, allowed: frozenset[str], in_override: bool) -> str:
    if in_override and key in ("match", "matchers", "match_re"):
        return "an override matches by 'alertname' or 'metric_group'"
    if key in _AM_ROUTE_FIELDS:
        return "an Alertmanager route field the generator does not render"
    close = difflib.get_close_matches(key, sorted(allowed), n=1, cutoff=0.8)
    if close:
        return f"did you mean '{close[0]}'?"
    return f"read here: {sorted(allowed)}"


def ignored_routing_keys(obj: object, *, block: str, where: str,
                         field_prefix: str = "", tenant: str | None = None,
                         file: str | None = None) -> list[IgnoredKeyWarning]:
    """One `IgnoredKeyWarning` per key *block* carries that the generator
    does not read (#2960), looking into its receiver, `overrides` entries and
    the receivers of `routes` entries; *obj* is the block as read.

    *where* names the block in the message without its file (`file`, when
    given, is appended after the path).
    *block* is ``routing`` (a tenant `_routing`, a routing profile),
    ``routing_defaults`` or ``routing_enforced``. *where* names the block in
    the message; *field_prefix* is prepended to each finding's ``field``.
    The loader reads every key as its source text (so `1:` / `on:` are
    named) and drops a null key's pair; a non-string key reaching here anyway
    is passed over. A value of the wrong
    shape is other checks' to name.
    """
    allowed = {"routing": ROUTING_BLOCK_KEYS, "routing_defaults": ROUTING_DEFAULTS_KEYS,
               "routing_enforced": ROUTING_ENFORCED_KEYS}[block]
    out: list[IgnoredKeyWarning] = []
    # The file goes after the path: `_routing_defaults.overrides[0] in
    # _defaults.yaml`, never `… in _defaults.yaml.overrides[0]`.
    in_file = f" in {shown_file(file)}" if file else ""

    def check(obj: dict, keys: frozenset[str], label: str, path: str,
              in_override: bool = False) -> None:
        for key in sorted(k for k in obj if isinstance(k, str) and k not in keys):
            out.append(ignored_key_warning(
                f"  WARN: {label}{in_file}: '{shown_key(key)}' is not read by the route generator "
                f"({_ignored_hint(key, keys, in_override)}); the rest is rendered as if "
                f"it were absent", kind="routing_key_ignored", tenant=tenant, file=file,
                field=f"{path}{key_segment(key)}"))

    def check_receiver(recv: object, label: str, path: str) -> None:
        if not isinstance(recv, dict):
            return
        keys = receiver_keys(receiver_type(recv))
        if keys is not None:
            check(recv, keys, f"{label}.receiver", f"{path}receiver.")

    if not isinstance(obj, dict):
        return out
    check(obj, allowed, where, field_prefix)
    check_receiver(obj.get("receiver"), where, field_prefix)
    overrides = obj.get("overrides")
    if block != "routing_enforced" and isinstance(overrides, list):
        for i, entry in enumerate(overrides):
            if isinstance(entry, dict):
                label, path = f"{where}.overrides[{i}]", f"{field_prefix}overrides[{i}]."
                check(entry, OVERRIDE_ENTRY_KEYS, label, path, in_override=True)
                check_receiver(entry.get("receiver"), label, path)
    routes = obj.get("routes")
    if block == "routing" and isinstance(routes, list):
        # A `routes` entry with an unsupported key is skipped whole, with its
        # own line (`route_entry_matchers`); only its receiver is looked into.
        for i, entry in enumerate(routes):
            if isinstance(entry, dict):
                check_receiver(entry.get("receiver"), f"{where}.routes[{i}]",
                               f"{field_prefix}routes[{i}].")
    return out


def routing_block_receivers(obj: object, *, block: str, where: str,
                            field_prefix: str = "") -> list[tuple[dict, str, str]]:
    """``(receiver, label, field)`` of every receiver mapping a routing block
    renders: its ``receiver``, each ``overrides`` entry's (not in
    ``routing_enforced``) and each ``routes`` entry's (``routing`` only) —
    the receivers ``ignored_routing_keys`` looks into. *label* names the
    receiver in a message (``<where>.overrides[0].receiver``), *field* is its
    finding path (``<field_prefix>overrides[0].receiver``)."""
    out: list[tuple[dict, str, str]] = []
    if not isinstance(obj, dict):
        return out

    def add(recv: object, label: str, path: str) -> None:
        if isinstance(recv, dict):
            out.append((recv, f"{label}.receiver", f"{path}receiver"))

    add(obj.get("receiver"), where, field_prefix)
    overrides = obj.get("overrides")
    if block != "routing_enforced" and isinstance(overrides, list):
        for i, entry in enumerate(overrides):
            if isinstance(entry, dict):
                add(entry.get("receiver"), f"{where}.overrides[{i}]",
                    f"{field_prefix}overrides[{i}].")
    routes = obj.get("routes")
    if block == "routing" and isinstance(routes, list):
        for i, entry in enumerate(routes):
            if isinstance(entry, dict):
                add(entry.get("receiver"), f"{where}.routes[{i}]",
                    f"{field_prefix}routes[{i}].")
    return out


def value_type_text(value: object) -> str:
    """#2906: a decoded value's type and value, for a field-type message —
    ``string 'yes'``, ``number 1``, ``null``."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return f"boolean {scalar_text(value)}"
    if isinstance(value, str):
        return f"string {scalar_text(value)}"
    if isinstance(value, (int, float)):
        return f"number {scalar_text(value)}"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "a mapping"
    return type(value).__name__


# #3116: the domain-policy constraints that list receiver types.
RECEIVER_TYPE_CONSTRAINTS = ("forbidden_receiver_types", "allowed_receiver_types")


def unknown_receiver_type_entries(raw: object) -> list:
    """#3116: the entries of a receiver-type constraint list that are not a
    receiver type the generator renders (a ``RECEIVER_TYPES`` key): a name it
    does not know (``webhok``, ``opsgenie``), or no string at all (``yes`` is
    the boolean True to PyYAML, ``~`` null, a mapping, a list).

    A list holding any of them is unusable: the generator's reader records it
    (``domain_policy_problems`` → ``_grar_parse._record_policy_problems``) and the whole tree is refused
    in every mode. Before, an unknown name in ``forbidden_receiver_types``
    forbade nothing at rc 0, and one in ``allowed_receiver_types`` made every
    receiver a violation without saying why. *raw* that is not a list (null,
    absent) has no entries here.
    """
    if not isinstance(raw, list):
        return []
    return [e for e in raw if not (isinstance(e, str) and e in RECEIVER_TYPES)]


def unknown_receiver_types_text(field: str, bad: list) -> str:
    """The field-type message for the *bad* entries of constraint *field*."""
    return (f"constraint '{field}' lists "
            f"{', '.join(value_type_text(e) for e in bad)}, which "
            f"{'is not a receiver type' if len(bad) == 1 else 'are not receiver types'}"
            f" the generator renders; the receiver types are "
            f"{', '.join(sorted(RECEIVER_TYPES))}")


# #3116: the list-valued constraints (null = not constrained).
POLICY_LIST_CONSTRAINTS = ("forbidden_receiver_types", "allowed_receiver_types",
                           "enforce_group_by")
POLICY_DURATION_CONSTRAINTS = ("max_repeat_interval", "min_group_wait")


def domain_policy_problems(policy: object) -> list[tuple[str | None, str]]:
    """#3116: ``(field, message)`` of every reason one domain policy cannot
    be enforced as written — the ONE judgment of a policy's shape.

    Each is a ``domain_policy_unusable`` finding, and every one of them
    refuses the whole tree in every mode: the generator's reader records them
    (``_grar_parse._record_policy_problems``) as field-type errors, which
    ``tree_refusal`` refuses. ``check_domain_policies`` skips a policy with
    any problem and judges the rest; it reports no shape of its own.

    Before #3116 these were spread over the reader and
    ``check_domain_policies``, most of them ERRORs under ``--strict`` only:
    without it a misspelt bound, a `tenants` that is not a list or a
    constraint that is not a list switched the policy (or that constraint)
    off at rc 0.

    Null is "not set" wherever the schema allows it: a null policy, null
    ``constraints``, a null constraint value, and a null ``tenants`` (the
    policy applies to no tenant — it used to be refused as "not a list").
    The schema decides the shape: ``enforce_group_by`` entries are non-empty
    strings (``group_by_problems``' ``not_string`` / ``empty``; a mapping
    entry used to crash the run with a TypeError, rc 2).
    """
    if policy is None:
        return []
    if not isinstance(policy, dict):
        return [(None, f"policy must be a mapping, got {value_type_text(policy)} "
                       f"— define the policy as a mapping with "
                       f"description/tenants/constraints keys")]
    out: list[tuple[str | None, str]] = []
    tenants = policy.get("tenants")
    if tenants is None:
        pass
    elif not isinstance(tenants, list):
        out.append(("tenants", f"'tenants' must be a list, got "
                               f"{value_type_text(tenants)} — define 'tenants' "
                               f"as a YAML list of tenant ids"))
    else:
        # The schema's `minLength: 1`: an empty id names no tenant either.
        bad = [t for t in tenants if not isinstance(t, str) or not t]
        if bad:
            out.append(("tenants", f"'tenants' lists "
                                   f"{', '.join(value_type_text(t) for t in bad)}"
                                   f", which names no tenant — list each tenant "
                                   f"id as a plain YAML scalar"))
    constraints = policy.get("constraints", {})
    if constraints is None:
        return out
    if not isinstance(constraints, dict):
        out.append(("constraints", f"'constraints' must be a mapping, got "
                                   f"{value_type_text(constraints)} — define "
                                   f"'constraints' as a mapping of constraint keys"))
        return out
    for fld in POLICY_LIST_CONSTRAINTS:
        raw = constraints.get(fld)
        if raw is None:
            continue
        if not isinstance(raw, list):
            out.append((f"constraints.{fld}",
                        f"constraint '{fld}' must be a list, got "
                        f"{value_type_text(raw)} — define '{fld}' as a YAML list"))
        elif fld in RECEIVER_TYPE_CONSTRAINTS:
            bad = unknown_receiver_type_entries(raw)
            if bad:
                out.append((f"constraints.{fld}", unknown_receiver_types_text(fld, bad)))
        else:
            # A required label is a label name, as a group_by entry is: the
            # group_by predicate's element rules (a repeat or `...` is not a
            # problem in a list of requirements).
            for idx, kind, value in group_by_problems(raw)[1]:
                if kind in ("not_string", "empty"):
                    out.append((f"constraints.{fld}", group_by_problem_text(
                        f"constraint '{fld}' entry [{idx}]", kind, value)))
    for fld in POLICY_DURATION_CONSTRAINTS:
        raw = constraints.get(fld)
        if raw is not None and _parse_policy_duration(raw) is None:
            out.append((f"constraints.{fld}",
                        f"constraint '{fld}' value {value_type_text(raw)} is not "
                        f"a valid duration — use Prometheus/Go duration syntax "
                        f"such as '30s', '1h' or '1h30m'; negative values are "
                        f"not allowed"))
    escalation = constraints.get("require_critical_escalation")
    if escalation is not None and not isinstance(escalation, bool):
        out.append(("constraints.require_critical_escalation",
                    f"constraint 'require_critical_escalation' must be a "
                    f"boolean (true / false, unquoted), got "
                    f"{value_type_text(escalation)}"))
    return out


def receiver_bool_type_errors(obj: object, *, block: str, where: str,
                              field_prefix: str = "") -> list[tuple[str, str]]:
    """#2906: ``(field, message)`` of each receiver boolean field of a routing
    block that is not a boolean or null (``receiver_bool_problems``) — the
    receivers of ``routing_block_receivers``. A string is refused whatever
    it spells: ``send_resolved: "yes"`` / ``"true"`` used to be written out
    as the boolean, the YAML 1.1 leniency ADR-203 §2 forbids."""
    out: list[tuple[str, str]] = []
    for recv, label, path in routing_block_receivers(
            obj, block=block, where=where, field_prefix=field_prefix):
        rtype = receiver_type(recv)
        if rtype not in RECEIVER_TYPES:
            continue  # unknown_receiver_type / missing_receiver_field name it
        for fld, value in receiver_bool_problems(rtype, recv):
            # #1560 ⑤-b: a receiver value goes through the one helper.
            out.append((f"{path}.{fld}",
                        f"{label}.{fld} must be a boolean (true / false, "
                        f"unquoted), got "
                        f"{MASKED_VALUE if is_credential_path(rtype, tuple(fld.split('.'))) else value_type_text(value)}"))
    return out


def routing_block_group_by_type_errors(obj: object, *, block: str, where: str,
                                       field_prefix: str = "") -> list[tuple[str, str]]:
    """#3284: ``(field, message)`` of each ``group_by`` of a routing block
    that is written but is not a list — the places the generator renders a
    ``group_by`` from, as ``routing_block_receivers`` walks them: the
    block's own, each ``overrides`` entry's (not in ``routing_enforced``)
    and each ``routes`` entry's (``routing`` only; ``_routing_defaults.routes``
    is dropped before any merge).

    ``group_by: alertname`` used to render NO ``group_by`` at all (the route
    inherited its parent's grouping) at rc 0 in every mode, ``--strict``
    included: ``routing_group_by_invalid`` judges list elements only. A
    string is never read as a one-element list (ADR-203 §2: judged by type,
    not coerced). null stays "not written" (no ``group_by``, the parent's
    applies) and ``[]`` stays "render none"; elements of a list are
    ``group_by_problems``' (#2503). Each refuses the whole tree in every
    mode, like a boolean of the wrong type."""
    out: list[tuple[str, str]] = []
    if not isinstance(obj, dict):
        return out

    def judge(holder: dict, label: str, path: str) -> None:
        if "group_by" not in holder:
            return
        value = holder["group_by"]
        if value is None or isinstance(value, list):
            return
        out.append((f"{path}group_by",
                    f"{label}.group_by must be a list of label names, got "
                    f"{value_type_text(value)} — write it as a YAML list, e.g. "
                    f"group_by: [alertname] (a string is not read as a "
                    f"one-label list; without this the route had no group_by "
                    f"and inherited its parent's grouping)"))

    judge(obj, where, field_prefix)
    overrides = obj.get("overrides")
    if block != "routing_enforced" and isinstance(overrides, list):
        for i, entry in enumerate(overrides):
            if isinstance(entry, dict):
                judge(entry, f"{where}.overrides[{i}]", f"{field_prefix}overrides[{i}].")
    routes = obj.get("routes")
    if block == "routing" and isinstance(routes, list):
        for i, entry in enumerate(routes):
            if isinstance(entry, dict):
                judge(entry, f"{where}.routes[{i}]", f"{field_prefix}routes[{i}].")
    return out


# #3257: the keys of a routing block whose mapping holds label NAMES, not
# config keys (`routes[i].match`): a label may legitimately be called
# `log_file`. Their values are still walked with the full rule; nothing under
# them is rendered into a receiver.
ROUTING_LABEL_MAP_KEYS = frozenset({"match"})
# Below these a receiver starts: its own `match` (a header name) is judged.
ROUTING_RECEIVER_KEYS = frozenset({"receiver"})


def routing_block_file_reference_errors(obj: object, *, block: str, where: str,
                                        field_prefix: str = "") -> list[tuple[str, str]]:
    """#3257: ``(field, message)`` of each file-reference key
    (``_lib_validation.file_reference_paths``: ``*_file``, ``*_ref``,
    ``files``, a non-string key) ANYWHERE in a routing block — a tenant's
    ``_routing``, ``_routing_defaults``, ``_routing_enforced``, a routing
    profile, or routing written where no reader reads it. The whole block is
    walked, not the places a receiver is rendered from today
    (``routing_block_receivers``): a receiver under a key the generator does
    not read (``_routing_defaults.routes``, ``_routing_enforced.overrides``)
    is only a WARN, and a reader that starts rendering it later must not
    find the key already accepted. Only label names under
    ``ROUTING_LABEL_MAP_KEYS`` (outside a receiver) are exempt from the name rule. *field* starts
    at the block root (``_routing.routes[0].receiver.http_config…``). Each
    refuses the whole tree in every mode, like a boolean of the wrong type."""
    if not isinstance(obj, dict):
        return []
    root = field_prefix or ("_routing." if block == "routing" else "")
    return [(f"{root}{fld}", f"{where} {file_reference_problem([fld])}")
            for fld in file_reference_paths(obj, label_maps=ROUTING_LABEL_MAP_KEYS,
                                                 receiver_keys=ROUTING_RECEIVER_KEYS)]


# ── #2983: the `_routing*` keys each layer is read for ──
# `_routing` is a reserved PREFIX (VALID_RESERVED_PREFIXES), so a misspelling
# such as `_routing_profle` passes every key check as reserved — and the
# generator reads none of it. The generator reads exactly TENANT_ROUTING_KEYS
# in a tenant's config and PLATFORM_ROUTING_KEYS at the top level of a
# platform (`_`) file (both generated from the reserved-key registry,
# ADR-205). Any other `_routing`-prefixed key in that place is named
# (`IgnoredKeyWarning`, blocking under `--validate`).
# tests/shared/routing_unknown_keys_cases.json pins it by example.


def _unknown_routing_hint(key: str, layer: str) -> str:
    if layer == "tenant" and key in PLATFORM_ROUTING_KEYS:
        return "a platform key: it is read only at the top level of a conf.d `_` file"
    if layer == "platform" and key in TENANT_ROUTING_KEYS:
        return ("a tenant key: set it in the tenant's own file (or its root "
                "platform `tenants:` entry); routing for every tenant is `_routing_defaults`")
    if key in RETIRED_RESERVED_KEYS:
        return RETIRED_RESERVED_KEYS[key]
    allowed = TENANT_ROUTING_KEYS if layer == "tenant" else PLATFORM_ROUTING_KEYS
    close = difflib.get_close_matches(key, sorted(allowed), n=1, cutoff=0.8)
    if close:
        return f"did you mean '{close[0]}'?"
    return f"read here: {sorted(allowed)}"


def unknown_routing_keys(obj: object, *, layer: str, where: str,
                         tenant: str | None = None,
                         file: str | None = None) -> list[IgnoredKeyWarning]:
    """One `IgnoredKeyWarning` per `_routing`-prefixed key of *obj* that the
    generator does not read in *layer* (#2983): ``tenant`` (a tenant's
    config, read for `TENANT_ROUTING_KEYS`) or ``platform`` (the top level of
    a `_` file, read for `PLATFORM_ROUTING_KEYS`). Keys without the prefix
    are the shared key verdict's (ADR-205 §11); a non-string key is passed
    over. ``field`` is the key itself."""
    if not isinstance(obj, dict):
        return []
    allowed = TENANT_ROUTING_KEYS if layer == "tenant" else PLATFORM_ROUTING_KEYS
    in_file = f" in {shown_file(file)}" if file else ""
    return [
        ignored_key_warning(
            f"  WARN: {where}{in_file}: '{shown_key(key)}' is not a key the route generator reads "
            f"({_unknown_routing_hint(key, layer)}); it has no effect",
            kind="routing_key_ignored", tenant=tenant, file=file, field=key_segment(key))
        for key in sorted(k for k in obj
                          if isinstance(k, str) and k.startswith("_routing")
                          and k not in allowed)
    ]


# Prometheus / Alertmanager classic label-name grammar — the same pattern as
# the schema's `routingRoute.match.propertyNames`.
# fullmatch, never match(): `$` also matches before a final "\n", so
# match() took "team\n" for a label name that Go's labelNameRE refuses
# (#2431 review F2).
_LABEL_NAME_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")


def _quote_matcher_value(value: str) -> str:
    """Double-quote *value* for an Alertmanager matcher string.

    AM parses ``label="value"`` with Go-style escapes, so a backslash, a
    double quote or a newline inside the value must be escaped or the
    matcher either fails to parse or matches a different string.
    """
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
               .replace("\n", "\\n"))
    return f'"{escaped}"'


def route_entry_matchers(entry: object, idx: int,
                         tenant: str) -> tuple[list[str] | None, list[str]]:
    """Equality matchers for one ``routes[idx]`` entry; ``None`` if unusable.

    The ONE structural predicate for a ``routes`` entry: the generator
    (``_grar_routes.expand_routing_routes``) renders exactly the entries this
    accepts (receiver content aside), and ``list_tenant_subroutes`` lists
    exactly those for the domain-policy checks — so the two cannot disagree
    about which sub-routes exist.

    Only ``{label: value}`` equality is supported (#2245). The list carries
    ONLY this entry's own labels — the ``tenant="<id>"`` matcher stays on the
    parent route (the tenant's main route), exactly as for overrides (#2252).
    Returns ``(None, [WARN … skipping])`` for a non-mapping entry, an
    unsupported key, or a missing / empty / malformed ``match``.
    """
    ctx = f"{tenant}: routes[{idx}]"
    # #2766: one kind for every such entry.
    where = {"kind": "invalid_route_entry", "tenant": tenant or None,
             "field": f"routes[{idx}]"}
    if not isinstance(entry, dict):
        return None, [skipped_entry_warning(f"  WARN: {ctx} must be a dict, skipping", **where)]
    unsupported = sorted(shown_key(k) for k in entry if k not in ROUTE_ENTRY_KEYS)
    if unsupported:
        return None, [
            skipped_entry_warning(f"  WARN: {ctx} has unsupported key(s) {unsupported} (supported: "
                                  f"{sorted(ROUTE_ENTRY_KEYS)}; label equality only — no regex, no "
                                  "continue), skipping", **where)]
    match = entry.get("match")
    if not isinstance(match, dict) or not match:
        return None, [skipped_entry_warning(f"  WARN: {ctx} needs a non-empty 'match' mapping of "
                                            "label: value (an empty match would take every alert "
                                            "of the tenant), skipping", **where)]
    matchers = []
    for label, value in match.items():
        if not isinstance(label, str) or not _LABEL_NAME_RE.fullmatch(label):
            return None, [skipped_entry_warning(f"  WARN: {ctx}: match label {scalar_text(label)} is not a "
                                                "valid label name, skipping", **where)]
        if not isinstance(value, str):
            return None, [skipped_entry_warning(f"  WARN: {ctx}: match value for '{label}' must be "
                                                f"a string, got {value_text(value)} "
                                                "(quote it in YAML), skipping", **where)]
        if value == "":
            # AM reads label="" as "label absent", so this child would take
            # nearly every alert of the tenant — the same shadowing an empty
            # `match` causes.
            return None, [skipped_entry_warning(f"  WARN: {ctx}: match value for '{label}' is "
                                                "empty (it would match every alert without that "
                                                "label), skipping", **where)]
        matchers.append(f"{label}={_quote_matcher_value(value)}")
    return matchers, []


# #2431: the override keys the generator formats into the override route's
# matcher (``_grar_routes._build_override_matchers``).
OVERRIDE_MATCHER_KEYS = ("alertname", "metric_group")


def routing_values_not_string(routing_config: object) -> list[tuple[str, object]]:
    """``(field, value)`` per matcher value that is not a YAML string (#2431).

    ⛔ THE predicate for the values the generator formats into a matcher and
    so needs as text: ``overrides[i].alertname`` / ``metric_group`` when the
    key is written (null included) and the value of every label-named key of
    a ``routes[i].match`` mapping (a key that is no label name makes the
    entry skipped by ``route_entry_matchers``; its value is not judged). An
    unquoted YAML 1.1 word is not text to PyYAML — ``yes`` is
    True, ``1:30`` is 90, ``2001-12-15`` a date, ``~`` None — and yaml.v3
    (the exporter's reader) reads the same bytes as strings, so the author's
    intent is ambiguous: ``--strict`` refuses it and asks for quotes. The
    parity matrix pins it.

    ``field`` is the path in the routing (``routes[0].match.team``,
    ``overrides[1].alertname``). Order: overrides, then routes, each in list
    order, match labels in source order.
    """
    out: list[tuple[str, object]] = []
    if not isinstance(routing_config, dict):
        return out
    overrides = routing_config.get("overrides")
    if isinstance(overrides, list):
        for idx, override in enumerate(overrides):
            if not isinstance(override, dict):
                continue
            for key in OVERRIDE_MATCHER_KEYS:
                if key in override and not isinstance(override[key], str):
                    out.append((f"overrides[{idx}].{key}", override[key]))
    routes = routing_config.get("routes")
    if isinstance(routes, list):
        for idx, entry in enumerate(routes):
            match = entry.get("match") if isinstance(entry, dict) else None
            if not isinstance(match, dict):
                continue
            for label, value in match.items():
                # A key that is no label name makes route_entry_matchers
                # skip the entry (its own WARN); its value is not judged
                # (#2431 review F1).
                if not (isinstance(label, str) and _LABEL_NAME_RE.fullmatch(label)):
                    continue
                if not isinstance(value, str):
                    out.append((f"routes[{idx}].match.{label}", value))
    return out


def _canonical(value: object) -> str | None:
    """A stable text for comparing two YAML values structurally (sorted keys),
    or None when it has none (a mapping keyed by mixed types)."""
    try:
        return json.dumps(value, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        return None


def override_redundancies(routing_config: object) -> list[tuple[str, str, str]]:
    """``(kind, field, text)`` per override that changes nothing (#2904).

    Two shapes, both warnings that never block:

    * ``duplicate_override_matcher`` (field ``overrides[i]``): the override
      carries the same matcher as an earlier one, so the earlier one catches
      every alert first and this one never takes effect. Only overrides the
      generator renders count — exactly one of ``alertname`` /
      ``metric_group`` set, by the truthiness ``_validate_override_matcher``
      uses — and the matcher is that one key with its value.
    * ``redundant_override_receiver`` (field ``overrides[i].receiver``): the
      override's receiver is structurally the main receiver (same keys, same
      values), so the alerts it catches reach the same destination anyway.
      Judged for every mapping override whatever its matcher.

    Order: list order, the duplicate line of an override before its receiver
    line. A non-list ``overrides`` or a non-mapping entry is judged elsewhere
    (``invalid_override_entry``).
    """
    out: list[tuple[str, str, str]] = []
    if not isinstance(routing_config, dict):
        return out
    overrides = routing_config.get("overrides")
    if not isinstance(overrides, list):
        return out
    main = routing_config.get("receiver")
    main_sig = _canonical(main) if isinstance(main, dict) else None
    first_by_matcher: dict[str, int] = {}
    for idx, override in enumerate(overrides):
        if not isinstance(override, dict):
            continue
        present = [k for k in OVERRIDE_MATCHER_KEYS if k in override and override[k]]
        if len(present) == 1:
            sig = _canonical([present[0], override[present[0]]])
            if sig is not None and sig in first_by_matcher:
                first = first_by_matcher[sig]
                out.append((
                    "duplicate_override_matcher", f"overrides[{idx}]",
                    f"override[{idx}] has the same matcher as override[{first}] "
                    f"({present[0]}={scalar_text(override[present[0]])}); override[{first}] "
                    f"catches those alerts first, so this one never takes "
                    f"effect — remove it or change its matcher"))
            elif sig is not None:
                first_by_matcher[sig] = idx
        receiver = override.get("receiver")
        if (main_sig is not None and isinstance(receiver, dict)
                and _canonical(receiver) == main_sig):
            out.append((
                "redundant_override_receiver", f"overrides[{idx}].receiver",
                f"override[{idx}].receiver is identical to the main receiver; "
                f"the alerts it catches reach the same destination without "
                f"it — remove the override or point it at another receiver"))
    return out


def value_not_string_message(tenant: str, field: str, value: object) -> str:
    """The ``--strict`` refusal for one ``routing_values_not_string`` entry."""
    key = field.rsplit(".", 1)[-1]
    return (f"tenant '{tenant}': {field} must be a string, got "
            f"{value_text(value)} — quote it in YAML (e.g. "
            f"{key}: \"...\") so the route generator reads it as text")


# #2503: Alertmanager's group_by wildcard (group by every label).
GROUP_BY_WILDCARD = "..."


def group_by_problems(group_by: list) -> tuple[list[str], list[tuple[int, str, object]]]:
    """``(kept, problems)`` for one ``group_by`` list (#2503).

    ⛔ THE group_by predicate, measured against Alertmanager v0.34.1 with its
    default (UTF-8) label validation — the deployed manifest sets no feature
    flag. AM refuses the WHOLE config for an empty label name, a repeated
    non-wildcard label or ``...`` mixed with labels, and ACCEPTS a YAML
    ``8`` / ``true``, grouping by a label literally named ``"8"`` /
    ``"true"`` — which is not what an unquoted ``8`` / ``on`` (PyYAML: int /
    bool) was meant to be. A repeated ``...`` alone (``['...', '...']``) is
    accepted (its repeat check skips the wildcard), so it is neither a
    finding nor repaired. In this order, each element is judged by its
    original index:

    1. not a ``str`` (as PyYAML reads it) → ``not_string``; ``""`` →
       ``empty``. No label-name regex: AM's UTF-8 validation takes any
       non-empty string (a quoted ``"8"``, ``"a b"``).
    2. a non-wildcard string already kept → ``duplicate`` (compared as
       strings).
    3. every ``...`` while some other label remains → ``wildcard_mixed``.

    ``kept`` is the list the generator renders without ``--strict`` (every
    problem element dropped; ``[]`` means "render no group_by"). ``problems``
    is ``(index, kind, value)`` in index order. The parity matrix pins it.
    """
    problems: list[tuple[int, str, object]] = []
    kept: list[tuple[int, str]] = []
    seen: set[str] = set()
    for idx, value in enumerate(group_by):
        if not isinstance(value, str):
            problems.append((idx, "not_string", value))
        elif value == "":
            problems.append((idx, "empty", value))
        elif value in seen and value != GROUP_BY_WILDCARD:
            problems.append((idx, "duplicate", value))
        else:
            seen.add(value)
            kept.append((idx, value))
    if GROUP_BY_WILDCARD in seen and len(seen) > 1:
        problems.extend((idx, "wildcard_mixed", value) for idx, value in kept
                        if value == GROUP_BY_WILDCARD)
        kept = [(idx, value) for idx, value in kept if value != GROUP_BY_WILDCARD]
    problems.sort(key=lambda p: p[0])
    return [value for _idx, value in kept], problems


def routing_group_by_invalid(routing_config: object) -> list[tuple[str, str, object]]:
    """``(field, kind, value)`` per bad ``group_by`` element of a routing (#2503).

    The lists judged are every one the generator renders from a tenant's
    resolved routing: the main route's ``group_by``, then each mapping
    entry's of ``overrides``, then of ``routes`` (list order). A non-list
    ``group_by`` is not judged here: it refuses the whole tree in every mode
    (``routing_block_group_by_type_errors``, #3284). ``field`` is
    the element's path (``group_by[1]``, ``overrides[0].group_by[2]``).
    ``_routing_enforced.group_by`` goes through ``group_by_problems`` at the
    call site.
    """
    out: list[tuple[str, str, object]] = []
    if not isinstance(routing_config, dict):
        return out

    def judge(prefix: str, holder: dict) -> None:
        group_by = holder.get("group_by")
        if isinstance(group_by, list):
            out.extend((f"{prefix}group_by[{idx}]", kind, value)
                       for idx, kind, value in group_by_problems(group_by)[1])

    judge("", routing_config)
    for key in ("overrides", "routes"):
        entries = routing_config.get(key)
        if isinstance(entries, list):
            for idx, entry in enumerate(entries):
                if isinstance(entry, dict):
                    judge(f"{key}[{idx}].", entry)
    return out


def group_by_problem_text(field: str, kind: str, value: object) -> str:
    """One bad group_by element, for the ``--strict`` ERROR and the WARN.

    ⚠️ Wording: no "domain" / "allowlist" / "blocked" (validate-config's
    policy row classifies on those) and no "must be a string, got" (the
    #2431 line's parse key).
    """
    if kind == "not_string":
        return (f"{field} is {value_text(value)}, not a string — "
                "quote it in YAML (e.g. \"8\", \"on\") so it is a label name; "
                "Alertmanager would group by a label named after its text")
    if kind == "empty":
        return (f"{field} is an empty string — Alertmanager refuses an empty "
                "label name; remove it")
    if kind == "duplicate":
        return (f"{field} repeats label '{shown_value(value, bare=True)}' listed earlier — "
                "Alertmanager refuses a repeated non-wildcard group_by label; "
                "remove it")
    return (f"{field} is '...' alongside other labels — Alertmanager refuses "
            "the wildcard mixed with labels; keep ['...'] alone or list only "
            "the labels")


def _shape_of(value: object) -> str:
    """The type of a YAML value as PyYAML read it, for a message — never its
    content (#1560 ⑤-b, round 3): a routing block written as a list, a
    mapping in the wrong place or a string can hold a receiver and its
    credential. A list or mapping says its length, a string only whether
    it is empty."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "an empty string" if value == "" else "a non-empty string"
    if isinstance(value, list):
        return f"a list of {len(value)} item(s)"
    if isinstance(value, dict):
        return f"a mapping of {len(value)} key(s)"
    return type(value).__name__


def routing_not_mapping_text(value: object) -> str:
    """#2341 R5: why a tenant's ``_routing`` cannot be read.

    ⚠️ Wording: like ``group_by_problem_text`` — no "domain" / "allowlist" /
    "blocked", no "must be a string, got".
    """
    text = ("_routing must be a mapping or a disabling string (disable, "
            f"disabled, off, false), got {_shape_of(value)}")
    if isinstance(value, bool):
        text += (" — an unquoted true / false / on / off / yes / no is a YAML "
                 "boolean, not a string; to turn routing off write a quoted "
                 "string ('off') or disable")
    return text


def routing_not_mapping_warning(tenant: str, value: object) -> str:
    """The render-mode line (blocking under ``--validate``)."""
    return (skipped_entry_warning(f"  WARN: {tenant}: {routing_not_mapping_text(value)} — no route "
                                  "is rendered for this tenant, skipping",
                                  kind="routing_not_mapping", tenant=tenant,
                                  field="_routing"))


def invalid_tenant_id_text(tenant: object, files: "Sequence[str]" = ()) -> str:
    """#2341 R8: a tenant id the routing plane refuses (is_valid_tenant_id).

    The id goes through ``shown_key`` (#3703: an id the routing plane
    refuses is whatever the author wrote — a URL included): a name-like one
    is itself, any other its digest stand-in, quoted either way. The rule
    is cited from its one copy (ADR-202: the schema's
    ``definitions.tenantId.description``), never restated here. *files*: the
    tenant files that declare it — the line starts with the first, as the
    finding's ``file`` names it: an id that is not printed is found by its
    file and its stand-in. ⚠️ Wording as ``routing_not_mapping_text``.
    """
    where = f"{shown_file(files[0])}: " if files else ""
    return (f"{where}tenant id '{shown_key(str(tenant))}' is not a valid tenant id "
            f"({tenant_id_rule()[1]}) — no route, receiver or inhibit rule is "
            "rendered for it")


def tenant_id_field(tenant: object) -> "str | None":
    """The ``tenant`` of a finding about an id no rule has vouched for
    (``invalid_tenant_id``, ``duplicate_tenant``; #3703): the id when it is
    name-like, else None — a structured field is read by a machine and
    logged, and such an id is whatever the author wrote. The message names
    it by its stand-in (``shown_key``)."""
    return tenant if isinstance(tenant, str) and shown_key(tenant) == tenant else None


def routing_defaults_not_mapping_text(fname: str, value: object) -> str:
    """#2341 R5: a ``_routing_defaults`` that is neither a mapping nor null."""
    return (f"_routing_defaults in {shown_file(fname)} must be a mapping, got "
            f"{_shape_of(value)} — this level contributes nothing to the "
            "routing of the tenants it reaches")


# Keys an override route inherits from the tenant's main route when it does
# not declare them itself (#2252): the generator nests every override route
# under the tenant route, and Alertmanager's ``dispatch/route.go`` ``newRoute``
# starts a child from its parent's ``RouteOpts``. ``receiver`` is not here —
# an override without one is never rendered.
SUBROUTE_INHERITED_KEYS = (*TIMING_KEYS, "group_by")


def _renders_on_route(key: str, value: object) -> bool:
    """Whether the generator writes ``key: value`` onto a route.

    Mirrors WHETHER ``_grar_merge._apply_timing_params`` emits a timing key
    (when truthy) and ``_grar_routes`` emits ``group_by`` (a non-empty list)
    — not the emitted VALUE: guardrail clamping is not modelled, matching
    the main route's own check, which also reads the unclamped value.
    """
    if key == "group_by":
        # #2503: what renders is the repaired list; emptied → none rendered.
        return isinstance(value, list) and bool(group_by_problems(value)[0])
    return bool(value)


def list_tenant_subroutes(
        routing_config: dict) -> list[tuple[str, str, dict, frozenset[str]]]:
    """List the sub-routes a tenant's resolved routing emits besides its main route.

    Each entry is ``(ref, match, config, inherited)``: ``ref`` / ``match``
    name the sub-route in operator messages (``override[0]`` /
    ``alertname=X``), and ``config`` is the mapping of that sub-route's
    EFFECTIVE ``receiver``, ``group_wait`` / ``group_interval`` /
    ``repeat_interval`` and ``group_by`` — the same keys, in the same shape,
    as the tenant's main routing config, so a check written against the main
    route applies to a sub-route unchanged (#2243). ``inherited`` names the
    keys in ``config`` that came from the tenant's main routing rather than
    from the sub-route itself, so a message can say where to fix the value.

    Two sources, in the generator's render order: ``_routing.overrides``
    (``_grar_routes.expand_routing_overrides``, ref ``override[<i>]``), then
    the ADR-104 label-match ``routes`` (``expand_routing_routes``, ref
    ``routes[<i>]``, #2245) — whether they came from a routing profile or
    the tenant. Any other kind of sub-route that renders its own
    Alertmanager receiver belongs here too.

    Only entries that can render a route are listed, mirroring the
    generator's structural skips: none when the tenant has no main
    ``receiver`` (the whole tenant is skipped), a non-list ``overrides`` /
    ``routes``, a non-mapping entry, an override without exactly one of
    ``alertname`` / ``metric_group``, a ``routes`` entry
    ``route_entry_matchers`` rejects, or either kind without a
    ``receiver``. Receiver *content* (unknown type, missing fields, domain
    allowlist) is not pre-judged — the main route's check does not
    pre-judge it either.

    #2252: a value the sub-route does NOT declare is back-filled from the
    tenant's main routing, because that is what Alertmanager uses — the
    generator renders every override and ``routes`` entry as a CHILD of the
    tenant's main route, and a child inherits its parent's timing and
    ``group_by``. A key counts as declared when it is truthy (the
    generator's own emit test).
    A truthy but malformed value (e.g. a non-list ``group_by``, which the
    generator drops) is still treated as the sub-route's own, so strict mode
    reports it instead of the tenant's value papering over it. The tenant's
    value is used only when the tenant route actually renders it
    (``_renders_on_route``); otherwise the sub-route's value is left as
    written (both routes then inherit the root's value).
    """
    if not isinstance(routing_config, dict) or not routing_config.get("receiver"):
        return []

    def _effective(sub: dict) -> tuple[dict, frozenset[str]]:
        """*sub* with undeclared inheritable keys back-filled (#2252)."""
        effective = dict(sub)
        inherited = set()
        for key in SUBROUTE_INHERITED_KEYS:
            if sub.get(key):
                continue  # declared: the sub-route's own value, even malformed
            main_value = routing_config.get(key)
            if _renders_on_route(key, main_value):
                effective[key] = main_value
                inherited.add(key)
        return effective, frozenset(inherited)

    subroutes: list[tuple[str, str, dict, frozenset[str]]] = []
    overrides = routing_config.get("overrides")
    for idx, override in enumerate(
            overrides if isinstance(overrides, list) else []):
        if not isinstance(override, dict):
            continue
        alertname = override.get("alertname")
        metric_group = override.get("metric_group")
        if bool(alertname) == bool(metric_group):
            continue
        if not override.get("receiver"):
            continue
        match = (f"alertname={shown_value(alertname, bare=True)}" if alertname
                 else f"metric_group={shown_value(metric_group, bare=True)}")
        subroutes.append((f"override[{idx}]", match, *_effective(override)))

    # #2245: ADR-104 label-match `routes`, rendered after the overrides.
    # Same structural predicate as the generator (route_entry_matchers).
    routes = routing_config.get("routes")
    for idx, entry in enumerate(routes if isinstance(routes, list) else []):
        matchers, _warnings = route_entry_matchers(entry, idx, "")
        if matchers is None or not entry.get("receiver"):
            continue
        match = ",".join(f"{shown_value(k, bare=True)}={shown_value(v, bare=True)}"
                         for k, v in entry["match"].items())
        subroutes.append((f"routes[{idx}]", match, *_effective(entry)))
    return subroutes


# ── ADR-104 `require_critical_escalation` (#2244) ──
# Receiver types that count as escalation targets for severity="critical".
# ADR-104's finance case asks for "critical → PagerDuty"; a different type,
# or a different target of the same type, is not an escalation.
ESCALATION_TYPES = frozenset({"pagerduty"})


def _subroute_receiver_type(sub_rc: dict) -> str:
    # #2780: a non-string type reads as "" (receiver_type) — it escalates
    # nowhere instead of crashing the
    # `in ESCALATION_TYPES` tests below.
    return receiver_type(sub_rc.get("receiver"))


class EscalationFindings(NamedTuple):
    """Result of ``critical_escalation_findings`` for one tenant."""

    # First escalation destination ("routes[<j>] (<match>)" or "the main
    # receiver"); None ⇔ non-compliant.
    target: str | None
    # (ref, match, receiver_type, caught) of each non-escalation destination
    # that can receive a severity=critical alert, in render order: rendered
    # sub-routes by their ref / match, then the main receiver as
    # ("the main receiver", "", type, "severity=critical"). ``caught`` is
    # the label set such an alert carries (``severity=critical, team=app``).
    leaks: list[tuple[str, str, str, str]]


def _subroute_match(ref: str, routing_config: dict) -> dict:
    """The equality ``match`` a rendered sub-route adds under the tenant route.

    ``override[<i>]`` → ``{alertname|metric_group: str(value)}`` — the
    generator formats the value into the matcher, so ``alertname: 123``
    renders as ``"123"`` and must compare equal to a route's ``"123"``;
    ``routes[<i>]`` → its raw ``match`` (``route_entry_matchers`` already
    requires string values). Only call it with refs from
    ``list_tenant_subroutes`` (they are already structurally valid).
    """
    if ref.startswith("override["):
        override = routing_config["overrides"][int(ref[len("override["):-1])]
        key = "alertname" if override.get("alertname") else "metric_group"
        return {key: str(override[key])}
    return dict(routing_config["routes"][int(ref[len("routes["):-1])]["match"])


def critical_escalation_findings(routing_config: dict,
                                 tenant: str | None = None) -> EscalationFindings:
    """Judge one tenant's resolved routing against ``require_critical_escalation``.

    Compliant ⇔ the main receiver type is in ``ESCALATION_TYPES``, or a
    rendered ``routes[j]`` (same list as ``list_tenant_subroutes``) matches
    ``severity: critical`` and sends to an ``ESCALATION_TYPES`` receiver.

    When compliant, ``leaks`` (#2312) is exact only inside the tenant
    route's sub-tree and only for equality matchers: the tenant route's
    children are tried in render order (overrides, then routes), first
    match wins, and what no child takes stays on the main
    receiver. For each destination N whose receiver type is not in
    ``ESCALATION_TYPES`` — every listed sub-route, then the main receiver
    with an empty match — let ``C_N = match(N) ∪ {severity: critical}``:

    * N's match has a ``severity`` other than ``critical`` → N never
      receives a critical alert;
    * some earlier sub-route P (escalating or not) has ``match(P) ⊆ C_N``
      → P takes every critical alert N could match, so N never sees one;
    * otherwise the alert labelled exactly ``C_N`` reaches N, and N is
      listed with ``caught`` = ``C_N``.

    With *tenant* given, every alert under the tenant route also carries
    ``tenant=<tenant>`` (the route's own matcher), so the subset test runs
    against ``C_N ∪ {tenant: <tenant>}`` — an earlier ``match: {tenant:
    <tenant>}`` takes everything — and a sub-route matching another tenant
    receives nothing. Without it that label is left unknown, which can only
    list a destination too many.

    Outside that model: platform routes rendered AHEAD of the tenant route
    (e.g. ``alertname="Watchdog"``, ``component=custom`` and the other
    ``continue: false`` platform routes) are not considered, so a sub-route
    whose match names their values is listed although it never receives an
    alert — this side can only over-report. And a listed sub-route the
    generator does not render (invalid receiver content) is still treated as
    present: it may be listed itself, and as an earlier P it may hide a
    later N (under-report).

    Whether the main receiver escalates does not change whether a sub-route
    is listed: a sub-route that catches critical alerts takes them away from
    whichever destination would otherwise have escalated them.

    Call it only for a tenant with a main receiver.
    """
    subroutes = list_tenant_subroutes(routing_config)
    main_type = _subroute_receiver_type(routing_config)
    matches = [_subroute_match(ref, routing_config)
               for ref, _m, _rc, _inh in subroutes]

    target = None
    for (ref, match_str, sub_rc, _inh), match in zip(subroutes, matches):
        if (match.get("severity") == "critical"
                and _subroute_receiver_type(sub_rc) in ESCALATION_TYPES):
            target = f"{ref} ({match_str})"
            break
    if target is None:
        if main_type not in ESCALATION_TYPES:
            return EscalationFindings(None, [])
        target = "the main receiver"

    destinations = [(ref, match_str, _subroute_receiver_type(sub_rc), match)
                    for (ref, match_str, sub_rc, _inh), match
                    in zip(subroutes, matches)]
    destinations.append(("the main receiver", "", main_type, {}))
    leaks = []
    for pos, (ref, match_str, rtype, match) in enumerate(destinations):
        if rtype in ESCALATION_TYPES:
            continue
        if match.get("severity", "critical") != "critical":
            continue
        if tenant is not None and match.get("tenant", tenant) != tenant:
            continue
        caught = {"severity": "critical", **match}
        labels = caught if tenant is None else {**caught, "tenant": tenant}
        if any(all(labels.get(k) == v for k, v in earlier.items())
               for earlier in matches[:pos]):
            continue
        leaks.append((ref, match_str, rtype,
                      ", ".join(f"{shown_value(k, bare=True)}={shown_value(v, bare=True)}"
                                for k, v in caught.items())))
    return EscalationFindings(target, leaks)


def _check_critical_escalation(messages: list[str], fmt, policy_name: str,
                               tenant: str, routing_config: dict) -> None:
    """Append the ``require_critical_escalation`` findings for one tenant.

    Non-compliance goes through *fmt* (strict → blocking ERROR, else WARN).
    A non-escalation destination that can still receive a critical alert
    (``critical_escalation_findings().leaks``) is always a plain WARN — it
    never blocks: it is not a ``SkippedEntryWarning`` (#2489), and the text
    still avoids the ``skipping`` word. #2766: both are ``Finding``s with
    stable kinds and fields (``critical_escalation_missing`` /
    ``critical_escalation_leak``, ``<ref>.receiver.type``).
    """
    target, leaks = critical_escalation_findings(routing_config, tenant)
    escalation = sorted(ESCALATION_TYPES)
    if target is None:
        main_type = _subroute_receiver_type(routing_config)
        messages.append(fmt(
            f"domain_policy '{shown_key(policy_name)}', tenant '{tenant}': "
            f"require_critical_escalation is set but severity=critical alerts "
            f"do not reach a receiver of type {escalation} (main receiver "
            f"type '{shown_value(main_type, bare=True)}', and no rendered routes entry matches "
            f"severity=critical with such a receiver)",
            "add `routes: - match: {severity: critical}` with a pagerduty "
            "receiver to the tenant's _routing or its routing profile, or "
            "switch the main receiver.type to pagerduty",
            kind="critical_escalation_missing", tenant=tenant,
            field="receiver.type"))
        return
    for ref, match, rtype, caught in leaks:
        if match:
            messages.append(Finding(
                f"  WARN: domain_policy '{shown_key(policy_name)}', tenant '{tenant}' "
                f"{ref} ({match}): receiver type '{shown_value(rtype, bare=True)}' catches alerts "
                f"with {caught} before any receiver of type {escalation} "
                f"does, so they never reach one",
                kind="critical_escalation_leak", blocks="never", tenant=tenant,
                policy=key_segment(policy_name), field=f"{ref}.receiver.type"))
        else:
            messages.append(Finding(
                f"  WARN: domain_policy '{shown_key(policy_name)}', tenant '{tenant}': "
                f"severity=critical alerts that no sub-route catches go to "
                f"the main receiver (type '{rtype}'), not a receiver of type "
                f"{escalation}",
                kind="critical_escalation_leak", blocks="never", tenant=tenant,
                policy=key_segment(policy_name), field="receiver.type"))


def check_domain_policies(
    routing_configs: dict[str, dict],
    domain_policies: dict[str, dict],
    *,
    strict: bool = False,
) -> list[str]:
    """Validate resolved routing configs against domain policy constraints.

    v2.1.0 ADR-104.

    Args:
        routing_configs: {tenant: resolved_routing_config}
        domain_policies: {policy_name: {tenants, constraints, ...}}
        strict: if True, return ERROR instead of WARN for violations,
            append a fix hint to each violation message, and report a
            tenant group_by that is not a list. The CLI
            (`generate_alertmanager_routes.py --strict`) treats these ERROR
            lines as blocking (exit 1). #2490: the timing bounds
            (max_repeat_interval / min_group_wait) are compared by ONE
            function in both modes, ``_timing_bound_violations`` — same
            parsing, same skips, same findings (a tenant value Alertmanager
            refuses included); only the level differs (lenient: WARN, no
            hint, exit code unchanged).

    #3116: a policy that is not written correctly — any
    ``domain_policy_problems`` entry, in any mode — is skipped here; the
    generator's reader reports it as ``domain_policy_unusable`` and refuses
    the whole tree in every mode. This function reports no policy shape.

    ``require_critical_escalation: true`` (#2244) is judged by
    ``critical_escalation_findings``; a compliant tenant's non-escalation
    destination that can still receive a critical alert (#2312) is a WARN
    in both modes and never blocks.

    A ``domain_policies:`` block in a wrongly named file, or a
    ``_domain_policy.yaml`` that cannot be used, never reaches this function
    — the reader (``_grar_parse``) reports those.

    Returns list of warning/error messages.
    """
    messages: list[str] = []
    severity = POLICY_ERROR_PREFIX.rstrip(":") if strict else "WARN"

    def _fmt(base: str, hint: str, *, kind: str, policy: str,
             tenant: str | None = None, field: str | None = None) -> Finding:
        """Format one violation; strict mode appends the fix hint.

        #2766: a ``Finding`` — blocking under ``--strict`` (where its text is
        the ``ERROR:`` line ``_policy_errors`` selects), in both modes.
        """
        msg = f"  {severity}: {base}"
        if strict:
            msg += f" — fix: {hint}"
        return Finding(msg, kind=kind, blocks="strict", tenant=tenant,
                       policy=policy, field=field)

    for policy_name, policy in sorted(domain_policies.items()):
        # #3116: a policy is judged only as written correctly. One with any
        # problem (`domain_policy_problems`: a shape, a type, an entry, a
        # bound) is the reader's to report — it refuses the whole tree in
        # every mode — and is skipped here; a null policy or null
        # `constraints` is inert.
        if not isinstance(policy, dict) or domain_policy_problems(policy):
            continue
        tenants = policy.get("tenants") or []  # null: no tenant
        constraints = policy.get("constraints") or {}

        forbidden_types = set(constraints.get("forbidden_receiver_types") or [])
        allowed_types = set(constraints.get("allowed_receiver_types") or [])
        enforce_group_by = constraints.get("enforce_group_by") or []
        max_repeat = constraints.get("max_repeat_interval")
        min_group_wait = constraints.get("min_group_wait")
        # #2244: None / false mean "not constrained".
        require_escalation = constraints.get("require_critical_escalation") is True

        # #2490: the bounds are parsed the same way in both modes.
        max_sec: float | None = (None if max_repeat is None
                                 else _parse_policy_duration(max_repeat))
        min_sec: float | None = (None if min_group_wait is None
                                 else _parse_policy_duration(min_group_wait))

        for tenant in tenants:
            if tenant not in routing_configs:
                continue
            # #2243: a sub-route that renders its own AM receiver
            # (`_routing.overrides`, and since #2245 `routes`) is held to the same constraints as the
            # main route. #2252: read from the sub-route's EFFECTIVE values —
            # what it declares, plus what it inherits from the tenant's main
            # route (see list_tenant_subroutes()).
            tenant_rc = routing_configs[tenant]
            if (require_escalation and isinstance(tenant_rc, dict)
                    and tenant_rc.get("receiver")):
                _check_critical_escalation(
                    messages, functools.partial(_fmt, policy=key_segment(policy_name)),
                    policy_name, tenant, tenant_rc)
            targets = [(f"tenant '{tenant}'", None, tenant_rc, frozenset())]
            targets.extend(
                (f"tenant '{tenant}' {ref} ({match})", ref, sub_rc, inherited)
                for ref, match, sub_rc, inherited
                in list_tenant_subroutes(tenant_rc))
            for subject, ref, rc, inherited in targets:
                whose = "the tenant's" if ref is None else f"{ref}'s"

                def _src(key: str, _inh: frozenset = inherited) -> str:
                    """Value-origin note for a key the sub-route inherits."""
                    return (" (inherited from the tenant's main route)"
                            if key in _inh else "")

                def _who(key: str, _inh: frozenset = inherited,
                         _ref: str | None = ref, _whose: str = whose) -> str:
                    """Whose value the fix hint points at, for *key*."""
                    if key in _inh:
                        return (f"the tenant's (which {_ref} inherits) or "
                                f"{_ref}'s own")
                    return _whose

                # #2766: the Finding fields of a violation on this target.
                def _at(key: str, _ref: str | None = ref,
                        _tenant: str = tenant) -> dict:
                    return {"kind": "domain_policy_violation",
                            "policy": key_segment(policy_name), "tenant": _tenant,
                            "field": key if _ref is None else f"{_ref}.{key}"}

                # Check receiver type constraints
                # #2780: a type that is not a string (a mapping or a list —
                # unhashable, it crashed the `in` below — or a scalar such as
                # 5 / true) reads as "" and no policy judges it, as
                # explain-route reads it.
                # build_receiver_config refuses that entry itself
                # (missing_receiver_field, blocking under --validate).
                recv_type = receiver_type(rc.get("receiver"))
                if recv_type:
                    if forbidden_types and recv_type in forbidden_types:
                        messages.append(_fmt(
                            f"domain_policy '{shown_key(policy_name)}', "
                            f"{subject}: receiver type '{shown_value(recv_type, bare=True)}' "
                            f"is forbidden",
                            f"domain forbids {sorted(forbidden_types)}; switch "
                            f"{whose} receiver.type to a compliant type "
                            f"or amend the domain policy", **_at("receiver.type")))
                    if allowed_types and recv_type not in allowed_types:
                        messages.append(_fmt(
                            f"domain_policy '{shown_key(policy_name)}', "
                            f"{subject}: receiver type '{shown_value(recv_type, bare=True)}' "
                            f"not in allowed types {sorted(allowed_types)}",
                            f"switch {whose} receiver.type to one of "
                            f"{sorted(allowed_types)} or amend the domain policy",
                            **_at("receiver.type")))

                # Check max_repeat_interval / min_group_wait — #2490: ONE
                # comparison for both modes; only the level differs (strict
                # ERROR + hint via _fmt, lenient WARN, exit code unchanged).
                for key, base, hint in _timing_bound_violations(
                        policy_name, subject, rc,
                        max_repeat, max_sec, min_group_wait, min_sec,
                        _src, _who):
                    messages.append(_fmt(base, hint, **_at(key)))

                # Check enforce_group_by
                if enforce_group_by:
                    tenant_gb = rc.get("group_by", [])
                    if isinstance(tenant_gb, list):
                        # #2503: judge the list the generator renders — a
                        # non-string element is dropped there, and set() of
                        # an unhashable one (`{a: 1}`) used to crash here.
                        tenant_gb = group_by_problems(tenant_gb)[0]
                        missing = set(enforce_group_by) - set(tenant_gb)
                        if missing:
                            messages.append(_fmt(
                                f"domain_policy '{shown_key(policy_name)}', "
                                f"{subject}: group_by{_src('group_by')} missing required "
                                f"labels: {sorted(missing)}",
                                f"add {sorted(missing)} to {_who('group_by')} group_by "
                                f"(policy requires {sorted(enforce_group_by)})",
                                **_at("group_by")))
                    elif strict:
                        messages.append(_fmt(
                            f"domain_policy '{shown_key(policy_name)}', "
                            f"{subject}: group_by must be a list, got "
                            f"{type(tenant_gb).__name__} — cannot check "
                            f"enforce_group_by",
                            f"define {whose} group_by as a YAML list of "
                            "label names", **_at("group_by")))

    return messages
