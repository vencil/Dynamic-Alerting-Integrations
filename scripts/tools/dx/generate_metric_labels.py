#!/usr/bin/env python3
"""generate_metric_labels.py — the label names each chart's Go source declares
for its metric families (#4387)

Writes ``scripts/tools/metric_labels.json``: for every chart of
``_lib_metric_sources.CHART_SOURCES``, ``{family: {labels: [label, ...] or
null, type}}`` as
``da-guard metric-labels`` reads the chart's Go source (pkg/metricdecl, the
reader the README parity tests of threshold-exporter and tenant-api run).
``null`` is a label set the source does not spell out.

``_lib_metric_sources.tenant_presence`` reads the file to tell a platform
alert built on a chart's family that provably carries no ``tenant`` from one
that may. The da-tools image has no Go source, so the reading is generated
here and shipped beside the module (``components/da-tools/app/build.sh``).

Usage:
  bash scripts/ops/with_da_binaries.sh python3 scripts/tools/dx/generate_metric_labels.py          # write
  bash scripts/ops/with_da_binaries.sh python3 scripts/tools/dx/generate_metric_labels.py --check  # 1 when stale

Exit codes: 0 written / up to date; 1 the file is stale (--check); 2 da-guard
missing or unreadable, or a chart's source declares no family.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.join(_THIS_DIR, "..")
sys.path.insert(0, _TOOLS)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_output import OutputWriteError, write_repo_artifact  # noqa: E402
from _lib_validation import detect_cli_lang  # noqa: E402
import _lib_metric_sources  # noqa: E402
import _lib_parse_tree  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
OUTPUT = Path(_TOOLS).resolve() / _lib_metric_sources.METRIC_LABELS_FILE


def render(repo_root: Path) -> str:
    """The file's text: every CHART_SOURCES chart's reading, keys sorted."""
    doc: dict[str, dict[str, dict]] = {}
    for chart, (reader, root, skip) in sorted(_lib_metric_sources.CHART_SOURCES.items()):
        families = _lib_parse_tree.metric_labels(reader, str(repo_root / root), skip)
        if not families:
            raise _lib_parse_tree.ParseTreeError(
                f"{root} ({reader}) declares no metric family — the source moved or the reader broke; "
                "an empty reading would read as nothing to know")
        doc[chart] = {name: {"labels": None if labels is None else list(labels), "type": typ}
                      for name, (labels, typ) in sorted(families.items())}
    return json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def main() -> int:
    try_utf8_stdout()
    zh = detect_cli_lang() == "zh"
    parser = ToolArgumentParser(description=(
        "產生 scripts/tools/metric_labels.json：各 chart 的 Go 原始碼宣告的 metric family 與 label（#4387）"
        if zh else __doc__.splitlines()[0]))
    parser.add_argument("--check", action="store_true",
                        help=("已提交的檔與原始碼的讀法不一致時回 1" if zh
                              else "exit 1 when the committed file differs from the source's reading"))
    args = parser.parse_args()
    try:
        text = render(REPO_ROOT)
    except _lib_parse_tree.ParseTreeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    rel = OUTPUT.relative_to(REPO_ROOT).as_posix()
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.is_file() else None
    if args.check:
        if current != text:
            print(f"{rel} is stale: the Go source declares other families or labels — run "
                  "`bash scripts/ops/with_da_binaries.sh python3 scripts/tools/dx/generate_metric_labels.py`",
                  file=sys.stderr)
            return EXIT_VIOLATION
        print(f"{rel}: up to date")
        return EXIT_OK
    if current != text:
        try:
            write_repo_artifact(OUTPUT, text)
        except OutputWriteError as e:
            print(f"ERROR: {rel}: {e}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        print(f"{rel}: written")
    else:
        print(f"{rel}: up to date")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
