#!/usr/bin/env python3
"""check_image_pin_capability.py — a pinned da-tools image must actually CONTAIN the program the workload runs.

Why this exists
---------------
Two shipped workloads were pinned to `ghcr.io/vencil/da-tools:v2.9.0` — an
image built from a tag whose tree does not contain the program they invoke:

  1. `k8s/03-monitoring/cronjob-threshold-govern.yaml` (removed since, with
     the write path it ran — ADR-027 §4) ran the entrypoint
     subcommand `threshold-govern`. `tools/v2.9.0`'s `entrypoint.py` has no
     such key in `COMMAND_MAP` (the subcommand landed after the tag), so the
     weekly Job dies with `Unknown command` + a non-zero exit (the code is
     read off that tag's entrypoint: 2 once it carries #1406's
     `EXIT_CALLER_ERROR`, 1 before) — silently, because the
     repo has NO job-failure alert at all (`kube_job_failed` /
     `kube_job_status_failed` appear nowhere in it) and the one alert that
     watches this CronJob, `ThresholdGovernanceStale`, keys on a series
     (`kube_cronjob_status_last_successful_time`) that a never-successful
     CronJob never produces.
  2. `helm/federation-reconciler` runs `/opt/da-tools/
     _federation_revocation_reconciler.py` directly. That file is only in
     HEAD's `build.sh` TOOL_FILES; `tools/v2.9.0`'s build.sh never copied it,
     so the container CrashLoops on a missing file.

Both are the SAME class of defect: a version pin that satisfies the deploy
plane (the image pulls, the manifest validates, kube-linter is happy) while
being incapable of the thing it was deployed to do. Nothing in the repo
noticed, because "does image X contain program Y" is a fact about a git TAG,
and no lint had ever crossed the manifest plane with the tag plane. This gate
does exactly that crossing, mechanically, on every PR.

What it checks
--------------
For every `ghcr.io/vencil/da-tools:vX.Y.Z` pin reachable from the scan
surface, resolve the workload's entry point and assert it exists in the
`tools/vX.Y.Z` tag's tree:

  entrypoint subcommand   container `args[0]` (e.g. `threshold-govern`)
                          -> must be a key of `COMMAND_MAP` in
                             `components/da-tools/app/entrypoint.py` AND the
                             script it maps to must be listed in `build.sh`
                             TOOL_FILES (registered-but-not-shipped is the
                             #1044 failure mode and is equally fatal).

  direct script path      a `command:` element of the form
                          `/opt/da-tools/<name>.py`
                          -> `<name>.py` must be a TOOL_FILES basename
                             (build.sh copies TOOL_FILES flat into the image's
                             /opt/da-tools, so the basename is the contract).

Scan surface
------------
  k8s/**/*.yaml             literal `image:` strings, read the way kubectl
                            reads them (`da-crdecode`, ADR-036 §12)
  helm/*/values*.yaml       image pins as a `repository:` + `tag:` PAIR, read
                            the way Helm reads them (`da-crdecode`)
  helm/*/templates/**/*.yaml container `command:` / `args:`, parsed after
                            stripping Go-template actions (THE STRIP PATH).
                            RECURSIVE on purpose: the pre-commit `files:`
                            regex matches `templates/<subdir>/x.yaml` too, so
                            a non-recursive glob would give a hook that FIRES
                            on a file the scanner never opens — and prints OK.
  `helm template` output    every chart that pins da-tools, rendered with its
                            default values and with each `values*.yaml`
                            override, the `RENDER_BASE_SETS` of
                            check_iac_helm.py applied (THE RENDER PATH); the
                            output is read the way kubectl reads it
                            (`da-crdecode`, every document).

The two Helm paths see different containers, so the workloads they find are
taken TOGETHER (a union, one entry per (chart, entry point, tag)): the strip
path sees every `{{ if }}` branch, including one the default values never
render; the render path sees a container a template `include`s, which the
strip path drops as control flow. Neither alone is the whole chart.

The strip path's text is this gate's own construction (a template with its
actions cut out): no consumer reads it, so it is read with strict PyYAML, whose
duplicate-key refusal is what catches two `{{ if }}`/`{{ else }}` branches
writing the same key. Everything a consumer reads — manifests, values files,
rendered charts — is read the consumer's way, where a duplicate key is the
last one (kubectl and Helm both keep the last; measured, #3206).

The pin MUST be read by parsing YAML, never by scanning lines: a Helm values
pin is split across two lines (`repository:` / `tag:`) and so is invisible to
any line-oriented regex. That blind spot is exactly why `bump_docs.py` — which
does scan lines — has never seen the federation-reconciler pin at all. Both
values shapes count: the split mapping AND the one-line `image: repo:tag`
scalar, because reading only one of them makes a chart that uses the other
invisible, and an invisible chart is a chart this gate silently passes.

Fail-closed
-----------
Five conditions are errors, never a silent pass:

  * the pinned `tools/vX.Y.Z` tag does not resolve locally (shallow clone) —
    the check cannot be performed, so it must not report success;
  * a da-tools workload's entry point cannot be resolved from its
    `command:` / `args:` — a `command:` key that is PRESENT but unreadable
    counts, because an explicit command replaces the image entrypoint and
    reading `args[0]` instead answers with something that never runs;
  * a STRIPPED template holds a duplicate mapping key, which a plain YAML
    load resolves silently in favour of the last one. Stripping template
    actions manufactures exactly that shape out of an `{{ if }}`/`{{ else }}`
    pair writing the same key in both branches, and the branch that loses is
    not scanned;
  * a manifest, values file or rendered chart that kubectl's / Helm's reading
    (`da-crdecode`) refuses, a chart `helm template` cannot render, or no
    `helm` / `da-crdecode` to ask;
  * `entrypoint.py` / `build.sh` cannot be read (or parses to nothing) at the
    pinned tag;
  * a chart pins a da-tools image but its templates yield ZERO containers.
    Charts are scanned as text-stripped YAML, and several perfectly ordinary
    shapes parse to nothing checkable — containers injected by a whole-line
    `{{- include "x.containers" . | nindent 8 }}`, or a `templates/` tree with
    no `.yaml` at all. Reporting "0 workloads checked, OK" for those would be
    the exact silent pass this gate exists to remove, so it is an error that
    names the chart and asks for a resolvable shape (or an explicit
    EXEMPTIONS entry) instead.

Scope (MVP): da-tools only
--------------------------
Deliberately covers ONLY `ghcr.io/vencil/da-tools`. Both known incidents are
da-tools, and da-tools is structurally the vulnerable one: it is a MULTI-TOOL
image whose contents are a per-tag whitelist (entrypoint.py's COMMANDS table
and the files shipped with it — build.sh TOOL_FILES at older tags, computed
by _shipped_set.py since), so "the tag moved but the program did not" is a
routine outcome. The platform's other own-built components
(tenant-api / portal / recipe-preview / exporter) are single-purpose images
whose "entry point" is the binary they are built from — there is no per-tag
whitelist to fall out of sync with, and an equivalent check would have to
guess at flag-level compatibility, which produces false positives without
catching a real defect class. They are OUT OF SCOPE on purpose.

Extension trigger: a THIRD incident of this class on a non-da-tools image.
At that point generalise the resolver (image repo -> tag prefix -> capability
extractor) rather than bolting on a second special case.

One image that IS in scope besides da-tools: recipe-preview (#1040)
--------------------------------------------------------------------
`ghcr.io/vencil/recipe-preview` has no release line of its own: the same
`tools/vX.Y.Z` tag that builds da-tools builds it, so its tag is the da-tools
tag and the tenant-api chart derives one from the other. The question for it
is not "does the image contain the program" (it is single-purpose) but "was
an image built for this tag AT ALL" — a pin to a tools tag cut before the
image joined that release names an image that was never pushed, and the pod
sits in ImagePullBackOff. That is a fact about the tag's tree too: the image
exists for `tools/vX.Y.Z` iff that tag's `.github/workflows/release.yaml` has
the `release-recipe-preview` job, gated on `refs/tags/tools/` (parsed, not
grepped). Such a pin is a workload of kind `image`, entry `recipe-preview`,
read from literal k8s manifests and from rendered charts (the tenant-api
chart's image expression reads a tag helper the strip path cannot follow, so
the strip path leaves it to the render path, which sees the literal).

Known non-covered surfaces (accepted, not oversights):
  * `.github/workflows/**` — no workflow runs a pinned da-tools image since
    `config-diff.yaml` was retired (#3258); the release job runs the candidate
    digest it just built (`scripts/ops/smoke_da_tools_image.sh`). A workflow
    pin that came back would fail LOUDLY (a red CI job), which is the
    opposite of the silent-failure property this gate exists for.
  * digest-pinned images (`image.digest` set) — a digest cannot be mapped
    back to a `tools/v*` tag; this is reported as an error, not skipped.
  * charts that mix a da-tools pin with other images — see
    `collect_helm_workloads`; reported as an error rather than guessed at.

Usage
-----
  python3 scripts/tools/lint/check_image_pin_capability.py
  python3 scripts/tools/lint/check_image_pin_capability.py \
      --chart helm/tenant-api --refuse-exemptions      # release gate (#3228)

  --chart DIR           only that chart (no k8s manifests, no other chart;
                        other charts' EXEMPTIONS are out of scope, not
                        orphaned). A chart that yields no workload is exit 2.
  --refuse-exemptions   a pin an EXEMPTIONS entry covers is a violation
                        naming that entry ("REFUSED EXEMPTION"). The PR gate
                        honours exemptions; release-tenant-api runs this
                        before `helm push`, so a chart is never PUBLISHED with
                        a default pin that cannot run.

Exit codes:
  0 = every da-tools pin can run its workload and every recipe-preview pin
      names a tag that built that image (registered exemptions aside)
  1 = at least one incapable pin, or an EXEMPTIONS entry to delete — stale
      (the image now provides the entry point) or orphaned (no workload
      resolves to that key any more)
  2 = the check could not be RUN (tag not fetched / unresolvable workload /
      unreadable capability source)
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_yaml_strict import strict_safe_load  # noqa: E402  (#4111: duplicate keys refused)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lint_helpers import (  # noqa: E402
    parse_build_sh_array_text,
    parse_command_map_text as parse_command_map_text_shared,
)
from _shipped_set import ShippedSetError, compute_at_ref, compute_tree  # noqa: E402
from _lib_validation import i18n_text  # noqa: E402
from _lib_io import (  # noqa: E402  (#2123 shared strict loader)
    StrictSafeLoader, reject_equal_constructed_keys, strict_safe_load_all,
)
import _lib_consumer_read  # noqa: E402  (ADR-036 §12: manifests / values / renders read kubectl's way)
# The `--set`s a chart refuses to render without — the same ones the Helm
# SAST layer renders with, imported rather than copied.
from check_iac_helm import RENDER_BASE_SETS  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]

# The image whose capability is tag-dependent (see "Scope (MVP)" above).
DA_TOOLS_REPO = "ghcr.io/vencil/da-tools"
# build.sh copies TOOL_FILES FLAT into this directory (Dockerfile WORKDIR),
# so a `/opt/da-tools/<name>.py` invocation resolves against TOOL_FILES
# BASENAMES, not against the `ops/…` paths as written in build.sh.
IMAGE_TOOLS_DIR = "/opt/da-tools/"
# Image tag vX.Y.Z <-> git tag tools/vX.Y.Z (the da-tools release line).
TAG_PREFIX = "tools/"
# Built by the same tools/v* release as da-tools (#1040); see the docstring.
RECIPE_PREVIEW_REPO = "ghcr.io/vencil/recipe-preview"
RECIPE_PREVIEW_ENTRY = "recipe-preview"
RELEASE_WORKFLOW = ".github/workflows/release.yaml"
RECIPE_PREVIEW_JOB = "release-recipe-preview"
# The ONE shape of that job's `if:` this gate accepts as "runs on a tools tag",
# compared whole: a substring test accepted `!startsWith(...)` and
# `false && startsWith(...)`. Any other shape reads as "not built" and fails
# the pin — loud, and fixed by restoring this expression.
RECIPE_PREVIEW_IF = f"startsWith(github.ref, 'refs/tags/{TAG_PREFIX}')"
RECIPE_PREVIEW_TAG_GLOB = f"{TAG_PREFIX}v*"
CAPABILITY_SOURCES = {
    "entrypoint": "components/da-tools/app/entrypoint.py",
    "build_sh": "components/da-tools/app/build.sh",
}

# --- Central exemption registry --------------------------------------------
# (source, entry, image_tag) -> rationale. `source` is the repo-relative
# manifest path for a raw k8s workload, or the CHART DIRECTORY for a Helm
# workload (the pin lives in values.yaml, the invocation in templates/ — the
# chart is the only stable identity spanning both).
#
# The TAG is part of the key on purpose. An exemption is a statement about one
# specific image ("v2.9.0 cannot run this"), not a standing licence for the
# workload: with a (source, entry) key, re-pinning to ANOTHER tag that is
# equally incapable — say v2.8.0 — would inherit the exemption and pass the
# gate silently, which is precisely the failure mode this whole gate exists to
# remove. Keyed by tag, any movement of the pin forces re-registration, and a
# pin bumped to a CAPABLE tag turns the entry stale (below).
#
# Every entry MUST carry an explicit exit condition. An exemption that the
# pinned tag has since SATISFIED is reported as a violation (a stale entry is
# a lie about the deploy plane, and an un-self-cleaning registry only grows) —
# the fix is to delete the two lines.
EXEMPTIONS: dict[tuple[str, str, str], str] = {
    ("helm/federation-reconciler", "_federation_revocation_reconciler.py", "v2.9.0"):
        "#924 / ADR-028 added the reconciler to build.sh TOOL_FILES AFTER "
        "tools/v2.9.0 was cut, so the pinned image has no such file. Not "
        "disabled on purpose: FederationRevocationReconcileStale "
        "(configmap-rules-platform.yaml) is severity:critical / for:10m with "
        "an `or absent(...)` arm, so scaling the Deployment to zero pages "
        "on-call within 10 minutes. EXIT: bump image.tag (and Chart "
        "appVersion) in the next tools/v* release; then delete this entry "
        "(the gate will demand it).",
    ("helm/tenant-api", "generator-service", "v2.9.0"):
        "#2901 added `generator-service` to entrypoint.py COMMAND_MAP after "
        "tools/v2.9.0 was cut, so the pinned image cannot run the tenant-api "
        "chart's generator container (#2902). Since #2903 the container is "
        "required (no generator.enabled switch): with this tag it "
        "crash-loops, keeps tenant-api out of Ready and every write is "
        "refused, so values.yaml and NOTES tell the operator to point "
        "generator.image at an image that ships generator-service until the "
        "next tools release. EXIT: bump generator.image.tag in the next "
        "tools/v* release (bump_docs.py --tools does it); then delete this "
        "entry (the gate will demand it).",
    ("helm/tenant-api", "recipe-preview", "v2.9.0"):
        "#1040 moved the recipe-preview image onto the tools/v* release after "
        "tools/v2.9.0 was cut (its release.yaml built the image only from a "
        "recipe-preview/v* tag, and none was ever pushed), so "
        "ghcr.io/vencil/recipe-preview:v2.9.0 does not exist and the "
        "container, whose tag follows generator.image.tag, cannot be pulled. "
        "Same release as the generator entry above, same instruction in "
        "values.yaml. EXIT: the next tools/v* release builds the image and "
        "bump_docs.py --tools moves generator.image.tag to it; then delete "
        "this entry (the gate will demand it).",
}

# --- YAML loading (the strip path only) -------------------------------------
# Only the STRIPPED TEMPLATES are read here: text this gate makes, with no
# consumer. Manifests, values files and rendered charts go to da-crdecode.
# ⛔ `yaml.safe_load` resolves a duplicate mapping key by keeping the LAST one
# and saying NOTHING. That is not an edge case here: an `{{ if }}`/`{{ else }}`
# pair that writes `containers:` in both branches becomes two `containers:`
# keys once the actions are stripped, and the first branch's containers
# disappear — the exact opposite of the over-approximation the stripping is
# built to produce, and a silent pass for whatever ran in that branch. A
# duplicate key means this gate can no longer claim to have seen every
# container, so refuse the document instead.
#
# #2123: the duplicate check is the shared one (`_lib_io.StrictSafeLoader`,
# yaml.v3's raw-key identity, whole document). This gate compared CONSTRUCTED
# keys of each mapping's own entries before that (`true:` / `True:` collide,
# and a `<<:` merge key is refused outright because SafeConstructor has no
# constructor for it); that comparison stays on top so nothing it refused
# before is accepted now.
class _StrictLoader(StrictSafeLoader):
    """Shared strict loader + this gate's pre-#2123 constructed-key identity."""

    def construct_mapping(self, node, deep=False):
        reject_equal_constructed_keys(self, node.value, node, deep=deep)
        return super().construct_mapping(node, deep=deep)


# The loader is driven by `_lib_io` rather than through `yaml.load(...)`:
# bandit B506 flags that call for any Loader it cannot name-match to
# SafeLoader, and a SafeLoader *subclass* is not name-matched.
def load_all_strict(text: str) -> list:
    """`yaml.safe_load_all`, but a duplicate mapping key raises ConstructorError.
    For a STRIPPED template only (see above)."""
    return list(strict_safe_load_all(text, loader=_StrictLoader))


def _consumer_read_detail(exc: "_lib_consumer_read.ConsumerReadError") -> str:
    return exc.detail()


def read_values(path: Path):
    """A chart's values file as Helm reads it (``da-crdecode --any-shape``: a
    values file is no Kubernetes manifest, #3426): its one document, or None
    for an empty file. Raises ConsumerReadError."""
    docs = _lib_consumer_read.any_yaml_documents(str(path))
    return docs[0] if docs else None


# --- Go-template stripping --------------------------------------------------
# A Helm template is not YAML until the actions are gone. Two-step, in order:
#   1. remove every `{{ … }}` span (DOTALL — `{{- /* … */ -}}` comment blocks
#      and `nindent` pipelines both wrap across lines) leaving a sentinel;
#   2. drop lines that are now nothing BUT sentinels (control flow such as
#      `{{- if … }}` / `{{- end }}` occupies a whole line and would otherwise
#      become a stray scalar inside a mapping and break the parse).
# Lines with a sentinel next to real content keep it as an opaque scalar. The
# result over-approximates ONLY as far as the YAML parser lets it: the bodies
# of every `{{ if }}` branch survive the strip, but two branches that write the
# SAME key leave a duplicate, and a plain loader would silently keep one of
# them. Keeping "find every container" fail-closed therefore takes both halves
# — this strip, and load_all_strict() refusing the duplicate it produces.
_TEMPLATE_ACTION_RE = re.compile(r"\{\{-?.*?-?\}\}", re.DOTALL)
_SENTINEL = "\x00tpl\x00"
_PLACEHOLDER = "__helm_template__"

# `repo:tag`, `repo@sha256:…`, or `repo` — the tag part may not contain "/"
# (that would make it a registry-port-and-path, not a tag).
_IMAGE_RE = re.compile(
    r"^(?P<repo>[^@]+?)(?::(?P<tag>[^:/@]+))?(?:@(?P<digest>[A-Za-z0-9]+:[0-9a-fA-F]+))?$"
)
_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")


# #2902: the docker reference grammar (distribution/reference), strict. Used
# ONLY to decide that a literal `image:` names a repository other than
# da-tools; anything it cannot parse stays a da-tools candidate (fail-closed).
_DOMAIN_COMPONENT = r"(?:[A-Za-z0-9]|[A-Za-z0-9][A-Za-z0-9-]*[A-Za-z0-9])"
_PATH_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_STRICT_REF_RE = re.compile(
    r"^(?:(?P<domain>" + _DOMAIN_COMPONENT + r"(?:\." + _DOMAIN_COMPONENT
    + r")*(?::[0-9]+)?)/)?"
    r"(?P<path>" + _PATH_COMPONENT + r"(?:/" + _PATH_COMPONENT + r")*)"
    r"(?::(?P<tag>[\w][\w.-]{0,127}))?"
    r"(?:@(?P<digest>[A-Za-z][A-Za-z0-9]*(?:[-_+.][A-Za-z][A-Za-z0-9]*)*:[0-9a-fA-F]{32,}))?$"
)


def normalized_literal_repo(image: str) -> str | None:
    """The repository a literal image reference names, normalised (registry
    host lower-cased, port dropped), or None when it does not parse as a
    reference. A first component is a registry only when it has a `.` or a
    `:` or is `localhost` (docker's rule); otherwise it is part of the path."""
    match = _STRICT_REF_RE.match(image.strip())
    if not match:
        return None
    domain, path = match.group("domain"), match.group("path")
    if domain is not None and not ("." in domain or ":" in domain
                                   or domain == "localhost"):
        if not re.fullmatch(_PATH_COMPONENT, domain):
            return None
        return f"{domain}/{path}"
    if domain is None:
        return path
    return f"{domain.split(':', 1)[0].lower()}/{path}"


def strip_helm_actions(text: str) -> str:
    """Return *text* with Go-template actions removed, parseable as YAML."""
    collapsed = _TEMPLATE_ACTION_RE.sub(_SENTINEL, text)
    kept: list[str] = []
    for line in collapsed.split("\n"):
        if line.strip() and not line.replace(_SENTINEL, "").strip():
            continue  # whole-line action (control flow / nindent include)
        kept.append(line.replace(_SENTINEL, _PLACEHOLDER))
    return "\n".join(kept)


# --- per-container image attribution (#1316) --------------------------------
# `strip_helm_actions` collapses every action to ONE opaque placeholder, so a
# parsed `image:` says "a template built this" and nothing more. That is what
# made chart-level attribution the only sound option, and why a chart holding a
# da-tools pin AND another repository's pin had to be an outright error.
#
# The indexed variant below keeps the same YAML shape but numbers the
# placeholders and hands back the action bodies, so a container's `image:` can
# be traced to the `.Values.<path>` it was assembled from — WITHOUT rendering
# (which would need helm on PATH and would silently skip wherever it is absent,
# the opposite of fail-closed; that trade-off is why the industry's
# render-then-lint tools do not help here).
#
# ⛔ Attribution only ever SUBTRACTS work: a container traced to a non-da-tools
# pin is skipped, and anything untraceable is treated exactly as before. A chart
# is still an error unless EVERY non-da-tools pin has a container claiming it —
# an unclaimed foreign pin means something in the chart runs an image this gate
# cannot see, which is the original ambiguity and stays fatal.
_INDEXED_PLACEHOLDER_RE = re.compile(r"__helm_action_(\d+)__")
_SENTINEL_IDX_RE = re.compile("\x00tpl(\\d+)\x00")
_VALUES_REF_RE = re.compile(r"\.Values\.([A-Za-z0-9_.]+)")


def strip_helm_actions_indexed(text: str) -> tuple[str, list[str]]:
    """`strip_helm_actions`, but each action keeps an identity.

    Returns the stripped text (with `__helm_action_<i>__` placeholders) and the
    action bodies, index-aligned. Same whole-line-action dropping rule, so the
    document parses to the same structure.
    """
    bodies: list[str] = []

    def _capture(match: re.Match) -> str:
        bodies.append(match.group(0))
        return f"\x00tpl{len(bodies) - 1}\x00"

    collapsed = _TEMPLATE_ACTION_RE.sub(_capture, text)
    kept: list[str] = []
    for line in collapsed.split("\n"):
        if line.strip() and not _SENTINEL_IDX_RE.sub("", line).strip():
            continue  # whole-line action (control flow / nindent include)
        kept.append(_SENTINEL_IDX_RE.sub(r"__helm_action_\1__", line))
    return "\n".join(kept), bodies


def image_values_paths(image_value, bodies: list[str]) -> set[str]:
    """The dotted `.Values` paths a container's `image:` expression reads."""
    if not isinstance(image_value, str):
        return set()
    paths: set[str] = set()
    for index in _INDEXED_PLACEHOLDER_RE.findall(image_value):
        position = int(index)
        if position < len(bodies):
            paths.update(_VALUES_REF_RE.findall(bodies[position]))
    return paths


def attributed_pin(image_paths: set[str], pin_trails: list[str]) -> str | None:
    """The pin trail a container's image expression belongs to, if exactly one.

    ⛔ Callers must pass EVERY pin in the chart, da-tools included, not just the
    foreign ones. Matching against the foreign set alone makes an expression
    that reads BOTH — say the da-tools repository with another pin's tag — look
    like a clean foreign hit, and the container this gate exists to check would
    be skipped. That is fail-OPEN, and it is the mutation that survived the
    first version of this function.

    Ambiguity stays unattributed on purpose: an expression touching two pins is
    exactly the case this mechanism refuses to guess at, and an unattributed
    container is handled as it was before attribution existed.
    """
    hits = {
        trail for trail in pin_trails
        for path in image_paths
        if path == trail or path.startswith(f"{trail}.")
    }
    return hits.pop() if len(hits) == 1 else None


# --- capability extraction (text in, facts out) ------------------------------
# Deliberately text-based, not path-based: the inputs come from `git show
# <tag>:<path>` and must never touch the working tree. ⛔ Both readers now
# DELEGATE to `_lint_helpers`, which is why "text in" no longer implies a
# second implementation. It used to: two transcriptions were kept in step by
# `test_text_parsers_match_lib_lint_helpers_on_head`, and that test compares
# them only on HEAD's own build.sh — measured, it stays green under every
# boundary case the two parsers disagreed on, so it was never the drift
# detector this comment claimed.


def parse_command_map_text(text: str) -> dict[str, str]:
    """Parse `COMMAND_MAP` (subcommand -> script filename) from entrypoint.py source.

    ⛔ Delegates. This was a verbatim copy of `_lint_helpers.parse_command_map`
    — the same regex, the same `in_map` loop, the same `stripped == "}"` close
    — sitting thirty lines above a comment declaring that a transcription which
    must be kept in sync IS the defect. Both readers now share one rule.
    """
    return parse_command_map_text_shared(text)


def shipped_basenames_at(git_tag: str, build_src: str) -> set[str]:
    """The basenames the image built at *git_tag* carries.

    A tag whose build.sh still lists `TOOL_FILES` by hand is read from that
    list; a later one computes its file list
    (scripts/tools/lint/_shipped_set.py), so it is computed here by that
    tag's own copy of that module on its own tree (or the working tree, for
    the unreleased version) — the same computation its build.sh ran. Empty when neither answers (the caller refuses it).
    """
    listed = parse_tool_files_text(build_src)
    if listed:
        return listed
    ref = source_ref(git_tag)
    try:
        shipped = compute_tree() if ref == WORKTREE else compute_at_ref(ref or git_tag)
    except ShippedSetError as exc:
        raise CapabilityError(
            f"tag '{git_tag}' lists no TOOL_FILES and its shipped set cannot be "
            f"computed: {'; '.join(exc.problems)}") from exc
    return set(shipped.basenames)


def parse_tool_files_text(text: str) -> set[str]:
    """Parse `TOOL_FILES` from build.sh source, returning BASENAMES.

    Basenames, not the `ops/…` paths as written: build.sh copies the array
    flat into the image, so the basename is what `/opt/da-tools/<x>` resolves.
    """
    # ⛔ Delegate. This used to be a transcription of `_lint_helpers`' reader,
    # kept standalone because the INPUT differs (a tag's blob as text, not a
    # file on disk) — but the input is the only thing that differed; every
    # parsing RULE was duplicated. Measured cost of that: four rules had to be
    # applied twice, and one round applied a fix to only one side. The drift
    # detector (`test_text_parsers_match_lib_lint_helpers_on_head`) could not
    # help there either — it compares both readers on HEAD's build.sh, which
    # exercises none of the boundary cases.
    #
    # `_lint_helpers` is lint-only (neither it nor this file ships in the
    # image), so importing it carries no flat-image concern.
    return {os.path.basename(name)
            for name in parse_build_sh_array_text(text, "TOOL_FILES")}


# --- git plumbing -----------------------------------------------------------
def _git(args: list[str]) -> tuple[int, str]:
    result = subprocess.run(
        ["git", *args],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    return result.returncode, result.stdout


def tag_exists(git_tag: str) -> bool:
    code, _ = _git(["rev-parse", "--verify", "--quiet", f"refs/tags/{git_tag}"])
    return code == 0


DA_TOOLS_VERSION_FILE = "components/da-tools/app/VERSION"

# Whether a pin on the UNRELEASED da-tools version may be read from the
# working tree.
# The release wrap-up bumps every pin to tools/v<VERSION> before that tag
# exists (bump_docs.py --tools), so without this the gate is red on the very
# commit that is about to be tagged. The image that tag will build IS this
# tree's source (pre-commit sees the working tree; in CI it equals HEAD), so
# reading it is the honest answer — but only for that one version: any
# other missing tag is still a CapabilityError. `--refuse-exemptions` (the
# release job, which runs after tools/v* is pushed) turns this off: there the
# real tag must resolve. Same shape as chart-image-flags reading the current
# source for an unreleased exporter version equal to Chart.yaml.
ALLOW_UNRELEASED_FROM_WORKTREE = True
_unreleased_note_printed: set[str] = set()


WORKTREE = "<working tree>"


def unreleased_tools_tag() -> str | None:
    """`tools/v<VERSION>` from the tree's da-tools VERSION file, or None."""
    try:
        version = (REPO_ROOT / DA_TOOLS_VERSION_FILE).read_text(
            encoding="utf-8").strip()
    except OSError:
        return None
    return f"tools/v{version}" if version else None


def source_ref(git_tag: str) -> str | None:
    """The git ref to read *git_tag*'s sources from, or None if unresolvable."""
    if tag_exists(git_tag):
        return git_tag
    if ALLOW_UNRELEASED_FROM_WORKTREE and git_tag == unreleased_tools_tag():
        if git_tag not in _unreleased_note_printed:
            _unreleased_note_printed.add(git_tag)
            print(f"NOTE: '{git_tag}' is the unreleased da-tools VERSION and "
                  f"is not tagged yet; reading its sources from the working "
                  f"tree (what that tag will build). --refuse-exemptions "
                  f"turns this off.", file=sys.stderr)
        return WORKTREE
    return None


def show_blob(git_tag: str, path: str) -> str | None:
    ref = source_ref(git_tag) or git_tag
    if ref == WORKTREE:
        try:
            return (REPO_ROOT / path).read_text(encoding="utf-8")
        except OSError:
            return None
    code, out = _git(["show", f"{ref}:{path}"])
    return out if code == 0 else None


def unknown_command_exit_code(git_tag: str) -> int:
    """The rc the entrypoint AT *git_tag* uses for `Unknown command`.

    #1406 moved it from 1 to `EXIT_CALLER_ERROR` (2); the pinned image
    runs the entrypoint of its own tag, so the message must read the
    code off that source rather than hedge "1 or 2" (re-review).
    """
    src = show_blob(git_tag, CAPABILITY_SOURCES["entrypoint"]) or ""
    return 2 if "EXIT_CALLER_ERROR" in src else 1


class CapabilityError(RuntimeError):
    """The pinned tag's capability set could not be determined."""


_capability_cache: dict[str, tuple[dict[str, str], set[str]]] = {}


def capabilities_for_tag(git_tag: str) -> tuple[dict[str, str], set[str]]:
    """Return (COMMAND_MAP, shipped basenames) as of *git_tag*."""
    if git_tag in _capability_cache:
        return _capability_cache[git_tag]
    if source_ref(git_tag) is None:
        raise CapabilityError(
            f"git tag '{git_tag}' does not resolve in this clone, so the image "
            f"pinned to it cannot be inspected.\n"
            f"    CI: the `lint` job already checks out with fetch-depth: 0 — "
            f"if this fires there, the tag genuinely does not exist upstream "
            f"(typo in the pin?).\n"
            f"    Locally: run `git fetch --tags`."
        )
    entrypoint_src = show_blob(git_tag, CAPABILITY_SOURCES["entrypoint"])
    build_src = show_blob(git_tag, CAPABILITY_SOURCES["build_sh"])
    if entrypoint_src is None or build_src is None:
        missing = [p for p, s in ((CAPABILITY_SOURCES["entrypoint"], entrypoint_src),
                                  (CAPABILITY_SOURCES["build_sh"], build_src)) if s is None]
        raise CapabilityError(
            f"tag '{git_tag}' has no {' / '.join(missing)} — cannot determine "
            f"what that image contains."
        )
    command_map = parse_command_map_text(entrypoint_src)
    tool_files = shipped_basenames_at(git_tag, build_src)
    if not command_map or not tool_files:
        raise CapabilityError(
            f"parsed 0 COMMAND_MAP entries and/or 0 shipped files at tag "
            f"'{git_tag}' — the parser is out of step with that tag's source "
            f"layout; refusing to report a result from an empty capability set."
        )
    _capability_cache[git_tag] = (command_map, tool_files)
    return command_map, tool_files


_builds_recipe_preview_cache: dict[str, bool] = {}


def builds_recipe_preview(git_tag: str) -> bool:
    """Whether the `tools/v*` release at *git_tag* builds the recipe-preview image.

    True iff that tag's release workflow is triggered by `tools/v*` tags
    (`on.push.tags`) and has the `release-recipe-preview` job whose `if:` is
    exactly RECIPE_PREVIEW_IF. Read by parsing the YAML, not by grepping it:
    the job name and the ref prefix both appear in comments of that file.
    Unreadable or unparseable is a CapabilityError, never a False
    (fail-closed)."""
    if git_tag in _builds_recipe_preview_cache:
        return _builds_recipe_preview_cache[git_tag]
    if source_ref(git_tag) is None:
        raise CapabilityError(
            f"git tag '{git_tag}' does not resolve in this clone, so whether "
            f"its release built {RECIPE_PREVIEW_REPO} cannot be told.\n"
            f"    Locally: run `git fetch --tags`.")
    src = show_blob(git_tag, RELEASE_WORKFLOW)
    if src is None:
        raise CapabilityError(f"tag '{git_tag}' has no {RELEASE_WORKFLOW} — cannot "
                              f"tell whether it built {RECIPE_PREVIEW_REPO}.")
    try:
        doc = strict_safe_load(src)
    except yaml.YAMLError as exc:
        raise CapabilityError(f"{RELEASE_WORKFLOW} at '{git_tag}' is not YAML "
                              f"({exc.__class__.__name__})") from exc
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, dict) or not jobs:
        raise CapabilityError(f"{RELEASE_WORKFLOW} at '{git_tag}' has no `jobs:` "
                              f"mapping — the parser is out of step with it.")
    job = jobs.get(RECIPE_PREVIEW_JOB)
    condition = job.get("if") if isinstance(job, dict) else None
    # PyYAML reads the bare key `on` as the boolean True.
    trigger = doc.get(True, doc.get("on"))
    push = trigger.get("push") if isinstance(trigger, dict) else None
    tags = push.get("tags") if isinstance(push, dict) else None
    built = (isinstance(condition, str)
             and " ".join(condition.split()) == RECIPE_PREVIEW_IF
             and isinstance(tags, list) and RECIPE_PREVIEW_TAG_GLOB in tags)
    _builds_recipe_preview_cache[git_tag] = built
    return built


# --- manifest walking -------------------------------------------------------
def parse_image_ref(image: str) -> tuple[str, str | None, str | None]:
    """Split an image reference into (repository, tag, digest)."""
    match = _IMAGE_RE.match(image.strip())
    if not match:
        return image.strip(), None, None
    return match.group("repo"), match.group("tag"), match.group("digest")


def iter_containers(node):
    """Yield every container mapping reachable from *node* (any workload kind)."""
    if isinstance(node, dict):
        for key in ("containers", "initContainers"):
            value = node.get(key)
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        yield item
        for value in node.values():
            yield from iter_containers(value)
    elif isinstance(node, list):
        for item in node:
            yield from iter_containers(item)


def resolve_entry(container: dict) -> tuple[str, str] | None:
    """Return (kind, entry) for a container, or None if it cannot be resolved.

    kind is "script" (a `/opt/da-tools/<name>.py` in `command:`) or
    "subcommand" (`args[0]`, the image ENTRYPOINT's dispatch name).
    `command:` wins: an explicit command REPLACES the image entrypoint, so a
    container with both is not running a subcommand at all.

    ⛔ The `command` test is KEY PRESENCE, not `isinstance(..., list)`. A
    `command:` this function cannot read is still a command — it still
    replaces the entrypoint — so falling through to `args[0]` answers with a
    subcommand that is not what runs, and when `args[0]` happens to name a
    real COMMAND_MAP entry the gate reports that workload as verified. Return
    None and let the caller raise its unresolvable-workload error instead.
    """
    if "command" in container:
        command = container["command"]
        if not isinstance(command, list):
            return None
        for element in command:
            if isinstance(element, str) and element.startswith(IMAGE_TOOLS_DIR):
                name = element[len(IMAGE_TOOLS_DIR):]
                if name.endswith(".py"):
                    return "script", name
        return None
    args = container.get("args")
    if isinstance(args, list) and args:
        first = args[0]
        if isinstance(first, str) and first and not first.startswith("-"):
            return "subcommand", first
    return None


def unresolved_reason(container: dict) -> str:
    """Why resolve_entry() returned None, in the operator's terms."""
    if "command" in container:
        return (f"`command:` is set but names no {IMAGE_TOOLS_DIR}*.py "
                f"(and `args[0]` cannot stand in for it — an explicit command "
                f"replaces the image entrypoint)")
    return "no `command:` and no subcommand as `args[0]`"


def find_image_pins(node, trail: str = "") -> list[tuple[str, dict]]:
    """Yield (dotted-path, mapping) for every image pin in *node*.

    TWO shapes, because charts use both and recognising only one is a silent
    pass. The split `repository:`/`tag:` mapping is returned as-is; the
    one-line `image: repo:tag` scalar is parsed into the same mapping shape so
    every caller keeps reading `.get("repository")` / `.get("tag")`. Missing
    the scalar shape hid a whole chart from this gate: `find_image_pins` found
    no da-tools pin, `collect_helm_workloads` skipped the chart as "not ours",
    and the run printed OK.

    A missing `tag:` key does NOT disqualify a mapping: `repository:` with no
    `tag:` is a common chart idiom (the template writes
    `{{ .Values.image.tag | default .Chart.AppVersion }}`), and treating it as
    "not a pin" is a silent pass — the caller reports the missing tag as an
    error instead.
    """
    found: list[tuple[str, dict]] = []
    if isinstance(node, dict):
        if isinstance(node.get("repository"), str):
            found.append((trail or "<root>", node))
        image = node.get("image")
        if isinstance(image, str) and image.strip():
            repo, tag, digest = parse_image_ref(image)
            pin = {"repository": repo}
            # Set only when present: the caller distinguishes "no `tag:` key"
            # (an error it words differently) from a tag it can read, and an
            # empty `digest` must stay falsy the way `digest: ""` does.
            if tag is not None:
                pin["tag"] = tag
            if digest is not None:
                pin["digest"] = digest
            found.append((f"{trail}.image" if trail else "image", pin))
        for key, value in node.items():
            found.extend(find_image_pins(value, f"{trail}.{key}" if trail else str(key)))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            found.extend(find_image_pins(item, f"{trail}[{index}]"))
    return found


class Workload:
    """One da-tools container plus the tag its image is pinned to."""

    def __init__(self, source: str, where: str, image_tag: str, kind: str, entry: str):
        self.source = source          # EXEMPTIONS key half: manifest path or chart dir
        self.where = where            # human-readable location for the message
        self.image_tag = image_tag    # "v2.9.0"
        self.kind = kind              # "subcommand" | "script" | "image"
        self.entry = entry            # "threshold-govern" | "foo.py"

    @property
    def git_tag(self) -> str:
        return f"{TAG_PREFIX}{self.image_tag}"

    @property
    def key(self) -> tuple[str, str, str]:
        # The TAG is part of the identity: an exemption licenses one image,
        # not the workload forever (see EXEMPTIONS).
        return (self.source, self.entry, self.image_tag)


def _yaml_files(root: Path, pattern: str = "*") -> list[Path]:
    """Both YAML extensions — the pre-commit `files:` regex accepts `.yml` too,
    so globbing only `.yaml` would leave a hook that fires on a file the
    scanner never opens."""
    found = {p for ext in ("yaml", "yml") for p in root.glob(f"{pattern}.{ext}")}
    return sorted(p for p in found if p.is_file())


def _k8s_files() -> list[Path]:
    return _yaml_files(REPO_ROOT / "k8s", "**/*")


def _chart_dirs(only_chart: str | None = None) -> list[Path]:
    """Every chart directory, or — with *only_chart* (`--chart`) — just that
    one (empty when it is not a chart dir; `main` refuses that up front)."""
    charts = sorted({p.parent for ext in ("yaml", "yml")
                     for p in REPO_ROOT.glob(f"helm/*/Chart.{ext}")})
    if only_chart is None:
        return charts
    return [c for c in charts if c.relative_to(REPO_ROOT).as_posix() == only_chart]


def collect_k8s_workloads(errors: list[str]) -> list[Workload]:
    """da-tools containers in raw k8s manifests (literal image strings)."""
    workloads: list[Workload] = []
    files = _k8s_files()
    try:
        read = _lib_consumer_read.kubernetes_documents_of(files, keep_refusals=True)
    except _lib_consumer_read.ConsumerReadError as exc:
        errors.append(f"k8s/: cannot read the manifests the way kubectl does, so no "
                      f"image pin in them was checked ({_consumer_read_detail(exc)})")
        return workloads
    for path in files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        docs = read[str(path)]
        if isinstance(docs, _lib_consumer_read.ConsumerReadError):
            errors.append(f"{rel}: kubectl's reading refuses it, so any image pin in "
                          f"it is invisible to this gate ({_consumer_read_detail(docs)})")
            continue
        for doc in docs:
            for container in iter_containers(doc):
                image = container.get("image")
                if not isinstance(image, str):
                    continue
                repo, tag, digest = parse_image_ref(image)
                if repo not in (DA_TOOLS_REPO, RECIPE_PREVIEW_REPO):
                    continue
                name = container.get("name", "<unnamed>")
                if digest:
                    errors.append(f"{rel} (container {name}): image is digest-pinned "
                                  f"({digest}); a digest cannot be mapped to a "
                                  f"{TAG_PREFIX}v* tag, so capability is unverifiable")
                    continue
                if not tag or not _TAG_RE.match(tag):
                    errors.append(f"{rel} (container {name}): da-tools image tag "
                                  f"{tag!r} is not a vX.Y.Z release tag; this gate "
                                  f"cannot map it to a {TAG_PREFIX}v* git tag")
                    continue
                if repo == RECIPE_PREVIEW_REPO:
                    workloads.append(Workload(rel, f"{rel} (container {name})", tag,
                                              "image", RECIPE_PREVIEW_ENTRY))
                    continue
                resolved = resolve_entry(container)
                if resolved is None:
                    errors.append(f"{rel} (container {name}): cannot tell what this "
                                  f"da-tools container runs — "
                                  f"{unresolved_reason(container)}")
                    continue
                kind, entry = resolved
                workloads.append(Workload(rel, f"{rel} (container {name})", tag, kind, entry))
    return workloads


def collect_helm_workloads(errors: list[str],
                           only_chart: str | None = None) -> list[Workload]:
    """da-tools containers in Helm charts (pins from values*.yaml, invocation from templates/).

    Association is CHART-level, deliberately. A chart's pin lives in
    values.yaml while the container's `image:` is a Go-template expression, so
    the two cannot be re-associated per-container without rendering the chart
    (which would need helm on PATH and would silently skip wherever it is
    absent — the opposite of fail-closed). Consequences, all fail-closed:

      * every `values*.yaml` in the chart is read, not just the default —
        an override that re-pins `image.tag` is a real deployment and is
        checked against the same containers;
      * a chart mixing a da-tools pin with another repository's pin is an
        ERROR, because attribution genuinely is ambiguous there;
      * a container in a da-tools-pinned chart whose entry point cannot be
        resolved is an ERROR, not a skip;
      * a da-tools-pinned chart whose templates yield ZERO containers is an
        ERROR. Several ordinary chart shapes parse to nothing — containers
        injected wholesale by `{{- include "x.containers" . | nindent 8 }}`
        (a whole-line action, dropped by strip_helm_actions), or a
        `templates/` tree with no `.yaml` — and "found nothing, therefore
        fine" on a chart we KNOW ships a da-tools image is the silent pass
        this gate exists to remove.
    """
    workloads: list[Workload] = []
    for chart in _chart_dirs(only_chart):
        chart_rel = chart.relative_to(REPO_ROOT).as_posix()
        values_files = _yaml_files(chart, "values*")
        if not values_files:
            continue
        da_tools_pins: list[tuple[str, dict]] = []
        other_repos: set[str] = set()
        other_trails: dict[str, str] = {}   # values trail -> repository (#1316)
        da_tools_trails: list[str] = []     # so a mixed expression stays unattributed
        unreadable = False
        for values in values_files:
            values_rel = values.relative_to(REPO_ROOT).as_posix()
            try:
                values_doc = read_values(values)
            except _lib_consumer_read.ConsumerReadError as exc:
                errors.append(f"{values_rel}: cannot be read the way Helm reads it "
                              f"({_consumer_read_detail(exc)}), so an image pin in "
                              f"it is invisible to this gate")
                unreadable = True
                continue
            for trail, pin in find_image_pins(values_doc):
                if pin.get("repository") == DA_TOOLS_REPO:
                    da_tools_pins.append((f"{values_rel}:{trail}", pin))
                    da_tools_trails.append(trail)
                elif isinstance(pin.get("repository"), str):
                    other_repos.add(pin["repository"])
                    other_trails[trail] = pin["repository"]
        if unreadable or not da_tools_pins:
            continue
        tags: list[str] = []
        broken = False
        for trail, pin in da_tools_pins:
            if pin.get("digest"):
                errors.append(f"{trail}.digest is set; a digest cannot be mapped to "
                              f"a {TAG_PREFIX}v* tag, so capability is unverifiable")
                broken = True
                continue
            if "tag" not in pin:
                errors.append(
                    f"{trail} pins the da-tools repository with NO `tag:` key, so "
                    f"the running image is whatever the template defaults to "
                    f"(typically `.Chart.AppVersion`). This gate will not guess "
                    f"at that: add an explicit `tag:` to values.yaml so the pin "
                    f"is a fact rather than a template default")
                broken = True
                continue
            tag = pin.get("tag")
            # #1788: fullmatch — a `tag: |` block scalar carries a trailing
            # newline, `$` accepts it, and the diagnosis then became "tag does
            # not resolve" instead of "not a release tag". Asymmetry, on
            # purpose: the one-line `image: |` pin goes through
            # parse_image_ref, which strips, so the same author error is
            # accepted there and rejected here. Both are fail-closed.
            if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag):
                errors.append(f"{trail}.tag is {tag!r}, not a vX.Y.Z release tag")
                broken = True
                continue
            if tag not in tags:
                tags.append(tag)
        if broken:
            continue
        containers_seen = 0
        chart_workloads: list[Workload] = []
        chart_errors: list[str] = []
        claimed_trails: set[str] = set()   # non-da-tools pins a container claims
        # RECURSIVE: the pre-commit `files:` regex matches
        # `templates/<subdir>/x.yaml`, so a non-recursive glob would leave a
        # hook that fires on a file the scanner never opens — and prints OK.
        for template in _yaml_files(chart / "templates", "**/*"):
            template_rel = template.relative_to(REPO_ROOT).as_posix()
            stripped, actions = strip_helm_actions_indexed(
                template.read_text(encoding="utf-8"))
            try:
                docs = load_all_strict(stripped)
            except yaml.YAMLError as exc:
                chart_errors.append(f"{template_rel}: not parseable as YAML even after "
                                    f"stripping template actions "
                                    f"({exc.__class__.__name__}: "
                                    f"{getattr(exc, 'problem', exc)}) — a da-tools "
                                    f"container in it would be invisible to this gate")
                continue
            for doc in docs:
                for container in iter_containers(doc):
                    name = container.get("name", "<unnamed>")
                    # #2902: an `image:` written as a LITERAL (no template
                    # action left in it) names its repository outright; one
                    # that PARSES as a reference and normalises to something
                    # other than da-tools is not a da-tools container. (No chart
                    # writes one since #1337 moved tenant-api's alpine/git to
                    # gitInit.image; that is attributed by the #1316 arm below.
                    # The arm stays for third-party charts this gate is pointed
                    # at.) ⛔ Fail-closed both ways: an
                    # expression with any action in it (an `include` that reads
                    # no `.Values`, say) is untraceable, and a literal the
                    # strict grammar rejects is unreadable — both stay counted.
                    literal = container.get("image")
                    if (isinstance(literal, str)
                            and not _INDEXED_PLACEHOLDER_RE.search(literal)):
                        named = normalized_literal_repo(literal)
                        if named is not None and named != DA_TOOLS_REPO:
                            continue
                    # #1316: a container whose image expression reads a
                    # NON-da-tools pin is not a da-tools container, so its entry
                    # point is none of this gate's business. Untraceable ones
                    # fall through to the original treatment.
                    owner = attributed_pin(
                        image_values_paths(container.get("image"), actions),
                        list(other_trails) + da_tools_trails)
                    # ⛔ `not in da_tools_trails` is the second half of the veto,
                    # and omitting it was a fail-OPEN this gate did not have
                    # before. ONE trail can be both: every `values*.yaml` in the
                    # chart is read, so a `values-prod.yaml` re-pointing
                    # `image.repository` at a mirror or a fork puts `image` in
                    # BOTH sets. Skipping on the foreign membership alone then
                    # excused the very container the gate exists to check, and
                    # the chart went green where it used to raise the
                    # mixed-image error. (Charts with a single container are
                    # caught by the containers_seen==0 arm below — but only
                    # those, and with a message pointing at the wrong cause.)
                    if (owner is not None and owner in other_trails
                            and owner not in da_tools_trails):
                        claimed_trails.add(owner)
                        continue
                    containers_seen += 1
                    resolved = resolve_entry(container)
                    if resolved is None:
                        chart_errors.append(
                            f"{template_rel} (container {name}): chart pins the "
                            f"da-tools image but this container's entry point "
                            f"cannot be resolved — "
                            f"{unresolved_reason(container)}")
                        continue
                    kind, entry = resolved
                    for tag in tags:
                        chart_workloads.append(Workload(
                            chart_rel, f"{template_rel} (container {name}) @ {tag}",
                            tag, kind, entry))
        # ⛔ Emitted BEFORE the ambiguity check, not after it. A chart can hold
        # both problems at once, and discarding the per-container findings on
        # the way out hid the second one until the first was fixed — two CI
        # rounds for one chart.
        errors.extend(chart_errors)
        unclaimed = sorted(
            f"{repo} (values path {trail!r}{', which is ALSO a da-tools pin' if trail in da_tools_trails else ''})"
            for trail, repo in other_trails.items() if trail not in claimed_trails)
        if unclaimed:
            # The original chart-level refusal, now narrowed to the case that is
            # still genuinely ambiguous: a foreign pin no container claims means
            # something here runs an image this gate cannot see. The trail is
            # named because one repository can appear under several of them, and
            # the dual-membership note because that case is refused BY DESIGN
            # (a trail that is also a da-tools pin can never excuse a container)
            # rather than for want of a matching `image:`.
            errors.append(f"{chart_rel}: pins da-tools AND {unclaimed} with no "
                          f"container whose `image:` reads that pin; chart-level "
                          f"attribution is ambiguous for a mixed-image chart — "
                          f"extend collect_helm_workloads() before landing it")
            continue
        workloads.extend(chart_workloads)
        if containers_seen == 0:
            errors.append(
                f"{chart_rel}: pins the da-tools image ({', '.join(tags)}) but "
                f"NO container could be parsed out of {chart_rel}/templates — "
                f"so nothing was verified. Usual causes: the containers are "
                f"injected by a whole-line `{{{{- include \"…\" . | nindent N }}}}` "
                f"(stripped as control flow), or templates/ holds no .yaml at "
                f"all. Fix by writing the container list literally in a "
                f"template, or extend collect_helm_workloads() to resolve the "
                f"shape — an unparseable chart must not read as a pass. "
                f"(EXEMPTIONS cannot cover this: it keys on a resolved "
                f"workload, and no workload was resolved.)")
    return workloads


#: Seconds one `helm template` may take.
HELM_TIMEOUT_S = 120


def _chart_pins_da_tools(chart: Path) -> bool:
    """Whether any `values*.yaml` of *chart* pins the da-tools or the
    recipe-preview repository (Helm's reading). A values file that cannot be read says nothing here:
    the strip path reports it."""
    for values in _yaml_files(chart, "values*"):
        try:
            doc = read_values(values)
        except _lib_consumer_read.ConsumerReadError:
            continue
        if any(pin.get("repository") in (DA_TOOLS_REPO, RECIPE_PREVIEW_REPO)
               for _t, pin in find_image_pins(doc)):
            return True
    return False


def collect_rendered_workloads(errors: list[str],
                               only_chart: str | None = None) -> list[Workload]:
    """da-tools containers in what `helm template` renders (THE RENDER PATH).

    Every chart that pins da-tools is rendered with its default values and
    with each `values*.yaml` override as `-f`, `RENDER_BASE_SETS` applied;
    the output is read the way kubectl reads it (da-crdecode, every
    document). A rendered `image:` is a literal, so the pin and the container
    are associated per container here, not per chart. Fail-closed: no helm, a
    render helm refuses, an output da-crdecode refuses, a da-tools container
    whose tag or entry point cannot be resolved — each is an error. helm's and
    da-crdecode's exit codes are read separately (two runs, no pipe)."""
    workloads: list[Workload] = []
    charts = [c for c in _chart_dirs(only_chart) if _chart_pins_da_tools(c)]
    if not charts:
        return workloads
    helm = shutil.which("helm")
    if helm is None:
        errors.append(
            "helm is not on PATH, so the chart(s) pinning da-tools "
            f"({', '.join(c.relative_to(REPO_ROOT).as_posix() for c in charts)}) were "
            "not rendered: a container a template `include`s is checked only by "
            "rendering — install helm (the dev container and CI pin it)")
        return workloads
    for chart in charts:
        chart_rel = chart.relative_to(REPO_ROOT).as_posix()
        variants: list[Path | None] = [None] + [
            v for v in _yaml_files(chart, "values*") if v.stem != "values"]
        for variant in variants:
            label = (f"-f {variant.relative_to(REPO_ROOT).as_posix()}"
                     if variant else "default values")
            cmd = [helm, "template", "image-pin-capability", str(chart)]
            for kv in RENDER_BASE_SETS.get(chart.name, []):
                cmd += ["--set", kv]
            if variant is not None:
                cmd += ["-f", str(variant)]
            try:
                proc = subprocess.run(cmd, capture_output=True, check=False,
                                      timeout=HELM_TIMEOUT_S)
            except (OSError, subprocess.TimeoutExpired) as exc:
                errors.append(f"{chart_rel} ({label}): helm template could not run: {exc}")
                continue
            if proc.returncode != 0:
                errors.append(
                    f"{chart_rel} ({label}): helm template exited {proc.returncode}, so "
                    f"its containers were not checked: "
                    f"{proc.stderr.decode('utf-8', 'replace').strip()}")
                continue
            try:
                docs = _lib_consumer_read.kubernetes_text_documents(proc.stdout)
            except _lib_consumer_read.ConsumerReadError as exc:
                errors.append(f"{chart_rel} ({label}): the rendered chart cannot be read "
                              f"the way kubectl reads it ({_consumer_read_detail(exc)})")
                continue
            for doc in docs:
                for container in iter_containers(doc):
                    image = container.get("image")
                    if not isinstance(image, str):
                        continue
                    repo, tag, digest = parse_image_ref(image)
                    if repo not in (DA_TOOLS_REPO, RECIPE_PREVIEW_REPO):
                        continue
                    name = container.get("name", "<unnamed>")
                    where = f"{chart_rel} rendered with {label} (container {name})"
                    if digest:
                        errors.append(f"{where}: image is digest-pinned ({digest}); a "
                                      f"digest cannot be mapped to a {TAG_PREFIX}v* tag")
                        continue
                    if not tag or not _TAG_RE.fullmatch(tag):
                        errors.append(f"{where}: {repo} image tag {tag!r} is not a "
                                      f"vX.Y.Z release tag")
                        continue
                    if repo == RECIPE_PREVIEW_REPO:
                        workloads.append(Workload(chart_rel, f"{where} @ {tag}", tag,
                                                  "image", RECIPE_PREVIEW_ENTRY))
                        continue
                    resolved = resolve_entry(container)
                    if resolved is None:
                        errors.append(f"{where}: cannot tell what this da-tools "
                                      f"container runs — {unresolved_reason(container)}")
                        continue
                    kind, entry = resolved
                    workloads.append(Workload(chart_rel, f"{where} @ {tag}", tag, kind, entry))
    return workloads


def union_workloads(*paths: "list[Workload]") -> list[Workload]:
    """The workloads of every path, one per (source, kind, entry, tag) — the
    first path's description kept."""
    seen: set[tuple[str, str, str, str]] = set()
    out: list[Workload] = []
    for workloads in paths:
        for w in workloads:
            ident = (w.source, w.kind, w.entry, w.image_tag)
            if ident not in seen:
                seen.add(ident)
                out.append(w)
    return out


def evaluate(workload: Workload) -> str | None:
    """Return a defect description if the pinned tag cannot run *workload*, else None."""
    if workload.kind == "image":
        if builds_recipe_preview(workload.git_tag):
            return None
        return (f"{RECIPE_PREVIEW_REPO}:{workload.image_tag} was never built: "
                f"{RELEASE_WORKFLOW} at {workload.git_tag} has no "
                f"`{RECIPE_PREVIEW_JOB}` job run by a `refs/tags/{TAG_PREFIX}` "
                f"ref (the pod sits in ImagePullBackOff)")
    command_map, tool_files = capabilities_for_tag(workload.git_tag)
    if workload.kind == "subcommand":
        script = command_map.get(workload.entry)
        if script is None:
            return (f"entrypoint subcommand '{workload.entry}' is not in "
                    f"COMMAND_MAP at {workload.git_tag} (the container exits "
                    f"{unknown_command_exit_code(workload.git_tag)} with "
                    f"`Unknown command`)")
        if script not in tool_files:
            return (f"entrypoint subcommand '{workload.entry}' maps to {script}, "
                    f"which is NOT in the files shipped at {workload.git_tag} "
                    f"(registered but never copied into the image)")
        return None
    if workload.entry not in tool_files:
        return (f"{IMAGE_TOOLS_DIR}{workload.entry} is not in the files shipped "
                f"at {workload.git_tag} (the container starts and immediately "
                f"fails on a missing file)")
    return None


def run_check(workloads: list[Workload], exemptions: dict[tuple[str, str, str], str],
              refuse_exemptions: bool = False):
    """Classify *workloads*.

    Returns (violations, exempted, stale_exemptions, orphaned_exemptions).

    *refuse_exemptions* (`--refuse-exemptions`, #3228): an incapable workload
    a registered exemption covers is a VIOLATION that names the entry, not an
    EXEMPT note. An exemption is a licence to keep a PR green while no capable
    tag exists; it is not a licence to PUBLISH a chart whose default install
    cannot run — the release job asks this question, the PR gate does not.
    Matching (orphaned / stale) is unchanged.
    """
    violations: list[str] = []
    exempted: list[str] = []
    satisfied_keys: set[tuple[str, str, str]] = set()
    matched_keys: set[tuple[str, str, str]] = set()
    for workload in workloads:
        if workload.key in exemptions:
            matched_keys.add(workload.key)
        defect = evaluate(workload)
        if defect is None:
            if workload.key in exemptions:
                satisfied_keys.add(workload.key)
            continue
        if workload.key in exemptions and refuse_exemptions:
            source, entry, tag = workload.key
            violations.append(
                f"REFUSED EXEMPTION {source} / {entry} @ {tag}: {workload.where}: "
                f"{defect} — the EXEMPTIONS entry is refused under "
                f"--refuse-exemptions; a release that ships this pin must wait "
                f"for a tools/v* tag that provides the entry point "
                f"(registered: {exemptions[workload.key]})")
            continue
        if workload.key in exemptions:
            exempted.append(f"{workload.where}: {defect}\n      registered: "
                            f"{exemptions[workload.key]}")
            continue
        violations.append(f"{workload.where}: {defect}")
    stale = [f"{source} / {entry} @ {tag}: the pinned image now PROVIDES this "
             f"entry point — delete the EXEMPTIONS entry in "
             f"scripts/tools/lint/check_image_pin_capability.py"
             for source, entry, tag in sorted(satisfied_keys)]
    # ⛔ An exemption no workload MATCHED is not the same as a satisfied one,
    # and `stale` cannot see it: `stale` is derived from resolved workloads, so
    # a key stops being reported the moment the workload it licensed stops
    # resolving to that key. Every silent-pass shape this gate has (a chart
    # that becomes invisible, a `command:` that resolves to a different entry)
    # orphans its exemption on the way through — the entry stays in the file,
    # licensing nothing, while its "the gate will demand it" exit condition
    # quietly stops being enforceable. An unmatched key is therefore an error
    # in its own right, whatever the reason for it.
    orphaned = [f"{source} / {entry} @ {tag}: no workload resolves to this "
                f"EXEMPTIONS key — the workload it licensed was removed, "
                f"re-pinned, or now resolves to a different entry. Delete the "
                f"entry, or re-register it under the key the workload "
                f"resolves to now."
                for source, entry, tag in sorted(set(exemptions) - matched_keys)]
    return violations, exempted, stale, orphaned


def main() -> int:
    # argparse enforces the repo-wide CLI contract
    # (test_help_exits_zero / test_invalid_args_exits_nonzero): `--help`
    # exits 0; unknown flags exit 2 (argparse default).
    # CJK in --help would raise UnicodeEncodeError on a legacy Windows console
    # (cp950/cp936), killing the tool before argparse ever prints.
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=i18n_text(
            "斷言每個 pin 住的 da-tools image 真的含有該 workload 要跑的程式"
            "（entrypoint 子命令或 /opt/da-tools 下的 script）。",
            "Assert that every pinned da-tools image actually contains "
            "the program the workload pinned to it runs.",
        ),
    )
    parser.add_argument(
        "--chart", metavar="DIR",
        help=i18n_text(
            "只檢查這一個 chart（repo 相對路徑，例如 helm/tenant-api）；"
            "k8s manifest 與其他 chart 不掃，其他 chart 的豁免也不算 orphaned。"
            "該 chart 找不到任何 da-tools／recipe-preview workload 時回 2。",
            "check only this chart (repo-relative, e.g. helm/tenant-api): no "
            "k8s manifests, no other chart, and other charts' exemptions are "
            "not orphaned. Exit 2 if the chart yields no da-tools / "
            "recipe-preview workload.",
        ),
    )
    parser.add_argument(
        "--refuse-exemptions", action="store_true",
        help=i18n_text(
            "已登記豁免的 pin 一律當 violation（release 用：豁免讓 PR 保持綠，"
            "但不准發布預設安裝跑不起來的 chart）。",
            "treat every pin a registered exemption covers as a violation "
            "(for releases: an exemption keeps a PR green, it does not license "
            "publishing a chart whose default install cannot run).",
        ),
    )
    args = parser.parse_args()
    global ALLOW_UNRELEASED_FROM_WORKTREE
    if args.refuse_exemptions:
        ALLOW_UNRELEASED_FROM_WORKTREE = False

    only_chart = args.chart
    if only_chart is not None and not _chart_dirs(only_chart):
        print(f"ERROR: --chart {only_chart!r} is not a chart directory "
              f"(expected a repo-relative helm/<name> holding Chart.yaml)",
              file=sys.stderr)
        return EXIT_CALLER_ERROR

    errors: list[str] = []
    k8s_workloads = [] if only_chart is not None else collect_k8s_workloads(errors)
    workloads = union_workloads(
        k8s_workloads + collect_helm_workloads(errors, only_chart),
        collect_rendered_workloads(errors, only_chart))
    exemptions = (EXEMPTIONS if only_chart is None else
                  {k: v for k, v in EXEMPTIONS.items() if k[0] == only_chart})

    # Collection errors first: a pin we could not even resolve makes any
    # verdict about the rest incomplete, and reporting it is more actionable
    # than whatever the tag lookup would have said.
    if errors:
        print(f"ERROR: {len(errors)} da-tools pin(s) could not be checked "
              f"(fail-closed — this is NOT a pass):", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # ⛔ The one chart a release asked about yielding NOTHING is not a pass: a
    # chart that stopped pinning da-tools (or whose containers the gate can no
    # longer see) would be published unchecked.
    if only_chart is not None and not workloads:
        print(f"ERROR: --chart {only_chart}: no da-tools / recipe-preview "
              f"workload found, so nothing was checked (fail-closed — this is "
              f"NOT a pass)", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        violations, exempted, stale, orphaned = run_check(
            workloads, exemptions, refuse_exemptions=args.refuse_exemptions)
    except CapabilityError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    for note in exempted:
        print(f"  EXEMPT {note}")

    if violations or stale or orphaned:
        print(f"FAIL: {len(violations) + len(stale) + len(orphaned)} "
              f"da-tools image pin problem(s):")
        for violation in violations:
            print(f"  - {violation}")
        for note in stale:
            print(f"  - STALE EXEMPTION {note}")
        for note in orphaned:
            print(f"  - ORPHANED EXEMPTION {note}")
        refused = [v for v in violations if v.startswith("REFUSED EXEMPTION ")]
        if refused:
            print(
                "\nRelease blocked (--refuse-exemptions): do NOT delete or "
                "re-register the exemption to get past this. Publish the "
                "tools/v* release that ships the entry point first, move the pin "
                "to it (bump_docs.py --tools), delete the exemption that then "
                "matches no workload (this gate reports it as orphaned), "
                "and re-run this release."
            )
        if args.refuse_exemptions and len(refused) < len(violations):
            print(
                "\nFix (--refuse-exemptions): bump each pin above to a tools/v* "
                "tag whose tree contains the entry point. An exemption is "
                "refused here too, so registering one does not help."
            )
        elif len(refused) < len(violations):
            print(
                "\nFix: bump the pin to a tools/v* tag whose tree contains the "
                "entry point, or — if no released tag does yet — register the "
                "workload in EXEMPTIONS "
                "(scripts/tools/lint/check_image_pin_capability.py) with a "
                "rationale AND an exit "
                "condition. The exemption key includes the TAG, so a pin that "
                "moves must be re-registered rather than inheriting the old "
                "licence.\nDo NOT 'fix' it by suspending the CronJob or scaling "
                "the Deployment to zero. Neither is a fix: scaling "
                "federation-reconciler to zero PAGES on-call "
                "(FederationRevocationReconcileStale is severity:critical / "
                "for:10m with an `or absent(...)` arm), and `suspend: true` "
                "asserts a deliberate pause that is not what happened. In both "
                "cases the only real fix is a release that ships the entry "
                "point."
            )
        return EXIT_VIOLATION

    print(f"OK: {len(workloads)} da-tools workload(s) checked; every pinned image "
          f"contains the entry point it is asked to run "
          f"({len(exempted)} registered exemption(s)).")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
