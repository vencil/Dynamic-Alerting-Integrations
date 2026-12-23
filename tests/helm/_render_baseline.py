"""Render baselines: the values a chart refuses to render without.

The one list is scripts/tools/lint/check_iac_helm.py RENDER_BASE_VALUES — a
values file per chart that needs one, which the lints apply too (#4735).
Tests that render a chart for another reason pass :func:`baseline_args` right
after the chart path, so their own ``-f`` / ``--set`` arguments still win.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "scripts" / "tools" / "lint"))
from check_iac_helm import RENDER_BASE_VALUES  # noqa: E402


def baseline_args(chart: str | Path) -> list[str]:
    """``["-f", <the chart's render base>]`` for a chart in RENDER_BASE_VALUES,
    ``[]`` for any other chart."""
    base = RENDER_BASE_VALUES.get(Path(chart).name)
    return ["-f", str(_REPO / base)] if base else []


def render_base_file(chart: str) -> Path:
    """The render base of *chart* (a name in RENDER_BASE_VALUES), for a test
    that applies it to some renders only, or to another chart."""
    return _REPO / RENDER_BASE_VALUES[chart]


#: The names the threshold-exporter base mounts, for tests that check what is mounted.
EXPORTER_BASELINE_CONFIGMAPS: list[str] = yaml.safe_load(
    (_REPO / RENDER_BASE_VALUES["threshold-exporter"]).read_text(encoding="utf-8")
)["thresholdConfig"]["configMaps"]


# ── tenant-api settings: TA_* env, not args (ADR-203 §12) ──────────────

import re  # noqa: E402

_TENANT_API_GO = Path(__file__).resolve().parents[2] / "components" / "tenant-api"
#: The settings table (cmd/server/settings.go): one row per setting, its Env and
#: Flag on the row's first line. Every TA_* variable tenant-api reads is a row
#: (the startup check accepts exactly those; TestNoSettingIsReadOutsideTheTable
#: keeps reads out of anywhere else), and every flag it registers is one
#: (TestSettings_ServerFlagsAreTheTable).
_SETTINGS_GO = _TENANT_API_GO / "cmd" / "server" / "settings.go"
_ROW = re.compile(r'\{Env:\s*"([A-Z0-9_]*)",\s*Flag:\s*"([a-z0-9-]*)"')


def _settings_rows() -> list[tuple[str, str]]:
    rows = _ROW.findall(_SETTINGS_GO.read_text(encoding="utf-8"))
    assert len(rows) >= 40, f"{_SETTINGS_GO}: only {len(rows)} settings rows"
    return rows


def tenant_api_known_envs() -> frozenset[str]:
    """The TA_* names tenant-api accepts in its environment (the settings table)."""
    return frozenset(env for env, _ in _settings_rows() if env.startswith("TA_"))


def tenant_api_flag_envs() -> dict[str, str]:
    """flag name → the TA_* variable tenant-api reads its default from, from
    the settings table — never a hand list."""
    return {flag: env for env, flag in _settings_rows() if env.startswith("TA_") and flag}


def tenant_api_setting(container: dict, flag: str) -> "str | None":
    """The value the tenant-api container gives *flag*: its TA_* env value
    when the flag has one (the chart passes those as env), else `--flag=v`
    in args; None when absent. A bare switch passed as env reads "true"."""
    env = tenant_api_flag_envs().get(flag)
    if env is not None:
        values = [e.get("value") for e in container.get("env") or [] if e.get("name") == env]
    else:
        values = [a.split("=", 1)[1] for a in container.get("args") or []
                  if isinstance(a, str) and a.startswith(f"--{flag}=")]
    assert len(values) <= 1, (flag, values)
    return values[0] if values else None
