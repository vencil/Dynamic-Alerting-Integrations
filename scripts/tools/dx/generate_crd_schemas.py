#!/usr/bin/env python3
"""generate_crd_schemas.py — vendor the CRD JSON Schemas that the doc gate validates against.

`check_md_yaml_drift.py --check crd` holds every k8s object embedded in `docs/`
to the real CRD contract. That gate needs schemas, and where the schemas come
from is the whole design question, so it is answered here rather than inside the
gate:

* **Upstream CRD, not a catalog.** datreeio/CRDs-catalog is the tool-chain's
  usual answer and it is a DERIVED copy with holes — measured:
  ``monitoring.coreos.com/alertmanagerconfig_v1beta1.json`` is a 404 there, and
  v1beta1 is exactly what six blocks in `docs/` declare.
* **The complete CRD variant.** prometheus-operator ships the same CRD twice;
  ``example/prometheus-operator-crd/`` carries only v1alpha1 while
  ``-crd-full`` carries both. Pointing at the wrong one does not fail — it
  silently yields "no schema" for those six objects, which is why the gate
  treats a missing schema as a VIOLATION rather than a skip.
* **Pinned refs only.** `main` / `latest` cannot be reproduced, and a gate whose
  oracle drifts silently is not an oracle. `SOURCES.yaml` rejects both.

Provenance lives in `docs/schemas/crd/GENERATED.json`: per source the resolved
URL, the sha256 of the bytes fetched, the date, and the files written. `--check`
re-fetches and compares, so "did upstream move under us?" is answerable, and
answered by a command rather than by memory. It needs the network and is
therefore a `make` target, NEVER a pre-commit hook — the gate that runs on every
commit reads only the vendored files.

Exit codes: 0 ok; 1 drift (``--check`` only); 2 caller error (fetch/parse failed).

用法:
  python3 scripts/tools/dx/generate_crd_schemas.py            # 重新產生 vendored schema
  python3 scripts/tools/dx/generate_crd_schemas.py --check    # 只比對上游是否移動過
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_label import safe_label  # noqa: E402
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    OutputWriteError, exit_on_output_write_error, is_special_file,
    write_repo_artifacts)
from _lib_prometheus import TRANSPORT_ERRORS, transport_error_text  # noqa: E402

try:
    import yaml  # noqa: F401
except ImportError:
    print("ERROR: pyyaml not installed. Run: pip install pyyaml", file=sys.stderr)
    sys.exit(EXIT_CALLER_ERROR)
from _lib_yaml_strict import strict_safe_load  # noqa: E402  (#4111: duplicate keys refused)

# ADR-036 §12 (#3206): an upstream CRD is a Kubernetes manifest, so it is read
# the way kubectl reads it — `da-crdecode` (sigs.k8s.io/yaml), the text handed
# over on stdin — not with PyYAML. That reading takes prometheus-operator's
# literal `- =` as the string "=" (PyYAML needed a private `!!value`
# constructor for it). A tag it does not know (`!!python/object/apply:...`)
# constructs nothing: it is not refused either — the node is read as the
# plain value under the tag (a sequence stays a sequence of strings), as
# kubectl reads it.
import _lib_consumer_read  # noqa: E402


def _load_crd_docs(text: str) -> List[Any]:
    """The documents of one upstream CRD file, as kubectl reads them. Raises
    :class:`_lib_consumer_read.ConsumerReadError` when that reading cannot be
    had (no da-crdecode, or it refuses the text)."""
    return _lib_consumer_read.kubernetes_text_documents(text)

REPO_ROOT = Path(__file__).resolve().parents[3]
CRD_DIR = REPO_ROOT / "docs" / "schemas" / "crd"
SOURCES = CRD_DIR / "SOURCES.yaml"
LOCK = CRD_DIR / "GENERATED.json"
TIMEOUT = 60

# A ref that cannot be reproduced is not a pin. Checked rather than trusted to
# the author's care, because the failure is silent: the schema simply becomes a
# different schema one day and the gate's verdict changes with it.
UNPINNED = ("/main/", "/master/", "/HEAD/", "/latest/", "releases/latest/")


def _validate_source_url(url: str) -> Optional[str]:
    """Refuse a source URL that cannot serve as a trustworthy oracle.

    These URLs come from `SOURCES.yaml`, which is repo content rather than user
    input — but "it is in the repo" is not a security property, and both
    failures here are silent ones. A `file://` source would make the gate's
    oracle a local file nobody reviews; an `http://` one would let anyone on the
    path rewrite the schema that decides whether documentation is correct. An
    unpinned ref is the same class of problem one step removed.
    """
    scheme = urllib.parse.urlsplit(url).scheme
    if scheme != "https":
        return f"url must be https:// (got {scheme or 'no scheme'}): {url}"
    if any(tok in url for tok in UNPINNED):
        return f"url is not pinned to a version: {url}"
    return None


def _fetch(url: str) -> bytes:
    err = _validate_source_url(url)
    if err:
        raise ValueError(err)
    with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:  # nosec B310  # https-only, enforced on the line above
        return resp.read()


class SourceNotCrd(Exception):
    """The source answered, and what it sent is not a CRD file: not UTF-8, or
    a document without the fields a CustomResourceDefinition has (#3519)."""


def _schemas_from(raw: bytes, wanted: List[Dict]) -> Tuple[Dict[Tuple[str, str, str], dict], List[Dict]]:
    """Pull the requested (group, kind, version) openAPIV3Schemas out of one CRD file.

    Raises :class:`SourceNotCrd` when *raw* is not UTF-8 or a document in it
    does not have a CRD's shape."""
    want = {(w["group"], w["kind"], w["version"]) for w in wanted}
    found: Dict[Tuple[str, str, str], dict] = {}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise SourceNotCrd(f"not UTF-8: {e.reason} at byte {e.start}") from e
    for i, doc in enumerate(_load_crd_docs(text)):
        try:
            if doc["kind"] != "CustomResourceDefinition":   # every doc an object (#3426)
                continue
            group = doc["spec"]["group"]
            kind = doc["spec"]["names"]["kind"]
            versions = [(ver["name"], (ver.get("schema") or {}).get("openAPIV3Schema"))
                        for ver in doc["spec"].get("versions", [])]
        except (KeyError, TypeError, AttributeError) as e:
            raise SourceNotCrd(f"document {i + 1} does not have a CustomResourceDefinition's "
                               f"fields ({type(e).__name__}: {e})") from e
        for name, schema in versions:
            key = (group, kind, name)
            if key in want and schema:
                found[key] = schema
    missing = [w for w in wanted
               if (w["group"], w["kind"], w["version"]) not in found]
    return found, missing


def out_path(group: str, kind: str, version: str) -> Path:
    return CRD_DIR / group / f"{kind}_{version}.json"


def run(check_only: bool) -> int:
    if not SOURCES.exists():
        print(f"ERROR: missing {SOURCES}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    decl = strict_safe_load(SOURCES.read_text(encoding="utf-8"))
    sources = decl.get("sources") or []

    previous = {}
    # #3981: the lock is judged before it is read, as every target is — a
    # FIFO there blocked the read in both modes, and a directory was read as
    # "no lock" (the same-ref drift check silently off).
    if is_special_file(LOCK):
        raise OutputWriteError(LOCK, OSError(None, "not a regular file"), action="read")
    if LOCK.exists():
        try:
            previous = json.loads(LOCK.read_text(encoding="utf-8")).get("sources", {})
        except (json.JSONDecodeError, OSError):
            previous = {}

    lock: Dict[str, dict] = {}
    drifted: List[str] = []
    written = 0
    pending: List[Tuple[Path, str]] = []
    # #3981 (review): two sources naming one (group, kind, version) are a
    # declaration error — with the writes deferred, which one wins would
    # depend on the file already on disk.
    produced_by: Dict[str, str] = {}

    for src in sources:
        sid, url = src["id"], src["url"]
        bad_url = _validate_source_url(url)
        if bad_url:
            print(f"ERROR: {sid}: {bad_url}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        try:
            raw = _fetch(url)
        except TRANSPORT_ERRORS as e:  # #3519: a reply that is not HTTP too
            print(f"ERROR: {sid}: fetch failed ({transport_error_text(e, with_type=True)})",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR

        digest = hashlib.sha256(raw).hexdigest()
        try:
            found, missing = _schemas_from(raw, src["kinds"])
        except _lib_consumer_read.ConsumerReadError as e:
            detail = e.detail()
            print(f"ERROR: {sid}: CRD could not be read the way kubectl reads it ({detail})",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR
        except SourceNotCrd as e:
            print(f"ERROR: {sid}: the source did not send a CRD file ({safe_label(e)})",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR
        if missing:
            names = ", ".join(f"{m['group']}/{m['version']} {m['kind']}" for m in missing)
            print(f"ERROR: {sid}: source does not carry {names} — wrong CRD variant or ref?",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR

        outputs = []
        for (group, kind, version), schema in sorted(found.items()):
            p = out_path(group, kind, version)
            # Trailing newline is not cosmetic: the `file-hygiene` pre-commit
            # hook appends one, and without it here every `--check` run after a
            # commit would report drift against a file nothing had changed.
            body = json.dumps(schema, separators=(",", ":"), sort_keys=True,
                              ensure_ascii=False) + "\n"
            rel = str(p.relative_to(REPO_ROOT)).replace(os.sep, "/")
            if rel in produced_by:
                print(f"ERROR: {sid}: {rel} is also produced by source {produced_by[rel]} — "
                      f"one (group, kind, version) per output in {SOURCES.name}",
                      file=sys.stderr)
                return EXIT_CALLER_ERROR
            produced_by[rel] = sid
            outputs.append(rel)
            if is_special_file(p):  # a FIFO would block the read (#3981)
                raise OutputWriteError(p, OSError(None, "not a regular file"), action="read")
            existing = p.read_text(encoding="utf-8") if p.exists() else None
            if existing != body:
                if check_only:
                    drifted.append(f"{rel} (content differs from upstream {src['ref']})")
                else:
                    pending.append((p, body))
                    written += 1

        was = previous.get(sid, {}).get("sha256")
        if check_only and was and was != digest:
            drifted.append(f"{sid}: upstream bytes changed at the SAME ref {src['ref']} "
                           f"({was[:12]} -> {digest[:12]})")
        lock[sid] = {
            "url": url, "ref": src["ref"], "sha256": digest,
            "fetched": _dt.date.today().isoformat(), "outputs": sorted(outputs),
        }

    if check_only:
        if drifted:
            print("CRD schema drift:")
            for d in drifted:
                print(f"  - {d}")
            print("\nRun `make crd-schemas` to re-vendor, then review the diff.")
            return EXIT_VIOLATION
        print(f"✓ {len(sources)} CRD sources match their vendored schemas.")
        return EXIT_OK

    # #3981: written only after every source was fetched and read — a
    # later source that fails no longer leaves the earlier ones rewritten —
    # and every target, the lock included, judged before the first write.
    # #4250: judged writable too (a read-only schema or lock no longer
    # leaves the others rewritten), a missing directory by the one it would
    # be made in. The changed schemas and the lock, which is written every
    # run, as before.
    pending.append((LOCK, json.dumps({"sources": lock}, indent=2, sort_keys=True,
                                     ensure_ascii=False) + "\n"))
    write_repo_artifacts(pending, make_dirs=True)
    total = sum(len(v["outputs"]) for v in lock.values())
    print(f"✓ {total} CRD schemas vendored from {len(sources)} pinned sources "
          f"({written} file(s) changed).")
    return EXIT_OK


@exit_on_output_write_error
def main() -> int:
    try_utf8_stdout()
    ap = ToolArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true",
                    help="Only report drift between upstream and the vendored copies")
    args = ap.parse_args()
    return run(args.check)


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
