#!/usr/bin/env python3
"""patch-config 讀不到 pod 時，依 kubectl 的 stderr 說明該看哪裡（#4594）。

apply 寫入前後都經 apiserver 的 `pods/<pod>:<port>/proxy` 讀 exporter。這條連線是
apiserver 撥進 pod：exporter 的 NetworkPolicy 收緊來源（chart 的
`networkPolicy.allowExternal: false`）而沒放行 apiserver 時，它會讀不到 pod，rc 4。
先前訊息只有原始 stderr，讀的人無從得知該看 policy、RBAC 還是 pod 本身。

這裡釘住：
* 三類 stderr 各自的提示，以及什麼都不吻合時不加提示（不是每次 rc 4 都印）；
* 寫入前讀不到仍是 rc 4、什麼都沒寫，提示同時出現在 stderr 與 --json 的 detail；
* 提示引用的文件錨點真的存在（用 doc-link check 的 GFM slug 算）。

stderr 樣本：撥號錯誤是 Go net 的字串（`i/o timeout`、`connect: connection refused`，
見 patch_config 裡 `_unreachable_hint` 的註解），外層是 apimachinery 的兩種包裝；
Forbidden 是 apiserver 授權拒絕的形狀。kubectl 自己連不到 apiserver 時也帶同樣的 Go
字串，但沒有 `Error from server`，不給提示；列 pod 不撥進任何 pod，只給 RBAC 提示。〔未驗：真實 CNI 擋下時 kubectl 印出的完整一行〕
"""
import contextlib
import io
import json
import re
import signal
import sys
from pathlib import Path
from unittest import mock

import pytest

import patch_config as pc  # noqa: E402
from _patch_config_fake import FakeCluster, run_main  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "tools" / "lint"))
from check_doc_links import _gfm_anchor  # noqa: E402

FAST = ["--poll-interval", "0.001", "--reload-timeout", "0.05"]
DEFAULTS = "defaults:\n  mysql_connections: 80\n"
T_A = "tenants:\n  t-a:\n    mysql_connection_usage_percent: '70'\n"


@pytest.fixture(autouse=True)
def _signals_reset():
    was = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    yield
    pc.SIGNALS.reset()
    assert {s: signal.getsignal(s) for s in was} == was

TIMEOUT = [
    "Error from server (ServiceUnavailable): error trying to reach service: "
    "dial tcp 10.244.1.7:8080: i/o timeout",
    "Error from server: error dialing backend: dial tcp 10.244.1.7:8080: i/o timeout",
]
REFUSED = ("Error from server (ServiceUnavailable): error trying to reach service: "
           "dial tcp 10.244.1.7:8080: connect: connection refused")
FORBIDDEN = ('Error from server (Forbidden): pods "exporter-0" is forbidden: User "ops" '
             'cannot get resource "pods/proxy" in API group "" in the namespace "monitoring"')


# kubectl failing to reach the apiserver: the same Go dial text, no server answer.
KUBECTL_TO_APISERVER = [
    "Unable to connect to the server: dial tcp 10.0.0.1:6443: i/o timeout",
    "Unable to connect to the server: dial tcp: lookup api.example on 10.0.0.10:53: "
    "read udp 10.0.0.5:4242->10.0.0.10:53: i/o timeout",
    "Unable to connect to the server: dial tcp 10.0.0.1:6443: connect: connection refused",
]


def _hint(text, proxied=True):
    return pc._unreachable_hint(text, "monitoring", "9100", proxied)


@pytest.mark.parametrize("text", TIMEOUT)
def test_a_dial_timeout_may_be_the_network_policy(text):
    h = _hint(text)
    assert h and "may be something" in h and "networkPolicy.allowExternal: false" in h, h
    assert "port 9100" in h and pc.POLICY_DOC in h, h


def test_forbidden_names_the_rbac_an_apply_needs():
    for proxied in (True, False):
        h = _hint(FORBIDDEN, proxied)
        assert h and "`list pods`" in h and "`get pods/proxy`" in h and "monitoring" in h, h
        assert pc.RBAC_DOC in h, h


def test_refused_is_not_listening_or_a_rejecting_policy():
    h = _hint(REFUSED)
    assert h and "port 9100" in h and "--exporter-port" in h, h
    assert "rejects rather than drops" in h and pc.POLICY_DOC in h, h
    assert "was reached" not in h, h  # a rejecting policy also refuses


@pytest.mark.parametrize("text", [
    "proxy to exporter-0 failed",
    "Error from server (NotFound): the server could not find the requested resource",
    "Error from server (ServiceUnavailable): the server is currently unable to handle the request",
    *KUBECTL_TO_APISERVER,
])
def test_no_hint_when_nothing_matches(text):
    assert _hint(text) is None


@pytest.mark.parametrize("text", [*TIMEOUT, REFUSED])
def test_a_pod_list_never_gets_a_dial_hint(text):
    """A pod list dials no pod: any dial error there is kubectl's own."""
    assert _hint(text, proxied=False) is None


def _apply(cluster, *flags):
    out, err = io.StringIO(), io.StringIO()
    argv = ["patch_config.py", *flags, "t-a", "mysql_connection_usage_percent", "65", *FAST]
    with mock.patch("patch_config.run_cmd", side_effect=cluster), \
            mock.patch("sys.argv", argv), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            run_main()
            code = 0
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


def test_blocked_before_the_write_writes_nothing_and_says_why():
    c = FakeCluster({"_defaults.yaml": DEFAULTS, "t-a.yaml": T_A},
                    fail_raw=lambda pod, path, n: TIMEOUT[0])
    code, _, err = _apply(c)
    assert code == pc.EXIT_EXPORTER_UNREACHABLE and c.patches == [], (code, err)
    assert TIMEOUT[0] in err and pc.POLICY_DOC in err, err


def test_the_hint_is_in_the_json_detail():
    c = FakeCluster({"_defaults.yaml": DEFAULTS, "t-a.yaml": T_A},
                    fail_raw=lambda pod, path, n: TIMEOUT[0])
    code, out, _ = _apply(c, "--json")
    assert code == pc.EXIT_EXPORTER_UNREACHABLE and c.patches == []
    assert pc.POLICY_DOC in json.dumps(json.loads(out)), out


def _anchors(doc):
    return {_gfm_anchor(m.group(1)) for m in
            re.finditer(r"^#{1,6}\s+(.+?)\s*$", doc.read_text(encoding="utf-8"), re.M)}


@pytest.mark.parametrize("ref", [pc.POLICY_DOC, pc.RBAC_DOC])
def test_the_cited_doc_anchor_exists(ref):
    path, anchor = ref.split("#", 1)
    assert anchor in _anchors(REPO / path), f"{ref}: no such heading"


def test_a_failed_pod_list_hints_only_rbac():
    # TIMEOUT[0] is server-shaped on purpose: the list path still gives it no dial hint.
    for stderr, hinted in ((FORBIDDEN, pc.RBAC_DOC), (KUBECTL_TO_APISERVER[0], None),
                           (TIMEOUT[0], None)):
        c = FakeCluster({"_defaults.yaml": DEFAULTS, "t-a.yaml": T_A}, fail_list=stderr)
        code, _, err = _apply(c)
        assert code == pc.EXIT_EXPORTER_UNREACHABLE and c.patches == [], (code, err)
        assert stderr in err, err
        if hinted:
            assert hinted in err, err
        else:
            assert "hint:" not in err, err


def test_blocked_after_the_write_rolls_back_and_says_why():
    """The port in the hint is the resolved number the proxy dialled
    (the fake's container port named `http` is 8080), not the flag's name."""
    c = FakeCluster({"_defaults.yaml": DEFAULTS, "t-a.yaml": T_A},
                    fail_raw=lambda pod, path, n: TIMEOUT[0] if n == 1 else False)
    code, _, err = _apply(c)
    assert code == pc.EXIT_EXPORTER_UNREACHABLE, (code, err)
    assert c.data["t-a.yaml"] == T_A and len(c.patches) == 2, c.patches
    assert pc.POLICY_DOC in err and "port 8080" in err, err
