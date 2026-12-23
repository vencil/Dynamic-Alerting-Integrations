"""Checks on the answers before anything is written: tenant names (ADR-202),
the namespace, the rule packs, and the refused GitOps Native Mode.
"""
from __future__ import annotations

import re
import sys

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_exitcodes import EXIT_CALLER_ERROR  # noqa: E402
from _lib_validation import is_valid_tenant_id  # noqa: E402
import _init_lang  # noqa: E402
from _init_confd_content import _auto_enabled_rule_packs, _selectable_rule_packs  # noqa: E402


# ============================================================
# Bilingual Helper & Validation Functions
# ============================================================

# issue 1349. Delivered to customers, so the ticket is spelled "issue 1349",
# not "#1349" (a bare `#N` in a customer repo links to THEIR issue N).
_GIT_MODE_REFUSAL = (
    "--config-source git (GitOps Native Mode) is temporarily unsupported: "
    "the kustomize overlay it generated patched Deployment/threshold-exporter, "
    "which the generated tree does not contain (the Deployment comes from the "
    "Helm chart), so it deployed only the ConfigMap. Use the default "
    "--config-source configmap. Tracking: issue 1349 in "
    "vencil/Dynamic-Alerting-Integrations."
)


#: A Kubernetes namespace name (RFC 1123 label): what the API server, and
#: da-guard's `namespace` in da-render.yaml, accept.
_DNS1123_LABEL = re.compile(r'[a-z0-9]([-a-z0-9]*[a-z0-9])?')


def _namespace_problem(namespace: str) -> str:
    """Why *namespace* cannot be a Kubernetes namespace, or '' when it can."""
    if not isinstance(namespace, str) or not namespace:
        return 'it is empty'
    if len(namespace) > 63:
        return f'it is {len(namespace)} characters, over 63'
    if not _DNS1123_LABEL.fullmatch(namespace):
        return ('it is not a DNS-1123 label: lowercase letters, digits and "-" only, '
                'starting and ending with a letter or digit')
    return ''


def _validate_tenant_name(name: str) -> bool:
    """Validate tenant name against the one tenant-id rule (ADR-202)."""
    return is_valid_tenant_id(name)


def _validate_config(config: dict) -> None:
    """Validate tenant names and rule packs in config."""
    # Validate tenant names (K8s naming conventions)
    invalid_tenants = [t for t in config['tenants']
                       if not _validate_tenant_name(t)]
    if invalid_tenants:
        if _init_lang.CLI_LANG == 'zh':
            print(f"⚠️  以下租戶名稱不符合 K8s 命名規範: "
                  f"{', '.join(invalid_tenants)}", file=sys.stderr)
            print("   規則: 小寫英數 + 連字號, 最長 63 字元", file=sys.stderr)
        else:
            print(f"⚠️  Invalid tenant names (K8s convention): "
                  f"{', '.join(invalid_tenants)}", file=sys.stderr)
            print("   Rules: lowercase alphanumeric + hyphens, max 63 chars",
                  file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # #4570: the namespace lands in generated files (da-render.yaml, the
    # pipelines, the shards) and every one of them would be refused later by
    # the cluster or by da-guard; refused here, before anything is written,
    # under every deploy method.
    ns_problem = _namespace_problem(config.get('namespace'))
    if ns_problem:
        if _init_lang.CLI_LANG == 'zh':
            print(f"⚠️  --namespace {config.get('namespace')!r} 不是合法的 Kubernetes namespace："
                  f"{ns_problem}", file=sys.stderr)
        else:
            print(f"⚠️  --namespace {config.get('namespace')!r} is not a valid Kubernetes "
                  f"namespace: {ns_problem}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Reject empty tenant list
    if not config['tenants']:
        if _init_lang.CLI_LANG == 'zh':
            print("⚠️  至少需要一個租戶名稱", file=sys.stderr)
        else:
            print("⚠️  At least one tenant name is required", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Filter out auto-enabled packs and validate remaining ones
    selectable = set(_selectable_rule_packs())
    auto = set(_auto_enabled_rule_packs())
    config['rule_packs'] = [r for r in config['rule_packs'] if r not in auto]

    invalid = [r for r in config['rule_packs'] if r not in selectable]
    if invalid:
        if _init_lang.CLI_LANG == 'zh':
            print(f"⚠️  未知的 Rule Pack: {', '.join(invalid)}", file=sys.stderr)
            print(f"   可用的: {', '.join(sorted(selectable))}", file=sys.stderr)
        else:
            print(f"⚠️  Unknown Rule Packs: {', '.join(invalid)}", file=sys.stderr)
            print(f"   Available: {', '.join(sorted(selectable))}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)


__all__ = [
    '_GIT_MODE_REFUSAL',
    '_validate_config',
    '_validate_tenant_name',
]
