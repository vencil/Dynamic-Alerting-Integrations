"""`make configmap-assemble` 的閘門**兼產生器**：選檔、引用、產出都在這裡。

`configmap-assemble` 是客戶的部署步驟（`docs/integration/gitops-deployment.md`
教 `make configmap-assemble` → `kubectl apply`）。這支原本叫
`configmap_assemble_precheck.py`，只回答「擋不擋」；recipe 另外用兩個
`$(shell …)` 各自列舉一次要進 ConfigMap 的檔。**同一個問題三份列舉**，於是
三種失效各自成立（#1792 / #1796）。現在收攏成一份列舉、一個 producer。

⛔ 三個刻意的邊界（沿用，未變）：

1. **不重寫規則**——`validate_config` 的 `tenant_uniqueness`（#1577）已經在
   回答重複租戶那個問題，這支只消費它的裁決。量測與三態分類住在
   `_lib_tenant_uniqueness`，與 `assemble_config_dir`（另一個 producer，
   #1794）共用；**措辭不共用**，因為兩者拒絕的理由不同。
2. **不採用它的完整裁決**——那會讓客戶樹只要有任何一項無關違規就從「能部署」
   變成「不能部署」，是與本軸無關的迴歸。
3. **「量不到」不是「量了沒事」**——JSON 解不出來、那一項不在輸出裡、或它回的
   **不是**肯定的 `pass`（`tenant_uniqueness` 的 `warn` 逐字說「this is a limit
   on what was checked, not a clean result」），一律 `EXIT_CALLER_ERROR`。

⛔ 裁決的對象是**產物、不是那棵樹**，而產物帶得動整棵樹（#4266 D′）：ConfigMap
的 key 是平的，所以子目錄裡的設定檔以**路徑編碼的 key** 進去——相對路徑的 `/`
編成 `..`（`fin/us/_defaults.yaml` → `fin..us.._defaults.yaml`），另加標記 key
`.da-confd-encoding`。編碼規則與單射條件是 Go 的（`pkg/confdmount`，經
`da-guard confd-encode` 問；違反就 rc 1、逐條具名、什麼都不寫），exporter 以
`-config-decode-dir`（chart `thresholdConfig.pathEncoded`）在載入時解碼成真實目錄
樹。⚠️ 平的樹產出與以前**逐位元組相同**（沒有標記、沒有編碼）；只有樹上真的有
子目錄設定檔時才編碼。唯一性檢查讀的是解碼後的那棵樹（含子樹繼承）。

三個新軸：

- **#1792 大小寫**：列舉改用 exporter 自己的判定（#3206 起是 da-guard 的列檔，
  Go 的 `role`；大小寫不敏感），所以 `DB-A.YAML` 這種載體現在**會**進 ConfigMap。原本
  shell glob 的 `*.yaml` / `*.yml` 是 shell 用大小寫敏感的 fnmatch 比對
  readdir 的結果，與檔案系統折不折大小寫無關 ⇒ 那是**固定的丟棄**，每個平台
  都漏。既然兩份列舉合一，原本回報差集的那則 WARN 沒有對象了，一併刪除。
- **#1796 shell 解析**：`--from-file=` 引數改由 `subprocess.run([...])` 以
  argv list 交給 `kubectl`（`shell=False`），中間沒有任何一層會再解析一次
  檔名。`db b.yaml` 不再讓 `basename` 收到兩個引數而掉副檔名，
  `db-a (copy).yaml` 也不再把整條 recipe 炸成無法診斷的語法錯誤。⛔ 但
  「穿得過 shell」不等於「能當 key」——見 `_lib_confd.configmap_key_problem`
  （#1791 起與 `init_project` 共用，本檔 import 它）。
- **#1797 範例樹**：`CONFDIR` 的預設值指向本 repo 自帶的開發範例樹
  （`db-a` / `db-b`）。照文件的 CI 片段跑會把示範租戶 apply 上生產，所以
  這支對那棵樹**硬擋**，要明示 `ALLOW_SAMPLE_CONFDIR=1` 才放行。
  ⚠️ #4266 起，放行後的預設範例樹仍會被**子目錄擋**擋下（它有 `examples/`），
  所以那個 opt-in 對整棵範例樹已經組不出產物；平的範例子樹（例如
  `examples/` 本身）照舊可以。
  ⚠️ **這道擋是 per-checkout 不是 per-repo**，這是**揭露不是疏漏**：
  `SAMPLE_CONFIG_DIR` 由 `__file__` 推導，所以它守的是「跑這一份 script 的
  這一棵樹」。另一個 checkout／worktree 的同一份範例樹要**明示打出那條路徑**
  才碰得到，而那已經不是「照預設值跑」這個缺陷類別了。改用 git 收斂 repo
  identity 的代價更壞：客戶樹上未必有 `git`，而缺 `git` 時那道判定會**靜默
  放行**——一個只在測得到的地方才成立的守衛。

`--split-dir`（ADR-042）是第二種產物：同一棵樹切成多個 `immutable: true`、名稱
帶內容雜湊的 ConfigMap 加一份列出名稱的 helm values 片段；選檔、key、唯一性與
讀回都與單一 ConfigMap 共用同一條路，切片規則見 `plan_shards`。

⛔ 不自己重寫 kubectl 的 YAML 產生器：`kubectl` 本來就是這條 recipe 的既有
依賴，第二份產生器只會與它漂移。

⛔ **這支擋的是「產物不合法」，一律在寫出產物之前；它不是內容政策。**
檔名能不能當 key 由 `configmap_key_problem`（轉寫自 `IsConfigMapKey`）在
呼叫 kubectl 之前回答。它買到的是「一次列出全部」與「kubectl 從未被呼叫」，
兩者由 `TestFileNamesThatCannotBeConfigMapKeys` 釘住。本層不對 kubectl 的
訊息作任何宣稱。

⛔ 其餘幾面**不再逐層轉寫 kubectl 的 parser**，改成**讀回即將寫出的那份
manifest**（`kubectl` 的 stdout，`write_repo_artifact` 還沒發生）：
`measure_artifact` 把 manifest 的 key 集合與長度，和我方 `carriers`
的意圖對帳，總位元組也在**已 parse 的產物**上量。對帳問的是「產物是不是這棵樹」，kubectl 換 parser 也不影響。

⚠️ **量得到與量不到的界線**：`--config-dir` 底下**讀不到**的 config-named
entry（斷鏈 symlink、同名目錄）不會讓這支紅，但一定**逐個具名**在 stderr
——沉默地丟掉它，等於這支自己的 docstring 在講的那件事。

⚠️ **make 那一層還有一段不屬於本檔射程的展開**：`make configmap-assemble
CONFDIR=...` 的值由 make 自己遞迴展開，所以值裡的 `$(shell …)` 會在
export 之前就執行。那是 GNU make 對命令列變數的定義，makefile 內無法關掉；
recipe 這一側能做的（不讓 **shell** 再解析一次）已經做了——recipe 讀的是
`"$$CONFDIR"` 這個 shell 變數，不是被貼進命令文字的值。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import tempfile
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
_TOOLS = _THIS_DIR.parent / "tools"
sys.path.insert(0, str(_TOOLS))
import _lib_consumer_read  # noqa: E402  (ADR-036 §12: kubectl's own manifest, read kubectl's way)
import _lib_io  # noqa: E402
from _lib_validation import artifact_file_type, output_dir_type  # noqa: E402  (#3107 ④)
from _lib_kubectl import (  # noqa: E402  (#3539; the k8s limits, #3900)
    ANNOTATION_TOTAL_LIMIT_BYTES,
    ARGOCD_SSA_ANNOTATION,
    CONFIGMAP_DATA_LIMIT_BYTES,
    SERVER_SIDE_APPLY,
    KubectlError,
    configmap_data_overflow,
    kubectl_run,
)
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK,
    EXIT_VIOLATION,
    EXIT_CALLER_ERROR,
)
from _lib_confd import (  # noqa: E402
    config_listing,
    configmap_key_problem,
)
import _lib_tenant_uniqueness as tu  # noqa: E402

#: ⛔ Derived, never spelled out: this file is `<repo>/scripts/ops/<name>.py`.
_REPO_ROOT = Path(__file__).resolve().parents[2]

#: The development sample tree the `CONFDIR` default points at (#1797).
#: `db-a` / `db-b` are reference templates that ship in neither the chart nor
#: the image, so assembling them is never what a customer meant.
SAMPLE_CONFIG_DIR = _REPO_ROOT / "components" / "threshold-exporter" / "config" / "conf.d"

#: The escape hatch for the one caller who does mean it (docs, demos, this
#: repo's own tests).
ALLOW_SAMPLE_ENV = "ALLOW_SAMPLE_CONFDIR"

DEFAULT_OUTPUT = _REPO_ROOT / ".build" / "threshold-config.yaml"
DEFAULT_NAMESPACE = "monitoring"
DEFAULT_NAME = "threshold-config"

#: Bounded because `make configmap-assemble` is customer-run: an unbounded
#: wait there is a silent wedge with no output at all.
_KUBECTL_TIMEOUT_S = 120

# ── ConfigMap key legality (#1796) ───────────────────────────────────
#
# `configmap_key_problem` (transcribed from k8s `IsConfigMapKey`) now lives
# in `_lib_confd`, so `init_project`'s kustomize base (#1791) refuses the
# same names with the same predicate instead of a second copy.

#: What a ConfigMap's `data` may total, transcribed from k8s core validation
#: (`ValidateConfigMap`: `totalSize > core.MaxSecretSize` -> "may not exceed
#: 1048576 bytes"). ⛔ Summed over the VALUES, not over the manifest.
_MAX_CONFIGMAP_BYTES = CONFIGMAP_DATA_LIMIT_BYTES


# ── what the ARTIFACT has to say back (#1796, second half) ───────────
#
# `measure_artifact` below asks the question no parser change can move.
#
# ⛔ #4477: the artifact is applied SERVER-SIDE only. A client-side
# `kubectl apply -f` stores the whole object in the
# `last-applied-configuration` annotation, and k8s caps an object's
# annotations at a QUARTER of the data limit, checked first — a 400 KB tree
# died there on `metadata.annotations: Too long`, naming no file. So the
# manifest carries Argo CD's per-object server-side sync option
# (ARGOCD_SSA_ANNOTATION), and the instruction this step prints is
# `kubectl apply --server-side`.


def with_ssa_annotation(manifest: str) -> "str | None":
    """*manifest* (kubectl's one ConfigMap) with ARGOCD_SSA_ANNOTATION
    added under its top-level `metadata:`, or None when that line is not
    there exactly once. The result is read back by `measure_artifact`, which
    checks the annotation and every value, so an insertion that moved
    anything is refused there, not shipped."""
    lines = manifest.splitlines(keepends=True)
    at = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == "metadata:"]
    if len(at) != 1:
        return None
    key, value = ARGOCD_SSA_ANNOTATION
    lines.insert(at[0] + 1, f"  annotations:\n    {key}: {value}\n")
    return "".join(lines)


def ssa_annotation_problem(manifest: str) -> "str | None":
    """None when *manifest*, read the way kubectl reads it, is one object
    whose annotations hold ARGOCD_SSA_ANNOTATION; else what is wrong. The
    read-back of `with_ssa_annotation` (its values are `measure_artifact`'s
    to reconcile). Raises ConsumerReadError when the reader cannot run."""
    key, value = ARGOCD_SSA_ANNOTATION
    try:
        docs = _lib_consumer_read.kubernetes_text_documents(manifest)
    except _lib_consumer_read.InputRefused as exc:
        return f"kubectl's own reading refuses the annotated manifest: {exc}"
    meta = docs[0].get("metadata") if len(docs) == 1 else None
    notes = meta.get("annotations") if isinstance(meta, dict) else None
    if isinstance(notes, dict) and notes.get(key) == value:
        return None
    return f"the manifest does not carry the annotation {key}: {value}"


# ── split output: immutable, content-named ConfigMaps (ADR-042) ──────
#
# `--split-dir` writes the tree as several ConfigMaps instead of one, each
# `immutable: true` and named `<--name>-<hash of its keys and values>`, plus
# a helm values fragment listing those names. A reader mounts every one of
# them through a projected volume, so a new name is a new pod spec and the
# Deployment rolls. The single-ConfigMap `--output` stays until the chart
# reads the list (ADR-042: the two outputs coexist meanwhile).

#: The most one split ConfigMap's values may total: half the API server's
#: limit (ADR-042's first decision item), so a shard never sits at the edge of it. A file over
#: it is refused, since no split can make it fit.
SHARD_DATA_LIMIT_BYTES = CONFIGMAP_DATA_LIMIT_BYTES // 2

#: A key whose SHA-256, first 16 bits as a big-endian integer, is a multiple
#: of this ends a group of keys (ADR-042's second decision item): groups hold
#: this many files on average. Where a group ends depends on the keys alone;
#: size only decides whether `plan_shards` halves a group at its middle key.
#: Editing a file therefore renames only shards of its own group: its own,
#: and the others only when the edit changes how that group is halved.
SHARD_BOUNDARY_EVERY = 64

#: Hex digits of the content hash in a shard's name.
SHARD_HASH_HEX = 10

#: The label every split ConfigMap carries, its value the `--name` prefix:
#: what the deploy step selects the shards of one deployment by (ADR-042's seventh decision item).
SHARD_LABEL = "dynamic-alerting.io/config-shard"

#: The files `--split-dir` writes.
SPLIT_MANIFEST = "configmaps.yaml"
SPLIT_VALUES = "values.yaml"

#: A DNS-1123 subdomain (k8s `IsDNS1123Subdomain`): what an object's name
#: must be. Checked on the prefix, which the hash suffix keeps a subdomain.
_DNS1123_SUBDOMAIN = re.compile(
    r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*")
_DNS1123_SUBDOMAIN_MAX = 253

#: The most a label value holds (k8s `IsValidLabelValue`): the prefix is
#: also the SHARD_LABEL value, so it must fit there too.
_LABEL_VALUE_MAX = 63


def shard_name_problem(prefix: str) -> "str | None":
    """None when `<prefix>-<hash>` is a legal ConfigMap name, else why not."""
    full = len(prefix) + 1 + SHARD_HASH_HEX
    if not _DNS1123_SUBDOMAIN.fullmatch(prefix):
        return (f"--name {prefix!r} is not a DNS-1123 subdomain (lower-case "
                f"letters, digits, '-' and '.', starting and ending with a "
                f"letter or digit)")
    if len(prefix) > _LABEL_VALUE_MAX:
        return (f"--name {prefix!r} is {len(prefix)} characters; it is also the "
                f"value of the label {SHARD_LABEL}, which holds at most "
                f"{_LABEL_VALUE_MAX}")
    if full > _DNS1123_SUBDOMAIN_MAX:
        return (f"--name {prefix!r} makes shard names of {full} characters; "
                f"an object name holds at most {_DNS1123_SUBDOMAIN_MAX}")
    return None


def is_shard_boundary(key: str) -> bool:
    """Whether a group of keys ends after *key* (ADR-042's second decision item)."""
    head = hashlib.sha256(key.encode("utf-8")).digest()[:2]
    return int.from_bytes(head, "big") % SHARD_BOUNDARY_EVERY == 0


def plan_shards(sizes: "dict[str, int]", marker: "str | None" = None) -> "list[list[str]]":
    """The keys of each shard, in order, for values of *sizes* bytes by key.

    Keys are sorted and cut after every `is_shard_boundary` key; a group
    whose values total more than SHARD_DATA_LIMIT_BYTES is halved at its
    middle key, again until each half fits (a single key always ends it:
    the caller refuses a file over the limit first). *marker*, the path
    encoding's marker key, goes at the head of the first shard and nowhere
    else: a projected volume whose sources hold one key twice keeps one of
    them without a word, so it must be in exactly one."""
    keys = sorted(k for k in sizes if k != marker)
    groups: "list[list[str]]" = []
    current: "list[str]" = []
    for key in keys:
        current.append(key)
        if is_shard_boundary(key):
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    if marker is not None:
        groups = [[marker, *groups[0]], *groups[1:]] if groups else [[marker]]

    out: "list[list[str]]" = []

    def fit(group: "list[str]") -> None:
        if len(group) == 1 or sum(sizes[k] for k in group) <= SHARD_DATA_LIMIT_BYTES:
            out.append(group)
            return
        middle = len(group) // 2
        fit(group[:middle])
        fit(group[middle:])

    for group in groups:
        fit(group)
    return out


def shard_digest(values: "dict[str, bytes]") -> str:
    """The content hash naming a shard: SHA-256 over its keys and values in
    key order, each length-prefixed so no two different shards feed it the
    same bytes. Only content: the same files give the same name on every
    run, whatever the namespace or labels."""
    h = hashlib.sha256()
    for key in sorted(values):
        k = key.encode("utf-8")
        h.update(len(k).to_bytes(8, "big"))
        h.update(k)
        h.update(len(values[key]).to_bytes(8, "big"))
        h.update(values[key])
    return h.hexdigest()[:SHARD_HASH_HEX]


def with_shard_fields(manifest: str, prefix: str) -> "str | None":
    """*manifest* (kubectl's one ConfigMap) with the SHARD_LABEL label under
    its top-level `metadata:` and a top-level `immutable: true`, or None when
    that `metadata:` line is not there exactly once. Read back by
    `shard_fields_problem`, and its values by `measure_artifact`."""
    lines = manifest.splitlines(keepends=True)
    at = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == "metadata:"]
    if len(at) != 1:
        return None
    # Double-quoted: a prefix such as `n` or `on` is a boolean to kubectl's
    # YAML 1.1 reading, and a label value that is not a string is refused.
    lines.insert(at[0] + 1, f'  labels:\n    {SHARD_LABEL}: "{prefix}"\n')
    text = "".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    return text + "immutable: true\n"


def shard_fields_problem(manifest: str, name: str, prefix: str) -> "str | None":
    """None when *manifest*, read the way kubectl reads it, is one object
    named *name*, labelled SHARD_LABEL=*prefix* and `immutable: true`; else
    what is wrong. Raises ConsumerReadError when the reader cannot run."""
    try:
        docs = _lib_consumer_read.kubernetes_text_documents(manifest)
    except _lib_consumer_read.InputRefused as exc:
        return f"kubectl's own reading refuses the shard manifest: {exc}"
    if len(docs) != 1:
        return f"the shard manifest is {len(docs)} document(s), expected one ConfigMap"
    doc = docs[0]
    meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
    labels = meta.get("labels") if isinstance(meta.get("labels"), dict) else {}
    if meta.get("name") != name:
        return f"the shard manifest is named {meta.get('name')!r}, expected {name!r}"
    if labels.get(SHARD_LABEL) != prefix:
        return f"the shard {name} does not carry the label {SHARD_LABEL}: {prefix}"
    if doc.get("immutable") is not True:
        return f"the shard {name} is not `immutable: true`"
    return None


def values_fragment(names: "list[str]") -> str:
    """The helm values file listing the shards (ADR-042's fourth decision item). Each name is a
    double-quoted scalar, so every YAML reader reads the same string."""
    items = "".join(f'    - "{n}"\n' for n in names)
    return ("# Generated by the threshold-config assembler (ADR-042): the ConfigMaps\n"
            "# to mount. Apply the ConfigMaps first, then pass this file to\n"
            "# `helm upgrade -f`. Do not edit.\n"
            "thresholdConfig:\n"
            "  configMaps:\n"
            f"{items}")


def _carriers(config_dir: Path) -> dict[str, Path]:
    """The one enumeration: every config file the exporter reads, at any
    depth, by its conf.d-relative path (`/`-separated).

    ⛔ The whole tree (#4266 D′): a file below the top level ships under a
    path-encoded key (`_keys`), so nothing the exporter reads is left out.
    Until D′ this read the top level only and refused a tree that was not
    flat; before #4266 it printed a WARN and shipped without them.

    ⛔ The listing is the run's tree-mode index of the conf.d
    (`config_listing`, #3206): the exporter's own walk, name rules and
    per-path verdict (`role`) — case-insensitive extension (#1792),
    `.`-prefixed entries skipped (counting them made the empty-dir guard
    below pass for a `--config-dir` pointed at a repo root). This module
    keeps no name rule and no "is it a file" judgement of its own.

    ⛔ A tree Go names paths on never gets here (#3206): taking the listing
    is the run's fail-closed exit (`_lib_parse_cache.ConfdReader.tree`) —
    every such path named, exit 2, before anything is written. A dangling
    symlink or a directory called `db-x.yaml/` used to be a WARN and a
    ConfigMap one tenant short. Raises `_lib_parse_tree.ParseTreeError`
    (no usable da-guard, or a file name that is not UTF-8 anywhere in the
    tree).
    """
    listing = config_listing(config_dir)
    if listing is None:
        return {}
    return {e.path: config_dir / e.path for e in listing.entries if e.config_file}


class KeysRefused(Exception):
    """The carriers cannot be ConfigMap keys; `lines` names each one."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__("; ".join(lines))
        self.lines = lines


def _keys(carriers: dict[str, Path]) -> tuple[dict[str, str], dict[str, str]]:
    """(path -> ConfigMap key, the literal keys to add) for *carriers*.

    A flat tree: each file under its own name, no literal — the manifest is
    byte-identical to the one before #4266. A tree with a file below the top
    level: every path encoded by `da-guard confd-encode` (pkg/confdmount: `/`
    becomes `..`, refused when the set would not decode back to exactly these
    paths), plus the marker key the exporter's decoder reads. Raises
    `KeysRefused` naming every path that cannot be a key, and
    `_lib_parse_tree.ParseTreeError` when da-guard cannot answer.
    """
    rels = sorted(carriers)
    if not any("/" in r for r in rels):
        keys, literals = {r: r for r in rels}, {}
    else:
        from _lib_parse_tree import confd_encode  # lazy: runs da-guard
        enc = confd_encode(rels)
        if enc.problems:
            raise KeysRefused(list(enc.problems))
        keys, literals = dict(enc.keys), {enc.marker: enc.marker_value}
    # The k8s key rule on every key as it will be written (#1796): for an
    # encoded key Go's rules are stricter, so this answers only for flat ones.
    illegal = [f"{r!r}: {why}" for r in rels
               if (why := configmap_key_problem(keys[r])) is not None]
    if illegal:
        raise KeysRefused(illegal)
    return keys, literals


def measure_artifact(manifest: str, carriers: "dict[str, Path] | list[Path]",
                     literals: "dict[str, str] | None" = None,
                     ) -> tuple[list[str], dict[str, int]]:
    """Reconcile the manifest kubectl produced against the tree we asked for.

    Returns `(disagreements, bytes_per_key)`. A disagreement is a sentence
    naming one key; `bytes_per_key` is what the API server will SUM, read off
    the artifact rather than predicted from the tree.

    ⛔ Two independent sources, neither a model of kubectl's argument parser:
    what we meant (`carriers`, from `iterdir`) and what kubectl emitted (this
    YAML). Every way the argument can be mangled on the way in — the pflag
    CSV split on `,` and `"`, `ParseFileSource`'s split on `=`, whatever the
    next release adds — ends in the same place: a missing key, a key nobody
    asked for, or a value whose length is not the file's.

    ⚠️ It does NOT compare the value BYTES, only their count: that would
    assert a YAML round-trip through kubectl's emitter and kubectl's reading is
    the identity — and it is NOT. A length mismatch therefore has a second cause
    with nothing to do with the path; `main` names both.

    ⛔ **NOT GUARDED HERE.** `data`/`binaryData` coming back as a
    non-mapping, and a carrier vanishing before the `stat()` below, end in
    an `AttributeError` / `FileNotFoundError` traceback with no artifact
    written: "could not measure" wearing rc 1, the same code a measured
    disagreement uses.
    """
    # ADR-036 §12 (#3206): the manifest as `kubectl apply` will read it
    # (da-crdecode on stdin), not PyYAML. A refusal by that reading is a
    # disagreement (the artifact would not apply as this tree); no
    # da-crdecode raises ConsumerReadError with no stderr — "could not
    # measure", which `main` reports at rc 2.
    try:
        docs = _lib_consumer_read.kubernetes_text_documents(manifest)
    except _lib_consumer_read.ConsumerReadError as exc:
        if not isinstance(exc, _lib_consumer_read.InputRefused):
            raise
        return [f"kubectl's own reading refuses its output: {exc}: "
                + " | ".join(exc.stderr_lines)], {}
    if len(docs) != 1:   # each doc is an object: the reading's guarantee (#3426)
        return [f"kubectl's output is {len(docs)} document(s), expected one ConfigMap"], {}
    doc = docs[0]

    data = doc.get("data") or {}
    binary = doc.get("binaryData") or {}
    got: dict[str, int | None] = {}
    for key, value in data.items():
        got[str(key)] = (len(value.encode("utf-8"))
                         if isinstance(value, str) else None)
    for key, value in binary.items():
        try:
            got[str(key)] = len(_lib_consumer_read.binary_data_bytes(value))
        except ValueError:   # binascii.Error too; a non-string value as well
            got[str(key)] = None

    # *carriers*: key -> file (a list: each file under its own name).
    by_key = ({p.name: p for p in carriers} if isinstance(carriers, list)
              else carriers)
    want = {k: p.stat().st_size for k, p in by_key.items()}
    for k, v in (literals or {}).items():
        want[k] = len(v.encode("utf-8"))
    problems = []
    for name in sorted(set(want) - set(got)):
        problems.append(f"{name!r} is in {want[name]} bytes on disk but is "
                        f"ABSENT from the manifest — that tenant has no "
                        f"alerting")
    for name in sorted(set(got) - set(want)):
        problems.append(f"{name!r} is in the manifest but is not a carrier "
                        f"in --config-dir (nor the encoding marker)")
    for name in sorted(set(got) & set(want)):
        if got[name] is None:
            problems.append(f"{name!r} came back in a form this check cannot "
                            f"measure, so it was not verified")
        elif got[name] != want[name]:
            problems.append(f"{name!r} carries {got[name]} bytes in the "
                            f"manifest but holds {want[name]} on disk")
    return problems, {k: v for k, v in got.items() if v is not None}


def _forward(verdict: tu.Verdict) -> None:
    """Print the check's own details and hint. It knows more than we do."""
    for line in verdict.details:
        print(f"  {line}", file=sys.stderr)
    if verdict.action:
        print(f"  -> {verdict.action}", file=sys.stderr)


def _create_args(name: str, namespace: str, by_key: "dict[str, Path]",
                 literals: "dict[str, str]") -> "list[str]":
    """`kubectl create` arguments for one ConfigMap.

    ⛔ argv list, `shell=False`: every `--from-file=key=path` is ONE argv
    element, so nothing re-parses a file name. That is the whole of #1796 —
    a name holding a space, `(`, `` ` `` or `$( )` reaches kubectl byte for
    byte instead of being split, evaluated, or fed to `basename` as a second
    argument (which silently stripped the extension off the key)."""
    return [
        "configmap", name,
        *[f"--from-file={k}={p}" for k, p in sorted(by_key.items())],
        *[f"--from-literal={k}={v}" for k, v in sorted(literals.items())],
        "-n", namespace, "--dry-run=client", "-o", "yaml",
    ]


def _kubectl_unusable(exc: Exception, left: str) -> int:
    """kubectl gave no usable run: say so, and what is on disk (*left*)."""
    print(f"ERROR: {exc}\n"
          f"       This target builds the manifest with `kubectl create "
          f"configmap --dry-run=client` rather than hand-rolling a second "
          f"YAML generator, so a kubectl that runs is a hard prerequisite.\n"
          f"       Nothing was written, so {left}.\n"
          f"       -> do NOT `kubectl apply` that file on the strength "
          f"of this run; re-run this step until it succeeds.",
          file=sys.stderr)
    return EXIT_CALLER_ERROR


def _kubectl_failed(proc: "object") -> int:
    print(f"ERROR: `kubectl create configmap` failed (rc="
          f"{proc.returncode}). Its own message follows:", file=sys.stderr)
    for line in (proc.stderr or "(no stderr)").rstrip().splitlines():
        print(f"  {line}", file=sys.stderr)
    return EXIT_VIOLATION


def _print_disagreements(disagreements: "list[str]", n_carriers: int,
                         config_dir: Path) -> None:
    print(
        f"ERROR: the manifest `kubectl` produced does not match the "
        f"{n_carriers} carrier(s) in {config_dir}. Nothing was "
        f"written — applying it would deploy a ConfigMap that is not "
        f"this tree:",
        file=sys.stderr,
    )
    for line in disagreements:
        print(f"  {line}", file=sys.stderr)
    # ⛔ TWO causes, not one. A value holding U+0085 under a path with
    # none of those characters lands here too, and "move the tree"
    # reproduces the failure exactly.
    print(
        f"       Two different things land here:\n"
        f"       1) ARGUMENT layer — a `,`, a `\"` or an `=` in "
        f"--config-dir is enough: kubectl splits the --from-file value "
        f"(pflag CSV, then `key=path`) before it ever opens a file, so "
        f"a key goes missing or one nobody asked for appears.\n"
        f"       -> point --config-dir at a path holding none of those "
        f"characters, or copy the tree somewhere plainer.\n"
        f"       2) CONTENT layer — the key set is right and only a "
        f"LENGTH differs. Then the path is innocent and moving the tree "
        f"changes nothing: the value did not survive kubectl's YAML "
        f"emitter and kubectl's own reading byte for byte.\n"
        f"       -> diff the manifest's value against the file itself, "
        f"not the path: `kubectl create configmap ... --dry-run=client "
        f"-o yaml` and compare that key's value with the carrier.",
        file=sys.stderr)


def _left_in(paths: "list[Path]") -> str:
    """What a failed run left on disk at *paths* (nothing was written)."""
    there = [str(p) for p in paths if p.exists()]
    if not there:
        return "no " + " or ".join(str(p) for p in paths) + " was written"
    return (f"{', '.join(there)} was NOT touched: it still holds a PREVIOUS "
            f"run's output, which may be stale")


def _build_shards(args: argparse.Namespace, config_dir: Path,
                  carriers: "dict[str, Path]", plan: "list[list[str]]",
                  values: "dict[str, bytes]", snapshot: "dict[str, Path]",
                  literals: "dict[str, str]", left: str,
                  ) -> "tuple[list[str], list[str]] | int":
    """One kubectl-built, read-back manifest per planned shard, from the
    snapshot `assemble_split` hashed; an exit code at the first that fails."""
    prefix = args.name
    manifests: "list[str]" = []
    names: "list[str]" = []
    for group in plan:
        name = f"{prefix}-{shard_digest({k: values[k] for k in group})}"
        files = {k: snapshot[k] for k in group if k in snapshot}
        lits = {k: literals[k] for k in group if k in literals}
        try:
            proc = kubectl_run("create", _create_args(name, args.namespace, files, lits),
                               timeout=_KUBECTL_TIMEOUT_S,
                               what="`kubectl create configmap`")
        except KubectlError as exc:
            return _kubectl_unusable(exc, left)
        if proc.returncode != 0:
            return _kubectl_failed(proc)
        annotated = with_ssa_annotation(proc.stdout)
        manifest = None if annotated is None else with_shard_fields(annotated, prefix)
        if manifest is None:
            print(f"ERROR: kubectl's manifest for {name} has no single top-level "
                  f"`metadata:` line, so its label and annotation could not be "
                  f"added and nothing was written.", file=sys.stderr)
            return EXIT_VIOLATION
        try:
            disagreements, measured = measure_artifact(manifest, files, lits)
            notes = [ssa_annotation_problem(manifest),
                     shard_fields_problem(manifest, name, prefix)]
        except _lib_consumer_read.ConsumerReadError as exc:
            print(f"ERROR: cannot read kubectl's manifest the way kubectl does, so it "
                  f"was not measured and nothing was written: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        disagreements = [n for n in notes if n is not None] + disagreements
        total = sum(measured.values())
        if total > SHARD_DATA_LIMIT_BYTES:
            disagreements.append(f"the shard {name} carries {total} bytes, over "
                                 f"the {SHARD_DATA_LIMIT_BYTES} a shard may")
        if disagreements:
            _print_disagreements(disagreements, len(carriers), config_dir)
            return EXIT_VIOLATION
        manifests.append(manifest)
        names.append(name)
    return manifests, names


def assemble_split(args: argparse.Namespace, config_dir: Path,
                   carriers: "dict[str, Path]", keys: "dict[str, str]",
                   literals: "dict[str, str]") -> int:
    """`--split-dir` (ADR-042): the tree as immutable, content-named
    ConfigMaps of at most SHARD_DATA_LIMIT_BYTES each (`plan_shards`),
    written to `<split-dir>/configmaps.yaml`, and the values fragment
    listing them to `<split-dir>/values.yaml`. Each shard is built by
    kubectl and read back as the single ConfigMap is; both files are
    written only once every shard has passed, the manifest first."""
    split_dir = Path(args.split_dir)
    prefix = args.name
    problem = shard_name_problem(prefix)
    if problem is not None:
        print(f"ERROR: {problem}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    by_key = {keys[r]: p for r, p in carriers.items()}
    rel_of = {keys[r]: r for r in carriers}
    try:
        values = {k: p.read_bytes() for k, p in by_key.items()}
    except OSError as exc:
        print(f"ERROR: cannot read a carrier to size it: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    # ADR-042's first decision item: no split makes a file over the limit fit, so it is refused
    # here, every one named, before kubectl runs.
    big = sorted((rel_of[k], len(v)) for k, v in values.items()
                 if len(v) > SHARD_DATA_LIMIT_BYTES)
    if big:
        print(f"ERROR: {len(big)} file(s) in {config_dir} hold more than "
              f"{SHARD_DATA_LIMIT_BYTES} bytes, the most one split ConfigMap "
              f"carries (ADR-042), so no split can ship them:", file=sys.stderr)
        for rel, n in big:
            print(f"  {_lib_io.safe_label(rel)}: {n} bytes", file=sys.stderr)
        print("       -> a tenant file this size is a configuration error: "
              "split it, or move what it repeats into a `_defaults.yaml`.",
              file=sys.stderr)
        return EXIT_VIOLATION
    for k, v in literals.items():
        values[k] = v.encode("utf-8")

    marker = next(iter(literals), None)   # the path encoding's marker, if any
    plan = plan_shards({k: len(v) for k, v in values.items()}, marker)
    manifest_path = split_dir / SPLIT_MANIFEST
    values_path = split_dir / SPLIT_VALUES
    left = _left_in([manifest_path, values_path])
    # kubectl reads the bytes the names were hashed from, not the tree again:
    # a file edited between the two reads would otherwise ship under a name
    # that describes its old content (the read-back compares lengths only).
    with tempfile.TemporaryDirectory(prefix="da-split-") as snap_dir:
        snapshot: "dict[str, Path]" = {}
        try:
            for i, k in enumerate(sorted(by_key)):
                snapshot[k] = Path(snap_dir) / str(i)
                fd = os.open(snapshot[k], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(values[k])
        except OSError as exc:
            print(f"ERROR: cannot keep a private copy of the tree for kubectl, so "
                  f"nothing was written: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        built = _build_shards(args, config_dir, carriers, plan, values, snapshot,
                              literals, left)
    if isinstance(built, int):
        return built
    manifests, names = built
    joined = "---\n".join(manifests)
    # The file as `kubectl apply -f` reads it: every shard, in order, and
    # nothing else — a separator a value swallowed would merge two of them.
    try:
        docs = _lib_consumer_read.kubernetes_text_documents(joined)
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: kubectl's own reading refuses the joined manifest, so nothing "
              f"was written: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR if not isinstance(
            exc, _lib_consumer_read.InputRefused) else EXIT_VIOLATION
    read = [d.get("metadata", {}).get("name") if isinstance(d.get("metadata"), dict)
            else None for d in docs]
    if read != names:
        print(f"ERROR: the joined manifest reads as the ConfigMaps {read}, not the "
              f"{len(names)} built ({names}); nothing was written.", file=sys.stderr)
        return EXIT_VIOLATION

    try:
        # Both files are artifacts a reader must never see half of (#3107);
        # both are judged writable before either is written (#4250), and the
        # manifest goes first: values naming ConfigMaps the manifest lacks
        # would leave pods waiting for objects that never come.
        # The directory first, so a path blocking it is the one named.
        _lib_io.ensure_dir(split_dir, flag="--split-dir")
        _lib_io.write_repo_artifacts(
            [(manifest_path, joined, 0o600), (values_path, values_fragment(names), 0o600)],
            flag="--split-dir", atomic_only=True)
    except _lib_io.OutputWriteError as exc:
        print(f"ERROR: {_lib_io.safe_label(str(exc))}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    print(f"✓ {manifest_path} ({len(names)} immutable ConfigMap(s), "
          f"{len(carriers)} files, no duplicate tenant)\n"
          f"✓ {values_path} (thresholdConfig.configMaps)\n"
          f"  -> apply the ConfigMaps first: {SERVER_SIDE_APPLY} -f {manifest_path}\n"
          f"     then pass {values_path} to `helm upgrade -f`.\n"
          f"  ⚠️ The threshold-exporter chart does not read thresholdConfig.configMaps "
          f"yet (ADR-042); until it does, deploy the single ConfigMap of --output.")
    return EXIT_OK


def _named_dir(value: str) -> str:
    """`--split-dir` names a directory: an empty value (an unset variable)
    would write into the working directory, so it is refused (rc 2)."""
    if not value:
        raise argparse.ArgumentTypeError("an empty value names no directory")
    return value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Gate and build the threshold-config ConfigMap "
                    "(#1603 / #1792 / #1796 / #1797).")
    ap.add_argument("--config-dir", required=True,
                    help="conf.d directory the ConfigMap is assembled from")
    # #3107 ④: an artifact (owner 2026-10-24) — `-` and "" refused here.
    ap.add_argument("--output", default=None, type=artifact_file_type(),
                    help=f"where to write the manifest (default: {DEFAULT_OUTPUT})")
    ap.add_argument("--split-dir", default=None, type=output_dir_type(then=_named_dir),
                    help=f"write the tree as immutable, content-named ConfigMaps of "
                         f"at most {SHARD_DATA_LIMIT_BYTES} bytes each to "
                         f"<dir>/{SPLIT_MANIFEST}, and the helm values listing them to "
                         f"<dir>/{SPLIT_VALUES} (ADR-042); not with --output")
    ap.add_argument("--namespace", default=DEFAULT_NAMESPACE,
                    help=f"ConfigMap namespace (default: {DEFAULT_NAMESPACE})")
    ap.add_argument("--name", default=DEFAULT_NAME,
                    help=f"ConfigMap name (default: {DEFAULT_NAME})")
    args = ap.parse_args(argv)
    if args.split_dir is not None and args.output is not None:
        ap.error("--split-dir and --output are two different outputs; pass one")
    if args.output is None:
        args.output = str(DEFAULT_OUTPUT)

    config_dir = Path(args.config_dir)
    if not config_dir.is_dir():
        print(f"ERROR: config-dir not found: {config_dir}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # #1797. `resolve()` on BOTH sides so a symlink, a `./` prefix or a `..`
    # detour cannot walk around it.
    #
    # ⛔ SUBTREE, not equality. The question is "is this the repo's sample
    # material", and `examples/` — same tree, same demo tenants, one level
    # down — answered it `no` under equality and assembled seven reference
    # files with rc 0. Path equality is a spelling of the question, not the
    # question. `in .parents` is exact containment on the RESOLVED path, so a
    # sibling tree outside the repo that merely ends in the same components
    # (`…/threshold-exporter/config/conf.d`) is untouched.
    resolved = config_dir.resolve()
    sample = SAMPLE_CONFIG_DIR.resolve()
    if ((resolved == sample or sample in resolved.parents)
            and os.environ.get(ALLOW_SAMPLE_ENV) != "1"):
        print(
            f"ERROR: refusing to assemble the repo's DEVELOPMENT SAMPLE tree: "
            f"{resolved}\n"
            f"       (at or below {SAMPLE_CONFIG_DIR})\n"
            f"       That tree is this repo's demonstration material and the "
            f"built-in `CONFDIR` default. Its tenants are reference "
            f"templates — they ship in neither the chart nor the image, and "
            f"they are almost certainly not yours. (Naming them here would "
            f"be wrong for the subdirectories: `examples/` declares another "
            f"set entirely.) `kubectl apply` of this artifact REPLACES the "
            f"live "
            f"`{args.name}` with the samples.\n"
            f"       -> point the target at your own tree: "
            f"`make configmap-assemble CONFDIR=/path/to/your/conf.d`\n"
            f"       ⚠️ SCOPE, so this line is not read as more than it is: "
            f"the refusal is PER-CHECKOUT. `{SAMPLE_CONFIG_DIR}` is derived "
            f"from THIS script's own location, so a second checkout or "
            f"worktree of this repo holds a sample tree that this run will "
            f"NOT refuse — spelling that path out here is therefore a way "
            f"past this block, and a known boundary rather than an "
            f"oversight (the defect class is 'ran with the built-in "
            f"default', and that default always lands in this checkout).\n"
            f"       -> or, if assembling the samples really is the intent "
            f"(docs, demo, this repo's own tests): "
            f"`{ALLOW_SAMPLE_ENV}=1 make configmap-assemble` (the default "
            f"sample tree holds `examples/`, so its ConfigMap is path-encoded "
            f"and the exporter needs thresholdConfig.pathEncoded, #4266)",
            file=sys.stderr,
        )
        return EXIT_VIOLATION

    # The whole tree (#4266 D′): a file below the top level ships under a
    # path-encoded key (`_keys`).
    from _lib_parse_tree import ParseTreeError  # lazy: runs da-guard
    try:
        carriers = _carriers(config_dir)
    except ParseTreeError as exc:
        # #3206: the listing is da-guard's — no usable da-guard, or a name
        # it cannot carry (not UTF-8), is "not read", never an empty tree.
        print(f"ERROR: cannot read {config_dir} through `da-guard parse-tree` "
              f"(ADR-036): {_lib_io.safe_label(' '.join(str(exc).split()))}",
              file=sys.stderr)
        return EXIT_CALLER_ERROR

    if not carriers:
        print(
            f"ERROR: {config_dir} contains no config carrier — the ConfigMap "
            f"would be built with zero --from-file args. That is a "
            f"mis-pointed --config-dir far more often than an intentional "
            f"deploy.\n"
            f"       ⚠️ NOT a tenant-count policy: a dir holding only "
            f"`_defaults.yaml` is allowed, because the ConfigMap then "
            f"faithfully projects a platform that has no tenants yet. "
            f"Whether a tree SHOULD have tenants is validate_config's plane.",
            file=sys.stderr,
        )
        return EXIT_VIOLATION

    # #1796 / #4266 D′. Name them one by one, before kubectl runs.
    try:
        keys, literals = _keys(carriers)
    except KeysRefused as exc:
        print(
            f"ERROR: {len(exc.lines)} file(s) in {config_dir} cannot be a "
            f"ConfigMap key. A key must match `[-._a-zA-Z0-9]+` and be "
            f"neither `.` nor `..` (k8s.io/apimachinery `IsConfigMapKey`); a "
            f"file in a subdirectory ships under its path with `/` written "
            f"`..`, so no path segment may hold `..` or start or end with "
            f"`.`, the key is at most 253 bytes, and no two paths may differ "
            f"only in case (the exporter decodes the keys back into a tree, "
            f"#4266). No amount of quoting makes these work — rename them:",
            file=sys.stderr,
        )
        for line in exc.lines:
            print(f"  {line}", file=sys.stderr)
        print("       Leaving them out silently would delete those tenants "
              "from the ConfigMap behind a green light.", file=sys.stderr)
        return EXIT_VIOLATION
    except ParseTreeError as exc:
        print(f"ERROR: cannot encode the ConfigMap keys through `da-guard "
              f"confd-encode`: {_lib_io.safe_label(' '.join(str(exc).split()))}",
              file=sys.stderr)
        return EXIT_CALLER_ERROR
    by_key = {keys[r]: p for r, p in carriers.items()}

    # ⛔ Ask the question about the ARTIFACT: the tree the exporter will hold
    # once it decodes the ConfigMap — every carrier at its own path, so a
    # subtree `_defaults.yaml` applies where CI applies it.
    verdict = tu.verdict_for(carriers)

    if verdict.outcome == tu.DUPLICATE:
        print(f"ERROR: {tu.CHECK_NAME} failed — refusing to assemble a ConfigMap "
              f"the exporter would reject in full.", file=sys.stderr)
        _forward(verdict)
        return tu.EXIT_FOR[verdict.outcome]

    if verdict.outcome != tu.CLEAN:
        print(f"ERROR: {verdict.reason}", file=sys.stderr)
        _forward(verdict)
        print("       This is 'could not measure', NOT 'measured clean'.",
              file=sys.stderr)
        return tu.EXIT_FOR[verdict.outcome]

    if args.split_dir is not None:
        return assemble_split(args, config_dir, carriers, keys, literals)

    try:
        # #3539: started by _lib_kubectl, the one place that says whether
        # kubectl ran at all (not on PATH, not startable, out of time).
        proc = kubectl_run("create", _create_args(args.name, args.namespace, by_key, literals),
                           timeout=_KUBECTL_TIMEOUT_S, what="`kubectl create configmap`")
    except KubectlError as exc:
        # ⛔ Say what is ON DISK, not what we wish were. Nothing was written,
        # so a PREVIOUS run's `{args.output}` is still sitting there intact —
        # deliberately (see the write in `main`: a half file is worse than an
        # old one). The docs make assemble and `kubectl apply` two steps, so
        # an operator told the artifact was "not left behind" runs the second
        # step anyway and ships the OLD config believing it is this one.
        return _kubectl_unusable(exc, _left_in([Path(args.output)]))

    if proc.returncode != 0:
        return _kubectl_failed(proc)

    # ⛔ Read back the manifest we are ABOUT to write (`write_repo_artifact` is
    # further down, and never runs if this disagrees). Everything above this
    # line is an intention; this is the only place the artifact answers.
    try:
        manifest = with_ssa_annotation(proc.stdout)
        if manifest is None:
            print("ERROR: kubectl's manifest has no single top-level `metadata:` line, so "
                  f"the annotation {ARGOCD_SSA_ANNOTATION[0]} could not be added and nothing "
                  "was written.", file=sys.stderr)
            return EXIT_VIOLATION
        disagreements, measured = measure_artifact(manifest, by_key, literals)
        note = ssa_annotation_problem(manifest)
        if note is not None:
            disagreements = [note, *disagreements]
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: cannot read kubectl's manifest the way kubectl does, so it was "
              f"not measured and nothing was written: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if disagreements:
        _print_disagreements(disagreements, len(carriers), config_dir)
        return EXIT_VIOLATION

    # The size rule, asked of the artifact rather than predicted from the
    # tree: `kubectl create --dry-run=client` does not apply it, so without
    # this the refusal lands at `kubectl apply`, on the whole object, naming
    # no file.
    largest = configmap_data_overflow(measured)
    if largest is not None:
        print(
            f"ERROR: the manifest's values total {sum(measured.values())} bytes. k8s "
            f"`ValidateConfigMap` sums them and rejects anything over "
            f"{_MAX_CONFIGMAP_BYTES} bytes, so `kubectl apply` of this "
            f"artifact fails on the OBJECT and names no file — refuse here, "
            f"where the files can be named. Largest:",
            file=sys.stderr,
        )
        for name, n in largest:
            print(f"  {name!r}: {n} bytes", file=sys.stderr)
        # ⛔ Not "split it across ConfigMaps": the exporter reads ONE mount,
        # so a tree spread over several ConfigMaps is not one it can serve
        # (#4266: multi-ConfigMap sharding is not built).
        print(f"       -> shrink the carriers. The exporter reads one "
              f"ConfigMap, so a tree over this limit cannot be deployed "
              f"through this step (spreading it over several ConfigMaps is "
              f"not supported).", file=sys.stderr)
        return EXIT_VIOLATION

    output = Path(args.output)
    try:
        # #3107 risk 1 (owner 2026-10-24, B): the manifest is replaced
        # atomically — a half file is one `kubectl apply` would consume — so
        # it is an artifact: `-`, a device, a FIFO or a socket is refused
        # (rc 2), and the file ends 0600 (an existing one is tightened).
        _lib_io.check_repo_artifact(args.output, flag="--output")
        # The default lands in .build/, which a fresh clone lacks.
        _lib_io.ensure_dir(output.parent, flag="--output")
        # atomic_only: never the in-place fallback — a half manifest is the
        # thing this write exists to prevent (review of #3107).
        _lib_io.write_repo_artifact(args.output, manifest, flag="--output", mode=0o600,
                                    atomic_only=True)
    except _lib_io.OutputWriteError as exc:
        print(f"ERROR: {_lib_io.safe_label(str(exc))}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    nested = sum(1 for r in carriers if "/" in r)
    if nested:
        print(f"✓ {output} ({len(carriers)} files, {nested} in subdirectories "
              f"under path-encoded keys, no duplicate tenant)\n"
              f"  ⚠️ The exporter must decode this ConfigMap: the chart does by "
              f"default (thresholdConfig.pathEncoded); an exporter with it "
              f"turned off refuses the mount by name and keeps its previous "
              f"config.")
    else:
        print(f"✓ {output} ({len(carriers)} files, no duplicate tenant)")
    # #4477: the one supported way to apply it.
    print(f"  -> apply it server-side: {SERVER_SIDE_APPLY} -f {output}\n"
          f"     (a client-side `kubectl apply -f` is not supported: it fails on "
          f"`metadata.annotations: Too long` once the object passes "
          f"{ANNOTATION_TOTAL_LIMIT_BYTES} bytes; Argo CD reads the "
          f"{ARGOCD_SSA_ANNOTATION[0]} annotation the manifest carries)")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
