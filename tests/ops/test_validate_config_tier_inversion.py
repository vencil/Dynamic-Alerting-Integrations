"""validate-config `tier_inversion`（#3691）：租戶實際拿到的 critical 不比 warning 嚴。

判的是 /metrics 給每個租戶的值、逐時段（da-guard served-values `--schedules-only`，
不讀單一時刻，所以幾點跑都同一個結論，#3877），
不是單一檔案：profile 的 `<base>_critical` 對平台檔的 `<base>`、時段對另一層的
預設值，這類跨檔倒置 check_threshold_unit_sanity 的 TIER-INVERSION 看不到。
「嚴」的方向取自出貨告警的比較（`metric_observed_map.yaml` 的 `direction`）。
租戶 id 是 fixture 名（AGENTS.md NN-tenant-agnostic）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import validate_config as vc

pytestmark = pytest.mark.usefixtures("da_guard_env")

_REPO = Path(__file__).resolve().parents[2]


def _tree(root: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return str(root)


def test_a_profile_critical_under_a_platform_warning_fails(tmp_path):
    """The case no single file shows: the profile's critical (70) and the
    root default's warning (80) live in two files."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n"
                          "profiles:\n  gold:\n    mysql_connection_usage_percent_critical: \"70\"\n",
        "tx.yaml": "tenants:\n  tx:\n    _profile: gold\n"}))
    assert r["status"] == vc.FAIL, r
    assert len(r["details"]) == 1, r
    line = r["details"][0]
    assert "'tx'" in line and "`mysql_connection_usage_percent`" in line and "00:00-24:00" in line, line
    assert "critical 70 is not above warning 80" in line, line


def test_a_stricter_critical_passes(tmp_path):
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"95\"\n"}))
    assert r["status"] == vc.PASS, r


def test_only_the_window_that_inverts_is_named(tmp_path):
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"95\"\n"
                   "    mysql_connection_usage_percent:\n      default: \"70\"\n      overrides:\n"
                   "        - window: \"01:00-03:00\"\n          value: \"99\"\n"}))
    assert r["status"] == vc.FAIL, r
    assert len(r["details"]) == 1 and "01:00-03:00" in r["details"][0], r


def test_a_dimensional_warning_counts_in_the_tenants_largest_warning(tmp_path):
    """The shipped threshold rule is `max by(tenant)` over the tier's series,
    dimensional ones included: a dimensional warning (97) above the plain
    critical (95) makes the alert's warning 97."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\ndimensions:\n  mysql_connection_usage_percent: [db]\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"95\"\n"
                   "    'mysql_connection_usage_percent{db=\"a\"}': \"97\"\n"}))
    assert r["status"] == vc.FAIL, r
    assert "critical 95 is not above warning 97" in r["details"][0], r


def test_a_dimensional_critical_under_the_plain_warning_fails(tmp_path):
    """Review F1: the critical is dimensional (60), the warning the root's
    default (80): the alert's critical fires at 60, before its warning."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\ndimensions:\n  mysql_connection_usage_percent: [db]\n",
        "tx.yaml": "tenants:\n  tx:\n    'mysql_connection_usage_percent{db=\"a\"}': \"60:critical\"\n"}))
    assert r["status"] == vc.FAIL, r
    assert "critical 60 is not above warning 80" in r["details"][0], r


def test_a_larger_dimensional_critical_lifts_the_tenants_critical(tmp_path):
    """Review F2: the alert's critical is max(70, 99) = 99, above the warning
    (80): no inversion, though the plain critical alone is below it."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\ndimensions:\n  mysql_connection_usage_percent: [db]\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"70\"\n"
                   "    'mysql_connection_usage_percent{db=\"a\"}': \"99:critical\"\n"}))
    assert r["status"] == vc.PASS, r


def test_stricter_is_the_shipped_alerts_direction(tmp_path, monkeypatch):
    """For an alert that fires on a low value, critical must be BELOW warning."""
    import _observed_map_lib
    real = _observed_map_lib.load_observed_map

    def flipped(*a, **kw):
        m = dict(real(*a, **kw))
        for k in ("mysql_connection_usage_percent", "mysql_connection_usage_percent_critical"):
            m[k] = {**m[k], "direction": "<"}
        return m
    monkeypatch.setattr(_observed_map_lib, "load_observed_map", flipped)
    files = {"_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n"}
    below = vc.check_tier_inversion(_tree(tmp_path / "below", {
        **files, "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"70\"\n"}))
    above = vc.check_tier_inversion(_tree(tmp_path / "above", {
        **files, "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"95\"\n"}))
    assert below["status"] == vc.PASS, below
    assert above["status"] == vc.FAIL and "is not below warning 80" in above["details"][0], above


def test_a_key_the_map_defers_is_not_judged(tmp_path):
    """container_cpu's alerts compare a version-aware recording rule the map
    does not record (KNOWN_DEFERRED): it has no direction, so no verdict."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  container_cpu: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    container_cpu_critical: \"60\"\n"}))
    assert r["status"] == vc.PASS, r


def test_unreadable_reading_is_not_checked(tmp_path, monkeypatch):
    def boom(*a, **kw):
        raise vc.DaGuardNotFoundError("no da-guard")
    monkeypatch.setattr(vc, "load_served_schedules", boom)
    r = vc.check_tier_inversion(str(tmp_path))
    assert r["status"] == vc.WARN and r["details"][0].startswith("not checked:"), r
    # Not the advice to edit thresholds: nothing was judged.
    assert r["hint"] == vc._TIER_INVERSION_NOT_CHECKED_HINT, r


def test_the_shipped_example_tree_passes():
    r = vc.check_tier_inversion(str(_REPO / "components/threshold-exporter/config/conf.d"))
    assert r["status"] == vc.PASS, r


def test_the_row_fails_validate_config(tmp_path):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"60\"\n"})
    p = subprocess.run([sys.executable, str(_REPO / "scripts/tools/ops/validate_config.py"),
                        "--config-dir", conf_d, "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    rows = {r["check"]: r for r in json.loads(p.stdout)}
    assert rows["tier_inversion"]["status"] == vc.FAIL, rows["tier_inversion"]
    assert p.returncode == 1, p.returncode


def test_an_equal_critical_is_inverted(tmp_path):
    """Equal fires both at once, and dedup then mutes the warning: no stricter."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"80\"\n"}))
    assert r["status"] == vc.FAIL and "critical 80 is not above warning 80" in r["details"][0], r


def test_windows_that_do_not_meet_are_not_compared(tmp_path):
    """Both tiers raised in the same window: in no minute is the critical
    below the warning, though the window's warning (99) is above the
    default's critical (95)."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n"
                   "    mysql_connection_usage_percent:\n      default: \"70\"\n      overrides:\n"
                   "        - window: \"01:00-03:00\"\n          value: \"99\"\n"
                   "    mysql_connection_usage_percent_critical:\n      default: \"95\"\n      overrides:\n"
                   "        - window: \"01:00-03:00\"\n          value: \"120\"\n"}))
    assert r["status"] == vc.PASS, r


def test_nothing_to_compare_says_so(tmp_path):
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent: \"70\"\n"}))
    assert r["status"] == vc.PASS and "nothing to compare" in r["details"][0], r


def test_a_critical_no_shipped_alert_compares_is_not_judged(tmp_path):
    """kafka_broker_count's pack normalises only the warning tier: the map has
    no `kafka_broker_count_critical` entry, so no critical alert fires and
    there is nothing to invert — whatever the critical value."""
    import _observed_map_lib
    observed = _observed_map_lib.load_observed_map()
    assert _observed_map_lib.lookup(observed, "kafka_broker_count")[0] \
        is _observed_map_lib.LookupKind.COMPARED
    assert _observed_map_lib.lookup(observed, "kafka_broker_count_critical")[0] \
        is not _observed_map_lib.LookupKind.COMPARED
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  kafka_broker_count: 3\n",
        "tx.yaml": "tenants:\n  tx:\n    kafka_broker_count_critical: \"5\"\n"}))
    assert r["status"] == vc.PASS and "nothing to compare" in r["details"][0], r


def test_tiers_whose_directions_disagree_are_not_judged(tmp_path, monkeypatch):
    import _observed_map_lib
    real = _observed_map_lib.load_observed_map

    def split(*a, **kw):
        m = dict(real(*a, **kw))
        m["mysql_connection_usage_percent"] = {**m["mysql_connection_usage_percent"], "direction": "<"}
        return m
    monkeypatch.setattr(_observed_map_lib, "load_observed_map", split)
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"70\"\n"}))
    assert r["status"] == vc.PASS and "nothing to compare" in r["details"][0], r


def test_a_file_the_exporter_drops_is_not_checked(tmp_path):
    """The dropped file's tenant is not served, so a PASS would claim a
    tenant it never judged (#3691)."""
    # A syntax error: validate_config's yaml_syntax row names it and the
    # other rows still run on the rest of the tree (the CLI: called alone, the
    # served reading refuses such a tree outright).
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"60\"\n   bad: [\n",
        "ty.yaml": "tenants:\n  ty:\n    mysql_connection_usage_percent_critical: \"95\"\n"})
    p = subprocess.run([sys.executable, str(_REPO / "scripts/tools/ops/validate_config.py"),
                        "--config-dir", conf_d, "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    r = {row["check"]: row for row in json.loads(p.stdout)}["tier_inversion"]
    assert r["status"] == vc.WARN, r
    assert r["details"][0].startswith("not checked:") and "tx.yaml" in r["details"][0], r


@pytest.mark.parametrize("at", [
    "2026-11-14T01:30:00Z",  # inside the part of the day /metrics cannot be gathered in
    "2026-11-14T05:00:00Z",  # outside it
])
def test_a_part_of_the_day_metrics_cannot_be_gathered_in_is_named(tmp_path, at):
    """01:00-03:00 the two keys collide into one series: /metrics fails then
    and serves nothing; the row says that part was not judged — whatever the
    time of day the check runs at (#3877: run inside that part, served-values
    `--schedules` exited 2 and the row turned to "not checked"). `at` pins the
    run's instant on both sides of the window, so the verdict no longer reads
    the wall clock."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"95\"\n"
                   "    mysql_connection_usage_percent:\n      default: \"70\"\n      overrides:\n"
                   "        - window: \"01:00-03:00\"\n          value: \"50:critical\"\n"}), at=at)
    assert r["status"] == vc.PASS, r
    # #3991: the tree's part of the day, as served-values' `ungathered` names it.
    assert r["details"][-1] == ("not judged where /metrics cannot be gathered (nothing is served): "
                                "01:00-03:00 UTC"), r


_ALL_DAY_COLLISION = {
    "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
    "ta.yaml": "tenants:\n  ta:\n    mysql_connection_usage_percent: \"70:critical\"\n"
               "    mysql_connection_usage_percent_critical: \"95\"\n",
}


def test_a_day_metrics_cannot_be_gathered_in_at_all_is_not_checked(tmp_path):
    """#3991: the two keys give one series at every minute, so no key is served
    and no segment exists to carry the error; served-values' `ungathered`
    names the whole day. Nothing was compared: not checked, never a PASS
    that reads as "nothing to compare"."""
    r = vc.check_tier_inversion(_tree(tmp_path, _ALL_DAY_COLLISION), at="2026-07-01T12:00:00Z")
    assert r["status"] == vc.WARN, r
    assert r["details"] == ["not checked: tier inversion across files was not judged (the exporter's "
                            "/metrics cannot be gathered at any minute of the day, so nothing is "
                            "served to judge — the guard_errors row names why)"], r



@pytest.mark.parametrize("parts,all_day", [
    ([("00:00", "12:00", "e1"), ("12:00", "24:00", "e2")], True),   # two errors, no gap
    ([("00:00", "01:00", "e"), ("03:00", "24:00", "e")], False),    # a gap 01:00-03:00 gathers
    ([("01:00", "24:00", "e")], False),                             # 00:00-01:00 gathers
    ([("00:00", "23:59", "e")], False),                             # the last minute gathers
    ([], False),
], ids=["contiguous", "gap", "late-start", "early-end", "none"])
def test_the_whole_day_is_only_parts_that_meet(parts, all_day):
    """#3991: "not checked" only when the parts leave no minute of the day
    that gathers — parts ending at 24:00 with a gap between them still
    leave keys served, and judged, in the gap."""
    from _lib_tenant_values import UngatheredPart
    got_all_day, note = vc._ungathered_reading(tuple(UngatheredPart(*p) for p in parts))
    assert got_all_day is all_day
    if all_day or not parts:
        assert note == []
    else:
        assert note == ["not judged where /metrics cannot be gathered (nothing is served): "
                        + ", ".join(f"{a}-{b} UTC" for a, b, _e in parts)]


# ── `expires:`：到期後才倒置的樹 ─────────────────────────────────────────────

_AT = "2030-01-01T00:00:00Z"
_ROOT = {"_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n"}


def _boxed(warning: str, expires: str, critical: str) -> str:
    return (f"    mysql_connection_usage_percent:\n      default: \"{warning}\"\n"
            f"      expires: \"{expires}\"\n"
            f"    mysql_connection_usage_percent_critical: {critical}\n")


def test_a_time_box_whose_end_inverts_the_tiers_fails_before_it_ends(tmp_path):
    """70/75 today; once the time-box ends the platform's 80 is back above the
    critical 75, on a day nobody changes a file."""
    d = _tree(tmp_path, {**_ROOT, "tx.yaml": "tenants:\n  tx:\n"
                         + _boxed("70", "2030-06-01T00:00:00Z", '"75"')})
    r = vc.check_tier_inversion(d, at=_AT)
    assert r["status"] == vc.FAIL and len(r["details"]) == 1, r
    assert "at 2030-06-01T00:00:00Z passes" in r["details"][0], r
    assert "critical 75 is not above warning 80" in r["details"][0], r
    # Once it has passed it is today's finding, and names no time-box.
    now = vc.check_tier_inversion(d, at="2030-06-02T00:00:00Z")
    assert now["status"] == vc.FAIL and "expires" not in now["details"][0], now


def test_a_time_box_whose_end_is_harmless_passes(tmp_path):
    r = vc.check_tier_inversion(_tree(tmp_path, {**_ROOT, "tx.yaml": "tenants:\n  tx:\n"
                                + _boxed("70", "2030-06-01T00:00:00Z", '"95"')}), at=_AT)
    assert r["status"] == vc.PASS, r


def test_an_inversion_there_today_is_reported_once(tmp_path):
    """tx is inverted now and after ty's time-box: one line, not two."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        **_ROOT, "tx.yaml": "tenants:\n  tx:\n    mysql_connection_usage_percent_critical: \"60\"\n",
        "ty.yaml": "tenants:\n  ty:\n" + _boxed("70", "2030-06-01T00:00:00Z", '"95"')}), at=_AT)
    assert r["status"] == vc.FAIL and len(r["details"]) == 1, r


_TWO_KEYS = {"_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n"
                               "  kafka_broker_count: 80\n"}


def test_each_time_box_of_one_tenant_is_judged(tmp_path):
    """tx: the first of two time-boxes inverts; the line names that one, not
    the later one. ty's single later time-box must not hide it."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        **_TWO_KEYS,
        "tx.yaml": "tenants:\n  tx:\n" + _boxed("70", "2030-03-01T00:00:00Z", '"75"')
                   + "    kafka_broker_count:\n      default: \"60\"\n      expires: \"2030-04-01T00:00:00Z\"\n",
        "ty.yaml": "tenants:\n  ty:\n" + _boxed("70", "2030-05-01T00:00:00Z", '"75"')}), at=_AT)
    assert r["status"] == vc.FAIL and len(r["details"]) == 2, r
    by = {t: next(d for d in r["details"] if f"tenant '{t}'" in d) for t in ("tx", "ty")}
    assert "at 2030-03-01T00:00:00Z passes" in by["tx"], by
    assert "at 2030-05-01T00:00:00Z passes" in by["ty"], by


def _profile_boxed(expires: str, value: str = "72") -> dict[str, str]:
    """A root whose profile `gold` time-boxes the warning tier itself."""
    return {"_defaults.yaml": _ROOT["_defaults.yaml"] + "profiles:\n  gold:\n"
            f"    mysql_connection_usage_percent:\n      default: \"{value}\"\n"
            f"      expires: \"{expires}\"\n"}


def test_a_time_box_that_gives_way_to_another_is_followed_to_the_end(tmp_path):
    """tx: its own 70 ends in March, the profile's 72 takes over and ends in
    June, and only then is the platform's 80 above the critical 75. Today's
    reading shows the March one alone. ty's later one must not take the blame."""
    r = vc.check_tier_inversion(_tree(tmp_path, {
        **_profile_boxed("2030-06-01T00:00:00Z"),
        "tx.yaml": "tenants:\n  tx:\n    _profile: gold\n" + _boxed("70", "2030-03-01T00:00:00Z", '"75"'),
        "ty.yaml": "tenants:\n  ty:\n" + _boxed("70", "2030-09-01T00:00:00Z", '"95"')}), at=_AT)
    assert r["status"] == vc.FAIL and len(r["details"]) == 1, r
    assert "at 2030-06-01T00:00:00Z passes" in r["details"][0], r


@pytest.mark.parametrize("expires", [
    "9999-12-31T23:59:59Z", "9999-12-31T23:59:59-08:00", "2099-01-01T00:00:00+24:00",
    "2099-01-01T00:00:00.123456789Z"])
def test_every_expires_the_exporter_takes_is_judged(tmp_path, expires):
    """The instants are da-guard's: none is parsed or added to here."""
    d = _tree(tmp_path, {**_ROOT, "tx.yaml": "tenants:\n  tx:\n" + _boxed("70", expires, '"95"')})
    assert vc.check_tier_inversion(d, at=_AT)["status"] == vc.PASS


def test_a_later_state_that_cannot_be_gathered_is_named(tmp_path):
    """tx's time-box gives way in June to a profile's `50:critical`, which
    collides with its own `_critical`: /metrics fails for every tenant from
    then on. ty's inversion, there from March to then, is still found."""
    files = {**_profile_boxed("2030-09-01T00:00:00Z", "50:critical"),
             "tx.yaml": "tenants:\n  tx:\n    _profile: gold\n" + _boxed("70", "2030-06-01T00:00:00Z", '"95"')}
    alone = vc.check_tier_inversion(_tree(tmp_path / "alone", files), at=_AT)
    assert alone["status"] == vc.WARN and "at 2030-06-01T00:00:00Z passes" in alone["details"][0], alone
    files["ty.yaml"] = "tenants:\n  ty:\n" + _boxed("70", "2030-03-01T00:00:00Z", '"75"')
    both = vc.check_tier_inversion(_tree(tmp_path / "both", files), at=_AT)
    assert both["status"] == vc.FAIL and "tenant 'ty'" in both["details"][0], both
    assert any("at 2030-06-01T00:00:00Z passes" in d for d in both["details"][1:]), both


def test_the_readings_are_bounded_and_say_what_is_left_out(tmp_path, monkeypatch):
    import _lib_tenant_values as tv
    monkeypatch.setattr(tv, "EXPIRY_READINGS", 2)
    files = {f"t{i}.yaml": f"tenants:\n  t{i}:\n"
             + _boxed("70", f"2030-06-{i + 1:02d}T00:00:00Z", '"95"') for i in range(4)}
    d = _tree(tmp_path, {**_ROOT, **files})
    r = vc.check_tier_inversion(d, at=_AT)
    assert r["status"] == vc.PASS and "not judged from 2030-06-03T00:00:00Z on" in r["details"][-1], r
    last = vc.check_tier_inversion(d, at="2030-06-02T00:00:00Z")
    assert not any("not judged from" in x for x in last["details"]), last


def test_policy_dsl_judges_after_the_time_box(tmp_path):
    """A rule the tenant meets only while its time-box runs."""
    d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n_policies:\n"
                          "  - name: cap\n    target: mysql_connection_usage_percent\n"
                          "    operator: lte\n    value: 75\n    severity: error\n",
        "tx.yaml": "tenants:\n  tx:\n" + _boxed("70", "2099-06-01T00:00:00Z", '"95"')})
    r = vc.check_policy_dsl(d)
    assert r["status"] == vc.FAIL, r
    assert "at 2099-06-01T00:00:00Z passes" in r["details"][0], r
    assert "1 error(s)" in r["details"][1], r


def test_a_warning_there_today_does_not_hide_an_error_to_come(tmp_path):
    """Two sources may name a rule alike: the tree's warning `cap` is broken
    now, the --policy-dsl error `cap` only once the time-box ends."""
    d = _tree(tmp_path / "conf.d", {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n  kafka_broker_count: 2\n"
                          "_policies:\n  - name: cap\n    target: mysql_connection_usage_percent\n"
                          "    operator: lte\n    value: 75\n    severity: warning\n",
        "tx.yaml": "tenants:\n  tx:\n    kafka_broker_count:\n      default: \"1\"\n"
                   "      expires: \"2099-06-01T00:00:00Z\"\n"})
    dsl = tmp_path / "dsl.yaml"
    dsl.write_text("policies:\n  - name: cap\n    target: mysql_connection_usage_percent\n"
                   "    operator: lte\n    value: 75\n    severity: error\n"
                   "    when:\n      target: kafka_broker_count\n      operator: gte\n      value: 2\n",
                   encoding="utf-8")
    r = vc.check_policy_dsl(d, str(dsl))
    assert r["status"] == vc.FAIL, r
    assert [x for x in r["details"] if x.startswith("[WARN]")] and any(
        x.startswith("[ERROR]") and "at 2099-06-01T00:00:00Z passes" in x for x in r["details"]), r


@pytest.mark.parametrize("critical,status", [('"75"', vc.FAIL), ('"95"', vc.WARN)])
def test_a_later_reading_that_fails_takes_nothing_back(tmp_path, monkeypatch, critical, status):
    """What was read before it is judged; what was not is named."""
    d = _tree(tmp_path, {**_ROOT, "tx.yaml": "tenants:\n  tx:\n"
                         + _boxed("70", "2030-03-01T00:00:00Z", critical),
                         "ty.yaml": "tenants:\n  ty:\n" + _boxed("70", "2030-06-01T00:00:00Z", '"95"')})
    real = vc.load_served_schedules

    def fails_in_june(*a, **kw):
        if kw["at"].startswith("2030-06"):
            raise vc.DaGuardError("killed", 137, "")
        return real(*a, **kw)
    monkeypatch.setattr(vc, "load_served_schedules", fails_in_june)
    r = vc.check_tier_inversion(d, at=_AT)
    assert r["status"] == status, r
    assert "not judged from 2030-06-01T00:00:00Z on: DaGuardError" in r["details"][-1], r
    assert (status == vc.WARN) or "at 2030-03-01T00:00:00Z passes" in r["details"][0], r
