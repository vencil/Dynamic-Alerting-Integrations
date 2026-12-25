"""Tests for generate_platform_data.py — tenant metadata 整合的 fail-loud 契約。

dev-rules #5（fail-loud validation）：真正的 loader 失敗必須炸掉，不得 silent
swallow。但「刻意缺席」（沒有 conf.d / 沒有 generator script）仍須保留寬容
fallback——這兩者不可混為一談，故正反兩面都釘。

背景：`_load_tenant_metadata()` 原本 `except Exception` 一律吞掉、印個 WARNING
就回傳 ({}, {})，於是 `build_platform_data()` 會整個略過 tenant_metadata /
tenant_groups 兩個 key，`make platform-data` 照樣 exit 0 寫出殘缺的
platform-data.json。殘缺產物一旦被 commit，drift gate 比對的是同樣殘缺的
輸出，就再也擋不住。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

from _go_refusal import assert_refused  # (#3206)
from _workflow_steps import load_precommit

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DX_DIR = _REPO_ROOT / "scripts" / "tools" / "dx"

# #2115 0-B/B4: the embedded tenant metadata is read through da-guard
# served-values, so every build of the platform data needs one.
pytestmark = pytest.mark.usefixtures("da_guard_env")


def _load_module():
    """每次載入一份新的 module（避免測試間 monkeypatch 互相污染）。"""
    spec = importlib.util.spec_from_file_location(
        "_gpd_under_test", str(_DX_DIR / "generate_platform_data.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestRealFailureIsFatal:
    """真正的失敗 → TenantMetadataError（不是 ({}, {})）。"""

    def test_generator_import_error_raises(self, tmp_path, monkeypatch):
        mod = _load_module()
        broken = tmp_path / "generate_tenant_metadata.py"
        broken.write_text('raise RuntimeError("boom")\n', encoding="utf-8")
        monkeypatch.setattr(mod, "SCRIPT_DIR", tmp_path)

        with pytest.raises(mod.TenantMetadataError, match="boom"):
            mod._load_tenant_metadata()

    def test_build_fn_exception_raises(self, tmp_path, monkeypatch):
        mod = _load_module()
        stub = tmp_path / "generate_tenant_metadata.py"
        stub.write_text(
            "def build_tenant_metadata(config_dir, at=None):\n"
            "    raise ValueError('bad yaml')\n",
            encoding="utf-8")
        monkeypatch.setattr(mod, "SCRIPT_DIR", tmp_path)

        with pytest.raises(mod.TenantMetadataError, match="bad yaml"):
            mod._load_tenant_metadata()

    def test_main_exits_nonzero_instead_of_writing_truncated_json(
            self, monkeypatch, capsys):
        """main() 把 TenantMetadataError 轉成乾淨的非 0 exit，不寫殘缺檔案。"""
        mod = _load_module()

        def _boom(at=None):
            raise mod.TenantMetadataError("tenant metadata generation failed: boom")

        monkeypatch.setattr(mod, "build_platform_data", _boom)
        monkeypatch.setattr(sys, "argv", ["generate_platform_data.py", "--dry-run"])

        with pytest.raises(SystemExit) as excinfo:
            mod.main()

        assert excinfo.value.code != 0
        assert "boom" in capsys.readouterr().err


class TestDaGuardFailureIsFatal:
    """#2115 0-B/B4：租戶來自 da-guard served-values。da-guard 不在、失敗、
    exporter 丟檔都是「真正的失敗」，不是「刻意缺席」：不得回 ({}, {})、
    不得寫出缺 tenant metadata 的 platform-data.json；CLI 以 rc 2 收場、
    da-guard 的 stderr 整份轉出。"""

    def test_missing_da_guard_raises_instead_of_falling_back(
            self, monkeypatch, tmp_path):
        mod = _load_module()
        monkeypatch.setenv("DA_GUARD_BINARY", str(tmp_path / "no-such-da-guard"))
        with pytest.raises(mod.TenantMetadataError, match="da-guard"):
            mod._load_tenant_metadata()

    def test_missing_da_guard_exits_2_and_names_it(
            self, monkeypatch, tmp_path, capsys):
        mod = _load_module()
        monkeypatch.setenv("DA_GUARD_BINARY", str(tmp_path / "no-such-da-guard"))
        monkeypatch.setattr(sys, "argv", ["generate_platform_data.py", "--check"])
        with pytest.raises(SystemExit) as excinfo:
            mod.main()
        assert excinfo.value.code == 2
        err = capsys.readouterr().err
        assert "da-guard binary not found" in err and "make da-guard-build" in err, err

    def test_a_file_the_exporter_drops_exits_2_with_its_reason(
            self, monkeypatch, tmp_path, capsys):
        conf_d = tmp_path / "components" / "threshold-exporter" / "config" / "conf.d"
        conf_d.mkdir(parents=True)
        (conf_d / "_defaults.yaml").write_text(
            "defaults:\n  mysql_connections: 80\n", encoding="utf-8")
        (conf_d / "db-a.yaml").write_text(
            "tenants:\n  db-a:\n    mysql_connections: 5\n    mysql_connections: 6\n",
            encoding="utf-8")
        mod = _load_module()
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(sys, "argv", ["generate_platform_data.py", "--dry-run"])
        with pytest.raises(SystemExit) as excinfo:
            mod.main()
        captured = capsys.readouterr()
        assert captured.out == "", "nothing may be printed as the platform data"
        # #3206: the shared conf.d refusal, the file named with Go's reason.
        assert_refused(excinfo.value.code, captured.err, ["db-a.yaml"])
        assert "(duplicate_key: " in captured.err, captured.err


class TestIntentionalAbsenceStillFallsBack:
    """刻意缺席 → ({}, {})，不得因為 fail-loud 而誤傷。"""

    def test_missing_conf_d_falls_back(self, tmp_path, monkeypatch):
        mod = _load_module()
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)  # 沒有 conf.d
        assert mod._load_tenant_metadata() == ({}, {})

    def test_missing_generator_script_falls_back(self, tmp_path, monkeypatch):
        mod = _load_module()
        monkeypatch.setattr(mod, "SCRIPT_DIR", tmp_path)  # 沒有 generator
        assert mod._load_tenant_metadata() == ({}, {})

    def test_generator_without_build_fn_falls_back(self, tmp_path, monkeypatch):
        mod = _load_module()
        stub = tmp_path / "generate_tenant_metadata.py"
        stub.write_text("# no build_tenant_metadata here\n", encoding="utf-8")
        monkeypatch.setattr(mod, "SCRIPT_DIR", tmp_path)
        assert mod._load_tenant_metadata() == ({}, {})


class TestHappyPath:
    def test_repo_conf_d_yields_tenant_metadata(self):
        mod = _load_module()
        _groups, meta = mod._load_tenant_metadata()
        assert meta, "真實 conf.d 應產出 tenant metadata"


class TestDeclaredKeys:
    """`declaredKeys` — 平台認得但不主張值的那一格，portal 側的資料源（#1321）。

    ⛔ 這裡刻意不重算成員，而是拿 `_registry_lib.is_flat_key` 當
    斷言來源——generator 用的是同一支判準。若哪天有人在 generator 裡另寫一套，
    集合相等就會斷。（#3924 起生成器與出貨清單都不再列這些鍵；這一格只剩 portal
    在讀，連同 tier 欄位一起留給 #4195。）
    """

    @staticmethod
    def _derived() -> dict:
        ops = str(_REPO_ROOT / "scripts" / "tools" / "ops")
        if ops not in sys.path:
            sys.path.insert(0, ops)
        import scaffold_tenant  # noqa: PLC0415
        from _registry_lib import is_flat_key  # noqa: PLC0415
        from _rule_packs_generated import BUILTIN_DEFAULT_KEYS  # noqa: PLC0415

        out = {}
        for pack, spec in scaffold_tenant.RULE_PACKS.items():
            keys = [k for k in spec.get("thresholds") or {}
                    if is_flat_key(k) and k not in BUILTIN_DEFAULT_KEYS]
            if keys:
                out[pack] = set(keys)
        return out

    def test_members_equal_the_shipped_derivation_per_pack(self):
        mod = _load_module()
        packs = mod.load_scaffold_rule_packs()
        got = {p: {r["key"] for r in rows}
               for p, rows in mod.build_declared_keys(packs).items()}
        assert got == self._derived()

    def test_is_non_vacuous(self):
        # 沒有這條，上面那條在「兩邊都空」時會真空通過。
        assert self._derived(), "推導端不該是空的——registry 有 9 個平鍵"

    def test_defaults_and_declared_split_the_flat_keys_by_arming(self):
        """#4195: `rulePacks[*].defaults` is exactly the keys with a platform
        value (`arming: default`, BUILTIN_DEFAULT_KEYS) and `declaredKeys`
        every other flat registry key — disjoint, and together the whole flat
        set, so no key is lost or shown twice."""
        ops = str(_REPO_ROOT / "scripts" / "tools" / "ops")
        if ops not in sys.path:
            sys.path.insert(0, ops)
        from _registry_lib import is_flat_key  # noqa: PLC0415
        from _rule_packs_generated import BUILTIN_DEFAULT_KEYS  # noqa: PLC0415
        mod = _load_module()
        data = mod.build_platform_data()
        defaults = {k for p in data["rulePacks"].values() for k in p.get("defaults") or {}}
        declared = {r["key"] for rows in data["declaredKeys"].values() for r in rows}
        flat = {k for p in mod.load_scaffold_rule_packs().values()
                for k in p.get("thresholds") or {} if is_flat_key(k)}
        assert defaults == set(BUILTIN_DEFAULT_KEYS)
        assert not defaults & declared
        assert defaults | declared == flat

    def test_key_tiers_are_the_registrys(self):
        """#5196: every `_critical` registry key is its base's `critical`, with
        its reference number, and `dimensions` is exactly what the registry
        declares; no key without either is listed."""
        ops = str(_REPO_ROOT / "scripts" / "tools" / "ops")
        if ops not in sys.path:
            sys.path.insert(0, ops)
        from _registry_lib import committed_registry_doc  # noqa: PLC0415
        keys = committed_registry_doc()["keys"]
        tiers = _load_module().build_key_tiers(keys)
        assert {b: t["critical"] for b, t in tiers.items() if "critical" in t} == {
            k[: -len("_critical")]: {"key": k, "value": e["value"]}
            for k, e in keys.items() if k.endswith("_critical")}
        assert {b: t["dimensions"] for b, t in tiers.items() if "dimensions" in t} == {
            k: e["dimensions"] for k, e in keys.items() if e.get("dimensions")}
        assert all(tiers.values())
        # The editor tells a critical value from its warning by "higher": a
        # pair the other way round needs a direction in the data first.
        assert [k for k, e in keys.items()
                if "critical_of" in e and e["value"] <= keys[e["critical_of"]]["value"]] == []

    def test_never_emits_a_critical_spelling(self):
        # `<base>_critical` 走 resolveCriticalRows 讀 defaults[base]，不屬這一格；
        # 列進來等於在 portal 上廣告一條死路（#1311）。
        mod = _load_module()
        rows = mod.build_declared_keys(mod.load_scaffold_rule_packs())
        emitted = [r["key"] for v in rows.values() for r in v]
        assert [k for k in emitted if k.endswith("_critical")] == []

    def test_row_shape_carries_reference_meta(self):
        # `valueCounterexample` (#1176) is SPARSE — present only for keys whose
        # shipped number has a measured counter-example, absent otherwise, so
        # "no field" reads as "nothing measured" and never as "validated".
        # Required core stays closed: an unexpected field here would reach the
        # portal's hand-written fallback with nothing comparing the two.
        required = {"key", "value", "unit", "desc"}
        optional = {"valueCounterexample", "metricClass"}
        mod = _load_module()
        rows = mod.build_declared_keys(mod.load_scaffold_rule_packs())
        seen_optional = 0
        for pack_rows in rows.values():
            for row in pack_rows:
                assert required <= set(row), row
                assert set(row) <= required | optional, row
                seen_optional += "valueCounterexample" in row
        assert seen_optional, (
            "no declared row carries valueCounterexample — a tenant fills these "
            "keys in itself, so a bare reference number there is the most "
            "likely to be copied (#1320 D1)")

    def test_lands_at_the_top_level_not_under_rulepacks(self):
        # 放進 rulePacks[*] 會被 rule-packs.js 那份手寫 fallback 的 per-pack
        # deep-equal gate 拉著要求手抄一份——正是這條線在消滅的東西。
        mod = _load_module()
        data = mod.build_platform_data()
        assert "declaredKeys" in data
        for pack in data["rulePacks"].values():
            assert "declaredKeys" not in pack


class TestThePortalOfflineFallbackIsGenerated:
    """#1226 §2 — the portal's offline Rule Pack catalog is a projection now.

    ⛔ What these cells protect is not the file's content but the CLAIM that
    nothing has to be hand-copied any more. The defect they stand in for: #1215
    added `mysql_replication_lag` to the MariaDB defaults, the hand-typed mirror
    in `rule-packs.js` never got it, and the Vitest gate that compares the two was
    path-gated on `tools/portal/**` then — a change that touched no portal file
    never ran it. So the projection is checked here as well, and by `--check` in
    the unconditional `platform-data-check` hook.
    """

    _FALLBACK_REL = (
        "tools/portal/src/interactive/tools/_common/data/rule-packs-fallback.json"
    )
    _DRIFT_GATE_REL = "tools/portal/tests/rule-packs-fallback-drift.test.ts"

    def test_the_fallback_on_disk_is_what_the_generator_would_write(self):
        """Byte equality, so a hand edit cannot survive anywhere."""
        import json

        mod = _load_module()
        expected = json.dumps(
            mod.build_fallback(mod.build_platform_data()),
            indent=2, ensure_ascii=False) + "\n"
        on_disk = (_REPO_ROOT / self._FALLBACK_REL).read_text(encoding="utf-8")
        assert on_disk == expected, (
            f"{self._FALLBACK_REL} is not what the generator produces — run "
            f"`make platform-data`. ⛔ Do NOT edit that file: it is the portal's "
            f"offline catalog and its whole point is that it cannot disagree "
            f"with docs/assets/platform-data.json."
        )

    def test_the_projection_matches_the_field_list_the_portal_gate_compares(self):
        """⛔ The two ends of the same contract, held to each other.

        `_FALLBACK_FIELDS` here decides what the generated file CARRIES;
        `carried()` in the portal's drift gate decides what that gate COMPARES. A
        field added on one side only is invisible in both directions: a new
        carried field nothing compares is ungated, and a compared field nothing
        carries fails on every pack. Reading the gate's own source is what makes
        this a comparison rather than a second transcription of the list.
        """
        import re

        gate_src = (_REPO_ROOT / self._DRIFT_GATE_REL).read_text(encoding="utf-8")
        body = gate_src[gate_src.index("function carried(pack: any)"):]
        body = body[:body.index("\n}")]
        # `label: pack.label,` / `required: pack.required ?? false,`
        compared = set(re.findall(r"^\s{4}(\w+):\s*pack\.", body, re.MULTILINE))
        assert compared, (
            f"read no compared fields out of {self._DRIFT_GATE_REL} — the "
            f"`carried()` projection moved or was renamed. Re-point this test at "
            f"it; do not delete the comparison."
        )
        mod = _load_module()
        carried_here = {name for name, _default in mod._FALLBACK_FIELDS}
        assert carried_here == compared, (
            f"the generated fallback carries {sorted(carried_here)} while the "
            f"portal drift gate compares {sorted(compared)}. The difference is "
            f"either a field nothing checks or a check with nothing behind it:\n"
            f"  only generated: {sorted(carried_here - compared)}\n"
            f"  only compared:  {sorted(compared - carried_here)}"
        )

    def test_pack_and_default_key_ORDER_survives_the_projection(self):
        """Order is user-visible, so it is part of the contract.

        `getAllMetricKeys` iterates `Object.entries(pack.defaults)` and the portal
        renders packs in `packOrder`, so a projection that sorted either would
        reorder autocomplete lists with nothing red to say so.
        """
        mod = _load_module()
        data = mod.build_platform_data()
        fallback = mod.build_fallback(data)

        assert fallback["packOrder"] == data["packOrder"]
        assert list(fallback["rulePacks"]) == data["packOrder"]
        for pack_id in data["packOrder"]:
            source_defaults = data["rulePacks"][pack_id].get("defaults") or {}
            assert (list(fallback["rulePacks"][pack_id]["defaults"])
                    == list(source_defaults)), pack_id
        # …and a pack with several defaults really exists, or the loop above is
        # satisfied by sixteen single-key maps.
        assert max(len(p["defaults"]) for p in fallback["rulePacks"].values()) >= 3

    def test_check_reds_on_a_hand_edited_fallback(self, tmp_path, monkeypatch,
                                                  capsys):
        """The must-fire control for the hook that guards this file.

        ⛔ Driven through `main()` with `--check`, not by calling the comparison
        directly: what protects the file in CI is that entry point, and a test of
        an inner helper would stay green if the `--check` branch stopped reading
        the fallback at all.
        """
        import json

        mod = _load_module()
        dirty = tmp_path / "rule-packs-fallback.json"
        good = mod.build_fallback(mod.build_platform_data())
        first_pack = good["packOrder"][0]
        good["rulePacks"][first_pack]["label"] = "Hand Edited"
        dirty.write_text(json.dumps(good, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
        monkeypatch.setattr(mod, "FALLBACK_PATH", dirty)
        monkeypatch.setattr(sys, "argv",
                            ["generate_platform_data.py", "--check"])

        with pytest.raises(SystemExit) as ei:
            mod.main()
        assert ei.value.code != 0
        out = capsys.readouterr().out
        assert "rule-packs-fallback.json" in out
        assert "make platform-data" in out

    def test_check_reads_a_nan_hand_edit_as_outdated_not_a_crash(self, tmp_path,
                                                                 monkeypatch, capsys):
        """#3216: `json.loads` reads NaN, the one encoder refuses it; the
        existing file is then outdated (rc 1), as before the encoder — not a
        crash (rc 2)."""
        import json

        mod = _load_module()
        class _Shown(type(tmp_path)):  # the message names it relative to the repo
            def relative_to(self, *_a, **_k):
                return Path(self.name)

        dirty = _Shown(tmp_path / "platform-data.json")
        doc = mod.build_platform_data()
        dirty.write_text(json.dumps({**doc, "x_hand_edit": float("nan")}), encoding="utf-8")
        monkeypatch.setattr(mod, "OUTPUT_PATH", dirty)
        monkeypatch.setattr(sys, "argv", ["generate_platform_data.py", "--check"])
        with pytest.raises(SystemExit) as ei:
            mod.main()
        assert ei.value.code == 1
        assert "is outdated" in capsys.readouterr().out

    def test_the_hook_that_runs_check_actually_watches_both_files(self):
        """⛔ Found by mutation, not by design.

        Deleting the fallback path from `platform-data-check`'s `files:` regex
        left every other cell in this class green: they call the tool, and the
        tool still compares both files. What that regex decides is whether a
        LOCAL `pre-commit` run — which only sees staged paths — reaches the hook
        at all when the fallback is the only thing edited by hand, which is
        precisely the #1226 shape.

        ⚠️ Bounded honestly: CI's Lint job runs this hook with `--all-files` and
        has no `if:`/`needs:`, so the regex is not the last line of defence. What
        it buys is the local red, at commit time, instead of a CI round trip.
        """
        import re

        config = load_precommit(_REPO_ROOT / ".pre-commit-config.yaml")
        hooks = [h for repo in config["repos"] for h in repo.get("hooks", [])
                 if h.get("id") == "platform-data-check"]
        assert len(hooks) == 1, "platform-data-check is not declared exactly once"
        pattern = re.compile(hooks[0]["files"])
        # ⛔ The GENERATOR is in the list too (#1948 review). A commit that
        # changes only `generate_platform_data.py` — a new carried field, a
        # different projection — stages no other watched path, so the local
        # pre-commit run skipped the very check that would have caught the
        # output going stale. CI's `--all-files` run covers it; this is the
        # local red, at commit time.
        # #2115 0-B/B4: the embedded tenants are the exporter's answer for
        # conf.d, read by generate_tenant_metadata through _lib_tenant_values;
        # changing how Go resolves the tree changes that answer too.
        for rel in ("docs/assets/platform-data.json", self._FALLBACK_REL,
                    "scripts/tools/dx/generate_platform_data.py",
                    "scripts/tools/dx/generate_tenant_metadata.py",
                    "scripts/tools/_lib_tenant_values.py",
                    "scripts/tools/ops/guard_dispatch.py",
                    "components/threshold-exporter/app/pkg/config/resolve.go",
                    "components/threshold-exporter/app/cmd/da-guard/served_values.go",
                    "components/threshold-exporter/app/internal/scrape/collector.go",
                    "components/threshold-exporter/config/conf.d/db-a.yaml"):
            assert pattern.match(rel), (
                f"the platform-data-check hook does not watch {rel}, so editing "
                f"it alone stages no file the hook reacts to and the local "
                f"pre-commit run passes over the change"
            )
        # #2115 0-B/B4: the hook gets its da-guard from the wrapper — $DA_GUARD_BINARY
        # or a fresh `make da-guard-build` — and from nowhere else.
        assert hooks[0]["entry"].startswith("bash scripts/ops/with_da_binaries.sh "), hooks[0]["entry"]

    def test_check_passes_on_the_real_pair(self, monkeypatch, capsys):
        """The must-not-fire control: `--check` is not simply always red.

        Without this cell, a `--check` that exited non-zero unconditionally would
        satisfy the one above while making `make platform-data` impossible to
        land.
        """
        mod = _load_module()
        monkeypatch.setattr(sys, "argv",
                            ["generate_platform_data.py", "--check"])
        mod.main()  # returns instead of raising SystemExit
        out = capsys.readouterr().out
        assert "rule-packs-fallback.json is up to date" in out

    @pytest.mark.parametrize("argv, recorded, want", [
        (["--check"], "2019-12-31T00:00:00Z", "2019-12-31T00:00:00Z"),
        (["--check"], "not a time", None),
        ([], "2019-12-31T00:00:00Z", None),
    ])
    def test_check_builds_at_the_instant_the_file_recorded(
            self, tmp_path, monkeypatch, argv, recorded, want):
        """#2115 B4: the tenants are the exporter's answer at a time, so
        `--check` re-evaluates at the file's `generated`, not now (a
        maintenance expiry in between must not turn the gate red). A write
        evaluates at now; an unreadable `generated` falls back to now."""
        mod = _load_module()
        existing = tmp_path / "platform-data.json"
        existing.write_text('{"generated": "%s"}' % recorded, encoding="utf-8")
        monkeypatch.setattr(mod, "OUTPUT_PATH", existing)
        seen = []

        def spy(at=None):
            seen.append(at)
            raise RuntimeError("stop")
        monkeypatch.setattr(mod, "build_platform_data", spy)
        monkeypatch.setattr(sys, "argv", ["generate_platform_data.py", *argv])
        with pytest.raises(RuntimeError, match="stop"):
            mod.main()
        assert seen == [want]

    def test_the_instant_reaches_the_tenant_metadata_build(self, tmp_path, monkeypatch):
        """`at` is passed all the way down: build_platform_data → the loader →
        generate_tenant_metadata.build_tenant_metadata. Dropping it at either
        hop records one instant and evaluates the tenants at another."""
        mod = _load_module()
        record = tmp_path / "at.txt"
        stub = tmp_path / "generate_tenant_metadata.py"
        stub.write_text(
            "from pathlib import Path\n"
            "def build_tenant_metadata(config_dir, at=None):\n"
            f"    Path({str(record)!r}).write_text(repr(at), encoding='utf-8')\n"
            "    return {'tenant_groups': {}, 'tenant_metadata': {}}\n",
            encoding="utf-8")
        monkeypatch.setattr(mod, "SCRIPT_DIR", tmp_path)

        data = mod.build_platform_data(at="2019-12-31T00:00:00Z")
        assert data["generated"] == "2019-12-31T00:00:00Z"
        assert record.read_text(encoding="utf-8") == repr("2019-12-31T00:00:00Z")

    def test_a_packorder_that_disagrees_with_the_packs_is_refused(self):
        """`build_fallback`'s own fail-closed arms, run rather than described.

        ⛔ The projection iterates `packOrder`, so a `packOrder` naming a pack
        that does not exist would put a `None`-filled entry in the offline
        catalog, and one MISSING a pack would silently drop it from the offline
        path while every field check above still passed on what remained. Both
        are asserts in the builder; the coverage delta on the pull request that
        added them is what showed neither was ever executed.
        """
        mod = _load_module()
        data = mod.build_platform_data()
        good_order = list(data["packOrder"])

        ghost = {**data, "packOrder": good_order + ["no_such_pack"]}
        with pytest.raises(AssertionError, match="packOrder names packs"):
            mod.build_fallback(ghost)

        dropped = {**data, "packOrder": good_order[:-1]}
        with pytest.raises(AssertionError, match="disagree"):
            mod.build_fallback(dropped)

        # Must-not-fire control: the real pair is accepted.
        assert mod.build_fallback(data)["packOrder"] == good_order


class TestChartAppVersionIsHelmsReading:
    """#3206 (ADR-203 §12): Chart.yaml is read the way Helm reads it
    (da-crdecode), not with PyYAML."""

    def _chart(self, tmp_path, monkeypatch, app_version_line):
        mod = _load_module()
        chart = tmp_path / "helm" / "x"
        chart.mkdir(parents=True)
        (chart / "Chart.yaml").write_text(
            f"apiVersion: v2\nname: x\nversion: 0.1.0\n{app_version_line}\n",
            encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        return mod

    @pytest.mark.usefixtures("da_crdecode_env")
    def test_a_quoted_app_version_is_read(self, tmp_path, monkeypatch):
        mod = self._chart(tmp_path, monkeypatch, 'appVersion: "1.10"')
        assert mod._chart_app_version("x") == "1.10"

    @pytest.mark.usefixtures("da_crdecode_env")
    def test_an_app_version_helm_reads_as_a_number_is_refused(self, tmp_path, monkeypatch):
        """`appVersion: 1.10` is the number 1.1 to Helm; it used to be
        str()-ed into "1.1" and composed into an image tag nobody wrote."""
        mod = self._chart(tmp_path, monkeypatch, "appVersion: 1.10")
        with pytest.raises(mod.WizardImagesInconsistent, match="not a string"):
            mod._chart_app_version("x")

    @pytest.mark.parametrize("exc_name, rc", [("WizardImagesInconsistent", 1),
                                              ("WizardImagesUnreadable", 2)])
    def test_main_tells_a_finding_from_no_verdict(self, monkeypatch, capsys,
                                                  cli_argv, exc_name, rc):
        """Sources that disagree are the repo's finding (1); a source that could
        not be read is no verdict (2) — once both were `SystemExit(str)` (#3577)."""
        mod = _load_module()
        exc = getattr(mod, exc_name)

        def _boom():
            raise exc("ERROR: synthetic")
        monkeypatch.setattr(mod, "build_wizard_images", _boom)
        cli_argv("generate_platform_data", "--dry-run")
        with pytest.raises(SystemExit) as ei:
            mod.main()
        assert ei.value.code == rc
        assert "ERROR: synthetic" in capsys.readouterr().err

    def test_no_da_crdecode_is_refused_by_name(self, tmp_path, monkeypatch):
        mod = self._chart(tmp_path, monkeypatch, 'appVersion: "1.0.0"')
        monkeypatch.setenv("DA_CRDECODE_BINARY", str(tmp_path / "no-such-da-crdecode"))
        with pytest.raises(mod.WizardImagesUnreadable, match="the way Helm does"):
            mod._chart_app_version("x")


class TestWizardChartVersions:
    """#2947: the Deployment Wizard pins `helm upgrade --install --version` to
    each chart's own Chart.yaml `version`, carried by top-level `charts`."""

    _WIZARD = (_REPO_ROOT / "tools" / "portal" / "src" / "interactive" / "tools"
               / "deployment-wizard" / "utils" / "generators.js")

    def _chart(self, tmp_path, monkeypatch, version_line):
        mod = _load_module()
        chart = tmp_path / "helm" / "x"
        chart.mkdir(parents=True)
        (chart / "Chart.yaml").write_text(
            f"apiVersion: v2\nname: x\n{version_line}\nappVersion: \"1.0.0\"\n",
            encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        return mod

    @pytest.mark.usefixtures("da_crdecode_env")
    def test_each_chart_is_at_its_own_chart_yaml_version(self):
        mod = _load_module()
        charts = mod.build_wizard_charts()
        assert charts, "anti-vacuity: no wizard chart"
        for name, version in charts.items():
            want = yaml.safe_load(
                (_REPO_ROOT / "helm" / name / "Chart.yaml").read_text(encoding="utf-8"))["version"]
            assert version == want, name

    def test_the_charts_are_the_ones_the_wizard_emits_a_release_for(self):
        """A chart the wizard installs but this block lacks throws in the
        browser; one this block carries that the wizard never installs is a
        dead entry the mirror would still have to track."""
        import re
        emitted = set(re.findall(r"\brelease\('([a-z0-9-]+)'", self._WIZARD.read_text(encoding="utf-8")))
        assert emitted, "anti-vacuity: no release('<chart>', …) call found in the wizard"
        assert set(_load_module().WIZARD_CHARTS) == emitted

    @pytest.mark.usefixtures("da_crdecode_env")
    def test_the_release_derivation_reads_version_not_app_version(self, tmp_path, monkeypatch):
        mod = _load_module()
        chart = tmp_path / "helm" / "x"
        chart.mkdir(parents=True)
        (chart / "Chart.yaml").write_text(
            'apiVersion: v2\nname: x\nversion: "1.2.3"\nappVersion: "9.9.9"\n', encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "WIZARD_CHARTS", ("x",))
        assert mod.build_wizard_charts() == {"x": "1.2.3"}

    # ── An ordinary run carries the published pins; it does not follow the tree ──

    def _file(self, tmp_path, monkeypatch, charts):
        mod = _load_module()
        out = tmp_path / "platform-data.json"
        if charts is not None:
            out.write_text(charts if isinstance(charts, str) else
                           __import__("json").dumps({"charts": charts}), encoding="utf-8")
        monkeypatch.setattr(mod, "OUTPUT_PATH", out)
        return mod

    def test_the_real_file_names_the_wizard_charts_at_exact_versions(self):
        mod = _load_module()
        on_disk = yaml.safe_load(
            (_REPO_ROOT / "docs" / "assets" / "platform-data.json").read_text(encoding="utf-8"))
        assert on_disk["charts"] == mod.carried_wizard_charts()
        assert set(on_disk["charts"]) == set(mod.WIZARD_CHARTS)

    def test_an_ordinary_build_carries_the_block_and_never_reads_chart_yaml(
            self, tmp_path, monkeypatch):
        """The regression this guards: a tenant-api PR bumps Chart.yaml to a
        version no registry holds, `make platform-data` runs, and the wizard
        starts handing out `--version <unpublished>`."""
        mod = self._file(tmp_path, monkeypatch, {"threshold-exporter": "1.0.0", "tenant-api": "1.0.1"})

        def _boom():
            raise AssertionError("an ordinary run derived charts from Chart.yaml")
        monkeypatch.setattr(mod, "build_wizard_charts", _boom)
        monkeypatch.setattr(mod, "build_wizard_images", lambda: {})
        monkeypatch.setattr(mod, "_load_tenant_metadata", lambda at: ({}, {}))
        data = mod.build_platform_data(at="2026-01-01T00:00:00Z")
        assert data["charts"] == {"threshold-exporter": "1.0.0", "tenant-api": "1.0.1"}

    def test_a_release_build_takes_the_block_from_chart_yaml(self, tmp_path, monkeypatch):
        mod = self._file(tmp_path, monkeypatch, {"threshold-exporter": "1.0.0", "tenant-api": "1.0.1"})
        monkeypatch.setattr(mod, "build_wizard_charts", lambda: {"threshold-exporter": "3.0.0", "tenant-api": "3.0.0"})
        monkeypatch.setattr(mod, "build_wizard_images", lambda: {})
        monkeypatch.setattr(mod, "_load_tenant_metadata", lambda at: ({}, {}))
        data = mod.build_platform_data(at="2026-01-01T00:00:00Z", release_charts=True)
        assert data["charts"] == {"threshold-exporter": "3.0.0", "tenant-api": "3.0.0"}

    @pytest.mark.parametrize("charts, match", [
        (None, "does not exist"),
        ({"threshold-exporter": "1.0.0"}, "must name exactly"),
        ({"threshold-exporter": "1.0.0", "tenant-api": "1.0.1", "extra": "1.0.0"}, "must name exactly"),
        ({"threshold-exporter": "1.0.0", "tenant-api": "^1.0.1"}, "not one exact"),
        ({"threshold-exporter": "1.0.0", "tenant-api": 1.0}, "not one exact"),
        ("[]", "must name exactly"),
    ])
    def test_a_block_that_cannot_be_carried_is_a_finding(self, tmp_path, monkeypatch, charts, match):
        mod = self._file(tmp_path, monkeypatch, charts)
        with pytest.raises(mod.WizardImagesInconsistent, match=match):
            mod.carried_wizard_charts()

    def test_a_file_that_is_not_json_is_no_verdict(self, tmp_path, monkeypatch):
        mod = self._file(tmp_path, monkeypatch, "{not json")
        with pytest.raises(mod.WizardImagesUnreadable, match="cannot read"):
            mod.carried_wizard_charts()

    # ── pre-tag: a pin must be the tree's chart or a chart with a tag ──

    _TREE = {"threshold-exporter": "3.0.0", "tenant-api": "3.0.0"}

    def test_pins_equal_to_the_tree_pass_without_asking_git(self, monkeypatch):
        mod = _load_module()
        monkeypatch.setattr(mod, "_tag_exists", lambda tag: pytest.fail(f"asked git for {tag}"))
        assert mod.unpublishable_chart_pins(dict(self._TREE), self._TREE) == ([], [])

    def test_a_pin_behind_the_tree_with_a_tag_is_a_note_naming_the_line_tag(self, monkeypatch):
        mod = _load_module()
        asked = []
        monkeypatch.setattr(mod, "_tag_exists", lambda tag: asked.append(tag) or True)
        bad, notes = mod.unpublishable_chart_pins(
            {"threshold-exporter": "2.9.0", "tenant-api": "2.9.8"}, self._TREE)
        assert bad == [] and len(notes) == 2
        assert asked == ["exporter/v2.9.0", "tenant-api/v2.9.8"]

    @pytest.mark.parametrize("pin", ["2.9.25", None, "^2.9.0", 2.9])
    def test_a_pin_with_no_tag_that_is_not_the_tree_is_refused(self, monkeypatch, pin):
        mod = _load_module()
        monkeypatch.setattr(mod, "_tag_exists", lambda tag: False)
        bad, _notes = mod.unpublishable_chart_pins(
            {"threshold-exporter": "3.0.0", "tenant-api": pin}, self._TREE)
        assert len(bad) == 1 and bad[0].startswith("tenant-api:")

    def test_a_malformed_pin_is_refused_even_if_git_would_say_yes(self, monkeypatch):
        mod = _load_module()
        monkeypatch.setattr(mod, "_tag_exists", lambda tag: True)
        bad, _notes = mod.unpublishable_chart_pins(
            {"threshold-exporter": "3.0.0", "tenant-api": "^2.9.0"}, self._TREE)
        assert len(bad) == 1

    def test_tag_exists_reads_this_checkouts_tags(self, tmp_path, monkeypatch):
        import subprocess
        mod = _load_module()
        env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
               "PATH": __import__("os").environ["PATH"]}
        for cmd in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"],
                    ["tag", "tenant-api/v1.2.3"]):
            subprocess.run(["git", "-C", str(tmp_path), *cmd], check=True, env=env, timeout=60)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        assert mod._tag_exists("tenant-api/v1.2.3") is True
        assert mod._tag_exists("tenant-api/v1.2.4") is False
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path / "not-a-repo")
        assert mod._tag_exists("tenant-api/v1.2.3") is False

    @pytest.mark.usefixtures("da_crdecode_env")
    @pytest.mark.parametrize("pins, tags, rc", [
        ("tree", False, 0), ("behind", True, 0), ("behind", False, 1)])
    def test_check_release_charts_is_the_pre_tag_verdict(
            self, monkeypatch, capsys, cli_argv, pins, tags, rc):
        """End to end through main(): the real file, with its `charts` swapped."""
        import json
        mod = _load_module()
        real = json.loads(mod.OUTPUT_PATH.read_text(encoding="utf-8"))
        tree = mod.build_wizard_charts()
        real["charts"] = tree if pins == "tree" else {n: "0.0.1" for n in tree}
        text = json.dumps(real)
        orig = Path.read_text
        monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (
            text if self == mod.OUTPUT_PATH else orig(self, *a, **k)))
        monkeypatch.setattr(mod, "_tag_exists", lambda tag: tags)
        cli_argv("generate_platform_data", "--check", "--release-charts")
        if rc:
            with pytest.raises(SystemExit) as ei:
                mod.main()
            assert ei.value.code == rc
            assert "nothing publishes" in capsys.readouterr().out
        else:
            mod.main()
            out = capsys.readouterr().out
            assert "is up to date" in out
            assert ("NOTE: wizard chart pin" in out) == (pins == "behind")

    @pytest.mark.usefixtures("da_crdecode_env")
    @pytest.mark.parametrize("line, match", [
        ("version: 2.9", "not a string"),          # Helm reads the number 2.9
        ('version: "2.9"', "one exact X.Y.Z"),
        ('version: "v2.9.0"', "one exact X.Y.Z"),
        ('version: "^2.9.0"', "one exact X.Y.Z"),
        ('version: "2.9.0 "', "one exact X.Y.Z"),
        ("name2: y", "one exact X.Y.Z"),            # no version at all
    ])
    def test_a_version_helm_would_not_take_as_one_release_is_refused(
            self, tmp_path, monkeypatch, line, match):
        mod = self._chart(tmp_path, monkeypatch, line)
        with pytest.raises(mod.WizardImagesInconsistent, match=match):
            mod._chart_version("x")

    @pytest.mark.usefixtures("da_crdecode_env")
    @pytest.mark.parametrize("line, want", [
        ('version: "2.9.25"', "2.9.25"), ("version: 2.10.0-rc.1", "2.10.0-rc.1")])
    def test_an_exact_version_is_read(self, tmp_path, monkeypatch, line, want):
        mod = self._chart(tmp_path, monkeypatch, line)
        assert mod._chart_version("x") == want

    def test_a_chart_error_exits_through_mains_rc_mapping(self, monkeypatch, capsys, cli_argv):
        mod = _load_module()

        def _boom():
            raise mod.WizardImagesInconsistent("ERROR: synthetic chart")
        monkeypatch.setattr(mod, "carried_wizard_charts", _boom)
        cli_argv("generate_platform_data", "--dry-run")
        with pytest.raises(SystemExit) as ei:
            mod.main()
        assert ei.value.code == 1
        assert "ERROR: synthetic chart" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# #3981: both outputs are judged before either is written, through the entry
# ---------------------------------------------------------------------------
def _outputs_in(tmp_path, monkeypatch, mod):
    out, fallback = tmp_path / "platform-data.json", tmp_path / "data" / "fallback.json"
    out.write_bytes(mod.OUTPUT_PATH.read_bytes())
    monkeypatch.setattr(mod, "OUTPUT_PATH", out)
    monkeypatch.setattr(mod, "FALLBACK_PATH", fallback)
    return out, fallback


def test_a_refused_fallback_leaves_the_data_file_alone(tmp_path, monkeypatch, capsys, cli_argv):
    """The fallback's path is a directory: refused before the data file ahead
    of it is written — rc 2, one line — where the bare writes rewrote the
    data file and then ended in the crash handler (IsADirectoryError)."""
    mod = _load_module()
    out, fallback = _outputs_in(tmp_path, monkeypatch, mod)
    fallback.mkdir(parents=True)
    before = out.read_bytes()
    cli_argv("generate_platform_data")
    with pytest.raises(SystemExit) as exc:
        mod.main()
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert err.strip().splitlines() == [
        f"ERROR: cannot write {fallback}: not a regular file"
        " — internal output path, this is a bug or an unwritable workspace"], err
    assert out.read_bytes() == before


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_the_outputs_get_the_mode_a_checkout_would_give(tmp_path, monkeypatch, cli_argv):
    """Through `write_repo_artifact`: a new fallback is 0644 under `umask 077`
    (a bare write gave 0600 before the chmod), and an executable data file
    keeps 0755 (the forced chmod made it 0644)."""
    import os
    mod = _load_module()
    out, fallback = _outputs_in(tmp_path, monkeypatch, mod)
    out.chmod(0o755)
    cli_argv("generate_platform_data")
    old = os.umask(0o077)
    try:
        mod.main()
    finally:
        os.umask(old)
    assert fallback.stat().st_mode & 0o777 == 0o644
    assert out.stat().st_mode & 0o777 == 0o755


def test_check_on_a_data_file_that_is_a_fifo_is_rc2_not_a_hang(tmp_path, monkeypatch, capsys,
                                                                cli_argv):
    """`--check` read the data file with no guard: a FIFO blocked forever."""
    import os
    import signal
    if not hasattr(os, "mkfifo") or not hasattr(signal, "SIGALRM"):
        pytest.skip("no FIFO / SIGALRM on this platform")
    mod = _load_module()
    out, _fallback = _outputs_in(tmp_path, monkeypatch, mod)
    out.unlink()
    os.mkfifo(out)
    cli_argv("generate_platform_data", "--check")

    def hung(signum, frame):
        raise AssertionError("blocked on the FIFO")
    prev = signal.signal(signal.SIGALRM, hung)
    signal.alarm(60)
    try:
        with pytest.raises(SystemExit) as exc:
            mod.main()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert f"cannot read {out}: not a regular file" in err and len(err.strip().splitlines()) == 1, err


def test_check_on_a_fallback_that_is_not_utf8_is_rc2_one_line(tmp_path, monkeypatch, capsys,
                                                               cli_argv):
    """A UnicodeDecodeError is a ValueError: it ended in the crash handler."""
    mod = _load_module()
    _out, fallback = _outputs_in(tmp_path, monkeypatch, mod)
    fallback.parent.mkdir(parents=True)
    fallback.write_bytes(b"\xff")
    cli_argv("generate_platform_data", "--check")
    with pytest.raises(SystemExit) as exc:
        mod.main()
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert err.strip().splitlines() == [
        f"ERROR: cannot read {fallback}: not UTF-8 (invalid start byte)"
        " — internal path, this is a bug or an unreadable workspace"], err


@pytest.mark.parametrize("text", ["garbage", "[1]"])
def test_release_check_on_a_data_file_that_is_not_the_generators_is_outdated(
        text, tmp_path, monkeypatch, capsys, cli_argv):
    """`--check --release-charts` on text that is not JSON, or JSON that is
    not an object: rc 1 (a file the generator did not write), where it ended
    in the crash handler (JSONDecodeError / TypeError)."""
    mod = _load_module()
    out, _fallback = _outputs_in(tmp_path, monkeypatch, mod)
    out.write_text(text, encoding="utf-8")
    cli_argv("generate_platform_data", "--check", "--release-charts")
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 1, capsys.readouterr()


def test_a_read_error_on_an_artifact_is_the_read_direction_error(tmp_path, monkeypatch):
    """An OSError on the read (EACCES cannot be denied to root, so it is
    raised) is OutputWriteError(action="read"): rc 2 at `main`. A missing
    file stays FileNotFoundError for the callers that report it as such."""
    mod = _load_module()
    from _lib_output import OutputWriteError
    target = tmp_path / "platform-data.json"
    target.write_text("{}", encoding="utf-8")

    def denied(self, *a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(OutputWriteError) as exc:
        mod._read_artifact(target)
    assert exc.value.action == "read" and exc.value.path == str(target)


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
def test_a_data_file_that_is_a_fifo_is_rc2_not_a_hang_when_writing(argv, tmp_path, monkeypatch,
                                                                    capsys, cli_argv):
    """Writing and `--dry-run` read the data file for its `charts` block:
    a FIFO there blocked forever."""
    import os
    import signal
    if not hasattr(os, "mkfifo") or not hasattr(signal, "SIGALRM"):
        pytest.skip("no FIFO / SIGALRM on this platform")
    mod = _load_module()
    out, fallback = _outputs_in(tmp_path, monkeypatch, mod)
    out.unlink()
    os.mkfifo(out)
    cli_argv("generate_platform_data", *argv)

    def hung(signum, frame):
        raise AssertionError("blocked on the FIFO")
    prev = signal.signal(signal.SIGALRM, hung)
    signal.alarm(60)
    try:
        with pytest.raises(SystemExit) as exc:
            mod.main()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert f"cannot read {out}: not a regular file" in err and len(err.strip().splitlines()) == 1, err
    assert not fallback.exists()


def test_each_output_gets_its_own_content(tmp_path, monkeypatch, cli_argv):
    """The data file holds the build and the fallback is built from it — not
    one target's text written into the other."""
    import json
    mod = _load_module()
    out, fallback = _outputs_in(tmp_path, monkeypatch, mod)
    cli_argv("generate_platform_data")
    mod.main()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "totals" in data and "charts" in data
    assert fallback.read_text(encoding="utf-8") == mod.encode_json(mod.build_fallback(data)) + "\n"


class TestTheStampsDoNotMoveWithoutACause:
    """`generated` moved on every regeneration whatever else did, so two PRs
    that each regenerated the file collided on it. A write keeps what the
    file carries unless keeping it would be wrong; `--check` strips it.
    #4761: the per-tenant `last_config_commit` stamp is gone — it was HEAD at
    generation, a branch commit that a squash merge never lands on main."""

    OLD, NOW = "2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z"

    def _setup(self, tmp_path, monkeypatch, *, carried, answers):
        """`answers` maps an instant to the loader's (groups, tenants); the
        instants asked about are recorded in `asked`."""
        mod = _load_module()
        target = tmp_path / "platform-data.json"
        if carried is not None:
            target.write_text(carried if isinstance(carried, str)
                              else __import__("json").dumps(carried), encoding="utf-8")
        monkeypatch.setattr(mod, "OUTPUT_PATH", target)
        asked = []

        def loader(at=None):
            asked.append(at)
            groups, tenants = answers[at]
            return dict(groups), {k: dict(v) for k, v in tenants.items()}
        monkeypatch.setattr(mod, "_load_tenant_metadata", loader)
        return mod, asked

    @staticmethod
    def _t(count=3):
        return {"metric_count": count}

    def test_an_unchanged_answer_keeps_the_instant(self, tmp_path, monkeypatch):
        carried = {"generated": self.OLD, "tenant_metadata": {"a": self._t(), "b": self._t()}}
        answers = {self.NOW: ({}, {"a": self._t(), "b": self._t()}),
                   self.OLD: ({}, {"a": self._t(), "b": self._t()})}
        mod, asked = self._setup(tmp_path, monkeypatch, carried=carried, answers=answers)
        at, _groups, _tenants = mod._settle_tenants(self.NOW)
        assert at == self.OLD
        assert asked == [self.NOW, self.OLD]  # the answer at the old instant was actually read

    def test_an_expiry_in_between_moves_the_instant(self, tmp_path, monkeypatch):
        """The one thing that makes the answer depend on the instant."""
        carried = {"generated": self.OLD, "tenant_metadata": {"a": self._t(3)}}
        answers = {self.NOW: ({}, {"a": self._t(2)}),
                   self.OLD: ({}, {"a": self._t(3)})}
        mod, _ = self._setup(tmp_path, monkeypatch, carried=carried, answers=answers)
        assert mod._settle_tenants(self.NOW)[0] == self.NOW

    def test_a_carried_commit_stamp_is_not_carried_forward(self, tmp_path, monkeypatch):
        """#4761: a file written before the stamp was removed still carries
        it; settling must not copy it back into the tenants."""
        carried = {"generated": self.OLD,
                   "tenant_metadata": {"a": {**self._t(), "last_config_commit": "158f6da"}}}
        now = {"a": self._t()}
        mod, _ = self._setup(tmp_path, monkeypatch, carried=carried,
                             answers={self.NOW: ({}, now), self.OLD: ({}, now)})
        _at, _groups, tenants = mod._settle_tenants(self.NOW)
        assert tenants == {"a": self._t()}

    def test_a_changed_group_set_moves_the_instant(self, tmp_path, monkeypatch):
        carried = {"generated": self.OLD, "tenant_metadata": {}}
        mod, _ = self._setup(tmp_path, monkeypatch, carried=carried,
                             answers={self.NOW: ({"g": ["a"]}, {}), self.OLD: ({}, {})})
        assert mod._settle_tenants(self.NOW)[0] == self.NOW

    @pytest.mark.parametrize("carried", [
        None,                                              # no file yet
        "not json",
        "[]",
        {"tenant_metadata": {"a": {"metric_count": 3}}},   # no `generated`
        {"generated": "2100-01-01T00:00:00Z"},             # in the future
        {"generated": "garbage"},
    ])
    def test_a_file_that_carries_nothing_usable_writes_as_before(self, tmp_path, monkeypatch, carried):
        mod, asked = self._setup(tmp_path, monkeypatch, carried=carried,
                                 answers={self.NOW: ({}, {"a": self._t()})})
        at, _groups, tenants = mod._settle_tenants(self.NOW)
        assert at == self.NOW and asked == [self.NOW]
        assert tenants == {"a": self._t()}

    def test_a_write_settles_and_an_explicit_instant_does_not(self, monkeypatch):
        """`at=None` is a write: the instant comes out of `_settle_tenants`.
        An instant given (what `--check` passes) is used as it is and the
        carried file is not consulted."""
        mod = _load_module()
        calls = []
        monkeypatch.setattr(mod, "_settle_tenants",
                            lambda at: calls.append(at) or (self.OLD, {}, {}))
        monkeypatch.setattr(mod, "now_at", lambda: self.NOW)
        monkeypatch.setattr(mod, "carried_wizard_charts", lambda: {})
        monkeypatch.setattr(mod, "_load_tenant_metadata", lambda at=None: ({}, {}))
        assert mod.build_platform_data()["generated"] == self.OLD
        assert calls == [self.NOW]
        assert mod.build_platform_data(at="2019-12-31T00:00:00Z")["generated"] == "2019-12-31T00:00:00Z"
        assert calls == [self.NOW]  # not asked again


def test_covered_keys_drops_the_keys_the_registry_derives_a_critical_of_for():
    mod = _load_module()
    keys = {"a": {"pack": "p"}, "a_critical": {"pack": "p", "critical_of": "a"},
            "b_critical": {"pack": "p"}, "c": {"pack": "p"}, "d": {"pack": "q"}}
    assert mod.covered_keys("p", keys) == ["a", "b_critical", "c"]
    assert mod.covered_keys("r", keys) == []


def test_shipped_metrics_covered_are_threshold_keys_of_their_pack():
    """The portal matrix's "Metrics Covered" names only keys the registry
    gives that pack: a hand list here named retired keys (mariadb
    `connections`) and alerts no pack had (kafka `isr_shrink`)."""
    import json
    from _rule_packs_generated import THRESHOLD_PACKS
    data = json.loads(
        (_REPO_ROOT / "docs" / "assets" / "platform-data.json").read_text(encoding="utf-8"))
    for pack, entry in data["rulePacks"].items():
        keys = (THRESHOLD_PACKS.get(pack) or {}).get("thresholds") or {}
        stray = [m for m in entry.get("metrics", []) if m not in keys]
        assert not stray, (pack, stray)
