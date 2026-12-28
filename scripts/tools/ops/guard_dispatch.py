#!/usr/bin/env python3
"""
guard_dispatch.py — `da-tools guard` Python entrypoint.

Forwards `da-tools guard <subcommand> [...]` to the `da-guard` Go
binary (built from components/threshold-exporter/app/cmd/da-guard).
Python is the user-facing CLI wrapper that everyone already runs;
the actual guard logic lives in Go for two reasons:

  1. The guard library (components/.../internal/guard) operates on
     the same effective-config maps the threshold-exporter produces
     at runtime — duplicating in Python would invite drift.
  2. ADR-201 merge semantics live in pkg/config/. The Python
     tools do not reproduce that merge: they read its result from
     `da-guard effective` (`_lib_tenant_values.load_effective`).
     Shelling out is one process boundary, not a contract.

Subcommands:
  defaults-impact   Validate a conf.d/ tree (mapped to
                    da-guard --config-dir ...). The subcommand name
                    is a Python-side organising layer; da-guard's
                    default mode takes flags directly. It judges no
                    routing or domain policy (#2904, ADR-203 §9):
                    exit 4 says the tree holds some, which
                    `da-tools generate-routes --config-dir <path> --validate --strict`
                    judges.
  served-values     Print, as JSON, the values the exporter's /metrics
                    serves per tenant (#2115; forwarded as
                    da-guard served-values ...). The reader library is
                    scripts/tools/_lib_tenant_values.py.
  effective         Print, as JSON, every tenant's effective config as
                    tenant-api's /effective resolves it, with profile
                    binding and per-key sources (#2564; forwarded as
                    da-guard effective ...). Read by load_effective in
                    scripts/tools/_lib_tenant_values.py.
  confd-split       Write the tree as ADR-207's immutable, content-named
                    ConfigMaps (<out-dir>/configmaps.yaml) and the helm
                    values listing them (<out-dir>/values.yaml); forwarded
                    as da-guard confd-split ... --custom-alert-rules
                    configmap adds the custom alerts' Prometheus rules
                    (<out-dir>/custom-alert-rules.yaml). --render-config <file>
                    takes the namespace, name and that option from a file and
                    writes to kustomize/base/rendered beside it (not with
                    --out-dir, --name, --namespace or --custom-alert-rules); --render-config <file> --print
                    KEY, without --config-dir, prints one value and writes
                    nothing. Exit 1: the tree cannot
                    ship; 2: caller error or a tree not read whole.

Resolution order for the `da-guard` binary:
  1. --da-guard-binary <path>   (explicit override)
  2. $DA_GUARD_BINARY env var
  3. `da-guard` on $PATH        (typical: shipped with every GitHub Release)
  4. Friendly error with install instructions

Exit codes (passthrough from da-guard; the stable contract is the comment
at the top of cmd/da-guard/main.go):
  0  clean
  1  guard found errors
  2  caller error / binary missing
  3  config files the exporter cannot decode (#2123) or read (#2588)
  4  routing or domain policy in the tree, not judged here (#2904);
     precedence 3 > 1 > 4 > 0

Usage:
  da-tools guard served-values --config-dir conf.d/ [--at 2026-07-01T03:00:00Z]
  da-tools guard effective --config-dir conf.d/
  da-tools guard confd-split --config-dir conf.d/ --out-dir build/threshold-config
  da-tools guard confd-split --config-dir conf.d/ --render-config da-render.yaml
  da-tools guard confd-split --render-config da-render.yaml --print out_dir
  da-tools guard defaults-impact --config-dir conf.d/
  da-tools guard defaults-impact --config-dir conf.d/ --scope db/ \\
      --required-fields cpu,memory

The dispatcher itself (binary resolution, subcommand allowlist, bilingual
help, missing-binary hints, subprocess passthrough) is
_lib_godispatch.GoBinaryDispatcher; this file is the per-tool config and
main() only.
"""
from __future__ import annotations

import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
import dataclasses  # noqa: E402
from _lib_godispatch import DA_GUARD  # noqa: E402  (da-guard's resolution, the libraries' too)

_USAGE_EN = (
    "Usage: da-tools guard <subcommand> [flags]\n"
    "\n"
    "Subcommands:\n"
    "  defaults-impact   Validate a conf.d/ tree against the Dangling\n"
    "                    Defaults Guard (schema + cardinality; routing and\n"
    "                    domain policy are judged by\n"
    "                    `da-tools generate-routes --config-dir <path> --validate --strict`).\n"
    "  served-values     Print, as JSON, the values the exporter's /metrics\n"
    "                    serves per tenant (--config-dir, optional --at RFC3339).\n"
    "  effective         Print, as JSON, every tenant's effective config as\n"
    "                    tenant-api's /effective resolves it, with profile\n"
    "                    binding and per-key sources (--config-dir).\n"
    "  confd-split       Write the tree as immutable ConfigMaps of at most\n"
    "                    512 KiB each, named by their content (ADR-207), to\n"
    "                    <out-dir>/configmaps.yaml, and the helm values listing\n"
    "                    them to <out-dir>/values.yaml (--config-dir, --out-dir,\n"
    "                    optional --name, --namespace, and --custom-alert-rules\n"
    "                    configmap for the custom alerts' Prometheus rules in\n"
    "                    <out-dir>/custom-alert-rules.yaml; or, instead of all but\n"
    "                    the first, --render-config <file>, which sets the last\n"
    "                    three and writes to kustomize/base/rendered beside the\n"
    "                    file; exit 1: the tree cannot ship, nothing written).\n"
    "                    --render-config <file> --print KEY (no --config-dir)\n"
    "                    prints one value and writes nothing.\n"
    "\n"
    "Flags (most common; full list via `da-tools guard defaults-impact --help`):\n"
    "  --config-dir <path>          Required. conf.d/ root.\n"
    "  --scope <path>               Sub-directory to validate, relative to --config-dir\n"
    "                               (default: whole tree).\n"
    "  --required-fields <a,b,c>    Comma-separated dotted paths every tenant must have.\n"
    "  --cardinality-limit <n>      Per-tenant ceiling on the user_threshold rows the\n"
    "                               exporter would produce (0 disables). A budget:\n"
    "                               the exporter truncates only above its own\n"
    "                               max_metrics_per_tenant, and rows over that cap\n"
    "                               are an error whatever the budget.\n"
    "                               Omitted: the root _defaults.yaml's\n"
    "                               max_metrics_per_tenant (unset = 500).\n"
    "  --format md|json             Output format (default md).\n"
    "  --output <path>              Write report to file instead of stdout.\n"
    "  --warn-as-error              Treat warnings as errors for exit code.\n"
    "\n"
    "Exit codes (from da-guard):\n"
    "  0  clean    1  guard found errors    2  caller error / binary missing\n"
    "  3  config files the exporter cannot decode or read (see docs/cli-reference.md §guard)\n"
    "  4  routing or domain policy in the tree, not judged here; run\n"
    "     `da-tools generate-routes --config-dir <path> --validate --strict`\n"
    "     (3 > 1 > 4 > 0)\n"
    "\n"
    "Binary resolution:\n"
    "  1. --da-guard-binary <path>\n"
    "  2. $DA_GUARD_BINARY env var\n"
    "  3. `da-guard` on $PATH (shipped with every GitHub Release)\n"
    "\n"
    "Examples:\n"
    "  da-tools guard defaults-impact --config-dir conf.d/\n"
    "  da-tools guard defaults-impact --config-dir conf.d/ \\\n"
    "      --scope db/ --format json\n"
)

_USAGE_ZH = (
    "用法: da-tools guard <子命令> [選項]\n"
    "\n"
    "子命令:\n"
    "  defaults-impact   依 Dangling Defaults Guard 規則\n"
    "                    驗證 conf.d/ 樹 (schema + cardinality；路由與 domain policy\n"
    "                    由 `da-tools generate-routes --config-dir <path> --validate --strict`\n"
    "                    判定)。\n"
    "  served-values     以 JSON 印出 exporter /metrics 對每個租戶實際發出的值\n"
    "                    (--config-dir，可加 --at RFC3339)。\n"
    "  effective         以 JSON 印出每個租戶在 tenant-api /effective 的有效設定，\n"
    "                    含綁定的 profile 與每個 key 的來源 (--config-dir)。\n"
    "  confd-split       把整棵樹寫成多個不可變、名稱帶內容雜湊、每個不超過\n"
    "                    512 KiB 的 ConfigMap（ADR-207）到 <out-dir>/configmaps.yaml，\n"
    "                    列出它們的 helm values 寫到 <out-dir>/values.yaml\n"
    "                    (--config-dir、--out-dir，可加 --name、--namespace，\n"
    "                    以及 --custom-alert-rules configmap：自訂告警的 Prometheus\n"
    "                    規則寫到 <out-dir>/custom-alert-rules.yaml；或改用\n"
    "                    --render-config <file> 取代 --config-dir 以外的各項：值\n"
    "                    取自該檔，輸出固定寫到該檔旁的 kustomize/base/rendered；\n"
    "                    結束碼 1：這棵樹無法出貨，什麼都不寫)。\n"
    "                    --render-config <file> --print KEY（不帶 --config-dir）\n"
    "                    只印出一個值、什麼都不寫。\n"
    "\n"
    "常用選項 (完整選項見 `da-tools guard defaults-impact --help`):\n"
    "  --config-dir <path>          必填，conf.d/ 根目錄。\n"
    "  --scope <path>               限定驗證的子目錄，相對於 --config-dir (預設: 整棵樹)。\n"
    "  --required-fields <a,b,c>    每個租戶 effective config 必有的點分路徑欄位 (CSV)。\n"
    "  --cardinality-limit <n>      每租戶上限：exporter 實際會產生的 user_threshold\n"
    "                               列數 (0 = 關閉檢查)。這是預算：exporter 只截斷\n"
    "                               超過它自己 max_metrics_per_tenant 的列；超過該上限\n"
    "                               的列不論預算設多少都是 error。\n"
    "                               省略時取根目錄 _defaults.yaml 的\n"
    "                               max_metrics_per_tenant (未設 = 500)。\n"
    "  --format md|json             輸出格式 (預設 md)。\n"
    "  --output <path>              寫到檔案而非 stdout。\n"
    "  --warn-as-error              將 warning 視為 error 影響 exit code。\n"
    "\n"
    "Exit code (來自 da-guard):\n"
    "  0  通過    1  guard 偵測到 error    2  caller error / 找不到 binary\n"
    "  3  exporter 無法 decode 或讀不到的設定檔（見 docs/cli-reference.md §guard）\n"
    "  4  樹上有路由或 domain policy，此處不判定；請跑\n"
    "     `da-tools generate-routes --config-dir <path> --validate --strict`\n"
    "     （3 > 1 > 4 > 0）\n"
    "\n"
    "Binary 解析順序:\n"
    "  1. --da-guard-binary <path>\n"
    "  2. $DA_GUARD_BINARY 環境變數\n"
    "  3. PATH 中的 `da-guard` (由 GitHub Release 提供)\n"
    "\n"
    "範例:\n"
    "  da-tools guard defaults-impact --config-dir conf.d/\n"
    "  da-tools guard defaults-impact --config-dir conf.d/ \\\n"
    "      --scope db/ --format json\n"
)

# `defaults-impact` is a Python-side organising layer — da-guard's
# default mode takes flags directly — so it is stripped before
# forwarding (pass_subcommand=False). `served-values`, `effective` (#2564)
# and `confd-split` (ADR-207) are real da-guard subcommands and are
# forwarded.
_DISPATCHER = dataclasses.replace(
    DA_GUARD,
    subcommands={"defaults-impact", "served-values", "effective", "confd-split"},
    pass_subcommand=False,
    usage_en=_USAGE_EN,
    usage_zh=_USAGE_ZH,
    forwarded_subcommands=frozenset({"served-values", "effective", "confd-split"}),
)

# The same resolution, for an ops tool that runs da-guard itself
# (generator_service). A library resolves it through _lib_godispatch.DA_GUARD.
DISPATCHER = _DISPATCHER


def main(argv: list[str] | None = None) -> int:
    """Dispatch da-tools guard <subcommand> args to da-guard binary.

    argv is sys.argv[1:] when called as a script; injectable for tests.
    The first element MUST be the subcommand (entrypoint.py drops the
    'guard' word before forwarding).
    """
    if argv is None:
        argv = sys.argv[1:]
    return _DISPATCHER.dispatch(argv)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
