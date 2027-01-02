"""#4682：設定檔的鍵與值不收控制字元、換行與 U+2028／U+2029，schema 標 `x-multiline` 的欄位除外。

同一條規則有兩份實作：Go（pkg/config/control_chars.go，da-guard 與 tenant-api 用）與
Python（_lib_multiline.py，conf.d schema lint 用）。這裡把同一棵樹交給兩邊，
要求回報的（檔案、位置、字元）完全相同；允許多行的欄位都由 schema 標記推導。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import jsonschema
import pytest

import _lib_multiline as ml
import check_confd_schema as ccs
import validate_config as vc

_SCHEMAS = Path(__file__).resolve().parents[2] / "docs" / "schemas"
_NAMES = ("tenant-config.schema.json", "platform-defaults.schema.json", "routing-profiles.schema.json")


def _schemas():
    return {n: json.loads((_SCHEMAS / n).read_text(encoding="utf-8")) for n in _NAMES}


def _write(root, files):
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return str(root)


_LINE = re.compile(r"(?:ERROR: )?(?P<file>[^:]+): (?P<path>.+): (?P<what>its value|the key itself) "
                   r"holds (?P<char>U\+[0-9A-F]{4}) ")


def _facts(lines):
    return sorted(m.groups() for m in map(_LINE.match, lines) if m)


def _go(tree, da_guard_binary):
    out = subprocess.run([da_guard_binary, "--config-dir", tree, "--format", "json"],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    findings = json.loads(out.stdout)["report"]["findings"] or []
    hits = [f for f in findings if f["kind"] == "control_character"]
    assert all(f["severity"] == "error" for f in hits)
    return _facts(f["message"] for f in hits)


def _python(tree):
    s = _schemas()
    _n, violations, _s = ccs.validate_dir(tree, s[_NAMES[0]], jsonschema, s[_NAMES[1]], s[_NAMES[2]])
    return _facts(violations)


def _doc_at(path, scalar):
    """一份在 *path*（`multiline_paths` 的一條）放 *scalar* 的文件，flow 寫法。"""
    out = scalar
    for part in reversed(path):
        if part == ml.ITEM:
            out = f"[{out}]"
        else:
            out = "{" + ("tx" if part == ml.ANY_KEY else part) + f": {out}}}"
    return out + "\n"


def _file_for(path):
    return {"tenants": "tx.yaml", "routing_profiles": "_routing_profiles.yaml"}.get(path[0], "_defaults.yaml")


def test_every_marked_field_takes_lines_and_refuses_esc_in_both(tmp_path, da_guard_binary):
    """每一個標記的欄位逐一測：換行兩邊都收，ESC 兩邊都拒收。"""
    paths = ml.multiline_paths(_schemas())
    assert len(paths) > 50
    roots = {"tenants", "routing_profiles", "_routing_defaults", "_routing_enforced"}
    assert {p[0] for p in paths} == roots
    for i, path in enumerate(paths):
        # 根目錄的平台檔也收 `tenants:`，所以全部放在同一棵樹的根目錄、各自一個檔。
        name = "_routing_profiles.yaml" if path[0] == "routing_profiles" else "_x.yaml"
        for scalar, refused in (('"a\\nb\\r\\u2028\\tc\\n"', False), ('"a\\eb"', True)):
            hits = ml.find_control_chars(_nodes(_doc_at(path, scalar)), paths)
            assert bool(hits) is refused, (path, name, i)
    # Go 端用同一份清單（multiline_fields_gen.go）；每個檔各放一種根，一次問完。
    by_file = {}
    for path in paths:
        by_file.setdefault(_file_for(path), []).append(path)
    ok = {f: "" for f in by_file}
    for f, group in by_file.items():
        for path in {p[0]: p for p in group}.values():
            ok[f] += _doc_at(path, '"a\\nb"').strip()[1:-1] + "\n"
    assert _go(_write(tmp_path / "ok", ok), da_guard_binary) == []
    bad = {f: body.replace("\\n", "\\e") for f, body in ok.items()}
    tree = _write(tmp_path / "bad", bad)
    got = _go(tree, da_guard_binary)
    assert {c for *_x, c in got} == {"U+001B"} and len(got) == len({p[0] for p in paths})
    assert got == _python(tree)


def _nodes(text):
    """parse-tree 節點形狀的最小替身（flow 文件用 PyYAML 讀）。"""
    import yaml

    def conv(v):
        if isinstance(v, dict):
            return {k: conv(c) for k, c in v.items()}
        if isinstance(v, list):
            return [conv(c) for c in v]
        return {"text": v, "tag": "!!str"}
    return conv(yaml.safe_load(text))


_TREE = {
    "_defaults.yaml": 'defaults:\n  cpu: "80\\n"\n_routing_defaults:\n  receiver:\n'
                      '    type: slack\n    api_url: https://h.example.com/x\n    channel: "#a\\u2029"\n'
                      '    text: |\n      a\n      b\n',
    "_domain_policy.yaml": 'domain_policies:\n  fin:\n    description: |\n      two\n      lines\n',
    "_platform.yaml": 'tenants:\n  tx:\n    "k\\x07": "1"\n',
    "_routing_profiles.yaml": 'routing_profiles:\n  p:\n    group_by: ["a\\tb"]\n'
                              # 名稱就叫 `[]` 的 profile 仍是一個鍵，不是清單項
                              '  "[]":\n    receiver: {type: slack, text: "a\\nb"}\n',
    "team/_defaults.yaml": 'defaults:\n  "mem\\u0085": 1\n',
    "team/_notes.yaml": 'a: "x\\n"\n',
    "team/tx.yaml": 'tenants:\n  tx:\n    cpu: "70\\n"\n    _metadata:\n      owner: |\n        ops\n'
                    '      env: &e "a\\x7fb"\n      domain: *e\n      tier: *e\n    _custom_alerts:\n    - {name: "a\\nb"}\n'
                    '    "\\u2028z": "1"\n',
}


def test_go_and_python_report_the_same_places(tmp_path, da_guard_binary):
    tree = _write(tmp_path, _TREE)
    got = _go(tree, da_guard_binary)
    assert got == _python(tree)
    assert ("team/tx.yaml", "tenants.tx._metadata.domain", "its value", "U+007F") in got
    assert ("team/tx.yaml", "tenants.tx.\\u2028z", "the key itself", "U+2028") in got
    assert {f for f, *_x in got} == set(_TREE) - {"_domain_policy.yaml", "team/_notes.yaml"}


def test_validate_config_reports_it_once(tmp_path):
    """guard_errors 列報，json_schema 列不再報同一件事。"""
    tree = _write(tmp_path, {"_defaults.yaml": "defaults:\n  cpu: 80\n",
                             "tx.yaml": 'tenants:\n  tx:\n    _metadata: {owner: "a\\nb"}\n'})
    guard = vc.check_guard_errors(tree)
    assert guard["status"] == vc.FAIL and any("control_character" in ln for ln in guard["details"]), guard
    assert vc.check_json_schema(tree)["status"] == vc.PASS


@pytest.mark.parametrize("breakage, says", [
    (lambda d: d["emailReceiver"]["properties"]["html"].update({ml.MARK: False}), "must be true"),
    (lambda d: d.update(orphan={"properties": {"x": {ml.MARK: True}}}), "no conf.d document path reaches"),
    (lambda d: d["slackReceiver"]["properties"]["text"].pop(ml.MARK), "not in another"),
])
def test_a_mark_that_cannot_take_effect_is_refused(breakage, says):
    s = _schemas()
    breakage(s[_NAMES[0]]["definitions"])
    with pytest.raises(ml.MultilineMarkError, match=says):
        ml.multiline_paths(s)
