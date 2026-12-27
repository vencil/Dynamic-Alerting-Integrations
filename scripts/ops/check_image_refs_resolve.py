#!/usr/bin/env python3
"""Verify every concrete container image ref in helm values + k8s manifests
actually RESOLVES in its registry (#902 L1-B).

Motivation: #897 shipped a typo'd, non-existent tag (`mariadb:11.8.1`) in a chart
values file → fresh-deploy `ImagePullBackOff`. Nothing caught it at PR time: the
nightly scan (scan-thirdparty) resolves the refs in the WORKFLOW MATRIX, not the
ones in `values.yaml`, so a values typo (or matrix↔values drift) slips through.
This lint closes that gap — it parses the actual deployment sources and checks
each concrete ref against the registry.

Parsing (NOT grep — comments/prose would yield phantom refs): each file is read
the way kubectl / Helm read it (`da-crdecode`, ADR-203 §12, #3206; a file either
refuses stops the run at rc 2 — it is never skipped) and the tree is walked,
collecting
  * any mapping with string `repository` + non-empty `tag` -> "<registry>/<repo>:<tag>"
  * any `image:` key whose value is a "repo:tag" string
Empty / templated ({{ ... }}) tags are SKIPPED: first-party `tag: ""` resolves to
the chart appVersion (built at release, exists by construction), and Helm template
expressions aren't real refs.

Resolution: each ref's registry is asked through the distribution v2 API
(`scripts/tools/_lib_registry.py`, #3611), which tells "no such manifest" from
"no answer" by the registry's own `errors[].code` — skopeo / docker could not,
both exit non-zero either way. No binary is needed, so there is no "resolver
not installed" case and no `CI` environment switch.

Exit: 0 = every concrete ref resolves (or there is nothing to check);
1 = at least one ref does not resolve: the registry has no such manifest, or
    will not serve it anonymously (the #897 class; 401 → 1 per #3611 Q3);
2 = at least one ref got no answer (rate limit, 5xx, no connection, timeout,
    or a reply this check does not read), so whether it resolves was NOT checked.

Two SCOPES, deliberately separate sets (see `--scope` and `delivered_refs`):
  * `deploy`    (default) — what WE install: helm values + k8s manifests.
  * `delivered` — what a CUSTOMER installs: the third-party refs `da-tools init`
                  writes into their repo, imported from _init_pins.py.

  * `rendered`  — what a chart's DEFAULTS run: `helm template --chart DIR`
                  on check_iac_helm's render base, once per deployment shape
                  (the defaults and each RENDER_EXTRA_SHAPES entry), every concrete image
                  ref of the render, first-party included (#1040). The release
                  job runs it before `helm push`: a ref a template DERIVES
                  (tenant-api's recipe-preview tag follows generator.image.tag)
                  is invisible to `deploy`, which reads values files, and
                  `deploy` skips first-party refs. Resolution is anonymous on
                  purpose: a customer pulls the chart's defaults anonymously.

There is deliberately NO `--scope all`; see the ⛔ note next to _SCOPES.

Usage:
  check_image_refs_resolve.py [--root DIR] [--list] [--timeout SECS]
                              [--scope {deploy,delivered,rendered}] [--chart DIR]
    --root    repo root to scan (default: cwd)
    --list    print the discovered concrete refs and exit 0 (no network) — for tests
    --timeout timeout of each registry request, whole seconds, 1..2147483 (default 30)
    --scope   which ref set to check (default: deploy — see the ⛔ note on
              `--list` compatibility next to _SCOPES below)
    --chart   the chart directory, relative to --root (required by, and only
              accepted with, --scope rendered)
"""
from __future__ import annotations

import argparse
import os
import re
import site
import sys
import sysconfig
from pathlib import Path

# #3579: the run() exit (_lib_exitcodes, with _lib_compat) lives in scripts/tools/.
# Appended, so a copy beside this file (one directory holding all three) wins.
sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))
from _lib_compat import DEV_VERSION, workflow_command  # noqa: E402  (#4626)

# A registry that gave no answer about a ref. Distinct from EXIT_VIOLATION (1):
# "the check could not run" is not "the refs are bad", and a reader of a CI log
# must be able to tell those apart. That is the contract's caller error, 2
# (scripts/tools/_lib_exitcodes.py; #3577, #3611).
EXIT_NOT_CHECKED = 2


def _consumer_read():
    """`scripts/tools/_lib_consumer_read.py` (stdlib only), loaded by file: the
    one `sys.path` entry this module adds is scripts/tools, appended at the end
    for its run() exit (#3579), so it shadows nothing (see `_positive_timeout`)."""
    import importlib.util
    name = "_cir_lib_consumer_read"
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).resolve().parents[1] / "tools" / "_lib_consumer_read.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"check_image_refs_resolve: cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# Globs of the deployment sources humans hand-edit image refs into.
# ⛔ `values*.yaml`, not `values.yaml` (#1302). A `-f values-<profile>.yaml` overlay
# (da-portal shipped two as deployment profiles until ADR-305 §5) can pin an
# image the base never mentions — which this extractor, and therefore the nightly
# CVE scan's matrix-drift guard, would never have seen. Two sibling gates over the
# same concern already read `values*` (check_iac_helm.py, check_image_pin_capability.py);
# this one was the odd one out, and da-portal's overlays had drifted two months
# behind the base pin underneath that asymmetry.
# #1337: the two halves are named so a caller can read the k8s/ manifests alone
# (the nightly drift guard derives the chart half from `helm template`
# renders instead) without restating which files they are.
HELM_VALUES_GLOBS = ("helm/*/values*.yaml",)
K8S_MANIFEST_GLOBS = ("k8s/**/*.yaml", "k8s/**/*.yml")
SOURCE_GLOBS = HELM_VALUES_GLOBS + K8S_MANIFEST_GLOBS

# Images BUILT LOCALLY by a chart's own Dockerfile and NOT published to a public
# registry (the deployer builds/loads them, or pushes to their own registry). They
# cannot be resolved against a public registry, so the resolve check would
# false-fail on them — skip by repository name. (federation-gateway audit-sidecar:
# helm/federation-gateway/audit-sidecar/Dockerfile, values repository has no host.)
#
# ⛔ SCOPE: this skip is about RESOLVING A REF, and it says nothing about CVE
# coverage. Reading it as "this image is not our problem" is exactly how
# federation-audit-sidecar shipped unscanned for months (#1337): the reasoning
# below is sound here and was silently inherited by a question it never
# answered. Both skipped classes are covered elsewhere — first-party by
# release.yaml, and the chart-shipped locally-built ones by the self-built
# `scan` matrix in nightly-image-scan.yaml (pinned to the Dockerfile inventory
# by test_selfbuilt_matrix_covers_every_dockerfile).
LOCAL_BUILT_IMAGES = {"federation-audit-sidecar"}

# Skipped by WHOLE ref, not by name: values-local.yaml's image, which
# `make component-build` builds and loads into kind. The released image is
# ghcr.io/vencil/threshold-exporter, so any other bare `threshold-exporter`
# ref would be pulled from Docker Hub and must be checked.
LOCAL_BUILT_REFS = {"threshold-exporter:dev"}

# First-party images live in our own registry namespace: their currency is the
# release pipeline's job, and resolving them needs ghcr auth (would false-fail an
# anonymous CI check). L1-B targets the PUBLIC third-party refs (the #897 typo
# class), so skip our own namespace here.
#
# ⚠️ So a first-party tag pinned AHEAD of its release passes here. For the
# charts installed from the repo (GIT_ONLY), check_git_only_first_party_pins.py
# requires every first-party tag to be a released git tag of its line (#4483).
# Same scope note as LOCAL_BUILT_IMAGES above: skipping a ref RESOLUTION check
# is not a statement about CVE coverage.
SKIP_REPO_PREFIXES = ("ghcr.io/vencil/",)

# ── The CUSTOMER-DELIVERED scan face (#1337 follow-up) ───────────────────────
# `da-tools init` writes third-party image refs into files the CUSTOMER runs:
# the GitLab apply stage (which carries `environment: name: production` plus
# cluster-write credentials). (The git-sync image of GitOps Native Mode left
# this face when that mode was withdrawn in issue #1349.)
# Those refs live in `scripts/**`, so SOURCE_GLOBS above cannot see them. They
# were in NO automated view of the registry at all until this scope; since
# #4653 the two third-party ones are also `tag@sha256:<index digest>` and
# Renovate moves them (depName `delivered/<image>`, its own PR).
#
# ⛔ A SEPARATE SCOPE, not a widened SOURCE_GLOBS, and the reason is mechanical
# rather than stylistic: the nightly `scan-thirdparty` matrix is pinned to
# `--list`'s output by SET EQUALITY (test_thirdparty_matrix_equals_deployed_refs).
# Folding these four into the default output would therefore FORCE them into the
# production supply-chain scan face — a face whose whole contract is "images we
# deploy". These are images the CUSTOMER runs, triaged with a different lever
# (the nightly delivered issue says which). So `--list` with
# the default scope must stay byte-for-byte what it was; the delivered set gets
# its own scope, its own workflow step, and its own nightly bucket.
#
# ⛔ NO `all`. An earlier draft offered one and nothing ever called it — not the
# workflow (which deliberately runs two named steps so a reader can tell WHICH
# scope broke from the step name alone), not a test, not a Makefile target. An
# accepted-but-unexercised option is a third code path that only a future reader
# runs, first time, in the dark; the repo's standing rule is to delete
# speculative surface rather than carry it. If a combined run is ever genuinely
# wanted, two invocations already give it, with better failure attribution.
_SCOPES = ("deploy", "delivered", "rendered")

# ⛔ IMPORTED, never transcribed. A hand-copied table here would be a fourth
# spelling of the same four refs (_init_pins.py, the nightly matrix, this, and
# whatever the next reader adds) — and the copy that goes stale silently is
# always the one nobody runs. The drift guard compares the nightly matrix
# against THIS import, so a ref is spelled out in exactly two places:
# _init_pins.py (the owner) and the nightly matrix (bound to it by that
# guard). ⛔ That count is a property to MAINTAIN, not a fact to assume — the
# drift guard's own positive samples were briefly a third copy, labelled
# "verbatim", until a coordinated bump proved they could go stale in silence.
# They now import from here instead. Anything that needs these refs imports.
# Same shape as generate_platform_data.py importing this file for the deploy SSOT.
DELIVERED_PIN_SOURCE = ("scripts", "tools", "ops", "_init_pins.py")


def delivered_refs(root: Path) -> set[str]:
    """Third-party refs `da-tools init` hands to a customer.

    Fail-CLOSED in both directions: a load failure raises (rather than degrading
    to "nothing to check", which reads exactly like a clean run), and an empty
    pin table is an error rather than a silent no-op.

    ⛔ EACH SOURCE IS CHECKED SEPARATELY, and that is not tidiness. The
    sources are unioned, so a check on the UNION is unreachable as long as
    any one is non-empty: an earlier draft tested `if not refs` after
    unconditionally adding a second pin (then GIT_SYNC_IMAGE, since withdrawn
    in #1349), which made the emptiness guard dead code — emptying
    `_GITLAB_APPLY_IMAGES` entirely still exited 0 and reported one clean ref. A guard over a union can only catch the case where EVERY
    source failed at once, which is the least likely one.
    """
    import importlib.util

    path = root.joinpath(*DELIVERED_PIN_SOURCE)
    spec = importlib.util.spec_from_file_location("_da_init_project", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"check_image_refs_resolve: cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    # ⛔ Executing the pin source is not free: it puts its own directory and its
    # parent on `sys.path` off its own `__file__` and never undoes that, and
    # every module it imports through those paths stays in `sys.modules`. That is
    # harmless for the CI gate (a one-shot process) and not harmless in-process.
    # (The pins now live in `_init_pins.py`, which imports only `_lib_compat`;
    # the measurements below were taken when they lived in the init CLI module,
    # which imported far more. The rollback covers both.)
    #
    # MEASURED, at the two ends the fix has to cover:
    #   * load a COPY from a tmp dir and `sys.path` gains FOUR tmp entries at the
    #     FRONT, permanently;
    #   * one load caches 136 modules, of which NINE are first-party under generic
    #     names (`_lib_io`, `_lib_compat`, `_registry_lib`, …; counted before
    #     #5021 retired the shared-lib facade). `root` is caller supplied
    #     (`--root`), so a tree shipping its own `_lib_io` beside
    #     `init_project.py` becomes the process-wide `_lib_io`.
    #     ⛔ Restoring the PATH does not undo this — module caching is precisely
    #     the mechanism that outlives a path restore — which is why the rollback
    #     below also clears modules, rather than only popping our own key. Which
    #     modules it clears is the subject of the ⛔ note on that loop: the nine,
    #     not the hundred and thirty-six.
    #
    # ⚠️ HONEST BOUNDARY, because an earlier version of this comment overstated it
    # and three copies of the overstatement had to be removed. The concrete harm
    # first written here — "a later `import init_project` resolves to the mutated
    # copy" — is NOT reachable in today's test suite, for two independent reasons
    # found by review, not by me: in a full run `init_project` is already cached
    # from the real file (module-level imports in tests/ops/test_init_project.py
    # and tests/ops/test_generated_ci_artifacts.py) so the import never consults
    # `sys.path`; and in a single-file run of the guard module nothing imports
    # that name at all. The leak is real and measured; the story about what it
    # would break was measured in a bare interpreter and then generalised without
    # checking. The rollback is kept because it is two lines and removes the
    # class — not because a victim was demonstrated.
    saved_path = list(sys.path)
    saved_modules = set(sys.modules)
    # ⛔ Resolved BEFORE the try, not inside the finally. `root` defaults to
    # `Path(".")`, so `.resolve()` calls `os.getcwd()`; raising there would skip
    # the whole rollback AND replace the exception the caller was about to see —
    # the exact failure the `del` below is wrapped against, one line above it.
    _root = root.resolve()
    # ⛔ …and the eviction must not swallow the interpreter. `--root` defaults to
    # the CWD, and this repo carries an in-tree `.venv/` (untracked, and
    # `.gitignore` names no venv), so "under root" would otherwise include every
    # site-packages module — reinstating the 136-module blunt rule this scoping
    # exists to replace, while the `kept_outside` tripwire stays green because
    # stdlib lives outside the venv. Derived from the interpreter's own layout,
    # not from a list of directory names.
    _keep_roots = {Path(p).resolve() for p in (
        *site.getsitepackages(), site.getusersitepackages(),
        sysconfig.get_paths()["purelib"], sysconfig.get_paths()["platlib"],
        sysconfig.get_paths()["stdlib"],
    ) if p}
    sys.modules["_da_init_project"] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = saved_path
        # Derived over PROVENANCE, not over "everything new". ⛔ The first version
        # of this rollback deleted every module added during exec, and the comment
        # justified it with "one load caches nine first-party modules" — that count
        # is right and the set is not: MEASURED, the difference is 136 entries, of
        # which 9 are first-party. The other 127 are stdlib and site-packages
        # (`typing`, `ssl`, `socket`, `hashlib`, `ast`, `attr.*`, `jsonschema`, the
        # `rpds` C extension …). Deleting those does not unload them — it
        # guarantees the NEXT import re-executes the module and yields a SECOND
        # object, after which `except jsonschema.ValidationError` stops catching
        # errors raised from the first copy and `isinstance` against attrs classes
        # fails. It also made every repeat call re-import the world.
        #
        # The threat this rollback exists for is stated one paragraph up: a tree
        # under caller-supplied `root` shipping its own `_lib_io`. So the
        # deletion is scoped to modules whose file lives under `root` — the same
        # derivation, aimed at the thing the comment actually describes.
        for _name in set(sys.modules) - saved_modules:
            _file = getattr(sys.modules.get(_name), "__file__", None)
            if not _file:
                continue  # namespace packages / builtins: no provenance to judge
            try:
                _resolved = Path(_file).resolve()
                _from_root = (_resolved.is_relative_to(_root)
                              and not any(_resolved.is_relative_to(k)
                                          for k in _keep_roots))
            except (OSError, ValueError):  # unresolvable path on Windows
                _from_root = False
            if _from_root:
                # ⚠️ del inside a finally: a raising __del__ would otherwise both
                # abort the rollback halfway and replace the in-flight exception.
                try:
                    del sys.modules[_name]
                except Exception:  # noqa: BLE001 - hygiene must not mask the real error
                    pass

    # Member-level emptiness, not just container-level: `{""}` is a truthy set,
    # so a single blanked pin would sail past a `not apply_refs` test and reach
    # the registry as an unparseable ref.
    #
    # It buys a message that names the pin table instead of a registry error
    # about an empty string, and it fires before any registry is asked.
    table = getattr(mod, "_GITLAB_APPLY_IMAGES", {})
    # ⚠️ Count non-empty VALUES, not the deduped set: two entries may legitimately
    # pin the same image, and comparing `len(set)` against the entry count would
    # red the gate for that alone.
    non_empty = [ref for _var, ref in table.values()
                 if isinstance(ref, str) and ref.strip()]
    apply_refs = {ref.strip() for ref in non_empty}
    # ⛔ SECOND cluster-writing pin (#4477, ADR-207): every deploy's
    # `apply-shards` job runs kubectl from this one, outside the per-deploy
    # table above — reading only that table dropped the kubectl image from the
    # delivered set the day both deploys moved to the helm image.
    shard = getattr(mod, "_GITLAB_HELM_SHARD_IMAGE", ("", ""))
    shard_ref = (shard[1].strip() if isinstance(shard, tuple) and len(shard) == 2
                 and isinstance(shard[1], str) else "")
    # ⛔ THIRD source, and it is the one every generated project gets. Review
    # derived the delivered surface from the artifact instead of from this table:
    # across all 18 `--ci` × `--deploy` × `--config-source` combinations,
    # `DA_TOOLS_IMAGE` appears in 18/18 while no single project carries more than
    # TWO of the four third-party pins and three combinations carry NONE. It was
    # outside every face — `--scope deploy` skips the `ghcr.io/vencil/` prefix,
    # this scope did not read it, and the nightly `scan` bucket BUILDS da-tools
    # from main with stubbed binaries rather than pulling the published mutable
    # tag, so its green says nothing about what customers pull. The exclusion was
    # inherited from `SKIP_REPO_PREFIXES`, whose own ⛔ note warns that reusing it
    # for a question it never answered is how `federation-audit-sidecar` shipped
    # unscanned for months (#1337).
    da_tools = getattr(mod, "DA_TOOLS_IMAGE", "")
    da_tools = da_tools.strip() if isinstance(da_tools, str) else ""
    # ADR-504: the tree names the placeholder, which no registry holds. What a
    # customer has today is the newest release, and that is what `latest` names.
    da_tools = re.sub(rf":v{re.escape(DEV_VERSION)}$", ":latest", da_tools)
    empty = [name for name, value in
             (("_GITLAB_APPLY_IMAGES", apply_refs),
              ("_GITLAB_HELM_SHARD_IMAGE", shard_ref),
              ("DA_TOOLS_IMAGE", da_tools))
             if not value]
    if table and len(non_empty) < len(table):
        empty.append(
            f"_GITLAB_APPLY_IMAGES declares {len(table)} entries but only "
            f"{len(non_empty)} carry a non-empty ref")
    if empty:
        raise SystemExit(
            f"check_image_refs_resolve: the customer-delivered pin table in {path} "
            f"is missing or EMPTY: {', '.join(empty)} — refusing to report a clean "
            "scope over a table that resolved to nothing.")
    return apply_refs | {shard_ref, da_tools}


def _repo_of(ref: str) -> str:
    """The repository portion of a ref (strip @digest then :tag)."""
    return ref.split("@", 1)[0].rsplit(":", 1)[0]


def _is_concrete(ref: str) -> bool:
    """A ref we can actually resolve: has a tag, isn't a Helm template."""
    if "{{" in ref or "}}" in ref:
        return False
    # Need a tag (or digest) after the final path segment's colon.
    last = ref.rsplit("/", 1)[-1]
    return ":" in last or "@" in last


class NonStringImageField(ValueError):
    """An image field the reading gives as something other than text — an
    unquoted `tag: 1e3` is the number 1000 to kubectl / Helm. No ref can be
    built from it, so it is an error naming the key path, never a ref that is
    silently not checked."""


def _key_path(path: list) -> str:
    return "".join(f"[{k}]" if isinstance(k, int) else f".{k}" for k in path).lstrip(".") or "."


def _refs_from_node(node, dropped: set[str] | None = None) -> set[str]:
    """Recursively collect concrete image refs from a parsed YAML node.

    `dropped`, when given, receives what an image-shaped node held but this
    function did NOT return: a Shape A block whose `tag` is empty or missing,
    and a Shape B `image:` with no tag or digest (`image: nginx`, i.e.
    `:latest`). Helm-template strings are not reported — they are not refs.
    Callers that ask "is every ref pinned" need this; `discover_refs()` alone
    cannot see a ref it never returns.

    Raises :class:`NonStringImageField` (naming the key path) when a Shape A
    block's `tag` / `digest` / `registry`, or a Shape B `image:`, is a number
    or boolean in the reading (`tag: 11`, `tag: 1e3`): that ref would go
    unchecked, so it is an error, not a skip (#3407 review)."""
    found: set[str] = set()

    def refuse(path: list, key: str, value) -> None:
        raise NonStringImageField(
            f"{_key_path([*path, key])} is {value!r} ({type(value).__name__}), not text: "
            "quote it so the image ref can be read")

    def walk(n, path: list):
        if isinstance(n, dict):
            # Shape A: {repository, tag[, registry]} image block.
            repo = n.get("repository")
            tag = n.get("tag")
            if isinstance(repo, str):
                for key in ("tag", "digest", "registry"):
                    value = n.get(key)
                    if value is not None and not isinstance(value, str):
                        refuse(path, key, value)
            if isinstance(repo, str) and isinstance(tag, str) and tag.strip():
                registry = n.get("registry")
                ref = f"{registry}/{repo}" if isinstance(registry, str) and registry else repo
                digest = n.get("digest")
                ref = f"{ref}:{tag}@{digest}" if isinstance(digest, str) and digest else f"{ref}:{tag}"
                if _is_concrete(ref):
                    found.add(ref)
            elif (dropped is not None and isinstance(repo, str) and "{{" not in repo
                  and ("tag" in n or "digest" in n)):
                dropped.add(f"{repo} (tag: {tag!r})")
            # Shape B: `image:` as a single "repo:tag" string (e.g. mariadb.image,
            # raw k8s container image).
            img = n.get("image")
            if img is not None and not isinstance(img, (str, dict, list)):
                refuse(path, "image", img)
            if isinstance(img, str) and _is_concrete(img):
                found.add(img.strip())
            elif dropped is not None and isinstance(img, str) and img.strip() and "{{" not in img:
                dropped.add(img.strip())
            for k, v in n.items():
                walk(v, [*path, k])
        elif isinstance(n, list):
            for i, v in enumerate(n):
                walk(v, [*path, i])

    walk(node, [])
    return found


def _keep(r: str) -> bool:
    """Third-party and published: not locally built, not first-party (needs ghcr
    auth; release's job) — an anonymous resolve would false-fail those."""
    repo = _repo_of(r)
    return (r not in LOCAL_BUILT_REFS and repo not in LOCAL_BUILT_IMAGES
            and not repo.startswith(SKIP_REPO_PREFIXES))


def _walk_sources(root: Path, dropped: set[str] | None = None, *,
                  globs: tuple[str, ...] = SOURCE_GLOBS) -> set[str]:
    """Refs in every *globs* file (default SOURCE_GLOBS), each read as kubectl / Helm read it
    (`da-crdecode`, ADR-203 §12). A file that cannot be read that way — or no
    da-crdecode — ends the run at rc 2: a skipped file is a clean-looking run
    that checked less (it used to be a `::warning::` and a skip)."""
    cr = _consumer_read()
    paths = [path for pattern in globs for path in sorted(root.glob(pattern))]
    # #3426: a Helm values file is no Kubernetes manifest — it is read with
    # the same conversion but no object shape (`any_yaml_documents_of`); the
    # k8s/ files are manifests, every document an object kubectl applies.
    values = [p for p in paths if p.parent.parent == root / "helm"]
    manifests = [p for p in paths if p not in values]
    try:
        read = {**cr.any_yaml_documents_of(values), **cr.kubernetes_documents_of(manifests)}
        read = {str(p): read[str(p)] for p in paths}
    except cr.ConsumerReadError as exc:
        print(f"check_image_refs_resolve: cannot read a deployment source the way kubectl "
              f"does: {exc}", file=sys.stderr)
        for line in exc.stderr_lines:
            print(f"  {line}", file=sys.stderr)
        raise SystemExit(2) from exc
    refs: set[str] = set()
    unreadable: list[str] = []
    for path, docs in read.items():
        for i, doc in enumerate(docs):
            if doc is None:
                continue
            try:
                refs |= _refs_from_node(doc, dropped)
            except NonStringImageField as exc:
                where = path if len(docs) == 1 else f"{path} (document {i + 1})"
                unreadable.append(f"{where}: {exc}")
    if unreadable:
        # A ref that cannot be read is a ref not checked: rc 2, every one named.
        print("check_image_refs_resolve: an image field is not text in kubectl's / Helm's "
              "reading, so its ref cannot be checked:", file=sys.stderr)
        for line in unreadable:
            print(f"  {line}", file=sys.stderr)
        raise SystemExit(2)
    return refs


#: Seconds one `helm template` may take.
HELM_TIMEOUT_S = 120


def rendered_refs(root: Path, chart: str) -> set[str]:
    """Every concrete image ref in `helm template` of *chart* with its default
    values, on check_iac_helm's render base (the values a chart refuses to
    render without, render_args), once per deployment shape render_variants
    names on the defaults — a values*.yaml override is not a default — read
    the way kubectl reads it. First-party refs are kept:
    this scope exists for them. Fail-closed: no helm, a render helm refuses,
    an output da-crdecode refuses, or a render with no image at all ends the
    run at rc 2."""
    sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)),
                                 os.pardir, "tools", "lint"))
    import _lib_engine  # scripts/tools, appended to sys.path above
    from check_iac_helm import render_args, render_variants
    chart_dir = root / chart
    # helm is run through _lib_engine (#3611): its `template` proof turns a
    # failed or empty render into a NoVerdict instead of a clean-looking run.
    located = _lib_engine.locate("helm")
    if isinstance(located, _lib_engine.NoVerdict):
        print(f"check_image_refs_resolve: the chart was not rendered, so none of its "
              f"image refs were checked: {located.message()}", file=sys.stderr)
        raise SystemExit(2)
    refs: set[str] = set()
    chart_rel = Path(chart).as_posix()  # `helm/x/` names the chart the base is keyed by
    for values_rel, extra_sets in render_variants(chart_rel, root):
        if values_rel is not None:
            continue
        args = ["template", "image-refs", str(chart_dir),
                *render_args(chart_rel, None, extra_sets, at=lambda rel: str(root / rel))]
        shape = "".join(f" --set {kv}" for kv in extra_sets)
        result = _lib_engine.run(located, "template", args, timeout=HELM_TIMEOUT_S)
        if isinstance(result, _lib_engine.NoVerdict):
            print(f"check_image_refs_resolve: helm template {chart}{shape}: {result.message()}",
                  file=sys.stderr)
            raise SystemExit(2)
        cr = _consumer_read()
        try:
            docs = cr.kubernetes_text_documents(result.data)
        except cr.ConsumerReadError as exc:
            print(f"check_image_refs_resolve: the render of {chart}{shape} cannot be read "
                  f"the way kubectl reads it: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        shape_refs: set[str] = set()
        try:
            for doc in docs:
                if doc is not None:
                    shape_refs |= _refs_from_node(doc)
        except NonStringImageField as exc:
            print(f"check_image_refs_resolve: {chart}: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        # Per shape: one shape's images must not stand for another that has none.
        if not shape_refs:
            print(f"check_image_refs_resolve: the default render of {chart}{shape} holds no "
                  "image ref; refusing to report a clean chart that was not checked",
                  file=sys.stderr)
            raise SystemExit(2)
        refs |= shape_refs
    return refs


def discover_refs(root: Path, globs: tuple[str, ...] = SOURCE_GLOBS) -> set[str]:
    # L1-B = public third-party; see _keep. *globs* narrows the files read
    # (K8S_MANIFEST_GLOBS for the k8s/ half alone, #1337).
    return {r for r in _walk_sources(root, globs=globs) if _keep(r)}


def discover_dropped_refs(root: Path) -> set[str]:
    """Third-party image refs in the same sources that `discover_refs()` does
    NOT return because they carry no usable tag (see `_refs_from_node`). Empty
    on a healthy tree; `test_thirdparty_images_are_digest_pinned.py` asserts it."""
    dropped: set[str] = set()
    _walk_sources(root, dropped)
    return {r for r in dropped if _keep(r.split(" (tag:", 1)[0])}


# Ceiling for --timeout (#2966). It was the subprocess poll() ceiling while the
# resolver was a subprocess (2**31-1 ms; one second more raised OverflowError).
# The registry is now asked over a socket, which accepts more (measured
# 2026-11-12), so the bound no longer guards a crash — it is kept so the range
# the CLI accepts does not change with the transport.
MAX_TIMEOUT_S = (2**31 - 1) // 1000


def _positive_timeout(text: str) -> int:
    """argparse type for --timeout (#2966): a whole number of seconds from 1 to
    MAX_TIMEOUT_S (see above). 0 or a negative value would make every request
    time out at once — no verdict about any ref — so it is refused up front.
    """
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None
    if not 1 <= value <= MAX_TIMEOUT_S:
        raise argparse.ArgumentTypeError(
            f"must be a whole number of seconds from 1 to {MAX_TIMEOUT_S}: {text!r}")
    return value


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify chart/manifest image refs resolve in their registry.")
    ap.add_argument("--root", default=".", help="repo root to scan (default: cwd)")
    ap.add_argument("--list", action="store_true", help="print discovered concrete refs and exit (no network)")
    ap.add_argument("--timeout", type=_positive_timeout, default=30,
                    help=f"timeout of each registry request (a ref takes up to four), "
                         f"whole seconds from 1 to {MAX_TIMEOUT_S} (default 30)")
    ap.add_argument("--scope", choices=_SCOPES, default="deploy",
                    help="which ref set to check: deploy (helm values + k8s manifests, "
                         "the default), delivered (what `da-tools init` writes into a "
                         "customer repo) or rendered (the images a chart's defaults run, "
                         "first-party included; needs --chart). There is no combined "
                         "value on purpose — run it twice, so a failure says which scope broke.")
    ap.add_argument("--chart", help="chart directory relative to --root (scope rendered only)")
    args = ap.parse_args()
    if (args.scope == "rendered") != bool(args.chart):
        ap.error("--chart is required by --scope rendered and accepted only with it")

    root = Path(args.root)
    if args.scope == "rendered":
        refs = sorted(rendered_refs(root, args.chart))
    else:
        refs = sorted(discover_refs(root) if args.scope == "deploy" else delivered_refs(root))

    if args.list:
        for ref in refs:
            print(ref)
        return 0

    if not refs:
        print("check_image_refs_resolve: no concrete image refs found — nothing to check.")
        return 0

    import _lib_registry  # scripts/tools, appended to sys.path above

    print(f"Resolving {len(refs)} concrete image ref(s) [scope={args.scope}] "
          "via the registry v2 API...")
    failed: list[tuple[str, str]] = []
    unanswered: list[tuple[str, str]] = []
    for ref in refs:
        answer = _lib_registry.resolve(ref, timeout=args.timeout)
        if answer.outcome != _lib_registry.RESOLVED:
            # One retry absorbs a transient registry blip before failing the gate.
            answer = _lib_registry.resolve(ref, timeout=args.timeout)
        if answer.outcome == _lib_registry.RESOLVED:
            print(f"  ok       {ref}")
        elif answer.outcome == _lib_registry.NO_ANSWER:
            unanswered.append((ref, answer.reason))
            print(f"  NO-ANSWER {ref}  ({answer.reason})")
        else:
            failed.append((ref, answer.reason))
            print(f"  FAIL     {ref}  ({answer.reason})")

    if failed:
        print(file=sys.stderr)
        workflow_command("error", f"{len(failed)} image ref(s) do NOT resolve in their "
                         "registry (the #897 class — typo'd / yanked tag):", file=sys.stderr)
        for ref, reason in failed:
            print(f"  - {ref}: {reason}", file=sys.stderr)
    if unanswered:
        print(file=sys.stderr)
        workflow_command("error", f"{len(unanswered)} image ref(s) got NO answer from the "
                         "registry, so whether they resolve was NOT checked:",
                         file=sys.stderr)
        for ref, reason in unanswered:
            print(f"  - {ref}: {reason}", file=sys.stderr)
        return EXIT_NOT_CHECKED
    if failed:
        return 1

    print(f"\nAll {len(refs)} image refs resolve.")
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
