"""What the existing conf.d/ already declares (#1942), read through
`da-guard parse-tree`, and how init reports the carriers it skips and the
conflicts it refuses.
"""
from __future__ import annotations

import os
import sys
from typing import NamedTuple, Optional

from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (str(_THIS_DIR), str(_THIS_DIR.parent)):  # flat image / repo layout
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _lib_exitcodes import EXIT_VIOLATION  # noqa: E402
import _lib_parse_cache  # noqa: E402
import _lib_parse_tree  # noqa: E402
import _init_lang  # noqa: E402


# ============================================================
# conf.d ownership (#1942)
# ============================================================
#
# ⛔ init owns exactly two kinds of conf.d path: `conf.d/_defaults.yaml` and
# `conf.d/<tenant>.yaml`, both at the conf.d ROOT, spelled exactly so. Before
# #1942 it wrote them without looking at what else conf.d held, and the only
# gate was the `.da-init.yaml` marker — which a repo that was never initialised
# does not have. So on an existing conf.d a customer's `db-c.yml`, `DB-C.YAML`
# or a multi-tenant `team.yaml` got a second carrier for the same tenant beside
# it, rc 0, zero stderr lines, and the exporter then refused the WHOLE tree
# (`duplicate tenant ID "db-c"`, tenants=0). A customer `_defaults.yml` got a
# `_defaults.yaml` beside it, which the exporter reads instead — the
# customer's defaults went dead in silence.
#
# The rule (owner ruling C on #1942, option 3 after three rounds of blind
# review), same shape as #1357's root `.gitlab-ci.yml`: a carrier init did not
# write is never rewritten.
#   * a tenant some OTHER file POSSIBLY mentions → skip it, say so, rc 0;
#   * a root defaults carrier in another spelling → skip `_defaults.yaml`, same;
#   * init's own path already exists while another file CONCRETELY mentions
#     the same tenant (a key or token, not "cannot read it through"), init
#     would overwrite a file that mentions another requested tenant, or a
#     path it would write has a case-only twin → refuse, rc 1, nothing
#     written. A file init cannot read through beside an existing own path
#     is named, not refused (see `_plan_confd`).
#
# ⛔ init does NOT decide in Python how a YAML file reads. Two rounds tried a
# mirror of the exporter's decode and then a strict whitelist around it, and
# each blind review found new inputs where PyYAML and yaml.v3 disagree; a text
# search for the id over every decoding replaced them. Since ADR-036 §2
# (#2906) the question "which tenants does this file declare" is `da-guard
# parse-tree`'s (`_ConfdTree`, `_mentions`): yaml.v3 itself reads the file,
# so the answer is the exporter's reading, not an approximation of it. A tree
# with a file parse-tree cannot read (its closed list: a syntax error, a
# duplicate key, a disallowed tag, a non-UTF-8 encoding …), or any other path
# Go names, is refused before any write (#3206: `_ConfdTree`, every such path
# named, exit 2) — it used to be "(d)": a file that may name anyone, every
# requested tenant left alone. `_mentions` keeps the (d) answer for one file
# read on its own (file mode), outside a tree.
#
# ⛔ The mention is decided by CONTENT, never by the filename: `team.yaml`
# declares db-c while named nothing like it.


class _ConfdTree:
    """conf.d as `da-guard parse-tree` reads it (ADR-036 §2, #2906): which
    files a reader selects, and each one's content as yaml.v3 reads it —
    the only source of "who declares which tenant" for init. An absent
    conf.d is an empty tree (nothing to read, no da-guard asked)."""

    def __init__(self, conf_dir: Path) -> None:
        self.conf_dir = conf_dir
        # The run's index, through the reader: a tree Go names paths on ends
        # the run here, before init writes anything (#3206).
        self.tree = (_lib_parse_cache.ConfdReader(conf_dir, timeout=_PARSE_TREE_TIMEOUT_S).tree()
                     if conf_dir.is_dir() else None)

    def listing(self) -> "Optional[_lib_parse_tree.Listing]":
        """This document's per-path index (Go's `role`), None for an absent
        conf.d — the snapshot every question about which files there are is
        asked of (#3206: no second walk)."""
        return (None if self.tree is None
                else _lib_parse_tree.listing_of(self.tree, self.conf_dir))

    def files(self) -> list[str]:
        """Every file parse-tree selects, conf.d-relative, sorted."""
        return sorted(self.tree.selected) if self.tree is not None else []

    def tenant_scope(self) -> "_lib_parse_tree.TenantScope":
        """The tenant files and what may hide one, from this document's
        entries (`_lib_parse_tree.tenant_scope`); empty for an absent conf.d."""
        if self.tree is None:
            return _lib_parse_tree.TenantScope((), ())
        return _lib_parse_tree.tenant_scope(self.tree.entries, None, _PARSE_TREE_TIMEOUT_S)

    def root_defaults(self) -> list[str]:
        """The root's defaults carriers in every spelling parse-tree saw —
        the one it selects and any it does not (`not_read`): the root's
        config files Go classes `defaults` (#3206)."""
        if self.tree is None:
            return []
        return sorted(e.path for e in self.tree.entries
                      if "/" not in e.path and e.config_file and e.cls == "defaults")

    def declared(self, rel: str) -> "set[str]":
        """The tenants rel's `tenants:` mapping declares. Every file of the
        tree is one parse-tree read: a tree with one it cannot read refused
        the run in `__init__` (#3206)."""
        tenants = self.tree.node(rel).get("tenants")
        if isinstance(tenants, dict) and not _lib_parse_tree.is_scalar(tenants):
            return set(tenants)
        return set()


_PARSE_TREE_TIMEOUT_S = 600


def _possible_mentions(path: Path, requested: list[str],
                       root: Optional[Path] = None) -> set[str]:
    """The requested tenants `path` could declare (#1942); `_mentions` with
    the (d) reason dropped."""
    return _mentions(path, requested, root)[0]


def _mentions(path: Path, requested: list[str],
              root: Optional[Path] = None) -> tuple[set[str], str]:
    """(the requested tenants `path` declares, why it is (d)).

    ADR-036 §2 (#2906): what a file declares is `da-guard parse-tree`'s
    answer — the keys of its `tenants:` mapping as yaml.v3 reads them, the
    very reading the exporter's tenant scan makes — never a PyYAML parse or
    a text search. The file's bytes are read in parse-tree's file mode as
    the file at its path under *root* (default: its own directory).

    The second element is '' for that CONCRETE answer and the reason when
    parse-tree cannot read the file (a closed-list kind, a file that cannot
    be read at all): then the answer is (d), "every requested tenant" —
    every doubt counts as a mention, the cost is a tenant init leaves to the
    customer. The two are kept apart because they license different things:
    see the coexistence rule in `_plan_confd`.
    """
    root = path.parent if root is None else root
    rel = path.relative_to(root).as_posix()
    try:
        data = path.read_bytes()
    except OSError as exc:
        return set(requested), f'it cannot be read: {exc.strerror or exc}'
    try:
        tree = _lib_parse_tree.load_file(root, rel, data, None, _PARSE_TREE_TIMEOUT_S)
        node = tree.node(rel)
    except _lib_parse_tree.FileUnreadable as exc:
        return set(requested), (f"da-guard parse-tree cannot read it "
                                f"({exc.kind}: {exc.message})")
    tenants = node.get("tenants")
    if isinstance(tenants, dict) and not _lib_parse_tree.is_scalar(tenants):
        return set(tenants) & set(requested), ''
    return set(), ''



def _case_variants_along(out: Path, target: Path) -> list[tuple[str, str]]:
    """(planned, existing) for every level of `target` below `out` whose name
    has a case-only twin already on disk (#1942 F4).

    Walks from the output directory down: at each EXISTING directory on the
    way it asks whether an entry there differs from the next path component
    only in case — `Conf.D/` for `conf.d/`, `DB-C.YAML` for `db-c.yaml`.
    Descends only through components that exist under their exact name.
    ⛔ `next(os.walk(d))` is one directory's own listing (files, directories
    and dangling links alike), not a conf.d tenant scan. On a
    case-insensitive filesystem (macOS, Windows) the twin IS the path init
    would write — or write into — so the run is refused on every
    filesystem, which keeps the behaviour the same wherever it runs.
    """
    found: list[tuple[str, str]] = []
    here = out
    for part in target.relative_to(out).parts:
        if not here.is_dir():
            break
        try:
            _, dirnames, filenames = next(os.walk(here))
        except StopIteration:
            break
        want = part.lower()
        for name in sorted((*dirnames, *filenames)):
            if name != part and name.lower() == want:
                found.append(((here / part).relative_to(out).as_posix(),
                              (here / name).relative_to(out).as_posix()))
        here = here / part
    return found


class _Conflict(NamedTuple):
    """One reason the run is refused (rendered by `_conflict_message`)."""

    kind: str
    """'duplicate' | 'defaults' | 'clobber' | 'drops' | 'case' | 'shards'."""

    tenant: str
    """The tenant concerned ('' for defaults / case)."""

    files: list[str]
    """Output-relative POSIX paths, the first one init's own when relevant."""

    detail: str = ''
    """'clobber': the tenant whose init path would be overwritten; 'drops':
    the unrequested tenants it declares, comma-joined (never empty);
    'shards': da-guard confd-split's reasons, one per line."""


class _ConfdPlan(NamedTuple):
    """What this run will do to conf.d/, decided BEFORE any write."""

    generate: list[str]
    """Tenants whose `conf.d/<t>.yaml` this run writes, in `--tenants` order."""

    skipped: dict[str, list[str]]
    """Tenant -> the customer's files (output-relative POSIX) that possibly
    mention it."""

    defaults_carriers: list[str]
    """The customer's root defaults carriers in another spelling; non-empty
    means `_defaults.yaml` is NOT written."""

    conflicts: list[_Conflict]
    """Non-empty means the run is refused, before any write."""

    mentions: dict[str, list[str]]
    """Every tenant file (output-relative POSIX) -> the requested tenants it
    possibly mentions. The parity matrix asserts it covers what the
    exporter reads."""

    @property
    def write_defaults(self) -> bool:
        return not self.defaults_carriers


def _plan_notice_lines(plan: _ConfdPlan, is_zh: bool,
                       conf_dir: str = 'conf.d') -> list[str]:
    """One line per carrier this run leaves alone, in the run's language."""
    lines: list[str] = []
    if plan.defaults_carriers:
        carriers = ', '.join(plan.defaults_carriers)
        lines.append(
            f"平台預設已由 {carriers} 承載，未產生 conf.d/_defaults.yaml"
            if is_zh else
            f"platform defaults are already carried by {carriers} — "
            f"conf.d/_defaults.yaml was not generated")
    for t, files in plan.skipped.items():
        carriers = ', '.join(files)
        lines.append(
            f"{t} 可能已由 {carriers} 宣告，未產生 conf.d/{t}.yaml；init 不檢查 "
            f"exporter 能否讀取該檔——請用 `da-tools guard defaults-impact "
            f"--config-dir {conf_dir}` 確認（它以 exporter 的讀法掃描；該檔"
            f"應出現在 Scanned files 裡；exit 4 表示樹上有路由，交給 "
            f"`da-tools generate-routes --config-dir {conf_dir} --validate --strict` 判）"
            if is_zh else
            f"{t} may already be declared by {carriers} — conf.d/{t}.yaml was "
            f"not generated; init does not check whether the exporter can "
            f"read that file. Verify with `da-tools guard defaults-impact "
            f"--config-dir {conf_dir}` (it reads the tree the way the "
            f"exporter does; the file should be listed under Scanned files; "
            f"exit 4 means the tree holds routing, which "
            f"`da-tools generate-routes --config-dir {conf_dir} --validate --strict` judges)")
    return lines


def _report_plan(plan: _ConfdPlan, config: dict, conf_dir: str) -> None:
    """Name every carrier init left alone, on stderr. A customer file that
    mentions no requested tenant gets no line: init is not a validator."""
    is_zh = _init_lang.CLI_LANG == 'zh'
    notices = _plan_notice_lines(plan, is_zh, conf_dir)
    for line in notices:
        print(f"NOTE: init_project: {line}", file=sys.stderr)
    if notices:
        print("NOTE: init_project: " + (
            "init 不改寫非它產生的載體，上列檔案原封不動。" if is_zh else
            "init never rewrites a carrier it did not generate; the files "
            "above are left untouched."), file=sys.stderr)


def _conflict_row(c: _Conflict, is_zh: bool) -> str:
    """One refusal reason, with what to do about it."""
    if c.kind == 'duplicate':
        own, *others = c.files
        return (f"{own}（init 會寫入的路徑）已存在，而 {', '.join(others)} "
                f"可能也宣告了租戶 {c.tenant}；exporter 對同一租戶的兩份宣告"
                f"會拒收整棵樹。請只留一份（合併成一個檔案）後重跑。"
                if is_zh else
                f"{own} (a path init writes) already exists, and "
                f"{', '.join(others)} may also declare tenant {c.tenant}; the "
                f"exporter rejects a tree that declares a tenant twice. Keep "
                f"one of them (merge into one file) and re-run.")
    if c.kind == 'defaults':
        own, *others = c.files
        return (f"{own}（init 會寫入的路徑）與 {', '.join(others)} 並存於 "
                f"conf.d 根目錄；同一目錄只會讀其中一個預設載體。請合併成一個"
                f"檔案後重跑。"
                if is_zh else
                f"{own} (a path init writes) sits beside {', '.join(others)} "
                f"at the conf.d root; only one defaults carrier per directory "
                f"is read. Merge them into one file and re-run.")
    if c.kind == 'clobber':
        f = c.files[0]
        return (f"init 會覆寫 {f}（它是租戶 {c.detail} 的 init 路徑），但這個"
                f"檔可能也宣告了這次要求的租戶 {c.tenant}；覆寫後 {c.tenant} "
                f"將無處宣告。請把 {c.tenant} 的設定移到它自己的檔案，或從 "
                f"--tenants 拿掉 {c.detail}（init 就不會改寫 {f}），然後重跑。"
                if is_zh else
                f"init would overwrite {f} (its own path for tenant "
                f"{c.detail}), but that file may also declare {c.tenant}, "
                f"which this run was asked for; after the overwrite "
                f"{c.tenant} would be declared nowhere. Move {c.tenant}'s "
                f"entry into a file of its own, or leave {c.detail} out of "
                f"--tenants (so init does not rewrite {f}), then re-run.")
    if c.kind == 'drops':
        f = c.files[0]
        first = c.detail.split(', ')[0]
        return (f"init 會重寫 {f}（租戶 {c.tenant} 的 init 路徑），但它也宣告了"
                f"這次沒要求的 {c.detail}；重寫會讓 {c.detail} 的宣告消失。請把 "
                f"{c.detail} 移到各自的檔案（例如 conf.d/{first}.yaml）後再跑，"
                f"或把 {c.detail} 也加進 --tenants（若它本來就該由 init 產生）。"
                if is_zh else
                f"init would rewrite {f} (its own path for tenant {c.tenant}), "
                f"but that file also declares {c.detail}, which this run was "
                f"not asked for; the rewrite would make {c.detail}'s "
                f"declaration disappear. Move {c.detail} into a file of its own "
                f"(e.g. conf.d/{first}.yaml) and re-run, or add {c.detail} to "
                f"--tenants too (if init should generate it).")
    if c.kind == 'shards':
        # The reasons are da-guard confd-split's — not re-worded here.
        return (("`--deploy kustomize` 提交的是 conf.d 切成的 ConfigMap 分片"
                 "（子目錄的檔以路徑編碼的 key 放進分片，`/` 寫成 `..`）；"
                 "da-guard confd-split 不能切分這棵樹，請先修正下列項目：\n"
                 if is_zh else
                 "`--deploy kustomize` commits conf.d split into ConfigMap "
                 "shards (a file in a subdirectory under a path-encoded key, "
                 "`/` written `..`); da-guard confd-split cannot split this "
                 "tree — fix these first:\n")
                + c.detail)
    # 'case'
    own, existing = c.files
    return (f"init 會寫入 {own}，但同一層已有只差大小寫的 {existing}；在不分"
            f"大小寫的檔案系統（macOS、Windows）上兩者是同一個路徑，寫入會"
            f"落到（或覆蓋）它。請改名或移除 {existing} 後重跑。"
            if is_zh else
            f"init would write {own}, but {existing} already exists at that "
            f"level — a name that differs only in case. On a case-insensitive "
            f"filesystem (macOS, Windows) they are the same path, so the "
            f"write would land in (or overwrite) it. Rename or remove "
            f"{existing}, then re-run.")


def _conflict_message(plan: _ConfdPlan, is_zh: bool) -> str:
    """The refusal text: every reason, then what was (not) written."""
    head = ("⛔ init 拒絕執行：" if is_zh else "⛔ init refused:")
    rows = [f"  - {_conflict_row(c, is_zh)}" for c in plan.conflicts]
    tail = ("   未寫入任何檔案（含 .da-init.yaml）。" if is_zh else
            "   Nothing was written (including .da-init.yaml).")
    return '\n'.join([head, *rows, tail])


def _refuse_conflicts(plan: _ConfdPlan) -> None:
    """Exit EXIT_VIOLATION before any write when the plan has conflicts."""
    if not plan.conflicts:
        return
    print(_conflict_message(plan, _init_lang.CLI_LANG == 'zh'), file=sys.stderr)
    sys.exit(EXIT_VIOLATION)


__all__ = [
    '_ConfdPlan',
    '_ConfdTree',
    '_Conflict',
    '_PARSE_TREE_TIMEOUT_S',
    '_case_variants_along',
    '_conflict_message',
    '_plan_notice_lines',
    '_refuse_conflicts',
    '_report_plan',
]
