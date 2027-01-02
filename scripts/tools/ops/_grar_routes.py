"""Route generation: tenant routes, override expansion, enforced routes, inhibit rules.

One of the route generator's five ``_grar_*`` modules;
generate_alertmanager_routes.py is the CLI. Which of these names it
re-exports is pinned by tests/ops/test_grar_facade_reexports.py.

Functions:
  Override processing (v1.8.0):
    _validate_override_matcher / _build_override_matchers
    _process_override_receiver / _build_override_route
    expand_routing_overrides

  Label-match sub-routes (ADR-104 `routes`, #2245):
    expand_routing_routes (entry predicate: _grar_validate.route_entry_matchers)

  Platform enforced routing (v1.7.0 / v1.10.0 per-tenant {{tenant}} expansion):
    enforced_route_tenants (the tenant set the {{tenant}} shape expands over)
    _build_per_tenant_enforced_route / _build_single_enforced_route
    _build_enforced_routes

  Main route generation:
    _build_tenant_routes / generate_routes

  Per-slot render verdicts (#3076):
    SlotVerdict / tenant_slot_verdicts — for every receiver slot a tenant's
    routing authors (main receiver, overrides[i], routes[i]), the receiver
    rendered for it or why none is

  Severity-dedup inhibit rules (#3899: for every tenant at once; #4097: per cluster):
    build_dedup_inhibit_rules / generate_inhibit_rules
    (pre3899_dedup_inhibit_rule / pre4097_dedup_inhibit_rule /
    pre4355_dedup_inhibit_rules / pre_platform_gate_dedup_inhibit_rules:
    older shapes, recognition only)

  Silence inhibit rules (ADR-103; the same in every output):
    build_silence_inhibit_rules / is_silence_rule
"""
from __future__ import annotations

import copy
import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_validation import value_text  # noqa: E402  (#1560 ⑤-b: values into messages)

from _grar_merge import (  # noqa: E402
    Finding,
    SkippedEntryWarning,
    _apply_timing_params,
    _contains_tenant_placeholder,
    _substitute_tenant,
    SecretBinding,
    build_receiver_config,
    skipped_entry_warning,
    unclassified,
)
from _grar_validate import (  # noqa: E402
    _atom_matches,
    _normalised_rule,
    _side_atoms,
    _quote_matcher_value,
    _split_matcher_element,
    PLATFORM_ALERT_EXCLUSION,
    PLATFORM_ALERT_SOURCE_LABEL,
    PLATFORM_ALERT_SOURCE_VALUE,
    group_by_problem_text,
    group_by_problems,
    receiver_name_collisions,
    route_entry_matchers,
    stale_alert_source_matcher,
    stale_alert_source_text,
    validate_receiver_domains,
)


# ── The receiver names the generator writes ──
# One table: the builders below name receivers with it, and the merge
# (_grar_render) recognises the generator's own receivers by it.
#: A tenant's main receiver is ``tenant-<t>``; its sub-route receivers extend
#: that name (``-override-<i>``, ``-route-<i>``).
TENANT_RECEIVER_PREFIX = "tenant-"
#: The single (matcher-less) enforced NOC route's receiver.
SINGLE_ENFORCED_RECEIVER = "platform-enforced"
#: A per-tenant enforced route's receiver is ``platform-enforced-<t>``.
ENFORCED_RECEIVER_PREFIX = f"{SINGLE_ENFORCED_RECEIVER}-"


def tenant_receiver_name(tenant: str) -> str:
    """``tenant-<t>``: *tenant*'s main receiver."""
    return f"{TENANT_RECEIVER_PREFIX}{tenant}"


def enforced_receiver_name(tenant: str) -> str:
    """``platform-enforced-<t>``: *tenant*'s per-tenant enforced receiver."""
    return f"{ENFORCED_RECEIVER_PREFIX}{tenant}"


def _apply_group_by(route: dict, group_by: object, ctx: str, *,
                    tenant_id: str | None = None,
                    field_prefix: str = "") -> list[str]:
    """Set ``route["group_by"]`` from a written ``group_by``; return its WARNs.

    #2503: the ONE place each of the generator's group_by outputs goes
    through (tenant main route, ``overrides[i]``, ``routes[i]``, both
    ``_routing_enforced`` shapes). null or ``[]`` renders nothing; a value
    that is not a list never gets here from ``load_tenant_tree`` (#3284: it
    refuses the whole tree in every mode), and renders nothing for a caller
    that builds routing by hand. A list is repaired by
    ``_grar_validate.group_by_problems`` — non-string / empty elements, later
    repeats and a ``...`` mixed with labels are dropped, one ``WARN …
    skipping`` line each (blocking under ``--validate``, like every dropped
    entry) — and a list repaired to empty renders no ``group_by`` (the route
    then inherits its parent's). ``--strict`` refuses the same elements
    earlier (``_grar_parse.load_tenant_tree``). #2766: *tenant_id* /
    *field_prefix* (``"overrides[0]."``) are only the lines' ``Finding``
    fields; *ctx* stays the text.
    """
    if not (group_by and isinstance(group_by, list)):
        return []
    kept, problems = group_by_problems(group_by)
    if kept:
        route["group_by"] = kept
    return [skipped_entry_warning(f"  WARN: {ctx}: {group_by_problem_text(f'group_by[{idx}]', kind, value)}, skipping",
                                  kind="routing_group_by_invalid", tenant=tenant_id,
                                  field=f"{field_prefix}group_by[{idx}]")
            for idx, kind, value in problems]


def enforced_route_tenants(routing_configs: dict[str, dict],
                           tenants: Iterable[str]) -> list[str]:
    """The tenants a ``{{tenant}}`` ``_routing_enforced`` expands over, sorted.

    #2519: EVERY tenant the generator recognises — *tenants* is
    ``load_tenant_tree``'s ``dedup_configs`` keys (every valid tenant id
    it loaded: threshold-only, ``_silent_mode``-only, ``_routing: disable``
    and refused ``_routing`` included; an id ``is_valid_tenant_id`` refuses
    is never in it) — not only the ones with a resolved routing. The route
    is the platform's, so a tenant leaving ``_routing`` out does not leave
    the NOC channel. *routing_configs* is unioned in: a routed tenant is
    always a recognised one.

    ⛔ *tenants* has no default anywhere on this path (``generate_routes`` /
    ``_build_enforced_routes`` take it keyword-only, required): a default of
    "the routed set" is how #2519 shipped — a caller that forgets it must
    get a TypeError, not the narrower set.
    """
    return sorted(set(routing_configs) | set(tenants))


def enforced_match_invalid(enforced_routing: object) -> bool:
    """Whether ``_routing_enforced.match`` is written but is not a list of
    non-empty strings (#2989).

    The enforced route takes ``match`` only as a list of Alertmanager matcher
    strings (``['severity="critical"']``; tenant-config schema
    ``definitions.routingEnforced.match``, ``type: array`` of strings). A
    mapping — the ``routes[i].match`` spelling ``{severity: critical}`` — a
    string or a number used to be dropped without a word, so the NOC route
    received EVERY alert; a list element that is not a non-empty string
    (``1``, ``~``, ``{severity: critical}``, ``''``) was copied into
    ``matchers`` as is, which the render crashed on (``re.match`` on a
    non-string) or Alertmanager refuses. Absent / null and ``[]`` stay "no
    matcher" (every alert, as documented). Elements are judged as PyYAML
    reads them (an unquoted ``yes`` is a boolean).
    """
    if not isinstance(enforced_routing, dict):
        return False
    match = enforced_routing.get("match")
    if match is None:
        return False
    if not isinstance(match, list):
        return True
    # Whitespace-only counts as empty: `' '` would reach `matchers` verbatim.
    return any(not (isinstance(m, str) and m.strip()) for m in match)


def enforced_match_invalid_text(where: str, value: object) -> str:
    """The refusal line's text for ``enforced_match_invalid`` (no prefix)."""
    return (f"_routing_enforced{where}: 'match' must be a list of Alertmanager "
            f"matcher strings, each non-empty (e.g. ['severity=\"critical\"']), got "
            f"{value_text(value)} — platform-enforced (NOC) routing "
            f"is NOT rendered (no NOC route exists at all), skipping")


def enforced_group_by_problems(enforced_routing: object, tenants: list[str], *,
                               secrets: SecretBinding | None = None,
                               allowed_domains: list[str] | None = None,
                               ) -> list[tuple[str, int, str, object]]:
    """``(ctx, index, kind, value)`` per bad group_by element of the
    ``_routing_enforced`` routes the generator renders (#2503 round 2).

    The ``--strict`` twin of ``_apply_group_by`` on the enforced routes, so
    strict is never laxer than the render's ``WARN … skipping``: the
    ``{{tenant}}`` shape is judged per tenant AFTER substitution (a tenant
    id can repeat a listed label), and a route the generator does not render
    — no ``receiver``, or one ``build_receiver_config`` refuses — is not
    judged (F4). ``ctx`` matches the render's WARN (``_routing_enforced`` /
    ``_routing_enforced (<tenant>)``).

    Whether the render renders the route is ``build_receiver_config`` with
    the render's own *secrets* and *allowed_domains*: one judgement, one set
    of inputs (#1560 ⑤-b).
    """
    out: list[tuple[str, int, str, object]] = []
    if not isinstance(enforced_routing, dict) or not enforced_routing.get("receiver"):
        return out

    def judge(ctx: str, cfg: dict, receiver_ctx: str, owner: str | None) -> None:
        group_by = cfg.get("group_by")
        if not (group_by and isinstance(group_by, list)):
            return
        # #1560: the owner as the render gives it (see
        # _build_per_tenant_enforced_route), and the render's binding.
        if build_receiver_config(cfg.get("receiver"), receiver_ctx, owner_tenant=owner,
                                 secrets=secrets, allowed_domains=allowed_domains)[0] is None:
            return
        out.extend((ctx, idx, kind, value)
                   for idx, kind, value in group_by_problems(group_by)[1])

    if _contains_tenant_placeholder(enforced_routing):
        for tenant in sorted(tenants):
            judge(f"_routing_enforced ({tenant})",
                  _substitute_tenant(enforced_routing, tenant),
                  enforced_receiver_name(tenant), tenant)
    else:
        judge("_routing_enforced", enforced_routing, SINGLE_ENFORCED_RECEIVER, None)
    return out


# ============================================================
# Per-slot render verdicts (#3076)
# ============================================================

@dataclass(frozen=True)
class SlotVerdict:
    """What the generator did with one receiver slot of a tenant's routing.

    ⛔ The one record of "which receivers exist" for a consumer that tests or
    lists them (notification_tester): it is written at the very branch that
    renders or drops the slot, so a consumer never decides that again (#3076:
    the tester's own walk of ``_routing`` tested entries this generator drops).

    slot: ``receiver`` (the main receiver), ``overrides[i]`` / ``routes[i]``
      (index into the authored list), or ``overrides`` / ``routes`` when that
      value is not a list (the whole set is dropped).
    receiver: the authored receiver object of the slot, as written (None when
      the entry is not a mapping or has no ``receiver``).
    receiver_name: the Alertmanager receiver rendered for it; None = not
      rendered.
    stage: None when rendered, else where it was dropped — ``entry`` (the
      entry itself: not a mapping, no usable matcher, an unsupported key),
      ``receiver`` (its receiver: missing, refused by build_receiver_config or
      by the --policy domain allowlist), ``parent`` (the tenant's main
      receiver is not rendered, so no child is).
    reason: the ``SkippedEntryWarning`` line (the same object as in the
      warning stream) that dropped it; None when rendered.
    """

    tenant: str
    slot: str
    receiver: object
    receiver_name: str | None
    stage: str | None
    reason: Finding | None

    @property
    def rendered(self) -> bool:
        return self.receiver_name is not None


def _slot_receiver(entry: object) -> object:
    return entry.get("receiver") if isinstance(entry, dict) else None


def _note_rendered(verdicts: list[SlotVerdict] | None, tenant: str, slot: str,
                   receiver: object, receiver_name: str) -> None:
    if verdicts is not None:
        verdicts.append(SlotVerdict(tenant, slot, receiver, receiver_name,
                                    None, None))


def _note_skipped(verdicts: list[SlotVerdict] | None, tenant: str, slot: str,
                  receiver: object, stage: str, warnings: list[str],
                  start: int) -> None:
    """Record *slot* as dropped at *stage*, with the line that dropped it.

    The reason is chosen among the ``SkippedEntryWarning`` lines emitted while
    the slot was processed (``warnings[start:]``) whose ``field`` is the slot
    itself or lies under it — never merely the first line since *start*. A
    ``--policy`` domain refusal is preferred: the domain check runs only after
    the receiver was accepted, so when one is there it is what dropped the
    slot, whatever else the slot reported first."""
    if verdicts is None:
        return
    own = [w for w in warnings[start:]
           if isinstance(w, SkippedEntryWarning) and _field_in_slot(w.field, slot)]
    reason = next((w for w in own if w.kind == "receiver_domain_not_allowed"),
                  own[0] if own else None)
    verdicts.append(SlotVerdict(tenant, slot, receiver, None, stage, reason))


def _field_in_slot(field: str | None, slot: str) -> bool:
    """Whether a finding's ``field`` is *slot* or a path under it
    (``receiver`` / ``receiver.url``, ``overrides[0]`` / ``overrides[0].receiver``)."""
    return field is not None and (field == slot or field.startswith(slot + "."))


def _child_slots(cfg: dict) -> list[tuple[str, str, object]]:
    """``(slot, ref, receiver)`` per child slot *cfg* authors, in render order
    (overrides, then routes), with the same presence rules as
    ``expand_routing_overrides`` / ``expand_routing_routes``; ``ref`` is how
    their WARN lines name the slot."""
    out: list[tuple[str, str, object]] = []
    overrides = cfg.get("overrides", [])
    if overrides:
        if isinstance(overrides, list):
            out.extend((f"overrides[{i}]", f"override[{i}]", _slot_receiver(e))
                       for i, e in enumerate(overrides))
        else:
            out.append(("overrides", "'overrides'", None))
    entries = cfg.get("routes")
    if not (entries is None or entries == []):
        if isinstance(entries, list):
            out.extend((f"routes[{i}]", f"routes[{i}]", _slot_receiver(e))
                       for i, e in enumerate(entries))
        else:
            out.append(("routes", "'routes'", None))
    return out


def _drop_unrendered_main(tenant: str, cfg: dict, warnings: list[str],
                          verdicts: list[SlotVerdict] | None, start: int) -> None:
    """The tenant's main receiver is not rendered (its WARN is already in
    ``warnings[start:]``): record that, and drop every child slot with one
    blocking line of its own (#3076) — the children hang under the main route,
    so none of them is rendered either, and until now only the main receiver
    was named."""
    _note_skipped(verdicts, tenant, "receiver", cfg.get("receiver"), "receiver",
                  warnings, start)
    for slot, ref, receiver in _child_slots(cfg):
        start = len(warnings)
        warnings.append(skipped_entry_warning(
            f"  WARN: {tenant}: {ref} not rendered: the tenant's main receiver "
            "is not rendered, skipping",
            kind="parent_receiver_not_rendered", tenant=tenant, field=slot))
        _note_skipped(verdicts, tenant, slot, receiver, "parent", warnings, start)


def tenant_slot_verdicts(tenant: str, routing: dict,
                         allowed_domains: list[str] | None = None,
                         secrets: SecretBinding | None = None,
                         ) -> list[SlotVerdict]:
    """Every receiver slot of *tenant*'s resolved *routing*, as
    ``_build_tenant_routes`` renders or drops it: the main receiver first,
    then overrides[i], then routes[i] (#3076). *secrets*: the policy's
    ``shared_secrets`` and the mount root (#1560; None: no policy)."""
    verdicts: list[SlotVerdict] = []
    _build_tenant_routes({tenant: routing}, allowed_domains, verdicts=verdicts,
                         secrets=secrets)
    return verdicts


# ============================================================
# Routing Override Processing (Tenant-level alert routing overrides)
# ============================================================

# #3692: every `metric_group` the shipped rule packs carry — the values an
# override's `metric_group:` can match among the shipped alerts. GENERATED into
# _rule_packs_generated from the shipped rule packs (`make rulepack-regen`;
# check_threshold_registry.py --ci fails while it is stale), because the
# generator runs where the rule packs are not (the da-tools image ships no
# repo tree). tests/ops/test_grar_override_metric_group.py holds it to the
# packs as Prometheus reads them.
from _rule_packs_generated import SHIPPED_METRIC_GROUPS  # noqa: E402


def _unknown_metric_group_warning(override: dict, idx: int, tenant: str) -> list[str]:
    """#3692: an override matching a metric_group no shipped alert carries.

    Advisory (``blocks="never"``): the tenant's own rules (migrate_rule
    output, a BYO pack, a custom SLO alert's ``slo_<name>``) may carry it.
    It is what a renamed group (``liveness`` → ``mariadb_liveness``) leaves
    behind in an override that would otherwise route nothing, silently."""
    mg = override.get("metric_group")
    # `slo_` is the custom-alert compiler's prefix (custom_alert_compile.go,
    # `slo_{{ $labels.name }}`): a tenant's own SLO alert, by name.
    if not isinstance(mg, str) or mg in SHIPPED_METRIC_GROUPS or mg.startswith("slo_"):
        return []
    return [Finding(
        f"  WARN: {tenant}: override[{idx}] metric_group {value_text(mg)} is the "
        "group of no shipped rule pack alert, so it routes nothing unless your "
        "own rules carry that group (a group renamed in a release — e.g. "
        "liveness → mariadb_liveness / mongodb_liveness, #3692 — leaves an "
        "override like this)",
        kind="unknown_override_metric_group", blocks="never", tenant=tenant,
        field=f"overrides[{idx}].metric_group")]


def _validate_override_matcher(override: dict, idx: int, tenant: str) -> tuple[bool, list[str], bool, bool]:
    """Validate override has exactly one of alertname or metric_group.

    Returns (is_valid, warnings, has_alertname, has_metric_group).
    """
    warnings = []
    has_alertname = "alertname" in override and override["alertname"]
    has_metric_group = "metric_group" in override and override["metric_group"]

    if not has_alertname and not has_metric_group:
        warnings.append(
            skipped_entry_warning(f"  WARN: {tenant}: override[{idx}] must have either "
                                  "'alertname' or 'metric_group', skipping",
                                  kind="empty_override_matcher", tenant=tenant,
                                  field=f"overrides[{idx}]"))
        return False, warnings, has_alertname, has_metric_group

    if has_alertname and has_metric_group:
        warnings.append(
            skipped_entry_warning(f"  WARN: {tenant}: override[{idx}] has both 'alertname' and "
                                  "'metric_group' (exactly one required), skipping",
                                  kind="conflicting_override_matcher", tenant=tenant,
                                  field=f"overrides[{idx}]"))
        return False, warnings, has_alertname, has_metric_group

    return True, warnings, has_alertname, has_metric_group


def _build_override_matchers(override: dict, tenant: str, has_alertname: bool) -> list[str]:
    """Build matcher list based on override type (alertname or metric_group).

    #2252: the list carries ONLY the override's own matcher. The override
    route is rendered as a CHILD of the tenant's main route, and the
    ``tenant="<id>"`` matcher lives on that parent alone — Alertmanager only
    descends into a child after the parent matched, so the tenant scope is
    enforced by the tree, not repeated here. ``tenant`` stays in the
    signature for the facade re-export contract; it is not used.
    """
    del tenant  # scope comes from the parent route (#2252)
    if has_alertname:
        alertname = override["alertname"]
        return [f'alertname="{alertname}"']
    metric_group = override["metric_group"]
    return [f'metric_group="{metric_group}"']


def _process_override_receiver(override: dict, idx: int, tenant: str,
                               allowed_domains: list[str] | None,
                               secrets: SecretBinding | None = None,
                               ) -> tuple[dict | None, list[str]]:
    """Process receiver config for a single override.

    Returns (am_config, warnings) — am_config is None if invalid.
    """
    warnings = []
    receiver_obj = override.get("receiver")
    if not receiver_obj:
        warnings.append(skipped_entry_warning(f"  WARN: {tenant}: override[{idx}] missing 'receiver', skipping",
                                              kind="missing_receiver_field", tenant=tenant,
                                              field=f"overrides[{idx}].receiver"))
        return None, warnings

    am_config, recv_warnings = build_receiver_config(
        receiver_obj, f"{tenant}-override-{idx}",
        tenant_id=tenant, field=f"overrides[{idx}].receiver",
        owner_tenant=tenant, secrets=secrets, allowed_domains=allowed_domains)
    warnings.extend(recv_warnings)
    if am_config is None:
        return None, warnings

    # Domain allowlist check (SSRF prevention)
    if allowed_domains:
        domain_warnings = validate_receiver_domains(
            receiver_obj, f"{tenant}-override-{idx}", allowed_domains,
            tenant_id=tenant, receiver_field=f"overrides[{idx}].receiver")
        warnings.extend(domain_warnings)
        if any("not in allowed_domains" in w for w in domain_warnings):
            return None, warnings

    return am_config, warnings


def _build_override_route(idx: int, tenant: str, matchers: list[str],
                         override: dict) -> tuple[dict, list[str]]:
    """Build a sub-route dict for an override with timing parameters.

    Returns (route_dict, timing_warnings).
    """
    warnings = []
    sub_route = {
        "matchers": matchers,
        "receiver": f"{tenant_receiver_name(tenant)}-override-{idx}",
    }

    # Optional: group_by from override (#2503: repaired, WARN per dropped element)
    warnings.extend(_apply_group_by(sub_route, override.get("group_by"),
                                    f"{tenant}: override[{idx}]", tenant_id=tenant,
                                    field_prefix=f"overrides[{idx}]."))

    # Optional: timing parameters with guardrails
    timing, timing_warnings = _apply_timing_params(
        override, f"{tenant}-override-{idx}", tenant_id=tenant,
        field_prefix=f"overrides[{idx}].")
    warnings.extend(timing_warnings)
    sub_route.update(timing)

    return sub_route, warnings


def expand_routing_overrides(tenant: str, routing_config: dict, allowed_domains: list[str] | None = None,
                             verdicts: list[SlotVerdict] | None = None,
                             secrets: SecretBinding | None = None,
                             ) -> tuple[list[dict], list[dict], list[str]]:
    """Expand per-rule routing overrides into sub-routes.

    v1.8.0: Supports per-alertname or per-metric_group receiver overrides.
    #2252: each override becomes a CHILD route of the tenant's main route
    (``_build_tenant_routes`` nests them under ``routes:``), matched in list
    order before the parent's own receiver applies. A child carries only its
    own matcher + receiver + whatever timing / ``group_by`` it declares;
    everything it leaves out is inherited from the tenant's main route by
    Alertmanager (``dispatch/route.go`` ``NewRoute`` copies the parent's
    ``RouteOpts`` before applying the child's own). ⚠ ``mute_time_intervals``
    / ``active_time_intervals`` are NOT inherited that way (AM overwrites
    them per node) — if this generator ever emits them, write them on every
    level.

    Args:
        tenant: tenant name for error messages and matchers.
        routing_config: dict containing optional 'overrides' list.
        allowed_domains: domain allowlist for webhook validation (may be None).
        verdicts: when given, one ``SlotVerdict`` per override slot is
          appended (#3076).

    Returns:
        (sub_routes, override_receivers, warnings) where:
        - sub_routes: list of Alertmanager child-route dicts (nested under the
          tenant's main route as its ``routes``; no ``tenant`` matcher)
        - override_receivers: list of receiver dicts to append to receivers list
        - warnings: list of warning/error strings
    """
    sub_routes = []
    override_receivers = []
    warnings = []

    overrides = routing_config.get("overrides", [])
    if not overrides:
        return sub_routes, override_receivers, warnings

    if not isinstance(overrides, list):
        warnings.append(skipped_entry_warning(f"  WARN: {tenant}: 'overrides' must be a list, skipping",
                                              kind="invalid_override_entry", tenant=tenant,
                                              field="overrides"))
        _note_skipped(verdicts, tenant, "overrides", None, "entry", warnings, 0)
        return sub_routes, override_receivers, warnings

    for idx, override in enumerate(overrides):
        slot, start = f"overrides[{idx}]", len(warnings)
        if not isinstance(override, dict):
            warnings.append(skipped_entry_warning(f"  WARN: {tenant}: override[{idx}] must be a dict, skipping",
                                                  kind="invalid_override_entry", tenant=tenant,
                                                  field=f"overrides[{idx}]"))
            _note_skipped(verdicts, tenant, slot, None, "entry", warnings, start)
            continue

        # Validate exactly one of alertname or metric_group is set
        is_valid, val_warnings, has_alertname, has_metric_group = _validate_override_matcher(
            override, idx, tenant)
        warnings.extend(val_warnings)
        if not is_valid:
            _note_skipped(verdicts, tenant, slot, override.get("receiver"), "entry",
                          warnings, start)
            continue
        if has_metric_group:
            warnings.extend(_unknown_metric_group_warning(override, idx, tenant))

        # Build matcher list
        matchers = _build_override_matchers(override, tenant, has_alertname)

        # Process receiver config
        am_config, recv_warnings = _process_override_receiver(override, idx, tenant, allowed_domains,
                                                              secrets)
        warnings.extend(recv_warnings)
        if am_config is None:
            _note_skipped(verdicts, tenant, slot, override.get("receiver"), "receiver",
                          warnings, start)
            continue

        # Build sub-route with timing parameters
        receiver_name = f"{tenant_receiver_name(tenant)}-override-{idx}"
        sub_route, timing_warnings = _build_override_route(idx, tenant, matchers, override)
        warnings.extend(timing_warnings)

        sub_routes.append(sub_route)

        # Build receiver entry
        receiver = {"name": receiver_name}
        receiver.update(am_config)
        override_receivers.append(receiver)
        _note_rendered(verdicts, tenant, slot, override.get("receiver"), receiver_name)

    return sub_routes, override_receivers, warnings


# ============================================================
# Label-match sub-routes (ADR-104 `routes`, #2245)
# ============================================================

def _route_receiver_name(tenant: str, idx: int) -> str:
    """AM receiver name for ``routes[idx]`` — distinct from the override
    receivers (``tenant-<t>-override-<idx>``) of the same tenant."""
    return f"{tenant_receiver_name(tenant)}-route-{idx}"


def expand_routing_routes(tenant: str, routing_config: dict,
                          allowed_domains: list[str] | None = None,
                          verdicts: list[SlotVerdict] | None = None,
                          secrets: SecretBinding | None = None,
                          ) -> tuple[list[dict], list[dict], list[str]]:
    """Expand ADR-104 label-match ``routes`` into child routes (#2245).

    Each valid entry becomes a CHILD of the tenant's main route, placed by
    ``_build_tenant_routes`` AFTER the override children, so the order is
    overrides → routes → the main route's own receiver. A child carries its
    own equality matchers + receiver + whatever timing / ``group_by`` it
    declares; the rest is inherited from the tenant's main route by
    Alertmanager (see ``expand_routing_overrides``).

    Invalid entries are skipped with a ``WARN … skipping`` line, like invalid
    overrides — which ``--validate`` (and validate-config's routes row)
    treats as blocking.

    *verdicts*: as in ``expand_routing_overrides`` (#3076).

    Returns:
        (sub_routes, receivers, warnings), same shape as
        ``expand_routing_overrides``.
    """
    sub_routes: list[dict] = []
    receivers: list[dict] = []
    warnings: list[str] = []

    entries = routing_config.get("routes")
    if entries is None or entries == []:
        return sub_routes, receivers, warnings
    if not isinstance(entries, list):
        warnings.append(skipped_entry_warning(f"  WARN: {tenant}: 'routes' must be a list, skipping",
                                              kind="invalid_route_entry", tenant=tenant,
                                              field="routes"))
        _note_skipped(verdicts, tenant, "routes", None, "entry", warnings, 0)
        return sub_routes, receivers, warnings

    for idx, entry in enumerate(entries):
        ctx = f"{tenant}-route-{idx}"
        slot, start = f"routes[{idx}]", len(warnings)
        # Structural checks (dict, supported keys, equality `match`) are the
        # SAME predicate list_tenant_subroutes uses, so domain policy sees
        # exactly the entries rendered here.
        matchers, matcher_warnings = route_entry_matchers(entry, idx, tenant)
        warnings.extend(matcher_warnings)
        if matchers is None:
            _note_skipped(verdicts, tenant, slot, _slot_receiver(entry), "entry",
                          warnings, start)
            continue

        receiver_obj = entry.get("receiver")
        if not receiver_obj:
            warnings.append(skipped_entry_warning(f"  WARN: {tenant}: routes[{idx}] missing "
                                                  "'receiver', skipping",
                                                  kind="missing_receiver_field", tenant=tenant,
                                                  field=f"routes[{idx}].receiver"))
            _note_skipped(verdicts, tenant, slot, receiver_obj, "receiver", warnings, start)
            continue
        am_config, recv_warnings = build_receiver_config(
            receiver_obj, ctx, tenant_id=tenant, field=f"routes[{idx}].receiver",
            owner_tenant=tenant, secrets=secrets, allowed_domains=allowed_domains)
        warnings.extend(recv_warnings)
        if am_config is None:
            _note_skipped(verdicts, tenant, slot, receiver_obj, "receiver", warnings, start)
            continue
        if allowed_domains:
            domain_warnings = validate_receiver_domains(
                receiver_obj, ctx, allowed_domains, tenant_id=tenant,
                receiver_field=f"routes[{idx}].receiver")
            warnings.extend(domain_warnings)
            if any("not in allowed_domains" in w for w in domain_warnings):
                _note_skipped(verdicts, tenant, slot, receiver_obj, "receiver",
                              warnings, start)
                continue

        receiver_name = _route_receiver_name(tenant, idx)
        sub_route: dict = {"matchers": matchers, "receiver": receiver_name}
        warnings.extend(_apply_group_by(sub_route, entry.get("group_by"),
                                        f"{tenant}: routes[{idx}]", tenant_id=tenant,
                                        field_prefix=f"routes[{idx}]."))
        timing, timing_warnings = _apply_timing_params(
            entry, ctx, tenant_id=tenant, field_prefix=f"routes[{idx}].")
        warnings.extend(timing_warnings)
        sub_route.update(timing)
        sub_routes.append(sub_route)

        receiver = {"name": receiver_name}
        receiver.update(am_config)
        receivers.append(receiver)
        _note_rendered(verdicts, tenant, slot, receiver_obj, receiver_name)

    return sub_routes, receivers, warnings


# ============================================================
# Platform Enforced Routing (NOC/SRE always-on notifications)
# ============================================================

def _build_per_tenant_enforced_route(tenant: str, enforced_routing: dict,
                                      allowed_domains: list[str] | None,
                                      secrets: SecretBinding | None = None,
                                      ) -> tuple[dict | None, dict | None, list[str]]:
    """Build a single per-tenant enforced route with receiver.

    Returns (route_dict, receiver_dict, warnings) — both None if invalid.
    """
    warnings = []
    substituted = _substitute_tenant(enforced_routing, tenant)
    sub_receiver = substituted.get("receiver")
    # #1560 design choice: a per-tenant ({{tenant}}) enforced receiver is
    # written by the platform, but it is bound like the tenant's own — its
    # owner is the tenant it is expanded for, so `{secret: {key}}` names
    # da-<tenant>. The platform-wide one (_build_single_enforced_route) has
    # no owner and can use a shared Secret only.
    am_config, recv_warnings = build_receiver_config(
        sub_receiver, enforced_receiver_name(tenant),
        field="_routing_enforced.receiver",
        owner_tenant=tenant, secrets=secrets, allowed_domains=allowed_domains)
    warnings.extend(recv_warnings)
    if am_config is None:
        return None, None, warnings

    if allowed_domains:
        domain_warnings = validate_receiver_domains(
            sub_receiver, enforced_receiver_name(tenant), allowed_domains,
            receiver_field="_routing_enforced.receiver")
        warnings.extend(domain_warnings)
        if any("not in allowed_domains" in w for w in domain_warnings):
            return None, None, warnings

    receiver_name = enforced_receiver_name(tenant)
    route = {
        "matchers": [f'tenant="{tenant}"'],
        "receiver": receiver_name,
        "continue": True,
    }

    # Optional extra matchers (also substituted)
    match = substituted.get("match")
    if match and isinstance(match, list):
        route["matchers"].extend(match)

    warnings.extend(_apply_group_by(route, substituted.get("group_by"),
                                    f"_routing_enforced ({tenant})",
                                    field_prefix="_routing_enforced."))

    timing, timing_warnings = _apply_timing_params(
        substituted, enforced_receiver_name(tenant),
        field_prefix="_routing_enforced.")
    warnings.extend(timing_warnings)
    route.update(timing)

    receiver = {"name": receiver_name}
    receiver.update(am_config)
    return route, receiver, warnings


def _build_single_enforced_route(enforced_routing: dict,
                                 allowed_domains: list[str] | None,
                                 secrets: SecretBinding | None = None,
                                 ) -> tuple[dict | None, dict | None, list[str]]:
    """Build a single platform-wide enforced route with receiver.

    Returns (route_dict, receiver_dict, warnings) — both None if invalid.
    """
    warnings = []
    enforced_receiver = enforced_routing.get("receiver")
    # #1560: no tenant owns the platform-wide receiver (owner None): a
    # tenant's own Secret is refused here, a listed shared one is not.
    am_config, recv_warnings = build_receiver_config(
        enforced_receiver, SINGLE_ENFORCED_RECEIVER, field="_routing_enforced.receiver",
        owner_tenant=None, secrets=secrets, allowed_domains=allowed_domains)
    warnings.extend(recv_warnings)
    if am_config is None:
        return None, None, warnings

    # Domain allowlist check for platform receiver too
    if allowed_domains:
        domain_warnings = validate_receiver_domains(
            enforced_receiver, SINGLE_ENFORCED_RECEIVER, allowed_domains,
            receiver_field="_routing_enforced.receiver")
        warnings.extend(domain_warnings)
        if any("not in allowed_domains" in w for w in domain_warnings):
            warnings.append(unclassified(
                "  WARN: _routing_enforced: receiver blocked by domain policy",
                blocks="never"))
            return None, None, warnings

    receiver_name = SINGLE_ENFORCED_RECEIVER
    route = {
        "receiver": receiver_name,
        "continue": True,
    }

    # Optional matchers
    match = enforced_routing.get("match")
    if match and isinstance(match, list):
        route["matchers"] = match

    # Optional group_by
    warnings.extend(_apply_group_by(route, enforced_routing.get("group_by"),
                                    "_routing_enforced",
                                    field_prefix="_routing_enforced."))

    # Timing parameters with guardrails
    timing, timing_warnings = _apply_timing_params(
        enforced_routing, SINGLE_ENFORCED_RECEIVER, field_prefix="_routing_enforced.")
    warnings.extend(timing_warnings)
    route.update(timing)

    receiver = {"name": receiver_name}
    receiver.update(am_config)
    return route, receiver, warnings


def _build_enforced_routes(enforced_routing: dict, routing_configs: dict[str, dict],
                           allowed_domains: list[str] | None = None,
                           *, tenants: Iterable[str],
                           secrets: SecretBinding | None = None,
                           ) -> tuple[list[dict], list[dict], list[str]]:
    """Generate platform-enforced Alertmanager routes and receivers.

    Implements platform-wide Enforced Routing with continue: true to ensure
    NOC (Network Operations Center) always receives notifications. Supports
    both single platform-wide routes and per-tenant routes via {{tenant}} expansion.

    Routing Modes:
      - v1.7.0: Single enforced route (continue: true) applies to all alerts
      - v1.10.0: Per-tenant expansion when _routing_enforced contains {{tenant}}
        placeholder — each tenant gets a separate enforced route with tenant=<name> matcher
        (#2519: every tenant of ``enforced_route_tenants``, routed or not)

    Args:
        enforced_routing: _routing_enforced config dict or None
        routing_configs: {tenant_name: routing_config}
        tenants: keyword-only, required — every tenant the generator
            recognises (``dedup_configs`` keys) for {{tenant}} expansion;
            see ``enforced_route_tenants``
        allowed_domains: optional fnmatch domain patterns for webhook URL validation (SSRF protection)

    Returns:
        (routes_list, receivers_list, warnings_list) where:
        - routes: enforced route dicts with continue: true
        - receivers: platform-enforced receiver dicts
        - warnings: domain validation, receiver config errors, etc.
    """
    routes = []
    receivers = []
    warnings = []

    if not enforced_routing or not isinstance(enforced_routing, dict):
        return routes, receivers, warnings

    enforced_receiver = enforced_routing.get("receiver")
    if not enforced_receiver:
        warnings.append(skipped_entry_warning(
            "  WARN: _routing_enforced: missing 'receiver', skipping enforced route",
            kind="missing_receiver_field", field="_routing_enforced.receiver"))
        return routes, receivers, warnings

    # #2989: the loader (_grar_parse._parse_platform_config) never enables a
    # block whose `match` is not a list; refused here too, so no caller of the
    # builders can render a NOC route that drops its `match` and catches
    # every alert. Both shapes: substitution never changes the type.
    if enforced_match_invalid(enforced_routing):
        warnings.append(skipped_entry_warning(
            "  WARN: " + enforced_match_invalid_text("", enforced_routing["match"]),
            kind="routing_enforced_match_invalid", field="_routing_enforced.match"))
        return routes, receivers, warnings

    if _contains_tenant_placeholder(enforced_routing):
        # Per-tenant enforced routes: expand {{tenant}} for each tenant
        for tenant in enforced_route_tenants(routing_configs, tenants):
            route, receiver, route_warnings = _build_per_tenant_enforced_route(
                tenant, enforced_routing, allowed_domains, secrets)
            warnings.extend(route_warnings)
            if route is not None and receiver is not None:
                routes.append(route)
                receivers.append(receiver)
    else:
        # Single platform-wide enforced route
        route, receiver, route_warnings = _build_single_enforced_route(
            enforced_routing, allowed_domains, secrets)
        warnings.extend(route_warnings)
        if route is not None and receiver is not None:
            routes.append(route)
            receivers.append(receiver)

    return routes, receivers, warnings


# ============================================================
# Main Route Generation (Tenant routing + inhibit rules)
# ============================================================

def _build_tenant_routes(routing_configs: dict[str, dict], allowed_domains: list[str] | None = None,
                         sources: list[tuple[str, str]] | None = None,
                         verdicts: list[SlotVerdict] | None = None,
                         secrets: SecretBinding | None = None,
                         ) -> tuple[list[dict], list[dict], list[str]]:
    """Generate tenant-specific Alertmanager routes and receivers.

    Iterates over all tenants and produces their main routing configuration,
    including any per-rule routing overrides (v1.8.0). Each tenant route is
    matched by tenant=<name> label and routed to a tenant-specific receiver.

    Processing Per Tenant:
      1. Validate receiver config (required, must have type)
      2. Build Alertmanager receiver config (webhook, email, slack, etc.)
      3. Apply domain policy constraints if allowed_domains is provided
      4. Expand per-rule routing overrides, then the ADR-104 label-match
         ``routes`` (#2245)
      5. Build tenant route with matchers, receiver name, timing, and group_by,
         carrying the override routes and then the ``routes`` children as its
         children (#2252 / #2245)

    Args:
        routing_configs: {tenant_name: routing_config_dict} resolved from defaults and overrides
        allowed_domains: optional fnmatch domain patterns for webhook URL validation (SSRF protection)
        sources: when given, one ``(receiver_name, source)`` pair is appended
          per receiver emitted, in the same order (#2279: the duplicate-name
          check names where each receiver came from — the name alone is the
          ambiguous thing).
        verdicts: when given, one ``SlotVerdict`` per receiver slot is
          appended, per tenant: the main receiver, then overrides[i], then
          routes[i] (#3076). When the main receiver is not rendered, every
          child slot is dropped with a blocking ``parent_receiver_not_rendered``
          line of its own — written whether or not *verdicts* is given.

    Returns:
        (routes_list, receivers_list, warnings_list) where:
        - routes: one top-level route per tenant; per-rule overrides are its
          ``routes`` children, so an override's undeclared timing / group_by
          is inherited from the tenant route, not from the root (#2252)
        - receivers: tenant receiver dicts built from routing_configs
        - warnings: validation warnings (domain policy, missing receiver, etc.)
    """
    routes = []
    receivers = []
    warnings = []

    for tenant in sorted(routing_configs.keys()):
        cfg = routing_configs[tenant]
        main_start = len(warnings)

        # 驗證 receiver（必要欄位，須為含 type 的 dict）
        receiver_obj = cfg.get("receiver")
        if not receiver_obj:
            warnings.append(skipped_entry_warning(f"  WARN: {tenant}: missing required 'receiver', skipping",
                                                  kind="missing_receiver_field", tenant=tenant,
                                                  field="receiver"))
            _drop_unrendered_main(tenant, cfg, warnings, verdicts, main_start)
            continue

        # 從結構化物件建立 receiver config
        am_config, recv_warnings = build_receiver_config(
            receiver_obj, tenant, tenant_id=tenant,
            owner_tenant=tenant, secrets=secrets, allowed_domains=allowed_domains)
        warnings.extend(recv_warnings)
        if am_config is None:
            _drop_unrendered_main(tenant, cfg, warnings, verdicts, main_start)
            continue

        # Domain allowlist 檢查（SSRF 防護）
        if allowed_domains:
            domain_warnings = validate_receiver_domains(
                receiver_obj, tenant, allowed_domains, tenant_id=tenant)
            warnings.extend(domain_warnings)
            if any("not in allowed_domains" in w for w in domain_warnings):
                _drop_unrendered_main(tenant, cfg, warnings, verdicts, main_start)
                continue

        child_verdicts: list[SlotVerdict] | None = [] if verdicts is not None else None

        # v1.8.0: 展開 per-rule routing overrides。#2252：它們是 tenant 主 route
        # 的子路由（見下方 routes 欄位），不是與主 route 同層的兄弟——同層時
        # override 沒寫的 timing / group_by 會繼承 root，而不是 tenant。
        override_sub_routes, override_receivers, override_warnings = \
            expand_routing_overrides(tenant, cfg, allowed_domains=allowed_domains,
                                     verdicts=child_verdicts, secrets=secrets)
        warnings.extend(override_warnings)
        receivers.extend(override_receivers)
        _record_sources(sources, override_receivers, tenant, "overrides",
                        f"{tenant_receiver_name(tenant)}-override-")

        # #2245：ADR-104 的 label 等值子路由（profile 或 tenant 的 `routes`），
        # 同樣掛在主 route 底下，排在 overrides 之後。
        label_sub_routes, label_receivers, label_warnings = \
            expand_routing_routes(tenant, cfg, allowed_domains=allowed_domains,
                                  verdicts=child_verdicts, secrets=secrets)
        warnings.extend(label_warnings)
        receivers.extend(label_receivers)
        _record_sources(sources, label_receivers, tenant, "routes",
                        _route_receiver_name(tenant, ""))

        # Receiver name 由 tenant 推導
        receiver_name = tenant_receiver_name(tenant)

        # 建立 route 項目
        route = {
            "matchers": [f'tenant="{tenant}"'],
            "receiver": receiver_name,
        }

        # group_by（可選；#2503：修正後輸出，每個略過的元素一行 WARN）
        warnings.extend(_apply_group_by(route, cfg.get("group_by"), tenant,
                                        tenant_id=tenant))

        # Timing parameters with guardrails
        timing, timing_warnings = _apply_timing_params(cfg, tenant, tenant_id=tenant)
        warnings.extend(timing_warnings)
        route.update(timing)

        # #2252：tenant="<id>" matcher 只在這個父節點；子路由只帶自己的
        # matcher，AM 只有父節點命中才會往下比對。順序：overrides → routes
        # （#2245）→ 都沒命中才落到這個主 route 自己的 receiver。
        children = override_sub_routes + label_sub_routes
        if children:
            route["routes"] = children

        routes.append(route)

        # 建立 receiver 項目
        receiver = {"name": receiver_name}
        receiver.update(am_config)
        receivers.append(receiver)
        if sources is not None:
            sources.append((receiver_name, f"tenant '{tenant}' main receiver"))
        if verdicts is not None:
            _note_rendered(verdicts, tenant, "receiver", receiver_obj, receiver_name)
            verdicts.extend(child_verdicts or [])

    return routes, receivers, warnings


def _record_sources(sources: list[tuple[str, str]] | None, receivers: list[dict],
                    tenant: str, field: str, prefix: str) -> None:
    """Append ``(name, "tenant '<t>' <field>[<idx>]")`` per child receiver.

    The index is read back from the name by stripping *prefix*, which is
    unambiguous HERE because the tenant and the field are known — unlike
    parsing a bare ``tenant-…-route-0`` name, which is what #2279 is about.
    """
    if sources is None:
        return
    for r in receivers:
        name = r["name"]
        idx = name[len(prefix):] if name.startswith(prefix) else "?"
        sources.append((name, f"tenant '{tenant}' {field}[{idx}]"))


def _build_custom_alert_routes(tenant_names: list[str] | None = None,
                               tenant_sub_routes: dict[str, list[dict]] | None = None,
                               ) -> tuple[list[dict], list[dict]]:
    """Build the platform-static Custom Alerts isolation route + firehose receiver.

    #741 S7/S8. ALWAYS emitted (tenant-agnostic), and prepended AHEAD of all
    generated routes by the one merge every output mode uses (merge_generated)
    for two reasons:

      1. Durability: the merge emits the platform routes canonically and
         drops a base route to these receivers, so a route that lived only in
         the base would not survive. Emitting it here keeps it present in
         every output.
      2. Correctness: the enforced NOC route uses `continue: true` and its
         matchers are OPTIONAL — a matcher-less enforced route matches ALL alerts,
         so without an earlier `continue: false` custom route, tenant custom alerts
         would leak into the platform NOC receiver (defeating the isolation gate).

    #1092 0-pre (ADR-105 §6): when *tenant_names* is provided,
    the isolation route additionally carries per-tenant child routes — one per
    tenant, sorted — each pointing at the EXISTING ``tenant-<name>`` receiver
    (the compiled `_routing` product, defaults/profile inheritance included).
    Page-mode custom alerts thus reach the tenant's own channel instead of the
    firehose; tenants WITHOUT a valid `_routing` have no child and fall back to
    ``custom-alerts-firehose`` (the parent receiver, unchanged — AM-UI-visible,
    no notifier). Children carry matchers + receiver, plus — #2342 — a deep
    copy of that tenant's main-route sub-routes from *tenant_sub_routes* (the
    rendered ``overrides`` then ``routes`` children, original order), so custom
    alerts split exactly like the tenant's other alerts; a tenant with no
    sub-routes gets no ``routes`` key. The main route's group_by / group_wait /
    group_interval / repeat_interval are NOT copied (a copied sub-route keeps
    whatever it declares itself): the child rides Alertmanager's native
    inheritance from THIS route (deliberately not restated — a second SoT would
    drift). The parent sets no repeat_interval → inherits the
    root's 12h. When *tenant_names* is falsy the output stays the flat route,
    byte-identical to the pre-#1092 shape (never an empty ``routes`` key) — the
    committed-base drift guard compares dicts exactly.

    Silent mode is NOT handled here — it rides the CustomRecipeSilent sentinel +
    inhibit (ADR-103). The sentinel itself carries component="sentinel" (not
    "custom"), so it never enters this subtree — it is swallowed by the
    sentinel-sinkhole route instead (see _build_sentinel_sinkhole_route, #1095);
    the silent-mode target is suppressed by the route-INDEPENDENT inhibit
    (equal: [tenant, name]), so per-tenant children do not change silent
    semantics. This route only governs page-mode delivery + grouping.
    """
    route = {
        "matchers": ['component="custom"'],
        "group_by": ["tenant", "alertname"],
        "group_wait": "30s",
        "group_interval": "5m",
        "receiver": "custom-alerts-firehose",
        "continue": False,
    }
    if tenant_names:
        children = []
        for t in sorted(tenant_names):
            child = {"matchers": [f'tenant="{t}"'], "receiver": tenant_receiver_name(t)}
            subs = (tenant_sub_routes or {}).get(t)
            if subs:
                child["routes"] = copy.deepcopy(subs)
            children.append(child)
        route["routes"] = children
    return [route], [{"name": "custom-alerts-firehose"}]


#: #4277: the receiver migrated alerts of a tenant still in shadow end at —
#: name-only, so it notifies no one; the alerts stay visible in Alertmanager.
MIGRATED_SHADOW_RECEIVER = "migrated-alerts-shadow"

#: ⛔ THE label every migrated alert carries (#4226: migrate-rule writes it,
#: this route matches it; #4355: every other platform route and every inhibit
#: source excludes it): ``da_migrated="true"``. Static, so the alert's
#: identity is the same before and after cutover. A label of its own, not a
#: ``component`` value: the series keep their own ``component``, and a
#: platform route matching that (``component="custom"``) excludes the
#: migrated label instead of relying on a value that cannot be both.
MIGRATED_LABEL = "da_migrated"
MIGRATED_VALUE = "true"

# #4368: an element of `_routing_enforced.match` that ``_split_matcher_element``
# cannot read (a quoted label name, Alertmanager's UTF-8 matcher syntax) is
# still asked whether it names MIGRATED_LABEL, as a name before an operator.
# `--validate` refuses such an element (da-read's loader: "bad matcher
# format"); render mode writes it as is, for an Alertmanager that may read it.
_MIGRATED_NAME_RE = re.compile(
    r'(?:^|[{,])\s*(?:' + re.escape(MIGRATED_LABEL) + r'|"' + re.escape(MIGRATED_LABEL)
    + r'")\s*(=~|!~|!=|=)')


def enforced_match_migrated_label(enforced_routing: object) -> list[tuple[int, str]]:
    """``(index, operator)`` per element of ``_routing_enforced.match`` that
    holds a matcher on ``MIGRATED_LABEL`` (#4368), in order; ``[]`` for none.

    Whatever the value or operator: only migrate-rule's alerts carry the
    label (``da_migrated="true"``), and the migrated-alerts shadow route
    takes a shadow tenant's before the enforced route is reached, so a
    matcher on it leaves the NOC route only a cut-over tenant's migrated
    alerts (``=`` / ``=~``) or none of them (``!=`` / ``!~``, ``=""``) —
    where after cutover they are meant to route as the tenant's other
    alerts. Judged as written: an element is one Alertmanager matcher line
    (several matchers comma-separated, ``{}`` around them, a value quoted or
    bare — ``_split_matcher_element``), a quoted label name included. A
    ``match`` that ``enforced_match_invalid`` refuses is not judged here.
    """
    if not isinstance(enforced_routing, dict) or enforced_match_invalid(enforced_routing):
        return []
    out: list[tuple[int, str]] = []
    for idx, element in enumerate(enforced_routing.get("match") or []):
        atoms = _split_matcher_element(element)
        if atoms is not None:
            ops = [op for name, op, _value in atoms if name == MIGRATED_LABEL]
        else:
            ops = _MIGRATED_NAME_RE.findall(element)
        if ops:
            out.append((idx, ops[0]))
    return out


def enforced_match_migrated_label_text(where: str, idx: int, op: str) -> str:
    """The WARN text (no prefix) for one ``enforced_match_migrated_label`` row."""
    return (f"_routing_enforced{where}: match[{idx}] is a matcher on "
            f"{MIGRATED_LABEL} ({op}), the label only migrate-rule's alerts carry "
            f"({MIGRATED_LABEL}=\"{MIGRATED_VALUE}\") — the migrated-alerts shadow route "
            f"takes them before this route, so it leaves the NOC route only a cut-over "
            f"tenant's migrated alerts, or none of them, where after cutover they "
            f"route as the tenant's other alerts (#4368); drop it from match")


def enforced_match_alert_source(enforced_routing: object
                                ) -> list[tuple[int, str, str, str]]:
    """``(index, operator, value, verdict)`` per element of
    ``_routing_enforced.match`` whose first stale matcher on ``alert_source``
    (``stale_alert_source_matcher``) is one, in order; ``[]`` for none (#4927).

    The enforced route is rendered as written, so a NOC route still written
    for tenant alerts without the label (#1273) receives none of them
    (``alert_source=""``) or receives them twice (``alert_source!=""``).
    Judged as ``enforced_match_migrated_label`` judges: an element is one
    Alertmanager matcher line, a ``match`` that ``enforced_match_invalid``
    refuses is not judged. An element ``_split_matcher_element`` cannot read
    is not judged either — its value is unknown (``--validate`` refuses it).
    """
    if not isinstance(enforced_routing, dict) or enforced_match_invalid(enforced_routing):
        return []
    out: list[tuple[int, str, str, str]] = []
    for idx, element in enumerate(enforced_routing.get("match") or []):
        for atom in _split_matcher_element(element) or []:
            verdict = stale_alert_source_matcher(atom)
            if verdict:
                out.append((idx, atom[1], atom[2], verdict))
                break
    return out


def enforced_match_alert_source_text(where: str, idx: int, op: str, value: str,
                                     verdict: str) -> str:
    """The WARN text (no prefix) for one ``enforced_match_alert_source`` row."""
    return (f"_routing_enforced{where}: match[{idx}] "
            f"({PLATFORM_ALERT_SOURCE_LABEL}{op}{_quote_matcher_value(value)}) "
            + stale_alert_source_text(verdict) + " (#4927)")


def _build_migrated_alert_routes(active_tenants: "Iterable[str]" = ()
                                 ) -> tuple[list[dict], list[dict]]:
    """The migrated-alerts shadow route + its receiver (#4277).

    migrate-rule writes the tenant's legacy rules back as they were, each
    alert labelled ``da_migrated="true"`` (``MIGRATED_LABEL``); while the old rules still run beside
    them (the shadow period), their alerts must page no one. This route takes
    every such alert to ``migrated-alerts-shadow`` (name-only) — except a
    tenant whose ``_routing_migrated`` is ``active``: a ``tenant!~`` matcher
    leaves its alerts to the rest of the tree, so after cutover they route
    exactly as the tenant's other alerts do (its own route, the enforced NOC
    route, the root). Nothing of the tenant's routing is copied here: there
    is one place it is written.

    The merge (``merge_generated(..., migrated_active=)``, through
    ``_inject_custom_alert_isolation``) builds it from the tenant tree's
    ``migrated_active`` and pins it at index 4, after the sentinel sink and
    AHEAD of the enforced NOC route (``continue: true``, matcher-less) —
    without it a shadow alert would reach the NOC — and adds its name-only
    receiver. A merge given no set: every tenant in shadow.
    """
    matchers = [f'{MIGRATED_LABEL}="{MIGRATED_VALUE}"']
    active = sorted(set(active_tenants))
    if active:
        matchers.append(
            f'tenant!~"{_matcher_quoted("|".join(_regex_literal(t) for t in active))}"')
    route = {
        "matchers": matchers,
        "group_by": ["tenant", "alertname"],
        "receiver": MIGRATED_SHADOW_RECEIVER,
        "continue": False,
    }
    return [route], [{"name": MIGRATED_SHADOW_RECEIVER}]


def _build_watchdog_route() -> tuple[list[dict], list[dict]]:
    """Build the platform-static Watchdog liveness route + heartbeat receiver.

    ADR-106 §1 / #838. ALWAYS emitted (platform-global, tenant-independent) and
    pinned at route index 0 — AHEAD of even the Custom Alerts isolation route —
    by _inject_custom_alert_isolation at ConfigMap assembly, for the same two
    reasons the custom route is injected (durability across the --apply route-
    REPLACE; correctness ahead of the continue:true match-all enforced NOC route):

      1. The always-firing Watchdog alert (expr: vector(1), severity:none) must
         reach an operator-supplied EXTERNAL dead-man's-switch on a fixed cadence.
         A broader earlier route with continue:false (a severity gate, the
         enforced NOC fallback) could otherwise swallow the heartbeat — and then
         the external monitor would false-alarm "platform dead".
      2. group_by:[alertname] pins zero-extra-aggregation so the heartbeat is NOT
         folded into the root group_by ([alertname, tenant],
         configmap-alertmanager.yaml) — which would mangle the cadence — while group_wait:0s
         + a fixed repeat_interval keep the beat steady, and continue:false keeps
         it OFF every human channel.

    The receiver is emitted NAME-ONLY here, on purpose: the real heartbeat
    webhook_configs[].url_file (a deploy-time secret → mounted Secret) lives in
    the base ConfigMap's watchdog-heartbeat receiver. The name-only placeholder
    only guarantees the route resolves to a defined receiver in synthetic /
    default-base contexts; the merge paths defer to the richer base definition so
    the url_file is never clobbered (see _grar_render.merge_generated).

    repeat_interval is 3m; the operator's EXTERNAL TTL must be LONGER (e.g. 5m)
    to absorb network jitter AND rule-evaluation lag under load — that tolerance
    contract lives in the operator runbook, not here.
    """
    route = {
        "matchers": ['alertname="Watchdog"'],
        "group_by": ["alertname"],
        "group_wait": "0s",
        "group_interval": "1m",
        "repeat_interval": "3m",
        "receiver": "watchdog-heartbeat",
        "continue": False,
    }
    return [route], [{"name": "watchdog-heartbeat"}]


def _build_synthetic_probe_route() -> tuple[list[dict], list[dict]]:
    """Build the synthetic-probe sinkhole route + receiver (ADR-106 synthetic-probe
    interop contract).

    A customer's EXISTING blackbox / synthetic-monitoring probe can fire a test alert
    carrying ``component="synthetic-probe"`` to verify it travels end-to-end THROUGH
    the platform's Alertmanager. This route GUARANTEES that alert lands in a dedicated
    sink (``synthetic-receiver``) with ``continue:false`` — so a test alert is
    **zero-risk**: it can never fall through to a human channel / page on-call.

    Pinned by _inject_custom_alert_isolation AHEAD of the enforced NOC match-all route
    (same durability+correctness rationale as the Watchdog/custom routes: survive the
    ``--apply`` route-REPLACE; never get swallowed by a broader earlier continue:false).
    The matcher ``component="synthetic-probe"`` is mutually exclusive with Watchdog's
    ``alertname="Watchdog"`` and the custom route's ``component="custom"``, so none
    shadows another. ``group_by:[alertname]`` avoids inheriting the root
    ``[alertname, tenant]`` aggregation.

    Receiver emitted NAME-ONLY: an operator can point ``synthetic-receiver`` at their
    own probe-ack sink, or leave it a no-op black hole — the contract guarantees
    ISOLATION (test alerts never page), not delivery. See the synthetic-probe interop
    guide. This is the interop SURFACE only; the platform does not itself emit probes
    (that stays deferred — see ADR-106).
    """
    route = {
        "matchers": ['component="synthetic-probe"'],
        "group_by": ["alertname"],
        "group_wait": "0s",
        "group_interval": "1m",
        "repeat_interval": "1m",
        "receiver": "synthetic-receiver",
        "continue": False,
    }
    return [route], [{"name": "synthetic-receiver"}]


def _build_sentinel_sinkhole_route() -> tuple[list[dict], list[dict]]:
    """Build the platform-static sentinel sinkhole route + receiver (#1095).

    Platform sentinels (TenantSilentWarning/Critical, CustomRecipeSilent) are
    inhibit SOURCES + AM-UI/Grafana state surfaces — not notifications. But
    they carry a ``tenant`` label, so without this route they fall through to the tenant main route (matcher ``tenant="<name>"``, no
    severity filter) and, when a matcher-less enforced NOC route is enabled, to
    the NOC receiver — e.g. a tenant with one silent recipe would get a recurring
    severity=none "recipe is silent" notification on its core channel. Every
    sentinel carries the static ``component="sentinel"`` discriminator
    (rule-pack-operational.yaml + the custom-alerts compiler); this route pins
    them into a name-only sink with ``continue:false`` AHEAD of the enforced /
    tenant routes.

    Watchdog is deliberately NOT part of this subtree: it has no ``component``
    label and its own index-0 route, so the sinkhole neither depends on nor
    affects the heartbeat. Inhibit semantics are also unaffected — Alertmanager
    matches inhibit sources against all ACTIVE alerts regardless of routing, so a
    sunk sentinel still suppresses its targets. AM-UI visibility (the ADR-103
    observability rationale) is likewise routing-independent.

    Pinned by _inject_custom_alert_isolation at index 3 (same durability +
    correctness rationale as Watchdog/custom/synthetic-probe: survive the
    ``--apply`` route-REPLACE; land ahead of the continue:true enforced NOC
    match-all). ``group_by:[tenant, alertname]`` mirrors the custom-alerts
    subtree so the AM UI groups sunk sentinels per tenant.
    """
    route = {
        "matchers": ['component="sentinel"'],
        "group_by": ["tenant", "alertname"],
        "receiver": "sentinel-sinkhole",
        "continue": False,
    }
    return [route], [{"name": "sentinel-sinkhole"}]


def generate_routes(routing_configs: dict[str, dict], allowed_domains: list[str] | None = None,
                    enforced_routing: dict | None = None,
                    *, tenants: Iterable[str],
                    secrets: SecretBinding | None = None,
                    ) -> tuple[list[dict], list[dict], list[str]]:
    """Generate Alertmanager route tree + receivers from routing configs.

    Delegates to _build_enforced_routes() and _build_tenant_routes() to produce
    enforced routes (NOC notifications with continue: true) and tenant-specific
    routes. Enforced routes are inserted first in the route tree to ensure
    platform-wide visibility.

    Features:
      - v1.7.0: Platform Enforced Routing with continue: true
      - v1.8.0: Per-rule routing overrides
      - v1.10.0: {{tenant}} placeholder expansion
      - Domain policy enforcement (webhook URL allowlist validation)

    Args:
        routing_configs: {tenant_name: routing_config_dict} resolved from defaults
        allowed_domains: optional list of fnmatch domain patterns for webhook URL validation
        enforced_routing: optional platform-wide routing rule (NOC fallback)
        tenants: keyword-only, required — every tenant the generator
            recognises (``dedup_configs`` keys); a ``{{tenant}}`` enforced
            routing expands over them all, routed or not (#2519,
            ``enforced_route_tenants``). No default: forgetting it is a
            TypeError, not the routed-only set.
        secrets: #1560 — the Secret mount root and the deployment policy's
            ``shared_secrets`` (None: default root, no shared Secret).

    Returns:
        (routes_list, receivers_list, warnings_list) where:
        - routes_list: Alertmanager route dicts (enforced routes first, then tenant routes)
        - receivers_list: Alertmanager receiver dicts with webhook/email/etc. configs
        - warnings_list: validation warnings (domain check, schema, etc.)
    """
    routes = []
    receivers = []
    all_warnings = []
    sources: list[tuple[str, str]] = []

    # Platform Enforced Routing — NOC 永遠收到通知
    enf_routes, enf_receivers, enf_warnings = _build_enforced_routes(
        enforced_routing, routing_configs, allowed_domains, tenants=tenants,
        secrets=secrets)
    routes.extend(enf_routes)
    receivers.extend(enf_receivers)
    all_warnings.extend(enf_warnings)
    for r in enf_receivers:
        per_tenant = r["name"][len(ENFORCED_RECEIVER_PREFIX):]
        sources.append((r["name"], "_routing_enforced" if not per_tenant else
                        f"_routing_enforced ({{{{tenant}}}} = '{per_tenant}')"))

    # Tenant routes（在 enforced route 之後）
    t_routes, t_receivers, t_warnings = _build_tenant_routes(
        routing_configs, allowed_domains, sources=sources, secrets=secrets)
    routes.extend(t_routes)
    receivers.extend(t_receivers)
    all_warnings.extend(t_warnings)

    # #2279：tenant id 沒有字元集限制，所以 `tenant-<t>` 可以等於另一個 tenant
    # 的 `tenant-<t>-route-<i>`／`-override-<i>`。這裡是所有模式（含
    # validate-config）唯一的組合點，所以在這裡檢查；阻擋判定見
    # _grar_validate.blocking_generation_errors。
    all_warnings.extend(receiver_name_collisions(sources))

    # #2519: a tenant whose only top-level route is its continue:true
    # enforced one still reaches the root receiver — not through a route
    # emitted here but through the merge, which puts everything below the
    # enforced routes under one route to the root receiver
    # (`_grar_render.merge_generated`).

    return routes, receivers, all_warnings


def _regex_literal(text: str) -> str:
    """*text* as a regex that matches exactly *text* (``re.escape``), minus
    the escape on ``-``: outside a bracket expression ``-`` is a literal in
    Python's and Go's RE2 regex alike, so leaving it unescaped lets a valid
    tenant id (a DNS-1123 label) come out unchanged. (Escaped, it would be
    read correctly too: ``_matcher_quoted`` doubles the backslash, and
    Alertmanager v0.34.2's UTF-8 and classic matcher parsers both accept the
    matcher string ``tenant!~"t\\\\-b"``.)"""
    return re.escape(text).replace("\\-", "-")


def _matcher_quoted(value: str) -> str:
    """*value* for the inside of a double-quoted matcher value: ``\\`` and
    ``"`` escaped, the spelling Alertmanager's UTF-8 and classic matcher
    parsers both read back as *value*."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


#: The label that says which cluster an alert is about (ADR-401): every
#: Prometheus sets it under ``global.external_labels``, so an alert carries it
#: by the time it reaches Alertmanager.
CLUSTER_LABEL = "da_cluster"


def build_dedup_inhibit_rules(excluded: "Iterable[str]") -> list[dict]:
    """THE severity dedup rules: ``pre_platform_gate_dedup_inhibit_rules``
    with ``alert_source!="platform"`` on each target — a tenant's critical
    sets them off, and the platform's own warnings are never its to mute
    (``assert_platform_alerts_not_tenant_silenceable``, which holds the
    generator's rules to the same rule as an operator's)."""
    rules = pre_platform_gate_dedup_inhibit_rules(excluded)
    for rule in rules:
        rule["target_matchers"].append(PLATFORM_ALERT_EXCLUSION)
    return rules


def pre_platform_gate_dedup_inhibit_rules(excluded: "Iterable[str]") -> list[dict]:
    """The severity dedup rules as v2027.1.0 wrote them (no
    ``alert_source!="platform"`` on the target) — rendered only through
    ``build_dedup_inhibit_rules``, and kept for recognising an older output
    fed back as a source (``is_generated_dedup_rule``).

    ``pre4355_dedup_inhibit_rules`` with the
    migrated gate on each source (#4355): ``da_migrated=""`` — a migrated
    alert (``MIGRATED_LABEL``) is the twin of a legacy one and never mutes
    another alert, so a migrated critical does not dedup the tenant's
    warning; a migrated warning is still a target."""
    rules = pre4355_dedup_inhibit_rules(excluded)
    for rule in rules:
        rule["source_matchers"].append(MIGRATED_SOURCE_GATE)
    return rules


#: #4355: the matcher every inhibit source carries — an alert with
#: ``MIGRATED_LABEL`` never mutes another
#: (``assert_migrated_alerts_mute_nothing``).
MIGRATED_SOURCE_GATE = f'{MIGRATED_LABEL}=""'


def pre4355_dedup_inhibit_rules(excluded: "Iterable[str]") -> list[dict]:
    """The severity dedup inhibit rules as written from #4097 until #4355
    (no migrated gate) — rendered only through ``build_dedup_inhibit_rules``,
    and kept for recognising an older output fed back as a source
    (``is_generated_dedup_rule``). Two rules for every
    tenant, however many tenants there are.

    A critical alert suppresses the warning alert of the SAME tenant, the
    SAME metric_group and the SAME cluster. A tenant may run in several
    clusters (ADR-401); a critical in one of them says nothing about another
    cluster's warning, which is the only notification that cluster gets.

    The two rules differ only in how they read the cluster label
    (``CLUSTER_LABEL``):

    1. both alerts carry it — ``equal`` holds it, next to tenant and
       metric_group;
    2. neither alert carries it (``da_cluster=""``: a Prometheus that has not
       set the external label) — tenant and metric_group, as before clusters
       were told apart.

    An alert with the label and one without never pair. Every ``equal`` label
    is presence-gated (``=~".+"``) on BOTH sides (the #1132 invariant: a
    label missing from both alerts would read as equal), which is why the
    second case is a rule of its own and not an ungated ``equal`` label.

    A tenant opted out is named in each target's ``tenant!~"<excluded>"``:
    its warnings are never targets, so both notifications reach it.

    Args:
        excluded: the tenant ids whose warnings these rules must not
            suppress. Sorted, each made a regex literal (``_regex_literal``),
            joined with ``|``; Alertmanager anchors a regex matcher to the
            whole value, so ``a`` never excludes ``ab``. Empty: no
            ``tenant!~`` matcher at all.

    Returns:
        the two inhibit_rule dicts (source_matchers, target_matchers, equal),
        the per-cluster one first.
    """
    names = sorted(set(excluded))
    exclusion = []
    if names:
        alternation = "|".join(_regex_literal(t) for t in names)
        exclusion.append(f'tenant!~"{_matcher_quoted(alternation)}"')

    def rule(cluster_matcher: str, equal: list[str]) -> dict:
        return {
            "source_matchers": [
                'severity="critical"',
                'metric_group=~".+"',
                'tenant=~".+"',
                cluster_matcher,
            ],
            "target_matchers": [
                'severity="warning"',
                'metric_group=~".+"',
                'tenant=~".+"',
                cluster_matcher,
                *exclusion,
            ],
            "equal": equal,
        }

    return [
        rule(f'{CLUSTER_LABEL}=~".+"', ["tenant", "metric_group", CLUSTER_LABEL]),
        rule(f'{CLUSTER_LABEL}=""', ["tenant", "metric_group"]),
    ]


def pre4097_dedup_inhibit_rule(excluded: "Iterable[str]") -> dict:
    """The one severity dedup rule the generator wrote between #3899 and
    #4097, which pairs a critical with a warning of ANOTHER cluster — ⛔ only
    for recognising an older output (or a hand copy) fed back as a source
    (``is_generated_dedup_rule``); never rendered. Kept in a
    source it would go on suppressing across clusters next to the rules
    rendered now."""
    labelled = pre4355_dedup_inhibit_rules(excluded)[0]
    gate = f'{CLUSTER_LABEL}=~".+"'
    return {
        "source_matchers": [m for m in labelled["source_matchers"] if m != gate],
        "target_matchers": [m for m in labelled["target_matchers"] if m != gate],
        "equal": ["tenant", "metric_group"],
    }


def pre3899_dedup_inhibit_rule(tenant: str) -> dict:
    """The per-tenant severity dedup rule the generator wrote BEFORE #3899
    (v2.9.0's ``_build_inhibit_rules``, unchanged) — ⛔ only for recognising
    an older output fed back as a source (``is_generated_dedup_rule``);
    never rendered. Pinned to v2.9.0's output by
    tests/ops/test_grar_dedup_rule_shape.py."""
    return {
        "source_matchers": [
            'severity="critical"',
            'metric_group=~".+"',
            f'tenant="{tenant}"',
        ],
        "target_matchers": [
            'severity="warning"',
            'metric_group=~".+"',
            f'tenant="{tenant}"',
        ],
        "equal": ["metric_group"],
    }


def generate_inhibit_rules(dedup_configs: "dict[str, str | None]") -> tuple[list[dict], list[str]]:
    """Generate the severity dedup inhibit rules (#3899: not one per tenant).

    Severity Dedup Mechanism:
      When enabled (default), suppresses a tenant's warning alert when a
      critical alert of the same tenant fires for the same metric_group in the
      same cluster (#4097). This reduces alert fatigue while preserving
      critical visibility. Implemented
      as TWO Alertmanager inhibit rules (``build_dedup_inhibit_rules``: alerts
      that carry the cluster label, and alerts that do not) whose size does
      not grow with the tenant count.

    Which tenants it covers is stated by exclusion: every alert that carries
    a ``tenant`` label is deduped unless that tenant is in the rules'
    ``tenant!~`` list — so a tenant the generator never read is deduped
    too (#3899, accepted as breaking). The list is the tenants with
    ``_severity_dedup: "disable"`` (both notifications are sent) and those
    whose mode is None (#3621: the tree was refused before
    ``da-guard served-values --config-facts`` could answer for it — rendering it as enable
    would dedup a tenant nobody judged).

    With no tenant at "enable" there is nothing to dedup: no rule is listed
    (a tree with no tenant reaches the output modes with nothing generated).

    Args:
        dedup_configs: {tenant_name: "enable"|"disable"|None} for all tenants.

    Returns:
        (inhibit_rules_list, warnings_list) where:
        - inhibit_rules_list: the two rules or ``[]``, ready for alertmanager.yml
        - warnings_list: an INFO finding (``severity_dedup_excluded``) for each
          tenant that set ``disable``
    """
    all_warnings = []
    excluded = []
    enabled = False

    for tenant in sorted(dedup_configs.keys()):
        mode = dedup_configs[tenant]
        if mode is None:
            # #3621: no mode was read — that refusal is the run's message.
            excluded.append(tenant)
            continue
        if mode == "disable":
            excluded.append(tenant)
            all_warnings.append(Finding(
                f"  INFO: {tenant}: severity_dedup disabled, excluded from "
                "the severity dedup inhibit rule",
                kind="severity_dedup_excluded", blocks="never", tenant=tenant))
            continue
        enabled = True

    if not enabled:
        return [], all_warnings
    return build_dedup_inhibit_rules(excluded), all_warnings


#: Matchers an operator's copy of a silence rule may lack or carry
#: (``is_silence_rule``): the presence gates, the migrated gate (#4355), and
#: the platform exclusion in its two spellings (``alert_source=""`` until
#: #1273).
_SILENCE_OPTIONAL_ATOMS = frozenset({
    ("tenant", "=~", ".+"), ("name", "=~", ".+"), (MIGRATED_LABEL, "=", ""),
    (PLATFORM_ALERT_SOURCE_LABEL, "!=", PLATFORM_ALERT_SOURCE_VALUE),
    (PLATFORM_ALERT_SOURCE_LABEL, "=", "")})


def build_silence_inhibit_rules() -> list[dict]:
    """THE inhibit rules a tenant's silence rests on (ADR-103): Silent Mode
    for warning and for critical (``_silent_mode``), and one custom alert's
    ``mode: silent``. Each is set off by a sentinel alert the rule packs fire
    and drops the notification only; the silenced alert still fires.

    The same three whatever conf.d holds, so ``merge_generated`` writes them
    into every output itself: a source without them would leave every
    tenant's silence without effect, and nothing would say so.

    * ``equal`` never holds ``da_cluster``: a sentinel carries the cluster of
      the Prometheus that evaluated it, not of the alerts it silences, so a
      silence would hold in one cluster only.
    * Every ``equal`` label is presence-gated on both sides (#1132), the
      source excludes migrated alerts (#4355), and the target excludes the
      platform's own alerts
      (``assert_platform_alerts_not_tenant_silenceable``).

    The copies in ``k8s/03-monitoring/configmap-alertmanager.yaml`` and
    ``try-local/alertmanager.yml`` — loaded as they are, without the
    generator — are held equal to these by
    ``tests/ops/test_grar_silence_rules.py``."""
    def rule(sentinel: str, target: str, equal: list[str]) -> dict:
        gates = [f'{label}=~".+"' for label in equal]
        return {
            "source_matchers": [f'alertname="{sentinel}"', *gates, MIGRATED_SOURCE_GATE],
            "target_matchers": [target, *gates, PLATFORM_ALERT_EXCLUSION],
            "equal": equal,
        }

    return [
        rule("TenantSilentWarning", 'severity="warning"', ["tenant"]),
        rule("TenantSilentCritical", 'severity="critical"', ["tenant"]),
        rule("CustomRecipeSilent", 'component="custom"', ["tenant", "name"]),
    ]


def is_silence_rule(rule: object) -> bool:
    """Whether *rule* is one of ``build_silence_inhibit_rules``, in any
    spelling the platform's documents or reference config ever had: the
    matchers in ``_SILENCE_OPTIONAL_ATOMS`` do not count. A rule that says
    anything else (one tenant, another target, another ``equal``) is the
    operator's own."""
    def core(r: object) -> "tuple[frozenset, frozenset, frozenset] | None":
        sides = _normalised_rule(r)
        return sides and (sides[0] - _SILENCE_OPTIONAL_ATOMS,
                          sides[1] - _SILENCE_OPTIONAL_ATOMS, sides[2])

    got = core(rule)
    return got is not None and got in [core(r) for r in build_silence_inhibit_rules()]


def _regex_alternatives_as_literals(value: str) -> list[str]:
    """The alternatives of an ``a|b`` regex with their escapes removed —
    the tenant ids a generated exclusion list names. Whether they ARE that
    list is decided by rebuilding the rule from them and comparing."""
    return [re.sub(r"\\(.)", r"\1", alt) for alt in value.split("|")]


def is_generated_dedup_rule(rule: object) -> bool:
    """Whether *rule* is a severity dedup rule the route generator itself
    writes (#3899) — the one definition is the generator, so it is rebuilt
    and compared, not described:

    * either of ``build_dedup_inhibit_rules(excluded)`` (the
      per-cluster rule and the one for alerts without a cluster label, #4097)
      for some exclusion list (none: no ``tenant!~`` matcher) — the list is
      read back from the rule's ``tenant!~`` value and the rules rebuilt
      from it; ``pre_platform_gate_dedup_inhibit_rules(excluded)``, the same
      two without the platform exclusion on the target, and
      ``pre4355_dedup_inhibit_rules(excluded)``, those without the migrated
      source gate either (#4355), the same way;
    * ``pre4097_dedup_inhibit_rule(excluded)``, the one rule
      written before clusters were told apart (#4097), the same way;
    * ``pre3899_dedup_inhibit_rule(t)``, the per-tenant shape
      the generator wrote before #3899 (v2.9.0), for the tenant it pins.

    Both are compared as ``_normalised_rule`` sets, so a copy that went
    through Alertmanager's reader (``da-read``: one matcher per element,
    sorted) or was reformatted by hand is still recognised. Any other rule —
    an operator's own policy, however broad — is not this: it is not judged
    here and is kept as written.
    """
    got = _normalised_rule(rule)
    if got is None:
        return False
    src, tgt, _eq = got
    exclusions = [a for a in tgt if a[0] == "tenant" and a[1] == "!~"]
    if len(exclusions) <= 1:
        excluded = (_regex_alternatives_as_literals(exclusions[0][2])
                    if exclusions else [])
        # An empty member (`tenant!~""`, `tenant!~"ta|"`) is no tenant id:
        # the generator never lists one, though rebuilding would echo it.
        if ("" not in excluded
                and got in [_normalised_rule(r) for r in (
                    *build_dedup_inhibit_rules(excluded),
                    *pre_platform_gate_dedup_inhibit_rules(excluded),
                    *pre4355_dedup_inhibit_rules(excluded),
                    pre4097_dedup_inhibit_rule(excluded))]):
            return True
    pinned = [a[2] for a in src if a[0] == "tenant" and a[1] == "="]
    return (len(pinned) == 1
            and _normalised_rule(pre3899_dedup_inhibit_rule(pinned[0])) == got)


def find_migrated_sourced_inhibits(
        inhibit_rules: list[dict] | None) -> list[tuple[int, dict]]:
    """Return [(index, rule), ...] for every inhibit rule whose SOURCE does not
    exclude a migrated alert (#4355): no source matcher on ``MIGRATED_LABEL``
    refuses ``MIGRATED_VALUE``. A migrated alert is the twin of a legacy one
    the tenant still runs (shadow), or a rule written as the tenant wrote it
    (after cutover); as a source it would mute the tenant's real alerts —
    the severity dedup, Silent Mode by alertname — and inhibition does not
    look at routing. A side that cannot be read counts as not excluding it.

    Empty result = invariant holds.
    """
    out: list[tuple[int, dict]] = []
    for i, rule in enumerate(inhibit_rules or []):
        atoms = _side_atoms(rule, "source") if isinstance(rule, dict) else None
        if atoms is None or not any(
                a[0] == MIGRATED_LABEL and not _atom_matches(a, MIGRATED_VALUE) for a in atoms):
            out.append((i, rule))
    return out


def assert_migrated_alerts_mute_nothing(inhibit_rules: list[dict] | None) -> None:
    """Fail-closed guard (#4355): raise ValueError if any inhibit rule's source
    can match a migrated alert (``find_migrated_sourced_inhibits``). Run on the
    FINAL merged inhibit set in --strict render paths, as
    ``assert_equal_labels_gated``; without --strict each is a WARN."""
    offending = find_migrated_sourced_inhibits(inhibit_rules)
    if not offending:
        return
    raise ValueError(
        "#4355 invariant violated: the source of "
        f"{', '.join(f'inhibit_rules[{i}]' for i, _r in offending)} does not exclude "
        "migrated alerts. A migrated alert (migrate-rule's copy of a legacy rule) "
        "would then mute the tenant's real alerts, in the shadow period too. Fix: "
        f"add `{MIGRATED_SOURCE_GATE}` to the rule's source_matchers.")
