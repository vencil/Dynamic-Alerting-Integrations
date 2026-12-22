#!/usr/bin/env python3
"""generate_alert_coverage.py — 告警覆蓋率基準與監控範圍的文件表格產生器

把 docs/assets/alert-coverage.yaml（失效模式 → 告警）與
_lib_delegated_metrics.DELEGATED_FAMILIES（委派給 kube-prometheus 的範圍）產生成
docs/design/alert-coverage.{md,en.md} 的表格（sentinel 就地注入）。

產生前先驗資料：告警名稱要存在、pack 的每條 warning／critical 告警都要有去處、
每個失效模式恰好是 alerts／planned／deferred 其中之一。資料不成立是 rc 2；分數高低
不影響 rc。

用法:
  python3 scripts/tools/dx/generate_alert_coverage.py             # 印出中文版表格
  python3 scripts/tools/dx/generate_alert_coverage.py --check     # 過期就 exit 1
  python3 scripts/tools/dx/generate_alert_coverage.py --generate  # 就地寫入兩份文件
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
import _lib_consumer_read  # noqa: E402  (rule files as Prometheus reads them)
import _lib_delegated_metrics  # noqa: E402  (what is delegated)
import _lib_pack_catalog  # noqa: E402  (each pack's label and order)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_output import (  # noqa: E402
    check_repo_artifact, exit_on_output_write_error, write_repo_artifacts)
from _lib_yaml_strict import strict_safe_load  # noqa: E402

REPO_ROOT = Path(_THIS_DIR).parents[2]
DATA = REPO_ROOT / "docs" / "assets" / "alert-coverage.yaml"
DOCS = {"zh": REPO_ROOT / "docs" / "design" / "alert-coverage.md",
        "en": REPO_ROOT / "docs" / "design" / "alert-coverage.en.md"}

#: Packs whose alerts may cover another pack's mode: the liveness pack asks
#: "is this tenant's exporter answering" for every technology.
SHARED_PACKS = ("liveness",)
#: The packs that watch the platform itself, not a technology a tenant runs.
NOT_A_TECHNOLOGY = SHARED_PACKS + ("operational", "platform")
#: The generated notice that a threshold is unset: no failure mode.
_NOTICE_SUFFIX = "ThresholdNotConfigured"
_STATES = ("alerts", "planned", "deferred")


def shipped_alerts() -> "dict[str, dict[str, str]]":
    """pack -> {alert: severity}, off the rule files as Prometheus loads them."""
    packs = _lib_pack_catalog.load_pack_catalog()["packs"]
    source = _lib_consumer_read.RULE_PACKS
    on_disk = {source.member(f): f for f in source.files_under(REPO_ROOT)}
    files = [on_disk.get(p, REPO_ROOT / source.directory / source.file_name(p)) for p in packs]
    return {pack: {r["alert"]: str((r.get("labels") or {}).get("severity"))
                   for g in rule_file.groups for r in g.get("rules") or [] if "alert" in r}
            for pack, rule_file in zip(packs, _lib_consumer_read.prometheus_rule_files(files))}


def _bilingual(value: object) -> bool:
    return (isinstance(value, dict) and set(value) == {"zh", "en"}
            and all(isinstance(v, str) and v.strip() for v in value.values()))


def problems(data: dict, alerts: "dict[str, dict[str, str]]") -> "list[str]":
    """Everything wrong with *data* against the shipped *alerts*."""
    out: "list[str]" = []
    classes, packs = data["classes"], data["packs"]
    missing = [p for p in alerts if p not in packs and p not in NOT_A_TECHNOLOGY]
    if missing:
        out.append(f"沒有這些 pack 的失效模式：{missing}")
    for pack, entry in packs.items():
        own = alerts.get(pack)
        if (own is None) == ("label" not in entry):
            out.append(f"{pack}: label 只寫在（而且必寫在）還沒有規則包的技術上")
        own = own or {}
        usable = dict(own)
        for shared in SHARED_PACKS:
            usable.update(alerts.get(shared, {}))
        seen: "set[str]" = set()
        covering: "set[str]" = set()
        for mode in entry["modes"]:
            where = f"{pack}/{mode.get('id')}"
            if mode.get("id") in seen:
                out.append(f"{where}: id 重複")
            seen.add(mode.get("id"))
            if mode.get("class") not in classes:
                out.append(f"{where}: 沒有 class {mode.get('class')!r}")
            if not _bilingual({k: mode.get(k) for k in ("zh", "en")}):
                out.append(f"{where}: 缺 zh 或 en")
            states = [s for s in _STATES if mode.get(s)]
            if len(states) != 1:
                out.append(f"{where}: 要恰好寫 {'／'.join(_STATES)} 其中之一，現在是 {states}")
            if mode.get("deferred") and not _bilingual(mode["deferred"]):
                out.append(f"{where}: deferred 要寫 zh 與 en 的理由")
            if not isinstance(mode.get("alerts", []), list):
                out.append(f"{where}: alerts 要是清單")
                mode = {**mode, "alerts": []}
            covering.update(mode.get("alerts") or [])
        extra = entry.get("extra", [])
        if not isinstance(extra, list):
            out.append(f"{pack}: extra 要是清單")
            extra = []
        both = covering & set(extra)
        if both:
            out.append(f"{pack}: 同時寫在 alerts 與 extra：{sorted(both)}")
        named = covering | set(extra)
        for name in sorted(named - set(usable)):
            out.append(f"{pack}: 沒有告警 {name}（改名或移除了？）")
        for name, severity in own.items():
            twin = name.removesuffix("Critical")
            if (severity not in ("warning", "critical") or name.endswith(_NOTICE_SUFFIX)
                    or name in named or (twin != name and twin in named and twin in own)):
                continue
            out.append(f"{pack}: 告警 {name} 沒有寫進任何失效模式的 alerts，也不在 extra")
    return out


def score(data: dict) -> "dict[str, tuple[int, int]]":
    """class -> (covered modes, all modes)."""
    out = {c: (0, 0) for c in data["classes"]}
    for entry in data["packs"].values():
        for mode in entry["modes"]:
            hit, total = out[mode["class"]]
            out[mode["class"]] = (hit + bool(mode.get("alerts")), total + 1)
    return out


def weighted(data: dict) -> float:
    """The overall percentage: every mode counted with its class's weight."""
    by_class = score(data)
    weight = {c: spec["weight"] for c, spec in data["classes"].items()}
    return (100 * sum(weight[c] * hit for c, (hit, _t) in by_class.items())
            / sum(weight[c] * total for c, (_h, total) in by_class.items()))


def _percent(value: float) -> str:
    """Rounded DOWN, so 94.6 never prints as the 95 it does not reach."""
    return f"{int(value)}%"


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def render_scope(lang: str) -> str:
    """What is delegated: one row per group, then the metrics read anyway."""
    i = 0 if lang == "zh" else 1
    ms = _lib_delegated_metrics
    head = (("| 範圍 | 指標前綴 |", "| Scope | Metric prefixes |"),
            ("| 仍會讀的指標 | 用途 |", "| Metric still read | What for |"))
    carved = ("（`{}*` 除外）", " (except `{}*`)")[i]
    lines = [head[0][i], "|---|---|"]
    for group, text in ms.DELEGATED_GROUPS.items():
        prefixes = ", ".join(
            f"`{p}*`" + "".join(carved.format(e) for e, own in ms.DELEGATED_FAMILIES.items()
                                if own is None and e.startswith(p))
            for p, g in ms.DELEGATED_FAMILIES.items() if g == group)
        lines.append(f"| {text[i]} | {prefixes} |")
    lines += ["", head[1][i], "|---|---|"]
    lines += [f"| `{m}` | {why[i]} |" for m, why in ms.DELEGATED_READS.items()]
    return "\n".join(lines) + "\n"


def render_score(data: dict, lang: str) -> str:
    zh = lang == "zh"
    lines = ["| 失效類型 | 涵義 | 權重 | 已涵蓋 | 覆蓋率 | 目標 |" if zh else
             "| Failure class | Meaning | Weight | Covered | Coverage | Target |",
             "|---|---|---|---|---|---|"]
    for name, (hit, total) in score(data).items():
        spec = data["classes"][name]
        target = f"{spec['target']}%" if "target" in spec else "—"
        lines.append(f"| {spec[lang]} | {spec['desc_' + lang]} | {spec['weight']} | {hit} / {total} "
                     f"| {_percent(100 * hit / total) if total else '—'} | {target} |")
    lines.append(f"| **{'加權總計' if zh else 'Weighted total'}** | | | | **{_percent(weighted(data))}** "
                 "| **80%** |")
    return "\n".join(lines) + "\n"


def render_modes(data: dict, lang: str) -> str:
    zh = lang == "zh"
    catalog = _lib_pack_catalog.load_pack_catalog()["packs"]
    planned, deferred = ("待補", "暫不補") if zh else ("To add", "Deferred")
    out: "list[str]" = []
    for pack, entry in data["packs"].items():
        label = catalog[pack]["label"] if pack in catalog else entry["label"][lang]
        hit = sum(bool(m.get("alerts")) for m in entry["modes"])
        out += [f"### {label}", "",
                (f"已涵蓋 {hit} / {len(entry['modes'])}。" if zh
                 else f"{hit} of {len(entry['modes'])} covered."), "",
                "| 失效類型 | 失效模式 | 告警或缺口 |" if zh
                else "| Failure class | Failure mode | Alert or gap |", "|---|---|---|"]
        for mode in entry["modes"]:
            if mode.get("alerts"):
                state = ", ".join(f"`{a}`" for a in mode["alerts"])
            elif mode.get("planned"):
                state = f"**{planned}**{'：' if zh else ': '}`{mode['planned']}`"
            else:
                state = f"**{deferred}**{'：' if zh else ': '}{mode['deferred'][lang]}"
            out.append(f"| {data['classes'][mode['class']][lang]} | {_cell(mode[lang])} | {_cell(state)} |")
        if entry.get("extra"):
            names = ", ".join(f"`{a}`" for a in entry["extra"])
            out += ["", (f"另外出貨、不計入覆蓋率：{names}" if zh
                         else f"Also shipped, not counted: {names}")]
        out.append("")
    return "\n".join(out)


def render_sources(data: dict) -> str:
    return "\n".join(f"- [{s['name']}]({s['url']})" for s in data["sources"]) + "\n"


def render(data: dict, lang: str) -> "dict[str, str]":
    """block name -> its text."""
    return {"SCOPE": render_scope(lang), "SCORE": render_score(data, lang),
            "SOURCES": render_sources(data), "MODES": render_modes(data, lang)}


def inject(text: str, blocks: "dict[str, str]", shown: str) -> str:
    """*text* with every block's content replaced. Raises ValueError when the
    document has not exactly one pair of markers per block."""
    for name, body in blocks.items():
        start, end = f"<!-- ALERT_COVERAGE_{name}_START -->", f"<!-- ALERT_COVERAGE_{name}_END -->"
        if text.count(start) != 1 or text.count(end) != 1:
            raise ValueError(f"{shown}: 要恰好一組 {start} 與 {end}")
        text, done = re.subn(re.escape(start) + r"\n.*?" + re.escape(end),
                             lambda _m, b=body, s=start, e=end: f"{s}\n{b}{e}", text, flags=re.DOTALL)
        if done != 1:
            raise ValueError(f"{shown}: {start} 要獨占一行，且在 {end} 之前")
    return text


@exit_on_output_write_error
def main() -> int:
    """CLI 入口。回傳 0（最新／已寫入）、1（過期，`--check`）、2（資料或環境不成立）。"""
    ap = ToolArgumentParser(
        description=i18n_text(
            "產生告警覆蓋率基準與監控範圍的文件表格（sentinel 就地注入）。",
            "Generate the alert-coverage baseline and monitoring-scope tables (injected in place)."))
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help=i18n_text(
        "CI 模式：文件過期就 exit 1，不寫檔", "CI mode: exit 1 when a document is stale; writes nothing"))
    mode.add_argument("--generate", action="store_true", help=i18n_text(
        "就地寫入中英兩份文件", "rewrite both language documents in place"))
    args = ap.parse_args()
    try_utf8_stdout()

    try:
        data = strict_safe_load(DATA.read_text(encoding="utf-8"))
        wrong = problems(data, shipped_alerts())
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: rule files: {_lib_consumer_read.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if wrong:
        for line in wrong:
            print(f"ERROR: {DATA.relative_to(REPO_ROOT).as_posix()}: {line}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if not args.check and not args.generate:
        for body in render(data, "zh").values():
            print(body)
        return 0

    try:
        if args.generate:
            for doc in DOCS.values():
                check_repo_artifact(doc)
        texts = {lang: doc.read_text(encoding="utf-8") for lang, doc in DOCS.items()}
        rendered = {lang: inject(texts[lang], render(data, lang), DOCS[lang].name) for lang in DOCS}
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if args.generate:
        write_repo_artifacts([(DOCS[lang], rendered[lang]) for lang in DOCS
                              if rendered[lang] != texts[lang]])

    drift = False
    for lang, doc in DOCS.items():
        rel, same = doc.relative_to(REPO_ROOT).as_posix(), rendered[lang] == texts[lang]
        if args.check and not same:
            print(f"❌ {rel} 的表格已過期。請跑 `make alert-coverage`。")
            drift = True
        else:
            print(f"✅ {rel}：{'最新' if same else '已更新'}")
    return EXIT_VIOLATION if drift else 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
