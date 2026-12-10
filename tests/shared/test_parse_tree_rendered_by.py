"""`da-guard parse-tree`'s `rendered_by` held to the renders themselves (#2962).

Each case writes one platform carrier in one location of the shipped sample
conf.d, changes it on the PR side, renders both sides (served values and
routes, `_render_diff.compare`) and asserts that the views that changed are
exactly what parse-tree says reads that key there: `[]` must change nothing,
a reader must change its view. The oracle is the renders — Go's table is the
thing under test, so a rule that agrees with another table but not with what
the exporter and the route generator do is red here.

`exact` cases change something every listed reader renders, so the views
must equal the readers; the others only need the changed views to be among
them and not empty (a threshold in `tenants:` reaches no route).
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "tools" / "ops"))
sys.path.insert(0, str(ROOT / "scripts" / "tools"))

import _lib_parse_tree  # noqa: E402
import _render_diff as rd  # noqa: E402
import config_diff as cd  # noqa: E402

SAMPLE = ROOT / "components" / "threshold-exporter" / "config" / "conf.d"
AT = "2026-10-10T00:00:00Z"
VIEW = {"exporter": rd.VIEW_SERVED, "generator": rd.VIEW_ROUTES}

pytestmark = pytest.mark.usefixtures("da_guard_env")


def _sub(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{old!r} occurs {text.count(old)} times in {path}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def _put(rel: str, text: str):
    return lambda d: (d / rel).write_text(text, encoding="utf-8")


def _append(rel: str, text: str):
    def f(d: Path) -> None:
        with open(d / rel, "a", encoding="utf-8") as fh:
            fh.write(text)
    return f


def _both(*fs):
    return lambda d: [f(d) for f in fs]


ENFORCED = ("_routing_enforced:\n  enabled: true\n  receiver:\n    type: webhook\n"
            "    url: \"https://noc.example.com/hook\"\n")
BIND_P1 = lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',  # noqa: E731
                         '    mysql_connection_usage_percent: "70"\n    _profile: p1\n')
NESTED_CARRIER = "examples/_defaults.yaml"

# (id, file, key, setup on both sides, edit on the PR side, exact)
CASES = [
    # the root defaults carrier
    ("root-carrier.defaults", "_defaults.yaml", "defaults", None,
     lambda d: _sub(d / "_defaults.yaml", "\ndimensions:\n", "\ndefaults:\n  container_memory: 86\n\ndimensions:\n"), True),
    ("root-carrier.state_filters", "_defaults.yaml", "state_filters", None,
     lambda d: _sub(d / "_defaults.yaml", 'reasons: ["CrashLoopBackOff"]\n    severity: "critical"',
                    'reasons: ["CrashLoopBackOff"]\n    severity: "warning"'), True),
    ("root-carrier._routing_defaults", "_defaults.yaml", "_routing_defaults", None,
     lambda d: _sub(d / "_defaults.yaml", 'group_wait: "30s"', 'group_wait: "99s"'), True),
    ("root-carrier._routing_enforced", "_defaults.yaml", "_routing_enforced",
     _append("_defaults.yaml", "\n" + ENFORCED),
     lambda d: _sub(d / "_defaults.yaml", "https://noc.example.com/hook", "https://noc.example.com/h2"), True),
    ("root-carrier.profiles", "_defaults.yaml", "profiles",
     _both(_append("_defaults.yaml", "\nprofiles:\n  p1:\n    container_memory: 50\n"), BIND_P1),
     lambda d: _sub(d / "_defaults.yaml", "container_memory: 50", "container_memory: 51"), True),
    ("root-carrier.tenants", "_defaults.yaml", "tenants",
     _append("_defaults.yaml", "\ntenants:\n  db-a:\n    container_memory: \"60\"\n"),
     lambda d: _sub(d / "_defaults.yaml", 'container_memory: "60"', 'container_memory: "61"'), False),
    # #4163: a registry key is in the built-in layer, so the list renders
    # nothing for it; the list's own effect is on a key outside the registry.
    ("root-carrier.optional_overrides", "_defaults.yaml", "optional_overrides",
     _both(lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                          '    mysql_connection_usage_percent: "70"\n    x_opt_root_2962: "100"\n'),
           lambda d: _sub(d / "_defaults.yaml", "\ndimensions:\n",
                          "\noptional_overrides:\n  - x_opt_root_2962\n\ndimensions:\n")),
     lambda d: _sub(d / "_defaults.yaml", "  - x_opt_root_2962", "  - x_opt_root_2962x"), True),
    ("root-carrier.dimensions", "_defaults.yaml", "dimensions",
     lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                    '    mysql_connection_usage_percent: "70"\n    container_cpu{version="v2"}: "60"\n'),
     lambda d: _sub(d / "_defaults.yaml", "  container_cpu: [version]\n", "  container_cpu: [versionx]\n"), True),
    # another root `_` file
    ("root-other.dimensions", "_extra.yaml", "dimensions",
     _both(lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                          '    mysql_connection_usage_percent: "70"\n    mysql_connection_usage_percent{db="a"}: "60"\n'),
           _put("_extra.yaml", "dimensions:\n  mysql_connection_usage_percent: [dbx]\n")),
     lambda d: _sub(d / "_extra.yaml", "[dbx]", "[db]"), True),
    ("root-other.optional_overrides", "_extra.yaml", "optional_overrides",
     _both(lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                          '    mysql_connection_usage_percent: "70"\n    x_opt_2962: "100"\n'),
           _put("_extra.yaml", "optional_overrides:\n  - x_opt_2962\n")),
     lambda d: _sub(d / "_extra.yaml", "  - x_opt_2962\n", "  - x_opt_2962x\n"), True),
    ("root-routing-profiles.routing_profiles", "_routing_profiles.yaml", "routing_profiles",
     _both(lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                          '    mysql_connection_usage_percent: "70"\n    _routing_profile: root-p\n'),
           _put("_routing_profiles.yaml", "routing_profiles:\n  root-p:\n    receiver:\n      type: webhook\n"
                                          "      url: \"https://hooks.example.com/rp\"\n")),
     lambda d: _sub(d / "_routing_profiles.yaml", "https://hooks.example.com/rp", "https://hooks.example.com/r2"),
     True),
    ("root-routing-profiles.tenants", "_routing_profiles.yaml", "tenants",
     _put("_routing_profiles.yaml", "routing_profiles: {}\ntenants:\n  db-a:\n    container_memory: \"60\"\n"),
     lambda d: _sub(d / "_routing_profiles.yaml", 'container_memory: "60"', 'container_memory: "61"'), False),
    ("root-other.defaults", "_extra.yaml", "defaults",
     _put("_extra.yaml", "defaults:\n  container_memory: 70\n"),
     lambda d: _sub(d / "_extra.yaml", "container_memory: 70", "container_memory: 71"), True),
    ("root-other.state_filters", "_extra.yaml", "state_filters",
     _put("_extra.yaml", "state_filters:\n  x_oom:\n    reasons: [OOMKilled]\n    severity: critical\n"),
     lambda d: _sub(d / "_extra.yaml", "severity: critical", "severity: warning"), True),
    ("root-other._routing_defaults", "_routing_extra.yaml", "_routing_defaults", None,
     _put("_routing_extra.yaml", "_routing_defaults:\n  receiver:\n    type: webhook\n"
                                 "    url: \"https://hooks.example.com/x\"\n"), False),
    ("root-other._routing_enforced", "_noc.yaml", "_routing_enforced", None,
     _put("_noc.yaml", ENFORCED), True),
    ("root-other.routing_profiles", "_extra.yaml", "routing_profiles",
     _put("_extra.yaml", "routing_profiles:\n  domain-finance-tier1:\n    receiver:\n      type: webhook\n"
                         "      url: \"https://hooks.example.com/f\"\n"),
     lambda d: _sub(d / "_extra.yaml", "https://hooks.example.com/f", "https://hooks.example.com/g"), True),
    ("root-profiles-file.profiles", "_profiles.yaml", "profiles",
     _both(_put("_profiles.yaml", "profiles:\n  p1:\n    container_memory: 50\n"), BIND_P1),
     lambda d: _sub(d / "_profiles.yaml", "container_memory: 50", "container_memory: 51"), True),
    ("root-platform.tenants._routing", "_platform.yaml", "tenants",
     _put("_platform.yaml", "tenants:\n  db-a:\n    container_memory: \"60\"\n"),
     lambda d: _put("_platform.yaml", "tenants:\n  db-a:\n    container_memory: \"60\"\n    _routing:\n"
                                      "      receiver:\n        type: webhook\n"
                                      "        url: \"https://hooks.example.com/a\"\n")(d), True),
    # a directory's defaults carrier
    ("nested-carrier.defaults", NESTED_CARRIER, "defaults",
     _put(NESTED_CARRIER, "defaults:\n  container_memory: 80\n"),
     lambda d: _sub(d / NESTED_CARRIER, "container_memory: 80", "container_memory: 81"), True),
    ("nested-carrier.state_filters", NESTED_CARRIER, "state_filters",
     _put(NESTED_CARRIER, "defaults:\n  container_memory: 80\nstate_filters:\n  x_oom:\n"
                          "    reasons: [OOMKilled]\n    severity: critical\n"),
     lambda d: _sub(d / NESTED_CARRIER, "severity: critical", "severity: warning"), True),
    ("nested-carrier._routing_defaults", NESTED_CARRIER, "_routing_defaults",
     _put(NESTED_CARRIER, "defaults:\n  container_memory: 80\n_routing_defaults:\n  group_wait: \"45s\"\n"),
     lambda d: _sub(d / NESTED_CARRIER, 'group_wait: "45s"', 'group_wait: "46s"'), True),
    ("nested-carrier.optional_overrides", NESTED_CARRIER, "optional_overrides",
     _put(NESTED_CARRIER, "defaults:\n  container_memory: 80\noptional_overrides:\n  - x_opt_2962\n"),
     lambda d: _sub(d / NESTED_CARRIER, "  - x_opt_2962\n", "  - x_opt_2962x\n"), True),
    ("nested-carrier.dimensions", NESTED_CARRIER, "dimensions",
     _both(lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                          '    mysql_connection_usage_percent: "70"\n    mysql_connection_usage_percent{db="a"}: "60"\n'),
           _put(NESTED_CARRIER, "defaults:\n  container_memory: 80\ndimensions:\n  mysql_connection_usage_percent: [dbx]\n")),
     lambda d: _sub(d / NESTED_CARRIER, "[dbx]", "[db]"), True),
    ("nested-carrier.profiles", NESTED_CARRIER, "profiles",
     _put(NESTED_CARRIER, "defaults:\n  container_memory: 80\nprofiles:\n  p1:\n    container_memory: 50\n"),
     lambda d: _sub(d / NESTED_CARRIER, "container_memory: 50", "container_memory: 51"), True),
    ("nested-carrier.tenants", NESTED_CARRIER, "tenants",
     _put(NESTED_CARRIER, "defaults:\n  container_memory: 80\ntenants:\n  es-prod:\n"
                          "    container_memory: \"60\"\n"),
     lambda d: _sub(d / NESTED_CARRIER, 'container_memory: "60"', 'container_memory: "61"'), True),
    # another `_` file below the root
    # (#3014 deleted the real file of this name; the row builds its own)
    ("nested-other.defaults", "examples/_defaults-multidb.yaml", "defaults",
     _put("examples/_defaults-multidb.yaml", "defaults:\n  mysql_connection_usage_percent: 80\n"),
     lambda d: _sub(d / "examples/_defaults-multidb.yaml", "  mysql_connection_usage_percent: 80\n",
                    "  mysql_connection_usage_percent: 81\n"), True),
    ("nested-other.tenants", "examples/_platform.yaml", "tenants",
     _put("examples/_platform.yaml", "tenants:\n  es-prod:\n    container_memory: \"60\"\n"),
     lambda d: _sub(d / "examples/_platform.yaml", 'container_memory: "60"', 'container_memory: "61"'), True),
    ("nested-profiles-file-yml.routing_profiles", "examples/_routing_profiles.yml", "routing_profiles",
     lambda d: (d / "examples/_routing_profiles.yaml").rename(d / "examples/_routing_profiles.yml"),
     lambda d: _sub(d / "examples/_routing_profiles.yml", 'service_key: {secret: {key: pagerduty-service-key}}',
                    'service_key: {secret: {key: pagerduty-service-key-2}}'), True),
    ("nested-profiles-file.routing_profiles", "examples/_routing_profiles.yaml", "routing_profiles", None,
     lambda d: _sub(d / "examples/_routing_profiles.yaml", 'service_key: {secret: {key: pagerduty-service-key}}',
                    'service_key: {secret: {key: pagerduty-service-key-2}}'), True),
    # a tenant file (no `_` name), at the root and below it (#2825): only
    # `tenants:` is read; the other carriers are stripped (#1676)
    ("tenant-file.tenants", "db-a.yaml", "tenants", None,
     lambda d: _sub(d / "db-a.yaml", 'mysql_connection_usage_percent: "70"',
                    'mysql_connection_usage_percent: "71"'), False),
    ("tenant-file.tenants._routing", "db-a.yaml", "tenants", None,
     lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                    '    mysql_connection_usage_percent: "70"\n    _routing:\n      receiver:\n'
                    '        type: webhook\n        url: "https://hooks.example.com/a"\n'), True),
    ("nested-tenant-file.tenants", "examples/es-prod.yaml", "tenants", None,
     lambda d: _sub(d / "examples/es-prod.yaml", 'es_pending_tasks: "50"', 'es_pending_tasks: "51"'), False),
    ("tenant-file.defaults", "db-a.yaml", "defaults",
     _append("db-a.yaml", "\ndefaults:\n  container_memory: 86\n"),
     lambda d: _sub(d / "db-a.yaml", "container_memory: 86", "container_memory: 87"), True),
    ("nested-tenant-file.defaults", "examples/es-prod.yaml", "defaults",
     _append("examples/es-prod.yaml", "\ndefaults:\n  container_memory: 86\n"),
     lambda d: _sub(d / "examples/es-prod.yaml", "container_memory: 86", "container_memory: 87"), True),
    ("tenant-file.state_filters", "db-a.yaml", "state_filters",
     _append("db-a.yaml", "\nstate_filters:\n  x_oom:\n    reasons: [OOMKilled]\n    severity: critical\n"),
     lambda d: _sub(d / "db-a.yaml", "severity: critical", "severity: warning"), True),
    ("tenant-file.optional_overrides", "db-a.yaml", "optional_overrides",
     _append("db-a.yaml", "\noptional_overrides:\n  - x_opt_2962\n"),
     lambda d: _sub(d / "db-a.yaml", "  - x_opt_2962\n", "  - x_opt_2962x\n"), True),
    ("tenant-file.dimensions", "db-a.yaml", "dimensions",
     _both(lambda d: _sub(d / "db-a.yaml", '    mysql_connection_usage_percent: "70"\n',
                          '    mysql_connection_usage_percent: "70"\n    mysql_connection_usage_percent{db="a"}: "60"\n'),
           _append("db-a.yaml", "\ndimensions:\n  mysql_connection_usage_percent: [dbx]\n")),
     lambda d: _sub(d / "db-a.yaml", "[dbx]", "[db]"), True),
    ("tenant-file.profiles", "db-a.yaml", "profiles",
     _both(_append("db-a.yaml", "\nprofiles:\n  p1:\n    container_memory: 50\n"), BIND_P1),
     lambda d: _sub(d / "db-a.yaml", "container_memory: 50", "container_memory: 51"), True),
    ("tenant-file._routing_defaults", "db-a.yaml", "_routing_defaults",
     _append("db-a.yaml", "\n_routing_defaults:\n  group_wait: \"45s\"\n"),
     lambda d: _sub(d / "db-a.yaml", 'group_wait: "45s"', 'group_wait: "46s"'), True),
    ("tenant-file._routing_enforced", "db-a.yaml", "_routing_enforced",
     _append("db-a.yaml", "\n" + ENFORCED),
     lambda d: _sub(d / "db-a.yaml", "https://noc.example.com/hook", "https://noc.example.com/h2"), True),
    ("tenant-file.routing_profiles", "db-a.yaml", "routing_profiles",
     _append("db-a.yaml", "\nrouting_profiles:\n  domain-finance-tier1:\n    receiver:\n      type: webhook\n"
                          "      url: \"https://hooks.example.com/f\"\n"),
     lambda d: _sub(d / "db-a.yaml", "https://hooks.example.com/f", "https://hooks.example.com/g"), True),
]


@pytest.mark.parametrize("case_id,rel,key,setup,edit,exact", CASES, ids=[c[0] for c in CASES])
def test_rendered_by_matches_the_renders(tmp_path, case_id, rel, key, setup, edit, exact):
    old, new = tmp_path / "old", tmp_path / "new"
    shutil.copytree(SAMPLE, old)
    shutil.copytree(SAMPLE, new)
    if setup:
        setup(old)
        setup(new)
    edit(new)
    doc = _lib_parse_tree.run(new, None, 60)
    readers = doc["rendered_by"][rel][key]
    diff = rd.compare(old, new, AT, served_report=cd.served_sections)
    report = cd.build_report(diff, old, new)
    statuses = {name: v.status for name, v in report["views"].items()}
    assert set(statuses.values()) == {"computed"}, statuses
    changed = {rd.VIEW_SERVED} if cd._served_changed(report) else set()
    if report["routes"] or report["receivers"] or report["inhibits"]:
        changed.add(rd.VIEW_ROUTES)
    claimed = {VIEW[r] for r in readers}
    if exact:
        assert changed == claimed, (case_id, readers, sorted(changed))
    else:
        assert changed and changed <= claimed, (case_id, readers, sorted(changed))


def test_every_rendered_carrier_is_answered():
    """config-diff's carriers are a subset of what rendered_by answers for."""
    import re
    src = (ROOT / "components/threshold-exporter/app/cmd/da-guard/rendered_by.go").read_text(encoding="utf-8")
    block = re.search(r"var renderedByKeys = \[\]string\{(.*?)\}", src, re.S).group(1)
    answered = set(re.findall(r'"([^"]+)"', block))
    assert set(cd.RENDERED_CARRIERS) <= answered, set(cd.RENDERED_CARRIERS) - answered
