#!/usr/bin/env python3
"""check_blocker_tracking_open.py — blocker 與暫時豁免要指向開著的票（#4534、#4887）。

述詞
----
``lint-exemptions.toml`` 裡帶 ``tracking`` 的豁免同理（#4887）：那是「拿掉這筆
豁免」的票，票關了而豁免還在，這筆就從暫時變成永久，沒有人審過。

``rule-packs/threshold-registry.yaml`` 裡每個 ``blocker.tracking`` 與
``default_exception.tracking`` 都是一張**開著的 issue**：負責拿掉那個 blocker
（或那個例外）的票。票關了而條目還在，代表沒有人承接它——#1174 以「告警已補上」
結案時，``oracle_hard_parse_time_percent`` 的 blocker 還指著它，沒有任何東西發現。

``retired_keys.<k>.tracking`` 不在射程內：那是退役的出處，指向已關的票是正常的。

判定（每個被引用的號碼查一次 ``GET /repos/{owner}/{repo}/issues/{n}``）：

* ``state: open`` 的 issue ⇒ 通過。
* ``state: closed`` ⇒ 違規，不分 ``completed``／``not_planned``：「永遠不拿掉」
  要改的是條目本身（例如改 portability、拿掉 blocker），不是讓它指向關掉的票。
* 號碼其實是 PR、回應的 ``repository_url`` 不是本 repo（票被轉移後 GitHub 轉址到
  別的 repo）、404、410 ⇒ 違規：這些號碼都沒有一張本 repo 開著的票在承接。
* 其他 HTTP 狀態、傳輸失敗、回應不是 issue 物件（缺 ``repository_url``、``state``
  不是 open／closed）、沒有 token ⇒ **rc 2**（量不到），
  絕不讀成「通過」。

票的開關發生在 repo 外，PR 閘門看不到，所以本工具由
``.github/workflows/blocker-tracking-open.yaml`` 依排程與關票事件執行。

Exit codes: 0 全部開著（或沒加 ``--ci``）／1 有違規（``--ci``）／2 量不到。
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from typing import Optional

import yaml

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "ops"))
from _lib_exitcodes import EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_prometheus import TRANSPORT_ERRORS, transport_error_text  # noqa: E402
import _registry_lib  # noqa: E402
import _lint_exemptions  # noqa: E402

_API_HOST = "https://api.github.com/"
# owner／repo 先收斂成 GitHub 允許的字元集，並排除純點的段（路徑走訪）。
_SLUG_RE = re.compile(r"^(?!\.+$)[A-Za-z0-9._-]+$")
#: 這兩個欄位的 tracking 是「承接的票」；retired_keys 的是出處，不在此列。
OWNED_FIELDS = ("blocker", "default_exception")


class Unmeasured(RuntimeError):
    """回應無法判定（非預期的 HTTP 狀態、不是 issue 物件）：rc 2，不是違規。"""


def owned_tracking(doc: dict) -> dict[int, list[str]]:
    """{issue 號: ["<key>.<欄位>", ...]}，只收 `OWNED_FIELDS` 的 tracking。"""
    refs: dict[int, list[str]] = {}
    for key, entry in sorted(_registry_lib.registry_keys(doc).items()):
        for field in OWNED_FIELDS:
            sub = entry.get(field)
            if isinstance(sub, dict) and "tracking" in sub:
                refs.setdefault(sub["tracking"], []).append(f"{key}.{field}")
    return refs


def exemption_tracking(entries) -> dict[int, list[str]]:
    """{issue 號: ["lint-exemptions.toml: [lint] path ...", ...]}，只收帶 tracking 的豁免。"""
    refs: dict[int, list[str]] = {}
    for e in entries:
        if e.tracking is not None:
            refs.setdefault(e.tracking, []).append(
                f"{_lint_exemptions.EXEMPTIONS_FILE}: {e.describe()}")
    return refs


def verdict(n: int, status: int, body: object, owner: str, repo: str) -> Optional[str]:
    """None 表示 #n 是本 repo 開著的 issue；否則回違規理由。無法判定時 raise Unmeasured。"""
    if status in (404, 410):
        return f"#{n} 不存在或已刪除（HTTP {status}）"
    if status != 200:
        raise Unmeasured(f"#{n}: HTTP {status}")
    # issue 物件一定有 state（open／closed）與 repository_url；缺一個或值不認得
    # 就判不了，不能讀成「已關閉」或「已轉移」。
    if (not isinstance(body, dict) or body.get("state") not in ("open", "closed")
            or not isinstance(body.get("repository_url"), str)
            or not body["repository_url"]):
        raise Unmeasured(f"#{n}: 回應不是 issue 物件")
    want = f"{_API_HOST}repos/{owner}/{repo}".lower()
    if body["repository_url"].lower() != want:
        return f"#{n} 已不在本 repo（被轉移到 {body.get('repository_url')}）"
    if body.get("pull_request") is not None:
        return f"#{n} 是 PR，不是 issue"
    if body["state"] != "open":
        return f"#{n} 已關閉（{body.get('state_reason') or body['state']}）"
    return None


def fetch_issue(n: int, owner: str, repo: str, token: str) -> tuple[int, object]:
    """(HTTP 狀態, 解析後的 JSON 或 None)。傳輸失敗照原樣 raise。"""
    url = f"{_API_HOST}repos/{owner}/{repo}/issues/{n}"
    req = urllib.request.Request(  # nosec B310  # https-only, host is the constant _API_HOST
        url,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "check_blocker_tracking_open"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # nosec B310  # same
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, None


def main(argv: list[str] | None = None) -> "int | Report":
    try_utf8_stdout()
    ap = ToolArgumentParser(description=i18n_text(
        "斷言 threshold registry 的 blocker／default_exception 與 lint-exemptions.toml "
        "的 tracking 都指向本 repo 開著的 issue。",
        "Assert every blocker / default_exception in the threshold registry and every "
        "tracking issue in lint-exemptions.toml points at an open issue of this repository."))
    ap.add_argument("--ci", action="store_true",
                    help=i18n_text("有違規時 exit 1", "exit 1 when violations are found"))
    ap.add_argument("--json", action="store_true", help=i18n_text("輸出 JSON", "emit JSON"))
    ap.add_argument("--registry", default=None,
                    help=i18n_text("registry 路徑（預設 repo 內那份）",
                                   "registry path (default: the repository's)"))
    ap.add_argument("--owner", default="vencil", help=i18n_text("GitHub owner", "GitHub owner"))
    ap.add_argument("--gh-repo", default="dynamic-alerting-integrations",
                    help=i18n_text("GitHub repo 名", "GitHub repo name"))
    args = ap.parse_args(argv)

    if not (_SLUG_RE.match(args.owner) and _SLUG_RE.match(args.gh_repo)):
        print(f"[blocker-tracking] ⛔ owner/repo 不是合法的 GitHub slug：{args.owner!r}/{args.gh_repo!r}",
              file=sys.stderr)
        return EXIT_CALLER_ERROR
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("[blocker-tracking] ⛔ 量不到：沒有 GH_TOKEN／GITHUB_TOKEN，不會當成查過了。",
              file=sys.stderr)
        return EXIT_CALLER_ERROR
    try:
        doc = _registry_lib.load_registry(args.registry)
    # 重複鍵、語法錯誤是 yaml.YAMLError；PyYAML 缺件是 RuntimeError。
    except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
        print(f"[blocker-tracking] ⛔ 量不到：registry 讀不了（{exc}）", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        exemptions = _lint_exemptions.load_exemptions()
    except _lint_exemptions.ExemptionFileError as exc:
        print(f"[blocker-tracking] ⛔ 量不到：{exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    refs = owned_tracking(doc)
    for n, where in exemption_tracking(exemptions).items():
        refs.setdefault(n, []).extend(where)
    problems: list[dict] = []
    try:
        for n, where in sorted(refs.items()):
            status, body = fetch_issue(n, args.owner, args.gh_repo, token)
            why = verdict(n, status, body, args.owner, args.gh_repo)
            if why:
                problems.append({"issue": n, "reason": why, "referenced_by": where})
    except (*TRANSPORT_ERRORS, Unmeasured) as exc:
        text = str(exc) if isinstance(exc, Unmeasured) else transport_error_text(exc)
        print(f"[blocker-tracking] ⛔ 量不到：{text}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    status = 1 if problems and args.ci else 0
    if args.json:
        return Report({"checked": sorted(refs), "problems": problems}, status)
    print(f"[blocker-tracking] 查了 {len(refs)} 張票（{len(sum(refs.values(), []))} 處引用）")
    for p in problems:
        print(f"  ✗ {p['reason']}；引用它的：{', '.join(p['referenced_by'])} → "
              "改指向一張開著、寫明解除條件的票，或改掉條目本身")
    if not problems:
        print("[blocker-tracking] ✅ 量了沒事：每個 blocker／default_exception／暫時豁免都指向開著的票")
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
