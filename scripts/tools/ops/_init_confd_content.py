"""The conf.d/ files `da-tools init` writes: `_defaults.yaml` and one
`<tenant>.yaml` per tenant, and the rule pack catalog the wizard offers.

The files are `_lib_confedit.NewFile`s: `run_init` hands them to
`da-guard write` in one batch.
"""
from __future__ import annotations

import sys
import textwrap

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
import _lib_confedit  # noqa: E402
from _registry_lib import shipped_dimensions_for_packs  # noqa: E402


# ============================================================
# Rule Pack catalog (labels and auto-enable)
# ============================================================
# Only what is init-specific: the display label and `auto_enabled`. No
# threshold key lives here, and none is written by this tool (#3924): every
# key of the threshold registry is built into the readers (#3832, #4163) — the
# platform's number for a key it ships armed, off for every other — so the
# generated `_defaults.yaml` names none, and the tenant stub seeds none (it
# used to seed `<base>_critical` keys from a `critical_seeds` list here).
RULE_PACK_CATALOG = {
    'mariadb': {
        'label': 'MariaDB / MySQL',
    },
    'postgresql': {
        'label': 'PostgreSQL',
    },
    'redis': {
        'label': 'Redis',
    },
    'mongodb': {
        'label': 'MongoDB',
    },
    'elasticsearch': {
        'label': 'Elasticsearch',
    },
    'oracle': {
        'label': 'Oracle',
    },
    'db2': {
        'label': 'IBM DB2',
    },
    'clickhouse': {
        'label': 'ClickHouse',
    },
    'kafka': {
        'label': 'Apache Kafka',
    },
    'rabbitmq': {
        'label': 'RabbitMQ',
    },
    'jvm': {
        'label': 'JVM Applications',
    },
    'nginx': {
        'label': 'Nginx',
    },
    'kubernetes': {
        'label': 'Kubernetes',
    },
    'operational': {
        'label': 'Operational (auto-enabled)',
        'auto_enabled': True,
    },
    'platform': {
        'label': 'Platform Self-Monitoring (auto-enabled)',
        'auto_enabled': True,
    },
}

# ============================================================
# Template generators
# ============================================================


def _gen_defaults_yaml(rule_packs: list[str], namespace: str) -> str:
    """The text `da-guard write` writes for `_defaults_file` (a dry run)."""
    return _defaults_file(rule_packs, namespace).preview()


def _defaults_file(rule_packs: list[str], namespace: str) -> "_lib_confedit.NewFile":
    """Generate _defaults.yaml for the selected rule packs, as data and its
    comments; `da-guard write` writes the text (ADR-036 §2, #3206 10c-3).

    #3924: no threshold key of the registry — no value under `defaults:`, no
    name under `optional_overrides:`. Every one is built into the readers
    (#3832, #4163): the platform's number for a key it ships armed (a copy here
    would pin the day's number, #3832 decision 7), off for every other one (a
    copy here would arm, for every tenant, a number only the deployment can
    calibrate). A tenant, subtree or profile that gives an off key a value is
    served without this file declaring it.
    """

    state_filters = {
        'container_crashloop': {
            'reasons': ['CrashLoopBackOff'],
            'severity': 'critical',
        },
        'container_imagepull': {
            'reasons': ['ImagePullBackOff', 'InvalidImageName'],
            'severity': 'warning',
        },
        'maintenance': {
            'reasons': [],
            'severity': 'info',
            'default_state': 'disable',
        },
        # #1200 D-A A3: <Pack>ThresholdNotConfigured, off until enabled.
        'unset_thresholds': {
            'reasons': [],
            'severity': 'info',
            'default_state': 'disable',
        },
    }

    routing_defaults = {
        'receiver': {
            'type': 'webhook',
            'url': 'https://your-webhook-endpoint.example.com/alerts',
        },
        'group_by': ['alertname', 'tenant'],
        'group_wait': '30s',
        'group_interval': '5m',
        'repeat_interval': '4h',
    }

    config: dict = {}
    # #3475: which labels a dimensional key may carry and still be served;
    # on the GitOps topology this file is the only declaration there is.
    dimensions = shipped_dimensions_for_packs(rule_packs)
    if dimensions:
        config['dimensions'] = dimensions
    config['state_filters'] = state_filters
    config['_routing_defaults'] = routing_defaults

    # The built-in paragraph names no key and no number (#3832 decision 7):
    # either would be a copy that goes stale; validate-config answers both
    # from the readers' own table. The header names the packs: a `--rule-packs` name is the caller's input
    # (`run_init` takes a config dict), so a character no comment can carry is
    # refused here, naming the flag, not as the batch's bad_input.
    for rp in rule_packs:
        _lib_confedit.comment_field("the rule pack (--rule-packs)", rp, line=True)
    header = textwrap.dedent("""\
    # _defaults.yaml — Platform global defaults
    # Managed by Platform Team. Tenant files should NOT contain this section.
    #
    # Every threshold of the rule packs is built into the readers (exporter,
    # da-guard, tenant-api), so `defaults:` lists none of them. A key the
    # platform ships armed has the platform's value; every other key has none
    # (only your deployment can calibrate it) and is served once a tenant,
    # subdirectory or profile gives it a value. For any of them, in `defaults:`:
    #   leave it out        -> the platform's value (following its updates),
    #                          or nothing served
    #   <key>: <number>     -> this number for every tenant, pinned
    #   <key>: "disable"    -> off for every tenant; a subdirectory, profile
    #                          or tenant that gives it a value turns it back on
    # Which keys they are, the platform's values, and how many tenants set
    # each: da-tools validate-config --config-dir <this dir>  (platform_defaults)
    #
    # dimensions (if present): per base key, the labels a dimensional key
    # `<base>{{label="v"}}` may carry and still be served (a regex selector
    # serves `<label>_re`). Any other dimensional key is not served. Add a
    # base and label only when your own rules read that dimension.
    #
    # Generated by: da-tools init
    # Rule Packs: {rule_packs}""").format(rule_packs=', '.join(rule_packs))

    return _lib_confedit.NewFile(
        '_defaults.yaml', config, _lib_confedit.comment_block(header))


def _gen_tenant_yaml(tenant: str, rule_packs: list[str]) -> str:
    """The text `da-guard write` writes for `_tenant_file` (a dry run)."""
    return _tenant_file(tenant, rule_packs).preview()


def _tenant_file(tenant: str, rule_packs: list[str]) -> "_lib_confedit.NewFile":
    """Generate a tenant stub, as data and its comments; `da-guard write`
    writes the text (ADR-036 §2, #3206 10c-3).

    #3924: one rule for every threshold key — each is built into the readers
    (#3832, #4163), with the platform's number or off — so the header needs no
    key list, and the stub seeds no threshold (it used to write `<base>_critical`
    values from the registry and list the declared keys in a foot comment).
    """
    _lib_confedit.comment_field("the tenant (--tenants)", tenant, line=True)
    header = textwrap.dedent("""\
    # {tenant}.yaml — Tenant threshold overrides
    # Only the 'tenants' section is allowed in tenant files.
    # Every threshold of the rule packs is built in: omitting a key serves
    # the value _defaults.yaml or the platform gives it, or nothing for a key
    # that has none (only your deployment can calibrate those). Give such a
    # key, or any `<key>_critical`, a value here to serve it for this tenant.
    # Which keys they are, the platform's values, and how many tenants set
    # each: da-tools validate-config --config-dir <conf.d>  (platform_defaults)
    # Set a key to "disable" to suppress that metric.
    #
    # Generated by: da-tools init""").format(tenant=tenant)

    tenant_config = _tenant_override_rows(tenant, rule_packs)
    config = {'tenants': {tenant: tenant_config}}
    return _lib_confedit.NewFile(
        f'{tenant}.yaml', config, _lib_confedit.comment_block(header))


def _tenant_override_rows(tenant: str, rule_packs: list[str]) -> dict:
    """The override mapping `conf.d/<tenant>.yaml` carries for this run.

    Factored out of `_tenant_file` when a second artifact (the helm values
    skeleton, issue 1454 B) named the same keys; since #4477 that file
    carries no tenant config and `conf.d/` is the one reader.

    No threshold key (#3924): the readers build every one in, so a tenant
    line could only copy a value it already inherits or arm a number the
    deployment has not calibrated. *rule_packs* is kept for the callers.
    """
    del rule_packs  # no threshold key is seeded (#3924)
    return {
        '_routing': {
            'receiver': {
                'type': 'webhook',
                'url': f'https://webhook.{tenant}.example.com/alerts',
            },
        },
    }


def _selectable_rule_packs() -> list[str]:
    """Return rule packs that users can select (excludes auto-enabled)."""
    return [k for k, v in RULE_PACK_CATALOG.items() if not v.get('auto_enabled')]


def _auto_enabled_rule_packs() -> list[str]:
    """Return rule packs that are always auto-enabled."""
    return [k for k, v in RULE_PACK_CATALOG.items() if v.get('auto_enabled')]


__all__ = [
    'RULE_PACK_CATALOG',
    '_auto_enabled_rule_packs',
    '_defaults_file',
    '_selectable_rule_packs',
    '_tenant_file',
]
