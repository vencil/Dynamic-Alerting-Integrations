#!/usr/bin/env python3
"""bench_synth_tenants.py — deploy / remove `benchmark.sh --under-load` synthetic tenants.

ADR-042: the exporter reads conf.d from immutable, content-named ConfigMap
shards that `da-guard confd-split` produces and the chart mounts by the list
in its values. No ConfigMap can be patched in place, so the synthetic tenants
go in the way any configuration change does: into a conf.d tree, through the
one producer, onto the cluster as shards, and into the release.

inject:
  1. Read the shards the live Deployment mounts (its `config` volume).
  2. Copy --config-dir once to a scratch directory; both shard sets are
     made from this copy. A FIFO, socket or device, an absolute link, or a
     link that resolves outside the tree is refused (rc 2): what the copy
     would split could then differ from what was checked. Split it. Its shards must be exactly the
     live ones; otherwise the exporter is not serving that tree, and
     cleanup could not put back what is running. Refused, nothing written
     to the cluster.
  3. Refuse a tree that already declares any `synth-*` tenant (parse-tree
     says who declares what). Add one `synth-NNNN.yaml` per tenant
     (`tenants: {synth-NNNN: {...}}`) to the copy, split it again. A tree the copy does not read whole is confd-split's refusal
     (the exporter's own walk and verdict); a `synth-NNNN.yaml` already in
     the tree is refused here.
  4. Write --state-file (mode 0600: both shard lists, and the original
     shards' manifest and values as text) BEFORE the cluster is touched, so
     a cleanup trap knows what to put back if this process dies part way.
  5. Server-side apply the injected shards, `helm upgrade --reuse-values -f
     <values.yaml>`, and read the Deployment back.

cleanup: read what the Deployment mounts. The injected or the original
shards: apply the original shards again (the garbage collector may have
taken one), `helm upgrade --reuse-values --wait` with the original values,
read the Deployment back (must mount exactly the original shards).
Anything else: refused, nothing written (it was deployed after the
benchmark). Then delete the shards only the injected list named and check
they are gone.

Usage (from benchmark.sh):
  bench_synth_tenants.py inject  --config-dir D --tenants N --state-file F
  bench_synth_tenants.py cleanup --state-file F
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

_THIS_DIR = Path(__file__).resolve().parent
_REPO = _THIS_DIR.parent.parent
_TOOLS = _THIS_DIR.parent / "tools"
sys.path.insert(0, str(_TOOLS))
sys.path.insert(0, str(_TOOLS / "ops"))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_output import (  # noqa: E402  (#3981: the artifact entry — `cleanup` reads it back)
    OutputWriteError, exit_on_output_write_error, write_repo_artifact)
import _lib_engine  # noqa: E402  (#3611: helm runs through the engine layer)
import _lib_parse_tree  # noqa: E402  (ADR-036 §2: who declares a tenant is parse-tree's)
import guard_dispatch  # noqa: E402  (where da-guard is: the one resolution)
from _lib_kubectl import KubectlError, kubectl_run  # noqa: E402  (#3539)

# confd-split's defaults (its shards' namespace and name prefix) and the
# release `make component-deploy` installs.
NAMESPACE = "monitoring"
RELEASE = "threshold-exporter"
DEPLOYMENT = "threshold-exporter"
CONFIG_VOLUME = "config"
CHART = _REPO / "helm" / "threshold-exporter"
SYNTH_PREFIX = "synth-"
MAX_TENANTS = 2000
_KUBECTL_TIMEOUT_S = 120
_HELM_TIMEOUT_S = 300
_SPLIT_TIMEOUT_S = 300
_PARSE_TREE_TIMEOUT_S = 120


class Refused(Exception):
    """The run cannot go on; `rc` is its exit status (1: the tree or the
    cluster is not what a benchmark can run on; 2: a caller / environment
    error)."""

    def __init__(self, message: str, rc: int) -> None:
        super().__init__(message)
        self.rc = rc


def synth_tenant_name(i: int) -> str:
    return f"{SYNTH_PREFIX}{i:04d}"


def synth_thresholds(i: int) -> dict[str, str]:
    """Per-tenant thresholds; values spread so tenants are not identical."""
    return {
        "mysql_connection_usage_percent": str(50 + i % 50),
        "mysql_threads_running": str(20 + i % 40),
        "container_cpu": str(70 + i % 30),
        "container_memory": str(75 + i % 20),
    }


def build_synth_carriers(n: int) -> dict[str, str]:
    """`synth-NNNN.yaml` → YAML text declaring exactly that one tenant."""
    carriers = {}
    for i in range(n):
        name = synth_tenant_name(i)
        carriers[f"{name}.yaml"] = yaml.safe_dump(
            {"tenants": {name: synth_thresholds(i)}},
            default_flow_style=False, sort_keys=False)
    return carriers


def mounted_shards(deployment: dict) -> list[str]:
    """The ConfigMaps the Deployment's `config` volume projects, in order."""
    volumes = (((deployment.get("spec") or {}).get("template") or {})
               .get("spec") or {}).get("volumes") or []
    for vol in volumes:
        if isinstance(vol, dict) and vol.get("name") == CONFIG_VOLUME:
            sources = (vol.get("projected") or {}).get("sources")
            if not isinstance(sources, list):
                break
            return [s["configMap"]["name"] for s in sources
                    if isinstance(s, dict) and isinstance(s.get("configMap"), dict)
                    and isinstance(s["configMap"].get("name"), str)]
    raise Refused(
        f"deployment/{DEPLOYMENT} in {NAMESPACE} has no projected `{CONFIG_VOLUME}` "
        "volume: it was not deployed from ConfigMap shards (ADR-042); deploy it "
        "with `make component-deploy COMP=threshold-exporter ENV=local`", EXIT_CALLER_ERROR)


def shard_difference(live: list[str], want: list[str]) -> str:
    """'' when the two lists are the same; else one line naming the difference."""
    if live == want:
        return ""
    extra = [n for n in live if n not in want]
    missing = [n for n in want if n not in live]
    parts = []
    if extra:
        parts.append("mounted but not produced: " + ", ".join(extra))
    if missing:
        parts.append("produced but not mounted: " + ", ".join(missing))
    return "; ".join(parts) or "same shards in another order"


# ── the producer ────────────────────────────────────────────────────────


def split(config_dir: Path, out_dir: Path) -> dict:
    """`da-guard confd-split` (the one producer, as the deploy step runs it);
    its JSON line. rc 1 (the tree cannot ship) and rc 2 are Refused with
    confd-split's own message. da-guard is found as every Python reader
    finds it: `$DA_GUARD_BINARY`, then `$PATH` (`guard_dispatch`)."""
    exe = guard_dispatch.DISPATCHER.resolve_binary(None)
    if exe is None:
        raise Refused(guard_dispatch.DISPATCHER.binary_missing_message(None).strip()
                      + " (`make da-guard-build`; `make benchmark` points"
                      " DA_GUARD_BINARY at .build/da-guard)", EXIT_CALLER_ERROR)
    try:
        proc = subprocess.run([os.path.abspath(exe), "confd-split", "--config-dir",
                               str(config_dir), "--out-dir", str(out_dir)],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=_SPLIT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise Refused(f"confd-split of {config_dir} did not finish within "
                      f"{_SPLIT_TIMEOUT_S}s", EXIT_CALLER_ERROR) from None
    if proc.returncode != 0:
        why = proc.stderr.strip() or proc.stdout.strip() or "no message"
        raise Refused(f"confd-split of {config_dir} exited {proc.returncode}: {why}",
                      EXIT_VIOLATION if proc.returncode == 1 else EXIT_CALLER_ERROR)
    try:
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        if not isinstance(out.get("configmaps"), list):
            raise ValueError("no `configmaps` list")
    except (ValueError, IndexError, AttributeError) as exc:
        raise Refused(f"confd-split of {config_dir} printed no result line ({exc})",
                      EXIT_CALLER_ERROR) from None
    return out


def declared_synth_tenants(snapshot: Path, config_dir: Path) -> list[str]:
    """`synth-*` tenants *snapshot* (the copy of *config_dir*, named in the
    messages) already declares, each with its files. Who declares a tenant
    is parse-tree's answer (the exporter's reading), not a YAML load here. A
    tree whose tenant files cannot be told apart is Refused rc 2."""
    try:
        tree = _lib_parse_tree.load(snapshot, None, _PARSE_TREE_TIMEOUT_S)
        scope = _lib_parse_tree.tenant_scope(tree.entries, None, _PARSE_TREE_TIMEOUT_S)
    except _lib_parse_tree.ParseTreeError as exc:
        raise Refused(f"cannot read {config_dir} (da-guard parse-tree: {exc})",
                      EXIT_CALLER_ERROR) from None
    if scope.unknown:
        raise Refused(f"cannot tell which files of {config_dir} declare a tenant: "
                      + "; ".join(f"{u.file} ({u.kind})" for u in scope.unknown),
                      EXIT_CALLER_ERROR)
    declared: dict[str, set[str]] = {}
    for rel in scope.files:
        try:
            root = tree.node(rel)
        except _lib_parse_tree.FileUnreadable as exc:
            raise Refused(f"{config_dir / rel} cannot be read (da-guard parse-tree: "
                          f"{exc.kind}: {exc.message})", EXIT_CALLER_ERROR) from None
        tenants = root.get("tenants") if isinstance(root, dict) else None
        if isinstance(tenants, dict) and not _lib_parse_tree.is_scalar(tenants):
            for tenant in tenants:
                if isinstance(tenant, str) and tenant.startswith(SYNTH_PREFIX):
                    declared.setdefault(tenant, set()).add(rel)
    return [f"{t} (in {', '.join(sorted(declared[t]))})" for t in sorted(declared)]


def _copy_regular(src: str, dst: str) -> None:
    """`copytree`'s copy function: a regular file is copied; anything else
    (a FIFO, socket or device) is Refused. Copying one blocks or fails, and
    a stand-in for it would be a guess at how confd-split judges the name."""
    if not stat.S_ISREG(os.lstat(src).st_mode):
        raise Refused(f"{src} is not a regular file, directory or link (a FIFO, "
                      "socket or device); the benchmark copies the tree it splits "
                      "and cannot copy it — move it out of the tree", EXIT_CALLER_ERROR)
    shutil.copy2(src, dst)


def _links_leaving(tree: Path) -> list[str]:
    """The links in *tree* that are absolute or resolve outside it — their
    targets are not in the copy, so they could change between the two
    splits. Read from the copy itself: what is checked is what is split."""
    root = os.path.realpath(tree)
    leaving = []
    for directory, dirs, files in os.walk(tree):
        for name in dirs + files:
            path = os.path.join(directory, name)
            if not os.path.islink(path):
                continue
            rel = os.path.relpath(path, tree)
            if os.path.isabs(os.readlink(path)):
                leaving.append(f"{rel} (absolute)")
            elif os.path.commonpath([root, os.path.realpath(path)]) != root:
                leaving.append(f"{rel} (leaves the tree)")
    return sorted(leaving)


def snapshot_tree(config_dir: Path, tree: Path) -> None:
    """Copy *config_dir* to *tree* once: the original and the injected
    shards are both made from this copy, so an edit to *config_dir* during
    the run cannot reach the cluster unchecked. A link whose target is not
    in the copy would let one through: Refused (rc 2), as is a FIFO, socket
    or device."""
    # Links are copied as links, not followed: a followed directory link
    # would add files the exporter's walk does not read.
    shutil.copytree(config_dir, tree, symlinks=True, copy_function=_copy_regular)
    leaving = _links_leaving(tree)
    if leaving:
        raise Refused(f"{config_dir} has links whose target is not in the tree: "
                      f"{', '.join(leaving)}; the benchmark splits a copy of the tree "
                      "twice and such a target could change between the two — "
                      "replace them with the files or with links inside the tree",
                      EXIT_CALLER_ERROR)
    # The copy keeps the source's mode; a read-only conf.d (0555) would make
    # the scratch root unwritable for the carriers. Only the scratch root is
    # changed — the carriers are written into it, not into its directories.
    tree.chmod(tree.stat().st_mode | 0o700)


def add_carriers(tree: Path, n: int, config_dir: Path) -> list[str]:
    """Add the synthetic carriers to *tree* (the copy of *config_dir*);
    their names."""
    carriers = build_synth_carriers(n)
    for name, text in carriers.items():
        try:
            with open(tree / name, "x", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        except FileExistsError:
            raise Refused(f"{config_dir / name} already exists; a synthetic tenant "
                          "file is never part of a tree the benchmark starts from",
                          EXIT_VIOLATION) from None
    return sorted(carriers)


# ── the cluster ─────────────────────────────────────────────────────────


def _kubectl(args: list[str]) -> str:
    # #3539: started by _lib_kubectl — KubectlError when kubectl is not on
    # PATH, cannot be started or does not finish in time.
    proc = kubectl_run(args[0], args[1:], timeout=_KUBECTL_TIMEOUT_S,
                       what=f"`kubectl {' '.join(args[:3])}`")
    if proc.returncode != 0:
        raise RuntimeError(
            f"kubectl {' '.join(args)} failed (rc={proc.returncode}): "
            f"{proc.stderr.strip()}")
    return proc.stdout


def live_shards() -> list[str]:
    return mounted_shards(json.loads(_kubectl(
        ["get", "deployment", DEPLOYMENT, "-n", NAMESPACE, "-o", "json"])))


def deploy(shard_dir: Path) -> None:
    """Apply *shard_dir*'s shards, then point the release at them. helm is
    found before the first cluster write: without it nothing is applied."""
    located = _lib_engine.locate("helm")
    if isinstance(located, _lib_engine.NoVerdict):
        raise RuntimeError(located.reason)
    _kubectl(["apply", "--server-side", "-n", NAMESPACE,
              "-f", str(shard_dir / "configmaps.yaml")])
    # --reuse-values: the release keeps its environment overlay; only the
    # shard list (and what confd-split sets beside it) changes.
    result = _lib_engine.run(
        located, "upgrade",
        ["upgrade", RELEASE, str(CHART), "-n", NAMESPACE, "--reuse-values",
         "-f", str(shard_dir / "values.yaml"), "--wait", "--timeout",
         f"{_HELM_TIMEOUT_S - 30}s"],
        timeout=_HELM_TIMEOUT_S, no_stdin=True)
    if isinstance(result, _lib_engine.NoVerdict):
        raise RuntimeError(result.reason + (f": {result.detail}" if result.detail else ""))


def existing_configmaps(names: list[str]) -> list[str]:
    if not names:
        return []
    out = _kubectl(["get", "configmap", *names, "-n", NAMESPACE,
                    "--ignore-not-found", "-o", "name"])
    return sorted(line.split("/", 1)[-1] for line in out.split() if line)


# ── commands ────────────────────────────────────────────────────────────


def cmd_inject(config_dir: Path, n: int, state_file: Path) -> int:
    if not config_dir.is_dir():
        raise Refused(f"--config-dir {config_dir} is not a directory", EXIT_CALLER_ERROR)
    live = live_shards()
    with tempfile.TemporaryDirectory(prefix="bench-synth-") as scratch:
        work = Path(scratch)
        snapshot_tree(config_dir, work / "tree")
        original = split(work / "tree", work / "original")
        diff = shard_difference(live, original["configmaps"])
        if diff:
            raise Refused(
                f"deployment/{DEPLOYMENT} does not serve {config_dir} ({diff}). Deploy "
                "that tree first (make component-deploy), or point --config-dir at the "
                "tree that is deployed; if a previous benchmark left synthetic tenants "
                "behind, run its cleanup", EXIT_VIOLATION)
        leftover = declared_synth_tenants(work / "tree", config_dir)
        if leftover:
            raise Refused(
                f"{config_dir} already declares synthetic tenants: {'; '.join(leftover)}. "
                "A benchmark measures its own synthetic tenants on top of a tree "
                "without any; remove them (or run the cleanup of the benchmark that "
                "left them) first", EXIT_VIOLATION)
        synth = add_carriers(work / "tree", n, config_dir)
        injected = split(work / "tree", work / "injected")
        state = {
            "tenants": n,
            "original": original["configmaps"],
            "injected": injected["configmaps"],
            "original_configmaps_yaml": (work / "original" / "configmaps.yaml").read_text(
                encoding="utf-8"),
            "original_values_yaml": (work / "original" / "values.yaml").read_text(
                encoding="utf-8"),
        }
        # Written BEFORE the cluster is touched: a cleanup trap still knows
        # what to put back if the apply lands and this process dies.
        # 0600: it holds the deployed configuration (routing, webhook URLs).
        write_repo_artifact(state_file, json.dumps(state, indent=2) + "\n",
                            flag="--state-file", mode=0o600)
        deploy(work / "injected")
    diff = shard_difference(live_shards(), injected["configmaps"])
    if diff:
        print(f"ERROR: after the upgrade deployment/{DEPLOYMENT} does not mount the "
              f"injected shards ({diff})", file=sys.stderr)
        return EXIT_VIOLATION
    print(f"Injected {n} synthetic tenants ({synth[0]} .. {synth[-1]}) as "
          f"{len(injected['configmaps'])} shards")
    return EXIT_OK


def cmd_cleanup(state_file: Path) -> int:
    state = json.loads(state_file.read_text(encoding="utf-8"))
    original, injected = state["original"], state["injected"]
    # What is mounted now decides whether cleanup may write. The injected or
    # the original shards: the benchmark's own states — roll the original
    # out. Even when the spec already names the original shards it is rolled
    # out again: the spec says nothing about the rollout (an earlier
    # cleanup's `helm --wait` may have timed out with the old pods still
    # serving the injected shards), and `--wait` does. Anything else was
    # deployed after the benchmark; putting the recorded original back would
    # overwrite it. Refused, nothing written, state kept.
    live = live_shards()
    if live not in (original, injected):
        print(f"ERROR: deployment/{DEPLOYMENT} mounts neither the injected nor "
              f"the original shards ({shard_difference(live, injected)}); "
              "something was deployed after the benchmark, and restoring "
              f"{state_file} would overwrite it. Nothing was changed; delete "
              "the synthetic tenant shards by hand: "
              + ", ".join(sorted(set(injected) - set(original))), file=sys.stderr)
        return EXIT_VIOLATION
    with tempfile.TemporaryDirectory(prefix="bench-synth-") as scratch:
        work = Path(scratch)
        for name in ("configmaps", "values"):
            with open(work / f"{name}.yaml", "w", encoding="utf-8", newline="\n") as fh:
                fh.write(state[f"original_{name}_yaml"])
        deploy(work)
    diff = shard_difference(live_shards(), original)
    if diff:
        print(f"ERROR: after cleanup deployment/{DEPLOYMENT} does not mount the "
              f"original shards ({diff})", file=sys.stderr)
        return EXIT_VIOLATION
    only_injected = sorted(set(injected) - set(original))
    if only_injected:
        _kubectl(["delete", "configmap", *only_injected, "-n", NAMESPACE,
                  "--ignore-not-found"])
    left = existing_configmaps(only_injected)
    if left:
        print(f"ERROR: {len(left)} synthetic tenant shard(s) are still in "
              f"{NAMESPACE} after cleanup: {', '.join(left)}", file=sys.stderr)
        return EXIT_VIOLATION
    print(f"Restored the original {len(original)} shards; removed "
          f"{len(only_injected)} synthetic tenant shards")
    return EXIT_OK


@exit_on_output_write_error
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deploy / remove benchmark synthetic tenants as ADR-042 "
                    "ConfigMap shards (one synth-NNNN.yaml per tenant).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_inj = sub.add_parser("inject", help="deploy --config-dir plus N synthetic tenants")
    p_inj.add_argument("--config-dir", type=Path, required=True,
                       help="the conf.d tree the cluster runs now")
    p_inj.add_argument("--tenants", type=int, required=True)
    p_inj.add_argument("--state-file", type=Path, required=True,
                       help="where to record what cleanup puts back")
    p_cln = sub.add_parser("cleanup", help="redeploy the original shards")
    p_cln.add_argument("--state-file", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        if args.cmd == "inject":
            if not 1 <= args.tenants <= MAX_TENANTS:
                print(f"ERROR: --tenants must be 1..{MAX_TENANTS}",
                      file=sys.stderr)
                return EXIT_CALLER_ERROR
            return cmd_inject(args.config_dir, args.tenants, args.state_file)
        return cmd_cleanup(args.state_file)
    except OutputWriteError:
        raise  # the decorator's one line, control characters escaped (#1538)
    except Refused as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return exc.rc
    except (RuntimeError, OSError, ValueError, KeyError, KubectlError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
