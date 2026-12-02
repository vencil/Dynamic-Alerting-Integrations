#!/usr/bin/env python3
"""#1942：`da-tools init` 在既有 conf.d 上不得另造同一租戶的第二個載體。

缺陷形狀（main b5534de1 實測）：`run_init` 無條件寫 `conf.d/_defaults.yaml`
與每一份 `conf.d/<tenant>.yaml`，唯一閘門是 `.da-init.yaml` marker——從沒跑過
init 的 repo 沒有它，於是不帶 `--force` 也照寫。客戶已有 `db-c.yml`、
`DB-C.YAML` 或宣告 db-c 的多租戶檔時，init 再寫一份 `db-c.yaml`，rc 0、stderr
零行，而 exporter 以 `duplicate tenant ID "db-c"` 拒收整棵樹；客戶的根 defaults
是 `_defaults.yml` 時，init 寫出的 `_defaults.yaml` 讓客戶那份靜默失效。

裁決（owner，方案 C）：init 只擁有它自己的路徑（conf.d 根目錄的
`<tenant>.yaml` 與 `_defaults.yaml`）；已由其他載體宣告的租戶／defaults 跳過並
說明（rc 0）；init 自己的路徑已與其他載體並存 ⇒ 拒絕、rc 1、一個檔都不寫。

三輪盲審後（owner 選項 3）：init **不判斷 exporter 能否讀某個檔**，只問「這個
檔可能提及某個要求的租戶嗎」，可能就跳過並說明怎麼驗證。「可能提及」必須涵蓋
exporter 實際讀到的宣告，這件事由 `tests/shared/init_declaration_parity_matrix.json`
回答（Go 端 `ScanDirTree`、Python 端 `_possible_mentions`）。本檔只斷言**跑完
之後 conf.d 裡有哪些檔、客戶的檔有沒有被動、說了什麼**，客戶檔的形狀取自矩陣
裡 Go 實測過的列。

⚠️ 全部走 subprocess 跑真正的 CLI：要釘的是 `main()` 這一層（拒絕發生在任何
寫入之前、rc、stderr），直接呼叫 `run_init` 會繞過它。
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

TESTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(TESTS_DIR)
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts", "tools"))

from _lib_confd import iter_config_files  # noqa: E402

TOOL = Path(REPO_ROOT) / "scripts" / "tools" / "ops" / "init_project.py"
BASE_TENANTS = "db-a,db-b"
RERUN_TENANTS = "db-a,db-b,db-c"
_INIT_OWN = {"_defaults.yaml", "db-a.yaml", "db-b.yaml"}


def _run(out: Path, tenants: str, *extra: str, lang: str = "en_US.UTF-8"):
    # 語系傳給子行程（它自己重讀環境變數），DA_LANG 優先序最高要清掉。
    env = dict(os.environ, LANG=lang, PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1")
    env.pop("DA_LANG", None)
    env.pop("LC_ALL", None)
    # cwd＝輸出目錄：結尾「下一步」的路徑以執行 init 的目錄為基準（issue
    # 1379），這樣下面對 `Edit conf.d/...` 的斷言（含「不得出現」那一條）才
    # 量得到東西；否則路徑會帶著 tmp 前綴，負向斷言恆真。
    return subprocess.run(
        [sys.executable, str(TOOL), "--non-interactive", "--tenants", tenants,
         "--rule-packs", "mariadb", "-o", str(out), *extra],
        cwd=out if out.is_dir() else None,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, env=env)


def _confd_files(conf: Path) -> set:
    """conf.d 裡 exporter 會看的設定檔（相對 conf.d 的 POSIX 路徑）。"""
    return {p.relative_to(conf).as_posix() for p in iter_config_files(conf)}


def _snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}


def _generated_tenant(conf: Path, name: str) -> list:
    """init 自己產生的 `<t>.yaml` 宣告的租戶（init 的輸出，不是客戶檔）。"""
    return list(yaml.safe_load((conf / name).read_text(encoding="utf-8"))
                ["tenants"])


def _brownfield(tmp_path: Path) -> Path:
    """一棵既有 repo：跑過一次 init 再刪掉 marker（＝從沒跑過 init 的 repo）。

    ⚠️ issue 1465 起，沒有 marker 就表示 init 不擁有這些檔，不帶 `--force`
    重跑會在寫入前拒絕（rc 1）。本檔要量的是 #1942 的跳過／拒絕，所以成功路徑
    的重跑走 `_rerun`（帶 `--force`）；拒絕路徑照舊用 `_run`——#1942 的衝突
    排在所有權檢查之前，`--force` 也解不開。
    """
    out = tmp_path / "repo"
    first = _run(out, BASE_TENANTS)
    assert first.returncode == 0, first.stderr[-800:]
    (out / ".da-init.yaml").unlink()
    return out


def _rerun(out: Path, tenants: str, *extra: str, **kw):
    """在 `_brownfield` 樹上重跑：init 的檔已不屬於它，覆寫要 `--force`。"""
    return _run(out, tenants, "--force", *extra, **kw)


def _place(out: Path, rel: str, body) -> Path:
    p = out / "conf.d" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
    return p


_ONE = 'tenants:\n  db-c:\n    mysql_connections: "5"\n'


_TWO = ('tenants:\n  db-c:\n    mysql_connections: "5"\n'
        '  db-d:\n    mysql_connections: "6"\n')

# (情境, 客戶檔相對 conf.d 的路徑, 內容, 被跳過的租戶)
_SKIP_CASES = [
    ("N", "db-c.yml", _ONE, "db-c"),
    ("M", "team.yaml", _TWO, "db-c"),
    ("C", "DB-C.YAML", _ONE, "db-c"),
    ("S", "prod/db-c.yaml", _ONE, "db-c"),
    ("1a-on", "team.yaml", "tenants:\n  on: {}\n", "on"),
    ("1a-007", "team.yaml", "tenants:\n  007: {}\n", "007"),
    # 第 3 輪 E2：escape 寫法的 key（矩陣列 R3-*，Go 讀成 db-c）——舊判定看
    # 不到它、另造 duplicate。
    ("escaped-key-x", "team.yaml", 'tenants:\n  "db\\x2dc": {}\n', "db-c"),
    ("escaped-key-all-hex", "team.yaml",
     'tenants:\n  "\\x64\\x62\\x2d\\x63": {}\n', "db-c"),
    ("escaped-key-multiline", "team.yaml",
     'tenants:\n  ? "db-\\\n    c"\n  : {}\n', "db-c"),
    ("flow-tab", "team.yaml", "tenants: {db-c:\t{}}\n", "db-c"),
]

# 樹上有 exporter 不服務的檔（da-guard 驗證會點名的路徑）：init 不再跳過租戶、
# 照常寫其餘的檔，而是在寫入任何東西之前拒絕整次執行，逐條點名、rc 2（#3206）。
# (情境, 客戶檔相對 conf.d 的路徑, 內容)
_REFUSED_CASES = [
    ("1a-trailing-doc", "team.yaml",
     '---\ntenants:\n  db-c:\n    mysql_connections: "80"\n---\n'),
    ("1a-second-doc", "team.yaml", "tenants:\n  db-c: {}\n---\nfoo: 1\n"),
    ("utf16", "team.yaml", "\ufefftenants:\n  db-c: {}\n".encode("utf-16-le")),
    ("1b-scalar-body", "team.yaml", 'tenants:\n  db-c: "oops"\n'),
    ("out-of-range-U-escape", "team.yaml", 'tenants:\n  db-c:\n    note: "\\U00110000"\n'),
    ("past-yaml-v3-depth", "team.yaml",
     "tenants:\n  db-c:\n    note: " + "[" * 20000 + "]" * 20000 + "\n"),
    ("explicit-tag", "team.yaml", "tenants:\n  !!binary ZGItYw==: {}\n"),
    ("local-tag", "team.yaml", "tenants:\n  db-a:\n    mysql_connections: !foo 5\n"),
    # 沒提到要求租戶的檔也一樣：拒絕的是整棵樹，不是某個租戶。
    ("unrelated", "other.yaml", 'tenants:\n  db-x: "oops"\n'),
]


@pytest.mark.parametrize("case,rel,body,tenant", _SKIP_CASES,
                         ids=[c[0] for c in _SKIP_CASES])
def test_a_tenant_the_customers_file_may_declare_is_skipped(
        tmp_path, case, rel, body, tenant):
    out = _brownfield(tmp_path)
    conf = out / "conf.d"
    theirs = _place(out, rel, body)
    before = theirs.read_bytes()

    run = _rerun(out, f"{BASE_TENANTS},{tenant}")

    assert run.returncode == 0, run.stderr[-800:]
    # init 沒有為它另造載體：conf.d 只有 init 自己的三個檔＋客戶那一個
    assert _confd_files(conf) == _INIT_OWN | {rel}
    assert theirs.read_bytes() == before
    for own in ("db-a.yaml", "db-b.yaml"):
        assert _generated_tenant(conf, own) == [own[:-5]]
    assert f"{tenant} may already be declared by conf.d/{rel}" in run.stderr, \
        run.stderr
    assert "does not check whether the exporter can read" in run.stderr
    assert f"da-tools guard defaults-impact --config-dir {conf}" in run.stderr
    # 摘要（stdout）也列出、且「下一步」不叫客戶去編輯沒產生的檔案
    assert f"conf.d/{rel}" in run.stdout
    assert "Edit conf.d/db-a.yaml" in run.stdout  # 下一行的負向斷言有對象
    assert f"Edit conf.d/{tenant}.yaml" not in run.stdout
    assert "Traceback" not in run.stderr


@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry-run"])
@pytest.mark.parametrize("case,rel,body", _REFUSED_CASES,
                         ids=[c[0] for c in _REFUSED_CASES])
def test_a_tree_with_a_file_the_exporter_cannot_serve_is_refused(
        tmp_path, case, rel, body, dry):
    """#3206：讀不了的檔不再是「可能提及每一個要求的租戶」(d)：那是 da-guard
    驗證會點名的路徑，init 在寫入任何東西之前拒絕整次執行，逐條點名、rc 2，
    不是 traceback。在既有樹（有 init 自有檔）與全新樹上都一樣。"""
    for out in (_brownfield(tmp_path / "brown"), tmp_path / "fresh" / "repo"):
        theirs = _place(out, rel, body)
        before = _snapshot(out)
        run = _run(out, f"{BASE_TENANTS},db-c", *(["--dry-run"] if dry else []))
        assert run.returncode == 2, (run.returncode, run.stderr[-800:])
        assert f"ERROR: {theirs.name}:" in run.stderr, run.stderr[-800:]
        assert "Traceback" not in run.stderr
        assert _snapshot(out) == before, "拒絕時不得寫入任何檔案"
        assert not (out / ".da-init.yaml").exists()


def test_what_a_file_declares_is_yaml_v3_s_reading(tmp_path):
    """ADR-036 §2：宣告取自 parse-tree——3000 層的巢狀 PyYAML 讀不了（先前因此
    「提及每一個」），yaml.v3 照讀：team.yaml 只宣告 db-c，db-d 照常產生。"""
    out = tmp_path / "repo"
    _place(out, "team.yaml",
           "tenants:\n  db-c:\n    note: " + "[" * 3000 + "]" * 3000 + "\n")
    run = _run(out, "db-c,db-d")
    assert run.returncode == 0, run.stderr[-800:]
    assert "db-c may already be declared by conf.d/team.yaml" in run.stderr
    assert "db-d may already be declared" not in run.stderr
    assert not (out / "conf.d" / "db-c.yaml").exists()
    assert (out / "conf.d" / "db-d.yaml").is_file()


def test_a_customer_defaults_carrier_in_another_spelling_is_kept(tmp_path):
    """情境 D：客戶的根 defaults 是 `_defaults.yml`。"""
    out = _brownfield(tmp_path)
    conf = out / "conf.d"
    (conf / "_defaults.yaml").rename(conf / "_defaults.yml")
    before = (conf / "_defaults.yml").read_bytes()

    run = _rerun(out, RERUN_TENANTS)

    assert run.returncode == 0, run.stderr[-800:]
    assert _confd_files(conf) == {"_defaults.yml", "db-a.yaml", "db-b.yaml",
                                  "db-c.yaml"}
    assert (conf / "_defaults.yml").read_bytes() == before
    assert ("platform defaults are already carried by conf.d/_defaults.yml"
            in run.stderr), run.stderr
    assert "Edit conf.d/_defaults.yml" in run.stdout


_REFUSALS = [
    ("tenant", {"db-c.yaml": _ONE, "db-c.yml": _ONE}, ["conf.d/db-c.yml"]),
    ("defaults", {"_defaults.yml": "defaults: {}\n"}, ["conf.d/_defaults.yml"]),
    # F2：客戶的 db-a.yaml 同時宣告這次要求的 db-c——跳過 db-c 又覆寫
    # db-a.yaml 會讓 db-c 無處宣告。
    ("clobber", {"db-a.yaml": 'tenants:\n  db-a: {}\n  db-c:\n    x: "5"\n'},
     ["init would overwrite conf.d/db-a.yaml", "may also declare db-c"]),
    # F4：與 init 路徑只差大小寫的既有項目（內容宣告別人，所以不會被跳過）。
    ("case-variant", {"DB-C.YAML": "tenants:\n  someone-else: {}\n"},
     ["init would write conf.d/db-c.yaml", "conf.d/DB-C.YAML",
      "differs only in case"]),
    # 具體提及（token）＋init 自有檔已存在 ⇒ 並存拒絕照舊。
    ("concrete-beside-own", {"team.yaml": "tenants:\n  db-a: {}\n"},
     ["conf.d/db-a.yaml (a path init writes) already exists",
      "conf.d/team.yaml may also declare tenant db-a"]),
    # 第 2 輪 F4：只差大小寫的是**上層目錄**（`kustomize/` 之於 `Kustomize/`）。
    ("case-variant-parent", {"../Kustomize/README.md": "theirs\n"},
     ["init would write kustomize", "Kustomize", "differs only in case"]),
]


@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry-run"])
@pytest.mark.parametrize("case,files,says", _REFUSALS,
                         ids=[c[0] for c in _REFUSALS])
def test_a_tree_init_cannot_safely_extend_is_refused(
        tmp_path, case, files, says, dry):
    out = _brownfield(tmp_path)
    if case == "case-variant-parent":
        import shutil
        shutil.rmtree(out / "kustomize")
    for rel, body in files.items():
        _place(out, rel, body)
    before = _snapshot(out)

    run = _run(out, RERUN_TENANTS, *(["--dry-run"] if dry else []))

    assert run.returncode == 1, (run.returncode, run.stderr[-800:])
    assert _snapshot(out) == before, "拒絕時不得寫入任何檔案"
    assert not (out / ".da-init.yaml").exists()
    assert "init refused" in run.stderr
    for phrase in says:
        assert phrase in run.stderr, run.stderr


# ── owner 裁決（2026-09-25，第 1 輪 F2 的另一半）：重寫 init 自有路徑時，那個
# 檔還宣告了本輪「沒要求」的租戶 ⇒ 拒絕（'drops'），--force 也一樣。
_OWN_WITH_EXTRA = "tenants:\n  db-a: {}\n  db-z:\n    x: \"1\"\n"


def _plan(base: Path, tenants: list):
    sys.path.insert(0, str(TOOL.parent))
    import init_project as ip
    return ip._plan_confd(
        {"ci": "github", "deploy": "kustomize", "rule_packs": ["mariadb"],
         "tenants": tenants, "namespace": "monitoring",
         "da_tools_image": ip.DA_TOOLS_IMAGE}, str(base))


def test_rewriting_an_own_path_that_declares_an_unrequested_tenant_plan(
        tmp_path):
    _place(tmp_path, "db-a.yaml", _OWN_WITH_EXTRA)
    plan = _plan(tmp_path, ["db-a"])
    drops = [c for c in plan.conflicts if c.kind == "drops"]
    assert [(c.tenant, c.files, c.detail) for c in drops] == [
        ("db-a", ["conf.d/db-a.yaml"], "db-z")], plan.conflicts


@pytest.mark.parametrize("extra", [[], ["--dry-run"], ["--force"]],
                         ids=["run", "dry-run", "force"])
def test_rewriting_an_own_path_that_declares_an_unrequested_tenant_cli(
        tmp_path, extra):
    out = tmp_path / "repo"
    if extra == ["--force"]:
        assert _run(out, "db-a").returncode == 0      # 已初始化（有 marker）
    _place(out, "db-a.yaml", _OWN_WITH_EXTRA)
    before = _snapshot(out)

    run = _run(out, "db-a", *extra)

    assert run.returncode == 1, (run.returncode, run.stderr[-800:])
    assert _snapshot(out) == before, "拒絕時不得寫入任何檔案"
    assert "init would rewrite conf.d/db-a.yaml" in run.stderr
    assert "also declares db-z, which this run was not asked for" in run.stderr
    assert "conf.d/db-z.yaml" in run.stderr and "--tenants" in run.stderr


def test_the_tenants_an_own_path_declares_are_yaml_v3_s_reading(tmp_path):
    """ADR-036 §2：自有檔宣告了哪些租戶取自 parse-tree。TAB 分隔 PyYAML 讀不了
    （先前因此「列不出所有 key」而拒絕），yaml.v3 照讀：只宣告 db-a 就照常
    重寫，另宣告 db-z 就是 'drops' 拒絕。"""
    out = tmp_path / "repo"
    own = _place(out, "db-a.yaml", "tenants:\n  db-a: {}\nnote:\t1\n")
    run = _run(out, "db-a", "--force")   # 沒有 marker：覆寫要 --force（issue 1465）
    assert run.returncode == 0, run.stderr[-800:]
    # The hand-written top-level `note:` key is gone. Asserted on the key, not
    # the word: the rewritten stub's own comments may say "note" (#3778's
    # declared-key block for mariadb does).
    assert not [ln for ln in own.read_text(encoding="utf-8").splitlines()
                if ln.startswith("note:")]
    out2 = tmp_path / "repo2"
    _place(out2, "db-a.yaml", "tenants:\n  db-a: {}\n  db-z:\t{}\n")
    before = _snapshot(out2)
    run = _run(out2, "db-a")
    assert run.returncode == 1, run.stderr[-800:]
    assert _snapshot(out2) == before
    assert "also declares db-z, which this run was not asked for" in run.stderr


def test_an_own_path_declaring_only_its_tenant_is_rewritten_only_with_force(
        tmp_path):
    """對照組：只宣告 db-a 的 db-a.yaml 不構成 #1942 衝突——帶 `--force` 照常重寫。

    issue 1465 之前這支不帶 `--force` 就斷言重寫成功，等於把「沒有 marker 時
    手寫檔被靜默蓋掉」釘成契約；那一半改由 `test_init_project.py` 的
    `TestOwnershipLedger` 斷言拒絕。"""
    out = tmp_path / "repo"
    own = _place(out, "db-a.yaml", "tenants:\n  db-a: {}\n# HAND-EDIT\n")
    run = _run(out, "db-a", "--force")
    assert run.returncode == 0, run.stderr[-800:]
    assert "HAND-EDIT" not in own.read_text(encoding="utf-8")
    assert "init refused" not in run.stderr


def test_the_clobber_refusal_does_not_claim_a_second_declaration(tmp_path):
    """F2：db-z 只被宣告一次，訊息不得說「宣告了兩次、請合併」。"""
    out = _brownfield(tmp_path)
    _place(out, "db-a.yaml", "tenants:\n  db-a: {}\n  db-z: {}\n")
    run = _run(out, "db-a,db-z")
    assert run.returncode == 1, run.stderr[-800:]
    assert "twice" not in run.stderr and "merge them" not in run.stderr
    assert "db-z would be declared nowhere" in run.stderr
    assert "leave db-a out of --tenants" in run.stderr


def test_a_case_twin_of_the_output_dirs_conf_d_is_refused(tmp_path):
    """F4：`Conf.D/` 已存在、`conf.d/` 不存在——最後一層檔名比不出來。"""
    out = tmp_path / "repo"
    theirs = out / "Conf.D" / "db-x.yaml"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("tenants:\n  db-x: {}\n", encoding="utf-8")
    before = _snapshot(out)
    run = _run(out, "db-a")
    assert run.returncode == 1, run.stderr[-800:]
    assert _snapshot(out) == before
    assert "init would write conf.d" in run.stderr and "Conf.D" in run.stderr


def test_dry_run_leaves_the_skipped_carrier_out_and_says_why(tmp_path):
    out = _brownfield(tmp_path)
    _place(out, "db-c.yml", _ONE)
    before = _snapshot(out)

    run = _run(out, RERUN_TENANTS, "--dry-run")

    assert run.returncode == 0, run.stderr[-800:]
    assert _snapshot(out) == before
    listed = [ln.strip().split(" ")[0] for ln in run.stdout.splitlines()
              if ln.startswith("  conf.d/")]
    assert "conf.d/db-c.yaml" not in listed and "conf.d/db-a.yaml" in listed
    assert "db-c may already be declared by conf.d/db-c.yml" in run.stdout
    assert "db-c may already be declared by conf.d/db-c.yml" in run.stderr


def test_fresh_tree_is_unchanged(tmp_path):
    """對照組：全新目錄，每個租戶一份 init 自己的 `<t>.yaml`，沒有任何說明。"""
    out = tmp_path / "fresh"
    run = _run(out, RERUN_TENANTS)
    assert run.returncode == 0, run.stderr[-800:]
    conf = out / "conf.d"
    assert _confd_files(conf) == {"_defaults.yaml", "db-a.yaml", "db-b.yaml",
                                  "db-c.yaml"}
    for t in ("db-a", "db-b", "db-c"):
        assert _generated_tenant(conf, f"{t}.yaml") == [t]
    assert "NOTE: init_project" not in run.stderr
    assert "WARN: init_project" not in run.stderr
    marker = yaml.safe_load((out / ".da-init.yaml").read_text(encoding="utf-8"))
    assert marker["tenants"] == ["db-a", "db-b", "db-c"]
    assert "tenants_declared_by_existing_files" not in marker


def test_force_still_regenerates_inits_own_paths_but_not_the_customers(tmp_path):
    out = tmp_path / "repo"
    assert _run(out, "db-a").returncode == 0
    conf = out / "conf.d"
    own = [conf / "_defaults.yaml", conf / "db-a.yaml"]
    for f in own:
        f.write_text(f.read_text(encoding="utf-8") + "\n# HAND-EDIT\n",
                     encoding="utf-8")
    _place(out, "db-c.yml", _ONE)
    theirs = (conf / "db-c.yml").read_bytes()

    run = _run(out, "db-a,db-c", "--force")

    assert run.returncode == 0, run.stderr[-800:]
    for f in own:
        assert "HAND-EDIT" not in f.read_text(encoding="utf-8"), f.name
    assert (conf / "db-c.yml").read_bytes() == theirs
    assert not (conf / "db-c.yaml").exists()


def test_the_deploy_artifacts_name_the_customers_carrier(tmp_path):
    """kustomize 的 `files:` 列客戶的載體、不列沒寫的；marker 記下誰是客戶的。"""
    out = _brownfield(tmp_path)
    _place(out, "db-c.yml", _ONE)
    run = _rerun(out, RERUN_TENANTS, "--deploy", "kustomize")
    assert run.returncode == 0, run.stderr[-800:]
    kust = yaml.safe_load((out / "kustomize" / "base" / "kustomization.yaml")
                          .read_text(encoding="utf-8"))
    files = kust["configMapGenerator"][0]["files"]
    assert "db-c.yml" in files and "db-c.yaml" not in files
    assert "not in the kustomize ConfigMap" not in run.stderr
    marker = yaml.safe_load((out / ".da-init.yaml").read_text(encoding="utf-8"))
    assert marker["tenants"] == ["db-a", "db-b", "db-c"]
    assert marker["tenants_declared_by_existing_files"] == {
        "db-c": ["conf.d/db-c.yml"]}


def _kustomization(out: Path) -> dict:
    return yaml.safe_load((out / "kustomize" / "base" / "kustomization.yaml")
                          .read_text(encoding="utf-8"))


def test_a_nested_carrier_ships_under_a_path_encoded_key(tmp_path):
    """#4266 D′：子目錄裡 exporter 會讀的檔以 `key=path` 進 configMapGenerator，
    key 是把 `/` 寫成 `..` 的相對路徑，並帶上標記 literal；README 的 helm 指令
    加上 `thresholdConfig.pathEncoded=true`。（第一步曾在寫入前拒絕；更早只 WARN、
    子目錄租戶不在 ConfigMap 裡。）"""
    out = _brownfield(tmp_path)
    _place(out, "prod/db-c.yaml", _ONE)
    _place(out, "prod/_defaults.yaml", "defaults:\n  mysql_connections: 70\n")
    run = _rerun(out, RERUN_TENANTS, "--deploy", "kustomize")
    assert run.returncode == 0, run.stderr[-800:]
    gen = _kustomization(out)["configMapGenerator"][0]
    assert "prod..db-c.yaml=../../conf.d/prod/db-c.yaml" in gen["files"], gen
    assert "prod.._defaults.yaml=../../conf.d/prod/_defaults.yaml" in gen["files"], gen
    assert gen["literals"] == [".da-confd-encoding=path-v1"], gen
    readme = (out / "kustomize" / "base" / "README.md").read_text(encoding="utf-8")
    assert "--set thresholdConfig.pathEncoded=true" in readme
    assert not (out / "conf.d" / "db-c.yaml").exists()


def test_a_flat_tree_has_no_encoding(tmp_path):
    """必響對照組：沒有子目錄檔就沒有 `key=path`、沒有 literal、README 不提
    pathEncoded——與 #4266 之前的輸出相同。"""
    out = _brownfield(tmp_path)
    run = _rerun(out, RERUN_TENANTS, "--deploy", "kustomize")
    assert run.returncode == 0, run.stderr[-800:]
    gen = _kustomization(out)["configMapGenerator"][0]
    assert "literals" not in gen and not any("=" in f for f in gen["files"]), gen
    readme = (out / "kustomize" / "base" / "README.md").read_text(encoding="utf-8")
    assert "--set thresholdConfig.pathEncoded" not in readme


@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry-run"])
def test_a_path_that_cannot_be_an_encoded_key_is_refused(tmp_path, dry):
    """一段名稱以 `.` 結尾（`team./`）會讓 `team...x.yaml` 解不回原路徑：在任何
    寫入之前拒絕（rc 1、具名，`--dry-run` 也一樣）。"""
    out = _brownfield(tmp_path)
    _place(out, "team./db-c.yaml", _ONE)
    before = _snapshot(out)
    run = _rerun(out, RERUN_TENANTS, "--deploy", "kustomize",
                 *(["--dry-run"] if dry else []))
    assert run.returncode == 1, (run.returncode, run.stderr[-800:])
    assert "team./db-c.yaml" in run.stderr and "ends with" in run.stderr, run.stderr
    assert _snapshot(out) == before, "拒絕時不得寫入任何檔案"


def test_the_key_refusal_follows_the_cli_language(tmp_path):
    out = _brownfield(tmp_path)
    _place(out, "team./db-c.yaml", _ONE)
    run = _rerun(out, RERUN_TENANTS, lang="zh_TW.UTF-8")
    assert run.returncode == 1, (run.returncode, run.stderr[-800:])
    assert "init 拒絕執行" in run.stderr, run.stderr
    assert "路徑編碼" in run.stderr and "team./db-c.yaml" in run.stderr, run.stderr


def test_a_hidden_subdirectory_is_not_shipped(tmp_path):
    """exporter 的 walk 不進 `.` 開頭的目錄，那裡的檔誰都不讀，也不進 ConfigMap。"""
    out = _brownfield(tmp_path)
    _place(out, ".draft/db-c.yaml", _ONE)
    run = _rerun(out, RERUN_TENANTS, "--deploy", "kustomize")
    assert run.returncode == 0, run.stderr[-800:]
    gen = _kustomization(out)["configMapGenerator"][0]
    assert "literals" not in gen and not any(".draft" in f for f in gen["files"]), gen


def test_helm_values_do_not_skeleton_a_skipped_tenant(tmp_path):
    out = _brownfield(tmp_path)
    _place(out, "db-c.yml", _ONE)
    run = _rerun(out, RERUN_TENANTS, "--deploy", "helm")
    assert run.returncode == 0, run.stderr[-800:]
    text = (out / "environments" / "prod" / "values.yaml").read_text(
        encoding="utf-8")
    assert "conf.d/db-c.yaml" not in text
    assert "#   db-c: carry across from conf.d/db-c.yml" in text
    assert "#   db-a:" in text
    # 檔頭的填寫指示：刪掉 `tenants:` 後的 `{}`，再逐行刪掉 `# `（井號＋一個空白）
    _, _, block = text.partition("thresholdConfig:")
    lines = ["thresholdConfig:"] + [
        ln.replace("# ", "", 1) if ln.startswith("  #") else ln
        for ln in block.replace("tenants: {}", "tenants:").splitlines()]
    tenants = yaml.safe_load("\n".join(lines))["thresholdConfig"]["tenants"]
    assert set(tenants) == {"db-a", "db-b"}


def test_the_notices_follow_the_cli_language(tmp_path):
    out = _brownfield(tmp_path)
    _place(out, "db-c.yml", _ONE)
    run = _rerun(out, RERUN_TENANTS, lang="zh_TW.UTF-8")
    assert run.returncode == 0, run.stderr[-800:]
    assert "db-c 可能已由 conf.d/db-c.yml 宣告，未產生 conf.d/db-c.yaml" in run.stderr


# ---------------------------------------------------------------------------
# 本輪決策 D3：stderr 叫客戶跑的 `guard defaults-impact` 要照抄能用
# ---------------------------------------------------------------------------
# 上面只斷言「印了這條命令」。印了不等於能用：命令本身、它走的 dispatcher、
# 以及「該檔應出現在 Scanned files 裡」這句話，都要在真的 da-guard 上成立。
# 走客戶實際的路徑：`da-tools guard` → guard_dispatch.py → da-guard（以
# DA_GUARD_BINARY 指向這裡 build 的執行檔）。

import re  # noqa: E402
import shutil  # noqa: E402
from _go_build import go_build_argv  # noqa: E402  (#3425: 建置旗標的單一來源)

_APP = Path(REPO_ROOT) / "components" / "threshold-exporter" / "app"
_DISPATCH = Path(REPO_ROOT) / "scripts" / "tools" / "ops" / "guard_dispatch.py"
_HAS_GO = shutil.which("go") is not None
_REQUIRE_GO = os.environ.get("VIBE_REQUIRE_GO") == "1"
_GUARD_HINT = re.compile(r"`da-tools guard defaults-impact --config-dir ([^`]+)`")


def test_go_present_when_required_for_the_guard_hint():
    """Fail-closed：要求 go 的 job 裡缺 go，下面每一格都會靜默 skip。"""
    if _REQUIRE_GO:
        assert _HAS_GO, "VIBE_REQUIRE_GO=1 but `go` is not on PATH"


@pytest.fixture(scope="module")
def da_guard(tmp_path_factory):
    if not _HAS_GO:
        pytest.skip("go not on PATH: cannot build da-guard (VIBE_REQUIRE_GO=1 "
                    "turns this into a failure)")
    out = tmp_path_factory.mktemp("da-guard") / "da-guard"
    subprocess.run(go_build_argv(_APP, "./cmd/da-guard", out), check=True, timeout=600)
    return out


# `1a-007`（裸寫的租戶 key `007`）曾是 strict xfail：Go 端把它解成整數、
# 以 "7" 查不到 "007"，da-guard 整個 scope rc=2；issue 2118 修好後照常跑。
@pytest.mark.parametrize(
    "case,rel,body,tenant",
    [pytest.param(*c, id=c[0]) for c in _SKIP_CASES])
def test_the_printed_guard_command_runs_and_lists_the_file(
        tmp_path, da_guard, case, rel, body, tenant):
    out = _brownfield(tmp_path)
    _place(out, rel, body)
    run = _rerun(out, f"{BASE_TENANTS},{tenant}")
    assert run.returncode == 0, run.stderr[-800:]
    hint = _GUARD_HINT.search(run.stderr)
    assert hint, run.stderr

    guard = subprocess.run(
        [sys.executable, str(_DISPATCH), "defaults-impact",
         "--config-dir", hint.group(1)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=out, timeout=120,
        env=dict(os.environ, DA_GUARD_BINARY=str(da_guard)))
    report = guard.stdout + guard.stderr
    # 0：乾淨；3：exporter 讀不了某個檔——正是 init 叫客戶去驗的那件事；
    # 4：樹上有路由，da-guard 不判、交給產生器（#2904），exporter 的讀法照常
    # 列在 Scanned files。2 是 caller error：客戶照抄拿到的不是報告。
    assert guard.returncode in (0, 3, 4), report[-800:]
    assert Path(rel).name in report, report[-800:]
    if guard.returncode in (0, 4):
        assert "Scanned files" in report, report[-800:]
